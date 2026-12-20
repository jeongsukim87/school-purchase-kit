# -*- coding: utf-8 -*-
r"""«일반결제(ISP)» 창(별도 프로그램 VPWalletLauncherC.exe) 다루기 — 창과 결제비밀번호 칸·[결제진행] 단추를 찾고 읽는다.

  .\.venv\Scripts\python.exe -X utf8 order_isp.py 상태       읽기만: 창·칸·단추를 찾았는지, 표시된 금액, 칸에 몇 글자 들어 있는지(글자 자체는 읽지 않는다)
  .\.venv\Scripts\python.exe -X utf8 order_isp.py 입력시험   ★선생님이 직접 실행★ 비밀번호 칸에 가짜 숫자 6자리를 프로그램이 넣을 수 있는지 시험하고 바로 지운다

ISP 창이 떠 있는 상태(옥션·11번가 주문서 → [결제하기] → «맞아요» → 기타 결제 → 인증서 등록/결제)에서 쓴다.
«입력시험» 은 결제를 진행하지 않는다 — [결제진행] 은 누르지 않고, 넣은 가짜 숫자는 시험 직후 지운다. AI 가 대신 돌리지 않는다.

실제 결제에서 쓰는 함수 (order_checkout / order_checkout_auction 이 부른다):
  find()  → ISP 창 정보 또는 None   ·  amount_text(info)  ·  filled_len(info)
  fill(info, 비밀번호)  → 칸에 넣고 글자 수가 맞는지 확인한다 (비밀번호는 출력하지 않는다)
  press_go(info)  → [결제진행] 을 누른다

2026-12-20 실측한 창 구조 (바뀌면 여기부터 고친다): 최상위 #32770(약 650x450) 안에 Edit(결제비밀번호) · MFCButton(PC 저장매체 등) ·
이름 없는 MFCButton 두 개(결제진행, 키보드 보안) · Static «NN,NNN 원». 오른쪽에 Internet Explorer_Server 안내 창이 따로 붙는다.
"""
import re
import sys
import time

try:
    import psutil
    import win32con
    import win32gui
    import win32process
except ImportError:                       # pywin32·psutil 이 없으면 이 파일의 기능은 쓸 수 없다
    win32gui = None


def _children(h):
    out = []
    win32gui.EnumChildWindows(h, lambda c, _: out.append(c), None)
    return out


def find():
    """보이는 ISP 창을 찾아 {top, edit, go, keysec, amount} 를 돌려준다. 없으면 None."""
    if win32gui is None:
        return None
    tops = []

    def cb(h, _):
        if win32gui.IsWindowVisible(h):
            try:
                if psutil.Process(win32process.GetWindowThreadProcessId(h)[1]).name().lower().startswith("vpwallet"):
                    tops.append(h)
            except Exception:
                pass
    win32gui.EnumWindows(cb, None)
    for top in tops:
        kids = _children(top)
        edits = [c for c in kids if win32gui.GetClassName(c) == "Edit" and win32gui.IsWindowVisible(c)]
        if not edits:
            continue
        amount = next((win32gui.GetWindowText(c) for c in kids if re.fullmatch(r"[\d,]+\s*원", win32gui.GetWindowText(c) or "")), "")
        blank = [c for c in kids if win32gui.GetClassName(c) == "MFCButton" and win32gui.IsWindowVisible(c) and not win32gui.GetWindowText(c)]
        blank.sort(key=lambda c: win32gui.GetWindowRect(c)[1], reverse=True)      # 아래쪽 이름 없는 단추 = [결제진행]
        go = blank[0] if blank else None
        keysec = next((c for c in blank if c != go), None)
        return {"top": top, "edit": edits[0], "go": go, "keysec": keysec, "amount": amount}
    return None


def amount_text(info):
    return info["amount"] if info else ""


def filled_len(info):
    """창에 물어본 글자 수. ★보안 프로그램이 글자를 따로 보관하면 화면에는 써져도 0 으로 답한다 (2026-12-20 실측) — 확인은 ink() 로 한다."""
    return win32gui.SendMessage(info["edit"], win32con.WM_GETTEXTLENGTH, 0, 0)


