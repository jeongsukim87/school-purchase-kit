"""연수용 명령. 업무 값은 출력하지 않고 주문서는 결제 직전까지만 확인한다."""
import base64
import json
import os
import re
import sys
import time
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, TimeoutError as BrowserTimeout

import order_account as account
import order_checkout as checkout
import order_collect as collect
import order_guard as guard
import order_notify as notify
import order_pay as pay
import order_report as report
import order_teacher as teacher
import order_testpdf
import order_verify as verify

ROOT = guard.practice_state_path().parent
MALLS = {m["이름"]: k for k, m in account.MALLS.items()}
# 11번가 화면이 달라지면 여기서 조정한다. 장바구니 행은 order_pay와 공유한다.
SEARCH = "https://search.11st.co.kr/Search.tmall?kwd=3M 포스트잇 654"        # 옵션 없는 물품이 앞쪽에 나오는 검색어 (2026-12-30 실측)
SEL = {
    "상품": 'a[href*="/products/"]',
    "상품주소": r"https://(?:www\.|m\.)?11st\.co\.kr/products/\d+/?(?:[?#].*)?",
    "옵션": 'button:visible:has-text("옵션 보기"), button:visible:has-text("옵션 닫기"), select[name*="opt" i]:visible, [class*="option" i] [role=combobox]:visible',
    "담기": 'button.btn_cart:visible',
    "비었음": r"장바구니에\s*(?:담긴\s*)?상품이\s*없|장바구니가\s*비어",
    "출력": 'button[data-log-actionid-label="estimate"]:visible, button:visible:text-is("견적서출력")',
}
HOME = {"11st": "https://www.11st.co.kr/", "auction": "https://www.auction.co.kr/"}
# 11번가는 로그인하면 «나의 11번가» 옆에 «○○님» 링크가 생긴다 («로그아웃» 글자는 없다, 2026-12-30 실측). 이름은 읽어 가지 않는다.
# 로그인 화면에는 «로그아웃» 글자가 숨어 있어 로그인 주소를 빼고, 보이는 [로그인] 이 없는지도 본다.
JS_LOGGED = """domain => {
  const h = location.hostname, text = document.body?.innerText || "";
  if (!(h === domain || h.endsWith("." + domain)) || /^(login|signin|member)/.test(h) || document.readyState !== "complete") return false;
  if (/로그인하시면/.test(text) || [...document.querySelectorAll("a, button")].some(e =>
      /^로그인$/.test((e.innerText || "").trim()) && e.getClientRects().length)) return false;
  if (domain === "11st.co.kr") return [...document.querySelectorAll('a[href*="myTmall"]')].some(e => /님$/.test((e.innerText || "").trim()));
  return /로그아웃/.test(document.documentElement.innerHTML);
}"""


class Stop(Exception):
    """값이 없는 고정 안내만 사용한다."""


def need(ok, message):
    if not ok:
        raise Stop(message)


def read(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def wait(check, seconds=600, interval=2, sleep=time.sleep):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return "됨"
        sleep(min(interval, max(0, end - time.monotonic())))
    raise Stop("기다리는 시간이 끝났습니다. 화면을 확인하고 다시 실행하세요.")


def widget(cmd):
    if cmd == "접수함" and collect.connected():      # 이미 돼 있으면 창을 열지 않는다 (제2담당자도 같다)
        print("이미 연결돼 있습니다. 바꾸려면 위젯 큰 창(⚙)의 «접수함·쇼핑몰 연결 설정» 에서 고치세요.")
        return "됨"
    if cmd != "접수함":
        key = "approver2" if cmd == "제2담당자" else "approver"
        check = lambda: guard._cfg()[key].strip()
        if check():
            print("이미 저장돼 있습니다. 바꾸려면 위젯 큰 창(⚙)에서 이름을 고치고 [저장] 을 누르세요.")
            return "됨"
    import tkinter as tk
    from order_widget import Widget
    root = tk.Tk()
    w = Widget(root, autostart=False)
    if cmd == "접수함":
        w.open_accounts()
        check = collect.connected
    else:
        w.open_full(onboarding=True)

    def pause(seconds):
        root.after(int(seconds * 1000), root.quit)
        root.mainloop()
        need(not w._destroyed or check(), "저장 전에 창을 닫았습니다.")

    try:
        return wait(check, sleep=pause)
    finally:
        if not w._destroyed:
            root.destroy()


def browser(p, mall="11st"):
    port = account.MALLS[mall]["port"]
    return p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}", timeout=2000).contexts[0]


