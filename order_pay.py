# -*- coding: utf-8 -*-
r"""11번가 학교 공용 계정 장바구니에서 «견적서에 적힌 물품만» 골라 주문서를 열고, 연락처·결제수단(일반결제 → 비씨카드)까지 맞춰 둔다.
카드 정보 입력과 [결제하기] 는 이 프로그램이 절대 누르지 않는다 — 결제 담당 선생님이 직접 한다.

  .\.venv\Scripts\python.exe -X utf8 order_pay.py 261218-001          접수함에서 «검증통과» 건을 받아 준비 (연락처는 접수 때 적은 번호)
  .\.venv\Scripts\python.exe -X utf8 order_pay.py --견적서 q.pdf --연습 --한도 22800      파일로 직접 (시험용)
  --연락처없이                                                       연락처는 건드리지 않는다 (배송지 기본 연락처 그대로)

처음 한 번: 뜨는 크롬 창에서 11번가에 학교 공용 계정으로 로그인한다 (이 프로그램은 비밀번호를 모른다·넣지 않는다).
로그인은 전용 프로필(%LOCALAPPDATA%\neis-automation\chrome_11st)에 남아, 다음부터는 이어진다.

2026-12-18 실측한 11번가 화면 (바뀌면 여기부터 고친다):
  장바구니  li.s_cart_prd · 체크 input#bcktSeqBunch_<스토어>_<번호> · 상품 링크 /products/<상품번호>?stockNo=<옵션번호> ·
            수량 input.input_count_modify · 버튼 «총 N개 주문하기»
  주문서    «최대 할인 쿠폰이 자동 적용» (할인은 11번가가 알아서) · 배송지 기본/직접입력 · 연락처 추가 입력 #addTlphn →
            #tmprcvrTlphn2 / #tmprcvrTlphn3 · 결제수단 #payOthers(일반결제) → «비씨» 칸 · 마지막 버튼 #btnAccount (누르지 않는다)
"""
import argparse
import json
import msvcrt
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import sync_playwright

import order_collect
import order_guard
import order_verify

