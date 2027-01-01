# -*- coding: utf-8 -*-
r"""하루 카드 사용 기록 — 그날 결제한 건을 «일자·사용내역·금액» 엑셀로 만들어 결제 담당자에게 쿨메신저로 보낸다.

  .\.venv\Scripts\python.exe -X utf8 order_daily.py 만들기 [--날짜 2026-12-21]           엑셀만 만든다 (보고서 폴더)
  .\.venv\Scripts\python.exe -X utf8 order_daily.py 보내기 [--날짜 …] [--초안] [--없어도]    엑셀을 만들어 담당자에게 보낸다
  .\.venv\Scripts\python.exe -X utf8 order_daily.py 예약 [--시각 16:00] | 예약해제 | 예약확인   윈도우 작업 스케줄러에 평일 16:00 발송을 건다
  .\.venv\Scripts\python.exe -X utf8 order_daily.py --selftest

- 결제 건은 현황 장부(order_ledger.jsonl)의 «결제완료» 기록에서 읽는다. 그날 결제가 없으면 보내지 않는다 (--없어도 로 «없음» 쪽지).
- 받는 사람은 결제 담당자 — «자리 비움» 이 켜져 있으면 제2 결제 담당자 (order_guard.active_approver).
- 엑셀에는 일자 · 사용내역(품의명) · 금액 · 쇼핑몰 · 접수번호만 있다. 이름·전화·카드번호는 없다.
- --초안: 쿨메신저에 쓰기만 하고 보내지 않는다. 처음엔 --초안 으로 첨부가 보이는지 확인한다.
"""
import argparse
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import order_guard
import order_report

TASK = "품의결제_카드사용기록"


def _rows(prefix, when, ledger, guess):
    out = []
    for no, r in (ledger if ledger is not None else order_report._read()).items():
        for mall, p in (r.get("pay") or {}).items():
            at, unsure = p.get("paid_at") or "", bool(p.get("guess")) or not p.get("amount")
            if p.get("stage") in ("결제완료", "서류발송") and at.startswith(prefix) and unsure == guess:
                out.append((when(at), r.get("title") or f"(품의명 없음 · 접수 {no})", int(p.get("amount") or 0), mall, no))
    return sorted(out)


def day_rows(day, ledger=None, guess=False):
    """그날(YYYY-MM-DD) 결제 완료된 건 [(시각, 사용내역, 금액, 쇼핑몰, 접수번호)] — 시각순.
    guess=True 면 실제 결제 금액을 확인하지 못한 건만 (금액은 견적 금액이라 합계에 넣지 않는다)."""
    return _rows(day, lambda at: at[11:16], ledger, guess)


def month_rows(day, ledger=None, guess=False):
    return _rows(day[:7], lambda at: at[:10], ledger, guess)


def _add_unsure(ws, rows, when):
    """합계 아래에 «금액 확인 필요» 건을 따로 적는다 (금액 칸은 비운다)."""
    if not rows:
        return
    from openpyxl.styles import Font
    ws.append([])
    ws.append([f"금액 확인 필요 {len(rows)}건 — 위 합계에 들어 있지 않습니다. 결제영수증을 보고 위젯 «서류 3종 보내기» 에 실제 결제 금액을 적어 주세요."])
    ws.cell(ws.max_row, 1).font = Font(bold=True, color="C00000")
    for t, title, amt, mall, no in rows:
        ws.append([when(t), title + (f" (견적 금액 {amt:,}원)" if amt else ""), "확인 필요", mall, no])