def logged(page, mall):
    return page.evaluate(JS_LOGGED, "11st.co.kr" if mall == "11st" else "auction.co.kr")


def logged_now(mall):
    """전용 크롬이 떠 있을 때만 새 탭으로 진짜 로그인됐는지 본다. 로그인 기록만으로는 «됨» 이라고 하지 않는다."""
    try:
        with sync_playwright() as p:
            page = browser(p, mall).new_page()
            try:
                page.goto(HOME[mall], timeout=15000)
                page.wait_for_timeout(2500)
                return logged(page, mall)
            finally:
                page.close()
    except Exception:
        return False


def login(mall):
    if logged_now(mall):
        return "됨"
    account.open_mall(mall)
    if wait_port(mall) and logged_now(mall):
        return "됨"
    with sync_playwright() as p:
        ctx = None

        def ready():
            nonlocal ctx
            try:
                ctx = ctx or browser(p, mall)
            except Exception:
                return False
            for page in ctx.pages:
                try:
                    if logged(page, mall):
                        return True
                except Exception:      # 화면이 넘어가는 중
                    pass
            return False

        return wait(ready)


def wait_port(mall):
    for _ in range(15):
        if account.mall_state(mall) == "창 열림":
            return True
        time.sleep(1)


def status():
    paid = any(v["stage"] in ("결제완료", "서류발송") for row in report._read().values()
               for v in row.get("pay", {}).values())
    try:
        cool = bool(notify._cool_modules())
    except (Exception, SystemExit):
        cool = False
    rows = [("설치", any(Path(c).is_file() for c in pay.CHROMES)), ("쿨메신저 도구", cool),
            ("접수함", collect.connected()), ("담당자", guard._cfg()["approver"].strip()),
            ("11번가 로그인", logged_now("11st")),
            ("연습", read(guard.practice_state_path()).get("done") or any(read(f).get("done") for f in ROOT.parent.glob("연습백업/*/연습/상태.json"))),
            ("첫 결제", paid)]
    return "\n".join(label + "\t" + ("됨" if ok else "안 됨") for label, ok in rows)


def settings(args):
    switches = {"잠시멈춤": "paused", "자리비움": "approver_away"}
    if len(args) == 2 and args[0] in switches and args[1] in ("켜기", "끄기"):
        changes = {switches[args[0]]: args[1] == "켜기"}
        result = "됨"
    elif len(args) == 4 and args[0] == "한도":
        a, b, n = (int(x.replace(",", "")) for x in args[1:])
        need(0 < a <= b and n > 0, "한 건·하루 한도와 횟수를 확인하세요.")
        changes = dict(max_amount_per_order=a, max_amount_per_day=b, max_orders_per_day=n)
        result = f"한 건 {a:,}원 · 하루 {b:,}원 · {n:,}회"
    else:
        raise Stop("잠시멈춤·자리비움 켜기/끄기 또는 한도 한건 하루 횟수만 바꿀 수 있습니다.")
    with guard._state_lock():
        cfg = guard._cfg()
        need(not changes.get("approver_away") or cfg["approver2"].strip(), "제2 담당자를 먼저 저장하세요.")
        guard._write_json(guard._paths()[0], {**cfg, **changes})
    return result


