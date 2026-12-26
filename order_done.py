# -*- coding: utf-8 -*-
"""결제가 끝난 건 — 품의서·견적서·결제영수증 3종 세트를 결제 담당자에게 쿨메신저로 보낸다.

  .\\.venv\\Scripts\\python.exe -X utf8 order_done.py <접수번호> --주문번호 <11번가 주문번호> [--초안]
  옥션은 --몰 auction --영수증파일 <PDF 경로>를 붙인다.

  1) 접수함에서 품의서·견적서 PDF 를 받는다
  2) 열어 둔 11번가 크롬(order_pay.py 와 같은 창)에서 «결제영수증 출력» 을 PDF 로 저장한다
  3) 쿨메신저로 결제 담당자(order_guard 설정의 approver)에게 3개 파일 + 요약을 보낸다  (--초안: 보내지 않고 작성만)
  4) 견적서가 올라온 몰의 발송이 모두 끝나면 접수함에 «결제완료» 로 적는다.
  임시 파일은 끝나면 지운다. 결제 자체는 하지 않는다 — 결제는 사람이 끝낸 뒤에 부른다.
"""
import argparse
import base64
import re
import sys
import tempfile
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


def save_receipt(order_no, out_pdf):
    """11번가 주문목록 → 해당 주문 상세보기 → «결제영수증 출력» 팝업을 PDF 로 저장 (읽기만, 아무것도 안 바꾼다)."""
    from datetime import date, timedelta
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("접수번호")
    ap.add_argument("--몰", choices=MALLS, default="11st")
    ap.add_argument("--주문번호")
    ap.add_argument("--영수증파일", type=Path)
    ap.add_argument("--초안", action="store_true", help="쿨메신저에 보내지 않고 작성만")
    a = ap.parse_args()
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
    try:
        quotes = _quotes(a.접수번호)
        if a.몰 not in quotes:
            sys.exit(f"잘못하신 게 아닙니다. 접수함에 {name} 견적서가 없습니다.")
        if not a.초안 and a.몰 in order_guard.mall_done_set(a.접수번호):
            step = "접수함 상태 기록"
            _finish(a.접수번호, set(quotes))
            return 0
        with tempfile.TemporaryDirectory(prefix="done_") as directory:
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
            step = "발송 완료 기록"
            order_guard.settle(a.접수번호, a.몰)        # 직접 결제한 건의 남은 승인 정리 (다시 결제되지 않게, 하루 한도에는 남게)
            order_guard.mark_mall_done(a.접수번호, a.몰)
            try:
                import order_report
                # 11번가는 결제 화면에서 이미 «결제완료» 가 적혀 있을 수 있다 (금액 유지). 옥션·직접 결제는 여기서 처음 적는다
                # total 은 견적서 총합계(짐작값)다 — 이미 적힌 실제 결제 금액이 없을 때만 쓴다
                order_report.record_pay(a.접수번호, a.몰, "결제완료", total, fallback=True)
                order_report.record_pay(a.접수번호, a.몰, "서류발송", total, fallback=True)
            except Exception:
                pass
        step = "접수함 상태 기록"
        _finish(a.접수번호, set(quotes))
    except Exception as e:
        why = f" ({e})" if type(e) is RuntimeError else ""      # 우리가 적은 안내 문구만 보여 준다
        sys.exit(f"잘못하신 게 아닙니다. {step} 중 문제가 생겼습니다{why}. 쿨메신저와 접수함을 확인해 주세요.")
    return 0


if __name__ == "__main__":
    import order_errors
    sys.exit(order_errors.run("서류발송", main))
