r"""접수함(구글 앱스크립트)에서 새 접수를 받아 order_verify 로 검증하고, 결과를 접수함 시트에 적는다.

  .\.venv\Scripts\python.exe -X utf8 order_collect.py setup     처음 한 번: 접수 주소와 «결제용 컴퓨터 열쇠» 를 넣는다 (열쇠는 keyring 에만 저장)
  .\.venv\Scripts\python.exe -X utf8 order_collect.py           새 접수 검증 → 시트에 «검증통과»/«확인필요»/«반려» 적기
  .\.venv\Scripts\python.exe -X utf8 order_collect.py --list    대기 목록의 순서와 상태만 보기
  --ai                                                        물품 짝짓기에 Claude 를 쓴다 (키가 keyring 에 있을 때)

개인정보 규칙: PDF 는 임시 폴더에 받아 검증 직후 지운다. 이름·전화번호는 화면에 찍지 않는다.
결제 단계(order_pay)는 «검증통과» 인 건만 다룬다.
"""
import base64
import getpass
import hashlib
import json
import re
import os
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path

import keyring

import order_errors
import order_guard
import order_verify

SERVICE, KEYNAME = "neis-automation", "order_inbox_key"
CFG = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "neis-automation" / "order_collect.json"


class InboxError(RuntimeError):
    """접수함이 요청을 처리하지 못했습니다."""


class AttachmentMissing(InboxError):
    """접수함이 첨부 파일이 없다고 알려 왔습니다."""


def _cfg():
    if not CFG.exists():
        raise InboxError("먼저 `order_collect.py setup`으로 접수 주소와 열쇠를 넣어 주세요.")
    return json.loads(CFG.read_text(encoding="utf-8"))["url"], keyring.get_password(SERVICE, KEYNAME)


_ctx = order_errors.ssl_context


def call(_timeout=120, **req):
    url, key = _cfg()
    body = json.dumps({"key": key, **req}).encode("utf-8")
    r = urllib.request.Request(url, data=body, headers={"Content-Type": "text/plain;charset=utf-8"})
    with urllib.request.urlopen(r, timeout=_timeout, context=_ctx()) as resp:      # 앱스크립트는 302 로 넘기는데 urllib 이 따라간다
        out = json.loads(resp.read().decode("utf-8"))
    if out.get("ok") is False and out.get("none") is True:
        raise AttachmentMissing("첨부 파일이 없습니다.")
    if out.get("ok") is not True:
        raise InboxError("접수함에서 요청을 처리하지 못했습니다.")
    return out


SEEN = CFG.parent / "order_seen_punui.json"   # 검증통과한 품의번호 장부 (품의번호는 해시로만 적는다)


def _pk(num):
    return hashlib.sha256(str(num).encode("utf-8")).hexdigest()[:24]