def find_item(page, address):
    """담을 수 있는 상품 화면을 연다 (옵션 없는 것만). 아직 담지 않는다."""
    if address:
        links = [address]
    else:
        page.goto(SEARCH)
        page.locator(SEL["상품"]).first.wait_for(state="attached")
        page.wait_for_timeout(1500)
        links = page.locator(SEL["상품"]).evaluate_all("links => links.map(a => a.href)")
    for url in [u for u in dict.fromkeys(links) if re.fullmatch(SEL["상품주소"], u)][:30]:
        try:
            page.goto(url)
            button = page.locator(SEL["담기"])
            button.first.wait_for(timeout=5000)
        except BrowserTimeout:
            continue
        page.wait_for_timeout(1000)            # 옵션 칸이 늦게 그려진다
        if (re.fullmatch(SEL["상품주소"], page.url) and not page.locator(SEL["옵션"]).count()
                and button.count() == 1 and button.is_enabled()):
            return button
    raise Stop("옵션 없는 상품을 찾지 못했습니다. 직접 장바구니에 담아 주세요.")


def add_item(page, address):
    button = find_item(page, address)
    product = urlsplit(page.url).path.rstrip("/").split("/")[-1]
    button.click()
    page.wait_for_timeout(1500)
    page.goto(pay.CART)
    page.wait_for_function("id => (" + pay.JS_ROWS + ")().some(row => row.prd === id)", arg=product, timeout=15000)
    ROOT.mkdir(parents=True, exist_ok=True)
    guard._write_json(ROOT / "물품.json", {"prd": product})


def choose(rows, prd=None):
    """연습 견적서에 넣을 한 줄. 담아 둔 연습 물품이 있으면 그것, 없으면 한 번만 담긴 물품 중 가장 싼 것."""
    rows = [r for r in rows if r["price"] and r["qty"] and r["prd"] and sum(x["prd"] == r["prd"] for x in rows) == 1]
    need(rows, "연습에 쓸 물품을 고르지 못했습니다. 장바구니에 물품을 하나 담아 주세요.")
    return next((r for r in rows if r["prd"] == prd), None) or min(rows, key=lambda r: r["price"] * r["qty"])


def check_only(page, target):
    """장바구니의 체크만 바꾼다. 물품을 지우거나 수량을 바꾸지 않는다."""
    for row in page.evaluate(pay.JS_ROWS):
        box = page.locator("#" + row["id"])
        if box.is_checked() != (row["id"] == target):
            box.evaluate("e => e.click()")
    page.wait_for_timeout(1500)
    on = [r["id"] for r in page.evaluate(pay.JS_ROWS) if page.locator("#" + r["id"]).is_checked()]
    need(on == ([target] if target else []), "장바구니에서 연습 물품만 고르지 못했습니다.")


def print_quote(ctx, page):
    row = choose(page.evaluate(pay.JS_ROWS), read(ROOT / "물품.json").get("prd"))
    check_only(page, row["id"])        # 견적서에는 체크한 물품만 나온다 → 실제로 살 물품이 섞이지 않는다
    try:
        save_quote(ctx, page)
    finally:
        check_only(page, None)


def save_quote(ctx, page):
    clicked = False
    try:
        with page.expect_popup(timeout=8000) as popup:
            page.locator(SEL["출력"]).first.click(timeout=4000)
            clicked = True
        target = popup.value
    except BrowserTimeout:
        if not clicked:
            raise
        target = page
    target.wait_for_load_state("load")
    target.wait_for_timeout(1200)
    pdf = ctx.new_cdp_session(target).send("Page.printToPDF", {"printBackground": True})["data"]
    ROOT.mkdir(parents=True, exist_ok=True)
    tmp = ROOT / "견적서_확인.pdf"
    tmp.write_bytes(base64.b64decode(pdf, validate=True))
    need(len(verify.parse_quote(str(tmp))["줄"]) == 1, "견적서에서 연습 물품 하나를 읽지 못했습니다. 출력 화면을 확인하세요.")
    tmp.replace(ROOT / "견적서.pdf")
    if target != page:
        target.close()


def cart(quote, address=None):
    need(not guard.practice_state_path().exists(), "이전 연습을 먼저 정리하세요.")
    pay.ensure_chrome()
    with sync_playwright() as p:
        ctx = browser(p)
        ctx.add_init_script("window.print = () => {}")      # 인쇄 창이 떠서 멈추지 않게 (이 연결 동안 여는 탭만)
        page = ctx.new_page()                                # 선생님이 열어 둔 탭은 건드리지 않는다
        try:
            if address:
                add_item(page, address)
                return "됨"
            page.goto(pay.CART)
            page.wait_for_function("empty => (" + pay.JS_ROWS + ")().length || new RegExp(empty).test(document.body.innerText)",
                                   arg=SEL["비었음"], timeout=30000)
            if quote:
                print_quote(ctx, page)
            elif not page.evaluate(pay.JS_ROWS):
                add_item(page, None)
        finally:
            page.close()
    return "됨"


