# -*- coding: utf-8 -*-
"""결제가 끝난 건 — 품의서·견적서·결제영수증 3종 세트를 결제 담당자에게 쿨메신저로 보낸다.

  .\\.venv\\Scripts\\python.exe -X utf8 order_done.py <접수번호> --주문번호 <11번가 주문번호> [--초안]
  옥션은 --몰 auction --영수증파일 <PDF 경로>를 붙인다.
  직접 결제한 건은 --결제금액 <실제 결제 금액> [--결제일 2026-12-20] 을 붙이면 카드 사용 기록에 그대로 적힌다.
  (안 붙이면 견적 금액을 «확인 필요» 로 적고 카드 사용 합계에서 뺀다. 나중에 <접수번호> --몰 --결제금액 만 적어 다시 부르면 서류는 다시 보내지 않고 금액만 고친다)

  1) 접수함에서 품의서·견적서 PDF 를 받는다
  2) 열어 둔 11번가 크롬(order_pay.py 와 같은 창)에서 «결제영수증 출력» 을 PDF 로 저장한다
  3) 쿨메신저로 결제 담당자(order_guard 설정의 approver)에게 3개 파일 + 요약을 보낸다  (--초안: 보내지 않고 작성만)
  4) 견적서가 올라온 몰의 발송이 모두 끝나면 접수함에 «결제완료» 로 적는다.
  서류는 보냈는데 접수함 기록만 실패하면 종료 코드 3, 이 컴퓨터의 «보냄» 표시까지 실패하면 4 (둘 다 서류를 다시 보낼 필요가 없다).
  임시 파일은 끝나면 지운다. 결제 자체는 하지 않는다 — 결제는 사람이 끝낸 뒤에 부른다.
"""
import argparse
import base64
import re
import shutil
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import order_collect
import order_guard
import order_verify

def _cool_dir():
    """쿨메신저 도구 폴더: 키트 안의 «쿨메신저» → 환경변수 COOL_DIR → 바탕화면 «쿨메신저»"""
    import os
    for c in (Path(__file__).parent / "쿨메신저", os.environ.get("COOL_DIR"), Path.home() / "Desktop" / "쿨메신저"):
        if c and (Path(c) / "coolmessenger_mcp.py").exists():
            return Path(c)
    sys.exit("쿨메신저 도구 폴더(coolmessenger_mcp.py 가 있는 곳)를 찾지 못했습니다. 키트의 «쿨메신저» 폴더가 이 파일 옆에 있어야 합니다.")
LIST = ("https://buy.11st.co.kr/my11st/order/OrderList.tmall?pageNumber=1&shDateFrom={a}&shDateTo={b}"
        "&shPrdNm=&shOrdprdStat=%2C%2C%2C%2C&type=orderList2nd&ver=02")
MALLS = {"11st": ("11번가", "quote", "pdf"), "auction": ("옥션", "quote2", "xls")}
SENT_NOT_RECORDED, SENT_NOT_MARKED = 3, 4
NOT_RECORDED = ("잘못하신 게 아닙니다. 서류 3종은 보냈고, 접수함에 «결제완료» 를 적는 것만 실패했습니다. 잠시 뒤 «서류 3종 보내기» 에서 "
                "같은 접수번호로 [바로 보내기] 를 한 번 더 누르면 서류는 다시 가지 않고 기록만 다시 합니다.")


def _day(text):
    """«2026-12-20» 모양의, 오늘까지의 날짜만 받는다."""
    d = datetime.strptime(text, "%Y-%m-%d")
    if d.date() > date.today():
        raise ValueError(text)
    return d.strftime("%Y-%m-%d")


def _order_day(order_no, today=None):
    """11번가 주문번호 앞 8자리가 최근 60일 안의 날짜면 그날(주문한 날), 아니면 None."""
    today = today or date.today()
    try:
        d = datetime.strptime((order_no or "")[:8], "%Y%m%d").date()
    except ValueError:
        return None
    return d.isoformat() if timedelta(0) <= today - d <= timedelta(days=60) else None


