# -*- coding: utf-8 -*-
r"""옥션 주문서가 열린 뒤 — [결제하기] → «맞아요» 확인 → «일반결제(ISP)» 창까지 이어 간다. (order_checkout.py 의 옥션판)

order_pay_auction.py 가 주문서 준비를 끝낸 자리에서 부르는 함수다 (`order_pay_auction.py <접수번호> --결제 [--방식 manual|web] [--실결제]`).
직접 부르지 않는다.

  manual  [결제하기] 와 «맞아요» 까지 이 프로그램이 누르고, ISP 창의 인증서 선택·결제비밀번호·[결제진행] 은 사람이 한다. 끝나길 기다려 결과를 모은다.
  web     ISP 창이 «웹 화면» 일 때만: 결제비밀번호를 칸에 넣고 [결제진행]. 비밀번호는 위젯 «결제 비밀번호 저장…» 으로 keyring 에 둔 값 (11번가와 같은 값).
          칸·단추를 못 찾으면 멈추고 «사람이 이어서» 라고 알린다 (보안 키패드일 수 있다).

문턱 (하나라도 아니면 멈춘다 — 11번가와 같다):
  ① «진행» 승인이 있고 미사용·유효 시간 안  ② 주문서 화면의 최종 결제금액 == 승인 금액  ③ 위젯 «실결제 허용» ON  ④ --실결제 를 직접 붙였다
  ⑤ 일시정지가 아니다.  승인은 [결제하기] 를 누르는 순간 한 번 쓰이고 사용 처리된다.
연습(--실결제 없이)이면 아무것도 누르지 않고 어디까지 갈지만 말한다.

★ 2026-12-20 화면으로 확인한 순서: [결제하기] → «이 배송지 맞나요?»(단추 «맞아요! N원 결제하기») → «ISP/페이북» 창 → [기타 결제] → [인증서 등록/결제]
   → «일반결제(ISP)» 창. 이 마지막 창은 브라우저가 아니라 별도 프로그램(VPWalletLauncherC.exe)의 창이다 — 그래서 옥션은 web(자동 입력)을 골라도
   이 창에서는 자동으로 manual 로 바뀌어 사람이 비밀번호와 [결제진행] 을 한다 (이 창에는 결제비밀번호 칸·«등록된 ISP» 목록이 있다).
   맞지 않는 칸은 설정 폴더의 order_checkout_auction_selectors.json 으로 고친다 — 코드를 고칠 필요 없다.
"""
import getpass
import json
import re
import time

import order_guard
import order_pay
import order_secret

SEL = {
    "pay_button": "button.button__total-price",          # 주문서 맨 아래 «결제하기» (order_pay_auction 문서 기준, 2026-12-18 실측)
    "confirm": "button:has-text('맞아요')",               # [결제하기] 뒤 «이 배송지 맞나요?» 창의 «맞아요! N원 결제하기» 단추 (2026-12-20 화면 확인)
    "other_pay": "text=기타 결제",                         # «ISP/페이북» 창 첫 화면의 [기타 결제] (2026-12-20 화면 확인)
    "cert_pay": "text=인증서 등록/결제",                    # 그다음 목록의 [인증서 등록/결제] → 일반결제(ISP) 창이 뜬다
    "password": "input[type=password]",
    "go": "text=결제진행",
    "done_text": ["주문이 완료", "주문완료", "결제가 완료", "결제완료", "주문 완료"],
}


def _sel():
    s = dict(SEL)
    p = order_pay.CONFIG_DIR / "order_checkout_auction_selectors.json"
    if p.exists():
        s.update(json.loads(p.read_text(encoding="utf-8")))
    return s


def _step(msg):
    print("▶", msg, flush=True)


def _find(pages, selector, timeout=20):
    """주어진 페이지들과 그 프레임에서 보이는 첫 요소 (새 창이 뜨는 걸 기다린다)"""
    end = time.time() + timeout
    while time.time() < end:
        for pg in list(pages()):
            for fr in pg.frames:
                try:
                    loc = fr.locator(selector).first
                    if loc.count() and loc.is_visible():
                        return loc
                except Exception:
                    pass
        time.sleep(0.5)
    return None


