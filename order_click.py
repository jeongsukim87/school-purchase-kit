"""허락받은 동안만 크롬의 구글 권한 단추를 확인한다. .참고/webapp_참고.py에서 필요한 부분만 사용."""
import os
import re
import subprocess
import threading
import time
import webbrowser
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

SETTINGS = "https://script.google.com/home/usersettings"
HOSTS = ("accounts.google.com", "script.google.com", "script.googleusercontent.com")


def _windows():
    import psutil
    import win32gui
    import win32process
    found = set()

    def look(h, _):
        try:
            if (win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) == "Chrome_WidgetWin_1" and win32gui.GetWindowText(h)
                    and psutil.Process(win32process.GetWindowThreadProcessId(h)[1]).name().lower() == "chrome.exe"):
                found.add(h)
        except Exception:
            pass
    win32gui.EnumWindows(look, None)
    return found


def open_window(url):
    """크롬 새 창을 띄워 맨 앞으로 가져온다. 이미 열린 창의 탭으로 열리면 뒤에 숨어 선생님이 못 찾는다 (2026-12-30 실제로 겪음)."""
    chrome = next((p for f in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA") if os.environ.get(f)
                   for p in [Path(os.environ[f]) / "Google/Chrome/Application/chrome.exe"] if p.is_file()), None)
    if not chrome:
        return webbrowser.open(url)
    try:
        before = _windows()
        subprocess.Popen([str(chrome), "--new-window", url])
        for _ in range(20):
            time.sleep(0.5)
            new = _windows() - before
            if new:
                from pywinauto import Desktop
                win = Desktop(backend="uia").window(handle=new.pop()).wrapper_object()
                win.set_focus()
                break
    except Exception:            # 창은 떴는데 앞으로만 못 가져온 경우 — 작업 표시줄에서 고를 수 있다
        pass
    return True


def trusted(address, settings=False):
    url = urlsplit(address if "://" in address else "https://" + address)
    return (url.scheme == "https" and url.netloc in HOSTS and
            (not settings or (url.netloc == "script.google.com" and url.path.rstrip("/") == "/home/usersettings")))


def next_button(names, title, settings=False):
    """현재 문서의 보이는 요소만 받는다. 계정·인증 화면이나 애매한 버튼은 사람이 처리한다."""
    if not title:
        return
    app = re.compile(r"(?<!\w)" + re.escape(title) + r"(?=에서|이[가 ]|[이가은는을를]\s|\W|$)", re.I)
    if not settings and not any(app.search(n) for _, n in names):      # 설정 화면에는 앱 이름이 없다 (주소는 trusted 가 그 화면 하나로 좁힌다)
        return
    if len({m.lower() for _, n in names for m in re.findall(r"[\w.+-]+@[\w.-]+", n)}) > 1:
        return
    if any(k == "Edit" or re.search(r"계정 선택|계정을 선택|choose an account|2단계 인증|2-step verification|비밀번호 입력|enter your password", n, re.I)
           for k, n in names):
        return

    def pick(test):
        hits = [i for i, (k, n) in enumerate(names) if test(k, n.strip().lower())]
        return hits[0] if len(hits) == 1 else None

    if settings:
        return pick(lambda k, n: k in ("CheckBox", "Button", "Switch") and "apps script api" in n)
    press = ("Button", "Hyperlink")
    go = pick(lambda k, n: k in press and app.search(n) and ("이동" in n or n.startswith("go to ")))
    if go is not None:
        return go
    for words in (("모두 선택", "select all"), ("허용", "allow"), ("계속", "continue"),
                  ("권한 검토", "review permissions"), ("고급", "advanced")):
        i = pick(lambda k, n: k in (("CheckBox",) if words[0] == "모두 선택" else press) and n in words)
        if i is not None:
            return i


def step(desktop, title, pressed, done, settings=False):
    import win32gui
    import win32process
    import psutil
    win = desktop.window(handle=win32gui.GetForegroundWindow()).wrapper_object()
    if win.class_name() != "Chrome_WidgetWin_1":
        return
    if psutil.Process(win32process.GetWindowThreadProcessId(win.handle)[1]).name().lower() != "chrome.exe":
        return
    bar = next(c for c in win.descendants(control_type="Edit")
               if c.element_info.name in ("주소 및 검색창", "주소 및 검색 창", "Address and search bar"))
    parent = bar.parent()
    while parent and parent != win:
        if parent.element_info.control_type == "Document":
            return
        parent = parent.parent()
    address = bar.get_value()
    if not trusted(address, settings):
        return
    doc = next(c for c in win.descendants(control_type="Document") if c.is_visible())
    items = [c for c in doc.descendants() if c.is_visible() and c.element_info.control_type in
             ("Button", "Hyperlink", "CheckBox", "Switch", "Text", "Edit", "Heading", "ListItem")]
    names = [(c.element_info.control_type, c.element_info.name or "") for c in items]
    for i, (kind, name) in enumerate(names):
        if kind == "CheckBox" and name.lower() in ("모두 선택", "select all") and items[i].get_toggle_state() == 1:
            names[i] = (kind, "")
    i = next_button(names, title, settings)
    if i is None or win32gui.GetForegroundWindow() != win.handle or bar.get_value() != address:
        return
    item = items[i]
    key = (address.split("?")[0], names[i][1])
    if key in pressed or not item.is_enabled() or done.is_set():
        return
    if settings or names[i][0] == "CheckBox":
        state = item.iface_toggle.CurrentToggleState
        if state == 1:
            return True
        if state != 0:
            return
        item.iface_toggle.Toggle()
    else:
        item.invoke()
    pressed.add(key)
    return True


def approve(title, done, settings=False):
    import pythoncom
    pythoncom.CoInitialize()
    try:
        from pywinauto import Desktop
        desktop = Desktop(backend="uia")
        pressed = set()
        end = time.monotonic() + (60 if settings else 480)
        while time.monotonic() < end and not done.wait(1):
            try:
                if step(desktop, title, pressed, done, settings) and settings:
                    return
            except Exception:  # 화면 전환 중이거나 주소·스위치 상태를 확인할 수 없으면 건드리지 않는다.
                continue
    except ImportError:
        return
    finally:
        pythoncom.CoUninitialize()


@contextmanager
def watching(title):
    done = threading.Event()
    worker = threading.Thread(target=approve, args=(title, done), daemon=True)
    worker.start()
    try:
        yield
    finally:
        done.set()
        worker.join(timeout=2)


def enable_api(title):
    print("Apps Script API 설정을 엽니다. 저절로 켜지지 않으면 직접 스위치를 켜세요. 1분 안에 다시 확인합니다.", flush=True)
    if open_window(SETTINGS):
        approve(title, threading.Event(), settings=True)
        time.sleep(2)