def practice_link():
    try:
        link = collect.call(action="link").get("url", "")
    except (Exception, SystemExit):
        raise Stop("접수함에서 링크를 받지 못했습니다. 접수 화면이 이전 버전이면 개발자 5-4로 새 버전을 올리세요.")
    need(re.fullmatch(r"https://script\.google\.com/macros/s/[\w-]+/exec\?code=[^&#]+", link)
         and link.partition("?")[0] == collect._cfg()[0], "접수 링크를 확인하세요. 접수 화면 업데이트가 필요할 수 있습니다.")
    return link


def copy_link():
    """접수 코드가 든 링크라 화면에 찍지 않고 클립보드에만 넣는다."""
    import win32clipboard as clip
    link = practice_link()
    clip.OpenClipboard()
    try:
        clip.EmptyClipboard()
        clip.SetClipboardText(link, clip.CF_UNICODETEXT)
    finally:
        clip.CloseClipboard()
    return "접수 링크를 복사했습니다. 학교 쿨메신저에 Ctrl+V로 붙여넣으세요. AI 대화창에는 붙이지 마세요."


def upload(name):
    link = practice_link()
    with sync_playwright() as p:
        br = p.chromium.launch(channel="chrome", headless=True)
        page = br.new_page()
        page.goto(link)
        form = page.frame_locator("iframe").first.frame_locator("iframe").first
        form.locator("#code-hint").filter(has_text="자동으로").wait_for()
        form.locator("#name").fill(name)
        form.locator("#phone").fill("010-0000-0000")
        form.locator("#punui").set_input_files(ROOT / "품의서.pdf")
        form.locator("#quote").set_input_files(ROOT / "견적서.pdf")
        form.locator("#done").check()
        form.locator("#go").click()
        msg = form.locator("#msg.err, #msg.ok").filter(has_text=re.compile(r"\S"))
        for _ in range(240):                       # 오류 글이 뜨면 2분을 다 기다리지 않는다 («보내는 중» 은 넘긴다)
            text = msg.inner_text() if msg.count() else ""
            if "접수되었습니다." in text:
                break
            need(not (text and msg.evaluate("e => e.classList.contains('err')")), "접수 화면 안내: " + text)
            page.wait_for_timeout(500)
        no = re.search(r"접수번호\s+(\d{6}-\d{3})\b", msg.inner_text()).group(1)
        guard._write_json(guard.practice_state_path(), {"no": no})
        br.close()


def submit():
    need(not guard.practice_state_path().exists(), "이미 연습 접수 기록이 있습니다. 먼저 연습정리를 확인하세요.")
    name = re.sub(r"\(.*?\)", "", guard._cfg()["approver"]).strip()      # 접수 화면은 이름만 받는다: «홍길동(교감)» → «홍길동»
    need(name, "결제 담당자를 먼저 저장하세요.")
    quote = ROOT / "견적서.pdf"
    q = verify.parse_quote(str(quote))
    items = [dict(row, 순번=i) for i, row in enumerate(q["줄"], 1)]
    need(items and q["합계"] and q["총합계"] and sum(i["금액"] for i in items) + q["배송비"] == q["총합계"],
         "견적서의 물품과 배송비, 총합계를 확인하세요.")
    data = {"제목": "연습 물품 구입", "품목": items, "합계": q["합계"], "품의금액": q["총합계"]}
    punui = ROOT / "품의서.pdf"
    order_testpdf.make_punui_pdf(data, punui)
    r, _, _ = verify.verify(punui, quote)
    need(r["판정"] != verify.ROW_BAD, "연습 서류가 일치하지 않습니다.")
    upload(name)
    return "접수됨"


