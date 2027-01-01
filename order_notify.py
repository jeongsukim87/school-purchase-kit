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


def _remember(key):
    """읽은 답장을 적는다. 위젯과 자동 결제 도우미가 함께 써도 서로 덮어쓰지 않게 잠그고 다시 읽어 더한다."""
    cut = (datetime.now() - timedelta(days=SEEN_KEEP_DAYS)).isoformat()
    with order_guard._state_lock():
        seen = {**_seen(), str(key): datetime.now().isoformat()}
        order_guard._write_json(SEEN, {k: v for k, v in seen.items() if v >= cut})


def _ledger_row(no):
    """장부에서 이 접수 건의 요약 정보(품의금액·견적서 총액·판정·주의 종류)만 찾는다. 이름·전화번호는 장부에 없다."""
    try:
        import order_report
        return order_report._read().get(str(no), {})
    except Exception:
        pass
    return {}


def _requester(no):
    """접수함에서 이 접수를 올린 선생님 이름(품의자)을 그때그때 읽는다 — 어디에도 저장하지 않는다. 못 읽으면 None."""
    try:
        import order_collect
        for x in order_collect.call(action="list").get("list", []):
            if str(x.get("no")) == str(no) and x.get("name"):
                return str(x["name"]).strip()
    except (Exception, SystemExit):
        pass
    return None


def build_request(no, amount, mall, code, minutes, row=None, requester=None):
    """승인 요청 쪽지의 제목·본문. 확인코드는 본문에만 넣는다."""
    name = MALL_NAMES.get(mall, mall)
    row = row or {}
    title = f"[결제 승인 요청] {no} {name} {amount:,}원"
    lines = ["━━ 결제 승인 요청 ━━",
             f"품의자    {requester or '(확인 못 함)'}",
             f"품의명    {row.get('title') or '(읽지 못함)'}",
             f"접수번호  {no}",
             f"구매처    {name}",
             f"결제 금액 {amount:,}원"]
    if row.get("cap"):
        lines.append(f"품의 금액 {int(row['cap']):,}원")
    if row.get("total"):
        lines.append(f"견적서    {int(row['total']):,}원")
    if row.get("verdict"):
        kinds = row.get("kinds") or []
        lines.append("서류 검증 " + str(row["verdict"]) + (f" (주의: {', '.join(map(str, kinds))})" if kinds else ""))
    lines += ["━━━━━━━━━━━━━━",
              "",
              "① 품의서·견적서와 주문서의 금액이 맞는지 확인해 주세요.",
              "② 승인하시려면 아래 한 줄을 복사해 답장하고, 맨 끝 <금액 숫자> 자리에 확인한 금액을 직접 적어 주세요. (금액까지 복사하지 마세요)",
              f"진행 {no} {code} <금액 숫자>",
              "",
              f"③ 승인하지 않으려면 답장하지 않으시면 됩니다. 이 요청은 {minutes}분 뒤 저절로 사라집니다.",
              "※ 다른 말을 섞으면 승인되지 않습니다."]
    return title, "\n".join(lines)


