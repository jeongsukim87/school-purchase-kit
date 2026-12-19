# -*- coding: utf-8 -*-
r"""옥션 장바구니에서 «견적서에 적힌 물품만» 골라 주문서를 열고, 결제수단(신용/체크카드 → 비씨카드)까지 맞춰 둔다.
카드 정보 입력과 [결제하기] 는 이 프로그램이 절대 누르지 않는다 — 결제 담당 선생님이 직접 한다. (order_pay.py 의 옥션판)

  .\.venv\Scripts\python.exe -X utf8 order_pay_auction.py 261218-001      접수함의 건에서 옥션 견적서를 받아 준비 («진행» 승인이 있어야 카드 선택까지 간다)
  .\.venv\Scripts\python.exe -X utf8 order_pay_auction.py --견적서 q.xls --한도 100000 --연습     파일로 주문서를 확인한 뒤 장바구니로 돌아간다

처음 한 번: 뜨는 크롬 창에서 옥션에 학교 공용 계정으로 로그인한다 (이 프로그램은 비밀번호를 모른다·넣지 않는다).
로그인은 전용 프로필(%LOCALAPPDATA%\neis-automation\chrome_auction)에 남는다.

2026-12-18 실측한 옥션 화면 (바뀌면 여기부터 고친다):
  장바구니  https://cart.auction.co.kr/ko/pc/cart/ · 상품 체크 input[type=checkbox] (id = 영문1+숫자 · 판매자 묶음 체크는 id 가 Seller_ 로 시작) · 같은 상품의 옵션은 한 체크 안에 줄만 여러 개 ·
            아래 막대 «주문하기 N» 버튼 (N = 체크한 상품 수)
  주문서    https://checkout.auction.co.kr/ko/pc/checkout?...&autoCoupon=true (최대 할인 쿠폰 자동 적용) · 배송지는 기본 배송지가 이미 들어 있다 ·
            «최종 결제금액» .total-amount · 결제수단 «신용/체크카드» → 카드 탭 «비씨카드» · 마지막 버튼 button.button__total-price «결제하기» (누르지 않는다)
  ★ «비씨카드» 를 고르면 «본인인증» 창이 뜬 적이 있다 (이름·휴대폰 입력). 그 창은 사람이 직접 끝낸다 — 이 프로그램은 값을 넣지 않는다.
"""
import argparse
import json
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

import order_collect
import order_guard
import order_pay
import order_verify

PORT = 9334                                   # 11번가 크롬(9333)과 따로 둔다
PROFILE = order_pay.CONFIG_DIR / "chrome_auction"
CART = "https://cart.auction.co.kr/ko/pc/cart/"

JS_ROWS = r"""() => [...document.querySelectorAll('input[type=checkbox]')].filter(c => /^[A-Z]\d{8,}$/.test(c.id)).map(cb => {
  let box = cb.parentElement, last = cb.parentElement;
  for (let i = 0; i < 12 && box; i++) {
    if ([...box.querySelectorAll('input[type=checkbox]')].some(c => c.id.startsWith('Seller_'))) break;     // 판매자 묶음까지 올라가면 한 칸 아래가 이 상품
    last = box; box = box.parentElement;
  }
  const lines = last.innerText.split('\n').map(s => s.trim()).filter(Boolean);
  const ti = lines.findIndex(l => l.startsWith('상품명:'));
  const title = ti >= 0 ? (lines[ti].replace('상품명:', '').trim() || lines[ti + 1] || '') : '';
  const opts = [];
  lines.forEach((l, i) => { if (l === '옵션선택 정보' && lines[i + 1]) opts.push(lines[i + 1]); });
  const qty = [...last.querySelectorAll('input:not([type=checkbox])')].map(e => Number(e.value)).filter(n => n > 0);
  return {id: cb.id, title: title.trim(), options: opts, qty: qty.reduce((a, b) => a + b, 0), checked: cb.checked};
})"""


def norm(s):
    return re.sub(r"[\s/]+", "", s or "").lower()