def practice_no():
    no = read(guard.practice_state_path()).get("no", "")
    need(re.fullmatch(r"\d{6}-\d{3}", no), "연습접수를 먼저 해 주세요.")
    return no


def confirm_files(no):
    # 접수함을 바꾸면 같은 번호가 다른 건일 수 있다.
    for kind, filename in (("punui", "품의서.pdf"), ("quote", "견적서.pdf")):
        data = collect.call(action="file", kind=kind, no=no)["data"]
        need(base64.b64decode(data, validate=True) == (ROOT / filename).read_bytes(),
             "접수함의 서류가 연습 자료와 다릅니다. 멈췄습니다.")


def approval(no, amount, send):
    cfg = guard._cfg()
    if guard.peek_approval(no, amount, "11st"):
        return "승인됨"
    if not notify.request(no, amount, send=send):
        raise Stop("승인 요청을 만들지 못했습니다. 담당자·한도와 쿨메신저를 확인하세요.")
    if not send:
        return "초안을 띄웠습니다. 받는 사람과 금액을 확인하세요. 창의 [보내기]는 누르지 말고 AI에게 «보내»라고 답하세요."
    cool = notify._cool_modules()[1]
    since = datetime.now() - timedelta(minutes=1)

    def reply():
        need(not guard._cfg()["auto_pay"], "자동 결제가 켜져 연습을 멈춥니다.")
        # 다른 건의 답장을 처리하거나 미응답 안내를 보내지 않는다.
        messages = []
        for m in cool.fetch(since=since, limit=500):
            if (guard.parse_approval(m["body"], cfg) or {}).get("no") == no:
                who = m["sender"]
                messages.append((m["key"], who.get("name", "") if isinstance(who, dict) else str(who),
                                 m["body"], m.get("dt")))
        notify.check(messages=messages)
        return guard.peek_approval(no, amount, "11st")

    wait(reply, cfg["code_ttl_minutes"] * 60, 20)
    return "승인됨"


def practice(order, send=False):
    no = practice_no()
    need(not guard._cfg()["auto_pay"], "연습 전에 위젯에서 자동 결제를 꺼 주세요.")
    row = next((r for r in collect.call(action="list")["list"] if r["no"] == no), None)
    need(row and (not order or row["status"] in ("검증통과", "확인필요")), "연습 건의 접수 상태를 확인하세요.")
    confirm_files(no)
    result, doc, q = verify.verify(ROOT / "품의서.pdf", ROOT / "견적서.pdf")
    need(doc["품의명"] == "연습 물품 구입" and result["판정"] != verify.ROW_BAD, "연습 서류를 확인하세요.")
    amount = report.checked_amount(no, "11st")
    unreadable = "주문서 금액을 확인하지 못했습니다. 11번가 로그인과 장바구니를 확인하고 연습승인을 다시 해 주세요."
    if not order:
        if row["status"] == "접수":
            status = "검증통과" if result["판정"] == verify.ROW_OK else "확인필요"
            collect.call(action="status", no=no, status=status, note="연습", practice=True)
        report.record(no, result, doc, q)
        if not amount or (not send and not guard.peek_approval(no, amount, "11st")):
            with pay.checkout_lock() as free:
                need(free, "다른 주문서 작업을 먼저 마쳐 주세요.")
                started = datetime.now()
                try:
                    code = pay.prepare(str(ROOT / "견적서.pdf"), None, doc["품의금액"], practice=True, no=no)
                except (Exception, SystemExit):
                    raise Stop(unreadable) from None
                need(code == 0, unreadable)
                amount = report.checked_amount(no, "11st", since=started)
        need(amount, unreadable)
        return approval(no, amount, send)
    need(amount, unreadable)
    need(guard.peek_approval(no, amount, "11st"), "연습승인을 먼저 해 주세요.")
    with pay.checkout_lock() as free:
        need(free, "다른 주문서 작업을 먼저 마쳐 주세요.")
        need(pay.prepare(str(ROOT / "견적서.pdf"), None, doc["품의금액"], no=no, cont=True) == 0,
             "주문서 준비를 멈췄습니다. 장바구니와 승인 금액을 확인하세요.")
        res = checkout.checkout(no, amount, guard._cfg()["pay_mode"], real=False)
        need(res["결과"] == "연습 완료", "주문서와 승인 금액을 확인하세요.")
        guard.drop_approvals(no)
        guard._write_json(guard.practice_state_path(), {"no": no, "done": True})
    return "연습 완료 · 결제하지 않았습니다."


