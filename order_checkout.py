# -*- coding: utf-8 -*-
"""승인된 한 건의 결제를 끝까지 진행한다 — 두 가지 방식 (위젯 «결제 방식» 에서 고른다, 설정 pay_mode).

  manual  사람이 입력: 이 프로그램은 [결제하기] → 페이북 팝업 → [기타 결제] → [인증서 등록/결제] 까지 가서 멈춘다.
          «일반결제(ISP)» 창의 인증서 선택·결제비밀번호·[결제진행] 은 사람이 하고, 이 프로그램은 주문이 끝나길 기다려 결과를 모은다.
          (은행 보안 프로그램/가상키패드 창이어도 이 방식은 된다)
  web     자동 입력: ISP 창이 «웹 화면» 일 때만. 첫 번째 인증서를 고르고, 결제비밀번호를 칸에 넣고 [결제진행].
          비밀번호는 위젯 «결제 비밀번호 저장…»(order_secret.py)으로 이 PC 의 keyring 에 보관해 둔 값을 쓴다 (나이스 인증서와 같은 방식).
          보관해 둔 값이 없으면 이 창에서 묻는다 (글자가 안 보인다, 저장하지 않는다).

  .\\.venv\\Scripts\\python.exe -X utf8 order_checkout.py --최근승인            연습: 어디까지 갈지 보여 주기만 한다 (아무것도 안 누름)
  .\\.venv\\Scripts\\python.exe -X utf8 order_checkout.py --최근승인 --실결제    진짜 진행 (아래 문턱을 다 넘어야 한다)
      (자동 입력 방식은 order_secret.py 로 보관해 둔 비밀번호를 쓴다. 없으면 이 창에서 묻는다. --자동 이면 묻지 않고 멈춘다)
      --접수번호 261218-001 --금액 98400      최근승인 대신 직접 지정 (승인이 있어야 한다)
      --방식 manual|web                       설정 대신 이번만 지정
      --끝나면발송                            결제가 끝나면 order_done.py 로 3종 서류를 쿨메신저로 보낸다

문턱 (하나라도 아니면 멈춘다):
  ① order_guard 에 «진행» 승인이 있고(미사용·유효 시간 안) ② 주문서 화면의 결제 금액 == 승인 금액
  ③ 설정 allow_real_pay 가 켜져 있고(위젯) ④ --실결제 를 직접 붙였다  ⑤ 일시정지가 아니다
승인은 한 번 쓰면 사용 처리된다 (같은 승인으로 두 번 결제되지 않는다).

★ 화면 글자(버튼·칸)는 2026-12-18 캡처 기준 추정이다. 실제 인증서로 연습(--실결제 없이)해서 어디서 멈추는지 먼저 본다.
   맞지 않는 칸은 order_checkout_selectors.json (설정 폴더) 로 고친다 — 코드를 고칠 필요 없다.
"""
import argparse
import getpass
import json
import re
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

import order_guard
import order_pay
import order_secret

SEL = {   # 눈에 보이는 글자 기준(바뀌어도 덜 깨진다). 맞지 않으면 설정 폴더의 order_checkout_selectors.json 으로 덮어쓴다
    "pay_button": "#btnAccount",
    "other_pay": "text=기타 결제",
    "cert_pay": "text=인증서 등록/결제",
    "isp_first": "",          # 비우면 ISP 목록의 첫 항목을 글자 기준으로 찾는다 — 실제 화면 확인 뒤 채운다
    "password": "input[type=password]",
    "go": "text=결제진행",
    "done_text": ["주문이 완료", "주문완료", "결제가 완료", "결제완료"],
}


def _sel():
    s = dict(SEL)
    p = order_pay.CONFIG_DIR / "order_checkout_selectors.json"
    if p.exists():
        s.update(json.loads(p.read_text(encoding="utf-8")))
    return s


def _step(msg):
    print("▶", msg, flush=True)


def _frames_find(page, selector, timeout=20):
    """페이지와 그 안 프레임들에서 보이는 첫 요소를 찾는다"""
    end = time.time() + timeout
    while time.time() < end:
        if page.is_closed():           # 팝업이 닫히며 ISP 창으로 넘어갔다 — 오류로 끝내지 않고 완료 화면을 기다리게 한다
            return None
        for fr in page.frames:
            try:
                loc = fr.locator(selector).first
                if loc.count() and loc.is_visible():
                    return loc
            except Exception:
                pass
        try:
            page.wait_for_timeout(500)
        except Exception:
            return None
    return None