def _record_sent(no, mall, total, order_no=None, paid=None, paid_day=None, title=None):
    """카드 사용 기록(장부)에 적는다. 11번가는 결제 화면에서 이미 «결제완료» 가 적혀 있을 수 있다 (금액 유지).
    직접 결제한 건은 여기서 처음 적는다 — 실제 금액을 모르면 견적 금액을 «확인 필요» 로 적어 합계에서 뺀다."""
    import order_report
    day = paid_day or _order_day(order_no if mall == "11st" else None)
    if day == date.today().isoformat():
        day = None                                          # 오늘이면 시각까지 적는다
    order_report.record_pay(no, mall, "결제완료", paid or total, fallback=not paid, paid_at=day)
    order_report.record_pay(no, mall, "서류발송", paid or total, fallback=True)
    if paid or paid_day:
        order_report.confirm_pay(no, mall, paid, paid_day)
    order_report.fill_title(no, title)


def save_receipt(order_no, out_pdf):
    """11번가 주문목록 → 해당 주문 상세보기 → «결제영수증 출력» 팝업을 PDF 로 저장 (읽기만, 아무것도 안 바꾼다)."""
    from playwright.sync_api import sync_playwright
    import order_pay
    order_pay.ensure_chrome()
    with sync_playwright() as p:
        br = p.chromium.connect_over_cdp(f"http://127.0.0.1:{order_pay.PORT}")
        ctx = br.contexts[0]
        ctx.add_init_script("window.print = () => {}")          # 영수증 창이 인쇄창을 띄우지 못하게
        page = ctx.new_page()
        try:
            a = (date.today() - timedelta(days=60)).strftime("%Y%m%d")
            page.goto(LIST.format(a=a, b=date.today().strftime("%Y%m%d")), wait_until="domcontentloaded")
            page.wait_for_timeout(3000)
            clicked = page.evaluate("""(no) => {
                const t = document.querySelectorAll('table')[1]; if (!t) return false;
                for (const tr of t.querySelectorAll('tbody tr')) {
                    const td = tr.querySelector('td.first');
                    if (td && td.innerText.replace(/\\D/g,'').includes(no)) {
                        const a = [...td.querySelectorAll('a')].find(x => /상세보기/.test(x.innerText));
                        if (a) { a.click(); return true; }
                    }
                }
                return false; }""", order_no)
            if not clicked:
                raise RuntimeError("주문목록에서 그 주문번호를 찾지 못했습니다 (60일 안의 주문만 찾습니다)")
            page.wait_for_load_state("domcontentloaded")
            page.wait_for_timeout(2500)
            with ctx.expect_page(timeout=15000) as pop:
                page.evaluate(f"goOrderReceipt('{order_no}')")
            rp = pop.value
            rp.wait_for_load_state("load")
            rp.wait_for_timeout(1500)
            cdp = ctx.new_cdp_session(rp)
            data = cdp.send("Page.printToPDF", {"printBackground": True, "preferCSSPageSize": False})["data"]
            Path(out_pdf).write_bytes(base64.b64decode(data))
            rp.close()
        finally:
            page.close()


def send_cool(to, title, body, files, send):
    sys.path.insert(0, str(_cool_dir()))
    import coolmessenger_mcp as cm
    return cm.send_coolmessenger_message([to], title, body, attachments=[str(f) for f in files], send=send)


def _download(no, kind):
    out = order_collect.call(action="file", no=no, kind=kind)
    return base64.b64decode(out["data"], validate=True)


def _quotes(no):
    quotes = {}
    for mall, (_, kind, _) in MALLS.items():
        try:
            quotes[mall] = _download(no, kind)
        except order_collect.AttachmentMissing:
            continue
    return quotes