def ink(info):
    """칸 그림에서 «글자가 찍힌 점» 의 수 — 칸 모양만 보고 값은 읽지 않는다. 터미널 창이 위에 겹쳐 있어도 되도록 창 자체를 그려 온다(PrintWindow).
    비었을 때보다 늘었으면 칸에 뭔가 써진 것이다."""
    import win32ui
    from PIL import Image
    h = info["top"]
    l, t, r, b = win32gui.GetWindowRect(h)
    el, et, er, eb = win32gui.GetWindowRect(info["edit"])
    w, hh = r - l, b - t
    dc = win32gui.GetWindowDC(h)
    src = win32ui.CreateDCFromHandle(dc)
    mem = src.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(src, w, hh)
    mem.SelectObject(bmp)
    ctypes_ok = __import__("ctypes").windll.user32.PrintWindow(h, mem.GetSafeHdc(), 2)      # 2 = PW_RENDERFULLCONTENT
    info_ = bmp.GetInfo()
    raw = bmp.GetBitmapBits(True)
    im = Image.frombuffer("RGB", (info_["bmWidth"], info_["bmHeight"]), raw, "raw", "BGRX", 0, 1)
    mem.DeleteDC(); src.DeleteDC(); win32gui.ReleaseDC(h, dc); win32gui.DeleteObject(bmp.GetHandle())
    box = (el - l + 3, et - t + 3, er - l - 3, eb - t - 3)
    return sum(im.crop(box).convert("L").histogram()[:110]) if ctypes_ok else -1


def _clear(info, extra=8):
    """칸 비우기: 보안 칸은 WM_SETTEXT 로 안 지워질 수 있어 백스페이스를 충분히 보낸다."""
    win32gui.SendMessage(info["edit"], win32con.WM_SETTEXT, 0, "")
    for _ in range(extra + filled_len(info)):
        win32gui.SendMessage(info["edit"], win32con.WM_CHAR, 8, 0)
        time.sleep(0.02)


def fill(info, pw):
    """비밀번호 칸을 비우고 한 글자씩 넣는다. 들어간 글자 수가 같으면 True (글자 내용은 읽지 않는다)."""
    _clear(info)
    base = ink(info)
    for ch in pw:
        win32gui.SendMessage(info["edit"], win32con.WM_CHAR, ord(ch), 0)
        time.sleep(0.08)
    time.sleep(0.3)
    return ink(info) > base + 3 * len(pw) // 2


def press_go(info):
    if not info or not info["go"]:
        return False
    win32gui.SendMessage(info["go"], win32con.BM_CLICK, 0, 0)
    return True


def _lv_count(top):
    lv = next((c for c in _children(top) if win32gui.GetClassName(c) == "SysListView32" and win32gui.IsWindowVisible(c)), None)
    if lv is None:
        return None, 0
    return lv, win32gui.SendMessage(lv, 0x1004, 0, 0)                # LVM_GETITEMCOUNT