def _order_page(ctx):
    return next((p for p in ctx.pages if "OrderInfoAction" in p.url or "pay/Order" in p.url), None)


def _page_total(page):
    t = page.locator("#btnAccount").first.inner_text()
    m = re.search(r"([\d,]+)\s*원", t)
    return int(m.group(1).replace(",", "")) if m else None


def _open_sheet(no):
    """열려 있는 주문서를 살핀다 → "reuse"(이 접수의 주문서 하나) · "busy"(결제창이 떠 있음) · "open"(새로 열어야 함)"""
    order_pay.ensure_chrome()
    with sync_playwright() as p:
        ctx = p.chromium.connect_over_cdp(f"http://127.0.0.1:{order_pay.PORT}").contexts[0]
        if order_pay.payment_window_open(ctx):
            return "busy"
        pages = [x for x in ctx.pages if order_pay.is_order_page(x.url)]
        if len(pages) == 1 and order_pay.page_tag(pages[0]) == no:
            return "reuse"
        order_pay.leave_order_pages(ctx, order_pay.CART)      # 다른 건(또는 모르는) 주문서는 쓰지 않는다
        return "open"


def prepare_order_page(no):
    """이 접수의 주문서가 열려 있으면 그대로 쓰고, 아니면 order_pay.py 로 새로 연다."""
    state = _open_sheet(no)
    if state == "reuse":
        _step("이미 열려 있는 이 접수의 주문서를 씁니다")
        return True
    if state == "busy":
        _step("결제창(ISP)이 떠 있습니다. 그 창을 끝내거나 닫은 뒤 다시 눌러 주세요")
        return False
    _step("주문서를 먼저 엽니다")
    return subprocess.run([sys.executable, "-X", "utf8", str(Path(__file__).with_name("order_pay.py")), no, "--이어서"]).returncode == 0