def practice_files(no):
    # _load·_read는 만료되거나 깨진 기록을 건너뛰므로 옮기기 전에는 원본 전체를 검사한다.
    state = guard._paths()[1]
    s = read(state)
    numbers = set(s.get("pending", {})) | set(s.get("done_malls", {})) | set(s.get("pay", {}))
    numbers.update(a["no"] for a in s.get("approved", []))
    if report.LEDGER.exists():
        numbers.update(json.loads(line)["no"] for line in report.LEDGER.read_text(encoding="utf-8").splitlines() if line.strip())
    numbers.update(read(teacher.QUEUE).keys())
    numbers.update(read(report._checked_path()).keys())
    numbers.update(read(collect.SEEN).values())
    need(numbers <= {no} and set(s) <= {"pending", "approved", "done_malls", "pay"},
         "업무 기록이 섞여 있어 아무것도 옮기지 않았습니다.")
    return [p for p in (state, report.LEDGER, teacher.QUEUE, report._checked_path(), collect.SEEN, ROOT) if p.exists()]


def cleanup(go):
    no = practice_no()
    practice_files(no)
    if not go:
        return "연습 건만 있습니다. 반려하고 연습백업으로 옮기려면 --진행을 붙이세요."
    confirm_files(no)
    with guard._state_lock(), report._ledger_lock():
        need(practice_no() == no, "연습 기록이 바뀌었습니다. 다시 확인하세요.")
        files = practice_files(no)
        collect.call(action="status", no=no, status="반려", note="연습 정리", practice=True)
        backup = ROOT.parent / "연습백업" / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        backup.mkdir(parents=True)
        for path in files:
            path.rename(backup / path.name)
    return "반려하고 연습백업으로 옮겼습니다."


def run(args):
    match args:
        case ["상태"]:
            return status()
        case ["담당자" | "제2담당자" | "접수함"]:
            return widget(args[0])
        case ["로그인", mall] if mall in MALLS:
            return login(MALLS[mall])
        case ["설정", *values]:
            return settings(values)
        case ["연습담기", "11번가", "--주소", url]:
            return cart(False, url)
        case ["연습담기" | "견적서", "11번가"]:
            return cart(args[0] == "견적서")
        case ["접수링크"]:
            return copy_link()
        case ["연습접수"]:
            return submit()
        case ["연습승인"] | ["연습승인", "--보내기"]:
            return practice(False, len(args) == 2)
        case ["연습주문서"]:
            return practice(True)
        case ["연습정리"] | ["연습정리", "--진행"]:
            return cleanup(len(args) == 2)
    raise Stop("연수자료의 명령과 옵션을 확인하세요.")


def main(args):
    # 기존 명령의 출력·오류에는 번호나 파일 경로가 있을 수 있다.
    try:
        with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
            message = run(args)
        print(message)
        return 0
    except Stop as e:
        print("잘못하신 게 아닙니다.", e)
    except KeyboardInterrupt:
        print("멈췄습니다.")
    except (Exception, SystemExit):
        print("잘못하신 게 아닙니다. 작업을 마치지 못했습니다. 연결과 이전 단계의 저장 여부를 확인하세요.")
    return 1


