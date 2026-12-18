# -*- coding: utf-8 -*-
"""결제가 끝난 건 — 품의서·견적서·결제영수증 3종 세트를 결제 담당자에게 쿨메신저로 보낸다.

  .\\.venv\\Scripts\\python.exe -X utf8 order_done.py <접수번호> --주문번호 <11번가 주문번호> [--초안]

  1) 접수함에서 품의서·견적서 PDF 를 받는다
  2) 열어 둔 11번가 크롬(order_pay.py 와 같은 창)에서 «결제영수증 출력» 을 PDF 로 저장한다
  3) 쿨메신저로 결제 담당자(order_guard 설정의 approver)에게 3개 파일 + 요약을 보낸다  (--초안: 보내지 않고 작성만)
  4) 접수함에 «결제완료» 로 적는다 (7일 뒤 파일·이름·전화번호가 지워진다)  (--초안이면 이 단계도 건너뜀)
  임시 파일은 끝나면 지운다. 결제 자체는 하지 않는다 — 결제는 사람이 끝낸 뒤에 부른다.
"""
import argparse
import base64
import json
import re
import shutil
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("접수번호")
    ap.add_argument("--주문번호", required=True)
    ap.add_argument("--초안", action="store_true", help="쿨메신저에 보내지 않고 작성만")
    a = ap.parse_args()
    if not re.fullmatch(r"\d{12,20}", a.주문번호):
        sys.exit("주문번호는 숫자 12~20자리입니다.")
    to = order_guard._cfg()["approver"]
    if not to:
        sys.exit("결제 담당자가 설정되지 않았습니다 (order_guard.json 의 approver).")
    tmp = Path(tempfile.mkdtemp(prefix="done_"))
    try:
        files = []
        for kind, label in (("punui", "1_지출품의서"), ("quote", "2_견적서")):
            f = tmp / f"{a.접수번호}_{label}.pdf"
            f.write_bytes(base64.b64decode(order_collect.call(action="file", no=a.접수번호, kind=kind)["data"]))
            files.append(f)
        rc = tmp / f"{a.접수번호}_3_결제영수증.pdf"
        save_receipt(a.주문번호, rc)
        files.append(rc)
        q = order_verify.parse_quote(str(files[1]))
        total = q.get("총합계") or q.get("합계")
        body = (f"[결제 완료] {a.접수번호}\n견적서 총액 {total:,}원\n"
                "첨부: 지출품의서 · 견적서 · 결제영수증 (3종)\n영수증의 결제금액이 견적서 총액과 같은지 확인해 주세요."
                if total else f"[결제 완료] {a.접수번호}\n첨부: 지출품의서 · 견적서 · 결제영수증 (3종)")
        res = send_cool(to, f"[결제 완료] {a.접수번호} 서류 3종", body, files, send=not a.초안)
        print(res)
        if not a.초안:
            order_collect.call(action="status", no=a.접수번호, status="결제완료", note="")
            print("접수함에 «결제완료» 로 적었습니다.")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
