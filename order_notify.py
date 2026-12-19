# -*- coding: utf-8 -*-
r"""쿨메신저로 «승인 요청» 을 보내고, 결제 담당자의 «진행» 답장을 읽어 order_guard 에 확인받는다.

  .\.venv\Scripts\python.exe -X utf8 order_notify.py 요청 <접수번호> <금액> [--몰 11st|auction] [--보내기]
      확인코드를 만들어 결제 담당자에게 승인 요청 쪽지를 «작성» 한다. 기본은 보내지 않고 창만 남긴다 (사람이 확인 후 발송).
      --보내기 를 붙여야 실제로 보낸다. 확인코드는 화면에 찍지 않는다 — 쪽지 본문에만 들어간다.
  .\.venv\Scripts\python.exe -X utf8 order_notify.py 확인 [--분 120]
      받은 쪽지에서 «진행 …» 답장을 찾아 order_guard.verify_approval 에 넘긴다. ok 인 것만 «승인됨» 이다.
  .\.venv\Scripts\python.exe -X utf8 order_notify.py 기다리기 [--분 30]
      «확인» 을 20초마다 되풀이해 승인이 나오면 멈춘다 (받은 쪽지는 이 PC 의 파일에서 읽으므로 화면을 건드리지 않는다).
  .\.venv\Scripts\python.exe -X utf8 order_notify.py --selftest

(접수한 선생님께 가는 알림은 order_teacher.py 가 맡는다.)
승인되면 «다음 단계» 만 알려 준다. 주문서 준비(order_pay*.py)·결제는 이 프로그램이 부르지 않는다.
처리한 쪽지 번호(MessageKey)만 order_notify_seen.json 에 남긴다 — 이름·본문·코드는 남기지 않는다.
"""
import argparse
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

import order_guard

CONFIG_DIR = order_guard.CONFIG_DIR
SEEN = CONFIG_DIR / "order_notify_seen.json"
MALL_NAMES = {"11st": "11번가", "auction": "옥션"}
SEEN_KEEP_DAYS = 14


def _cool_modules():
    """쿨메신저 도구 폴더를 찾아 (coolmessenger_mcp, cool) 을 불러온다 (order_done 과 같은 규칙)."""
    import order_done
    d = str(order_done._cool_dir())
    if d not in sys.path:
        sys.path.insert(0, d)
    import coolmessenger_mcp as cm
    import cool
    return cm, cool