def native_isp():
    """«일반결제(ISP)» 창이 브라우저가 아니라 별도 프로그램(VPWalletLauncherC.exe)의 창인가 — 2026-12-20 옥션에서 실측: 그렇다.
    이 창은 브라우저 도구로 읽거나 입력할 수 없으므로 자동 입력(web)은 하지 않고 사람이 입력한다."""
    try:
        import win32gui
        import win32process
        import psutil
    except ImportError:
        return False
    hit = []

    def cb(h, _):
        if win32gui.IsWindowVisible(h):
            try:
                if psutil.Process(win32process.GetWindowThreadProcessId(h)[1]).name().lower().startswith("vpwallet"):
                    hit.append(h)
            except Exception:
                pass
    win32gui.EnumWindows(cb, None)
    return bool(hit)


def wait_isp(web_box, timeout=40):
    """별도 프로그램 ISP 창이 뜨면 True, 웹 비밀번호 칸이 먼저 보이거나 시간이 다 되면 False."""
    end = time.time() + timeout
    while time.time() < end:
        if native_isp():
            return True
        try:
            if web_box():
                return False
        except Exception:
            pass                                   # 팝업이 닫히며 별도 창으로 넘어가는 중
        time.sleep(0.5)
    return False


def _total(page):
    try:
        return int(re.sub(r"[^0-9]", "", page.locator(".total-amount").first.inner_text()))
    except Exception:
        return None


def shows_amount(pages, amount):
    """열린 결제창 글자에 승인 금액이 «12,300원» 꼴로 보이는가. 못 읽으면 False — 그러면 비밀번호를 넣지 않고 사람에게 넘긴다."""
    for p in pages:
        for fr in ([] if p.is_closed() else p.frames):
            try:
                text = fr.locator("body").inner_text(timeout=2000)
            except Exception:
                continue
            if amount in {int(x.replace(",", "")) for x in re.findall(r"(\d[\d,]*)\s*원", text)}:
                return True
    return False


NO_AMOUNT = "결제창에서 승인 금액을 확인하지 못했습니다 — 비밀번호를 넣지 않았습니다. 금액을 눈으로 확인하고 사람이 이어서 하세요"