def match_rows(quote_lines, rows):
    """견적서 줄마다 장바구니 상품을 하나 찾는다 (옥션 견적서엔 상품번호가 없어 상품명·옵션·수량으로 맞춘다)."""
    picked, problems = [], []
    for ln in quote_lines:
        base = ln["이름"].split(" / ")[0]
        cand = [r for r in rows if norm(r["title"]) == norm(base) and r["id"] not in [p["id"] for p in picked]]
        options = [norm(o) for o in ln.get("옵션", ln["이름"].split(" / ")[1:]) if norm(o)]
        if options:
            cand = [r for r in cand if all(any(o in norm(x) for x in r["options"]) for o in options)]
        if len(cand) != 1:
            problems.append(f"견적 {ln['번호']}번: 장바구니에서 {'찾지 못했습니다' if not cand else '같은 물품이 여러 줄이라 고르지 못했습니다'} ({base[:20]}…)")
            continue
        r = cand[0]
        if r["qty"] != ln["수량"]:
            problems.append(f"견적 {ln['번호']}번: 수량이 다릅니다 (견적 {ln['수량']}개, 장바구니 {r['qty']}개)")
            continue
        picked.append(r)
    return picked, problems


def logged_in(page):
    try:
        return "signin" not in page.url and page.evaluate(r"() => [...document.querySelectorAll('input[type=checkbox]')].some(c => /^[A-Z]\d{8,}$/.test(c.id))")
    except Exception:
        return False