def _seen():
    try:
        return json.loads(SEEN.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _remember(seen, key):
    cut = (datetime.now() - timedelta(days=SEEN_KEEP_DAYS)).isoformat()
    seen[str(key)] = datetime.now().isoformat()
    seen = {k: v for k, v in seen.items() if v >= cut}
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SEEN.with_suffix(".tmp")
    tmp.write_text(json.dumps(seen), encoding="utf-8")
    tmp.replace(SEEN)


def build_request(no, amount, mall, code, minutes):
    """승인 요청 쪽지의 제목·본문. 확인코드는 본문에만 넣는다."""
    name = MALL_NAMES.get(mall, mall)
    title = f"[결제 승인 요청] {no} {name} {amount:,}원"
    body = (f"결제 승인을 요청합니다.\n"
            f"접수번호 {no} · {name} · 금액 {amount:,}원\n\n"
            f"확인코드는 {code} 입니다 ({minutes}분 안에 사용).\n"
            f"승인하시려면 아래 형식으로 답장해 주세요. **마지막 금액은 복사하지 말고, 위 서류와 주문서를 확인한 뒤 숫자로 직접 적어 주세요.**\n"
            f"진행 {no} {code} <금액 숫자>\n\n"
            f"서류(품의서·견적서)와 금액이 맞는지 확인한 뒤에만 답장해 주세요. 다른 말을 섞으면 승인되지 않습니다.")
    return title, body


def request(no, amount, mall="11st", send=False, cool=None):
    """확인코드를 만들고 담당자에게 요청 쪽지를 쓴다. 성공하면 True. 코드는 출력하지 않는다."""
    c = order_guard._cfg()
    if not c["approver"]:
        print("결제 담당자가 설정되지 않았습니다. 위젯의 «결제 담당자» 칸에 쿨메신저 표시 이름을 넣고 [저장] 을 눌러 주세요.")
        return False
    import order_teacher
    bad = order_teacher.bad_recipient(c["approver"])
    if bad:                                   # «전체»·그룹 이름이면 확인코드가 여럿에게 간다
        print(f"결제 담당자 칸을 다시 확인해 주세요 — {bad}. 위젯의 «결제 담당자» 에 쿨메신저 표시 이름 한 사람만 넣고 [저장] 하세요.")
        return False
    r = order_guard.new_request(no, int(amount), mall)
    if "error" in r:
        print("요청을 만들 수 없습니다:", r["error"])
        return False
    title, body = build_request(no, int(amount), mall, r["code"], c["code_ttl_minutes"])
    try:
        cm = cool or _cool_modules()[0]
        result = cm.send_coolmessenger_message([c["approver"]], title, body, send=send)
    except BaseException as e:
        order_guard.revoke(no)
        print(f"쿨메신저에서 쪽지를 만들지 못했습니다 ({type(e).__name__}). 쿨메신저를 켜고 로그인했는지 확인해 주세요. 만든 확인코드는 취소했습니다.")
        return False
    want = "[전송 완료]" if send else "[작성 완료 / 보내지 않음]"
    if not isinstance(result, str) or not result.startswith(want) or "실패" in result:
        order_guard.revoke(no)
        print("쿨메신저에서 완료를 확인하지 못했습니다. 만든 확인코드는 취소했습니다. 쿨메신저 창과 보낸 기록을 확인해 주세요.")
        return False
    if send:
        print(f"✓ 승인 요청을 담당자에게 보냈습니다 — 접수 {no} · {MALL_NAMES.get(mall, mall)} · {int(amount):,}원 (유효 {c['code_ttl_minutes']}분)")
    else:
        print(f"✓ 승인 요청 쪽지를 작성만 했습니다 (보내지 않음) — 접수 {no} · {MALL_NAMES.get(mall, mall)} · {int(amount):,}원")
        print("  쿨메신저 창에서 받는 사람·금액을 눈으로 확인하고 직접 [보내기] 를 누르세요.")
    return True


def check(minutes=120, messages=None):
    """받은 쪽지 중 «진행 …» 형식을 order_guard 에 확인받는다. 승인된 건 목록을 돌려준다.
    messages: 시험용으로 (key, sender, body) 목록을 직접 줄 수 있다."""
    seen = _seen()
    if messages is None:
        _, cool = _cool_modules()
        got = cool.fetch(since=datetime.now() - timedelta(minutes=minutes), limit=500)
        messages = [(m["key"], m["sender"].get("name", "") if isinstance(m["sender"], dict) else str(m["sender"]), m["body"])
                    for m in got]
    c = order_guard._cfg()
    approved, rejected = [], []
    for key, sender, body in messages:
        if str(key) in seen:
            continue
        text = (body or "").strip()
        if "진행" not in text[:10]:                       # 승인 형식으로 시작하지 않는 쪽지는 건드리지 않는다
            continue
        norm = lambda s: "".join((s or "").split())
        if norm(sender) != norm(c["approver"]):          # 담당자가 아닌 사람의 «진행» 은 확인 대상도 아니다 (오답 횟수도 올리지 않는다)
            continue
        res = order_guard.verify_approval(sender, text)
        _remember(seen, key)
        seen = _seen()
        if res["ok"]:
            a = next((x for x in [order_guard.latest_approval()] if x and x["no"] == res["no"]), None)
            approved.append({"no": res["no"], "amount": res["amount"], "mall": (a or {}).get("mall")})
        else:
            rejected.append({"no": res.get("no"), "reason": res["reason"]})
    return approved, rejected


def _report(approved, rejected):
    for a in approved:
        m = MALL_NAMES.get(a["mall"], a["mall"] or "쇼핑몰 확인 필요")
        print(f"✓ 승인됨 — 접수 {a['no']} · {m} · {a['amount']:,}원")
        if a["mall"] == "auction":
            print(f"  다음: .\\.venv\\Scripts\\python.exe -X utf8 order_pay_auction.py {a['no']}")
        else:
            print(f"  다음: .\\.venv\\Scripts\\python.exe -X utf8 order_pay.py {a['no']}")
    for r in rejected:
        print(f"✗ 승인 안 됨 — 접수 {r['no'] or '(번호 못 읽음)'}: {r['reason']}")


def wait(minutes=30, interval=20):
    end = time.time() + minutes * 60
    print(f"담당자의 «진행» 답장을 기다립니다 (최대 {minutes}분, {interval}초마다 확인). 멈추려면 Ctrl+C.")
    while time.time() < end:
        approved, rejected = check(minutes=max(minutes, 5) + 5)
        _report(approved, rejected)
        if approved:
            return approved
        time.sleep(interval)
    print("시간 안에 승인 답장이 오지 않았습니다. 담당자에게 확인하거나 새로 요청해 주세요.")
    return []


def selftest():
    global CONFIG_DIR, SEEN
    with tempfile.TemporaryDirectory() as d:
        os.environ["NEIS_CONFIG_DIR"] = d
        order_guard.CONFIG_DIR = CONFIG_DIR = Path(d)
        SEEN = CONFIG_DIR / "order_notify_seen.json"
        order_guard.save_cfg({**order_guard.DEFAULTS, "approver": "담당자A", "max_amount_per_order": 100000,
                              "max_amount_per_day": 300000, "max_orders_per_day": 3})

        class Fake:
            sent = []

            @classmethod
            def send_coolmessenger_message(cls, to, title, body, attachments=None, send=True, **kw):
                cls.sent.append((to, title, body, send))
                return "[전송 완료] ok" if send else "[작성 완료 / 보내지 않음] ok"

        assert request("261219-001", 12000, "11st", send=False, cool=Fake)
        to, title, body, send = Fake.sent[-1]
        pend = order_guard._load()["pending"]["261219-001"]
        assert to == ["담당자A"] and send is False and pend["code"] in body and "12,000원" in title
        assert f"진행 261219-001 {pend['code']} <금액 숫자>" in body and "12000" not in body.replace("12,000원", "")
        code = pend["code"]
        msgs = [(1, "다른사람", f"진행 261219-001 {code} 12000"),        # 담당자 아님 → 건드리지 않음
                (2, "담당자A", "잘 받았습니다"),                         # 승인 형식 아님
                (3, "담당자A", f"진행 261219-001 {code} 99999"),         # 금액 틀림 → 거절
                (4, "담당자A", f"진행 261219-001 {code} 12,000원")]      # 맞음
        ap, rj = check(messages=msgs)
        assert [a["no"] for a in ap] == ["261219-001"] and ap[0]["amount"] == 12000 and ap[0]["mall"] == "11st", (ap, rj)
        assert len(rj) == 1 and "맞지 않" in rj[0]["reason"], rj
        ap2, rj2 = check(messages=msgs)                                   # 같은 쪽지를 다시 읽어도 두 번 처리하지 않는다
        assert not ap2 and not rj2
        ap3, rj3 = check(messages=[(5, "담당자A", f"진행 261219-001 {code} 12000")])   # 코드 재사용 → 거절
        assert not ap3 and rj3 and "이미 처리" in rj3[0]["reason"], rj3
        assert order_guard.peek_approval("261219-001", 12000, "11st")
        class Broken:
            @staticmethod
            def send_coolmessenger_message(*a, **k):
                raise RuntimeError("창 없음")
        assert not request("261219-002", 5000, "auction", send=True, cool=Broken)
        assert "261219-002" not in order_guard._load()["pending"]          # 못 보냈으면 코드 취소
        order_guard.save_cfg({**order_guard.DEFAULTS, "approver": ""})
        assert not request("261219-003", 5000, "11st", cool=Fake)
    print("승인 요청 알림 자체 시험 통과")


def main():
    if "--selftest" in sys.argv:
        return selftest()
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("요청")
    r.add_argument("접수번호"); r.add_argument("금액", type=int)
    r.add_argument("--몰", choices=["11st", "auction"], default="11st")
    r.add_argument("--보내기", action="store_true")
    c = sub.add_parser("확인"); c.add_argument("--분", type=int, default=120)
    w = sub.add_parser("기다리기"); w.add_argument("--분", type=int, default=30)
    a = ap.parse_args()
    if a.cmd == "요청":
        return 0 if request(a.접수번호, a.금액, a.몰, a.보내기) else 1
    if a.cmd == "확인":
        approved, rejected = check(a.분)
        _report(approved, rejected)
        if not approved and not rejected:
            print("새 «진행» 답장이 없습니다.")
        return 0 if approved else 1
    return 0 if wait(a.분) else 1


if __name__ == "__main__":
    sys.exit(main())
