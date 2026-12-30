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

ROOT = guard.CONFIG_DIR / "연습"
MALLS = {m["이름"]: k for k, m in account.MALLS.items()}
# 11번가 화면이 달라지면 여기서 조정한다. 장바구니 행은 order_pay와 공유한다.
SEARCH = "https://search.11st.co.kr/Search.tmall?kwd=볼펜"
SEL = {
    "낮은가격": re.compile(r"^낮은\s*가격\s*순$"),
    "상품": 'a[href*="/products/"]',
    "상품주소": r"https://(?:www\.|m\.)?11st\.co\.kr/products/\d+/?(?:[?#].*)?",
    "옵션": 'select[name*="opt" i]:visible, [class*="option" i] [role=combobox]:visible, button:visible:text-matches("옵션.*선택")',
    "담기": 'button:visible:text-is("장바구니"), a[role=button]:visible:text-is("장바구니")',
    "비었음": r"장바구니에\s*(?:담긴\s*)?상품이\s*없|장바구니가\s*비어",
    "출력": re.compile(r"^견적서\s*출력$"),
}
HOME = {"11st": pay.CART, "auction": "https://www.auction.co.kr/"}
# 로그인 화면에도 «로그아웃» 글자가 숨어 있어(2026-12-30 실측) 로그인 주소를 빼고, 보이는 [로그인] 이 없는지도 본다.
JS_LOGGED = """domain => {
  const h = location.hostname, text = document.body?.innerText || "";
  if (!(h === domain || h.endsWith("." + domain)) || /^(login|signin|member)/.test(h) || document.readyState !== "complete") return false;
  if (/로그인하시면/.test(text) || [...document.querySelectorAll("a, button")].some(e =>
      /^로그인$/.test((e.innerText || "").trim()) && e.getClientRects().length)) return false;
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
    import tkinter as tk
    from order_widget import Widget
    root = tk.Tk()
    w = Widget(root, autostart=False)
    if cmd == "접수함":
        w.open_accounts()
        check = collect.connected
    else:
        w.open_full(onboarding=True)
        check = lambda: guard._cfg()["approver"].strip()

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
            ("연습", read(ROOT / "상태.json").get("done") or any(read(f).get("done") for f in ROOT.parent.glob("연습백업/*/연습/상태.json"))),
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


def add_item(page, address):
    if address:
        links = [address]
    else:
        page.goto(SEARCH)
        page.get_by_text(SEL["낮은가격"]).click()
        page.wait_for_timeout(1200)
        page.locator(SEL["상품"]).first.wait_for(state="attached")
        links = page.locator(SEL["상품"]).evaluate_all("links => links.map(a => a.href)")
    for url in dict.fromkeys(links):
        if not re.fullmatch(SEL["상품주소"], url):
            continue
        page.goto(url)
        if not re.fullmatch(SEL["상품주소"], page.url):
            continue
        button = page.locator(SEL["담기"])
        if page.locator(SEL["옵션"]).count() or button.count() != 1 or not button.is_enabled():
            continue
        product = urlsplit(page.url).path.rstrip("/").split("/")[-1]
        button.click()
        page.wait_for_timeout(1500)
        page.goto(pay.CART)
        page.wait_for_function("id => (" + pay.JS_ROWS + ")().some(row => row.prd === id)",
                               arg=product, timeout=15000)
        return
    raise Stop("옵션 없는 상품을 찾지 못했습니다. 직접 장바구니에 담아 주세요.")


def print_quote(ctx, page):
    clicked = False
    try:
        with page.expect_popup(timeout=5000) as popup:
            page.get_by_text(SEL["출력"]).click(timeout=4000)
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
    need(verify.parse_quote(str(tmp))["줄"], "견적서에서 물품을 읽지 못했습니다. 선택한 상품과 출력 화면을 확인하세요.")
    tmp.replace(ROOT / "견적서.pdf")
    if target != page:
        target.close()


def cart(quote, address=None):
    need(not (ROOT / "상태.json").exists(), "이전 연습을 먼저 정리하세요.")
    pay.ensure_chrome()
    with sync_playwright() as p:
        ctx = browser(p)
        carts = [page for page in ctx.pages if page.url.startswith(pay.CART)]
        need(len(carts) <= 1, "장바구니 탭을 하나만 남겨 주세요.")
        page = carts[0] if carts else ctx.new_page()
        block_print = "window.__kitPrint ??= window.print; window.print = () => {}"
        if quote:
            ctx.add_init_script(block_print)
        try:
            if not carts:
                page.goto(pay.CART)
            if not quote and address:
                add_item(page, address)
            else:
                page.wait_for_function("empty => (" + pay.JS_ROWS + ")().length || new RegExp(empty).test(document.body.innerText)",
                                       arg=SEL["비었음"], timeout=15000)
                if quote:
                    page.evaluate("() => { " + block_print + " }")
                    print_quote(ctx, page)
                elif not page.evaluate(pay.JS_ROWS):
                    add_item(page, None)
        finally:
            if not carts:
                page.close()
            elif quote and not page.is_closed():
                page.evaluate("() => { if (window.__kitPrint) window.print = window.__kitPrint }")
    return "됨"


def upload(name):
    link = collect.call(action="link")["url"]
    need(re.fullmatch(r"https://script\.google\.com/macros/s/[\w-]+/exec\?code=[^&#]+", link)
         and link.partition("?")[0] == collect._cfg()[0], "접수 링크를 확인하세요. 접수 화면 업데이트가 필요할 수 있습니다.")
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
        msg = form.locator("#msg").filter(has_text="접수되었습니다.")
        msg.wait_for(timeout=120000)
        no = re.search(r"접수번호\s+(\d{6}-\d{3})\b", msg.inner_text()).group(1)
        guard._write_json(ROOT / "상태.json", {"no": no})
        br.close()


def submit():
    need(not (ROOT / "상태.json").exists(), "이미 연습 접수 기록이 있습니다. 먼저 연습정리를 확인하세요.")
    name = guard._cfg()["approver"].strip()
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
    no = read(ROOT / "상태.json").get("no", "")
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
    amount = q["총합계"]
    if not order:
        if row["status"] == "접수":
            status = "검증통과" if result["판정"] == verify.ROW_OK else "확인필요"
            collect.call(action="status", no=no, status=status, note="연습", practice=True)
        report.record(no, result, doc, q)
        return approval(no, amount, send)
    need(guard.peek_approval(no, amount, "11st"), "연습승인을 먼저 해 주세요.")
    with pay.checkout_lock() as free:
        need(free, "다른 주문서 작업을 먼저 마쳐 주세요.")
        need(pay.prepare(str(ROOT / "견적서.pdf"), None, doc["품의금액"], no=no) == 0,
             "주문서 준비를 멈췄습니다. 장바구니와 승인 금액을 확인하세요.")
        res = checkout.checkout(no, amount, guard._cfg()["pay_mode"], real=False)
        need(res["결과"] == "연습 완료", "주문서와 승인 금액을 확인하세요.")
        guard._write_json(ROOT / "상태.json", {"no": no, "done": True})
    return "연습 완료 · 결제하지 않았습니다."


def practice_files(no):
    # _load·_read는 만료되거나 깨진 기록을 건너뛰므로 옮기기 전에는 원본 전체를 검사한다.
    state = guard._paths()[1]
    s = read(state)
    numbers = set(s.get("pending", {})) | set(s.get("done_malls", {}))
    numbers.update(a["no"] for a in s.get("approved", []))
    if report.LEDGER.exists():
        numbers.update(json.loads(line)["no"] for line in report.LEDGER.read_text(encoding="utf-8").splitlines())
    numbers.update(read(teacher.QUEUE).keys())
    numbers.update(read(report._checked_path()).keys())
    numbers.update(read(collect.SEEN).values())
    need(numbers <= {no} and set(s) <= {"pending", "approved", "done_malls"},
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
        case ["담당자" | "접수함"]:
            return widget(args[0])
        case ["로그인", mall] if mall in MALLS:
            return login(MALLS[mall])
        case ["설정", *values]:
            return settings(values)
        case ["연습담기", "11번가", "--주소", url]:
            return cart(False, url)
        case ["연습담기" | "견적서", "11번가"]:
            return cart(args[0] == "견적서")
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
            docs = ({"판정": verify.ROW_OK}, {"품의명": "연습 물품 구입", "품의금액": 100}, {"총합계": 100})
            with (patch.object(verify, "verify", return_value=docs), patch.object(guard, "peek_approval") as approved,
                  patch.object(pay, "prepare", return_value=0) as prepare,
                  patch.object(checkout, "checkout", return_value={"결과": "연습 완료"}) as dry):
                approved.return_value = False
                assert main(["연습주문서"]) == 1 and not prepare.called and not dry.called
                approved.return_value = True
                assert main(["연습주문서"]) == 0 and dry.call_args.kwargs["real"] is False
                assert read(state)["done"]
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
