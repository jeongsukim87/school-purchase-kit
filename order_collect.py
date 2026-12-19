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
import json
import os
import shutil
import ssl
import sys
import tempfile
import urllib.request
from pathlib import Path

import keyring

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


def _ctx():
    # 파이썬 3.13 의 엄격 검사(VERIFY_X509_STRICT)는 보안 프로그램이 끼어 있는 PC 에서 «Missing Authority Key Identifier» 로 실패한다.
    # 인증서 검증 자체는 그대로 켜 둔 채 이 엄격 검사만 끈다.
    c = ssl.create_default_context()
    c.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return c


def call(**req):
    url, key = _cfg()
    body = json.dumps({"key": key, **req}).encode("utf-8")
    r = urllib.request.Request(url, data=body, headers={"Content-Type": "text/plain;charset=utf-8"})
    with urllib.request.urlopen(r, timeout=120, context=_ctx()) as resp:      # 앱스크립트는 302 로 넘기는데 urllib 이 따라간다
        out = json.loads(resp.read().decode("utf-8"))
    if out.get("ok") is False and out.get("none") is True:
        raise AttachmentMissing("첨부 파일이 없습니다.")
    if out.get("ok") is not True:
        raise InboxError("접수함에서 요청을 처리하지 못했습니다.")
    return out


def setup():
    url = input("접수 주소(…/exec 로 끝나는 주소): ").strip()
    key = getpass.getpass("결제용 컴퓨터 열쇠(시트 «설정» B2 칸, 입력은 안 보입니다): ").strip()
    CFG.parent.mkdir(parents=True, exist_ok=True)
    CFG.write_text(json.dumps({"url": url}), encoding="utf-8")
    keyring.set_password(SERVICE, KEYNAME, key)
    call(action="list")
    print("연결 확인 완료")


def main(argv):
    results = []
    tmp = None
    try:
        if argv[:1] == ["setup"]:
            return setup()
        items = call(action="list")["list"]
        todo = [x for x in items if x["status"] == "접수"]
        print(f"대기 {len(todo)}건 (검증 통과해 결제 대기 {len(items) - len(todo)}건)")
        if "--list" in argv:
            for i, x in enumerate(items, 1):
                print(f"  목록 {i}번째 → {x['status']}")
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
                print(f"  대기 {i}번째 → 잘못하신 게 아닙니다. 받기 실패, 다음에 다시")
                continue
            quotes = [files[k] for k in ("quote", "quote2") if k in files]
            try:
                r, _, _ = order_verify.verify(files["punui"], quotes, use_ai="--ai" in argv)
                status = {order_verify.ROW_OK: "검증통과", order_verify.ROW_CHECK: "확인필요",
                          order_verify.ROW_BAD: "반려"}[r["판정"]]
                note = "; ".join(r["반려사유"]) if status == "반려" else (
                    "확인: " + "; ".join(r["주의"])[:400] if r["주의"] else "")
            except Exception:
                status, note = "반려", "서류 파일을 읽지 못했습니다."
            try:
                call(action="status", no=x["no"], status=status, note=note)
            except Exception:
                print(f"  대기 {i}번째 → 잘못하신 게 아닙니다. 상태를 저장했는지 확인하지 못했습니다.")
                continue
            results.append({"순번": i, "상태": status, "사유": note})
            print(f"  대기 {i}번째 → {status}" + (f" — {note[:80]}" if note else ""))
    except InboxError as e:
        print(f"잘못하신 게 아닙니다. {e}")
        raise SystemExit(1) from None
    except Exception:
        print("잘못하신 게 아닙니다. 접수함을 준비하지 못했습니다. 다음에 다시 실행해 주세요.")
        raise SystemExit(1) from None
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)
        print("RESULT_JSON=" + json.dumps(results, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