def _finish(no, needed):
    remaining = needed - order_guard.mall_done_set(no)
    if remaining:
        names = "·".join(name for mall, (name, _, _) in MALLS.items() if mall in remaining)
        print(f"아직 {names} 결제가 남았습니다.")
        return
    order_collect.call(action="status", no=no, status="결제완료", note="")
    print("접수함에 «결제완료»로 적었습니다.")
    try:
        import order_teacher
        if order_teacher.add_event(no, "결제완료"):
            print("접수한 선생님께 보낼 «결제 완료» 알림을 대기열에 넣었습니다 (order_teacher.py 알림 으로 보냅니다).")
    except Exception:
        pass


def _fix_record(a):
    """서류를 이미 보낸 건: 다시 보내지 않고 카드 사용 기록을 고치고, 접수함에 아직 안 적혔으면 적는다. 주문번호·영수증은 필요 없다."""
    print("서류 3종은 이미 보낸 건입니다. 다시 보내지 않고 기록만 확인합니다.")
    if a.결제금액 or a.결제일:
        import order_report
        ok = order_report.confirm_pay(a.접수번호, a.몰, a.결제금액, a.결제일)
        if not ok and a.결제금액:                            # 보낼 때 장부에 못 적은 건은 지금 새로 적는다
            _record_sent(a.접수번호, a.몰, None, a.주문번호, a.결제금액, a.결제일)
            ok = True
        print("카드 사용 기록을 고쳤습니다." if ok else "이 컴퓨터에 결제 기록이 없습니다. 실제 결제 금액도 함께 적어 주세요.")
    try:
        if any(x["no"] == a.접수번호 for x in order_collect.call(action="list")["list"]):      # 끝난 건은 목록에 없다 — 끝난 시각을 바꾸지 않는다
            _finish(a.접수번호, set(_quotes(a.접수번호)) | {a.몰})
    except Exception:
        print(NOT_RECORDED)
        return SENT_NOT_RECORDED
    return 0


def _title(punui_pdf, no):
    """장부에 품의명이 없는 건(검증 때 저장 실패)만 품의서에서 품의명을 읽는다."""
    import order_report
    if (order_report._read().get(str(no)) or {}).get("title"):
        return None
    try:
        return order_verify.parse_punui(str(punui_pdf)).get("품의명")
    except Exception:
        return None


def selftest():
    from unittest.mock import patch
    import order_report
    import order_teacher
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        order_guard.CONFIG_DIR = order_report.CONFIG_DIR = order_teacher.CONFIG_DIR = base
        order_report.LEDGER, order_teacher.QUEUE = base / "l.jsonl", base / "q.json"
        order_guard.save_cfg({**order_guard.DEFAULTS, "approver": "담당자A"})
        today = date(2027, 1, 1)
        assert _order_day("20261230123456789", today) == "2026-12-30" and _order_day("20261001123456789", today) is None
        assert _order_day("99999999123456789", today) is None and _order_day("20270102123456789", today) is None
        no, sends, fail, closed = "261220-001", [], [False], []
        punui = {"품의금액": 10000, "합계": 10000, "쪽수": 1, "최종결재일": "2026-12-20", "품의명": "가상 품의"}
        order_report.record(no, {"판정": "통과", "주의": [], "반려사유": []}, punui, {"줄": [{"몰": "옥션"}], "총합계": 10000})
        order_teacher.enqueue(no, "홍길동", "검증통과")
        pdf = base / "r.pdf"
        pdf.write_bytes(b"%PDF-1.4 test")

        def call(**r):
            if r["action"] == "file":
                if r["kind"] == "quote":
                    raise order_collect.AttachmentMissing("없음")
                return {"data": base64.b64encode(b"x").decode()}
            if fail[0]:
                raise OSError("연결 안 됨")
            if r["action"] == "list":
                return {"list": [] if closed else [{"no": no}]}
            closed.append(r["status"])
            return {}

        def go(*extra, file=("--영수증파일", str(pdf))):
            with patch.object(sys, "argv", ["order_done.py", no, "--몰", "auction", *file, *extra]):
                return main()
        alerts = lambda: [v["kind"] for v in order_teacher._load()[no]["events"]].count("결제완료")
        with patch.object(order_collect, "call", call), patch.object(order_teacher, "bad_recipient", lambda n: ""), \
             patch.object(order_verify, "parse_quote_auction", lambda p: {"총합계": 10000}), \
             patch.dict(globals(), {"send_cool": lambda *x, **k: sends.append(1) or "[전송 완료] ok"}):
            fail[0] = True
            assert go() == SENT_NOT_RECORDED and len(sends) == 1                       # 서류는 갔고 접수함 기록만 실패
            pay = order_report._read()[no]["pay"]["옥션"]
            assert pay["guess"] and pay["stage"] == "서류발송", pay                     # 견적 금액은 «확인 필요»
            fail[0] = False
            assert go("--결제금액", "9000", "--결제일", "2026-04-30", file=()) == 0 and len(sends) == 1   # 영수증 없이, 다시 보내지 않고 기록만
            pay = order_report._read()[no]["pay"]["옥션"]
            assert pay["amount"] == 9000 and pay["paid_at"] == "2026-04-30" and "guess" not in pay, pay
            assert alerts() == 1 and go() == 0 and alerts() == 1 and closed == ["결제완료"]  # 완료 알림은 한 번만, 끝난 시각도 그대로
            order_report.LEDGER.unlink()
            assert go("--결제금액", "8000", file=()) == 0 and order_report._read()[no]["pay"]["옥션"]["amount"] == 8000   # 장부에 없던 건도 적는다
            with patch.object(order_guard, "mall_done_set", lambda n: set()), \
                 patch.object(order_guard, "mark_mall_done", side_effect=OSError("잠김")):
                assert go() == SENT_NOT_MARKED
    print("서류 3종 발송 자체 시험 통과")