def request(no, amount, mall="11st", send=False, cool=None, card=False):
    """확인코드를 만들고 담당자에게 요청 쪽지를 쓴다. 성공하면 True. 코드는 출력하지 않는다."""
    c = order_guard._cfg()
    to = order_guard.active_approver(c)
    if not to:
        print("결제 담당자가 설정되지 않았습니다. 위젯의 «결제 담당자» 칸에 쿨메신저 표시 이름을 넣고 [저장] 을 눌러 주세요.")
        return False
    import order_teacher
    bad = order_teacher.bad_recipient(to)
    if bad:                                   # «전체»·그룹 이름이면 확인코드가 여럿에게 간다
        print(f"결제 담당자 칸을 다시 확인해 주세요 — {bad}. 위젯의 «결제 담당자» 에 쿨메신저 표시 이름 한 사람만 넣고 [저장] 하세요.")
        return False
    r = order_guard.new_request(no, int(amount), mall)
    if "error" in r:
        print("요청을 만들 수 없습니다:", r["error"])
        return False
    who = _requester(no)
    title, body = build_request(no, int(amount), mall, r["code"], c["code_ttl_minutes"], _ledger_row(no), who)
    png, drafted = None, False
    try:
        cm = cool or _cool_modules()[0]
        kw = {}
        if card:                                   # 요약 카드 그림은 보조 — 못 만들면 텍스트 쪽지만 보낸다
            import order_card
            png = order_card.make_card(no, int(amount), MALL_NAMES.get(mall, mall), _ledger_row(no), requester=who)
            if png:
                kw["attachments"] = [png]
        result = cm.send_coolmessenger_message([to], title, body, send=send, **kw)
        drafted = not send and str(result).startswith("[작성 완료")
    except BaseException as e:
        order_guard.revoke(no)
        print(f"쿨메신저에서 쪽지를 만들지 못했습니다 ({type(e).__name__}). 쿨메신저를 켜고 로그인했는지 확인해 주세요. 만든 확인코드는 취소했습니다.")
        return False
    finally:
        if png and not drafted:                    # 이름이 적힌 그림을 남기지 않는다. 초안은 사람이 보낼 때까지 필요해 두고, 다음 카드를 만들 때 지운다
            try:
                os.unlink(png)
            except OSError:
                pass
    want = "[전송 완료]" if send else "[작성 완료 / 보내지 않음]"
    if not isinstance(result, str) or not result.startswith(want) or "실패" in result:
        order_guard.revoke(no)
        print("쿨메신저에서 완료를 확인하지 못했습니다. 만든 확인코드는 취소했습니다. 쿨메신저 창과 보낸 기록을 확인해 주세요.")
        return False
    if send:
        print(f"✓ 승인 요청을 담당자에게 보냈습니다 — 접수 {no} · {MALL_NAMES.get(mall, mall)} · {int(amount):,}원 (유효 {c['code_ttl_minutes']}분)")
    else:
        print(f"✓ 승인 요청 쪽지를 작성만 했습니다 (보내지 않음) — 접수 {no} · {MALL_NAMES.get(mall, mall)} · {int(amount):,}원")
        print("  쿨메신저 창에서 받는 사람·금액을 눈으로 확인하고 [보내기] 를 누르면 끝입니다.")
        print("  직접 누르셨으면 다시 보내지 마세요 (승인 번호가 바뀝니다). AI 나 [바로 보내기] 로 보내려면 그 창은 보내지 말고 닫아 주세요.")
    return True


def notify_unanswered(minutes=None, cool=None):
    """담당자가 승인 요청에 오래 답이 없으면 ① 접수한 선생님께 «승인 대기» 알림을 대기열에 넣고 ② 제2 담당자가 있으면 위젯에서 «자리 비움» 을 켜라고 안내한다.
    (자동으로 담당자를 바꾸지는 않는다 — 승인 권한은 사람이 정한다.) 건마다 한 번만. 알린 접수번호 목록을 돌려준다."""
    out = []
    try:
        import order_teacher
        for no in order_guard.late_requests(minutes):
            if order_teacher.add_event(no, "승인대기"):
                out.append(no)
            order_guard.mark_late(no)
    except BaseException:
        return out
    if out:
        c = order_guard._cfg()
        hint = (" 제2 결제 담당자가 정해져 있습니다 — 담당자가 자리를 비웠다면 위젯에서 «자리 비움» 을 켜고 [승인 요청 다시 보내기] 를 누르세요."
                if (c.get("approver2") or "").strip() and not c.get("approver_away") else "")
        print(f"! 결제 담당자 응답이 없는 건 {len(out)}건 — 접수한 선생님께 «승인 대기» 알림을 대기열에 넣었습니다 (order_teacher.py 알림 으로 보냅니다).{hint}")
    return out