def finish(ctx, page, no, amount, mode, real, unattended=False, wait_min=10):
    """주문서 페이지(page)에서 이어 간다. 결과 dict {결과, 주문번호, 금액} 를 돌려준다."""
    res = {"금액": amount, "방식": mode, "실결제": real, "결과": "", "주문번호": None}
    if real and order_guard.is_practice(no):
        res["결과"] = "연습 접수는 실제로 결제할 수 없습니다."
        return res
    sel = _sel()
    total = _total(page)
    _step(f"주문서 결제 금액 {total:,}원 / 승인 금액 {amount:,}원" if total else "주문서 금액을 읽지 못했습니다")
    if total != amount:
        res["결과"] = "주문서 금액과 승인 금액이 다릅니다 — 멈춥니다 (새 승인이 필요합니다)"
        return res
    if not real:
        _step("[연습] 이대로면: [결제하기] → «맞아요» → "
              + ("ISP 창에서 결제비밀번호(CMD 입력) → [결제진행]" if mode == "web" else "여기서 멈추고 사람이 ISP 인증서·비밀번호·[결제진행]")
              + " 을 합니다. 아무것도 누르지 않았습니다.")
        res["결과"] = "연습 완료"
        return res
    pw = None
    if mode == "web":
        pw = order_secret.get()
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
    if not order_guard.consume_approval(no, amount, mall="auction", require_real_pay=True):
        st = order_guard.pay_state(no, "auction")
        res["결과"] = "결제하지 않았습니다. " + order_guard.PAY_WHY[st] if st else "결제할 수 없습니다. 위젯의 실결제 허용, 일시정지, 옥션 승인과 한도를 확인해 주세요."
        return res
    known = set(map(id, ctx.pages))
    _step("[결제하기] 누름")
    page.locator(sel["pay_button"]).last.click()
    ok = _find(lambda: ctx.pages, sel["confirm"], 15)
    if ok:
        label = re.sub(r"[\s,]", "", ok.inner_text())
        if str(amount) not in re.findall(r"(\d+)원", label):              # 단추에 적힌 결제 금액이 승인 금액과 다르면 누르지 않는다
            res["결과"] = "«맞아요» 단추의 결제 금액이 승인 금액과 다릅니다 — 누르지 않고 멈춥니다 (창을 직접 확인하세요)"
            return res
        _step("«맞아요» 누름 (배송지 확인 창 · 단추 금액 일치)")
        ok.click()
    else:
        _step("«맞아요» 창이 없어 그냥 이어 갑니다")
    pop = None
    end_pop = time.time() + 20
    while time.time() < end_pop and pop is None:         # «ISP/페이북» 창
        try:
            pop = next((q for q in ctx.pages if id(q) not in known and ("isp" in q.url.lower() or "페이북" in (q.title() or ""))), None)
        except Exception:
            pop = None                                      # 창이 넘어가는 중 — 다음 바퀴에 다시
        time.sleep(0.5)
    if pop is not None:
        for label, key in (("기타 결제", "other_pay"), ("인증서 등록/결제", "cert_pay")):
            el = _find(lambda: [pop] if not pop.is_closed() else [], sel[key], 15)
            if not el:
                _step(f"«{label}» 를 찾지 못했습니다 — 지금 화면에서 사람이 이어서 하세요")
                break
            _step(f"«{label}» 누름")
            try:
                el.click()
            except Exception:
                break                                 # 창이 닫히며 다음 창으로 넘어간 경우
            time.sleep(2)
    else:
        _step("«ISP/페이북» 창을 찾지 못했습니다 — 지금 화면에서 사람이 이어서 하세요")
    if mode == "web" and wait_isp(lambda: _find(lambda: [p for p in ctx.pages if id(p) not in known], sel["password"], 0.5)):
        import order_isp
        _step("일반결제(ISP) 창은 별도 프로그램 창입니다 — 윈도우 창으로 비밀번호를 입력합니다")
        ok_, why_ = order_isp.auto_pay(amount, pw)
        pw = None
        _step(why_ + (" (기다리는 중)" if ok_ else " — 사람이 이어서 하세요 (기다리는 중)"))
        mode = "done"
    if mode == "web":
        box = _find(lambda: [p for p in ctx.pages if id(p) not in known], sel["password"], 30)      # 새로 뜬 결제창에만 넣는다 (옥션 화면·다른 탭의 비밀번호 칸에는 넣지 않는다)
        if not box:
            res["결과"] = "비밀번호 칸을 찾지 못했습니다(보안 키패드일 수 있음) — 사람이 이어서 하세요"
            pw = None
        elif not shows_amount([p for p in ctx.pages if id(p) not in known], amount):
            res["결과"] = NO_AMOUNT
            pw = None
        else:
            box.click()
            box.type(pw, delay=80)
            pw = None
            go = _find(lambda: [p for p in ctx.pages if id(p) not in known], sel["go"], 10)
            if not go:
                res["결과"] = "[결제진행] 을 찾지 못했습니다 — 사람이 이어서 하세요"
            else:
                _step("[결제진행] 누름")
                go.click()
        if res["결과"]:
            _step(res["결과"])
            res["결과"] = ""
    elif mode == "manual":
        _step("«일반결제(ISP)» 창에서 인증서 선택 · 결제비밀번호 · [결제진행] 을 사람이 하세요 (기다리는 중)")
    end = time.time() + wait_min * 60
    while time.time() < end:
        if page.is_closed():
            break
        try:
            body = page.locator("body").inner_text(timeout=3000)
            if page.url != order_url and any(t in body and t not in before for t in sel["done_text"]):
                m = re.search(r"주문번호\D{0,10}(\d{8,20})", body)
                res["주문번호"] = m.group(1) if m else None
                res["결과"] = "결제 완료" + ("" if m else " (주문번호를 못 읽음 — 주문내역에서 확인)")
                return res
        except Exception:
            pass
        time.sleep(3)
    res["결과"] = f"{wait_min}분 안에 완료 화면을 확인하지 못했습니다 — 옥션 주문내역에서 결제됐는지 먼저 확인하세요 (확인 전에는 이 건을 다시 결제하지 않습니다)"
    return res