def auto_pay(amount, pw, wait_sec=40):
    """ISP 창에서 사람 손 없이: 금액 확인 → (등록된 ISP 가 있으면) 첫 항목 선택 → 비밀번호 입력 확인 → [결제진행].
    (성공 여부, 메시지). 어느 단계든 확신이 없으면 아무것도 누르지 않고 (False, 이유) — 그러면 호출한 쪽이 «사람이 이어서» 로 넘어간다.
    비밀번호는 어디에도 출력하지 않는다."""
    end = time.time() + wait_sec
    info = None
    while time.time() < end and not info:
        info = find()
        time.sleep(0.5)
    if not info:
        return False, "ISP 창을 찾지 못했습니다"
    shown = int(re.sub(r"[^0-9]", "", info["amount"]) or 0)
    if shown != amount:
        return False, f"ISP 창의 금액({shown:,}원)이 승인 금액({amount:,}원)과 다릅니다"
    if not info["go"] or not win32gui.IsWindowEnabled(info["edit"]):
        return False, "비밀번호 칸이나 [결제진행] 단추를 쓸 수 없는 상태입니다"
    lv, n = _lv_count(info["top"])
    if lv is not None:
        if n < 1:
            return False, "등록된 ISP 가 없습니다 (이 PC 의 ISP 인증서를 먼저 등록해야 합니다)"
        win32gui.SendMessage(lv, 0x102B, 0, _lvitem(3))                # LVM_SETITEMSTATE: 첫 항목 선택
    elif "등록된 ISP" in "".join(win32gui.GetWindowText(c) for c in _children(info["top"]) if win32gui.IsWindowVisible(c)):
        return False, "등록된 ISP 가 없습니다 (이 PC 의 ISP 인증서를 먼저 등록해야 합니다)"
    if not fill(info, pw):
        return False, "비밀번호 칸에 입력된 것을 확인하지 못했습니다 (보안 프로그램이 막았을 수 있습니다)"
    time.sleep(0.5)
    if not press_go(info):
        return False, "[결제진행] 단추를 찾지 못했습니다"
    return True, "[결제진행] 누름"


def _lvitem(state):
    """LVITEM 구조체 중 state·stateMask 만 쓰는 최소 구조 (LVM_SETITEMSTATE 용). state=3: 선택+초점"""
    import ctypes

    class LVITEM(ctypes.Structure):
        _fields_ = [("mask", ctypes.c_uint), ("iItem", ctypes.c_int), ("iSubItem", ctypes.c_int), ("state", ctypes.c_uint),
                    ("stateMask", ctypes.c_uint), ("pszText", ctypes.c_void_p), ("cchTextMax", ctypes.c_int), ("iImage", ctypes.c_int),
                    ("lParam", ctypes.c_void_p)]
    it = LVITEM()
    it.state, it.stateMask = state, 3
    _lvitem.keep = it
    return ctypes.addressof(it)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "상태"
    if win32gui is None:
        sys.exit("pywin32·psutil 이 없어 쓸 수 없습니다.")
    info = find()
    if not info:
        sys.exit("ISP 창을 찾지 못했습니다. «기타 결제 → 인증서 등록/결제» 로 일반결제(ISP) 창을 먼저 띄워 주세요. 잘못하신 게 아닙니다.")
    print(f"ISP 창 찾음 · 표시 금액 {info['amount'] or '(못 읽음)'} · 비밀번호 칸 {'있음' if info['edit'] else '없음'} · "
          f"[결제진행] 단추 {'있음' if info['go'] else '없음'} · 현재 칸의 찍힌 점 수 {ink(info)}")
    if cmd == "상태":
        return 0
    if cmd == "입력시험":
        import getpass
        print("\n가짜 숫자 6자리(비밀번호가 아닌 임의의 숫자)를 칸에 넣어 보고, 들어갔는지 글자 수만 확인한 뒤 바로 지웁니다. 결제는 진행하지 않습니다.")
        if input("직접 시험하시겠어요? [y/N] ").strip().lower() != "y":
            return 0
        _clear(info)
        before = ink(info)
        ok = fill(info, "135790")
        after = ink(info)
        _clear(info)
        time.sleep(0.3)
        print(f"결과: 칸에 찍힌 점 수 {before} → {after} (창이 답한 글자 수 {filled_len(info)} — 보안 칸은 0 으로 답할 수 있음) → "
              + ("칸에 써졌습니다 (프로그램이 입력할 수 있습니다)." if ok else "칸 모양이 바뀌지 않았습니다 (보안 프로그램이 막고 있을 수 있습니다)."))
        print(f"지운 뒤 찍힌 점 수 {ink(info)} (처음 {before}과 비슷하면 잘 지워진 것입니다)")
        print("→ 시험 중에 ISP 창의 비밀번호 칸에 점·별이 보였는지(예/아니오)도 알려 주세요. 그 답으로 이 측정이 맞는지 보정합니다.")
        return 0 if ok else 1
    print("사용법: 상태 | 입력시험")
    return 2


if __name__ == "__main__":
    sys.exit(main())