def main():
    if "--selftest" in sys.argv:
        return selftest()
    ap = argparse.ArgumentParser()
    ap.add_argument("접수번호")
    ap.add_argument("--몰", choices=MALLS, default="11st")
    ap.add_argument("--주문번호")
    ap.add_argument("--영수증파일", type=Path)
    ap.add_argument("--초안", action="store_true", help="쿨메신저에 보내지 않고 작성만")
    ap.add_argument("--결제금액", type=int, help="직접 결제한 건의 실제 결제 금액")
    ap.add_argument("--결제일", type=_day, help="직접 결제한 날 (예: 2026-12-20)")
    a = ap.parse_args()
    if a.결제금액 is not None and a.결제금액 <= 0:
        ap.error("잘못하신 게 아닙니다. 실제 결제 금액을 숫자로 적어 주세요.")
    if not a.초안 and a.몰 in order_guard.mall_done_set(a.접수번호):
        return _fix_record(a)
    if a.몰 == "11st" and not re.fullmatch(r"\d{12,20}", a.주문번호 or ""):
        ap.error("잘못하신 게 아닙니다. 11번가 주문번호를 숫자 12~20자리로 적어 주세요.")
    if a.몰 == "auction" and a.영수증파일 is None:
        ap.error("잘못하신 게 아닙니다. 옥션 결제영수증을 PDF로 저장한 뒤 --영수증파일에 경로를 적어 주세요.")
    to = order_guard.active_approver()
    if not to:
        sys.exit("결제 담당자가 설정되지 않았습니다 (order_guard.json 의 approver).")
    import order_teacher
    bad = order_teacher.bad_recipient(to)
    if bad:
        sys.exit(f"잘못하신 게 아닙니다. 결제 담당자 칸을 다시 확인해 주세요 — {bad}. 위젯의 «결제 담당자» 에 쿨메신저 표시 이름 한 사람만 넣고 [저장] 하세요.")
    receipt = None
    if a.몰 == "auction":
        try:
            if a.영수증파일.suffix.lower() == ".pdf":
                receipt = a.영수증파일.read_bytes()
        except OSError:
            pass
        if not receipt or not receipt.startswith(b"%PDF-"):
            sys.exit("잘못하신 게 아닙니다. 옥션 결제영수증 PDF를 열 수 없습니다. 파일을 확인해 주세요.")
    name, _, ext = MALLS[a.몰]
    step = "접수함의 견적서 확인"
    sent = False                                            # 서류가 이미 간 뒤의 실패는 «발송 실패» 로 말하지 않는다
    try:
        quotes = _quotes(a.접수번호)
        if a.몰 not in quotes:
            sys.exit(f"잘못하신 게 아닙니다. 접수함에 {name} 견적서가 없습니다.")
        for old in Path(tempfile.gettempdir()).glob("kitdone_*"):      # 지난번에 다른 프로그램이 잡고 있어 못 지운 서류
            if old.stat().st_mtime < time.time() - 3600:               # 지금 다른 창에서 보내는 중인 서류는 두고
                shutil.rmtree(old, ignore_errors=True)
        with tempfile.TemporaryDirectory(prefix="kitdone_", ignore_cleanup_errors=True) as directory:      # 서류를 보낸 뒤 못 지웠다고 실패로 말하지 않는다
            tmp = Path(directory)
            pp, qp, rc = (tmp / "1_지출품의서.pdf", tmp / f"2_견적서.{ext}", tmp / "3_결제영수증.pdf")
            step = "첨부 서류 준비"
            pp.write_bytes(_download(a.접수번호, "punui"))
            qp.write_bytes(quotes[a.몰])
            if a.몰 == "11st":
                save_receipt(a.주문번호, rc)
                q = order_verify.parse_quote(str(qp))
            else:
                rc.write_bytes(receipt)
                q = order_verify.parse_quote_auction(str(qp))
            total = q.get("총합계") or q.get("합계")
            title = f"[결제 완료] {a.접수번호} {name} 서류 3종"
            body = title + "\n첨부: 지출품의서 · 견적서 · 결제영수증 (3종)"
            if total:
                body += f"\n견적서 총액 {total:,}원\n영수증의 결제금액이 견적서 총액과 같은지 확인해 주세요."
            step = "쿨메신저 확인"
            result = send_cool(to, title, body, [pp, qp, rc], send=not a.초안)
            prefix = "[작성 완료 / 보내지 않음]" if a.초안 else "[전송 완료]"
            if not isinstance(result, str) or not result.startswith(prefix) or "실패" in result:
                sys.exit("잘못하신 게 아닙니다. 쿨메신저에서 완료를 확인하지 못했습니다. 전송 내역을 확인해 주세요.")
            if a.초안:
                print("쿨메신저에 초안을 작성했습니다.")
                return 0
            sent, step = True, "발송 완료 기록"
            order_guard.settle(a.접수번호, a.몰)        # 직접 결제한 건의 남은 승인 정리 (다시 결제되지 않게, 하루 한도에는 남게)
            order_guard.mark_mall_done(a.접수번호, a.몰)
            step = "접수함 상태 기록"
            try:
                _record_sent(a.접수번호, a.몰, total, a.주문번호, a.결제금액, a.결제일, _title(pp, a.접수번호))
            except Exception:
                print("카드 사용 기록에 적지 못했습니다 — 서류는 보냈습니다. 현황 보고서에서 이 건을 확인해 주세요.")
        _finish(a.접수번호, set(quotes))
    except Exception as e:
        if sent and step == "발송 완료 기록":
            print("잘못하신 게 아닙니다. 서류 3종은 보냈지만 이 컴퓨터에 «보냄» 표시를 남기지 못했습니다. 서류를 다시 보내지 말고, 접수 시트의 상태를 «결제완료» 로 바꿔 주세요.")
            return SENT_NOT_MARKED
        if sent:
            print(NOT_RECORDED)
            return SENT_NOT_RECORDED
        why = f" ({e})" if type(e) is RuntimeError else ""      # 우리가 적은 안내 문구만 보여 준다
        sys.exit(f"잘못하신 게 아닙니다. {step} 중 문제가 생겼습니다{why}. 쿨메신저와 접수함을 확인해 주세요.")
    return 0


if __name__ == "__main__":
    import order_errors
    sys.exit(order_errors.run("서류발송", main))
