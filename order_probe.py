# -*- coding: utf-8 -*-
"""결제 팝업(페이북/ISP)이 «웹 화면인지, 별도 프로그램 창인지» 읽기만 해서 알려 준다. 아무것도 누르거나 입력하지 않는다.

  1) order_pay.py 로 11번가 주문서를 열어 둔 크롬 창에서, 사람이 [결제하기] → 기타 결제 → 인증서 등록/결제 까지 눌러
     «일반결제(ISP)» 창이 떠 있는 상태로 둔다 (결제진행은 누르지 않는다)
  2) .\\.venv\\Scripts\\python.exe -X utf8 order_probe.py        (옥션 창이면 맨 뒤에 --옥션)

보여 주는 것: 크롬이 가진 탭·팝업 주소와 그 안의 보이는 버튼 글자 / 입력칸 종류(값은 읽지 않는다) / 윈도우 최상위 창 제목 중 ISP·페이북·결제 관련
"""
import sys

from playwright.sync_api import sync_playwright

import order_pay

JS = """() => {
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  return {
    buttons: [...document.querySelectorAll('button,a,[role=button],input[type=button],input[type=submit]')].filter(vis)
              .map(e => (e.innerText || e.value || e.getAttribute('aria-label') || '').trim().slice(0, 30)).filter(Boolean).slice(0, 25),
    inputs: [...document.querySelectorAll('input,textarea,select')].filter(vis)
              .map(e => ({type: e.type, id: e.id || '', name: e.name || '', ph: (e.placeholder || '').slice(0, 20), ro: e.readOnly, cls: (e.className || '').toString().slice(0, 30)})).slice(0, 15),
    iframes: [...document.querySelectorAll('iframe')].map(f => (f.src || '').slice(0, 80)).slice(0, 8),
    canvas: document.querySelectorAll('canvas').length
  };
}"""


def native_windows():
    try:
        import win32gui
    except ImportError:
        return ["(pywin32 가 없어 윈도우 창 목록은 건너뜀)"]
    out = []

    def cb(h, _):
        if win32gui.IsWindowVisible(h):
            t = win32gui.GetWindowText(h)
            if any(k in t for k in ("ISP", "페이북", "BC", "비씨", "결제", "인증서", "보안")):
                out.append(f"{t[:50]}  [{win32gui.GetClassName(h)}]")
    win32gui.EnumWindows(cb, None)
    return out


def main():
    if "--옥션" in sys.argv:                 # 옥션 전용 크롬(9334)에 붙는다 — 읽기만 하는 것은 같다
        order_pay.PORT = 9334
    with sync_playwright() as p:
        br = p.chromium.connect_over_cdp(f"http://127.0.0.1:{order_pay.PORT}")
        for ci, ctx in enumerate(br.contexts):
            for pg in ctx.pages:
                print(f"\n[탭] {pg.url[:90]}  제목: {pg.title()[:40]}")
                for fr in pg.frames:
                    try:
                        info = fr.evaluate(JS)
                    except Exception as e:
                        print("   (읽기 실패:", type(e).__name__, ")")
                        continue
                    if not (info["buttons"] or info["inputs"] or info["canvas"]):
                        continue
                    print(f"  프레임 {fr.url[:70]}")
                    print("    버튼:", info["buttons"])
                    print("    입력칸:", info["inputs"])
                    if info["canvas"]:
                        print("    canvas:", info["canvas"], "(그림으로 그려진 화면이면 자동 입력이 어렵다)")
    print("\n[윈도우 창]")
    for w in native_windows():
        print("  ", w)


if __name__ == "__main__":
    import order_errors
    sys.exit(order_errors.run("기타", main))