def make_xlsx(day, out_dir=None, ledger=None):
    """엑셀을 만들고 경로를 돌려준다. 시트 ① 그날 ② 이달 누계(날짜별 소계 + 월 합계)"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    head = PatternFill("solid", fgColor="D9EAD3")
    bold = Font(bold=True)

    ws = wb.active
    ws.title = day
    ws.append(["일자", "사용내역", "금액", "쇼핑몰", "접수번호"])
    for c in ws[1]:
        c.font, c.fill = bold, head
    today = day_rows(day, ledger)
    for t, title, amt, mall, no in today:
        ws.append([f"{day} {t}".strip(), title, amt, mall, no])
    ws.append(["합계", f"{len(today)}건", sum(r[2] for r in today), "", ""])
    for c in ws[ws.max_row]:
        c.font = bold
    _add_unsure(ws, day_rows(day, ledger, True), lambda t: f"{day} {t}".strip())
    for r in ws.iter_rows(min_row=2, min_col=3, max_col=3):
        r[0].number_format = "#,##0"
    for col, w in zip("ABCDE", (18, 46, 14, 10, 14)):
        ws.column_dimensions[col].width = w
    ws2 = wb.create_sheet(day[:7] + " 누계")
    ws2.append(["일자", "사용내역", "금액", "쇼핑몰", "접수번호"])
    for c in ws2[1]:
        c.font, c.fill = bold, head
    month = month_rows(day, ledger)
    for d, title, amt, mall, no in month:
        ws2.append([d, title, amt, mall, no])
    ws2.append(["이달 합계", f"{len(month)}건", sum(r[2] for r in month), "", ""])
    for c in ws2[ws2.max_row]:
        c.font = bold
    _add_unsure(ws2, month_rows(day, ledger, True), lambda t: t)
    for r in ws2.iter_rows(min_row=2, min_col=3, max_col=3):
        r[0].number_format = "#,##0"
    for col, w in zip("ABCDE", (14, 46, 14, 10, 14)):
        ws2.column_dimensions[col].width = w
    for w_ in (ws, ws2):
        for row in w_.iter_rows(min_row=2):
            row[1].alignment = Alignment(wrap_text=True, vertical="top")
    d = Path(out_dir) if out_dir else order_report.REPORT_DIR
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"카드사용_{day}.xlsx"
    wb.save(p)
    return p


def build_message(day, rows, unsure=()):
    total = sum(r[2] for r in rows)
    title = f"[카드 사용 기록] {day} {len(rows)}건 {total:,}원"
    lines = [title, "첨부: 오늘 카드 사용 기록(엑셀) — 일자·사용내역·금액. 둘째 시트는 이달 누계입니다.", ""]
    for t, name, amt, mall, no in rows[:10]:
        lines.append(f"· {t} {name[:30]} {amt:,}원 ({mall})")
    if len(rows) > 10:
        lines.append(f"… 외 {len(rows) - 10}건 (엑셀 참고)")
    lines.append(f"합계 {total:,}원")
    if unsure:
        lines.append(f"! 실제 결제 금액을 확인하지 못해 합계에서 뺀 건 {len(unsure)}건: "
                     + ", ".join(f"접수 {r[4]} ({r[3]})" for r in unsure[:5]) + (" …" if len(unsure) > 5 else ""))
    lines.append("카드 사용 기록란과 맞는지 확인해 주세요.")
    return title, "\n".join(lines)


def send(day=None, draft=False, even_empty=False, cool=None, ledger=None, out_dir=None):
    """엑셀을 만들어 지금 받을 담당자에게 보낸다. 보냈거나(초안 포함) 보낼 게 없어 건너뛰면 True."""
    day = day or date.today().isoformat()
    rows, unsure = day_rows(day, ledger), day_rows(day, ledger, True)
    c = order_guard._cfg()
    to = order_guard.active_approver(c)
    if not rows and not unsure and not even_empty:
        print(f"{day} 결제한 건이 없어 보내지 않았습니다.")
        return True
    if not to:
        print("결제 담당자가 설정되지 않았습니다. 위젯의 «결제 담당자» 칸에 이름을 넣고 [저장] 하세요.")
        return False
    import order_teacher
    bad = order_teacher.bad_recipient(to)
    if bad:
        print(f"결제 담당자 칸을 다시 확인해 주세요 — {bad}.")
        return False
    if rows or unsure:
        xlsx = make_xlsx(day, out_dir, ledger)
        title, body = build_message(day, rows, unsure)
        files = [str(xlsx)]
    else:
        title, body, files = f"[카드 사용 기록] {day} 결제 없음", f"{day} 에는 카드로 결제한 건이 없습니다.", None
    import order_notify
    cm = cool or order_notify._cool_modules()[0]
    try:
        res = cm.send_coolmessenger_message([to], title, body, attachments=files, send=not draft)
    except BaseException as e:
        print(f"쿨메신저에서 쪽지를 만들지 못했습니다 ({type(e).__name__}). 쿨메신저를 켜고 로그인했는지 확인해 주세요.")
        return False
    want = "[작성 완료 / 보내지 않음]" if draft else "[전송 완료]"
    if not isinstance(res, str) or not res.startswith(want) or "실패" in res:
        print("쿨메신저에서 완료를 확인하지 못했습니다. 보낸 기록을 확인해 주세요.")
        return False
    print(("초안만 작성했습니다 (보내지 않음)" if draft else "보냈습니다") + f" — {day} {len(rows)}건 {sum(r[2] for r in rows):,}원")
    return True


# ── 예약 (윈도우 작업 스케줄러) ──
def _cmdline():
    py = Path(sys.executable)
    return f'"{py}" -X utf8 "{Path(__file__).resolve()}" 보내기'


def _run(args):
    return subprocess.run(args, capture_output=True, text=True, encoding="cp949", errors="replace",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def schedule(hhmm=None):
    hhmm = hhmm or order_guard._cfg().get("daily_time", "16:00")
    try:
        hhmm = datetime.strptime(hhmm, "%H:%M").strftime("%H:%M")      # «9:00» → «09:00» (윈도우 예약은 두 자리만 받는다)
    except ValueError:
        print("시각은 16:00 처럼 적어 주세요.")
        return 1
    r = _run(["schtasks", "/Create", "/F", "/TN", TASK, "/SC", "WEEKLY", "/D", "MON,TUE,WED,THU,FRI",
              "/ST", hhmm, "/TR", _cmdline()])
    print("예약했습니다 — 평일 " + hhmm + " 에 카드 사용 기록을 보냅니다. (PC 가 켜져 있고 쿨메신저에 로그인돼 있어야 합니다)" if r.returncode == 0
          else "예약하지 못했습니다: " + (r.stderr or r.stdout).strip()[:200])
    return r.returncode


def unschedule():
    r = _run(["schtasks", "/Delete", "/F", "/TN", TASK])
    print("예약을 지웠습니다." if r.returncode == 0 else "지울 예약이 없거나 지우지 못했습니다.")
    return r.returncode


def scheduled():
    r = _run(["schtasks", "/Query", "/TN", TASK, "/FO", "LIST"])
    print("예약돼 있습니다." if r.returncode == 0 else "예약이 없습니다.")
    return r.returncode == 0


def selftest():
    import tempfile
    led = {"261220-001": {"no": "261220-001", "title": "3학년 축구로봇대회 간식비 일체",
                          "pay": {"옥션": {"stage": "서류발송", "amount": 43350, "paid_at": "2026-12-20 14:05"}}},
           "261220-002": {"no": "261220-002", "title": None,
                          "pay": {"11번가": {"stage": "결제완료", "amount": 12000, "paid_at": "2026-12-20 10:30"}}},
           "261220-003": {"no": "261220-003", "title": "어제 결제", "pay": {"11번가": {"stage": "결제완료", "amount": 999, "paid_at": "2026-12-19 10:30"}}},
           "261220-004": {"no": "261220-004", "title": "준비만", "pay": {"11번가": {"stage": "주문서준비", "amount": 777, "paid_at": None}}}}
    rows = day_rows("2026-12-20", led)
    assert [r[2] for r in rows] == [12000, 43350], rows
    with tempfile.TemporaryDirectory() as d:
        p = make_xlsx("2026-12-20", d, led)
        from openpyxl import load_workbook
        wb = load_workbook(p)
        ws = wb.worksheets[0]
        assert ws.max_row == 4 and ws.cell(4, 3).value == 55350, [[c.value for c in r] for r in ws.iter_rows()]
        assert wb.worksheets[1].cell(wb.worksheets[1].max_row, 3).value == 55350 + 999
        led2 = {**led, "261220-005": {"no": "261220-005", "title": "직접 결제", "pay": {"옥션": {"stage": "서류발송", "amount": 5000, "guess": True, "paid_at": "2026-12-20"}}}}
        assert day_rows("2026-12-20", led2) == rows and [r[4] for r in day_rows("2026-12-20", led2, True)] == ["261220-005"]
        ws = load_workbook(make_xlsx("2026-12-20", d, led2)).worksheets[0]
        assert ws.cell(4, 3).value == 55350 and ws.cell(7, 3).value == "확인 필요" and "5,000" in ws.cell(7, 2).value
        assert "합계 55,350원" in build_message("2026-12-20", rows, day_rows("2026-12-20", led2, True))[1]
        sent = []

        class Fake:
            @staticmethod
            def send_coolmessenger_message(to, title, body, attachments=None, send=True, **k):
                sent.append((to, title, body, attachments, send))
                return "[전송 완료] ok" if send else "[작성 완료 / 보내지 않음] ok"
        order_guard.CONFIG_DIR = Path(d)
        order_guard.save_cfg({**order_guard.DEFAULTS, "approver": "담당자A", "approver2": "담당자B"})
        assert send("2026-12-20", cool=Fake, ledger=led, out_dir=d) and sent[-1][0] == ["담당자A"] and sent[-1][3][0].endswith("카드사용_2026-12-20.xlsx")
        assert "55,350" in sent[-1][1] and "개인" not in sent[-1][2]
        order_guard.save_cfg({**order_guard.DEFAULTS, "approver": "담당자A", "approver2": "담당자B", "approver_away": True})
        assert send("2026-12-20", cool=Fake, ledger=led, out_dir=d) and sent[-1][0] == ["담당자B"], "자리 비움이면 제2 담당자"
        n = len(sent)
        assert send("2026-12-25", cool=Fake, ledger=led, out_dir=d) and len(sent) == n, "결제 없는 날은 보내지 않는다"
        assert send("2026-12-25", even_empty=True, cool=Fake, ledger=led, out_dir=d) and "결제 없음" in sent[-1][1]
        order_guard.save_cfg({**order_guard.DEFAULTS, "approver": "담당자A", "approver_away": True})
        assert order_guard.active_approver() == "담당자A", "제2 담당자가 없으면 자리 비움이어도 제1 담당자"
        # 승인 요청 무응답
        from datetime import timedelta
        order_guard.save_cfg({**order_guard.DEFAULTS, "approver": "담당자A", "unanswered_minutes": 20})
        now = datetime.now()
        order_guard.new_request("261220-009", 5000, "11st", now=now - timedelta(minutes=25))
        order_guard.new_request("261220-010", 5000, "11st", now=now - timedelta(minutes=5))
        assert order_guard.late_requests() == ["261220-009"], order_guard.late_requests()
        order_guard.mark_late("261220-009")
        assert order_guard.late_requests() == []
    print("카드 사용 기록 자체 시험 통과")


def main():
    if "--selftest" in sys.argv:
        return selftest()
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for n in ("만들기", "보내기"):
        s = sub.add_parser(n)
        s.add_argument("--날짜", default=date.today().isoformat())
        if n == "보내기":
            s.add_argument("--초안", action="store_true")
            s.add_argument("--없어도", action="store_true")
    s = sub.add_parser("예약"); s.add_argument("--시각")
    sub.add_parser("예약해제"); sub.add_parser("예약확인")
    a = ap.parse_args()
    if a.cmd == "만들기":
        rows = day_rows(a.날짜)
        print(f"{a.날짜} {len(rows)}건 · {sum(r[2] for r in rows):,}원 →", make_xlsx(a.날짜))
        return 0
    if a.cmd == "보내기":
        try:
            import contextlib
            import io
            said = io.StringIO()
            with contextlib.redirect_stdout(said):
                ok = bool(send(a.날짜, a.초안, a.없어도))
            err = (said.getvalue().strip().splitlines() or ["이유를 알 수 없음"])[-1]
            print(said.getvalue(), end="")
        except Exception as e:
            ok, err = False, type(e).__name__
        try:                                     # 예약(창 없음)으로 돌 때 실패를 나중에 볼 수 있게
            order_guard.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            with (order_guard.CONFIG_DIR / "order_daily.log").open("a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M} {a.날짜} " + ("보냄/대상 없음 확인" if ok else "안 보냄 " + err) + "\n")
        except Exception:
            pass
        return 0 if ok else 1
    if a.cmd == "예약":
        return schedule(a.시각)
    if a.cmd == "예약해제":
        return unschedule()
    return 0 if scheduled() else 1


if __name__ == "__main__":
    import order_errors
    sys.exit(order_errors.run("기타", main))
