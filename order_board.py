# -*- coding: utf-8 -*-
r"""접수 현황 판 — 학교 물품 결제 신청 건의 진행 단계를 한눈에 보는 읽기 전용 창.

  .\.venv\Scripts\pythonw.exe -X utf8 order_board.py          현황 판 열기
  .\.venv\Scripts\python.exe -X utf8 order_board.py --시험     가짜 데이터 5건으로 화면 시험

특징:
  - 읽기 전용: 어떤 결제·승인·삭제·파일 저장 동작도 호출하지 않는다.
  - 개인정보 보호: 전화번호·확인코드·열쇠·접수코드·카드·주문번호·비밀번호는
    읽거나 화면·로그·상태 파일에 남기지 않는다. 이름은 가운데 글자를 가려 표시한다.
  - 자리·크기·항상 위 설정만 %LOCALAPPDATA%\neis-automation\order_board_state.json 에 저장한다.
  - 2분마다 자동으로 새로 읽으며, ↻ 버튼이나 오른쪽 클릭 메뉴로 즉시 새로 읽을 수 있다.
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import sys
import threading
import tkinter as tk
from datetime import date, datetime
from pathlib import Path

# ── 경로 · 상수 ───────────────────────────────────────────────────────
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

CONFIG_DIR = Path(
    os.environ.get("NEIS_CONFIG_DIR")
    or (Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "neis-automation")
)
STATE_FILE = CONFIG_DIR / "order_board_state.json"
LOG_FILE = CONFIG_DIR / "order_board.log"

REFRESH_MS = 2 * 60 * 1000  # 2분마다 자동 새로 읽기
DEFAULT_W, DEFAULT_H = 440, 640
MIN_W, MIN_H = 380, 460
GRIP = 5  # 가장자리 크기 조절 폭(px)

# ── 밝은 카드 팔레트 · 통일된 단계 색 ────────────────────────────────
BG = "#f4f6f9"          # 전체 바탕 (부드러운 밝은 회색)
SURFACE = "#ffffff"     # 카드·제목 줄 바탕
BORDER = "#d8dde6"      # 창 외곽선
CARD_LINE = "#e2e8f0"   # 카드 테두리
HAIRLINE = "#e8ecf2"    # 내부 구분선
HOVER = "#eef2f7"       # 버튼 마우스 올림

INK = "#1f2937"         # 진한 본문 글자
SUB = "#4b5563"         # 보조 설명 글자
MUTED = "#6b7280"       # 흐린 안내 글자
PLACEHOLDER = "#9ca3af" # 입력 칸 안내 문구

# 단계 색 통일: 진행=초록, 주의=주황, 완료=짙은 초록 (색만으로 구분하지 않고 글자도 함께 표시)
TONES = {
    "progress": {
        "bar": "#22a055",
        "bg": "#eaf8ef",
        "fg": "#166534",
        "tag": "진행",
        "mark": "●",
    },
    "warn": {
        "bar": "#e07016",
        "bg": "#fff3e6",
        "fg": "#b45309",
        "tag": "주의",
        "mark": "▲",
    },
    "done": {
        "bar": "#145c38",
        "bg": "#dff2e7",
        "fg": "#0f4c2e",
        "tag": "완료",
        "mark": "✔",
    },
}
STEP_OFF_BAR = "#e5e7eb"
STEP_OFF_FG = "#9ca3af"
MALL_BG = "#f1f5f9"
MALL_FG = "#334155"

STEP_LABELS = ("① 접수", "② 서류검토", "③ 승인대기", "④ 결제", "⑤ 서류발송")


# ── 로그 · 상태 파일 (개인정보 절대 금지) ────────────────────────────
def log_event(msg):
    """건수·오류 종류만 기록한다. 이름·접수번호·전화번호·주소는 절대 적지 않는다."""
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        old = LOG_FILE.read_text(encoding="utf-8").splitlines()[-200:] if LOG_FILE.exists() else []
        row = f"{datetime.now().strftime('%m-%d %H:%M:%S')}  {msg[:160]}"
        LOG_FILE.write_text("\n".join(old + [row]) + "\n", encoding="utf-8")
    except Exception:
        pass


def load_state():
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(state):
    """창 위치·크기·항상 위 여부만 저장한다."""
    safe = {}
    for k in ("x", "y", "w", "h"):
        if isinstance(state.get(k), int):
            safe[k] = state[k]
    if isinstance(state.get("topmost"), bool):
        safe["topmost"] = state["topmost"]
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(safe, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, STATE_FILE)
    except Exception as e:
        log_event(f"상태 저장 실패: {type(e).__name__}")


# ── 모니터 위치 보정 (달력위젯·바로가기위젯과 같은 방식) ──────────────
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
            return x, y
        a = mi.rcWork
        w_fit = min(w, max(200, a.right - a.left))
        h_fit = min(h, max(200, a.bottom - a.top))
        x = max(a.left, min(x, a.right - w_fit))
        y = max(a.top, min(y, a.bottom - h_fit))
    except Exception:
        pass
    return x, y


# ── 이름 가리기 · 금액 표기 ───────────────────────────────────────────
def mask_name(raw):
    """품의자 이름의 가운데 글자를 가린다. 예: 홍길동→홍*동, 홍길→홍*, 남궁민수→남**수."""
    s = (raw or "").strip()
    if not s:
        return ""
    if len(s) == 1:
        return "*"
    if len(s) == 2:
        return s[0] + "*"
    return s[0] + ("*" * (len(s) - 2)) + s[-1]


def fmt_money(val):
    if val is None:
        return "금액 확인 중"
    try:
        return f"{int(val):,}원"
    except (ValueError, TypeError):
        return "금액 확인 중"


def _expected_malls(mall_str, pay):
    malls = [m.strip() for m in (mall_str or "").split("+") if m.strip()]
    if malls:
        return malls
    return list((pay or {}).keys())


def _pick_amount(row):
    """결제 금액이 있으면 결제 합계, 없으면 견적 총합계, 없으면 품의금액을 쓴다."""
    pay = row.get("pay") or {}
    paid_amts = [
        p.get("amount") for p in pay.values()
        if isinstance(p, dict) and p.get("stage") in ("결제완료", "서류발송") and p.get("amount") is not None
    ]
    if paid_amts:
        return sum(int(a) for a in paid_amts)
    prep_amts = [
        p.get("amount") for p in pay.values()
        if isinstance(p, dict) and p.get("amount") is not None
    ]
    if row.get("total") is not None:
        return row["total"]
    if prep_amts:
        return sum(int(a) for a in prep_amts)
    if row.get("cap") is not None:
        return row["cap"]
    return None


def _is_today(item, today_iso, today_yymmdd):
    d = str(item.get("date") or "")
    if d.startswith(today_iso):
        return True
    no = str(item.get("no") or "")
    if len(no) >= 6 and no[:6] == today_yymmdd:
        return True
    return False


# ── 단계 판단 (1~5단계 + 색 계열 + 한 줄 설명) ────────────────────────
def evaluate_stage(row, sheet_item, sheet_ok, guard_state):
    """로컬 기록 + 접수함 시트 + 승인 상태(읽기 전용)로 5단계 진행 상태를 판단한다.

    반환: dict(step=1..5, tone='progress'|'warn'|'done', badge=str, desc=str,
               is_paid=bool, needs_check=bool)
    """
    verdict = (row or {}).get("verdict") or ""
    pay = (row or {}).get("pay") or {}
    mall_str = (row or {}).get("mall") or ""
    sheet_status = (sheet_item or {}).get("status") or ""
    g_status = (guard_state or {}).get("state") or ""      # "approved" | "pending" | ""
    g_done = (guard_state or {}).get("done_malls") or set()

    expected = _expected_malls(mall_str, pay)
    stages = {m: p.get("stage") for m, p in pay.items() if isinstance(p, dict) and p.get("stage")}

    # 1) ⑤ 서류 발송까지 끝
    if stages:
        all_sent = bool(expected) and all(stages.get(m) == "서류발송" for m in expected)
        if not expected:
            all_sent = all(v == "서류발송" for v in stages.values())
        if all_sent:
            return {
                "step": 5,
                "tone": "done",
                "badge": "⑤ 서류 발송까지 끝",
                "desc": "결제와 증빙 서류 발송까지 모두 끝났어요.",
                "is_paid": True,
                "needs_check": False,
            }

        # 2) ④ 결제 완료 (전체 또는 일부)
        paid_malls = [m for m, st in stages.items() if st in ("결제완료", "서류발송")]
        if paid_malls:
            all_paid = (bool(expected) and all(stages.get(m) in ("결제완료", "서류발송") for m in expected)) or (
                not expected and len(paid_malls) == len(stages)
            )
            if all_paid:
                return {
                    "step": 4,
                    "tone": "progress",
                    "badge": "④ 결제 완료",
                    "desc": "결제가 끝났어요. 영수증 등 증빙 서류 발송을 준비하고 있어요.",
                    "is_paid": True,
                    "needs_check": False,
                }
            return {
                "step": 4,
                "tone": "progress",
                "badge": "④ 일부 결제 완료",
                "desc": "한 쇼핑몰 결제가 끝났어요. 나머지 쇼핑몰 결제를 이어서 진행해요.",
                "is_paid": False,
                "needs_check": False,
            }

        # 3) 주문서 준비 (③~④)
        if any(st == "주문서준비" for st in stages.values()):
            if g_status == "approved":
                return {
                    "step": 4,
                    "tone": "progress",
                    "badge": "④ 결제 진행 중",
                    "desc": "결제 승인이 완료되어 주문서에서 결제를 진행하고 있어요.",
                    "is_paid": False,
                    "needs_check": False,
                }
            if g_status == "pending":
                return {
                    "step": 3,
                    "tone": "progress",
                    "badge": "③ 결제 승인 대기",
                    "desc": "주문서 준비를 마쳤고 결제 담당 선생님의 승인을 기다리고 있어요.",
                    "is_paid": False,
                    "needs_check": False,
                }
            return {
                "step": 4,
                "tone": "progress",
                "badge": "④ 주문서 준비",
                "desc": "주문서를 준비했어요. 승인 뒤 결제 담당 선생님이 결제를 진행해요.",
                "is_paid": False,
                "needs_check": False,
            }

    # 4) 반려 (② 주의)
    if verdict == "반려" or sheet_status == "반려":
        return {
            "step": 2,
            "tone": "warn",
            "badge": "② 서류 검토 · 반려",
            "desc": "반려됨 — 쿨메신저 쪽지에서 이유를 확인하고, 서류를 고쳐 다시 접수해 주세요.",
            "is_paid": False,
            "needs_check": True,
        }

    # 5) 확인필요 (② 주의)
    if verdict == "확인필요" or sheet_status == "확인필요":
        return {
            "step": 2,
            "tone": "warn",
            "badge": "② 서류 검토 · 확인 필요",
            "desc": "결제 담당 선생님이 서류를 한 번 더 확인하고 있어요 — 다시 접수하지 말고 기다려 주세요.",
            "is_paid": False,
            "needs_check": True,
        }

    # 6) 검증 통과 (③ 승인 대기 / 승인됨, 또는 시트에서 빠진 완료 건)
    if verdict == "통과" or sheet_status == "검증통과":
        if g_status == "approved":
            return {
                "step": 4,
                "tone": "progress",
                "badge": "④ 결제 승인됨",
                "desc": "결제 담당 선생님이 승인했어요. 곧 결제가 진행됩니다.",
                "is_paid": False,
                "needs_check": False,
            }
        if g_status == "pending":
            return {
                "step": 3,
                "tone": "progress",
                "badge": "③ 결제 승인 대기",
                "desc": "승인 요청을 보냈어요. 결제 담당 선생님의 승인을 기다리고 있어요.",
                "is_paid": False,
                "needs_check": False,
            }
        if g_done:
            return {
                "step": 4,
                "tone": "progress",
                "badge": "④ 결제 완료",
                "desc": "결제가 끝났어요. 영수증 등 증빙 서류 발송을 기다리고 있어요.",
                "is_paid": True,
                "needs_check": False,
            }
        if sheet_ok and sheet_item is None:
            return {
                "step": 4,
                "tone": "progress",
                "badge": "처리 끝남",
                "desc": "접수함에서 처리가 끝난 건이에요. 이 컴퓨터에는 결제 기록이 없으니, 결제완료인지 반려인지는 접수 시트에서 확인해 주세요.",
                "is_paid": False,
                "needs_check": False,
            }
        return {
            "step": 3,
            "tone": "progress",
            "badge": "③ 결제 승인 대기",
            "desc": "서류 검토를 통과했습니다. 결제 담당 선생님의 승인을 기다리고 있어요.",
            "is_paid": False,
            "needs_check": False,
        }

    # 7) ① 접수 (검토 전)
    return {
        "step": 1,
        "tone": "progress",
        "badge": "① 접수 완료",
        "desc": "접수가 들어왔어요. 잠시 뒤 자동으로 서류를 검토합니다.",
        "is_paid": False,
        "needs_check": False,
    }


# ── 데이터 읽기 (읽기 전용 · 백그라운드 스레드에서 호출) ──────────────
def _read_ledger_safe():
    try:
        import order_report
        rows = order_report._read()
        return rows if isinstance(rows, dict) else {}
    except Exception as e:
        log_event(f"로컬 기록 읽기 실패: {type(e).__name__}")
        return {}


def _read_sheet_safe():
    """접수함 시트에서 list 만 읽는다. phone 필드는 절대 읽거나 저장하지 않는다."""
    try:
        import order_collect
        res = order_collect.call(action="list")
        raw_list = res.get("list") if isinstance(res, dict) else []
        out = {}
        for x in raw_list or []:
            if not isinstance(x, dict):
                continue
            no = str(x.get("no") or "").strip()
            if not no:
                continue
            # phone 은 의도적으로 제외 — name·time·status 만 취한다
            out[no] = {
                "no": no,
                "time": str(x.get("time") or ""),
                "name": str(x.get("name") or "").strip(),
                "status": str(x.get("status") or "").strip(),
            }
        return True, out
    except Exception as e:
        log_event(f"접수함 연결 안 됨: {type(e).__name__}")
        return False, {}


def _read_guard_safe():
    """order_guard.py 의 읽기 전용 함수로 승인 대기/승인됨 상태만 확인한다.

    승인 소비·생성·변경 함수는 절대 호출하지 않으며, 확인코드(code)도 읽지 않는다.
    """
    try:
        import order_guard
        state_path = order_guard._paths()[1]
        if not state_path.exists():
            return {}
        with order_guard._state_lock():
            now = datetime.now()
            s = order_guard._load(now)
            c = order_guard._cfg()
            valid_approved = {a["no"] for a in order_guard._valid_approvals(s, c, now, None) if a.get("no")}
            now_iso = now.isoformat()
            pending_active = {
                no for no, p in (s.get("pending") or {}).items()
                if isinstance(p, dict) and not p.get("used") and now_iso <= str(p.get("expires_iso") or "")
            }
            done_malls = {
                no: set(m.keys())
                for no, m in (s.get("done_malls") or {}).items()
                if isinstance(m, dict) and m
            }
        result = {}
        for no in valid_approved | pending_active | set(done_malls.keys()):
            st = "approved" if no in valid_approved else ("pending" if no in pending_active else "")
            result[no] = {"state": st, "done_malls": done_malls.get(no, set())}
        return result
    except Exception as e:
        log_event(f"승인 상태 읽기 건너뜀: {type(e).__name__}")
        return {}


def build_records(ledger, sheet_ok, sheet_map, guard_map):
    """로컬 기록·접수함 시트·승인 상태를 접수번호 기준으로 합쳐 최신순 목록을 만든다."""
    all_nos = set(ledger.keys()) | set(sheet_map.keys())
    today = date.today()
    today_iso = today.isoformat()
    today_yymmdd = today.strftime("%y%m%d")

    items = []
    for no in sorted(all_nos, reverse=True):
        row = ledger.get(no)
        sh = sheet_map.get(no)
        gd = guard_map.get(no)

        stage = evaluate_stage(row, sh, sheet_ok, gd)

        raw_name = (sh or {}).get("name") or ""
        if raw_name:
            display_name = mask_name(raw_name)
        elif not sheet_ok:
            display_name = "이름 확인 불가(접수함 연결 필요)"
        else:
            display_name = "처리 완료 건(이름 비표시)"

        mall = ((row or {}).get("mall") or "").strip() or "확인 중"
        amount = _pick_amount(row) if row else None
        rec_date = (row or {}).get("date") or ""

        items.append({
            "no": no,
            "date": rec_date,
            "is_today": _is_today({"no": no, "date": rec_date}, today_iso, today_yymmdd),
            "raw_name": raw_name,           # 메모리 필터 전용 — 화면·로그·파일 출력 금지
            "display_name": display_name,   # 항상 가려진 이름 또는 안내 문구
            "mall": mall,
            "amount_text": fmt_money(amount),
            "step": stage["step"],
            "tone": stage["tone"],
            "badge": stage["badge"],
            "desc": stage["desc"],
            "is_paid": stage["is_paid"],
            "needs_check": stage["needs_check"],
        })

    summary = {
        "today": sum(1 for x in items if x["is_today"]),
        "paid": sum(1 for x in items if x["is_paid"]),
        "check": sum(1 for x in items if x["needs_check"]),
        "total": len(items),
    }
    return items, summary


def fetch_live_data():
    """실제 데이터 읽기(로컬 장부 + 접수함 시트 + 승인 상태)."""
    ledger = _read_ledger_safe()
    sheet_ok, sheet_map = _read_sheet_safe()
    guard_map = _read_guard_safe()
    log_event(f"읽기 완료: 로컬 {len(ledger)}건, 접수함 {'연결' if sheet_ok else '미연결'}({len(sheet_map)}건)")
    items, summary = build_records(ledger, sheet_ok, sheet_map, guard_map)
    return {
        "items": items,
        "summary": summary,
        "sheet_ok": sheet_ok,
        "at": datetime.now().strftime("%H:%M"),
    }


def fetch_demo_data():
    """--시험 용 가짜 데이터 5건 (통과 / 확인필요 / 결제완료 / 서류발송 / 옥션). 이름은 전부 가짜."""
    today = date.today()
    d = today.isoformat()
    yy = today.strftime("%y%m%d")
    ledger = {
        f"{yy}-005": {
            "no": f"{yy}-005", "date": d, "mall": "11번가",
            "cap": 50000, "total": 48000, "verdict": "통과", "kinds": [], "signed": True,
        },
        f"{yy}-004": {
            "no": f"{yy}-004", "date": d, "mall": "11번가",
            "cap": 120000, "total": 125000, "verdict": "확인필요", "kinds": ["단가 초과"], "signed": True,
        },
        f"{yy}-003": {
            "no": f"{yy}-003", "date": d, "mall": "11번가",
            "cap": 95000, "total": 89500, "verdict": "통과", "kinds": [], "signed": True,
            "pay": {"11번가": {"stage": "결제완료", "amount": 89500, "at": f"{d} 10:20", "paid_at": f"{d} 10:20"}},
        },
        f"{yy}-002": {
            "no": f"{yy}-002", "date": d, "mall": "11번가",
            "cap": 220000, "total": 210000, "verdict": "통과", "kinds": [], "signed": True,
            "pay": {"11번가": {"stage": "서류발송", "amount": 210000, "at": f"{d} 09:40", "paid_at": f"{d} 09:30"}},
        },
        f"{yy}-001": {
            "no": f"{yy}-001", "date": d, "mall": "옥션",
            "cap": 70000, "total": 64200, "verdict": "통과", "kinds": [], "signed": True,
            "pay": {"옥션": {"stage": "주문서준비", "amount": 64200, "at": f"{d} 09:10"}},
        },
    }
    sheet_map = {
        f"{yy}-005": {"no": f"{yy}-005", "time": "11:05", "name": "테스트", "status": "검증통과"},
        f"{yy}-004": {"no": f"{yy}-004", "time": "10:42", "name": "테이", "status": "확인필요"},
        f"{yy}-003": {"no": f"{yy}-003", "time": "10:10", "name": "테삼트", "status": "검증통과"},
        f"{yy}-002": {"no": f"{yy}-002", "time": "09:20", "name": "테사트", "status": "검증통과"},
        f"{yy}-001": {"no": f"{yy}-001", "time": "09:00", "name": "테옥션", "status": "검증통과"},
    }
    guard_map = {
        f"{yy}-005": {"state": "pending", "done_malls": set()},
        f"{yy}-001": {"state": "approved", "done_malls": set()},
    }
    items, summary = build_records(ledger, True, sheet_map, guard_map)
    return {
        "items": items,
        "summary": summary,
        "sheet_ok": True,
        "at": datetime.now().strftime("%H:%M"),
    }


# ── UI 컴포넌트: 5단계 진행 막대 (Canvas) ────────────────────────────
class StepBar(tk.Canvas):
    """5칸 진행 막대: ① 접수 ② 서류검토 ③ 승인대기 ④ 결제 ⑤ 서류발송."""

    def __init__(self, parent, step, tone, bg=SURFACE):
        super().__init__(parent, bg=bg, height=34, highlightthickness=0, bd=0)
        self.step = max(1, min(5, int(step)))
        self.tone = TONES.get(tone, TONES["progress"])
        self.bind("<Configure>", lambda e: self._draw())

    def _round_rect(self, x1, y1, x2, y2, r, **kw):
        r = min(r, (x2 - x1) / 2, (y2 - y1) / 2)
        pts = [
            x1 + r, y1, x2 - r, y1,
            x2, y1, x2, y1 + r,
            x2, y2 - r, x2, y2,
            x2 - r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r,
            x1, y1 + r, x1, y1,
        ]
        return self.create_polygon(pts, smooth=True, **kw)

    def _draw(self):
        self.delete("all")
        w = max(220, self.winfo_width())
        gap = 5
        seg_w = (w - gap * 4) / 5.0
        bar_y1, bar_y2 = 4, 12
        for i, label in enumerate(STEP_LABELS, start=1):
            x1 = i_x = (i - 1) * (seg_w + gap)
            x2 = x1 + seg_w
            active = i <= self.step
            fill = self.tone["bar"] if active else STEP_OFF_BAR
            self._round_rect(x1, bar_y1, x2, bar_y2, 4, fill=fill, outline="")
            is_curr = i == self.step
            fg = self.tone["fg"] if is_curr else (SUB if active else STEP_OFF_FG)
            font = ("맑은 고딕", 8, "bold") if is_curr else ("맑은 고딕", 8)
            self.create_text(i_x + seg_w / 2, 24, text=label, fill=fg, font=font)


# ── 메인 창 ──────────────────────────────────────────────────────────
class OrderBoardApp:
    def __init__(self, demo=False, persist_state=True):
        try:
            ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-2))
        except Exception:
            pass

        self.demo = demo
        self.persist_state = persist_state and not demo
        self.state = load_state()
        self.items = []
        self.summary = {"today": 0, "paid": 0, "check": 0, "total": 0}
        self.sheet_ok = True
        self.loading = False
        self.destroyed = False
        self._round_size = None
        self._want_geom = None
        self._drag_origin = None
        self._resize_origin = None
        self._filter_placeholder = True

        r = self.root = tk.Tk()
        import order_errors
        r.report_callback_exception = order_errors.tk_hook("기타")
        r.title("접수 현황 판" + (" (시험)" if demo else ""))
        r.overrideredirect(True)
        r.configure(bg=BORDER)

        self.unit = max(1.0, round(r.winfo_fpixels("1i")) / 96.0)
        self.min_w = round(MIN_W * self.unit)
        self.min_h = round(MIN_H * self.unit)

        w = self.state.get("w") if isinstance(self.state.get("w"), int) else round(DEFAULT_W * self.unit)
        h = self.state.get("h") if isinstance(self.state.get("h"), int) else round(DEFAULT_H * self.unit)
        w, h = max(self.min_w, w), max(self.min_h, h)

        sw, sh = r.winfo_screenwidth(), r.winfo_screenheight()
        x = self.state.get("x") if isinstance(self.state.get("x"), int) else (sw - w - 36)
        y = self.state.get("y") if isinstance(self.state.get("y"), int) else max(28, (sh - h) // 2)
        x, y = keep_on_monitor(x, y, w, h)
        self._apply_geometry(w, h, x, y)

        self.topmost_var = tk.BooleanVar(value=bool(self.state.get("topmost", False)))
        r.attributes("-topmost", self.topmost_var.get())

        self._build_ui()
        self._build_menu()

        r.bind("<Configure>", self._on_configure)
        r.bind("<Escape>", lambda e: self.close())
        r.protocol("WM_DELETE_WINDOW", self.close)

        # 작업표시줄에 표시 (기본 항상 위가 꺼져 있으므로 가려져도 쉽게 다시 꺼낼 수 있게)
        r.update_idletasks()
        self._show_in_taskbar()
        self._round_corners()

        # 초기 데이터 읽기
        if self.demo:
            self._apply_result(fetch_demo_data())
        else:
            self.refresh_now()
            r.after(REFRESH_MS, self._schedule_refresh)

    # ── 창 외형 · 작업표시줄 · 둥근 모서리 ────────────────────────────
    def _show_in_taskbar(self):
        try:
            hwnd = int(self.root.wm_frame(), 16)
            u = ctypes.windll.user32
            style = u.GetWindowLongW(hwnd, -20)
            style = (style & ~0x00000080) | 0x00040000  # ~WS_EX_TOOLWINDOW | WS_EX_APPWINDOW
            u.SetWindowLongW(hwnd, -20, style)
            self.root.withdraw()
            self.root.deiconify()
        except Exception:
            pass

    def _apply_geometry(self, w, h, x, y):
        geom = f"{int(w)}x{int(h)}+{int(x)}+{int(y)}"
        self._want_geom = geom
        self.root.geometry(geom)

    def _round_corners(self):
        try:
            w, h = self.root.winfo_width(), self.root.winfo_height()
            if (w, h) == self._round_size or w < 40 or h < 40:
                return
            self._round_size = (w, h)
            rad = int(16 * self.unit)
            hwnd = int(self.root.wm_frame(), 16)
            rgn = ctypes.windll.gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, rad, rad)
            ctypes.windll.user32.SetWindowRgn(hwnd, rgn, True)
            if self._want_geom and not self._drag_origin and not self._resize_origin:
                g = self._want_geom
                self.root.after(
                    80,
                    lambda: (
                        not self.destroyed
                        and self._want_geom == g
                        and not self._drag_origin
                        and not self._resize_origin
                        and self.root.geometry(g)
                    ),
                )
        except Exception:
            pass

    def _on_configure(self, event):
        if event.widget is self.root:
            self._round_corners()

    # ── UI 구성 ──────────────────────────────────────────────────────
    def _build_ui(self):
        # 1px 테두리 안쪽 본체
        outer = tk.Frame(self.root, bg=BG)
        outer.pack(fill="both", expand=True, padx=1, pady=1)

        # 좌/우/하단 크기 조절 가장자리
        left_grip = tk.Frame(outer, bg=BG, width=GRIP, cursor="sb_h_double_arrow")
        left_grip.pack(side="left", fill="y")
        self._bind_resize(left_grip, "left")

        right_grip = tk.Frame(outer, bg=BG, width=GRIP, cursor="sb_h_double_arrow")
        right_grip.pack(side="right", fill="y")
        self._bind_resize(right_grip, "right")

        main = tk.Frame(outer, bg=BG)
        main.pack(side="left", fill="both", expand=True)

        bottom_grip = tk.Frame(main, bg=BG, height=GRIP, cursor="sb_v_double_arrow")
        bottom_grip.pack(side="bottom", fill="x")
        self._bind_resize(bottom_grip, "bottom")

        # 1) 제목 줄 (끌어서 창 이동)
        header = tk.Frame(main, bg=SURFACE, padx=10, pady=9)
        header.pack(fill="x")
        tk.Frame(main, bg=HAIRLINE, height=1).pack(fill="x")

        dot = tk.Canvas(header, width=10, height=10, bg=SURFACE, highlightthickness=0)
        dot.create_oval(1, 1, 9, 9, fill=TONES["progress"]["bar"], outline="")
        dot.pack(side="left", padx=(0, 7))

        title_text = "접수 현황 판" + (" · 시험" if self.demo else "")
        title_lbl = tk.Label(header, text=title_text, bg=SURFACE, fg=INK, font=("맑은 고딕", 11, "bold"))
        title_lbl.pack(side="left")

        close_btn = tk.Label(header, text="✕", bg=SURFACE, fg=MUTED, font=("맑은 고딕", 9), padx=6, pady=2, cursor="hand2")
        close_btn.pack(side="right")
        close_btn.bind("<Button-1>", lambda e: self.close())
        close_btn.bind("<Enter>", lambda e: close_btn.configure(bg=HOVER, fg=INK))
        close_btn.bind("<Leave>", lambda e: close_btn.configure(bg=SURFACE, fg=MUTED))

        self.refresh_btn = tk.Label(
            header, text="↻", bg=SURFACE, fg=SUB, font=("맑은 고딕", 11, "bold"), padx=6, pady=1, cursor="hand2"
        )
        self.refresh_btn.pack(side="right", padx=(2, 2))
        self.refresh_btn.bind("<Button-1>", lambda e: self.refresh_now())
        self.refresh_btn.bind("<Enter>", lambda e: self.refresh_btn.configure(bg=HOVER, fg=INK))
        self.refresh_btn.bind("<Leave>", lambda e: self.refresh_btn.configure(bg=SURFACE, fg=SUB))

        self.stamp_lbl = tk.Label(header, text="읽는 중…", bg=SURFACE, fg=MUTED, font=("맑은 고딕", 8), padx=4)
        self.stamp_lbl.pack(side="right")

        for w in (header, dot, title_lbl, self.stamp_lbl):
            self._bind_drag(w)
            w.bind("<Button-3>", self._popup_menu)

        # 2) 맨 위 요약 칸
        sum_wrap = tk.Frame(main, bg=BG, padx=10)
        sum_wrap.pack(fill="x", pady=(10, 6))
        sum_card = tk.Frame(sum_wrap, bg=SURFACE, highlightbackground=CARD_LINE, highlightthickness=1, padx=12, pady=9)
        sum_card.pack(fill="x")
        self.summary_lbl = tk.Label(
            sum_card,
            text="오늘 접수 0건 · 결제 완료 0건 · 확인이 필요한 건 0건",
            bg=SURFACE, fg=INK, font=("맑은 고딕", 9, "bold"), anchor="w", justify="left",
        )
        self.summary_lbl.pack(fill="x")
        for w in (sum_wrap, sum_card, self.summary_lbl):
            w.bind("<Button-3>", self._popup_menu)

        # 접수함 미연결 안내 배너 (평소엔 숨김)
        self.notice_wrap = tk.Frame(main, bg=BG, padx=10)
        notice_box = tk.Frame(
            self.notice_wrap, bg=TONES["warn"]["bg"],
            highlightbackground="#f5cba7", highlightthickness=1, padx=10, pady=6,
        )
        notice_box.pack(fill="x")
        self.notice_lbl = tk.Label(
            notice_box,
            text="▲ 접수함에 연결되지 않아 이 PC의 기록만 보여 드려요.",
            bg=TONES["warn"]["bg"], fg=TONES["warn"]["fg"], font=("맑은 고딕", 8), anchor="w",
        )
        self.notice_lbl.pack(fill="x")

        # 3) «내 건만 보기» 필터 칸 (입력값은 저장하지 않음)
        flt_wrap = tk.Frame(main, bg=BG, padx=10)
        flt_wrap.pack(fill="x", pady=(0, 8))
        flt_row = tk.Frame(flt_wrap, bg=SURFACE, highlightbackground=CARD_LINE, highlightthickness=1, padx=10, pady=6)
        flt_row.pack(fill="x")

        tk.Label(flt_row, text="내 건만 보기", bg=SURFACE, fg=SUB, font=("맑은 고딕", 9, "bold")).pack(side="left", padx=(0, 8))

        self.filter_var = tk.StringVar()
        self.filter_entry = tk.Entry(
            flt_row,
            textvariable=self.filter_var,
            bg="#f8fafc", fg=PLACEHOLDER, insertbackground=INK,
            relief="flat", highlightthickness=1, highlightbackground=CARD_LINE, highlightcolor=TONES["progress"]["bar"],
            font=("맑은 고딕", 9),
        )
        self.filter_entry.insert(0, "이름 일부 입력 (전체 보기)")
        self.filter_entry.pack(side="left", fill="x", expand=True, ipady=2)
        self.filter_entry.bind("<Button-1>", self._on_entry_click)
        self.filter_entry.bind("<FocusIn>", self._on_entry_focus_in)
        self.filter_entry.bind("<FocusOut>", self._on_entry_focus_out)
        self.filter_var.trace_add("write", lambda *_: self._on_filter_change())

        self.clear_btn = tk.Label(flt_row, text="전체", bg=SURFACE, fg=MUTED, font=("맑은 고딕", 8), padx=6, cursor="hand2")
        self.clear_btn.pack(side="left", padx=(6, 0))
        self.clear_btn.bind("<Button-1>", lambda e: self._clear_filter())
        self.clear_btn.bind("<Enter>", lambda e: self.clear_btn.configure(bg=HOVER, fg=INK))
        self.clear_btn.bind("<Leave>", lambda e: self.clear_btn.configure(bg=SURFACE, fg=MUTED))

        self.count_lbl = tk.Label(flt_row, text="", bg=SURFACE, fg=MUTED, font=("맑은 고딕", 8))
        self.count_lbl.pack(side="right", padx=(4, 0))

        # 4) 건별 카드 스크롤 목록
        list_wrap = tk.Frame(main, bg=BG, padx=10)
        list_wrap.pack(fill="both", expand=True)

        self.canvas = tk.Canvas(list_wrap, bg=BG, highlightthickness=0, bd=0)
        self.scrollbar = tk.Scrollbar(list_wrap, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)

        self.cards_frame = tk.Frame(self.canvas, bg=BG)
        self.cards_win = self.canvas.create_window((0, 0), window=self.cards_frame, anchor="nw")

        self.cards_frame.bind("<Configure>", self._on_cards_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<Button-3>", self._popup_menu)
        self.cards_frame.bind("<Button-3>", self._popup_menu)
        self.root.bind_all("<MouseWheel>", self._on_mousewheel)

        # 5) 하단 안내 문구 + 오른쪽 아래 크기 조절 모서리
        footer = tk.Frame(main, bg=BG, padx=10)
        footer.pack(fill="x", pady=(6, 4))
        foot_lbl = tk.Label(
            footer,
            text="이 화면은 보기만 합니다. 결제는 승인 뒤 결제 담당 선생님이 진행해요.",
            bg=BG, fg=MUTED, font=("맑은 고딕", 8), anchor="w", justify="left",
        )
        foot_lbl.pack(side="left", fill="x", expand=True)
        foot_lbl.bind("<Button-3>", self._popup_menu)
        footer.bind("<Button-3>", self._popup_menu)

        corner = tk.Label(
            outer, text="◢", bg=BG, fg="#9ca3af", font=("맑은 고딕", 7), cursor="size_nw_se", padx=1, pady=0
        )
        corner.place(relx=1.0, rely=1.0, x=-2, y=-1, anchor="se")
        self._bind_resize(corner, "corner")

    def _build_menu(self):
        self.menu = tk.Menu(self.root, tearoff=0, font=("맑은 고딕", 9))
        self.menu.add_command(label="지금 새로 읽기", command=self.refresh_now)
        self.menu.add_checkbutton(
            label="항상 위",
            variable=self.topmost_var,
            command=self._toggle_topmost,
        )
        self.menu.add_separator()
        self.menu.add_command(label="닫기", command=self.close)

    def _popup_menu(self, event):
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    def _toggle_topmost(self):
        on = bool(self.topmost_var.get())
        self.root.attributes("-topmost", on)
        self.state["topmost"] = on
        if self.persist_state:
            save_state(self.state)

    # ── 스크롤 · 카드 폭 맞춤 ────────────────────────────────────────
    def _on_cards_configure(self, _event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event):
        self.canvas.itemconfigure(self.cards_win, width=event.width)
        wrap = max(240, event.width - 34)
        for card in self.cards_frame.winfo_children():
            desc = getattr(card, "_desc_lbl", None)
            if desc is not None:
                desc.configure(wraplength=wrap)

    def _on_mousewheel(self, event):
        if self.destroyed or not event.delta:
            return
        self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    # ── 필터 입력 칸 동작 ────────────────────────────────────────────
    def _on_entry_click(self, _event):
        self.filter_entry.focus_force()

    def _on_entry_focus_in(self, _event):
        if self._filter_placeholder:
            self._filter_placeholder = False
            self.filter_entry.delete(0, "end")
            self.filter_entry.configure(fg=INK)

    def _on_entry_focus_out(self, _event):
        if not self.filter_var.get().strip():
            self._filter_placeholder = True
            self.filter_entry.delete(0, "end")
            self.filter_entry.insert(0, "이름 일부 입력 (전체 보기)")
            self.filter_entry.configure(fg=PLACEHOLDER)

    def _clear_filter(self):
        self._filter_placeholder = True
        self.filter_entry.delete(0, "end")
        self.filter_entry.insert(0, "이름 일부 입력 (전체 보기)")
        self.filter_entry.configure(fg=PLACEHOLDER)
        self.root.focus_set()
        self._render_cards()

    def _active_query(self):
        if self._filter_placeholder:
            return ""
        return self.filter_var.get().strip()

    def _on_filter_change(self):
        if self._filter_placeholder:
            return
        self._render_cards()

    # ── 끌어서 이동 · 가장자리 크기 조절 ─────────────────────────────
    def _bind_drag(self, w):
        w.bind("<ButtonPress-1>", self._drag_start)
        w.bind("<B1-Motion>", self._drag_move)
        w.bind("<ButtonRelease-1>", self._drag_end)

    def _drag_start(self, e):
        self._drag_origin = (e.x_root, e.y_root, self.root.winfo_x(), self.root.winfo_y(), self.root.winfo_width(), self.root.winfo_height())

    def _drag_move(self, e):
        if not self._drag_origin:
            return
        sx, sy, wx, wy, w, h = self._drag_origin
        self._apply_geometry(w, h, wx + (e.x_root - sx), wy + (e.y_root - sy))

    def _drag_end(self, _e):
        if not self._drag_origin:
            return
        self._drag_origin = None
        self.root.update_idletasks()
        w, h = self.root.winfo_width(), self.root.winfo_height()
        x, y = keep_on_monitor(self.root.winfo_x(), self.root.winfo_y(), w, h)
        self._apply_geometry(w, h, x, y)
        self._remember_bounds(x, y, w, h)

    def _bind_resize(self, w, side):
        w.bind("<ButtonPress-1>", lambda e: self._resize_start(e, side))
        w.bind("<B1-Motion>", lambda e: self._resize_move(e, side))
        w.bind("<ButtonRelease-1>", self._resize_end)
        w.bind("<Button-3>", self._popup_menu)

    def _resize_start(self, e, side):
        self._resize_origin = (
            side, e.x_root, e.y_root,
            self.root.winfo_x(), self.root.winfo_y(),
            self.root.winfo_width(), self.root.winfo_height(),
        )

    def _resize_move(self, e, side):
        if not self._resize_origin:
            return
        side, sx, sy, x0, y0, w0, h0 = self._resize_origin
        dx, dy = e.x_root - sx, e.y_root - sy
        nx, ny, nw, nh = x0, y0, w0, h0
        if side == "right":
            nw = max(self.min_w, w0 + dx)
        elif side == "left":
            nw = max(self.min_w, w0 - dx)
            nx = x0 + (w0 - nw)
        elif side == "bottom":
            nh = max(self.min_h, h0 + dy)
        elif side == "corner":
            nw = max(self.min_w, w0 + dx)
            nh = max(self.min_h, h0 + dy)
        self._apply_geometry(nw, nh, nx, ny)

    def _resize_end(self, _e):
        if not self._resize_origin:
            return
        self._resize_origin = None
        self.root.update_idletasks()
        w, h = self.root.winfo_width(), self.root.winfo_height()
        x, y = keep_on_monitor(self.root.winfo_x(), self.root.winfo_y(), w, h)
        self._apply_geometry(w, h, x, y)
        self._remember_bounds(x, y, w, h)

    def _remember_bounds(self, x, y, w, h):
        self.state.update(x=int(x), y=int(y), w=int(w), h=int(h), topmost=bool(self.topmost_var.get()))
        if self.persist_state:
            save_state(self.state)

    # ── 데이터 새로 읽기 (백그라운드 스레드) ─────────────────────────
    def refresh_now(self):
        if self.destroyed or self.loading:
            return
        if self.demo:
            self._apply_result(fetch_demo_data())
            return
        self.loading = True
        self.stamp_lbl.configure(text="읽는 중…", fg=TONES["progress"]["fg"])

        def worker():
            try:
                data = fetch_live_data()
            except Exception as e:
                log_event(f"새로 읽기 오류: {type(e).__name__}")
                data = None
            if not self.destroyed:
                self.root.after(0, lambda d=data: self._finish_refresh(d))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_refresh(self, data):
        if self.destroyed:
            return
        self.loading = False
        if data is None:
            self.stamp_lbl.configure(text="읽기 실패", fg=TONES["warn"]["fg"])
            return
        self._apply_result(data)

    def _schedule_refresh(self):
        if self.destroyed:
            return
        self.refresh_now()
        self.root.after(REFRESH_MS, self._schedule_refresh)

    def _apply_result(self, data):
        self.items = data["items"]
        self.summary = data["summary"]
        self.sheet_ok = data["sheet_ok"]
        self.stamp_lbl.configure(text=f"{data['at']} 확인", fg=MUTED)
        self.summary_lbl.configure(
            text=(
                f"오늘 접수 {self.summary['today']}건 · "
                f"결제 완료 {self.summary['paid']}건 · "
                f"확인이 필요한 건 {self.summary['check']}건"
            )
        )
        if not self.sheet_ok:
            if not self.notice_wrap.winfo_ismapped():
                self.notice_wrap.pack(fill="x", pady=(0, 6), before=self.filter_entry.master.master)
        else:
            if self.notice_wrap.winfo_ismapped():
                self.notice_wrap.pack_forget()
        self._render_cards()

    # ── 카드 그리기 ──────────────────────────────────────────────────
    def _filtered_items(self):
        q = self._active_query()
        if not q:
            return self.items
        ql = q.lower()
        return [
            it for it in self.items
            if it["raw_name"]
            and (ql in it["raw_name"].lower() or ql in it["display_name"].lower())
        ]

    def _render_cards(self):
        for w in self.cards_frame.winfo_children():
            w.destroy()

        shown = self._filtered_items()
        q = self._active_query()
        self.count_lbl.configure(text=f"{len(shown)}건" if q else f"전체 {len(shown)}건")

        if not shown:
            empty = tk.Frame(
                self.cards_frame, bg=SURFACE,
                highlightbackground=CARD_LINE, highlightthickness=1, padx=16, pady=24,
            )
            empty.pack(fill="x", pady=(4, 6))
            if q and not self.sheet_ok:
                msg = "접수함에 연결되지 않아 이름으로 찾을 수 없어요.\n«전체» 를 눌러 이 PC의 기록을 확인해 주세요."
            elif q:
                msg = "입력하신 이름이 들어간 접수 건이 없어요."
            else:
                msg = "아직 기록된 접수 건이 없어요."
            tk.Label(empty, text=msg, bg=SURFACE, fg=MUTED, font=("맑은 고딕", 9), justify="center").pack()
            self.canvas.yview_moveto(0)
            return

        wrap_w = max(260, self.canvas.winfo_width() - 34)
        for it in shown:
            self._build_card(it, wrap_w)
        self.canvas.yview_moveto(0)

    def _build_card(self, it, wrap_w):
        tone = TONES.get(it["tone"], TONES["progress"])
        card = tk.Frame(
            self.cards_frame,
            bg=SURFACE,
            highlightbackground=CARD_LINE,
            highlightthickness=1,
            padx=12,
            pady=10,
        )
        card.pack(fill="x", pady=(0, 8))

        # 1줄: 접수번호 · 쇼핑몰 (왼쪽) / 금액 (오른쪽)
        top = tk.Frame(card, bg=SURFACE)
        top.pack(fill="x")

        tk.Label(top, text=it["no"], bg=SURFACE, fg=INK, font=("맑은 고딕", 10, "bold")).pack(side="left")
        tk.Label(
            top, text=it["mall"], bg=MALL_BG, fg=MALL_FG, font=("맑은 고딕", 8), padx=6, pady=1,
        ).pack(side="left", padx=(6, 0))
        tk.Label(top, text=it["amount_text"], bg=SURFACE, fg=INK, font=("맑은 고딕", 10, "bold")).pack(side="right")

        # 2줄: 가린 이름 (왼쪽) / 상태 배지 (오른쪽, 색 + 기호 + 글자 함께 표기)
        mid = tk.Frame(card, bg=SURFACE)
        mid.pack(fill="x", pady=(6, 4))
        badge_text = f"{tone['mark']} {tone['tag']} · {it['badge']}"
        tk.Label(
            mid, text=badge_text, bg=tone["bg"], fg=tone["fg"],
            font=("맑은 고딕", 8, "bold"), padx=7, pady=2,
        ).pack(side="right")
        tk.Label(
            mid, text=it["display_name"], bg=SURFACE, fg=SUB,
            font=("맑은 고딕", 9), anchor="w",
        ).pack(side="left", fill="x", expand=True, padx=(0, 6))

        # 3줄: 5칸 진행 막대
        bar = StepBar(card, it["step"], it["tone"], bg=SURFACE)
        bar.pack(fill="x", pady=(2, 4))

        # 4줄: 초보 선생님용 쉬운 한 줄 설명
        desc = tk.Label(
            card, text=it["desc"], bg=SURFACE, fg=SUB,
            font=("맑은 고딕", 9), anchor="w", justify="left", wraplength=wrap_w,
        )
        desc.pack(fill="x", pady=(2, 0))
        card._desc_lbl = desc

        for w in (card, top, mid, bar, desc, *top.winfo_children(), *mid.winfo_children()):
            w.bind("<Button-3>", self._popup_menu)

    def close(self):
        if self.destroyed:
            return
        self.destroyed = True
        try:
            self.root.update_idletasks()
            self._remember_bounds(
                self.root.winfo_x(), self.root.winfo_y(),
                self.root.winfo_width(), self.root.winfo_height(),
            )
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self):
        self.root.mainloop()


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    demo = "--시험" in argv
    app = OrderBoardApp(demo=demo)
    app.run()


if __name__ == "__main__":
    import order_errors
    order_errors.run("기타", main)