PORT = 9333
CONFIG_DIR = Path(__import__("os").environ.get("NEIS_CONFIG_DIR") or (Path(__import__("os").environ.get("LOCALAPPDATA", str(Path.home()))) / "neis-automation"))
PROFILE = CONFIG_DIR / "chrome_11st"
CHROMES = [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
           r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
           os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe")]
CART = "https://buy.11st.co.kr/cart/CartAction.tmall?method=getCartList"

JS_ROWS = r"""() => [...document.querySelectorAll('li.s_cart_prd')].map(li => {
  const cb = li.querySelector('input[id^=bcktSeqBunch_]');
  const a = li.querySelector('a[href*="products/"]');
  const lines = li.innerText.split('\n').map(s => s.trim()).filter(Boolean);
  const oi = lines.indexOf('옵션');
  const q = li.querySelector('input.input_count_modify');
  const pi = lines.indexOf('할인모음가');
  return {id: cb ? cb.id : null, prd: a ? (a.href.match(/products\/(\d+)/) || [])[1] : null,
          option: oi >= 0 ? lines[oi + 1] : '', qty: q ? Number(q.value) : null,
          price: pi >= 0 ? Number((lines[pi + 1] || '').replace(/[^0-9]/g, '')) : null};
}).filter(r => r.id)"""


def norm(s):
    return re.sub(r"\s+", "", s or "").lower()


def has_option(option, text):
    """견적 옵션 글자가 장바구니 옵션 안에 «낱말째» 들어 있는가. «10매» 가 «110매» 에, «L» 이 «XL» 에 맞지 않게 앞뒤 숫자·영문을 본다."""
    o = re.sub(r"[\s/]+", "", (option or "").lower())
    if not o:
        return False
    edge = lambda c: r"\d" if c.isdigit() else "a-z" if re.match("[a-z]", c) else ""
    head, tail = edge(o[0]), edge(o[-1])
    return re.search((f"(?<![{head}{'.' if o[0].isdigit() else ''}])" if head else "") + r"[\s/]*".join(map(re.escape, o))
                     + (f"(?![{tail}])" if tail else ""), (text or "").lower()) is not None


def match_rows(quote_lines, rows):
    """견적서 줄마다 장바구니 줄을 하나 찾는다. 못 찾거나 애매하면 사유를 모아 돌려준다."""
    picked, problems = [], []
    for ln in quote_lines:
        cand = [r for r in rows if r["prd"] == ln["상품번호"] and r["id"] not in [p["id"] for p in picked]]
        options = [o for o in re.split(r"\s+/\s+|\s*옵션\s*:\s*", ln["이름"])[1:] if norm(o)]
        if options:
            cand = [r for r in cand if all(has_option(o, r["option"]) for o in options)]
        elif len(cand) > 1:
            cand = [r for r in cand if has_option(r["option"], ln["이름"])]
        if len(cand) != 1:
            problems.append(f"견적 {ln['번호']}번: 장바구니에서 {'찾지 못했습니다' if not cand else '같은 물품이 여러 줄이라 고르지 못했습니다'} (상품번호 {ln['상품번호']})")
            continue
        r = cand[0]
        if r["qty"] != ln["수량"]:
            problems.append(f"견적 {ln['번호']}번: 수량이 다릅니다 (견적 {ln['수량']}개, 장바구니 {r['qty']}개)")
            continue
        picked.append(r)
    return picked, problems


def ensure_chrome(port=None, profile=None, cart=None):
    """전용 크롬이 꺼져 있으면 켠다. 값을 주지 않으면 11번가용이다 (옥션은 order_pay_auction 이 자기 값을 준다)."""
    port, profile, cart = port or PORT, profile or PROFILE, cart or CART
    s = socket.socket()
    if s.connect_ex(("127.0.0.1", port)) == 0:
        s.close()
        return
    s.close()
    exe = next((c for c in CHROMES if os.path.exists(c)), None)
    if not exe:
        sys.exit("크롬을 찾지 못했습니다.")
    profile.mkdir(parents=True, exist_ok=True)
    subprocess.Popen([exe, f"--remote-debugging-port={port}", f"--user-data-dir={profile}", "--start-maximized", cart])
    for _ in range(30):
        time.sleep(1)
        s = socket.socket()
        ok = s.connect_ex(("127.0.0.1", port)) == 0
        s.close()
        if ok:
            return
    sys.exit("크롬 창을 열지 못했습니다.")


def logged_in(page):
    return page.evaluate("() => /로그아웃/.test(document.documentElement.innerHTML) || !/로그인하시면/.test(document.body.innerText)") \
        and page.locator("li.s_cart_prd").count() > 0


def click_choice(page, input_id):
    """주문서의 체크·라디오 선택. 라벨(label[for])이 있으면 라벨을, 화면이 바뀌어 라벨이 없으면 보이는 입력칸을 직접 누른다 (2026-12-19 실측)."""
    lab = page.locator(f"label[for={input_id}]")
    if lab.count():
        lab.first.click()
    else:
        # 같은 id 가 둘 있고 꾸민 체크박스라 :visible 로는 못 찾는다 → 화면에 배치된(offsetParent) 쪽을 스크립트로 누른다
        page.locator(f"#{input_id}").evaluate_all(
            "els => { const e = els.find(x => x.offsetParent !== null) || els[0]; if (e) e.click(); }")


def is_order_page(url):
    return "OrderInfoAction" in url or "pay/Order" in url


def page_tag(page):
    """이 프로그램이 주문서를 만들 때 붙인 접수번호 (화면을 새로 불러오면 사라진다). 모르면 None."""
    try:
        return page.evaluate("() => window.__kitOrderNo || null")
    except Exception:
        return None


PAY_WINDOW = re.compile(r"(?<![a-z])isp|paybooc", re.I)        # «display»·«dispNo» 같은 보통 주소는 걸리지 않게


def is_pay_window(url, title=""):
    return bool(PAY_WINDOW.search(url)) or "페이북" in title


def _title(page):
    try:
        return page.title()
    except Exception:
        return ""


def payment_window_open(ctx):
    """결제창(ISP·페이북)이 떠 있으면 다른 주문서를 건드리지 않는다."""
    import order_checkout_auction
    return order_checkout_auction.native_isp() or any(is_pay_window(p.url, _title(p)) for p in ctx.pages)


def leave_order_pages(ctx, cart, keep=None):
    """남아 있는 주문서 탭을 장바구니로 돌린다 (결제는 하지 않는다)."""
    for p in [x for x in ctx.pages if x is not keep and is_order_page(x.url)]:
        print("이전에 열어 둔 주문서를 닫습니다")
        try:
            p.goto(cart, wait_until="domcontentloaded", timeout=10000)
        except Exception:
            p.close()


@contextmanager
def checkout_lock():
    """결제 진행은 한 번에 하나만. 다른 창이 진행 중이면 False. 결제 프로그램이 부른 하위 실행은 그대로 통과한다."""
    if os.environ.get("KIT_CHECKOUT_LOCKED"):
        yield True
        return
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with (CONFIG_DIR / "order_checkout.lock").open("a+b") as f:
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            yield False
            return
        os.environ["KIT_CHECKOUT_LOCKED"] = "1"
        try:
            yield True
        finally:
            os.environ.pop("KIT_CHECKOUT_LOCKED", None)


BUSY = "다른 결제 창이 진행 중입니다. 그 검은 창이 끝난 뒤(또는 닫은 뒤) 다시 눌러 주세요 — 아무것도 누르지 않았습니다."


def close_order_page(page, cart):
    try:
        page.goto(cart, wait_until="domcontentloaded", timeout=10000)
    except Exception:
        page.close()
    else:
        if page.url != cart:
            page.close()
    print("주문서를 닫았습니다")


def prepare(quote_pdf, phone, cap, practice=False, no=None, cont=False):
    q = order_verify.parse_quote(quote_pdf)
    if not q["줄"]:
        sys.exit("견적서에서 물품을 읽지 못했습니다.")
    ensure_chrome()
    with sync_playwright() as p:
        br = p.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
        ctx = br.contexts[0]
        if payment_window_open(ctx):
            print("결제창(ISP)이 떠 있어 멈춥니다. 그 창을 끝내거나 닫은 뒤 다시 실행해 주세요.")
            return 1
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        leave_order_pages(ctx, CART, keep=page)
        page.goto(CART)
        try:                                   # 장바구니 줄은 화면이 뜬 뒤 몇 초 있다가 그려진다 (기다리지 않으면 로그인 안 된 걸로 오판한다)
            page.wait_for_selector("li.s_cart_prd", timeout=15000)
        except Exception:
            pass
        t0 = time.time()
        while not logged_in(page):
            if time.time() - t0 > 300:
                sys.exit("5분 안에 로그인되지 않아 멈춥니다. 크롬 창에서 11번가에 로그인한 뒤 다시 실행해 주세요.")
            print("크롬 창에서 11번가에 로그인해 주세요 (로그인이 끝나면 이어갑니다)…")
            time.sleep(8)                      # 로그인하는 동안 화면을 다시 불러오지 않는다
            if ("11st.co.kr" in page.url and "login" not in page.url.lower() and "member" not in page.url.lower()
                    and "getCartList" not in page.url):
                page.goto(CART)                # 로그인을 마치고 다른 화면에 있을 때만 장바구니로 돌아온다 (이미 장바구니면 다시 불러오지 않는다)
        rows = page.evaluate(JS_ROWS)
        for r in rows:                       # 이전에 체크돼 있던 것이 섞이지 않게 모두 해제
            if page.locator(f"#{r['id']}").is_checked():
                page.locator(f"#{r['id']}").evaluate("e => e.click()")   # 마우스 클릭은 작은 창에서 «화면 밖» 오류가 난다
        picked, problems = match_rows(q["줄"], rows)
        if problems:
            print("✗ 장바구니와 견적서가 맞지 않아 멈춥니다 (아무것도 주문하지 않았습니다)")
            for m in problems:
                print("  -", m)
            return 1
        for r in picked:
            page.locator(f"#{r['id']}").scroll_into_view_if_needed()
            page.locator(f"#{r['id']}").evaluate("e => e.click()")
        btn = page.get_by_role("button", name=re.compile(r"총 \d+개 주문하기"))
        btn.scroll_into_view_if_needed()
        text = btn.inner_text()
        if f"총 {len(picked)}개" not in text:
            print(f"✗ 체크한 물품 수가 다릅니다 (견적 {len(picked)}건, 버튼 «{text}»). 멈춥니다")
            return 1
        handed_off = False
        try:
            btn.click()
            page.wait_for_url("**/pay/OrderInfoAction.tmall*", timeout=30000)
            page.wait_for_selector("#btnAccount", timeout=30000)
            total = int(re.sub(r"[^0-9]", "", page.locator("#btnAccount").inner_text().split("원")[0]))
            notes = []
            if q["총합계"] is not None and total != q["총합계"]:
                notes.append(f"주문서 금액 {total:,}원 ≠ 견적서 총합계 {q['총합계']:,}원")
            if cap is not None and total > cap:
                print(f"✗ 주문서 금액 {total:,}원이 쓸 수 있는 품의금액 {cap:,}원을 넘습니다. 멈춥니다 (결제하지 마세요)")
                return 1
            if practice:
                if no:
                    try:
                        import order_report
                        order_report.record_checked(no, "11st", total)      # 승인 요청 창이 이 금액을 자동으로 채운다
                    except Exception:
                        pass
                print(f"✓ 연습: 물품 {len(picked)}건, 결제 금액 {total:,}원")
                for note in notes:
                    print("  !", note)
                print("RESULT_JSON=" + json.dumps({"물품": len(picked), "금액": total, "주의": notes, "연습": True}, ensure_ascii=False))
                return 0
            if not (no and order_guard.peek_approval(no, total, "11st")):
                print("유효한 11번가 승인이 없습니다. 결제 담당자에게 주문서 금액을 확인받아 주세요.")
                return 1
            if phone:
                d = re.sub(r"\D", "", phone)
                click_choice(page, "addTlphn")
                page.locator("#tmprcvrTlphn1").select_option(label=d[:3])   # 처음엔 «전국번호»(값 000) 라서 010 도 꼭 골라야 한다 (2026-12-18 실측)
                page.locator("#tmprcvrTlphn2").click()
                page.locator("#tmprcvrTlphn2").press_sequentially(d[3:-4], delay=60)
                page.locator("#tmprcvrTlphn3").click()
                page.locator("#tmprcvrTlphn3").press_sequentially(d[-4:], delay=60)
                if (page.locator("#tmprcvrTlphn1").input_value() != d[:3]
                        or page.locator("#tmprcvrTlphn2").input_value() + page.locator("#tmprcvrTlphn3").input_value() != d[3:]):
                    notes.append("연락처 입력값이 맞지 않습니다. 화면에서 확인해 주세요")
            click_choice(page, "payOthers")
            page.get_by_text("비씨", exact=True).first.click()
            if not order_guard.peek_approval(no, total, "11st"):
                print("11번가 승인을 다시 확인해 주세요.")
                return 1
            try:
                import order_report
                order_report.record_pay(no, "11st", "주문서준비", total)
            except Exception:
                pass                           # 기록이 안 돼도 결제 흐름은 막지 않는다
            print(f"✓ 주문서 준비 완료 — 물품 {len(picked)}건, 결제 금액 {total:,}원")
            for n in notes:
                print("  !", n)
            if cont:
                print("  → 이어서 결제 단계로 넘어갑니다. 크롬 창은 건드리지 마세요.")
            else:
                order_guard.set_pay_state(no, "11st", "handoff")      # 사람이 직접 결제할 수 있으니, 프로그램이 또 결제하지 않게 적어 둔다
                print("  → 크롬 창에서 배송지·연락처·«비씨카드» 선택을 눈으로 확인하고, 카드 정보 입력과 [결제하기] 는 직접 해 주세요.")
            print("RESULT_JSON=" + json.dumps({"물품": len(picked), "금액": total, "주의": notes}, ensure_ascii=False))
            # 결제 버튼은 누르지 않는다. 크롬 창은 그대로 둔다.
            if no:
                page.evaluate("n => { window.__kitOrderNo = n }", no)      # 다른 건의 결제에 이 주문서를 쓰지 않게 표시
            handed_off = True
        finally:
            if not handed_off:
                close_order_page(page, CART)
    return 0


def selftest():
    import order_pay_auction
    assert has_option("10매", "색상: 흰색 / 10매") and has_option("10매", "흰색10 매입") and not has_option("10매", "110매") and not has_option("5mm", "0.5mm")
    assert has_option("L", "사이즈 L") and has_option("블랙 / L", "블랙/L") and not has_option("L", "XL") and not has_option("", "10매")
    line = {"번호": 1, "상품번호": "1", "이름": "비닐 장갑 / 10매", "수량": 2}
    row = {"id": "a", "prd": "1", "option": "110매", "qty": 2, "title": "비닐 장갑", "options": ["110매"]}
    good = {**row, "id": "b", "option": "10매", "options": ["10매"]}
    for match in (match_rows, order_pay_auction.match_rows):
        assert match([line], [row])[0] == [] and match([line], [row, good])[0] == [good], match.__module__
    print("주문서 준비 자체 시험 통과")


def main():
    if "--selftest" in sys.argv:
        return selftest()
    with checkout_lock() as free:
        if not free:
            print(BUSY)
            return 1
        return _main()


def _main():
    ap = argparse.ArgumentParser()
    ap.add_argument("대상", nargs="*")
    ap.add_argument("--견적서")
    ap.add_argument("--연락처")
    ap.add_argument("--한도", type=int)
    ap.add_argument("--연락처없이", action="store_true")
    ap.add_argument("--연습", action="store_true", help="주문서를 확인한 뒤 닫습니다")
    ap.add_argument("--이어서", action="store_true", help="결제 프로그램이 부를 때만 — 직접 결제하라는 안내를 하지 않는다")
    a = ap.parse_args()
    if a.대상[:1] == ["done"]:
        ap.error("결제 후 서류 발송과 완료 기록은 order_done.py를 사용해 주세요.")
    if a.견적서:
        if not a.연습:
            ap.error("견적서 파일만 사용할 때는 --연습을 붙여 주세요.")
        return prepare(a.견적서, None, a.한도, practice=True)
    if not a.대상:
        ap.error("접수번호 또는 --견적서 가 필요합니다")
    no = a.대상[0]
    item = next((x for x in order_collect.call(action="list")["list"] if x["no"] == no), None)
    if not item or item["status"] not in ("검증통과", "확인필요"):
        sys.exit("그 접수번호가 «검증통과»·«확인필요» 상태가 아닙니다. (order_collect.py --list 로 확인)")
    if item["status"] == "확인필요":
        print("※ «확인필요» 건입니다 — 결제 담당자가 판정서를 보고 «진행» 으로 승인한 건만 이어 가세요.")
    import base64
    tmp = Path(tempfile.mkdtemp(prefix="pay_"))
    try:
        qp = tmp / "q.pdf"
        pp = tmp / "p.pdf"
        qp.write_bytes(base64.b64decode(order_collect.call(action="file", no=no, kind="quote")["data"]))
        pp.write_bytes(base64.b64decode(order_collect.call(action="file", no=no, kind="punui")["data"]))
        cap = (lambda d: d["품의금액"] or d["합계"])(order_verify.parse_punui(str(pp)))
        if cap is not None:
            import order_report
            cap -= order_report.paid_elsewhere(no, "11st")
        return prepare(str(qp), None if a.연락처없이 else item["phone"], cap, a.연습, no, cont=a.이어서)
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    import order_errors
    sys.exit(order_errors.run("결제준비", main))