def selftest():
    import io
    import tempfile
    from unittest.mock import Mock, patch

    out = io.StringIO()
    no, other = "000000-001", "000000-002"
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
        base = Path(folder)
        root = base / "연습"
        root.mkdir()
        state = root / "상태.json"
        state.write_text(json.dumps({"no": no}))
        fake = Mock(return_value={"data": ""})
        with (patch.dict(globals(), ROOT=root), patch.object(guard, "CONFIG_DIR", base), patch.object(pay, "CONFIG_DIR", base),
              patch.object(teacher, "QUEUE", base / "queue"), patch.object(collect, "SEEN", base / "seen"),
              patch.object(report, "CONFIG_DIR", base), patch.object(report, "LEDGER", base / "ledger"),
              patch.object(collect, "call", fake), redirect_stdout(out), redirect_stderr(out)):
            assert wait(Mock(side_effect=[False, True]), sleep=lambda _: None) == "됨"
            try:
                wait(lambda: False, seconds=0)
                raise AssertionError
            except Stop:
                pass
            cfg, approvals = guard._paths()
            with patch.object(guard, "_cfg", return_value=dict(approver="A", approver2="B")), patch("tkinter.Tk") as tk:
                assert run(["담당자"]) == run(["제2담당자"]) == "됨" and not tk.called
            rows = [dict(id=i, prd=p, price=c, qty=1) for i, p, c in (("a", "1", 500), ("b", "1", 100), ("c", "2", 900), ("d", "3", 700))]
            assert choose(rows)["id"] == "d" and choose(rows, "2")["id"] == "c" and choose(rows, "9")["id"] == "d"
            for k in ("진짜결제허용", "자동결제", "결제방식", "담당자", "allow_real_pay", "auto_pay", "pay_mode", "approver"):
                assert main(["설정", k, "켜기"]) == 1 and not cfg.exists()
            assert main(["설정", "한도", "600000", "2000000", "7"]) == 0
            assert "600,000" in out.getvalue() and not guard._cfg()["allow_real_pay"]
            for path, bad in ((approvals, {"pending": {other: {}}}), (approvals, {"approved": [{"no": other}]}),
                              (approvals, {"done_malls": {other: {}}}), (report.LEDGER, {"no": other}),
                              (teacher.QUEUE, {other: {}})):
                path.write_text(json.dumps(bad))
                assert main(["연습정리", "--진행"]) == 1 and state.exists() and read(path) == bad
                assert not fake.called and not (base / "연습백업").exists()
                path.write_text(json.dumps({"no": no} if path == report.LEDGER else {}))
            assert main(["연습정리"]) == 0 and state.exists() and not fake.called
            for filename in ("품의서.pdf", "견적서.pdf"):
                (root / filename).write_bytes(b"")
            fake.return_value = {"data": "", "list": [{"no": no, "status": "검증통과"}]}
            import order_pay_auction as auction
            assert not auction.option_notes([{"options": ["a"]}])
            assert "옵션별 수량" in auction.option_notes([{"options": ["a", "b"]}])[0]
            with (patch.object(pay, "ensure_chrome"), patch.object(checkout, "sync_playwright") as browser,
                  patch.object(checkout, "_page_total", return_value=100)):
                assert "연습 접수" in checkout.checkout(no, 100, "manual", True)["결과"] and not browser.called
                import order_checkout_auction
                sheet = Mock()
                assert "연습 접수" in order_checkout_auction.finish(Mock(), sheet, no, 100, "manual", True)["결과"] and not sheet.mock_calls
                page = Mock(url="pay/Order")
                page.evaluate.return_value = None
                browser.return_value.__enter__.return_value.chromium.connect_over_cdp.return_value.contexts = [Mock(pages=[page])]
                assert "확인할 수 없어" in checkout.checkout(other, 100, "manual", True, unattended=True)["결과"]
                assert checkout.checkout(other, 100, "manual", False)["결과"] == "연습 완료"
                page.evaluate.return_value = no
                assert "다른 접수" in checkout.checkout(other, 100, "manual", False)["결과"]
                assert "다른 접수" in checkout.checkout(other, 100, "manual", True)["결과"]
            docs = ({"판정": verify.ROW_OK, "주의": [], "반려사유": []},
                    {"품의명": "연습 물품 구입", "품의금액": 100}, {"총합계": 100, "줄": [{}]})
            with (patch.object(verify, "verify", return_value=docs), patch.object(guard, "peek_approval") as approved,
                  patch.object(notify, "request", return_value=True) as request, patch.object(notify, "_cool_modules") as cool,
                  patch.object(guard, "drop_approvals", wraps=guard.drop_approvals) as drop,
                  patch.object(pay, "prepare", return_value=0) as prepare,
                  patch.object(checkout, "checkout", return_value={"결과": "연습 완료"}) as dry):
                approved.return_value = False
                assert main(["연습승인"]) == 1 and not request.called
                prepare.reset_mock()

                def read_total(*args, practice=False, no=None, cont=False):
                    assert practice or cont              # 연습 중에는 «직접 결제하세요» 안내를 하지 않는다
                    if practice:
                        report.record_checked(no, "11st", 90)
                    return 0

                prepare.side_effect = read_total
                assert "초안" in run(["연습승인"]) and not cool.called and not request.call_args.kwargs["send"]
                request.assert_called_once_with(no, 90, send=False)
                assert main(["연습주문서"]) == 1 and not dry.called
                with patch.dict(globals(), wait=Mock()):
                    assert run(["연습승인", "--보내기"]) == "승인됨"
                request.assert_called_with(no, 90, send=True)
                approved.return_value = True
                assert run(["연습승인"]) == "승인됨" and request.call_count == 2 and not drop.called
                prepare.assert_called_once_with(str(root / "견적서.pdf"), None, 100, practice=True, no=no)
                assert main(["연습주문서"]) == 0 and dry.call_args.kwargs["real"] is False
                assert dry.call_args.args[:2] == (no, 90)
                drop.assert_called_once_with(no)
                assert read(state)["done"]
            with (patch.object(teacher, "enqueue", return_value=True) as enqueue,
                  patch.object(guard, "drop_for_reject", wraps=guard.drop_for_reject) as drop):
                fake.reset_mock()
                collect._dup_remember("시험", no)
                assert collect.main(["반려", no, " "]) == 1
                assert not fake.called
                with patch.object(guard, "mall_done_set", return_value={"11st"}):
                    assert collect.main(["반려", no, "시험"]) == 1 and not enqueue.called
                assert report.record_pay(no, "11st", "주문서준비", 90)
                guard.set_pay_state(no, "11st", "started")          # 결제 결과를 모르는 건은 확인했다고 할 때만 반려한다
                assert collect.main(["반려", no, "시험"]) == 1 and not enqueue.called
                drop.reset_mock()
                assert collect.main(["반려", no, "시험", "--결제안됨"]) == 0
                row = report._read()[no]
                assert row["verdict"] == "반려" and not row.get("pay")
                fake.assert_called_with(action="status", no=no, status="반려", note="시험")
                enqueue.assert_called_once_with(no, None, "반려", ["시험"])
                assert not collect._seen()               # 반려한 품의서는 고쳐 다시 접수해도 중복이 아니다
                drop.assert_called_once_with(no)
                assert report.record_pay(no, "11st", "결제완료", 100)
                fake.reset_mock()
                assert collect.main(["반려", no, "시험"]) == 1
                assert fake.call_count == 1 and enqueue.call_count == 1 and "RESULT_JSON" not in out.getvalue()
            with (patch.object(sys, "argv", ["시험", no, "--연습", "--연락처없이"]),
                  patch.object(verify, "parse_punui", return_value={"품의금액": 300}),
                  patch.object(pay, "prepare") as first, patch.object(auction, "prepare") as second):
                pay._main()
                assert first.call_args.args[2] == 300
                sys.argv.pop()
                auction.main()
                assert second.call_args.args[1] == 200
            assert main(["연습정리", "--진행"]) == 0 and not root.exists()
            assert fake.call_args.kwargs["status"] == "반려"
            assert next((base / "연습백업").glob("*/연습/상태.json")).is_file()

            def noisy(*args):
                print(no, other, folder, "fake-name", "fake-code")
                raise ValueError("https://example.invalid/")

            with patch.dict(globals(), cart=noisy):
                assert main(["연습담기", "11번가", "--주소", "fake-link"]) == 1
            assert not any(v in out.getvalue() for v in (no, other, folder, "fake-", "https://"))
    print("연수 명령 자체 시험 통과")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        selftest()
    else:
        sys.exit(main(sys.argv[1:]))