def prepare(quote_xls, cap, practice, no=None):
    q = order_verify.parse_quote_auction(quote_xls)
    if not q["줄"]:
        sys.exit("옥션 견적서에서 물품을 읽지 못했습니다.")
    order_pay.PORT, order_pay.PROFILE, order_pay.CART = PORT, PROFILE, CART
    order_pay.ensure_chrome()
    with sync_playwright() as p:
        br = p.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
        ctx = br.contexts[0]
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(CART)
        t0 = time.time()
        while not logged_in(page):
            if time.time() - t0 > 300:
                sys.exit("5분 안에 로그인되지 않아 멈춥니다. 크롬 창에서 옥션에 로그인한 뒤 다시 실행해 주세요.")
            print("크롬 창에서 옥션에 로그인해 주세요 (로그인이 끝나면 이어갑니다)…")
            time.sleep(8)
            if "auction.co.kr" in page.url and "signin" not in page.url and "cart" not in page.url:
                page.goto(CART)
        page.wait_for_timeout(1500)
        rows = page.evaluate(JS_ROWS)
        for r in rows:                         # 이전에 체크돼 있던 것이 섞이지 않게 모두 해제
            if r["checked"]:
                page.locator(f"[id='{r['id']}']").evaluate("e => e.click()")
        picked, problems = match_rows(q["줄"], rows)
        if problems:
            print("✗ 장바구니와 견적서가 맞지 않아 멈춥니다 (아무것도 주문하지 않았습니다)")
            for m in problems:
                print("  -", m)
            return 1
        for r in picked:
            page.locator(f"[id='{r['id']}']").first.evaluate("e => { if (!e.checked) e.click(); }")   # 라벨 클릭은 가려져 안 먹는 경우가 있다
        btn = page.get_by_role("button", name=re.compile(r"^주문하기\s*\d+")).last
        btn.scroll_into_view_if_needed()
        for _ in range(12):                         # 체크 뒤 버튼 숫자가 바뀌는 데 시간이 걸린다
            text = re.sub(r"\s+", "", btn.inner_text())
            if text == f"주문하기{len(picked)}":
                break
            page.wait_for_timeout(500)
        if text != f"주문하기{len(picked)}":
            print(f"✗ 체크한 물품 수가 다릅니다 (견적 {len(picked)}건, 버튼 «{text}»). 멈춥니다")
            return 1
        handed_off = False
        try:
            btn.click()
            page.wait_for_url("**/checkout.auction.co.kr/**", timeout=30000)
            page.wait_for_selector(".total-amount", timeout=30000)
            page.wait_for_timeout(2000)            # 쿠폰 자동 적용이 끝나길 기다린다
            total = int(re.sub(r"[^0-9]", "", page.locator(".total-amount").first.inner_text()))
            notes = []
            if q["총합계"] is not None and total != q["총합계"]:
                notes.append(f"주문서 금액 {total:,}원 ≠ 견적서 총합계 {q['총합계']:,}원 (쿠폰 자동 적용으로 달라질 수 있음)")
            if cap is not None and total > cap:
                print(f"✗ 주문서 금액 {total:,}원이 품의금액 {cap:,}원을 넘습니다. 멈춥니다 (결제하지 마세요)")
                return 1
            if practice:
                print(f"✓ 연습: 주문서까지 열었습니다 — 물품 {len(picked)}건, 결제 금액 {total:,}원 (결제수단은 고르지 않았습니다)")
                for n in notes:
                    print("  !", n)
                print("RESULT_JSON=" + json.dumps({"물품": len(picked), "금액": total, "주의": notes, "연습": True}, ensure_ascii=False))
                return 0
            if not (no and order_guard.peek_approval(no, total, "auction")):
                print("유효한 옥션 승인이 없습니다. 결제 담당자에게 주문서 금액을 확인받아 주세요.")
                return 1
            page.get_by_text("신용/체크카드", exact=True).first.click()
            page.get_by_role("tab", name="비씨카드").click()
            page.wait_for_timeout(1500)
            asked_id = page.get_by_text("본인인증", exact=False).count() > 0
            if not order_guard.consume_approval(no, total, mall="auction"):
                print("옥션 승인을 다시 확인해 주세요.")
                return 1
            try:
                import order_report
                order_report.record_pay(no, "auction", "주문서준비", total)
            except Exception:
                pass                           # 기록이 안 돼도 결제 흐름은 막지 않는다
            print(f"✓ 주문서 준비 완료 — 물품 {len(picked)}건, 결제 금액 {total:,}원 (승인 사용됨)")
            for n in notes:
                print("  !", n)
            if asked_id:
                print("  ! «본인인증» 창이 떴습니다. 직접 끝내 주세요 (이 프로그램은 이름·휴대폰을 넣지 않습니다).")
            print("  → 크롬 창에서 배송지·«비씨카드» 선택을 눈으로 확인하고, 카드 정보 입력과 [결제하기] 는 직접 해 주세요.")
            print("RESULT_JSON=" + json.dumps({"물품": len(picked), "금액": total, "주의": notes, "본인인증": asked_id}, ensure_ascii=False))
            handed_off = True
        finally:
            if not handed_off:
                order_pay.close_order_page(page, CART)
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("대상", nargs="*")
    ap.add_argument("--견적서")
    ap.add_argument("--한도", type=int)
    ap.add_argument("--연습", action="store_true", help="주문서를 확인한 뒤 닫습니다")
    a = ap.parse_args()
    if a.견적서:
        if not a.연습:
            ap.error("견적서 파일만 사용할 때는 --연습을 붙여 주세요.")
        return prepare(a.견적서, a.한도, practice=True)
    if not a.대상:
        ap.error("접수번호 또는 --견적서 가 필요합니다")
    no = a.대상[0]
    item = next((x for x in order_collect.call(action="list")["list"] if x["no"] == no), None)
    if not item or item["status"] not in ("검증통과", "확인필요"):
        sys.exit("그 접수번호가 «검증통과»·«확인필요» 상태가 아닙니다. (order_collect.py --list 로 확인)")
    import base64
    tmp = Path(tempfile.mkdtemp(prefix="payau_"))
    try:
        qp, pp = tmp / "q.xls", tmp / "p.pdf"
        try:
            qp.write_bytes(base64.b64decode(order_collect.call(action="file", no=no, kind="quote2")["data"]))
        except order_collect.AttachmentMissing:
            sys.exit("이 접수에는 옥션 견적서가 없습니다.")
        pp.write_bytes(base64.b64decode(order_collect.call(action="file", no=no, kind="punui")["data"]))
        cap = (lambda d: d["품의금액"] or d["합계"])(order_verify.parse_punui(str(pp)))
        return prepare(str(qp), cap, a.연습, no)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