def _seen():
    try:
        return json.loads(SEEN.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _dup_check(num, no, r):
    """같은 품의번호가 이미 다른 접수에 있거나(반려된 건은 뺀다), 품의번호를 못 읽었으면 안내 문구를 돌려준다."""
    if not num:
        return "품의번호를 읽지 못했습니다 (같은 품의서가 두 번 올라왔는지 확인할 수 없음)"
    prev = _seen().get(_pk(num))
    if prev is not None and str(prev) != str(no):
        return "같은 품의번호의 접수가 이미 있습니다 (중복 접수일 수 있음 — 이전 결제를 확인하세요)"
    return ""


def _dup_remember(num, no):
    if not num:
        return
    d = _seen()
    d.setdefault(_pk(num), str(no))
    SEEN.parent.mkdir(parents=True, exist_ok=True)
    SEEN.write_text(json.dumps(d), encoding="utf-8")


def connected():
    """접수함 주소·열쇠가 저장돼 있는지 (값은 돌려주지 않는다)"""
    try:
        return bool(CFG.exists() and json.loads(CFG.read_text(encoding="utf-8")).get("url")
                    and keyring.get_password(SERVICE, KEYNAME))
    except Exception:
        return False


def save_connection(url, key):
    """접수 주소와 열쇠를 저장하고 접수함에 목록을 요청해 맞는지 본다. 틀리면 이전 값으로 되돌리고 InboxError."""
    url, key = (url or "").strip().split("?")[0], (key or "").strip()      # 코드가 담긴 «보낼 링크» 를 붙여넣어도 주소만 저장
    if not url.startswith("https://") or not url.split("?")[0].endswith("/exec"):
        raise InboxError("접수 주소는 https:// 로 시작해 /exec 로 끝나야 합니다.")
    if not key:
        raise InboxError("결제용 컴퓨터 열쇠를 적어 주세요.")
    old_cfg = CFG.read_text(encoding="utf-8") if CFG.exists() else None
    old_key = keyring.get_password(SERVICE, KEYNAME)
    CFG.parent.mkdir(parents=True, exist_ok=True)
    CFG.write_text(json.dumps({"url": url}), encoding="utf-8")
    keyring.set_password(SERVICE, KEYNAME, key)
    try:
        call(action="list")
    except BaseException:
        if old_cfg is None:
            CFG.unlink(missing_ok=True)
        else:
            CFG.write_text(old_cfg, encoding="utf-8")
        if old_key is not None:
            keyring.set_password(SERVICE, KEYNAME, old_key)
        else:
            try:
                keyring.delete_password(SERVICE, KEYNAME)
            except Exception:
                pass
        raise InboxError("접수함에 연결하지 못했습니다. 주소와 열쇠를 다시 확인해 주세요 (이전 설정은 그대로입니다).") from None


def setup():
    url = input("접수 주소(…/exec 로 끝나는 주소): ").strip()
    key = getpass.getpass("결제용 컴퓨터 열쇠(시트 «설정» B2 칸, 입력은 안 보입니다): ").strip()
    save_connection(url, key)
    print("연결 확인 완료")


def reject(no, reason, unpaid=False):
    import order_report
    import order_teacher
    if not no or not reason:
        print("반려할 접수번호와 이유를 함께 적어 주세요.")
        return 1
    row = next((x for x in call(action="list")["list"] if x["no"] == no), None)
    pay = order_report._read().get(no, {}).get("pay", {})
    if order_guard.mall_done_set(no) or any(p.get("stage") in ("결제완료", "서류발송") for p in pay.values()):
        print("이미 결제한 물품이 있어 반려할 수 없습니다.")
        return 1
    if not row or row["status"] not in ("접수", "검증통과", "확인필요"):
        print("접수·검증통과·확인필요 상태인 접수만 반려할 수 있습니다.")
        return 1
    if "paid" in [order_guard.pay_state(no, m) for m in ("11st", "auction")]:      # 다른 쇼핑몰의 «결과 모름» 표시를 지우기 전에 멈춘다
        print("이미 결제한 물품이 있어 반려할 수 없습니다.")
        return 1
    if unpaid:                 # 선생님이 쇼핑몰 주문내역에서 «결제 안 됨» 을 확인했다고 말한 건
        for mall in ("11st", "auction"):
            order_guard.clear_unpaid(no, mall)
    busy = order_guard.drop_for_reject(no)      # 승인부터 거둔다 — 반려하는 사이에 결제가 시작되지 않게
    if busy:
        print("결제를 시작했거나 직접 결제로 넘긴 건이라 반려하지 않았습니다. 쇼핑몰 주문내역을 먼저 확인해 주세요.\n"
              "결제되지 않은 것을 확인했으면 같은 명령 끝에 --결제안됨 을 붙여 다시 실행해 주세요.")
        return 1
    call(action="status", no=no, status="반려", note=reason)
    try:
        order_report.record_rejected(no)
    except Exception:
        print("반려는 했지만 이 컴퓨터의 현황 기록은 고치지 못했습니다.")
    if SEEN.exists():          # 고쳐서 다시 접수하면 중복으로 잡히지 않게
        SEEN.write_text(json.dumps({k: v for k, v in _seen().items() if v != no}), encoding="utf-8")
    if order_teacher.enqueue(no, row.get("name"), "반려", [reason]):
        print("반려했습니다. 반려 알림은 대기열에 넣었습니다.")
    else:
        print("반려했지만 알림은 대기열에 넣지 못했습니다. 받는 사람을 확인해 주세요.")
    return 0


def main(argv):
    results = []
    tmp = None
    try:
        if argv[:1] == ["setup"]:
            return setup()
        if argv[:1] == ["반려"]:
            words = [w for w in argv[1:] if w != "--결제안됨"]
            return reject(words[0].strip() if words else "", " ".join(words[1:]).strip(), "--결제안됨" in argv)
        try:      # «조직도 사람만» 이 켜져 있으면 접수 화면의 명단도 최신으로 (실패해도 검증은 계속)
            import order_teacher
            if "--list" not in argv and order_guard._cfg().get("requester_mode") == "org":
                ok_, msg_ = order_teacher.sync_roster()
                print(("조직도 명단: " if ok_ else "조직도 명단 올리기 실패: ") + msg_)
        except Exception:
            pass
        items = call(action="list")["list"]
        todo = [x for x in items if x["status"] == "접수"]
        print(f"대기 {len(todo)}건 (검증 통과해 결제 대기 {len(items) - len(todo)}건)")
        if "--list" in argv:
            for x in items:
                print(f"  접수 {x['no']} → {x['status']}")
            return
        tmp = Path(tempfile.mkdtemp(prefix="order_"))
        for i, x in enumerate(todo, 1):
            try:
                files = {}
                for kind, ext in (("punui", "pdf"), ("quote", "pdf"), ("quote2", "xls")):
                    try:
                        data = call(action="file", no=x["no"], kind=kind)["data"]
                    except AttachmentMissing:
                        if kind == "punui":
                            raise
                        continue  # 견적서는 한 곳 것만 올릴 수도 있다.
                    p = tmp / f"{kind}_{i}.{ext}"
                    p.write_bytes(base64.b64decode(data, validate=True))
                    files[kind] = str(p)
            except Exception:
                print(f"  접수 {x['no']} → 잘못하신 게 아닙니다. 받기 실패, 다음에 다시")
                continue
            quotes = [files[k] for k in ("quote", "quote2") if k in files]
            try:
                r, pu, qu = order_verify.verify(files["punui"], quotes, use_ai="--ai" in argv)
                dup = _dup_check(pu.get("품의번호"), x["no"], r)
                if dup:      # 같은 품의서로 두 번 결제되는 일을 막는다
                    r["주의"].append(dup)
                    if r["판정"] == order_verify.ROW_OK:
                        r["판정"] = order_verify.ROW_CHECK
                try:      # 접수자 이름: 한꺼번에/엉뚱한 곳으로 가는 말·조직도에 없는 이름이면 알림을 보낼 수 없다
                    import order_teacher
                    v, why = order_teacher.check_requester(x.get("name"))
                except (Exception, SystemExit):      # 검사 자체가 실패하면 «조직도 사람만» 이 켜진 경우 통과시키지 않고 사람이 보게 한다
                    v, why = ("unknown", "접수자 이름을 확인하다 오류가 났습니다 — 이름을 직접 확인해 주세요") \
                        if order_guard._cfg().get("requester_mode") == "org" else ("ok", "")
                if v == "bad":
                    r["반려사유"].append(why)
                    r["판정"] = order_verify.ROW_BAD
                elif v == "unknown":
                    r["주의"].append(why)
                    if r["판정"] == order_verify.ROW_OK:
                        r["판정"] = order_verify.ROW_CHECK
                status = {order_verify.ROW_OK: "검증통과", order_verify.ROW_CHECK: "확인필요",
                          order_verify.ROW_BAD: "반려"}[r["판정"]]
                if status != "반려":               # «확인필요» 도 승인받아 결제할 수 있으니 함께 기억한다
                    _dup_remember(pu.get("품의번호"), x["no"])
                try:                      # 현황 보고서용 기록 (개인정보 없음) — 실패해도 검증은 계속
                    import order_report
                    order_report.record(x["no"], r, pu, qu)
                except Exception as e:
                    print(f"  접수 {x['no']} — 이 컴퓨터의 현황 기록을 저장하지 못했습니다 (검증은 계속합니다. 결제하면 카드 사용 기록에는 다시 적힙니다).")
                    import order_errors
                    order_errors.record("검증", f"현황 기록 저장 실패: {type(e).__name__}")
                note = "; ".join(r["반려사유"]) if status == "반려" else (
                    "확인: " + "; ".join(r["주의"])[:400] if r["주의"] else "")
            except Exception as e:
                status, note = "반려", "서류 파일을 읽지 못했습니다."
                import order_errors
                order_errors.record("검증", order_errors.describe(type(e), e, e.__traceback__))
            try:
                call(action="status", no=x["no"], status=status, note=note)
            except Exception:
                print(f"  접수 {x['no']} → 잘못하신 게 아닙니다. 상태를 저장했는지 확인하지 못했습니다.")
                continue
            try:          # 접수한 선생님께 갈 알림을 대기열에 넣는다 (보내기는 order_teacher.py 알림 — 키보드를 쓰므로 여기서 하지 않는다)
                import order_teacher
                order_teacher.enqueue(x["no"], x.get("name"), status,
                                      [s for s in re.sub(r"^확인:\s*", "", note).split("; ") if s])
            except Exception:
                pass
            results.append({"순번": i, "상태": status, "사유": note})
            print(f"  접수 {x['no']} → {status}" + (f" — {note[:80]}" if note else ""))
    except InboxError as e:
        print(f"잘못하신 게 아닙니다. {e}")
        raise SystemExit(1) from None
    except Exception:
        print("잘못하신 게 아닙니다. 접수함을 준비하지 못했습니다. 다음에 다시 실행해 주세요.")
        raise SystemExit(1) from None
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)
        if argv[:1] != ["반려"]:
            print("RESULT_JSON=" + json.dumps(results, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    import order_errors
    sys.exit(order_errors.run("검증", main, sys.argv[1:]))