def check(minutes=120, messages=None):
    """받은 쪽지 중 «진행 …» 형식을 order_guard 에 확인받는다. 승인된 건 목록을 돌려준다.
    messages: 시험용으로 (key, sender, body) 또는 (key, sender, body, 받은 시각) 목록을 직접 줄 수 있다."""
    seen = _seen()
    live = messages is None
    if messages is None:
        _, cool = _cool_modules()
        got = cool.fetch(since=datetime.now() - timedelta(minutes=minutes), limit=500)
        messages = [(m["key"], m["sender"].get("name", "") if isinstance(m["sender"], dict) else str(m["sender"]), m["body"],
                     m.get("dt")) for m in got]
    c = order_guard._cfg()
    approved, rejected = [], []
    for key, sender, body, *rest in messages:
        if str(key) in seen:
            continue
        text = (body or "").strip()
        if "진행" not in text[:10]:                       # 승인 형식으로 시작하지 않는 쪽지는 건드리지 않는다
            continue
        norm = lambda s: "".join((s or "").split())
        if norm(sender) != norm(order_guard.active_approver(c)):          # 담당자가 아닌 사람의 «진행» 은 확인 대상도 아니다 (오답 횟수도 올리지 않는다)
            continue
        if c.get("paused"):                              # 읽음으로 남기지 않는다 — 일시정지를 풀고 다시 확인하면 살아 있게
            got_no = order_guard.parse_approval(text, c)
            rejected.append({"no": (got_no or {}).get("no"), "reason": "일시정지 중입니다. 일시정지를 푼 뒤 «진행» 답장 확인을 다시 눌러 주세요"})
            continue
        try:
            sent = datetime.fromisoformat(str(rest[0])) if rest and rest[0] else None
        except ValueError:
            sent = None
        res = order_guard.verify_approval(sender, text, sent=sent)
        _remember(key)
        seen = _seen()
        if res["ok"]:
            approved.append({"no": res["no"], "amount": res["amount"], "mall": res["mall"], "at": res["at"]})
        else:
            rejected.append({"no": res.get("no"), "reason": res["reason"]})
    if live:                                              # 도착한 답장을 먼저 처리한 뒤에 «답이 없는 건» 을 본다
        notify_unanswered()
    return approved, rejected


def _report(approved, rejected):
    for a in approved:
        m = MALL_NAMES.get(a["mall"], a["mall"] or "쇼핑몰 확인 필요")
        print(f"✓ 승인됨 — 접수 {a['no']} · {m} · {a['amount']:,}원")
        print(f"  다음: 위젯의 [{'옥션 결제' if a['mall'] == 'auction' else '11번가 결제'}] 단추를 누르세요.")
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
        import order_card
        from unittest.mock import patch
        card = Path(d) / "카드.png"

        def draw(*a, **k):
            card.write_bytes(b"x")
            return str(card)

        with patch.object(order_card, "make_card", draw):
            assert request("261219-004", 5000, "11st", send=True, cool=Fake, card=True) and not card.exists()
            assert not request("261219-005", 5000, "11st", send=True, cool=Broken, card=True) and not card.exists()
            assert request("261219-006", 5000, "11st", send=False, cool=Fake, card=True) and card.exists()   # 초안은 사람이 보낼 때까지 둔다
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
    r.add_argument("--카드", action="store_true", help="요약 카드 그림을 쪽지에 붙인다 (참고용)")
    sub.add_parser("미응답", help="승인 요청에 답이 없는 건을 접수한 선생님께 알린다")
    c = sub.add_parser("확인"); c.add_argument("--분", type=int, default=120)
    w = sub.add_parser("기다리기"); w.add_argument("--분", type=int, default=30)
    a = ap.parse_args()
    if a.cmd == "요청":
        return 0 if request(a.접수번호, a.금액, a.몰, a.보내기, card=a.카드) else 1
    if a.cmd == "미응답":
        n = notify_unanswered()
        print(f"{len(n)}건 알림 대기열에 넣었습니다." if n else "답이 늦는 건이 없습니다.")
        return 0
    import order_autopay
    if order_autopay.watching():                          # 여기서 먼저 읽으면 도우미가 그 답장을 «처리한 것» 으로 보고 결제를 놓친다
        print("자동 결제 도우미가 켜져 있어 여기서는 답장을 확인하지 않습니다 (도우미가 20초마다 스스로 확인합니다). 결과는 도우미 창과 위젯의 «결제 대기» 에서 보세요.")
        return 1
    if a.cmd == "확인":
        approved, rejected = check(a.분)
        _report(approved, rejected)
        if not approved and not rejected:
            print("새 «진행» 답장이 없습니다.")
        return 0 if approved else 1
    return 0 if wait(a.분) else 1


if __name__ == "__main__":
    import order_errors
    sys.exit(order_errors.run("승인", main))
