# -*- coding: utf-8 -*-
r"""결제용 PC 위젯 — «작은 화면 + 큰 창» 구조의 품의결제 도우미.

  .\.venv\Scripts\python.exe -X utf8 order_widget.py          띄운다 (설정이 있으면 작은 화면, 없으면 처음 설정)
  .\.venv\Scripts\python.exe -X utf8 order_widget.py --shot 경로.png   창을 그려 PNG 로 저장하고 끝낸다 (시험용)

특징:
  - Tk 창 1개 안에서 작은 화면(compact) ↔ 큰 창(full)을 전환한다 (단일 타이머·폴링).
  - 전환 시 오른쪽 위 모서리를 고정하고 모니터 작업 영역 밖으로 나가지 않게 보정한다.
  - 작은 화면 위치·항상 위 설정은 %LOCALAPPDATA%\neis-automation\order_widget_pos.json 에 기억한다.
  - 설정·승인·결제 로직은 기존 order_guard·order_secret·order_collect·order_report 를 그대로 사용한다.
"""
import ctypes
import ctypes.wintypes as wt
import json
import msvcrt
import os
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from datetime import date, datetime
from pathlib import Path
from tkinter import messagebox, ttk, filedialog, simpledialog

import order_guard

# 위젯은 pythonw(창 없음)로 켜진다. 검은 창에서 돌릴 명령은 반드시 python.exe — pythonw 로 부르면 창에 아무것도 안 나오고 입력도 못 받는다.
PY = str(Path(sys.executable).with_name("python.exe")) if sys.executable.lower().endswith("pythonw.exe") else sys.executable

# ── 색상 팔레트 ──────────────────────────────────────────────────────
BG = "#f4f6f8"
SURFACE = "#ffffff"
CARD_BORDER = "#dce2ea"
HAIRLINE = "#e7ecf2"
HOVER = "#eef3f8"

GREEN = "#17615b"
GREEN_BG = "#e8f5ee"
GREEN_BORDER = "#2a8c5c"
GREEN_INK = "#13523a"

AMBER = "#8a4f00"
AMBER_BG = "#fff4e5"
AMBER_BORDER = "#e39c3d"

RED = "#b42318"
RED_BG = "#fef0ef"
RED_BORDER = "#d92d20"

DANGER_BG = "#fff8f6"
DANGER_BORDER = "#e48c7a"

INK = "#1c2b33"
SUB = "#475963"
MUTED = "#5f717a"
BTN_BG = "#e7f0ec"
BTN_BG_ALT = "#edf1f5"
BTN_WARN_BG = "#f6e7d8"

AUTOPAY_TITLE = "자동 결제 도우미 — 이 창을 닫으면 자동 결제가 멈춥니다"
COMPACT_W, COMPACT_H = 460, 326
FULL_W = 560

BASIC_FIELDS = [
    ("approver", "결제 담당자 이름 (쿨메신저)", str),
    ("approver2", "제2 결제 담당자 (휴가 때 대신)", str),
    ("max_amount_per_order", "한 건 최대 금액 (원)", int),
    ("max_amount_per_day", "하루 전체 최대 금액 (원)", int),
    ("max_orders_per_day", "하루 최대 결제 횟수 (건)", int),
]
ADV_FIELDS = [
    ("code_ttl_minutes", "승인 번호가 살아 있는 시간 (분)", int),
    ("unanswered_minutes", "답이 없을 때 접수한 분께 알리는 시간 (분)", int),
    ("daily_time", "카드 사용 기록 보내는 시각 (예 16:00)", str),
]
FIELDS = BASIC_FIELDS + ADV_FIELDS

FIELD_TIPS = {
    "approver": "결제를 승인할 담당 선생님의 쿨메신저 표시 이름을 적으세요. 여기에 적은 한 분이 보낸 «진행» 답장만 승인으로 인정됩니다. (여러 명이나 그룹 이름은 쓸 수 없습니다)",
    "max_amount_per_order": "주문 1건당 결제할 수 있는 가장 큰 금액입니다. 이 금액을 넘는 주문은 승인 요청과 결제가 자동으로 막힙니다. 처음에는 낮게 두고 시작하면 안전합니다.",
    "max_amount_per_day": "오늘 하루 동안 승인·결제할 수 있는 전체 합계 한도입니다. 하루 합계가 이 금액을 넘으면 그날은 더 이상 결제되지 않습니다.",
    "max_orders_per_day": "오늘 하루 동안 승인·결제할 수 있는 최대 횟수입니다. 실수로 여러 번 결제되는 것을 막아 줍니다.",
    "approver2": "결제 담당 선생님이 휴가·출장일 때 대신 승인할 두 번째 선생님의 쿨메신저 표시 이름입니다. 아래 «자리 비움» 을 켜면 승인 요청·서류·카드 사용 기록이 이 분께 가고, 이 분의 «진행» 답장만 인정됩니다. 평소에는 첫째 담당자만 인정됩니다.",
    "unanswered_minutes": "승인 요청을 보냈는데 이 시간이 지나도록 «진행» 답장이 없으면, 접수한 선생님께 «결제 담당자 응답 대기 중» 이라고 알림을 보냅니다. (건마다 한 번)",
    "daily_time": "그날 카드로 결제한 건을 일자·사용내역·금액 엑셀로 만들어 결제 담당자에게 보내는 시각입니다. 평일에 보내며, 자동 발송 체크를 켠 채 [저장] 하면 새 시각으로 다시 예약됩니다.",
    "code_ttl_minutes": "결제 담당 선생님께 승인을 부탁하는 쪽지에는 일회용 번호(확인코드)가 들어갑니다. 담당 선생님이 «진행 접수번호 확인코드 금액» 으로 답장하면 승인으로 인정됩니다. 이 번호는 여기 적은 시간이 지나면 못 쓰게 되어, 오래된 쪽지로 결제되는 것을 막습니다. 보통 30분 그대로 두세요. (이 번호는 AI 채팅창에 적지 마세요)",
}


# ── DPI · 모니터 보정 · 위치 파일 ────────────────────────────────────
def _enable_dpi_awareness():
    try:
        ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-2))
    except Exception:
        pass


class _MONINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", wt.RECT),
        ("rcWork", wt.RECT),
        ("dwFlags", wt.DWORD),
    ]


def keep_on_monitor(x, y, w, h):
    """창이 화면 밖으로 나가지 않도록 가장 가까운 모니터의 작업 영역 안으로 들인다."""
    try:
        u = ctypes.windll.user32
        u.MonitorFromPoint.restype = wt.HMONITOR
        mon = u.MonitorFromPoint(wt.POINT(int(x + w / 2), int(y + h / 2)), 2)
        mi = _MONINFO()
        mi.cbSize = ctypes.sizeof(_MONINFO)
        if not mon or not u.GetMonitorInfoW(mon, ctypes.byref(mi)):
            return int(x), int(y)
        a = mi.rcWork
        w_fit = min(int(w), max(240, a.right - a.left))
        h_fit = min(int(h), max(200, a.bottom - a.top))
        x = max(a.left, min(int(x), a.right - w_fit))
        y = max(a.top, min(int(y), a.bottom - h_fit))
    except Exception:
        pass
    return int(x), int(y)


def _pos_file():
    base = Path(os.environ.get("NEIS_CONFIG_DIR") or order_guard.CONFIG_DIR)
    return base / "order_widget_pos.json"