def checkout(no, amount, mode, real, wait_min=10, unattended=False):
    res = {"금액": amount, "방식": mode, "실결제": real, "결과": "", "주문번호": None}
    if real and order_guard.is_practice(no):
        res["결과"] = "연습 접수는 실제로 결제할 수 없습니다."
        return res
    sel = _sel()
    order_pay.ensure_chrome()
    with sync_playwright() as p:
        br = p.chromium.connect_over_cdp(f"http://127.0.0.1:{order_pay.PORT}")
        ctx = br.contexts[0]
        if sum("OrderInfoAction" in p.url or "pay/Order" in p.url for p in ctx.pages) > 1:
            res["결과"] = "주문서 화면이 두 개 이상 열려 있어 멈춥니다 — 결제할 주문서 하나만 남기고 닫아 주세요"
            return res
        page = _order_page(ctx)
        if not page:
            res["결과"] = "주문서 화면이 없습니다 — 먼저 order_pay.py 로 주문서를 준비하세요"
            return res
        tag = order_pay.page_tag(page)
        if real and not tag:
            res["결과"] = "어느 접수의 주문서인지 확인할 수 없어 멈춥니다 — 그 탭을 닫고 다시 눌러 주세요"
            return res
        if tag and tag != no:
            res["결과"] = f"열려 있는 주문서는 다른 접수({tag})의 것이라 멈춥니다 — 그 탭을 닫고 다시 하세요"
            return res
        total = _page_total(page)
        _step(f"주문서 결제 금액 {total:,}원 / 승인 금액 {amount:,}원" if total else "주문서 금액을 읽지 못했습니다")
        if total != amount:
            res["결과"] = "주문서 금액과 승인 금액이 다릅니다 — 멈춥니다. 전에 열어 둔 주문서라면 그 탭을 닫고 다시 하세요. 새로 연 주문서인데도 다르면 새 승인이 필요합니다"
            return res
        if not real:
            _step(f"[연습] 이대로면: [결제하기] → 페이북 팝업 → [기타 결제] → [인증서 등록/결제] → "
                  + ("ISP 첫 인증서 선택 → 비밀번호(CMD 입력) → [결제진행]" if mode == "web"
                     else "여기서 멈추고 사람이 인증서·비밀번호·[결제진행]") + " 을 합니다. 아무것도 누르지 않았습니다.")
            res["결과"] = "연습 완료"
            return res
        pw = None
        if mode == "web":
            pw = order_secret.get()                       # 위젯 «결제 비밀번호 저장…» 으로 보관해 둔 값 (화면·로그에 안 찍는다)
            if pw:
                _step("보관된 결제 비밀번호를 사용합니다")
            elif unattended:
                res["결과"] = "저장된 결제 비밀번호가 없어 멈춥니다 — 위젯의 «결제 비밀번호 저장…» 으로 먼저 저장하세요"
                return res
            else:
                pw = getpass.getpass("결제비밀번호 (글자가 안 보입니다, 저장하지 않습니다): ")
            if not pw:
                res["결과"] = "비밀번호가 비어 있어 멈춥니다"
                return res
        order_url = page.url
        before = page.locator("body").inner_text(timeout=3000)
        if unattended and order_guard.auto_pay_blocker(None, order_secret.exists()):
            res["결과"] = "그 사이 «자동 결제» 설정이 꺼지거나 바뀌어 멈춥니다 — 아무것도 누르지 않았습니다"
            return res
        if not order_guard.consume_approval(no, amount, mall="11st", require_real_pay=True):
            st = order_guard.pay_state(no, "11st")
            res["결과"] = "결제하지 않았습니다. " + order_guard.PAY_WHY[st] if st else "결제할 수 없습니다. 위젯의 실결제 허용, 일시정지, 11번가 승인과 한도를 확인해 주세요."
            return res
        _step("[결제하기] 누름")
        with ctx.expect_page(timeout=30000) as pop:
            page.locator(sel["pay_button"]).first.click()
        pay = pop.value
        pay.wait_for_load_state("domcontentloaded")
        for label, key in (("기타 결제", "other_pay"), ("인증서 등록/결제", "cert_pay")):
            el = None if pay.is_closed() else _frames_find(pay, sel[key], 30)
            if not el and pay.is_closed():      # 팝업이 먼저 닫히며 ISP 창으로 넘어갔다 — 아래 ISP 입력으로 이어 간다
                break
            if not el:                  # 끝내지 않고 아래에서 기다린다 — 사람이 마저 결제해도 기록·서류 발송이 이어지게
                _step(f"«{label}» 를 찾지 못했습니다 — 지금 화면에서 사람이 이어서 하세요 (기다리는 중)")
                pw, mode = None, "done"
                break
            _step(f"«{label}» 누름")
            try:
                el.click()
                time.sleep(1.5)
            except Exception:
                break                   # 창이 닫히며 ISP 창으로 넘어간 경우
        if mode == "web":
            import order_checkout_auction
            if order_checkout_auction.wait_isp(lambda: _frames_find(pay, sel["password"], 0.5)):        # «일반결제(ISP)» 가 별도 프로그램(VPWallet) 창이면 브라우저가 아니라 윈도우 창으로 입력한다 (2026-12-20 실측)
                import order_isp
                _step("일반결제(ISP) 창은 별도 프로그램 창입니다 — 윈도우 창으로 비밀번호를 입력합니다")
                ok_, why_ = order_isp.auto_pay(amount, pw)
                pw = None
                _step(why_ + (" (기다리는 중)" if ok_ else " — 사람이 이어서 하세요 (기다리는 중)"))
                mode = "done"
        if mode == "web":
            if sel["isp_first"]:
                el = _frames_find(pay, sel["isp_first"], 20)
                if el:
                    _step("첫 번째 인증서 선택")
                    el.click()
            box = _frames_find(pay, sel["password"], 20)
            if not box:                                   # 멈추고 끝내지 않고, 사람이 이어서 끝낼 때까지 기다려 결과를 모은다
                _step("비밀번호 칸을 찾지 못했습니다(보안 키패드일 수 있음) — 사람이 이어서 하세요 (기다리는 중)")
                pw = None
            elif not order_checkout_auction.shows_amount([pay], amount):
                _step(order_checkout_auction.NO_AMOUNT + " (기다리는 중)")
                pw = None
            else:
                box.click()
                box.type(pw, delay=80)
                pw = None
                go = _frames_find(pay, sel["go"], 10)
                if not go:
                    _step("[결제진행] 을 찾지 못했습니다 — 사람이 이어서 하세요 (기다리는 중)")
                else:
                    _step("[결제진행] 누름")
                    go.click()
        elif mode == "manual":
            _step("«일반결제(ISP)» 창에서 인증서 선택 · 결제비밀번호 · [결제진행] 을 사람이 하세요 (기다리는 중)")
        end = time.time() + wait_min * 60
        while time.time() < end:
            if page.is_closed():
                break
            try:
                body = page.locator("body").inner_text(timeout=3000)
                if (page.url != order_url and not page.locator(sel["pay_button"]).first.is_visible()
                        and any(t in body and t not in before for t in sel["done_text"])):
                    m = re.search(r"주문번호\D{0,10}(\d{12,20})", body)
                    res["주문번호"] = m.group(1) if m else None
                    res["결과"] = "결제 완료" + ("" if m else " (주문번호를 못 읽음 — 주문내역에서 확인)")
                    return res
            except Exception:
                pass
            time.sleep(3)
        res["결과"] = f"{wait_min}분 안에 완료 화면을 확인하지 못했습니다 — 11번가 주문내역에서 결제됐는지 먼저 확인하세요 (확인 전에는 이 건을 다시 결제하지 않습니다)"
        return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--최근승인", action="store_true")
    ap.add_argument("--접수번호")
    ap.add_argument("--금액", type=int)
    ap.add_argument("--방식", choices=["manual", "web"])
    ap.add_argument("--실결제", action="store_true")
    ap.add_argument("--끝나면발송", action="store_true")
    ap.add_argument("--주문서준비", action="store_true", help="주문서가 없으면 order_pay.py 로 먼저 연다")
    ap.add_argument("--자동", action="store_true", help="사람 없이 도는 자동 결제용 — 보관된 비밀번호가 없으면 묻지 않고 멈춘다")
    a = ap.parse_args()
    if a.최근승인:
        ap_ = order_guard.latest_approval(mall="11st")
        if not ap_:
            sys.exit("쓸 수 있는 «진행» 승인이 없습니다 (없거나 유효 시간이 지났습니다).")
        a.접수번호, a.금액 = ap_["no"], ap_["amount"]
    if not (a.접수번호 and a.금액):
        ap.error("--최근승인 또는 --접수번호 와 --금액 이 필요합니다")
    mode = a.방식 or order_guard._cfg()["pay_mode"]
    st = order_guard.pay_state(a.접수번호, "11st") if a.실결제 else None
    if st:                                     # 결제됐는지 사람이 확인하기 전에는 주문서도 새로 열지 않는다
        print("결제하지 않았습니다. " + order_guard.PAY_WHY[st])
        return 1
    with order_pay.checkout_lock() as free:
        if not free:
            print(order_pay.BUSY)
            return 1
        if a.주문서준비 and not prepare_order_page(a.접수번호):
            print("주문서를 열지 못해 멈춥니다 — 아무것도 결제하지 않았습니다. 위에 적힌 이유를 확인해 주세요.")
            return 1
        res = checkout(a.접수번호, a.금액, mode, a.실결제, unattended=a.자동)
    print(res["결과"])
    if res["결과"].startswith("결제 완료"):
        try:
            order_guard.set_pay_state(a.접수번호, "11st", "paid")
        except Exception:                      # 못 적어도 «결과 모름» 으로 남아 다시 결제되지 않는다
            pass
        try:
            import order_report
            order_report.record_pay(a.접수번호, "11st", "결제완료", res["금액"])
        except Exception:                      # 기록이 안 돼도 서류 발송은 막지 않는다
            print("카드 사용 기록에 적지 못했습니다 — 결제는 끝났으니 다시 결제하지 마세요. 서류를 보낼 때 한 번 더 적습니다.")
    print("RESULT_JSON=" + json.dumps({k: v for k, v in res.items() if k != "주문번호"}, ensure_ascii=False))
    if res["결과"].startswith("결제 완료") and res["주문번호"] and a.끝나면발송:
        return subprocess.run([sys.executable, "-X", "utf8", str(Path(__file__).with_name("order_done.py")), a.접수번호,
                               "--몰", "11st", "--주문번호", res["주문번호"]]).returncode
    if res["결과"].startswith("결제 완료") and a.끝나면발송:
        print("주문번호를 못 읽어 서류를 보내지 못했습니다 — 다시 결제하지 마시고 위젯의 «서류 3종 보내기» 로 보내 주세요.")
        return 1
    return 0 if res["결과"] in ("연습 완료",) or res["결과"].startswith("결제 완료") else 1


if __name__ == "__main__":
    import order_errors
    sys.exit(order_errors.run("결제", main))