def _load_pos():
    try:
        data = json.loads(_pos_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_pos(pos):
    safe = {}
    for k in ("x", "y", "right", "top"):
        if isinstance(pos.get(k), int):
            safe[k] = pos[k]
    if isinstance(pos.get("compact_topmost"), bool):
        safe["compact_topmost"] = pos["compact_topmost"]
    try:
        p = _pos_file()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(safe, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)
    except Exception:
        pass


# ── 말풍선 툴팁 ──────────────────────────────────────────────────────
def _console(args):
    """검은 창 명령줄. 바깥 따옴표를 한 겹 씌워야 경로에 빈칸(OneDrive 등)이 있어도 cmd 가 따옴표를 잘라 먹지 않는다."""
    return 'cmd /s /k "%s"' % subprocess.list2cmdline(args)


class ToolTip:
    """마우스를 올리면 약 0.5초 뒤 설명 말풍선을 띄우고, 떼면 없앤다 (tkinter 표준만 사용)."""

    def __init__(self, widget, text, delay=500, wrap=320):
        self.widget = widget
        self.text = text
        self.delay = delay
        self.wrap = wrap
        self._after_id = None
        self._win = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")
        widget.bind("<Destroy>", self._hide, add="+")

    def _schedule(self, event=None):
        self._cancel()
        x = (event.x_root if event else self.widget.winfo_rootx()) + 12
        y = (event.y_root if event else self.widget.winfo_rooty() + self.widget.winfo_height()) + 16
        self._after_id = self.widget.after(self.delay, lambda: self._show(x, y))

    def _cancel(self):
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _show(self, x, y):
        self._after_id = None
        if self._win is not None or not self.widget.winfo_exists():
            return
        win = tk.Toplevel(self.widget)
        win.wm_overrideredirect(True)
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass
        tk.Label(
            win, text=self.text, justify="left", wraplength=self.wrap,
            background="#fffef2", foreground=INK, relief="solid", borderwidth=1,
            font=("Malgun Gothic", 9), padx=8, pady=6,
        ).pack()
        win.update_idletasks()
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        tw, th = win.winfo_reqwidth(), win.winfo_reqheight()
        if x + tw + 8 > sw:
            x = max(8, sw - tw - 8)
        if y + th + 8 > sh:
            y = max(8, y - th - 28)
        win.wm_geometry(f"+{x}+{y}")
        self._win = win

    def _hide(self, _event=None):
        self._cancel()
        if self._win is not None:
            try:
                self._win.destroy()
            except tk.TclError:
                pass
            self._win = None


# ── 읽기 전용 상태 도우미 ────────────────────────────────────────────
def _autopay_running():
    """자동 결제 도우미(order_autopay.py)가 켜져 있는지 잠금 파일(order_autopay.lock)로 확인한다."""
    p = order_guard.CONFIG_DIR / "order_autopay.lock"
    if not p.exists():
        return False
    try:
        with p.open("r+b") as f:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        return False
    except OSError:
        return True


def _friendly_blocker(why):
    """order_guard.auto_pay_blocker 안내를 위젯의 쉬운 말에 맞춰 보여 준다."""
    if not why:
        return None
    return (
        why.replace("«실결제 허용»", "«진짜 결제 허용»")
        .replace("«자동 결제»", "«승인 답장이 오면 자동으로 결제하기»")
        .replace("일시정지 상태입니다", "«결제 잠시 멈추기» 가 켜져 있습니다")
    )


def _fetch_sheet_list():
    """접수함 대기 목록 [{no, status}, ...] — 연결이 없거나 실패하면 None (네트워크, 스레드에서 호출)."""
    try:
        import order_collect
        res = order_collect.call(action="list")
        items = res.get("list") if isinstance(res, dict) else None
        if not isinstance(items, list):
            return None
        return [
            {"no": str(x.get("no") or "").strip(), "status": str(x.get("status") or "").strip()}
            for x in items if isinstance(x, dict)
        ]
    except BaseException:
        return None


def _pending_counts():
    """접수함 대기 건수 {상태: 건수} — 연결이 없거나 실패하면 None."""
    items = _fetch_sheet_list()
    if items is None:
        return None
    out = {}
    for x in items:
        st = x["status"]
        out[st] = out.get(st, 0) + 1
    return out


def _pending_counts_raw():
    """{접수번호: 상태} (열린 건만) — 연결이 없으면 None."""
    items = _fetch_sheet_list()
    if items is None:
        return None
    return {x["no"]: x["status"] for x in items if x["no"]}


def _read_guard_readonly():
    """order_guard 상태 파일에서 승인 대기·결제 대기·오늘 완료 건을 읽기 전용으로 수집한다.

    확인코드(code)는 읽지 않으며, 승인 생성·소비·수정 함수를 절대 호출하지 않는다.
    """
    try:
        state_path = order_guard._paths()[1]
        if not state_path.exists():
            return {
                "ok": True,
                "pending_nos": set(),
                "approved_waiting": [],
                "unconfirmed": set(),
                "has_approved_history": False,
            }
        with order_guard._state_lock():
            now = datetime.now()
            s = order_guard._load(now)
            c = order_guard._cfg()
            now_iso = now.isoformat()
            today_iso = now.date().isoformat()
            pending_nos = {
                str(no) for no, p in (s.get("pending") or {}).items()
                if isinstance(p, dict) and not p.get("used") and now_iso <= str(p.get("expires_iso") or "")
            }
            approved_waiting = [
                {"no": str(a.get("no") or ""), "mall": a.get("mall", "11st"), "amount": int(a.get("amount") or 0)}
                for a in order_guard._valid_approvals(s, c, now, None)
            ]
            unconfirmed = {                    # 결제를 시작했는데 결과를 모르는 건(며칠이 지나도) + 오늘 직접 결제로 넘긴 건. 끝났는지는 장부로 확인한다
                (str(no), m)
                for no, malls in s["pay"].items() for m, x in malls.items()
                if x["state"] == "started" or (x["state"] == "handoff" and x["at"].startswith(today_iso))
            }
            has_history = bool(s.get("approved"))
        return {
            "ok": True,
            "pending_nos": pending_nos,
            "approved_waiting": approved_waiting,
            "unconfirmed": unconfirmed,
            "has_approved_history": has_history,
        }
    except Exception:
        return {
            "ok": False,
            "pending_nos": set(),
            "approved_waiting": [],
            "unconfirmed": set(),
            "has_approved_history": False,
        }


def _today_paid(ledger_rows, started, today_iso):
    """(오늘 결제가 끝난 접수 수, 결제를 시작했지만 끝났는지 모르는 접수 수) — 끝난 것은 장부의 «결제완료» 로만 센다."""
    names = {"11st": "11번가", "auction": "옥션"}
    done, paid = set(), set()
    for no, row in (ledger_rows or {}).items():
        for mall, p in (row.get("pay") or {}).items():
            if isinstance(p, dict) and p.get("stage") in ("결제완료", "서류발송"):
                paid.add((str(no), mall))
                if str(p.get("paid_at") or p.get("at") or "").startswith(today_iso):
                    done.add(str(no))
    return len(done), len({no for no, m in (started or ()) if (no, names.get(m, m)) not in paid})


def _read_ledger_readonly():
    """order_report 로컬 장부를 읽기 전용으로 불러온다."""
    try:
        import order_report
        rows = order_report._read()
        return True, (rows if isinstance(rows, dict) else {})
    except Exception:
        return False, {}


def _check_inbox_connected():
    try:
        import order_collect
        return bool(order_collect.connected())
    except Exception:
        return False


def _check_mall_profile_exists(mall="11st"):
    """부작용 없이(네트워크/소켓 대기 없이) 전용 크롬 프로필 기록 존재 여부만 본다."""
    try:
        import order_account
        prof = order_account.MALLS[mall]["profile"]
        return bool(prof.exists() and any(prof.iterdir()))
    except Exception:
        return False


# ── 메인 위젯 ────────────────────────────────────────────────────────
class Widget:
    def __init__(self, root, *, autostart=True):
        self.root = root
        self._destroyed = False
        self._autopay_proc = None
        self._autopay_started_at = 0.0
        self._sync_failed = False

        # 타이머 핸들 (단일 관리)
        self._t_ref = None
        self._t_poll = None
        self._t_toast = None
        self._t_onboard = None
        self._t_gear = None
        self._t_pos = None

        # 폴링 상태
        self._sheet_state = "loading"   # "loading" | "ok" | "error"
        self._sheet_items = None
        self._last_checked = None
        self._polling = False

        # DPI 스케일
        self.unit = max(1.0, round(root.winfo_fpixels("1i")) / 96.0)
        try:
            self._has_emoji_font = "Segoe UI Emoji" in tkfont.families(root)
        except Exception:
            self._has_emoji_font = False

        self.pos = _load_pos()
        self.compact_topmost = bool(self.pos.get("compact_topmost", True))
        self.topmost_var = tk.BooleanVar(value=self.compact_topmost)

        # 보기 모드: "compact" | "full" | "onboarding" | "onboard_done"
        cfg_init = order_guard._cfg()
        self.view_mode = "onboarding" if not cfg_init.get("approver", "").strip() else "compact"
        self._checklist_user_open = None   # None=자동, True/False=사용자 선택
        self._adv_open = False
        self._card_frames = {}

        root.title("품의결제 도우미")
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.bind("<Destroy>", self._on_destroy, add="+")
        root.bind("<Configure>", self._on_root_configure, add="+")

        # 공통 Tk 변수
        self.vars = {k: tk.StringVar() for k, _l, _t in FIELDS}
        self.retype = tk.BooleanVar()
        self.org_only = tk.BooleanVar()
        self.paused = tk.BooleanVar()
        self.away = tk.BooleanVar()
        self.daily_on = tk.BooleanVar()
        self.mode = tk.StringVar()
        self.real = tk.BooleanVar()
        self.auto = tk.BooleanVar()

        # 우클릭 메뉴
        self._build_context_menu()

        # 3개 내부 프레임 (Tk 1개 안에서 pack_forget / pack 전환)
        self.compact_frame = tk.Frame(root, bg=BG)
        self.full_frame = tk.Frame(root, bg=BG)
        self.done_frame = tk.Frame(root, bg=BG)

        self._build_compact_ui()
        self._build_full_ui()
        self._build_done_ui()

        # 마우스 휠 (큰 창에서만 스크롤)
        self.root.bind_all("<MouseWheel>", self._on_mousewheel)

        # 초기 값 로드
        self.load()
        self._apply_view_mode(self.view_mode, initial=True)
        self.refresh()
        self.poll_queue()

        if autostart:
            self.root.after(400, self._auto_start_if_ready)
            self.root.after(1500, self._check_update_quietly)

    # ── 스케일 · 글꼴 · 이모지 도우미 ────────────────────────────────
    def _u(self, px):
        return int(round(px * self.unit))

    def _f(self, size=10, bold=False):
        return ("Malgun Gothic", size, "bold") if bold else ("Malgun Gothic", size)

    def _icon_lbl(self, parent, emoji, fallback, *, size=11, bg=SURFACE, fg=INK, **kw):
        """이모지를 별도 Label 로 분리한다. Segoe UI Emoji 미지원 환경이면 보이는 기호(● ▲ ✔ ⚙ ↻)로 대체."""
        if self._has_emoji_font:
            return tk.Label(parent, text=emoji, font=("Segoe UI Emoji", size), bg=bg, fg=fg, **kw)
        return tk.Label(parent, text=fallback, font=("Malgun Gothic", size, "bold"), bg=bg, fg=fg, **kw)

    def _set_icon(self, lbl, emoji, fallback, *, fg=None, bg=None):
        text = emoji if self._has_emoji_font else fallback
        kw = {"text": text}
        if fg is not None:
            kw["fg"] = fg
        if bg is not None:
            kw["bg"] = bg
        lbl.config(**kw)

    def _bind_menu_tree(self, widget):
        if not isinstance(widget, (tk.Entry, ttk.Entry)):
            widget.bind("<Button-3>", self._popup_menu, add="+")
        for ch in widget.winfo_children():
            self._bind_menu_tree(ch)

    def _bind_click_tree(self, widget, callback, hover_bg=None, normal_bg=None):
        widget.configure(cursor="hand2")
        widget.bind("<Button-1>", lambda _e: callback(), add="+")
        if hover_bg and normal_bg:
            def _enter(_e, w=widget):
                self._tint_frame(w, hover_bg)
            def _leave(_e, w=widget):
                self._tint_frame(w, normal_bg)
            widget.bind("<Enter>", _enter, add="+")
            widget.bind("<Leave>", _leave, add="+")
        for ch in widget.winfo_children():
            self._bind_click_tree(ch, callback)

    @staticmethod
    def _tint_frame(frame, bg):
        try:
            frame.configure(bg=bg)
            for ch in frame.winfo_children():
                if isinstance(ch, (tk.Frame, tk.Label)):
                    ch.configure(bg=bg)
                    if isinstance(ch, tk.Frame):
                        Widget._tint_frame(ch, bg)
        except tk.TclError:
            pass

    # ── 우클릭 메뉴 ──────────────────────────────────────────────────
    def _build_context_menu(self):
        self.menu = tk.Menu(self.root, tearoff=0, font=self._f(9))
        self.menu.add_checkbutton(
            label="항상 위",
            variable=self.topmost_var,
            command=self._toggle_topmost,
        )
        self.menu.add_command(label="크게 보기 (설정·상세)", command=self._toggle_size_mode)
        self._menu_toggle_idx = self.menu.index("end")
        self.menu.add_command(label="지금 새로 확인", command=self.refresh_all_now)
        self.menu.add_separator()
        self.menu.add_command(label="닫기", command=self._on_close)

    def _popup_menu(self, event):
        if self._destroyed:
            return
        label = "작게 줄이기" if self.view_mode in ("full", "onboarding") else "크게 보기 (설정·상세)"
        self.menu.entryconfigure(self._menu_toggle_idx, label=label)
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                self.menu.grab_release()
            except tk.TclError:
                pass

    def _toggle_topmost(self):
        on = bool(self.topmost_var.get())
        try:
            self.root.attributes("-topmost", on)
        except tk.TclError:
            pass
        if self.view_mode == "compact":
            self.compact_topmost = on
            self.pos["compact_topmost"] = on
            _save_pos(self.pos)

    def _toggle_size_mode(self):
        if self.view_mode == "compact":
            cfg = order_guard._cfg()
            if not cfg.get("approver", "").strip():
                self.open_full(onboarding=True)
            else:
                self.open_full(onboarding=False)
        else:
            self.open_compact()

    # ── 창 크기·위치 관리 (오른쪽 위 고정 + keep_on_monitor) ──────────
    def _target_size(self, mode):
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        if mode == "compact":
            w = min(self._u(COMPACT_W), max(360, sw - 40))
            self.compact_frame.update_idletasks()
            req_h = self.compact_frame.winfo_reqheight()
            h = max(self._u(COMPACT_H), req_h + self._u(4))
            h = min(h, max(300, sh - 100))
            return w, h
        if mode == "onboard_done":
            w = min(self._u(440), max(360, sw - 40))
            h = self._u(240)
            return w, h
        # full 또는 onboarding
        w = min(self._u(FULL_W), max(420, sw - 40))
        self.full_body.update_idletasks()
        need_h = self.full_body.winfo_reqheight() + self._u(108)
        avail_h = max(self._u(460), sh - self._u(110))
        if mode == "onboarding":
            h = min(max(self._u(460), need_h), avail_h)
        else:
            h = min(max(self._u(560), need_h), avail_h)
        return w, h

    def _apply_view_mode(self, mode, *, initial=False, anchor_right_top=True, scroll_card=None):
        if self._destroyed:
            return
        prev_mode = self.view_mode

        # 전환 전 오른쪽 위 모서리 측정
        cur_right, cur_top = None, None
        if not initial:
            self.root.update_idletasks()
            cw = self.root.winfo_width()
            cx = self.root.winfo_x()
            cy = self.root.winfo_y()
            if cw > 40:
                cur_right = cx + cw
                cur_top = cy
                if prev_mode == "compact":
                    self.pos.update(x=cx, y=cy, right=cur_right, top=cur_top, compact_topmost=self.compact_topmost)
                    _save_pos(self.pos)

        self.view_mode = mode
        for f in (self.compact_frame, self.full_frame, self.done_frame):
            f.pack_forget()

        if mode == "compact":
            self.compact_frame.pack(fill="both", expand=True)
            self.root.resizable(False, False)
            self.topmost_var.set(self.compact_topmost)
            try:
                self.root.attributes("-topmost", self.compact_topmost)
            except tk.TclError:
                pass
        elif mode == "onboard_done":
            self.done_frame.pack(fill="both", expand=True)
            self.root.resizable(False, False)
            self.topmost_var.set(False)
            try:
                self.root.attributes("-topmost", False)
            except tk.TclError:
                pass
        else:
            self._configure_full_layout(onboarding=(mode == "onboarding"))
            self.full_frame.pack(fill="both", expand=True)
            self.root.resizable(False, True)
            self.topmost_var.set(False)
            try:
                self.root.attributes("-topmost", False)
            except tk.TclError:
                pass

        self.root.update_idletasks()
        new_w, new_h = self._target_size(mode)

        if initial:
            sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            if mode == "compact" and isinstance(self.pos.get("x"), int) and isinstance(self.pos.get("y"), int):
                nx, ny = self.pos["x"], self.pos["y"]
            elif mode == "compact" and isinstance(self.pos.get("right"), int) and isinstance(self.pos.get("top"), int):
                nx, ny = self.pos["right"] - new_w, self.pos["top"]
            elif mode == "compact":
                nx, ny = sw - new_w - self._u(32), self._u(36)
            else:
                nx, ny = (sw - new_w) // 2, max(self._u(36), (sh - new_h) // 2)
        elif anchor_right_top and cur_right is not None and cur_top is not None:
            nx, ny = cur_right - new_w, cur_top
        else:
            sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            nx, ny = sw - new_w - self._u(32), self._u(36)

        nx, ny = keep_on_monitor(nx, ny, new_w, new_h)
        self.root.geometry(f"{new_w}x{new_h}+{nx}+{ny}")
        self.root.update_idletasks()

        if mode in ("full", "onboarding"):
            self._update_full_scrollregion()
            if scroll_card:
                self.root.after(40, lambda k=scroll_card: self._scroll_to_card(k))
            else:
                self.full_canvas.yview_moveto(0.0)

    def _on_root_configure(self, event):
        if self._destroyed or event.widget is not self.root:
            return
        if self.view_mode == "compact":
            if self._t_pos is not None:
                try:
                    self.root.after_cancel(self._t_pos)
                except tk.TclError:
                    pass
            self._t_pos = self.root.after(400, self._save_compact_position)

    def _save_compact_position(self):
        if self._t_pos is not None:
            try:
                self.root.after_cancel(self._t_pos)
            except tk.TclError:
                pass
            self._t_pos = None
        if self._destroyed or self.view_mode != "compact":
            return
        try:
            x, y = self.root.winfo_x(), self.root.winfo_y()
            w = self.root.winfo_width()
            if w > 40:
                self.pos.update(x=x, y=y, right=x + w, top=y, compact_topmost=self.compact_topmost)
                _save_pos(self.pos)
        except tk.TclError:
            pass

    def open_compact(self, *, highlight_gear=False):
        self._apply_view_mode("compact", initial=False, anchor_right_top=True)
        self.refresh()
        if highlight_gear:
            self._highlight_gear_button()

    def open_full(self, *, onboarding=False, scroll_card=None):
        self._apply_view_mode(
            "onboarding" if onboarding else "full",
            initial=False,
            anchor_right_top=True,
            scroll_card=scroll_card,
        )
        self.refresh()

    # ── 작은 화면 UI 구성 ────────────────────────────────────────────
    def _build_compact_ui(self):
        cf = self.compact_frame
        pad = self._u(12)

        # 1) 상단 헤더 바
        header = tk.Frame(cf, bg=SURFACE, highlightbackground=CARD_BORDER, highlightthickness=1)
        header.pack(fill="x", padx=pad, pady=(pad, self._u(8)))
        h_in = tk.Frame(header, bg=SURFACE)
        h_in.pack(fill="x", padx=self._u(10), pady=self._u(7))

        # 왼쪽 제목
        t_box = tk.Frame(h_in, bg=SURFACE)
        t_box.pack(side="left")
        self._icon_lbl(t_box, "💳", "●", size=12, bg=SURFACE, fg=GREEN).pack(side="left", padx=(0, self._u(4)))
        tk.Label(t_box, text="품의결제 도우미", font=self._f(12, True), bg=SURFACE, fg=INK).pack(side="left")

        # 오른쪽 ⚙ (큰 창) + ↻ (새로고침) + 모드 배지
        self.gear_btn = tk.Button(
            h_in, text="⚙", font=self._f(12, True), bg=SURFACE, fg=SUB,
            activebackground=HOVER, relief="flat", bd=0, padx=self._u(5), pady=self._u(1),
            cursor="hand2", command=lambda: self.open_full(onboarding=not bool(order_guard._cfg().get("approver", "").strip())),
        )
        self.gear_btn.pack(side="right", padx=(self._u(2), 0))
        ToolTip(self.gear_btn, "큰 창을 열어 상세 설정과 전체 작업을 봅니다.", wrap=self._u(260))

        self.c_refresh_btn = tk.Button(
            h_in, text="↻", font=self._f(12, True), bg=SURFACE, fg=SUB,
            activebackground=HOVER, relief="flat", bd=0, padx=self._u(5), pady=self._u(1),
            cursor="hand2", command=self.refresh_all_now,
        )
        self.c_refresh_btn.pack(side="right", padx=(self._u(4), 0))
        ToolTip(self.c_refresh_btn, "오늘 현황과 접수함 목록을 지금 바로 다시 읽습니다.", wrap=self._u(260))

        # 모드 배지 (연습=초록 / 진짜 결제 허용=빨간 테두리+굵은 글씨)
        self.c_mode_box = tk.Frame(h_in, bg=GREEN_BG, highlightbackground=GREEN_BORDER, highlightthickness=1)
        self.c_mode_box.pack(side="right", padx=(self._u(6), self._u(2)))
        self.c_mode_icon = self._icon_lbl(self.c_mode_box, "🟢", "●", size=9, bg=GREEN_BG, fg=GREEN_INK)
        self.c_mode_icon.pack(side="left", padx=(self._u(6), self._u(2)), pady=self._u(2))
        self.c_mode_lbl = tk.Label(self.c_mode_box, text="연습 모드", font=self._f(9, True), bg=GREEN_BG, fg=GREEN_INK)
        self.c_mode_lbl.pack(side="left", padx=(0, self._u(7)), pady=self._u(2))
        ToolTip(self.c_mode_box, "현재 결제 모드입니다. 큰 창의 «안전·진짜 결제» 에서 바꿀 수 있습니다.", wrap=self._u(280))

        # 2) 가운데 영역: 설정 미완료 배너 OR 2×2 숫자 타일
        self.c_mid_wrap = tk.Frame(cf, bg=BG)
        self.c_mid_wrap.pack(fill="x", padx=pad)

        # (A) 설정 미완료 주황 배너
        self.c_setup_banner = tk.Frame(
            self.c_mid_wrap, bg=AMBER_BG, highlightbackground=AMBER_BORDER, highlightthickness=2,
            padx=self._u(14), pady=self._u(16),
        )
        b_row = tk.Frame(self.c_setup_banner, bg=AMBER_BG)
        b_row.pack(fill="x")
        self._icon_lbl(b_row, "▲", "▲", size=14, bg=AMBER_BG, fg=AMBER).pack(side="left", padx=(0, self._u(6)))
        tk.Label(
            b_row, text="처음 설정이 필요해요", font=self._f(12, True), bg=AMBER_BG, fg=AMBER, anchor="w",
        ).pack(side="left")
        tk.Label(
            self.c_setup_banner,
            text="결제 담당자 이름이 아직 없어요. 이름만 적고 저장하면 바로 시작할 수 있습니다.",
            font=self._f(10), bg=AMBER_BG, fg=INK, anchor="w", justify="left", wraplength=self._u(400),
        ).pack(fill="x", pady=(self._u(6), self._u(10)))
        tk.Button(
            self.c_setup_banner, text="지금 설정하기 →", command=lambda: self.open_full(onboarding=True),
            bg=GREEN, fg="white", font=self._f(10, True), relief="flat", padx=self._u(14), pady=self._u(5),
            cursor="hand2",
        ).pack(anchor="w")

        # (B) 숫자 타일 4개 (2×2)
        self.c_tiles_grid = tk.Frame(self.c_mid_wrap, bg=BG)
        self.c_tiles_grid.pack(fill="x")
        self.c_tiles_grid.columnconfigure(0, weight=1, uniform="tile")
        self.c_tiles_grid.columnconfigure(1, weight=1, uniform="tile")
        self.c_tiles = {}
        tile_specs = [
            ("pending", 0, 0, "⏳", "●", "승인 대기", "접수·답장 대기", "work"),
            ("warn", 0, 1, "⚠️", "▲", "확인·반려", "서류 확인 필요", "work"),
            ("pay_wait", 1, 0, "💳", "●", "결제 대기", "승인됨 · 결제 전", "work"),
            ("done", 1, 1, "✅", "✔", "오늘 완료", "오늘 결제 끝", "work"),
        ]
        for key, r, col, emoji, fb, title, sub, target_card in tile_specs:
            px_l = 0 if col == 0 else self._u(4)
            px_r = self._u(4) if col == 0 else 0
            py_b = self._u(6) if r == 0 else 0
            card = tk.Frame(
                self.c_tiles_grid, bg=SURFACE, highlightbackground=CARD_BORDER, highlightthickness=1,
                padx=self._u(10), pady=self._u(7),
            )
            card.grid(row=r, column=col, sticky="nsew", padx=(px_l, px_r), pady=(0, py_b))

            top_row = tk.Frame(card, bg=SURFACE)
            top_row.pack(fill="x")
            ic = self._icon_lbl(top_row, emoji, fb, size=10, bg=SURFACE, fg=SUB)
            ic.pack(side="left", padx=(0, self._u(4)))
            tl = tk.Label(top_row, text=title, font=self._f(10, True), bg=SURFACE, fg=SUB, anchor="w")
            tl.pack(side="left")

            num_lbl = tk.Label(card, text="–", font=self._f(20, True), bg=SURFACE, fg=INK, anchor="w")
            num_lbl.pack(fill="x", pady=(self._u(2), 0))

            sub_lbl = tk.Label(card, text=sub, font=self._f(9), bg=SURFACE, fg=MUTED, anchor="w")
            sub_lbl.pack(fill="x")

            self._bind_click_tree(
                card,
                lambda c_key=target_card: self.open_full(onboarding=False, scroll_card=c_key),
                hover_bg=HOVER, normal_bg=SURFACE,
            )
            self.c_tiles[key] = {"card": card, "icon": ic, "title": tl, "num": num_lbl, "sub": sub_lbl}

        # 3) 요약 정보 박스 (남은 한도 + 막대 / 자동 결제 / 마지막 확인 시각)
        info_card = tk.Frame(
            cf, bg=SURFACE, highlightbackground=CARD_BORDER, highlightthickness=1,
            padx=self._u(10), pady=self._u(7),
        )
        info_card.pack(fill="x", padx=pad, pady=(self._u(8), self._u(6)))

        # 한도 줄
        lim_row = tk.Frame(info_card, bg=SURFACE)
        lim_row.pack(fill="x")
        self._icon_lbl(lim_row, "💰", "●", size=10, bg=SURFACE, fg=GREEN).pack(side="left", padx=(0, self._u(4)))
        self.c_limit_lbl = tk.Label(
            lim_row, text="오늘 남은 한도 확인 중…", font=self._f(10, True), bg=SURFACE, fg=INK, anchor="w",
        )
        self.c_limit_lbl.pack(side="left", fill="x", expand=True)

        # 사용 막대
        self.c_limit_bar = tk.Canvas(info_card, height=self._u(7), bg="#e6ebf1", highlightthickness=0, bd=0)
        self.c_limit_bar.pack(fill="x", pady=(self._u(4), self._u(5)))
        self.c_limit_bar.bind("<Configure>", lambda _e: self._draw_limit_bar())
        self._limit_ratio = 0.0

        # 자동 결제 줄 + 마지막 확인 시각 줄
        meta_row1 = tk.Frame(info_card, bg=SURFACE)
        meta_row1.pack(fill="x")
        self._icon_lbl(meta_row1, "🤖", "●", size=10, bg=SURFACE, fg=MUTED).pack(side="left", padx=(0, self._u(4)))
        self.c_auto_lbl = tk.Label(
            meta_row1, text="자동 결제 꺼짐", font=self._f(9), bg=SURFACE, fg=MUTED, anchor="w",
        )
        self.c_auto_lbl.pack(side="left", fill="x", expand=True)

        meta_row2 = tk.Frame(info_card, bg=SURFACE)
        meta_row2.pack(fill="x", pady=(self._u(2), 0))
        self._icon_lbl(meta_row2, "🕐", "●", size=10, bg=SURFACE, fg=MUTED).pack(side="left", padx=(0, self._u(4)))
        self.c_time_lbl = tk.Label(
            meta_row2, text="마지막 확인: –", font=self._f(9), bg=SURFACE, fg=MUTED, anchor="w",
        )
        self.c_time_lbl.pack(side="left", fill="x", expand=True)

        # 4) 새 접수 가져오기 (위젯은 목록만 보므로, 서류를 받아 검증하는 일은 이 단추로 한다)
        collect_row = tk.Frame(cf, bg=BG)
        collect_row.pack(fill="x", padx=pad, pady=(0, self._u(4)))
        self.c_collect_btn = self._make_icon_btn(
            collect_row, "📥", "▼", "새 접수 가져와 검증", self.start_collect,
            bg=BTN_BG, fg=INK, hover_bg="#d8e7e1", font=self._f(9, True),
        )
        self.c_collect_btn.pack(side="left", fill="x", expand=True, padx=(0, self._u(4)))
        ToolTip(self.c_collect_btn, "접수함의 새 접수를 내려받아 품의서·견적서를 대조합니다. 검은 창에 결과가 나옵니다. 돈은 나가지 않습니다.", wrap=self._u(280))

        # 5) 맨 아래 단추 줄 (승인 요청·답장 / 결제 / 잠시 멈추기)
        btn_row = tk.Frame(cf, bg=BG)
        btn_row.pack(fill="x", padx=pad, pady=(0, pad))

        self.c_notify_btn = self._make_icon_btn(
            btn_row, "✉", "●", "승인 요청·답장", self.open_notify,
            bg=BTN_BG, fg=INK, hover_bg="#d8e7e1", font=self._f(9, True),
        )
        self.c_notify_btn.pack(side="left", fill="x", expand=True, padx=(0, self._u(4)))
        ToolTip(self.c_notify_btn, "승인 요청 쪽지를 쓰거나 담당 선생님의 «진행» 답장을 확인합니다.", wrap=self._u(280))

        self.c_pay_btn = self._make_icon_btn(
            btn_row, "💳", "●", "11번가 결제", self.start_checkout,
            bg=GREEN, fg="white", hover_bg="#124f4a", font=self._f(9, True),
        )
        self.c_pay_btn.pack(side="left", fill="x", expand=True, padx=(0, self._u(4)))
        ToolTip(self.c_pay_btn, "승인된 11번가 주문을 결제합니다. «진짜 결제 허용» 이 꺼져 있으면 연습으로만 실행됩니다.", wrap=self._u(280))

        self.c_auction_btn = self._make_icon_btn(
            btn_row, "🛒", "●", "옥션 결제", self.start_auction,
            bg=GREEN, fg="white", hover_bg="#124f4a", font=self._f(9, True),
        )
        self.c_auction_btn.pack(side="left", fill="x", expand=True)
        ToolTip(self.c_auction_btn, "승인된 옥션 주문을 결제합니다 — 장바구니에서 견적서 물품 선택 → 주문서 → 비씨카드 → [결제하기] → «맞아요» 까지 가고 ISP 창으로 이어 갑니다. «진짜 결제 허용» 이 꺼져 있으면 연습으로만 실행됩니다.", wrap=self._u(280))

        self.c_pause_btn = self._make_icon_btn(
            collect_row, "⏸", "▲", "잠시 멈추기", self._toggle_pause_quick,
            bg=BTN_BG_ALT, fg=SUB, hover_bg="#dfe5ec", font=self._f(9, True),
        )
        self.c_pause_btn.pack(side="left")
        ToolTip(self.c_pause_btn, "이 PC의 승인·결제만 잠시 멈추거나 다시 시작합니다. 선생님 접수는 계속 받습니다.", wrap=self._u(260))

        self._bind_menu_tree(cf)

    def _make_icon_btn(self, parent, emoji, fallback, text, command, *, bg, fg, hover_bg, font, align="center"):
        """이모지 Label 과 한글 Label 을 분리한 버튼 Frame (이모지가 깨져도 글자로 뜻이 통함)."""
        box = tk.Frame(parent, bg=bg, cursor="hand2", padx=self._u(8), pady=self._u(5))
        inner = tk.Frame(box, bg=bg, cursor="hand2")
        inner.pack(anchor="w" if align == "left" else "center")
        ic = self._icon_lbl(inner, emoji, fallback, size=10, bg=bg, fg=fg)
        ic.pack(side="left", padx=(0, self._u(4)))
        lbl = tk.Label(inner, text=text, font=font, bg=bg, fg=fg, cursor="hand2")
        lbl.pack(side="left")
        box._icon_lbl = ic
        box._text_lbl = lbl
        box._inner = inner
        box._bg = bg
        box._hover_bg = hover_bg

        def _paint(color):
            for w in (box, inner, ic, lbl):
                try:
                    w.configure(bg=color)
                except tk.TclError:
                    pass

        def _on_click(_e=None):
            command()

        for w in (box, inner, ic, lbl):
            w.bind("<Button-1>", _on_click, add="+")
        box.bind("<Enter>", lambda _e: _paint(box._hover_bg), add="+")
        box.bind("<Leave>", lambda _e: _paint(box._bg), add="+")
        return box

    def _style_icon_btn(self, box, emoji, fallback, text, *, bg, fg, hover_bg):
        box._bg = bg
        box._hover_bg = hover_bg
        self._set_icon(box._icon_lbl, emoji, fallback, fg=fg, bg=bg)
        box._text_lbl.config(text=text, fg=fg, bg=bg)
        box.config(bg=bg)
        box._inner.config(bg=bg)

    def _draw_limit_bar(self):
        c = self.c_limit_bar
        c.delete("all")
        w = max(10, c.winfo_width())
        h = max(4, c.winfo_height())
        ratio = max(0.0, min(1.0, self._limit_ratio))
        if ratio >= 1.0:
            color = RED
        elif ratio >= 0.8:
            color = AMBER_BORDER
        else:
            color = GREEN_BORDER
        if ratio > 0:
            c.create_rectangle(0, 0, max(3, int(w * ratio)), h, fill=color, outline="")

    def _highlight_gear_button(self):
        if self._t_gear is not None:
            try:
                self.root.after_cancel(self._t_gear)
            except tk.TclError:
                pass
        self.gear_btn.config(bg=AMBER_BG, fg=AMBER, relief="solid", bd=1)

        def _restore():
            self._t_gear = None
            if not self._destroyed and self.gear_btn.winfo_exists():
                self.gear_btn.config(bg=SURFACE, fg=SUB, relief="flat", bd=0)

        self._t_gear = self.root.after(2000, _restore)

    # ── 큰 창 UI 구성 (고정 모드바 + 스크롤 카드 + 고정 하단줄) ──────
    def _build_full_ui(self):
        ff = self.full_frame
        pad = self._u(12)

        # 1) 위쪽 고정 모드바
        topbar = tk.Frame(ff, bg=SURFACE, highlightbackground=CARD_BORDER, highlightthickness=1)
        topbar.pack(fill="x")
        tb_in = tk.Frame(topbar, bg=SURFACE)
        tb_in.pack(fill="x", padx=pad, pady=self._u(8))

        self.f_mode_box = tk.Frame(tb_in, bg=GREEN_BG, highlightbackground=GREEN_BORDER, highlightthickness=1)
        self.f_mode_box.pack(side="left")
        self.f_mode_icon = self._icon_lbl(self.f_mode_box, "🟢", "●", size=10, bg=GREEN_BG, fg=GREEN_INK)
        self.f_mode_icon.pack(side="left", padx=(self._u(7), self._u(3)), pady=self._u(3))
        self.f_mode_lbl = tk.Label(self.f_mode_box, text="연습 모드", font=self._f(10, True), bg=GREEN_BG, fg=GREEN_INK)
        self.f_mode_lbl.pack(side="left", padx=(0, self._u(8)), pady=self._u(3))

        self.f_pause_badge = tk.Frame(tb_in, bg=AMBER_BG)
        self._icon_lbl(self.f_pause_badge, "⏸", "▲", size=9, bg=AMBER_BG, fg=AMBER).pack(
            side="left", padx=(self._u(6), self._u(2)), pady=self._u(3)
        )
        tk.Label(
            self.f_pause_badge, text="잠시 멈춤 중", font=self._f(9, True), bg=AMBER_BG, fg=AMBER,
        ).pack(side="left", padx=(0, self._u(7)), pady=self._u(3))

        self.f_shrink_top_btn = tk.Button(
            tb_in, text="작게 줄이기", command=self.open_compact,
            bg=BTN_BG_ALT, fg=INK, font=self._f(9, True), relief="flat",
            padx=self._u(10), pady=self._u(4), cursor="hand2",
        )
        self.f_shrink_top_btn.pack(side="right")

        self.f_update_btn = tk.Button(
            tb_in, text="⬆ 키트 업데이트", command=self.update_kit,
            bg=BTN_BG_ALT, fg=INK, font=self._f(9), relief="flat",
            padx=self._u(8), pady=self._u(4), cursor="hand2",
        )
        self.f_update_btn.pack(side="right", padx=(0, self._u(6)))
        ToolTip(self.f_update_btn, "개발자가 고친 새 버전을 받아 바꿉니다. 설정과 접수 자료는 그대로입니다.", wrap=self._u(300))

        # 2) 가운데 스크롤 영역
        mid = tk.Frame(ff, bg=BG)
        mid.pack(fill="both", expand=True)
        self.full_canvas = tk.Canvas(mid, bg=BG, highlightthickness=0, bd=0)
        self.full_sbar = ttk.Scrollbar(mid, orient="vertical", command=self.full_canvas.yview)
        self.full_canvas.configure(yscrollcommand=self.full_sbar.set)
        self.full_sbar.pack(side="right", fill="y")
        self.full_canvas.pack(side="left", fill="both", expand=True)

        self.full_body = tk.Frame(self.full_canvas, bg=BG)
        self._full_win_id = self.full_canvas.create_window((0, 0), window=self.full_body, anchor="nw")
        self.full_body.bind("<Configure>", lambda _e: self._update_full_scrollregion())
        self.full_canvas.bind("<Configure>", self._on_full_canvas_configure)

        # (온보딩 전용 상단 환영 배너)
        self.onboard_banner = tk.Frame(
            self.full_body, bg=GREEN_BG, highlightbackground=GREEN_BORDER, highlightthickness=1,
            padx=self._u(12), pady=self._u(10),
        )
        ob_row = tk.Frame(self.onboard_banner, bg=GREEN_BG)
        ob_row.pack(fill="x")
        self._icon_lbl(ob_row, "👋", "●", size=13, bg=GREEN_BG, fg=GREEN_INK).pack(side="left", padx=(0, self._u(6)))
        tk.Label(
            ob_row, text="처음 오셨군요!", font=self._f(11, True), bg=GREEN_BG, fg=GREEN_INK, anchor="w",
        ).pack(side="left")
        tk.Label(
            self.onboard_banner,
            text="결제 담당 선생님 이름만 적고 저장하시면 됩니다. 나머지는 그대로 두어도 안전해요.",
            font=self._f(10), bg=GREEN_BG, fg=INK, anchor="w", justify="left", wraplength=self._u(480),
        ).pack(fill="x", pady=(self._u(4), 0))

        # 카드 ① ~ ⑥ 생성
        self._build_card_progress()
        self._build_card_basic()
        self._build_card_safety()
        self._build_card_work()
        self._build_card_connect()
        self._build_card_advanced()

        # 3) 아래 고정 단추줄
        bottombar = tk.Frame(ff, bg=SURFACE, highlightbackground=CARD_BORDER, highlightthickness=1)
        bottombar.pack(fill="x", side="bottom")
        bb_in = tk.Frame(bottombar, bg=SURFACE)
        bb_in.pack(fill="x", padx=pad, pady=self._u(8))

        self.msg = tk.Label(
            bb_in, text="", font=self._f(9), bg=SURFACE, fg=MUTED, anchor="w", justify="left",
            wraplength=self._u(350),
        )
        self.msg.pack(side="left", fill="x", expand=True)

        self.f_onboard_save_btn = tk.Button(
            bb_in, text="✓ 저장하고 시작하기", command=self.save_onboarding,
            bg=GREEN, fg="white", font=self._f(10, True), relief="flat",
            padx=self._u(16), pady=self._u(6), cursor="hand2",
        )
        self.f_shrink_bot_btn = tk.Button(
            bb_in, text="작게 줄이기", command=self.open_compact,
            bg=BTN_BG_ALT, fg=INK, font=self._f(9, True), relief="flat",
            padx=self._u(12), pady=self._u(5), cursor="hand2",
        )

        self._bind_menu_tree(ff)

    def _make_card(self, key, emoji, fallback, title, *, bg=SURFACE, border=CARD_BORDER, border_w=1, fg=INK):
        wrap = tk.Frame(self.full_body, bg=BG)
        card = tk.Frame(
            wrap, bg=bg, highlightbackground=border, highlightthickness=border_w,
            padx=self._u(12), pady=self._u(10),
        )
        card.pack(fill="x")
        head = tk.Frame(card, bg=bg)
        head.pack(fill="x")
        self._icon_lbl(head, emoji, fallback, size=11, bg=bg, fg=fg).pack(side="left", padx=(0, self._u(5)))
        title_lbl = tk.Label(head, text=title, font=self._f(11, True), bg=bg, fg=fg, anchor="w")
        title_lbl.pack(side="left")
        self._card_frames[key] = wrap
        return wrap, card, head, title_lbl

    # ── 카드 ① 🧭 설정 진행 ──────────────────────────────────────────
    def _build_card_progress(self):
        wrap, card, head, self.prog_title_lbl = self._make_card("progress", "🧭", "●", "설정 진행")
        self.prog_toggle_btn = tk.Button(
            head, text="▾ 접기", command=self._toggle_checklist,
            bg=SURFACE, fg=SUB, font=self._f(9), relief="flat", cursor="hand2", padx=self._u(6),
        )
        self.prog_toggle_btn.pack(side="right")

        self.prog_list_frame = tk.Frame(card, bg=SURFACE)
        self.prog_list_frame.pack(fill="x", pady=(self._u(6), 0))
        self.prog_rows = []
        for idx in range(6):
            row = tk.Frame(self.prog_list_frame, bg=SURFACE)
            row.pack(fill="x", pady=self._u(1))
            mark = tk.Label(row, text="○", font=self._f(10, True), bg=SURFACE, fg=MUTED, width=2, anchor="w")
            mark.pack(side="left")
            name = tk.Label(row, text="", font=self._f(9, True), bg=SURFACE, fg=INK, anchor="w")
            name.pack(side="left")
            detail = tk.Label(row, text="", font=self._f(9), bg=SURFACE, fg=MUTED, anchor="e")
            detail.pack(side="right")
            self.prog_rows.append((row, mark, name, detail))

    def _toggle_checklist(self):
        currently_open = bool(self.prog_list_frame.winfo_manager())
        self._checklist_user_open = not currently_open
        self._render_checklist_visibility()

    def _render_checklist_visibility(self, all_done=False):
        should_open = (not all_done) if self._checklist_user_open is None else self._checklist_user_open
        if should_open:
            if not self.prog_list_frame.winfo_manager():
                self.prog_list_frame.pack(fill="x", pady=(self._u(6), 0))
            self.prog_toggle_btn.config(text="▾ 접기")
        else:
            if self.prog_list_frame.winfo_manager():
                self.prog_list_frame.pack_forget()
            self.prog_toggle_btn.config(text="▸ 펼치기")
        self._update_full_scrollregion()

    # ── 카드 ② 👤 기본 설정 ──────────────────────────────────────────
    def _build_card_basic(self):
        wrap, card, _head, _tl = self._make_card("basic", "👤", "●", "기본 설정")
        tk.Label(
            card, text="마우스를 올리면 각 항목의 쉬운 설명이 뜹니다.",
            font=self._f(9), bg=SURFACE, fg=MUTED, anchor="w",
        ).pack(fill="x", pady=(self._u(2), self._u(6)))

        form = tk.Frame(card, bg=SURFACE)
        form.pack(fill="x")
        form.columnconfigure(0, weight=1)
        for r, (k, label, _t) in enumerate(BASIC_FIELDS):
            lbl = tk.Label(form, text=label, font=self._f(10), bg=SURFACE, fg=INK, anchor="w")
            lbl.grid(row=r, column=0, sticky="w", pady=self._u(3))
            ent = tk.Entry(form, textvariable=self.vars[k], width=18, font=self._f(10), justify="right")
            ent.grid(row=r, column=1, sticky="e", padx=(self._u(10), 0), pady=self._u(3))
            ToolTip(lbl, FIELD_TIPS[k], wrap=self._u(320))
            ToolTip(ent, FIELD_TIPS[k], wrap=self._u(320))

        self.basic_btn_row = tk.Frame(card, bg=SURFACE)
        self.basic_btn_row.pack(fill="x", pady=(self._u(10), 0))
        btn_save = tk.Button(
            self.basic_btn_row, text="저장", command=self.save,
            bg=GREEN, fg="white", font=self._f(10, True), relief="flat",
            padx=self._u(18), pady=self._u(4), cursor="hand2",
        )
        btn_save.pack(side="left")
        ToolTip(btn_save, "위에서 고친 결제 담당자 이름, 금액·횟수 한도와 고급 설정을 저장합니다. 바로 다음 승인 검사부터 적용됩니다.", wrap=self._u(320))

        btn_revert = tk.Button(
            self.basic_btn_row, text="되돌리기", command=self.load,
            bg=BTN_BG_ALT, fg=INK, font=self._f(10), relief="flat",
            padx=self._u(12), pady=self._u(4), cursor="hand2",
        )
        btn_revert.pack(side="left", padx=(self._u(8), 0))
        ToolTip(btn_revert, "아직 [저장] 하지 않은 변경 내용을 취소하고, 마지막으로 저장해 둔 설정으로 되돌립니다.", wrap=self._u(300))

    # ── 카드 ③ 🚨 안전·진짜 결제 ─────────────────────────────────────
    def _build_card_safety(self):
        wrap, card, head, _tl = self._make_card(
            "safety", "🚨", "▲", "안전 · 진짜 결제",
            bg=DANGER_BG, border=DANGER_BORDER, border_w=2, fg=RED,
        )
        self.safety_card = card
        self.safety_toast = tk.Label(head, text="", font=self._f(9, True), bg=DANGER_BG, fg=GREEN_INK)
        self.safety_toast.pack(side="right")

        tk.Label(
            card, text="이 구역의 스위치는 누르면 바로 적용됩니다. (위의 [저장] 을 따로 누르지 않아도 됩니다)",
            font=self._f(9), bg=DANGER_BG, fg=AMBER, anchor="w", justify="left", wraplength=self._u(480),
        ).pack(fill="x", pady=(self._u(3), self._u(6)))

        pause_row = tk.Frame(card, bg=DANGER_BG)
        pause_row.pack(fill="x")
        self._icon_lbl(pause_row, "⏸", "▲", size=10, bg=DANGER_BG, fg=AMBER).pack(side="left", padx=(0, self._u(2)))
        cb_pause = tk.Checkbutton(
            pause_row, text="결제 잠시 멈추기 (승인·결제만 멈춤, 접수는 받음)",
            variable=self.paused, bg=DANGER_BG, activebackground=DANGER_BG,
            font=self._f(10), fg=INK, anchor="w", command=self._toggle_pause,
        )
        cb_pause.pack(side="left", fill="x", expand=True)
        ToolTip(cb_pause, "자리를 오래 비우거나 점검할 때 켜 두세요. 이 PC의 승인·결제만 멈추고 선생님 접수는 계속 받습니다. 멈춘 동안 온 «진행» 답장은 남아 있어, 풀면 승인되고 자동 결제가 켜져 있으면 바로 결제될 수 있습니다. 이미 넘어가고 있는 결제창은 멈추지 않습니다.", wrap=self._u(320))

        cb_real = tk.Checkbutton(
            card, text="진짜 결제 허용 (꺼 두면 연습만 되고 돈이 나가지 않음)",
            variable=self.real, bg=DANGER_BG, activebackground=DANGER_BG,
            font=self._f(10, True), fg=RED, anchor="w", command=self._real_changed,
        )
        cb_real.pack(fill="x", pady=(self._u(4), 0))
        ToolTip(cb_real, "꺼 두면 결제 단추를 눌러도 연습 모드로만 움직여 실제로 돈이 나가지 않습니다. 실제 학교 카드 결제를 시작할 준비가 되었을 때만 켜세요. 이 항목을 끄면 자동 결제도 함께 꺼집니다.", wrap=self._u(320))

        cb_auto = tk.Checkbutton(
            card, text="승인 답장이 오면 자동으로 결제하기 (기본 꺼짐)",
            variable=self.auto, bg=DANGER_BG, activebackground=DANGER_BG,
            font=self._f(10), fg=INK, anchor="w", justify="left", wraplength=self._u(470),
            command=self._auto_changed,
        )
        cb_auto.pack(fill="x", pady=(self._u(2), 0))
        ToolTip(cb_auto, "담당 선생님의 «진행» 답장이 확인되면 결제용 PC가 사람 손 없이 11번가 결제까지 끝까지 진행합니다. 켜려면 ① «진짜 결제 허용» 켜기 ② «자동 입력» 선택 ③ 결제 비밀번호 저장이 모두 필요합니다. 조건이 맞으면 도우미 창이 자동으로 켜집니다. (자동 감시는 11번가만 합니다. 옥션은 «옥션 결제» 단추를 눌러 진행합니다)", wrap=self._u(320))

        self.auto_note = tk.Label(
            card, font=self._f(9), bg=DANGER_BG, fg=MUTED, anchor="w", justify="left", wraplength=self._u(450),
        )
        self.auto_note.pack(fill="x", padx=(self._u(20), 0), pady=(self._u(2), 0))

        self.helper_lbl = tk.Label(
            card, font=self._f(9), bg=DANGER_BG, fg=MUTED, anchor="w", justify="left", wraplength=self._u(450),
        )
        self.helper_lbl.pack(fill="x", padx=(self._u(20), 0), pady=(self._u(1), self._u(6)))

        tk.Frame(card, bg="#f0cfc6", height=1).pack(fill="x", pady=(self._u(2), self._u(6)))
        tk.Label(card, text="결제 방식", font=self._f(10, True), bg=DANGER_BG, fg=INK, anchor="w").pack(fill="x")

        mode_items = (
            ("manual",
             "직접 입력 (안전·기본): 인증서와 비밀번호는 선생님이 ISP 창에서 직접",
             "주문서와 결제 창을 여는 것까지만 프로그램이 돕고, 인증서 선택·비밀번호 입력·[결제진행] 은 선생님이 직접 합니다. 카드사 보안 프로그램 창(ISP 보안창)이 떠도 항상 쓸 수 있어 가장 안전합니다."),
            ("web",
             "자동 입력: 저장해 둔 결제 비밀번호를 프로그램이 ISP 창에 대신 입력",
             "미리 저장해 둔 결제 비밀번호를 프로그램이 대신 넣고 [결제진행] 까지 진행합니다. 카드 결제 창(ISP)이 일반 웹 화면이면 브라우저로, 별도 프로그램 창(VPWallet)이면 윈도우 창으로 입력합니다. 창의 금액이 승인 금액과 같을 때만, 등록된 ISP가 있을 때만 진행하고 확신이 없으면 멈춰 «사람이 이어서» 합니다. 비밀번호를 저장해 두지 않았다면 실행할 때 검은 창에서 물어봅니다."),
        )
        for val, txt, tip_txt in mode_items:
            rb = tk.Radiobutton(
                card, text=txt, value=val, variable=self.mode,
                bg=DANGER_BG, activebackground=DANGER_BG, font=self._f(9), fg=INK,
                anchor="w", justify="left", wraplength=self._u(465), command=self._mode_changed,
            )
            rb.pack(fill="x", pady=self._u(1))
            ToolTip(rb, tip_txt, wrap=self._u(320))

        pw_row = tk.Frame(card, bg=DANGER_BG)
        pw_row.pack(fill="x", pady=(self._u(8), 0))
        btn_save_pw = tk.Button(
            pw_row, text="결제 비밀번호 저장…", command=self.save_secret,
            font=self._f(9, True), relief="flat", bg=BTN_BG, fg=INK, padx=self._u(10), pady=self._u(4), cursor="hand2",
        )
        btn_save_pw.pack(side="left")
        ToolTip(btn_save_pw, "결제에 쓰는 비밀번호를 안전하게 보관합니다. 이 컴퓨터의 윈도우 금고(자격 증명 관리자)에만 저장되고, 화면·파일·AI 대화에는 남지 않습니다.", wrap=self._u(320))

        btn_del_pw = tk.Button(
            pw_row, text="비밀번호 지우기", command=self.forget_secret,
            font=self._f(9), relief="flat", bg=BTN_BG_ALT, fg=SUB, padx=self._u(10), pady=self._u(4), cursor="hand2",
        )
        btn_del_pw.pack(side="left", padx=(self._u(6), 0))
        ToolTip(btn_del_pw, "이 컴퓨터의 윈도우 금고에 저장해 둔 결제 비밀번호를 지웁니다. 지우면 자동 결제는 작동하지 않으며, 필요할 때 다시 저장할 수 있습니다.", wrap=self._u(320))

    def _flash_safety_saved(self, text="저장됨 ✔"):
        if self._t_toast is not None:
            try:
                self.root.after_cancel(self._t_toast)
            except tk.TclError:
                pass
        self.safety_toast.config(text=text)

        def _clear():
            self._t_toast = None
            if not self._destroyed and self.safety_toast.winfo_exists():
                self.safety_toast.config(text="")

        self._t_toast = self.root.after(2500, _clear)

    # ── 카드 ④ ⚡ 오늘 작업 ──────────────────────────────────────────
    def _build_card_work(self):
        wrap, card, _head, _tl = self._make_card("work", "⚡", "●", "오늘 작업")

        self.stats = tk.Label(card, font=self._f(10), bg=SURFACE, fg=INK, anchor="w", justify="left")
        self.stats.pack(fill="x", pady=(self._u(6), self._u(2)))

        self.queue = tk.Label(card, font=self._f(9), bg=SURFACE, fg=SUB, anchor="w", justify="left", wraplength=self._u(480))
        self.queue.pack(fill="x", pady=(0, self._u(2)))

        self.pending = tk.Label(card, font=self._f(9, True), bg=SURFACE, fg=GREEN_INK, anchor="w", justify="left")
        self.pending.pack(fill="x", pady=(0, self._u(8)))

        btn_collect = self._make_icon_btn(
            card, "📥", "▼", "새 접수 가져와 검증 (진행 창 열림)",
            self.start_collect, bg=BTN_BG, fg=INK, hover_bg="#d8e7e1", font=self._f(10, True), align="left",
        )
        btn_collect.pack(fill="x", pady=(0, self._u(5)))
        ToolTip(btn_collect, "접수함의 새 접수를 내려받아 품의서·견적서를 대조합니다. 결과는 검은 창과 접수 시트에 나옵니다. 돈은 나가지 않습니다.", wrap=self._u(320))

        btn_notify = self._make_icon_btn(
            card, "✉", "●", "승인 요청 보내기 · «진행» 답장 확인 (쿨메신저)…",
            self.open_notify, bg=BTN_BG, fg=INK, hover_bg="#d8e7e1", font=self._f(10), align="left",
        )
        btn_notify.pack(fill="x", pady=(0, self._u(5)))
        ToolTip(btn_notify, "결제 담당 선생님께 쿨메신저로 승인 요청 쪽지를 보내거나, 담당 선생님이 보낸 «진행» 답장을 바로 확인합니다. 접수한 선생님께 진행 알림을 보낼 때도 이 창을 씁니다.", wrap=self._u(320))

        self.pay_btn = self._make_icon_btn(
            card, "💳", "●", "승인된 11번가 주문 결제하기 (진행 창 열림)",
            self.start_checkout, bg=GREEN_BG, fg=GREEN_INK, hover_bg="#d5ecdf", font=self._f(10, True), align="left",
        )
        self.pay_btn.pack(fill="x", pady=(0, self._u(5)))

        self.auction_btn = self._make_icon_btn(
            card, "🛒", "●", "승인된 옥션 주문 결제하기 (진행 창 열림)",
            self.start_auction, bg=GREEN_BG, fg=GREEN_INK, hover_bg="#d5ecdf", font=self._f(10, True), align="left",
        )
        self.auction_btn.pack(fill="x", pady=(0, self._u(5)))
        ToolTip(self.auction_btn, "담당 선생님이 «진행» 으로 승인한 옥션 주문을 결제합니다. 누르면 진행 상황을 보여 주는 검은 창이 열립니다. «진짜 결제 허용» 이 꺼져 있으면 연습으로만 실행됩니다. 결제가 끝나면 결제영수증 PDF 를 저장한 뒤 «서류 3종 보내기» 단추로 보내야 카드 사용 기록에도 나옵니다.", wrap=self._u(320))
        ToolTip(self.pay_btn, "담당 선생님이 «진행» 으로 승인한 11번가 주문을 결제합니다. 누르면 진행 상황을 보여 주는 검은 창이 열립니다. «진짜 결제 허용» 이 꺼져 있으면 연습으로만 실행됩니다. 진짜 결제가 끝나면 서류 3종을 결제 담당자에게 자동으로 보냅니다. (옥션은 옥션 결제 단추를 누르세요)", wrap=self._u(320))

        btn_done = self._make_icon_btn(
            card, "📨", "●", "결제 끝난 건 · 서류 3종 보내기",
            self.open_done_send, bg=BTN_BG_ALT, fg=INK, hover_bg="#dfe5ec", font=self._f(10), align="left",
        )
        btn_done.pack(fill="x", pady=(0, self._u(5)))
        ToolTip(btn_done, "결제가 끝난 건의 지출품의서 · 견적서 · 결제영수증을 결제 담당자에게 쿨메신저로 보냅니다. 접수번호를 고르고, 11번가는 주문번호를, 옥션은 영수증 PDF 파일을 넣으면 됩니다.", wrap=self._u(320))

        btn_board = self._make_icon_btn(
            card, "📋", "●", "접수 현황 판 열기",
            self.open_board, bg=BTN_BG_ALT, fg=INK, hover_bg="#dfe5ec", font=self._f(10), align="left",
        )
        btn_board.pack(fill="x", pady=(0, self._u(5)))
        ToolTip(btn_board, "접수 건마다 지금 어느 단계인지 한눈에 봅니다. 보기만 하는 창이라 결제·발송은 하지 않습니다.", wrap=self._u(320))

        btn_report = self._make_icon_btn(
            card, "📊", "●", "이번 달 접수 현황 보고서 (엑셀 파일 저장)",
            self.show_report, bg=BTN_BG_ALT, fg=INK, hover_bg="#dfe5ec", font=self._f(10), align="left",
        )
        btn_report.pack(fill="x")
        ToolTip(btn_report, "이번 달에 검증·접수된 주문 건수와 총액을 요약해서 보고, 엑셀에서 열 수 있는 표 파일(CSV)로 저장합니다.", wrap=self._u(320))

    # ── 카드 ⑤ 🔗 연결 ───────────────────────────────────────────────
    def _build_card_connect(self):
        wrap, card, _head, _tl = self._make_card("connect", "🔗", "●", "연결 (접수함 · 쇼핑몰)")

        self.conn_status_lbl = tk.Label(
            card, text="접수함 상태 확인 중…", font=self._f(10), bg=SURFACE, fg=MUTED, anchor="w",
        )
        self.conn_status_lbl.pack(fill="x", pady=(self._u(6), self._u(6)))

        btn_accounts = tk.Button(
            card, text="접수함·쇼핑몰 연결 설정 (11번가 · 옥션)…",
            command=self.open_accounts, font=self._f(10), relief="flat", bg=BTN_BG, fg=INK,
            padx=self._u(10), pady=self._u(5), anchor="w", cursor="hand2",
        )
        btn_accounts.pack(fill="x")
        ToolTip(btn_accounts, "구글 시트 접수함 주소와 열쇠를 연결하거나, 11번가·옥션 전용 크롬 창을 열어 직접 로그인할 수 있습니다.", wrap=self._u(320))

    # ── 카드 ⑥ 🛠 고급 (기본 접힘) ───────────────────────────────────
    def _build_card_advanced(self):
        wrap, card, head, self.adv_title_lbl = self._make_card("advanced", "🛠", "⚙", "고급 설정")
        self.adv_toggle_btn = tk.Button(
            head, text="▸ 펼치기", command=self._toggle_advanced,
            bg=SURFACE, fg=SUB, font=self._f(9), relief="flat", cursor="hand2", padx=self._u(6),
        )
        self.adv_toggle_btn.pack(side="right")

        self.adv_body = tk.Frame(card, bg=SURFACE)

        # 1) 승인 번호 유효 시간 + 체크박스 2개
        adv_form = tk.Frame(self.adv_body, bg=SURFACE)
        adv_form.pack(fill="x", pady=(self._u(6), self._u(4)))
        adv_form.columnconfigure(0, weight=1)
        for r_, (k, label, _t) in enumerate(ADV_FIELDS):
            lbl = tk.Label(adv_form, text=label, font=self._f(10), bg=SURFACE, fg=INK, anchor="w")
            lbl.grid(row=r_, column=0, sticky="w", pady=self._u(2))
            ent = tk.Entry(adv_form, textvariable=self.vars[k], width=14, font=self._f(10), justify="right")
            ent.grid(row=r_, column=1, sticky="e", padx=(self._u(10), 0), pady=self._u(2))
            ToolTip(lbl, FIELD_TIPS[k], wrap=self._u(320))
            ToolTip(ent, FIELD_TIPS[k], wrap=self._u(320))

        cb_daily = tk.Checkbutton(
            self.adv_body, text="평일 정해진 시각에 카드 사용 기록 자동으로 보내기",
            variable=self.daily_on, bg=SURFACE, activebackground=SURFACE, font=self._f(9), fg=INK, anchor="w",
        )
        cb_daily.pack(fill="x", pady=(self._u(2), 0))
        ToolTip(cb_daily, "켜고 [저장] 하면 윈도우 작업 스케줄러에 예약이 걸려, 평일 위에 적은 시각에 그날 결제한 건의 엑셀이 결제 담당자(자리 비움이면 제2 담당자)에게 갑니다. 시각을 바꾸고 [저장] 하면 예약도 바뀌고, 끄고 [저장] 하면 예약이 지워집니다. 이 PC가 켜져 있고 쿨메신저에 로그인돼 있어야 합니다.", wrap=self._u(320))

        cb_away = tk.Checkbutton(
            self.adv_body, text="자리 비움 — 지금은 제2 결제 담당자가 승인합니다",
            variable=self.away, bg=SURFACE, activebackground=SURFACE, font=self._f(9), fg=INK, anchor="w",
        )
        cb_away.pack(fill="x", pady=(self._u(2), 0))
        ToolTip(cb_away, "첫째 결제 담당 선생님이 휴가·출장일 때 켭니다. 켠 뒤 [저장] 하면 이후 승인 요청·서류 3종·카드 사용 기록이 제2 담당자에게 가고, 제2 담당자의 «진행» 답장만 승인됩니다. 이미 첫째 담당자께 보낸 요청은 다시 보내야 합니다. 제2 담당자 이름이 비어 있으면 켜도 첫째 담당자가 그대로입니다.", wrap=self._u(320))

        cb_retype = tk.Checkbutton(
            self.adv_body, text="승인할 때 금액을 한 번 더 적게 하기 (권장)",
            variable=self.retype, bg=SURFACE, activebackground=SURFACE, font=self._f(9), fg=INK, anchor="w",
        )
        cb_retype.pack(fill="x", pady=(self._u(2), 0))
        ToolTip(cb_retype, "켜 두면 담당 선생님이 «진행 접수번호 확인코드 금액» 처럼 금액까지 함께 적어야 승인으로 인정됩니다. 잘못된 금액으로 결제되는 사고를 막아 주므로 켜 두는 것을 권장합니다.", wrap=self._u(320))

        cb_org = tk.Checkbutton(
            self.adv_body, text="접수하는 선생님 이름은 학교 쿨메신저 명단에 있는 분만 받기",
            variable=self.org_only, bg=SURFACE, activebackground=SURFACE, font=self._f(9), fg=INK,
            anchor="w", justify="left", wraplength=self._u(465),
        )
        cb_org.pack(fill="x", pady=(self._u(2), 0))
        ToolTip(cb_org, "켜 두면 물품을 신청할 때 우리 학교 쿨메신저 명단(조직도)에 있는 선생님 이름만 접수할 수 있습니다. 꺼 두면 신청 화면에 직접 적은 이름을 그대로 받습니다. 바꾼 뒤 [저장] 을 누르면 신청 화면에도 반영됩니다.", wrap=self._u(320))

        tk.Label(
            self.adv_body, text="※ 위 항목을 바꾼 뒤 «기본 설정» 카드의 [저장] 을 눌러야 반영됩니다.",
            font=self._f(8), bg=SURFACE, fg=MUTED, anchor="w",
        ).pack(fill="x", pady=(self._u(4), self._u(6)))

        # 문제 자동 보고 — order_errors.py
        import order_errors
        self.report_on = tk.BooleanVar(value=order_errors.report_allowed())
        cb_report = tk.Checkbutton(
            self.adv_body, text="문제가 생기면 키트 개발자에게 자동으로 알리기",
            variable=self.report_on, command=lambda: order_errors.set_report(self.report_on.get()),
            bg=SURFACE, activebackground=SURFACE, font=self._f(9), fg=INK, anchor="w",
        )
        cb_report.pack(fill="x", pady=(0, self._u(6)))
        ToolTip(cb_report, "프로그램이 멈추거나 AI가 문제를 발견하면, 어느 단계에서 무슨 일이 있었는지를 개발자에게 보냅니다. 이름·전화번호·접수번호·금액은 지우고 보냅니다. 누르면 바로 저장됩니다.", wrap=self._u(320))

        # 2) 자동 결제 도우미 다시 켜기
        tk.Frame(self.adv_body, bg=HAIRLINE, height=1).pack(fill="x", pady=self._u(4))
        helper_row = tk.Frame(self.adv_body, bg=SURFACE)
        helper_row.pack(fill="x", pady=(self._u(4), self._u(6)))
        tk.Label(helper_row, text="자동 결제 도우미 창", font=self._f(9, True), bg=SURFACE, fg=INK).pack(side="left")
        btn_helper = tk.Button(
            helper_row, text="자동 결제 도우미 다시 켜기", command=self.start_autopay,
            font=self._f(9), relief="flat", bg=BTN_BG_ALT, fg=SUB, padx=self._u(10), pady=self._u(3), cursor="hand2",
        )
        btn_helper.pack(side="right")
        ToolTip(btn_helper, "컴퓨터를 껐다 켠 뒤나 도우미 창을 닫았을 때만 누르세요. 평소에는 자동 결제를 켜면 도우미가 자동으로 실행됩니다.", wrap=self._u(300))

        # AI 답장 도우미 — 도우미 계정([재무])으로 온 «질문» 쪽지에 답한다 (order_helper.py)
        tk.Frame(self.adv_body, bg=HAIRLINE, height=1).pack(fill="x", pady=self._u(4))
        tk.Label(self.adv_body, text="AI 답장 도우미 (쿨메신저 «질문» 쪽지에 답하기)", font=self._f(9, True), bg=SURFACE, fg=INK, anchor="w").pack(fill="x", pady=(self._u(4), 0))
        ai_row = tk.Frame(self.adv_body, bg=SURFACE)
        ai_row.pack(fill="x", pady=(self._u(2), self._u(6)))
        for text, cmd, tip in (
            ("① 로그인", self.helper_login, "도우미가 답을 만들 때 쓰는 안티그래비티(구글) 계정으로 로그인합니다. 처음 한 번만 하면 됩니다."),
            ("② 켜기", self.start_helper, "검은 창이 켜져 있는 동안, 이 컴퓨터 쿨메신저 계정으로 온 «질문» 쪽지에 AI가 답장을 보냅니다. 결제·승인은 하지 않습니다."),
            ("③ 안내 쪽지 보내기", self.helper_intro, "선생님들께 «저는 품의결제 AI 에이전트입니다» 사용법 쪽지를 보냅니다."),
        ):
            b_ai = tk.Button(ai_row, text=text, command=cmd, font=self._f(9), relief="flat", bg=BTN_BG_ALT, fg=SUB, padx=self._u(8), pady=self._u(3), cursor="hand2")
            b_ai.pack(side="left", padx=(0, self._u(4)))
            ToolTip(b_ai, tip, wrap=self._u(300))

    def _toggle_advanced(self):
        self._adv_open = not self._adv_open
        if self._adv_open:
            self.adv_body.pack(fill="x")
            self.adv_toggle_btn.config(text="▾ 접기")
        else:
            self.adv_body.pack_forget()
            self.adv_toggle_btn.config(text="▸ 펼치기")
        self._update_full_scrollregion()

    def _configure_full_layout(self, *, onboarding=False):
        pad = self._u(12)
        gap = self._u(8)

        # 모두 숨긴 뒤 순서대로 배치
        self.onboard_banner.pack_forget()
        for w in self._card_frames.values():
            w.pack_forget()
        self.f_onboard_save_btn.pack_forget()
        self.f_shrink_bot_btn.pack_forget()

        if onboarding:
            self.onboard_banner.pack(fill="x", padx=pad, pady=(pad, gap))
            self._card_frames["basic"].pack(fill="x", padx=pad, pady=(0, gap))
            self._card_frames["connect"].pack(fill="x", padx=pad, pady=(0, pad))
            self.basic_btn_row.pack_forget()
            self.f_shrink_top_btn.pack_forget()
            self.f_onboard_save_btn.pack(side="right")
        else:
            order = ("progress", "basic", "safety", "work", "connect", "advanced")
            for idx, key in enumerate(order):
                py_t = pad if idx == 0 else 0
                py_b = pad if idx == len(order) - 1 else gap
                self._card_frames[key].pack(fill="x", padx=pad, pady=(py_t, py_b))
            if not self.basic_btn_row.winfo_manager():
                self.basic_btn_row.pack(fill="x", pady=(self._u(10), 0))
            if not self.f_shrink_top_btn.winfo_manager():
                self.f_shrink_top_btn.pack(side="right")
            self.f_shrink_bot_btn.pack(side="right")

        self._update_full_scrollregion()

    def _on_full_canvas_configure(self, event):
        self.full_canvas.itemconfigure(self._full_win_id, width=event.width)
        self._update_full_scrollregion()

    def _update_full_scrollregion(self):
        if self._destroyed:
            return
        try:
            self.full_body.update_idletasks()
            bbox = self.full_canvas.bbox("all")
            if bbox:
                self.full_canvas.configure(scrollregion=bbox)
        except tk.TclError:
            pass

    def _on_mousewheel(self, event):
        if self._destroyed or self.view_mode not in ("full", "onboarding") or not event.delta:
            return
        try:
            if event.widget.winfo_toplevel() is not self.root:
                return
            self.full_canvas.yview_scroll(int(-event.delta / 120), "units")
        except tk.TclError:
            pass

    def _scroll_to_card(self, key):
        if self._destroyed or self.view_mode not in ("full", "onboarding"):
            return
        frame = self._card_frames.get(key)
        if not frame or not frame.winfo_manager():
            return
        self.full_body.update_idletasks()
        total_h = max(1, self.full_body.winfo_height())
        y = max(0, frame.winfo_y() - self._u(8))
        self.full_canvas.yview_moveto(min(1.0, y / total_h))

    # ── 처음 설정 완료 전환 화면 ─────────────────────────────────────
    def _build_done_ui(self):
        df = self.done_frame
        box = tk.Frame(df, bg=SURFACE, highlightbackground=GREEN_BORDER, highlightthickness=2,
                       padx=self._u(24), pady=self._u(28))
        box.pack(fill="both", expand=True, padx=self._u(18), pady=self._u(18))

        ic = self._icon_lbl(box, "✅", "✔", size=28, bg=SURFACE, fg=GREEN)
        ic.pack(pady=(self._u(6), self._u(8)))
        tk.Label(box, text="설정 완료!", font=self._f(15, True), bg=SURFACE, fg=GREEN_INK).pack()
        tk.Label(
            box, text="연습 모드로 시작합니다.\n잠시 뒤 작은 화면으로 바뀌며, 언제든 ⚙ 로 다시 열 수 있어요.",
            font=self._f(10), bg=SURFACE, fg=SUB, justify="center",
        ).pack(pady=(self._u(8), 0))

    # ── 설정 로드 · 저장 ─────────────────────────────────────────────
    def load(self):
        c = order_guard._cfg()
        for k, _l, _t in FIELDS:
            self.vars[k].set(str(c[k]))
        self.retype.set(bool(c["require_amount_retype"]))
        self.org_only.set(c.get("requester_mode") == "org")
        self.paused.set(bool(c["paused"]))
        self.away.set(bool(c.get("approver_away")))
        try:
            import order_daily
            self.daily_on.set(order_daily.scheduled())
        except Exception:
            self.daily_on.set(False)
        self.mode.set(c["pay_mode"])
        self.real.set(bool(c["allow_real_pay"]))
        self.auto.set(bool(c["auto_pay"]))
        self._auto_note()
        self.msg.config(text="")

    @staticmethod
    def _same_name(name):
        try:
            import order_notify
            return order_notify._cool_modules()[1].same_name(name)
        except (Exception, SystemExit):      # 쿨메신저가 없는 PC 에서는 건너뛴다
            return False

    def _save_core(self, *, require_approver=False):
        c = order_guard._cfg()
        try:
            for k, label, t in FIELDS:
                raw = self.vars[k].get().strip().replace(",", "")
                c[k] = t(raw) if t is str else self._positive(label, raw)
        except ValueError as e:
            messagebox.showerror("확인해 주세요", str(e), parent=self.root)
            return False
        if require_approver and not c["approver"]:
            messagebox.showerror(
                "확인해 주세요",
                "결제 담당자 이름을 먼저 적어 주세요.\n쿨메신저에 표시되는 한 분의 이름을 적으면 됩니다.",
                parent=self.root,
            )
            return False
        if c["max_amount_per_order"] > c["max_amount_per_day"]:
            messagebox.showerror("확인해 주세요", "한 건 최대 금액이 하루 전체 최대 금액보다 클 수 없습니다.", parent=self.root)
            return False
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", c["daily_time"]):
            messagebox.showerror("확인해 주세요", "카드 사용 기록 보내는 시각은 16:00 처럼 적어 주세요.", parent=self.root)
            return False
        if c["approver2"] and c["approver2"] == c["approver"]:
            messagebox.showerror("확인해 주세요", "제2 결제 담당자는 첫째 담당자와 다른 분이어야 합니다.", parent=self.root)
            return False
        if c["approver2"]:
            try:
                import order_teacher
                why2 = order_teacher.bad_recipient(c["approver2"])
            except (Exception, SystemExit):
                why2 = ""
            if why2:
                messagebox.showerror("확인해 주세요", f"제2 결제 담당자 이름을 다시 확인해 주세요 — {why2}.", parent=self.root)
                return False
        if c["approver"]:
            try:
                import order_teacher
                why = order_teacher.bad_recipient(c["approver"])
            except (Exception, SystemExit):
                why = ""
            if why:  # «전체»·그룹 이름이면 승인 번호가 여러 사람에게 간다
                messagebox.showerror(
                    "확인해 주세요",
                    f"결제 담당자 이름 칸을 다시 확인해 주세요 — {why}.\n쿨메신저에 표시되는 한 분의 이름만 적어 주세요.",
                    parent=self.root,
                )
                return False
        for k in ("approver", "approver2"):
            if c[k] and c[k] != order_guard._cfg().get(k) and self._same_name(c[k]):
                messagebox.showwarning(
                    "같은 이름 확인",
                    "쿨메신저에 같은 이름인데 내선번호가 다른 분이 보입니다.\n"
                    "저장은 하지만, 첫 승인 요청은 [요청 쪽지 쓰기 (보내지 않음)] 로 만들어 받는 분이 맞는지 꼭 확인해 주세요.",
                    parent=self.root,
                )
        c["require_amount_retype"] = self.retype.get()
        c["requester_mode"] = "org" if self.org_only.get() else "free"
        c["paused"] = self.paused.get()
        c["approver_away"] = bool(self.away.get() and c["approver2"])
        self.away.set(c["approver_away"])      # 제2 담당자가 없어 켜지지 않았으면 화면의 체크도 푼다
        before = order_guard._cfg().get("requester_mode", "free")
        order_guard.save_cfg(c)
        daily_note = ""
        try:
            import order_daily
            if self.daily_on.get():
                daily_note = " · 카드 기록 예약 " + c["daily_time"] if order_daily.schedule(c["daily_time"]) == 0 else " · 카드 기록 예약 실패"
            elif order_daily.scheduled():
                daily_note = " · 카드 기록 예약 해제" if order_daily.unschedule() == 0 else " · 카드 기록 예약 해제 실패 (작업 스케줄러에서 확인)"
        except Exception:
            daily_note = " · 카드 기록 예약 확인 못 함"
        self.msg.config(text="저장했습니다 " + datetime.now().strftime("%H:%M:%S") + daily_note, fg=GREEN)
        self.refresh()
        if c["requester_mode"] != before or c["requester_mode"] == "org" or getattr(self, "_sync_failed", False):
            self._sync_roster()  # 지난번에 올리지 못했으면 다시 시도한다
        return True

    def save(self):
        return self._save_core(require_approver=False)

    def save_onboarding(self):
        if not self._save_core(require_approver=True):
            return False
        self._apply_view_mode("onboard_done", initial=False, anchor_right_top=True)
        if self._t_onboard is not None:
            try:
                self.root.after_cancel(self._t_onboard)
            except tk.TclError:
                pass
        self._t_onboard = self.root.after(1200, self._finish_onboarding_to_compact)
        return True

    def _finish_onboarding_to_compact(self):
        if self._t_onboard is not None:
            try:
                self.root.after_cancel(self._t_onboard)
            except tk.TclError:
                pass
            self._t_onboard = None
        if self._destroyed:
            return
        self.open_compact(highlight_gear=True)

    def _sync_roster(self):
        """«학교 명단 사람만» 설정과 명단을 접수 화면 서버에 올린다 (네트워크라 따로 돌린다)."""
        self.msg.config(text="접수 화면에 선생님 명단 제한을 올리는 중…", fg=MUTED)

        def work():
            try:
                import order_teacher
                ok, text = order_teacher.sync_roster()
            except (Exception, SystemExit):
                ok, text = False, "잘못하신 게 아닙니다. 접수함에 올리지 못했습니다. 접수함 연결을 확인하고 [저장] 을 다시 눌러 주세요."
            self._sync_failed = not ok
            if not self._destroyed:
                try:
                    self.root.after(
                        0,
                        lambda: (
                            not self._destroyed
                            and (
                                self.msg.config(text=text, fg=GREEN if ok else AMBER),
                                None if ok else messagebox.showinfo("접수 화면 이름 제한", text, parent=self.root),
                            )
                        ),
                    )
                except (tk.TclError, RuntimeError):
                    pass

        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _positive(label, raw):
        if not raw.isdigit() or int(raw) <= 0:
            raise ValueError(f"«{label}» 은 1 이상의 숫자로 적어 주세요.")
        return int(raw)

    # ── 안전·진짜 결제 즉시 적용 스위치들 (기존 로직 그대로) ─────────
    def _toggle_pause(self):
        c = order_guard._cfg()
        c["paused"] = self.paused.get()
        order_guard.save_cfg(c)
        self._flash_safety_saved()
        self.refresh()

    def _toggle_pause_quick(self):
        self.paused.set(not self.paused.get())
        self._toggle_pause()

    def _mode_changed(self):
        c = order_guard._cfg()
        c["pay_mode"] = self.mode.get()
        order_guard.save_cfg(c)
        self._flash_safety_saved()
        self._auto_note()
        self.refresh()

    def _real_changed(self):
        if self.real.get() and not messagebox.askyesno(
            "진짜 결제 허용",
            "허용하면 담당 선생님이 «진행» 으로 승인한 주문이 실제로 결제될 수 있습니다.\n"
            "(한 건·하루 최대 금액과 승인 확인은 그대로 적용됩니다)\n\n진짜 결제를 허용할까요?",
            parent=self.root,
        ):
            self.real.set(False)
            return
        c = order_guard._cfg()
        c["allow_real_pay"] = self.real.get()
        if not self.real.get():
            c["auto_pay"] = False  # 진짜 결제 허용을 끄면 자동 결제도 함께 꺼진다
            self.auto.set(False)
        order_guard.save_cfg(c)
        self._flash_safety_saved()
        self._auto_note()
        self.refresh()

    def _is_autopay_active(self):
        if _autopay_running():
            return True
        return (
            self._autopay_proc is not None
            and self._autopay_proc.poll() is None
            and (time.monotonic() - self._autopay_started_at) < 5.0
        )

    def _launch_autopay(self):
        """자동 결제 도우미 창을 띄운다. 이미 켜져 있으면 중복 실행하지 않는다."""
        if self._is_autopay_active():
            return False
        here = os.path.dirname(os.path.abspath(__file__))
        py_cmd = subprocess.list2cmdline([PY, "-X", "utf8", "order_autopay.py"])
        cmd_line = f'cmd /k "chcp 65001 >nul & title {AUTOPAY_TITLE} & echo {AUTOPAY_TITLE} & echo. & {py_cmd}"'
        self._autopay_proc = subprocess.Popen(
            cmd_line, cwd=here, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        )
        self._autopay_started_at = time.monotonic()
        for ms in (1200, 3000):
            self.root.after(ms, self._auto_note)
        return True

    def _auto_start_if_ready(self):
        """자동 결제가 켜져 있고 모든 조건이 맞으면 도우미를 한 번 자동으로 켠다."""
        if self._destroyed:
            return
        import order_secret
        c = order_guard._cfg()
        if c["auto_pay"] and order_guard.auto_pay_blocker(c, order_secret.exists()) is None:
            if self._launch_autopay():
                self.msg.config(text="자동 결제 도우미 창을 자동으로 열었습니다.", fg=GREEN)
            self._auto_note()

    def _auto_note(self):
        import order_secret
        c = order_guard._cfg()
        has_pw = order_secret.exists()
        why = order_guard.auto_pay_blocker(c, has_pw) if c["auto_pay"] else None
        pw = "결제 비밀번호: 저장됨 ✔" if has_pw else "결제 비밀번호: 아직 저장 안 함"
        running = self._is_autopay_active()
        if not c["auto_pay"]:
            txt = f"꺼져 있습니다. 켜려면 «진짜 결제 허용» + «자동 입력» + 비밀번호 저장이 필요합니다. ({pw})"
            htxt = "도우미: 켜짐 (자동 결제 꺼짐 — 결제하지 않음)" if running else "도우미: 꺼짐 (자동 결제 꺼짐)"
            hfg = MUTED
            compact_auto = "자동 결제 꺼짐 · 도우미 켜짐(대기)" if running else "자동 결제 꺼짐 · 도우미 꺼짐"
            compact_fg = MUTED
        elif why:
            txt = f"켜 두었지만 아직 결제하지 않습니다 — {_friendly_blocker(why)}. ({pw})"
            htxt = "도우미: 켜짐 (조건 미충족으로 대기 중)" if running else "도우미: 꺼짐 (조건이 맞으면 켜집니다)"
            hfg = AMBER
            compact_auto = f"자동 결제 대기 중 — {_friendly_blocker(why)}"
            compact_fg = AMBER
        else:
            txt = f"조건이 모두 맞습니다. 도우미 창이 켜져 있는 동안 자동 결제가 작동합니다. ({pw})"
            if running:
                htxt, hfg = "도우미: 켜짐 ✔ (도우미 창을 닫으면 자동 결제가 멈춥니다)", GREEN
                compact_auto, compact_fg = "자동 결제 켜짐 · 도우미 켜짐", GREEN_INK
            else:
                htxt, hfg = "도우미: 꺼짐 ▲ (고급 설정의 «자동 결제 도우미 다시 켜기» 를 눌러 주세요)", AMBER
                compact_auto, compact_fg = "자동 결제 켜져 있지만 도우미 멈춤", AMBER
        self.auto_note.config(text=txt)
        self.helper_lbl.config(text=htxt, fg=hfg)
        self.c_auto_lbl.config(text=compact_auto, fg=compact_fg)

    def _auto_changed(self):
        import order_secret
        c = order_guard._cfg()
        if self.auto.get():
            miss = []
            if not c["allow_real_pay"]:
                miss.append("«진짜 결제 허용» 을 먼저 켜 주세요")
            if c["pay_mode"] != "web":
                miss.append("결제 방식을 «자동 입력» 으로 바꿔 주세요 (ISP 창 금액·등록된 ISP 확인 후 입력, 막히면 사람이 이어서)")
            if not order_secret.exists():
                miss.append("«결제 비밀번호 저장…» 으로 비밀번호를 먼저 저장해 주세요")
            if miss:
                messagebox.showinfo(
                    "먼저 필요한 것",
                    "잘못하신 게 아닙니다. 자동 결제를 켜기 전에:\n\n- " + "\n- ".join(miss),
                    parent=self.root,
                )
                self.auto.set(False)
                return
            if not messagebox.askyesno(
                "자동 결제 켜기",
                "켜면 담당 선생님의 «진행» 답장이 확인된 11번가 주문은 단추를 누르지 않아도 자동으로 결제됩니다.\n"
                "자동 결제 도우미 창도 함께 열립니다.\n"
                "(승인 확인·금액 일치·한도·잠시 멈추기는 그대로 적용됩니다. 자동 감시는 11번가만 하고, 옥션은 «옥션 결제» 단추로 진행합니다.)\n\n"
                "처음에는 한 건·하루 최대 금액을 낮게 두고 시작하세요. 켤까요?",
                parent=self.root,
            ):
                self.auto.set(False)
                return
        c["auto_pay"] = self.auto.get()
        order_guard.save_cfg(c)
        self._flash_safety_saved()
        self._auto_note()
        if c["auto_pay"]:
            self._auto_start_if_ready()

    def save_secret(self):
        import order_secret
        win = tk.Toplevel(self.root)
        win.title("결제 비밀번호 저장")
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass
        win.configure(bg=BG)
        f = self._f(10)
        tk.Label(
            win,
            text="카드 결제 창(ISP) 인증서 비밀번호를 직접 입력하세요.\n이 컴퓨터의 윈도우 금고(자격 증명 관리자·keyring)에만 저장되며,\n화면·파일·AI 채팅창에는 절대 남지 않습니다.",
            font=f, bg=BG, justify="left",
        ).pack(padx=14, pady=(12, 6))
        v1, v2 = tk.StringVar(), tk.StringVar()
        for lab, v in (("비밀번호", v1), ("한 번 더", v2)):
            r = tk.Frame(win, bg=BG)
            r.pack(padx=14, pady=2, fill="x")
            tk.Label(r, text=lab, font=f, bg=BG, width=9, anchor="w").pack(side="left")
            tk.Entry(r, textvariable=v, show="●", font=f, width=22).pack(side="left")
        info = tk.Label(win, text="", font=f, bg=BG, fg=AMBER)
        info.pack(padx=14)

        def ok():
            a, b = v1.get(), v2.get()
            if not a or a != b:
                info.config(text="두 칸이 다르거나 비어 있습니다.")
                return
            order_secret.save(a)
            v1.set("")
            v2.set("")
            win.destroy()
            self._auto_note()
            self._flash_safety_saved()
            self.msg.config(text="결제 비밀번호를 윈도우 금고에 저장했습니다.", fg=GREEN)

        tk.Button(win, text="저장", command=ok, bg=GREEN, fg="white", font=f, relief="flat", padx=16).pack(pady=(6, 12))
        win.grab_set()

    def forget_secret(self):
        import order_secret
        if messagebox.askyesno(
            "비밀번호 지우기",
            "윈도우 금고에 저장된 결제 비밀번호를 지울까요?\n(지우면 자동 결제는 작동하지 않습니다.)",
            parent=self.root,
        ):
            order_secret.delete()
            self._auto_note()
            self._flash_safety_saved()

    def start_autopay(self):
        import order_secret
        if self._is_autopay_active():
            messagebox.showinfo(
                "자동 결제 도우미",
                "자동 결제 도우미가 이미 켜져 있습니다.\n열려 있는 검은 도우미 창을 확인해 주세요.",
                parent=self.root,
            )
            return
        c = order_guard._cfg()
        why = order_guard.auto_pay_blocker(c, order_secret.exists())
        if why:
            messagebox.showinfo(
                "자동 결제 도우미",
                f"잘못하신 게 아닙니다. 지금은 자동 결제가 준비되지 않아 도우미를 켤 수 없습니다.\n\n이유: {_friendly_blocker(why)}",
                parent=self.root,
            )
            return
        if not messagebox.askyesno(
            "자동 결제 도우미 다시 켜기",
            "자동 결제 도우미 창을 다시 열까요?\n"
            "이 창이 켜져 있는 동안 20초마다 담당 선생님의 «진행» 답장을 확인해 결제합니다.\n"
            "창을 닫으면 자동 결제가 멈춥니다.",
            parent=self.root,
        ):
            return
        self._launch_autopay()
        self._auto_note()

    def _background(self, work, done):
        """오래 걸리는 일을 따로 돌리고, 끝나면 창에서 done(결과, 오류) 를 부른다"""
        box = []

        def run():
            try:
                box.append((work(), None))
            except Exception as e:
                box.append((None, e))

        def wait():
            if self._destroyed:
                return
            if box:
                done(*box[0])
            else:
                self.root.after(300, wait)

        threading.Thread(target=run, daemon=True).start()
        self.root.after(300, wait)

    def _check_update_quietly(self):
        import order_update

        def done(found, error):
            if found and found["new"]:
                self.f_update_btn.config(text="⬆ 새 버전 있음 — 업데이트", bg=BTN_WARN_BG)
                self.gear_btn.config(text="⚙ 새 버전", bg=BTN_WARN_BG, fg=INK, font=self._f(9, True))
                self.msg.config(text="키트 새 버전이 있습니다. 위쪽 [⬆ 새 버전 있음 — 업데이트]를 눌러 주세요.")

        self._background(order_update.check, done)

    def update_kit(self):
        import order_update
        self.f_update_btn.config(state="disabled", text="확인하는 중…")

        def reset(text="⬆ 키트 업데이트"):
            self.f_update_btn.config(state="normal", text=text, bg=BTN_BG_ALT)

        def failed(error):
            import order_errors
            order_errors.record("설치", "키트 업데이트 실패: " + str(error), kind="막힘")
            reset()
            messagebox.showwarning("업데이트", "잘못하신 게 아닙니다. 새 버전을 받지 못했습니다.\n인터넷 연결을 확인하고 다시 눌러 주세요.\n\n" + str(error)[:300], parent=self.root)

        def applied(names, error):
            if error:
                return failed(error)
            reset()
            messagebox.showinfo("업데이트 끝", "새 버전으로 바꿨습니다. 위젯을 다시 켭니다.\n자동 결제·답장 도우미의 검은 창이 켜져 있으면 닫았다가 다시 켜 주세요.", parent=self.root)
            here = Path(__file__).resolve().parent
            subprocess.Popen([sys.executable, "-X", "utf8", str(here / "order_widget.py")], cwd=here)
            self._on_close()

        def checked(found, error):
            if error:
                return failed(error)
            if not found["new"]:
                reset()
                return messagebox.showinfo("업데이트", "지금이 최신입니다.", parent=self.root)
            text = "새 버전이 있습니다. 지금 바꿀까요?\n\n" + "\n".join("· " + t[:60] for t in found["titles"][:6])
            if found["changed"]:
                text += "\n\n※ 이 PC에서 고친 파일이 %d개 있습니다. 백업해 두고 새 버전으로 바꿉니다." % len(found["changed"])
            if not messagebox.askyesno("키트 업데이트", text, parent=self.root):
                return reset()
            self.f_update_btn.config(text="바꾸는 중…")
            self._background(lambda: order_update.apply(backup_local=bool(found["changed"])), applied)

        self._background(order_update.check, checked)

    def _run_helper(self, *args):
        subprocess.Popen(_console([PY, "-X", "utf8", "order_helper.py", *args]),
                         cwd=os.path.dirname(os.path.abspath(__file__)), creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))

    def helper_login(self):
        self._run_helper("로그인")

    def start_helper(self):
        if messagebox.askyesno(
            "AI 답장 도우미 켜기",
            "이 컴퓨터 쿨메신저 계정으로 온 «질문» 쪽지에 AI가 자동으로 답장합니다.\n"
            "질문 글(화면은 글자만)은 답을 만들기 위해 구글 AI로 보내집니다.\n\n켤까요?",
            parent=self.root,
        ):
            self._run_helper()

    def helper_intro(self):
        import order_helper
        names = simpledialog.askstring(
            "안내 쪽지 보내기",
            "받는 선생님의 쿨메신저 이름을 적어 주세요. 여러 명은 쉼표(,)로 나눕니다.\n"
            "«전체» 라고 적으면 작성만 해 두고, 보내기는 선생님이 직접 누릅니다.",
            parent=self.root,
        )
        names = [n.strip() for n in (names or "").split(",") if n.strip()]
        if not names:
            return
        if any(re.search(r'[&|<>^%!"]', n) for n in names):
            messagebox.showwarning("이름 확인", "이름에 쓸 수 없는 기호가 있습니다. 쿨메신저에 보이는 이름만 적어 주세요.", parent=self.root)
            return
        conf = order_helper.cfg()
        link = simpledialog.askstring(
            "선생님들이 접속할 접수 화면 링크",
            "링크가 채워져 있으면 그대로 [확인]을 누르세요.\n비어 있으면 접수함 구글 시트 «설정» 탭 B4 칸의 링크를 붙여 넣어 주세요.",
            initialvalue=order_helper.inbox_link(timeout=6), parent=self.root,
        )
        if link is None:
            return
        link = link.strip()
        if link and not link.startswith("https://"):
            messagebox.showwarning("링크 확인", "링크는 https:// 로 시작해야 합니다.", parent=self.root)
            return
        if not link and not messagebox.askyesno("접수 링크 없음", "접수 화면 링크 없이 보낼까요?\n링크가 없으면 선생님들이 어디서 접수하는지 알 수 없습니다.", parent=self.root):
            return
        who = ", ".join(names) + ("\n(«전체»는 작성만 합니다. 내용을 확인하고 [보내기]를 직접 눌러 주세요)" if "전체" in names else "")
        if not messagebox.askyesno("안내 쪽지 보내기", "안내 쪽지를 준비할까요?\n받는 사람: " + who, parent=self.root):
            return
        order_helper.save_cfg({**conf, "link": link})
        self._run_helper("안내", ",".join(names))

    def start_collect(self):
        """새 접수를 내려받아 검증한다 (order_collect.py). 결제·발송은 하지 않는다."""
        import order_collect
        if not order_collect.connected():
            messagebox.showinfo("접수함 연결 필요", "접수함이 아직 연결되지 않았습니다.\n큰 창(⚙)의 «접수함·쇼핑몰 연결 설정» 에서 먼저 연결해 주세요.", parent=self.root)
            return
        subprocess.Popen(
            _console([PY, "-X", "utf8", "order_collect.py"]),
            cwd=os.path.dirname(os.path.abspath(__file__)),
            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
        )

    def _look_first(self, no):
        """중복 의심·결재 확인이 안 된 건이면 결제 확인 창 맨 위에 적을 말."""
        import order_autopay
        why = order_autopay._look_first(no)
        return f"⚠ 먼저 확인해 주세요: {why}\n\n" if why else ""

    def _may_pay(self, no, mall, parent=None):
        """결제를 시작했거나 직접 결제로 넘긴 건이면 쇼핑몰 주문내역을 확인했는지 먼저 묻는다.
        멈춤 = False · 그대로 진행 = True · «결제 안 됨» 을 확인함 = "unpaid" (마지막 확인까지 누른 뒤에 clear_unpaid 를 부른다)"""
        st, name = order_guard.pay_state(no, mall), "옥션" if mall == "auction" else "11번가"
        if st is None:
            return True
        if st == "paid":
            messagebox.showinfo("이미 결제한 건", f"접수 {no} · {name}\n이미 결제가 끝난 건입니다. 다시 결제하지 마세요.\n\n"
                                "취소하고 다시 사는 건이면 쇼핑몰에서 직접 결제해 주세요.", parent=parent or self.root)
            return False
        if not messagebox.askyesno(
            "결제됐는지 먼저 확인",
            f"접수 {no} · {name}\n"
            + ("전에 결제를 시작했는데 끝났는지 확인되지 않았습니다." if st == "started" else "전에 직접 결제하도록 주문서를 열어 드린 건입니다.")
            + f"\n\n{name} 주문내역을 열어 보셨고, 이 물품이 «결제되지 않은 것» 을 확인하셨나요?\n"
            "확인하지 않고 진행하면 두 번 결제될 수 있습니다.",
            default="no", icon="warning", parent=parent or self.root,
        ):
            return False
        return "unpaid"

    def start_checkout(self):
        a = order_guard.latest_approval(mall="11st")
        if not a:
            messagebox.showinfo(
                "승인된 주문 없음",
                "쓸 수 있는 11번가 «진행» 승인이 없습니다 (승인이 없거나 승인 번호 유효 시간이 지났습니다).\n"
                "옥션 주문은 [옥션 결제] 단추로 진행합니다.",
                parent=self.root,
            )
            return
        c = order_guard._cfg()
        real = c["allow_real_pay"] and not c["paused"]
        may = self._may_pay(a["no"], "11st") if real else True
        if not may:
            return
        if not messagebox.askyesno(
            "결제 진행",
            self._look_first(a["no"]) + f"11번가 · {a['amount']:,}원\n결제 방식: "
            f"{'직접 입력' if c['pay_mode'] == 'manual' else '자동 입력'}\n"
            + ("★ 진짜 결제로 진행합니다.\n결제가 끝나면 품의서·견적서·영수증 3종을 결제 담당자에게 «자동으로 보냅니다»."
               if real else "연습 모드입니다 (실제로 돈이 나가지 않습니다).")
            + "\n\n진행 상황을 보여 주는 검은 창을 열까요?",
            parent=self.root,
        ):
            return
        if may == "unpaid":
            order_guard.clear_unpaid(a["no"], "11st")
        cmd = [
            PY, "-X", "utf8", "order_checkout.py",
            "--접수번호", a["no"], "--금액", str(a["amount"]), "--방식", c["pay_mode"], "--주문서준비",
        ]
        if real:
            cmd += ["--실결제", "--끝나면발송"]
        subprocess.Popen(
            _console(cmd),
            cwd=os.path.dirname(os.path.abspath(__file__)),
            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
        )

    def open_board(self):
        """접수 현황 판(읽기 전용)을 연다. 이미 열려 있으면 그 프로그램이 알아서 처리한다."""
        here = os.path.dirname(os.path.abspath(__file__))
        pyw = Path(PY).with_name("pythonw.exe")
        subprocess.Popen([str(pyw if pyw.exists() else PY), "-X", "utf8", "order_board.py"], cwd=here)

    def start_auction(self):
        a = order_guard.latest_approval(mall="auction")
        if not a:
            messagebox.showinfo(
                "승인된 옥션 주문 없음",
                "쓸 수 있는 옥션 «진행» 승인이 없습니다 (승인이 없거나 승인 번호 유효 시간이 지났습니다).\n"
                "먼저 «승인 요청·답장» 에서 옥션 건 승인 요청을 보내고 담당 선생님의 답장을 확인해 주세요.",
                parent=self.root,
            )
            return
        c = order_guard._cfg()
        real = c["allow_real_pay"] and not c["paused"]
        may = self._may_pay(a["no"], "auction") if real else True
        if not may:
            return
        if not messagebox.askyesno(
            "옥션 결제 진행",
            self._look_first(a["no"]) + f"옥션 · {a['amount']:,}원\n결제 방식: {'직접 입력' if c['pay_mode'] == 'manual' else '자동 입력'}\n"
            + ("★ 진짜 결제로 진행합니다." if real else "연습 모드입니다 (실제로 돈이 나가지 않습니다).")
            + "\n\n옥션 전용 크롬 창에서 장바구니의 견적서 물품만 골라 주문서를 열고 결제 단계로 이어 갑니다.\n"
            "진행 상황을 보여 주는 검은 창을 열까요?",
            parent=self.root,
        ):
            return
        if may == "unpaid":
            order_guard.clear_unpaid(a["no"], "auction")
        cmd = [PY, "-X", "utf8", "order_pay_auction.py", a["no"], "--결제", "--방식", c["pay_mode"]]
        if real:
            cmd.append("--실결제")
        subprocess.Popen(
            _console(cmd),
            cwd=os.path.dirname(os.path.abspath(__file__)),
            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
        )

    # ── 서류 3종 보내기 창 ───────────────────────────────────────────
    def open_done_send(self):
        if getattr(self, "don", None) is not None and self.don.winfo_exists():
            self.don.lift()
            return
        import order_report
        malls = {"11번가": "11st", "옥션": "auction"}
        try:
            rows = order_report._read()
        except Exception:
            rows = {}
        waiting = {name: sorted((no for no, r in rows.items()
                                 if ((r.get("pay") or {}).get(name) or {}).get("stage") == "결제완료"), reverse=True)
                   for name in malls}
        f = self._f(10)
        win = self.don = tk.Toplevel(self.root)
        win.title("서류 3종 보내기")
        win.configure(bg=BG)
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass
        win.resizable(False, False)
        tk.Label(
            win,
            text="결제가 끝난 건의 품의서 · 견적서 · 결제영수증을\n결제 담당 선생님께 쿨메신저로 보냅니다. (결제는 하지 않습니다)",
            font=self._f(9), bg=BG, fg=MUTED, justify="left", anchor="w",
        ).pack(fill="x", padx=14, pady=(10, 4))
        form = tk.Frame(win, bg=BG)
        form.pack(fill="x", padx=14)
        first = next((n for n in malls if waiting[n]), "11번가")
        mall_v, no_v, order_v, file_v = (tk.StringVar(value=first), tk.StringVar(), tk.StringVar(), tk.StringVar())
        amt_v, day_v = tk.StringVar(), tk.StringVar()
        tk.Label(form, text="쇼핑몰", font=f, bg=BG).grid(row=0, column=0, sticky="w", pady=2)
        mall_box = ttk.Combobox(form, textvariable=mall_v, values=list(malls), state="readonly", font=f, width=20)
        mall_box.grid(row=0, column=1, sticky="w", padx=6, pady=2)
        tk.Label(form, text="접수번호", font=f, bg=BG).grid(row=1, column=0, sticky="w", pady=2)
        no_box = ttk.Combobox(form, textvariable=no_v, font=f, width=20)
        no_box.grid(row=1, column=1, sticky="w", padx=6, pady=2)
        order_l = tk.Label(form, text="11번가 주문번호", font=f, bg=BG)
        order_e = tk.Entry(form, textvariable=order_v, font=f, width=22)
        file_l = tk.Label(form, text="옥션 영수증 PDF", font=f, bg=BG)
        file_f = tk.Frame(form, bg=BG)
        tk.Entry(file_f, textvariable=file_v, font=f, width=15).pack(side="left")

        def pick():
            downloads = os.path.join(os.path.expanduser("~"), "Downloads")
            p = filedialog.askopenfilename(parent=win, title="옥션 결제영수증 PDF 고르기",
                                           initialdir=downloads, filetypes=[("PDF 파일", "*.pdf")])
            if p:
                file_v.set(p)

        tk.Button(file_f, text="찾기", command=pick, font=f, relief="flat", bg=BTN_BG, padx=8).pack(side="left", padx=(4, 0))
        tk.Label(form, text="실제 결제 금액", font=f, bg=BG).grid(row=3, column=0, sticky="w", pady=2)
        tk.Entry(form, textvariable=amt_v, font=f, width=22).grid(row=3, column=1, sticky="w", padx=6, pady=2)
        tk.Label(form, text="결제한 날", font=f, bg=BG).grid(row=4, column=0, sticky="w", pady=2)
        tk.Entry(form, textvariable=day_v, font=f, width=22).grid(row=4, column=1, sticky="w", padx=6, pady=2)
        tk.Label(
            win, text="실제 결제 금액·결제한 날(예 2026-12-20)은 11번가·옥션에서 직접 결제한 건만 적습니다.\n비워 두면 프로그램이 아는 금액으로 적고, 모르면 카드 사용 기록에 «확인 필요» 로 남깁니다.\n서류를 이미 보낸 건은 고칠 금액·날짜만 적고 [바로 보내기] (서류는 다시 안 갑니다).",
            font=self._f(9), bg=BG, fg=MUTED, justify="left", anchor="w",
        ).pack(fill="x", padx=14, pady=(4, 0))
        hint = tk.Label(win, font=self._f(9), bg=BG, fg=MUTED, justify="left", anchor="w")
        hint.pack(fill="x", padx=14, pady=(4, 0))

        def mall_changed(_e=None):
            name = mall_v.get()
            no_box.configure(values=waiting[name])
            no_v.set(waiting[name][0] if waiting[name] else "")
            for w in (order_l, order_e, file_l, file_f):
                w.grid_forget()
            label, widget = (order_l, order_e) if name == "11번가" else (file_l, file_f)
            label.grid(row=2, column=0, sticky="w", pady=2)
            widget.grid(row=2, column=1, sticky="w", padx=6, pady=2)
            tip = ("주문번호는 11번가 «주문/배송 조회» 에서 복사해 붙여넣으세요."
                   if name == "11번가" else "옥션에서 결제영수증을 PDF 로 저장한 뒤 [찾기] 로 고르세요.")
            if not waiting[name]:
                tip = "서류를 기다리는 건이 없습니다. 직접 결제한 건은 접수번호를 적어 주세요.\n" + tip
            hint.config(text=tip)

        mall_box.bind("<<ComboboxSelected>>", mall_changed)
        no_v.trace_add("write", lambda *_: [v.set("") for v in (order_v, file_v, amt_v, day_v)])     # 접수번호를 바꾸면 앞 건의 영수증 값은 지운다
        mall_changed()

        def run(send):
            no, mall = no_v.get().strip(), malls[mall_v.get()]
            if not re.fullmatch(r"\d{6}-\d{3}", no):
                messagebox.showinfo("입력 확인", "접수번호를 확인해 주세요. (예 261219-001)", parent=win)
                return
            cmd = [PY, "-X", "utf8", "order_done.py", no, "--몰", mall]
            resend = send and mall in order_guard.mall_done_set(no)      # 이미 보낸 건: 금액·날짜만 고치거나 접수함 기록만 다시 한다
            if resend:
                pass
            elif mall == "11st":
                order_no = re.sub(r"[\s-]", "", order_v.get())
                if not re.fullmatch(r"\d{12,20}", order_no):
                    messagebox.showinfo("입력 확인", "11번가 주문번호를 확인해 주세요. (숫자 12~20자리)", parent=win)
                    return
                cmd += ["--주문번호", order_no]
            else:
                path = file_v.get().strip().strip('"')
                if not path.lower().endswith(".pdf") or not os.path.isfile(path):
                    messagebox.showinfo("입력 확인", "옥션 결제영수증 PDF 파일을 골라 주세요.", parent=win)
                    return
                cmd += ["--영수증파일", os.path.abspath(path)]
            amt, day = re.sub(r"[,\s원]", "", amt_v.get()), day_v.get().strip()
            if amt and not (amt.isdigit() and int(amt) > 0):
                messagebox.showinfo("입력 확인", "실제 결제 금액은 숫자로 적거나 비워 두세요.", parent=win)
                return
            if day:
                try:
                    ok = datetime.strptime(day, "%Y-%m-%d").date() <= date.today() and len(day) == 10
                except ValueError:
                    ok = False
                if not ok:
                    messagebox.showinfo("입력 확인", "결제한 날은 2026-12-20 처럼 오늘까지의 날짜로 적거나 비워 두세요.", parent=win)
                    return
            cmd += (["--결제금액", amt] if amt else []) + (["--결제일", day] if day else [])
            if send and not messagebox.askyesno(
                "보내기 확인",
                f"접수 {no} · {mall_v.get()}\n" + ("서류 3종은 이미 보낸 건입니다. 다시 보내지 않고 기록만 고칩니다."
                                                  if resend else "서류 3종을 결제 담당자에게 «바로 보냅니다».") + "\n계속할까요?",
                parent=win,
            ):
                return
            if not send:
                cmd.append("--초안")
            subprocess.Popen(_console(cmd), cwd=os.path.dirname(os.path.abspath(__file__)),
                             creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
            if send:                                   # 두 번 눌러 두 번 보내는 것을 막는다
                send_btn.config(state="disabled")
                win.after(60000, lambda: send_btn.winfo_exists() and send_btn.config(state="normal"))

        bf = tk.Frame(win, bg=BG)
        bf.pack(fill="x", padx=14, pady=(8, 0))
        tk.Button(bf, text="쪽지 만들어 보기 (보내지 않음)", command=lambda: run(False), font=f, relief="flat", bg=BTN_BG, padx=8).pack(side="left")
        send_btn = tk.Button(bf, text="바로 보내기", command=lambda: run(True), font=f, relief="flat", bg=BTN_WARN_BG, padx=8)
        send_btn.pack(side="left", padx=6)
        tk.Button(win, text="닫기", command=win.destroy, font=f, relief="flat", padx=14).pack(pady=(6, 12))

    def show_report(self):
        import order_report
        rep = order_report.build(list(order_report._read().values()), datetime.now().strftime("%Y-%m"), _pending_counts_raw())
        if not rep["건수"]:
            messagebox.showinfo(
                "접수 현황",
                "이번 달에 기록된 접수가 없습니다.\n(접수 건을 «검증» 할 때부터 기록이 쌓입니다)",
                parent=self.root,
            )
            return
        p = order_report.save_csv(rep)
        lines = [
            f"접수 {rep['건수']}건 · 견적 총액 {rep['견적총액']:,}원",
            "판정: " + ", ".join(f"{k} {v}건" for k, v in rep["판정"].items()),
        ]
        if rep["주의분류"]:
            lines.append("확인필요·반려 이유: " + ", ".join(f"{k} {v}번" for k, v in rep["주의분류"].items()))
        messagebox.showinfo(
            "이번 달 접수 현황",
            "\n".join(lines) + f"\n\n엑셀로 열 수 있는 표 파일(CSV)을 저장했습니다:\n{p}",
            parent=self.root,
        )

    # ── 승인 요청 · «진행» 답장 확인 창 (기존 기능 유지) ─────────────
    def open_notify(self):
        if getattr(self, "ntf", None) is not None and self.ntf.winfo_exists():
            self.ntf.lift()
            return
        f = self._f(10)
        win = self.ntf = tk.Toplevel(self.root)
        win.title("승인 요청 · 답장 확인")
        win.configure(bg=BG)
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass
        win.resizable(False, False)
        tk.Label(
            win,
            text="결제 담당 선생님께 «승인 요청» 쪽지를 쓰고, «진행» 답장을 확인합니다.\n일회용 승인 번호(확인코드)는 화면에 보이지 않고 쪽지 본문에만 들어갑니다.",
            font=self._f(9), bg=BG, fg=MUTED, justify="left", anchor="w",
        ).pack(fill="x", padx=14, pady=(10, 4))
        form = tk.Frame(win, bg=BG)
        form.pack(fill="x", padx=14)
        no_v, amt_v, mall_v = tk.StringVar(), tk.StringVar(), tk.StringVar(value="11번가")
        pick_v = tk.StringVar()
        tk.Label(form, text="접수 고르기", font=f, bg=BG, anchor="w").grid(row=0, column=0, sticky="w", pady=2)
        pick_box = ttk.Combobox(form, textvariable=pick_v, state="readonly", font=f, width=48)
        pick_box.grid(row=0, column=1, sticky="w", padx=6, pady=2)
        tk.Label(form, text="접수번호", font=f, bg=BG, anchor="w").grid(row=1, column=0, sticky="w", pady=2)
        tk.Entry(form, textvariable=no_v, font=f, width=18).grid(row=1, column=1, sticky="w", padx=6, pady=2)
        tk.Label(form, text="주문서 결제 금액(원)", font=f, bg=BG, anchor="w").grid(row=2, column=0, sticky="w", pady=2)
        amt_row = tk.Frame(form, bg=BG)
        amt_row.grid(row=2, column=1, sticky="w", padx=6, pady=2)
        tk.Entry(amt_row, textvariable=amt_v, font=f, width=18).pack(side="left")
        tk.Label(form, text="쇼핑몰", font=f, bg=BG, anchor="w").grid(row=3, column=0, sticky="w", pady=2)
        tk.OptionMenu(form, mall_v, "11번가", "옥션").grid(row=3, column=1, sticky="w", padx=6)
        here = os.path.dirname(os.path.abspath(__file__))
        hint = tk.Label(win, font=self._f(9), bg=BG, fg=MUTED, justify="left", anchor="w")
        shown, filled = [], [""]          # 목록에 보이는 건들 · 자동으로 채운 금액
        nothing = "승인을 요청할 접수가 없습니다. 먼저 «새 접수 가져와 검증» 을 눌러 주세요."

        def reload():
            import order_report
            items = self._sheet_items          # 새로 읽는 중이면 직전에 읽은 목록
            status = None if items is None else {x["no"]: x["status"] for x in items}
            try:
                found = order_report.candidates(order_report._read(), status)
            except Exception:
                found = []
            shown[:] = found
            labels = [f"{x['no']} · {x['name']} · {(x['title'] or '품의명 없음')[:14]} · "
                      + (f"{x['amount']:,}원" if x["amount"] else "금액 확인 전")
                      + ("" if x["status"] == "검증통과" else " · 확인필요") for x in found]
            pick_box.config(values=labels)
            cur = next((i for i, x in enumerate(found)
                        if x["no"] == no_v.get().strip() and x["name"] == mall_v.get()), None)
            pick_v.set(labels[cur] if cur is not None else "")
            if cur is not None and found[cur]["amount"] and amt_v.get() in ("", filled[0]):
                filled[0] = str(found[cur]["amount"])
                amt_v.set(filled[0])
                hint.config(text="")
            if not found:
                hint.config(text=nothing)
            elif hint.cget("text") == nothing:
                hint.config(text="")

        def picked(_e=None):
            x = shown[pick_box.current()]
            no_v.set(x["no"])
            mall_v.set(x["name"])
            filled[0] = str(x["amount"] or "")
            amt_v.set(filled[0])
            hint.config(text="" if x["amount"] else "[주문서 금액 확인] 을 누르면 금액이 저절로 채워집니다.")

        pick_box.bind("<<ComboboxSelected>>", picked)

        def check_price():
            no = no_v.get().strip()
            if not re.fullmatch(r"\d{6}-\d{3}", no):
                messagebox.showinfo("입력 확인", "먼저 접수를 골라 주세요.", parent=win)
                return
            script = "order_pay_auction.py" if mall_v.get() == "옥션" else "order_pay.py"
            filled[0] = amt_v.get()          # 새로 읽은 금액이 오면 지금 칸의 값을 바꾼다
            subprocess.Popen(_console([PY, "-X", "utf8", script, no, "--연습"]), cwd=here,
                             creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
            hint.config(text="검은 창에서 주문서를 열어 금액을 읽는 중입니다. 끝나면 금액 칸이 채워집니다. (결제하지 않습니다)")

        def tick():
            if win.winfo_exists():
                reload()
                win.after(3000, tick)

        tk.Button(amt_row, text="주문서 금액 확인", command=check_price, font=self._f(9), relief="flat", bg=BTN_BG, padx=8
                  ).pack(side="left", padx=(8, 0))
        hint.pack(fill="x", padx=14)
        self.refresh_all_now()
        win.after(100, tick)

        def args():
            no, amt = no_v.get().strip(), re.sub(r"[,\s원]", "", amt_v.get())
            if not re.fullmatch(r"\d{6}-\d{3}", no) or not amt.isdigit() or int(amt) <= 0:
                messagebox.showinfo("입력 확인", "접수번호(예 261219-001)와 금액(숫자)을 확인해 주세요.", parent=win)
                return None
            return no, amt, "auction" if mall_v.get() == "옥션" else "11st"

        def request(send):
            a = args()
            may = a and self._may_pay(a[0], a[2], win)
            if not may:
                return
            if send and not messagebox.askyesno(
                "보내기 확인",
                f"접수 {a[0]} · {mall_v.get()} · {int(a[1]):,}원\n승인 요청을 결제 담당자에게 «바로 보냅니다».\n계속할까요?",
                parent=win,
            ):
                return
            if may == "unpaid":
                order_guard.clear_unpaid(a[0], a[2])
            cmd = [PY, "-X", "utf8", "order_notify.py", "요청", a[0], a[1], "--몰", a[2]] + (["--보내기"] if send else [])
            subprocess.Popen(_console(cmd), cwd=here, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))

        def check():
            import order_notify
            if self._is_autopay_active():             # 여기서 먼저 읽으면 도우미가 그 답장을 놓쳐 결제하지 않는다
                messagebox.showinfo(
                    "«진행» 답장 확인",
                    "자동 결제 도우미가 켜져 있습니다.\n도우미가 20초마다 «진행» 답장을 스스로 확인하니 누르지 않으셔도 됩니다.\n\n"
                    "결과는 도우미의 검은 창과 위젯의 «결제 대기» 숫자에서 보세요.",
                    parent=win,
                )
                self.refresh()
                return
            try:
                approved, rejected = order_notify.check()
            except BaseException:
                messagebox.showinfo(
                    "답장 확인",
                    "잘못하신 게 아닙니다. 받은 쪽지를 읽지 못했습니다.\n쿨메신저를 켜고 로그인한 뒤 다시 눌러 주세요.",
                    parent=win,
                )
                return
            lines = [f"✓ 승인됨 — 접수 {x['no']} · {order_notify.MALL_NAMES.get(x['mall'], '')} · {x['amount']:,}원" for x in approved]
            lines += [f"✗ 승인 안 됨 — 접수 {x['no'] or '?'}: {x['reason']}" for x in rejected]
            messagebox.showinfo("«진행» 답장 확인", "\n".join(lines) if lines else "새 «진행» 답장이 없습니다.", parent=win)
            self.refresh()

        bf = tk.Frame(win, bg=BG)
        bf.pack(fill="x", padx=14, pady=(8, 0))
        tk.Button(bf, text="요청 쪽지 쓰기 (보내지 않음)", command=lambda: request(False), font=f, relief="flat", bg=BTN_BG, padx=8).pack(side="left")
        tk.Button(bf, text="바로 보내기", command=lambda: request(True), font=f, relief="flat", bg=BTN_WARN_BG, padx=8).pack(side="left", padx=6)
        tk.Button(win, text="«진행» 답장 확인", command=check, bg=GREEN, fg="white", font=f, relief="flat", padx=12).pack(anchor="w", padx=14, pady=(8, 0))
        ttk.Separator(win).pack(fill="x", padx=14, pady=(10, 4))
        import order_teacher
        left = tk.Label(win, font=f, bg=BG, fg=INK, anchor="w")
        left.pack(fill="x", padx=14)

        def show_left():
            if not win.winfo_exists():
                return
            n = order_teacher.pending()
            left.config(text=f"접수한 선생님께 보낼 알림: {n}통 밀려 있음" if n else "접수한 선생님께 보낼 알림: 없음")

        def teacher(send):
            if not order_teacher.pending():
                messagebox.showinfo("접수자 알림", "보낼 알림이 없습니다.", parent=win)
                return
            if send and not messagebox.askyesno(
                "보내기 확인",
                f"밀린 알림 {order_teacher.pending()}통(최대 10통)을\n접수한 선생님들께 «바로 보냅니다».\n계속할까요?",
                parent=win,
            ):
                return
            subprocess.Popen(
                _console([PY, "-X", "utf8", "order_teacher.py", "알림"] + (["--보내기"] if send else [])),
                cwd=here, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
            )
            for ms in (8000, 30000, 90000):
                win.after(ms, show_left)

        show_left()
        tf = tk.Frame(win, bg=BG)
        tf.pack(fill="x", padx=14, pady=(4, 0))
        tk.Button(tf, text="접수자 알림 쓰기 (보내지 않음, 한 통씩)", command=lambda: teacher(False), font=f, relief="flat", bg=BTN_BG, padx=8).pack(side="left")
        tk.Button(tf, text="바로 보내기", command=lambda: teacher(True), font=f, relief="flat", bg=BTN_WARN_BG, padx=8).pack(side="left", padx=6)
        tk.Button(win, text="닫기", command=win.destroy, font=f, relief="flat", padx=14).pack(pady=(6, 12))

    # ── 계정·연결 설정 창 (기존 기능 유지) ───────────────────────────
    def open_accounts(self):
        if getattr(self, "acc", None) is not None and self.acc.winfo_exists():
            self.acc.lift()
            return
        import order_account
        import order_collect
        f = self._f(10)
        win = self.acc = tk.Toplevel(self.root)
        win.title("접수함·쇼핑몰 연결 설정")
        win.configure(bg=BG)
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass
        win.resizable(False, False)

        def head(text):
            tk.Label(win, text=text, font=self._f(10, True), bg=BG, fg=INK, anchor="w").pack(fill="x", padx=14, pady=(10, 0))

        def note(text):
            tk.Label(win, text=text, font=self._f(9), bg=BG, fg=MUTED, anchor="w", justify="left",
                     wraplength=self._u(420)).pack(fill="x", padx=14)

        head("1. 접수함 연결 (구글 시트 접수함)")
        conn = tk.Label(win, font=f, bg=BG, anchor="w")
        conn.pack(fill="x", padx=14)
        note("주소는 앱스크립트 «웹 앱» 주소(…/exec 로 끝남), 열쇠는 접수함 시트 «설정» 탭 B2 칸입니다. 열쇠는 이 컴퓨터 안에만 저장되고 화면에 다시 보이지 않습니다.")
        form = tk.Frame(win, bg=BG)
        form.pack(fill="x", padx=14, pady=4)
        url_v, key_v = tk.StringVar(), tk.StringVar()
        tk.Label(form, text="접수 주소", font=f, bg=BG, fg=INK).grid(row=0, column=0, sticky="w", pady=2)
        tk.Entry(form, textvariable=url_v, width=34, font=f).grid(row=0, column=1, padx=(10, 0))
        tk.Label(form, text="결제용 열쇠", font=f, bg=BG, fg=INK).grid(row=1, column=0, sticky="w", pady=2)
        tk.Entry(form, textvariable=key_v, width=34, font=f, show="●").grid(row=1, column=1, padx=(10, 0))
        msg1 = tk.Label(win, text="", font=self._f(9), bg=BG, anchor="w", justify="left", wraplength=self._u(420))

        def conn_text():
            ok = order_collect.connected()
            conn.config(text="연결됨 ✔ (바꾸려면 아래에 새로 적고 저장)" if ok else "아직 연결 안 됨 ▲", fg=GREEN if ok else AMBER)

        conn_text()

        def save_conn():
            msg1.config(text="접수함에 물어보는 중…", fg=MUTED)
            win.update_idletasks()
            try:
                order_collect.save_connection(url_v.get(), key_v.get())
            except Exception as e:
                msg1.config(text=f"잘못하신 게 아닙니다. {e}", fg=AMBER)
                return
            key_v.set("")
            url_v.set("")
            msg1.config(text="연결을 확인하고 저장했습니다 ✔", fg=GREEN)
            conn_text()
            self.poll_queue()
            self.refresh()

        tk.Button(win, text="연결 확인하고 저장", command=save_conn, bg=GREEN, fg="white", font=f, relief="flat", padx=12).pack(anchor="w", padx=14, pady=(2, 0))
        msg1.pack(fill="x", padx=14)
        ttk.Separator(win).pack(fill="x", padx=14, pady=6)

        head("2. 쇼핑몰 로그인 계정 (11번가 · 옥션)")
        note("계정 이름·비밀번호는 이 프로그램이 읽거나 저장하지 않습니다. 전용 크롬 창에서 선생님이 직접 로그인합니다.")
        labels = {}
        for mall, m in order_account.MALLS.items():
            line = tk.Frame(win, bg=BG)
            line.pack(fill="x", padx=14, pady=3)
            tk.Label(line, text=m["이름"], font=self._f(10, True), bg=BG, fg=INK, width=6, anchor="w").pack(side="left")
            st = tk.Label(line, font=self._f(9), bg=BG, fg=MUTED, width=16, anchor="w")
            st.pack(side="left")
            labels[mall] = st

            def do_open(mall=mall):
                try:
                    order_account.open_mall(mall)
                    msg2.config(text="전용 크롬 창을 열었습니다. 그 창에서 로그인해 주세요.", fg=GREEN)
                except Exception as e:
                    msg2.config(text=f"잘못하신 게 아닙니다. {e}", fg=AMBER)
                refresh_states()

            def do_forget(mall=mall):
                name = order_account.MALLS[mall]["이름"]
                if not messagebox.askyesno(
                    "계정 바꾸기",
                    f"{name} 전용 창의 로그인 기록을 지웁니다.\n(장바구니·주문 내역은 쇼핑몰에 그대로 있습니다)\n"
                    "지운 뒤 «로그인 창 열기» 로 다른 계정으로 로그인하세요.\n\n지울까요?",
                    parent=win,
                ):
                    return
                try:
                    order_account.forget_login(mall)
                    msg2.config(text=f"{name} 로그인 기록을 지웠습니다. «로그인 창 열기» 로 새로 로그인하세요.", fg=GREEN)
                except Exception as e:
                    msg2.config(text=f"잘못하신 게 아닙니다. {e}", fg=AMBER)
                refresh_states()

            tk.Button(line, text="로그인 창 열기", command=do_open, font=self._f(9), relief="flat", bg=BTN_BG).pack(side="left", padx=2)
            tk.Button(line, text="다른 계정으로 바꾸기", command=do_forget, font=self._f(9), relief="flat", bg=BTN_WARN_BG).pack(side="left", padx=2)

        msg2 = tk.Label(win, text="", font=self._f(9), bg=BG, anchor="w", justify="left", wraplength=self._u(420))
        msg2.pack(fill="x", padx=14)

        def refresh_states():
            if not win.winfo_exists():
                return

            def show_states(got, _err):
                if got and win.winfo_exists():
                    for mall, lab in labels.items():
                        lab.config(text=got[mall])

            self._background(lambda: {m: order_account.mall_state(m) for m in labels}, show_states)      # 크롬이 꺼져 있으면 1초쯤 걸려 화면이 멈칫한다
            win.after(4000, refresh_states)

        refresh_states()
        ttk.Separator(win).pack(fill="x", padx=14, pady=6)
        note("결제 담당자 이름(쿨메신저)과 금액·횟수 한도는 «기본 설정» 에서 바꾸고 [저장] 을 누르세요.")
        tk.Button(win, text="닫기", command=win.destroy, font=f, relief="flat", padx=14).pack(pady=(6, 12))

    # ── 현황 계산 · 화면 갱신 · 폴링 ─────────────────────────────────
    def _set_tile(self, key, text, *, fg=INK, sub=None):
        t = self.c_tiles[key]
        is_long = len(str(text)) > 4
        t["num"].config(text=str(text), fg=fg, font=self._f(13 if is_long else 20, True))
        if sub is not None:
            t["sub"].config(text=sub)

    def _update_mode_badges(self, c):
        real_on = bool(c["allow_real_pay"])
        paused = bool(c["paused"])

        if real_on:
            bg, bd, bw, fg, em, fb, txt = RED_BG, RED_BORDER, 2, RED, "🔴", "●", "진짜 결제 허용"
            f_txt = "진짜 결제 허용 중"
        else:
            bg, bd, bw, fg, em, fb, txt = GREEN_BG, GREEN_BORDER, 1, GREEN_INK, "🟢", "●", "연습 모드"
            f_txt = "연습 모드 (돈 안 나감)"

        # 작은 화면 배지
        self.c_mode_box.config(bg=bg, highlightbackground=bd, highlightthickness=bw)
        self._set_icon(self.c_mode_icon, em, fb, fg=fg, bg=bg)
        self.c_mode_lbl.config(text=txt, bg=bg, fg=fg)

        # 큰 창 상단 모드바
        self.f_mode_box.config(bg=bg, highlightbackground=bd, highlightthickness=bw)
        self._set_icon(self.f_mode_icon, em, fb, fg=fg, bg=bg)
        self.f_mode_lbl.config(text=f_txt, bg=bg, fg=fg)

        if paused:
            if not self.f_pause_badge.winfo_manager():
                self.f_pause_badge.pack(side="left", padx=(self._u(8), 0))
            self._style_icon_btn(
                self.c_pause_btn, "▶", "▶", "멈춤 해제",
                bg=AMBER_BG, fg=AMBER, hover_bg="#fce7cb",
            )
        else:
            if self.f_pause_badge.winfo_manager():
                self.f_pause_badge.pack_forget()
            self._style_icon_btn(
                self.c_pause_btn, "⏸", "▲", "잠시 멈추기",
                bg=BTN_BG_ALT, fg=SUB, hover_bg="#dfe5ec",
            )

    def _update_checklist(self, c, guard_info, ledger_ok, ledger_rows):
        import order_secret
        has_approver = bool(c.get("approver", "").strip())
        inbox_ok = _check_inbox_connected()
        cool_done = bool(guard_info.get("has_approved_history"))
        mall_11st_ok = _check_mall_profile_exists("11st")
        mall_auc_ok = _check_mall_profile_exists("auction")
        has_pw = order_secret.exists()
        cfg_exists = order_guard._paths()[0].exists()
        pay_mode = c.get("pay_mode", "manual")
        if pay_mode == "web" and not has_pw:
            mode_state, mode_detail = "warn", "자동 입력 · 비밀번호 필요"
        elif cfg_exists and pay_mode in ("manual", "web"):
            mode_state, mode_detail = "done", ("직접 입력(안전)" if pay_mode == "manual" else "자동 입력")
        else:
            mode_state, mode_detail = "todo", "기본값 확인"
        practiced = bool(ledger_ok and ledger_rows)

        items = [
            ("① 결제 담당자", "done" if has_approver else "todo", "설정됨" if has_approver else "이름 적기 필요"),
            ("② 접수함 연결", "done" if inbox_ok else "todo", "연결됨" if inbox_ok else "연결 필요"),
            ("③ 쿨메신저", "done" if cool_done else "todo", "승인 확인됨" if cool_done else "직접 확인 (켜고 로그인)"),
            ("④ 쇼핑몰 로그인 (11번가·옥션)", "done" if (mall_11st_ok and mall_auc_ok) else ("warn" if (mall_11st_ok or mall_auc_ok) else "todo"),
             f"11번가 {'✓' if mall_11st_ok else '로그인 필요'} · 옥션 {'✓' if mall_auc_ok else '로그인 필요'}"),
            ("⑤ 결제 방식", mode_state, mode_detail),
            ("⑥ 연습 한 번", "done" if practiced else "todo", "기록 있음" if practiced else "연습 모드로 실행해 보기"),
        ]
        done_cnt = sum(1 for _n, st, _d in items if st == "done")
        for (row, mark, name, detail), (title, st, dtxt) in zip(self.prog_rows, items):
            if st == "done":
                mark.config(text="✔", fg=GREEN_INK)
                detail.config(text=dtxt, fg=GREEN_INK)
            elif st == "warn":
                mark.config(text="▲", fg=AMBER)
                detail.config(text=dtxt, fg=AMBER)
            else:
                mark.config(text="○", fg=MUTED)
                detail.config(text=dtxt, fg=MUTED)
            name.config(text=title)

        if done_cnt == len(items):
            self.prog_title_lbl.config(text="✔ 설정 완료!", fg=GREEN_INK)
            self._render_checklist_visibility(all_done=True)
        else:
            self.prog_title_lbl.config(text=f"설정 진행 ({done_cnt}/{len(items)} 완료)", fg=INK)
            self._render_checklist_visibility(all_done=False)

        # ⑤ 연결 카드 상태 갱신
        self.conn_status_lbl.config(
            text="접수함: 연결됨 ✔" if inbox_ok else "접수함: 아직 연결 안 됨 ▲ (아래 단추로 연결하세요)",
            fg=GREEN_INK if inbox_ok else AMBER,
        )

    def _update_tiles_and_summary(self, c, st, guard_info, ledger_ok, ledger_rows):
        has_approver = bool(c.get("approver", "").strip())

        # 설정 미완료면 숫자 타일 대신 주황 배너
        if not has_approver:
            if self.c_tiles_grid.winfo_manager():
                self.c_tiles_grid.pack_forget()
            if not self.c_setup_banner.winfo_manager():
                self.c_setup_banner.pack(fill="x")
        else:
            if self.c_setup_banner.winfo_manager():
                self.c_setup_banner.pack_forget()
            if not self.c_tiles_grid.winfo_manager():
                self.c_tiles_grid.pack(fill="x")

        # 1) 💳 결제 대기 (승인됐지만 아직 결제 전 — 로컬 order_guard)
        waiting_list = guard_info.get("approved_waiting") or []
        approved_nos = {x["no"] for x in waiting_list if x.get("no")}
        if guard_info.get("ok"):
            n_wait = len(waiting_list)
            self._set_tile(
                "pay_wait", f"{n_wait}건",
                fg=GREEN_INK if n_wait > 0 else INK,
                sub="승인됨 · 결제 전",
            )
        else:
            self._set_tile("pay_wait", "–", fg=MUTED, sub="상태 확인 불가")

        # 2) ✅ 오늘 완료 (로컬 장부 오늘 결제완료/서류발송 + order_guard 오늘 소비)
        today_iso = date.today().isoformat()
        if ledger_ok or guard_info.get("ok"):
            n_done, n_check = _today_paid(ledger_rows, guard_info.get("unconfirmed"), today_iso)
            self._set_tile("done", f"{n_done}건", fg=AMBER if n_check else GREEN_INK if n_done > 0 else INK,
                           sub=f"{n_check}건 결제됐는지 확인" if n_check else "오늘 결제 끝")
        else:
            self._set_tile("done", "–", fg=MUTED, sub="기록 확인 불가")

        # 3) ⏳ 승인 대기 & ⚠️ 확인·반려 (접수함 시트 기반 — 실패 시 «확인 불가», 0건으로 두지 않음)
        if self._sheet_state == "loading":
            self._set_tile("pending", "–", fg=MUTED, sub="접수함 읽는 중…")
            self._set_tile("warn", "–", fg=MUTED, sub="접수함 읽는 중…")
        elif self._sheet_state == "ok" and self._sheet_items is not None:
            pend_nos = set(guard_info.get("pending_nos") or set())
            warn_nos = set()
            for x in self._sheet_items:
                no, status = x["no"], x["status"]
                if status in ("접수", "검증통과"):
                    if no and no not in approved_nos:
                        pend_nos.add(no)
                elif status in ("확인필요", "반려"):
                    if no:
                        warn_nos.add(no)
            n_pend = len(pend_nos)
            n_warn = len(warn_nos)
            self._set_tile("pending", f"{n_pend}건", fg=INK, sub="접수·답장 대기")
            self._set_tile("warn", f"{n_warn}건", fg=AMBER if n_warn > 0 else INK, sub="서류 확인 필요")
        else:
            self._set_tile("pending", "확인 불가", fg=AMBER, sub="접수함 연결 필요")
            self._set_tile("warn", "확인 불가", fg=AMBER, sub="접수함 연결 필요")

        # 4) 💰 오늘 남은 한도 + 사용 막대
        n_used = int(st.get("오늘_승인건수", 0))
        amt_used = int(st.get("오늘_승인합계", 0))
        max_amt = max(1, int(c["max_amount_per_day"]))
        max_cnt = max(1, int(c["max_orders_per_day"]))
        rem_amt = max(0, max_amt - amt_used)
        rem_cnt = max(0, max_cnt - n_used)
        self._limit_ratio = amt_used / max_amt
        self.c_limit_lbl.config(
            text=f"오늘 남은 한도 {rem_amt:,}원 ({rem_cnt}건 남음)",
            fg=RED if (rem_amt == 0 or rem_cnt == 0) else INK,
        )
        self._draw_limit_bar()

        # 5) 🕐 마지막 확인 시각
        t_str = self._last_checked or datetime.now().strftime("%H:%M:%S")
        if self._sheet_state == "ok":
            sheet_note = "접수함 연결됨"
        elif self._sheet_state == "loading":
            sheet_note = "접수함 확인 중"
        else:
            sheet_note = "접수함 확인 불가"
        self.c_time_lbl.config(text=f"마지막 확인 {t_str} · {sheet_note}")

        # 6) 큰 창 ④ 오늘 작업 요약 라벨들
        self.stats.config(
            text=f"오늘 승인한 건수  {n_used} / {c['max_orders_per_day']}건   ·   "
                 f"오늘 승인한 금액  {amt_used:,} / {c['max_amount_per_day']:,}원"
        )
        a = order_guard.latest_approval()
        mall = {"11st": "11번가", "auction": "옥션"}.get((a or {}).get("mall"), "")
        self.pending.config(
            text=(f"결제 기다리는 승인 건: {mall} {a['amount']:,}원" if a else "결제 기다리는 승인 건: 없음"),
            fg=GREEN_INK if a else MUTED,
        )
        if self._sheet_state == "loading":
            self.queue.config(text="접수함 대기: 확인 중…", fg=MUTED)
        elif self._sheet_state == "ok" and self._sheet_items is not None:
            counts = {}
            for x in self._sheet_items:
                counts[x["status"]] = counts.get(x["status"], 0) + 1
            qtxt = ", ".join(f"{k} {v}건" for k, v in counts.items()) or "없음"
            self.queue.config(text=f"접수함 대기: {qtxt}", fg=SUB)
        else:
            self.queue.config(text="접수함 대기: 확인 불가 (접수함 연결을 확인하세요)", fg=AMBER)

    def refresh(self):
        if self._destroyed:
            return
        c = order_guard._cfg()
        st = order_guard.status()
        guard_info = _read_guard_readonly()
        ledger_ok, ledger_rows = _read_ledger_readonly()

        self._update_mode_badges(c)
        self._update_tiles_and_summary(c, st, guard_info, ledger_ok, ledger_rows)
        self._update_checklist(c, guard_info, ledger_ok, ledger_rows)
        self._auto_note()

        if self._t_ref is not None:
            try:
                self.root.after_cancel(self._t_ref)
            except tk.TclError:
                pass
        self._t_ref = self.root.after(5000, self.refresh)

    def poll_queue(self):
        if self._destroyed:
            return
        if not self._polling:
            self._polling = True

            def work():
                items = _fetch_sheet_list()
                checked = datetime.now().strftime("%H:%M:%S")
                if not self._destroyed:
                    try:
                        self.root.after(0, lambda it=items, ts=checked: self._finish_poll(it, ts))
                    except (tk.TclError, RuntimeError):
                        self._polling = False

            threading.Thread(target=work, daemon=True).start()

        if self._t_poll is not None:
            try:
                self.root.after_cancel(self._t_poll)
            except tk.TclError:
                pass
        self._t_poll = self.root.after(60000, self.poll_queue)

    def _finish_poll(self, items, checked_str):
        self._polling = False
        if self._destroyed:
            return
        self._last_checked = checked_str
        if items is None:
            self._sheet_state = "error"
            self._sheet_items = None
        else:
            self._sheet_state = "ok"
            self._sheet_items = items
        self.refresh()

    def refresh_all_now(self):
        self._sheet_state = "loading"
        self.refresh()
        self.poll_queue()

    # ── 종료 및 타이머 정리 ──────────────────────────────────────────
    def _cancel_all_timers(self):
        for attr in ("_t_ref", "_t_poll", "_t_toast", "_t_onboard", "_t_gear", "_t_pos"):
            tid = getattr(self, attr, None)
            if tid is not None:
                try:
                    self.root.after_cancel(tid)
                except tk.TclError:
                    pass
                setattr(self, attr, None)

    def _on_close(self):
        if self._destroyed:
            return
        was_compact = (self.view_mode == "compact")
        self._destroyed = True
        self._cancel_all_timers()
        if was_compact:
            try:
                x, y = self.root.winfo_x(), self.root.winfo_y()
                w = self.root.winfo_width()
                if w > 40:
                    self.pos.update(x=x, y=y, right=x + w, top=y, compact_topmost=self.compact_topmost)
                    _save_pos(self.pos)
            except tk.TclError:
                pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _on_destroy(self, event):
        if event.widget is self.root:
            self._destroyed = True
            self._cancel_all_timers()


def main(argv):
    _enable_dpi_awareness()
    root = tk.Tk()
    import order_errors
    root.report_callback_exception = order_errors.tk_hook("기타")
    Widget(root, autostart=("--shot" not in argv))
    if "--shot" in argv:
        from PIL import ImageGrab
        root.update()

        def shot():
            k = ImageGrab.grab().size[0] / root.winfo_screenwidth()  # 화면 배율(125% 등)을 곱해야 창 전체가 찍힌다
            x, y, w, h = root.winfo_rootx(), root.winfo_rooty(), root.winfo_width(), root.winfo_height()
            ImageGrab.grab(bbox=(int(x * k), int(y * k), int((x + w) * k), int((y + h) * k))).save(
                argv[argv.index("--shot") + 1]
            )
            root.destroy()

        root.after(600, shot)
    root.mainloop()


if __name__ == "__main__":
    import order_errors
    order_errors.run("기타", main, sys.argv[1:])
