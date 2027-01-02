# -*- coding: utf-8 -*-
"""«진행» 승인 안전장치 — 결제는 하지 않고, 승인 메시지가 유효한지만 판정한다.

쿨메신저 한 줄이 곧 돈이 나가는 승인이므로 아래를 모두 통과해야 ok:
  ① 보낸 사람 == 결제 담당자 1명  ② 형식 «진행 <접수번호> <확인코드> <금액>»  ③ 대기 중이고 안 쓴 건
  ④ 만료 전  ⑤ 코드 일치  ⑥ 금액 되묻기 일치  ⑦ 건당·하루 합계·하루 건수 한도
상태 파일에는 접수번호·코드·금액·시각만 둔다 (이름·전화·품의명 없음. 승인한 담당자는 해시로만).
결제를 시작한 건은 끝났다고 확인되거나 사람이 «결제 안 됨» 을 확인할 때까지 다시 승인·결제하지 않는다 (pay_state).
  .\\.venv\\Scripts\\python.exe -X utf8 order_guard.py --selftest
"""
import hashlib
import hmac
import json
import msvcrt
import re
import secrets
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timedelta

from pathlib import Path
import os
CONFIG_DIR = Path(os.environ.get("NEIS_CONFIG_DIR") or (Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "neis-automation"))

DEFAULTS = {"approver": "", "approver2": "", "approver_away": False, "daily_time": "16:00", "unanswered_minutes": 20, "max_amount_per_order": 500000, "max_amount_per_day": 1000000,
            "max_orders_per_day": 5, "code_ttl_minutes": 30, "require_amount_retype": True, "paused": False,
            "pay_mode": "manual", "allow_real_pay": False, "auto_pay": False,
            "requester_mode": "org"}                       # "org" = 접수자 이름은 쿨메신저 조직도에 있는 사람만 (order_teacher.py)
MAX_WRONG = 3
LOCK_TIMEOUT = 5


def practice_state_path():
    return CONFIG_DIR / "연습" / "상태.json"


def is_practice(no):
    """연습 접수인가. 연습 접수는 어느 쇼핑몰에서도 실제로 결제하지 않는다 (기록이 깨졌으면 예외로 멈춘다)."""
    state = practice_state_path()
    return state.exists() and json.loads(state.read_text(encoding="utf-8")).get("no") == no


def _paths():
    d = CONFIG_DIR
    return d / "order_guard.json", d / "order_guard_state.json"


def active_approver(c=None):
    """지금 승인·서류를 받을 결제 담당자 이름. «자리 비움» 이 켜져 있고 제2 담당자가 있으면 제2 담당자."""
    c = c or _cfg()
    if c.get("approver_away") and (c.get("approver2") or "").strip():
        return c["approver2"].strip()
    return (c.get("approver") or "").strip()


def save_cfg(c):
    with _state_lock():
        _write_json(_paths()[0], c)


@contextmanager
def _state_lock():
    p = _paths()[1].with_suffix(".lock")
    p.parent.mkdir(parents=True, exist_ok=True)
    # 잠금 파일은 남겨 두고, 프로세스가 끝나면 운영체제가 잠금을 풉니다.
    with p.open("a+b") as f:
        end = time.monotonic() + LOCK_TIMEOUT
        while True:
            f.seek(0)
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError as exc:
                if time.monotonic() >= end:
                    raise TimeoutError("승인 기록이 사용 중입니다. 잠시 뒤 다시 시도해 주세요.") from exc
                time.sleep(0.05)
        yield


def _write_json(p, data):
    with tempfile.NamedTemporaryFile(dir=p.parent, delete=False) as f:
        temp = Path(f.name)
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        temp.replace(p)
    finally:
        temp.unlink(missing_ok=True)


def _cfg():
    c = dict(DEFAULTS)
    p = _paths()[0]
    if p.exists():
        c.update(json.loads(p.read_text(encoding="utf-8")))
    return c


def _who(name):
    return hashlib.sha256(re.sub(r"\s", "", name or "").encode("utf-8")).hexdigest()[:16]


def auto_pay_blocker(c=None, has_password=False):
    """«진행» 답장만으로 결제를 시작해도 되는지. 안 되면 이유를, 되면 None 을 돌려준다.
    자동 결제는 실결제 허용 + 자동 결제 스위치 + 자동 입력 방식 + 저장된 비밀번호 + 일시정지 아님이 모두 맞아야 한다."""
    c = c or _cfg()
    if c["paused"]:
        return "일시정지 상태입니다"
    if not c["allow_real_pay"]:
        return "«실결제 허용» 이 꺼져 있습니다"
    if not c["auto_pay"]:
        return "«자동 결제» 가 꺼져 있습니다"
    if c["pay_mode"] != "web":
        return "결제 방식이 «자동 입력» 이 아닙니다"
    if not has_password:
        return "저장된 결제 비밀번호가 없습니다"
    return None


def _load(now=None):
    p = _paths()[1]
    s = {"pending": {}, "approved": [], "done_malls": {}, "pay": {}}
    if p.exists():
        s.update(json.loads(p.read_text(encoding="utf-8")))
    now = now or datetime.now()
    cut = (now - timedelta(days=7)).isoformat()
    s["pending"] = {k: v for k, v in s["pending"].items() if v["created_iso"] >= cut}
    s["approved"] = [a for a in s["approved"] if (a.get("consumed_iso") or a["time_iso"]) >= cut]
    done_cut = (now - timedelta(days=90)).isoformat()
    done = {k: {m: t for m, t in v.items() if t >= done_cut} for k, v in s["done_malls"].items()}
    s["done_malls"] = {k: v for k, v in done.items() if v}
    pay = {k: {m: x for m, x in v.items() if x["at"] >= done_cut} for k, v in s["pay"].items()}
    s["pay"] = {k: v for k, v in pay.items() if v}
    return s


PAY_WHY = {
    "paid": "이미 결제가 끝난 건입니다. 다시 결제하지 마세요 (취소하고 다시 사는 건이면 쇼핑몰에서 직접 결제해 주세요)",
    "started": "결제를 시작했는데 끝났는지 확인되지 않은 건입니다. 쇼핑몰 주문내역을 먼저 확인해 주세요. 결제되지 않았다면 위젯의 승인 요청 창에서 다시 요청하세요 (한 번 더 여쭤봅니다)",
    "handoff": "직접 결제하도록 주문서를 넘긴 건입니다. 쇼핑몰 주문내역을 먼저 확인해 주세요. 결제되지 않았다면 위젯의 결제 단추나 승인 요청 창에서 다시 하세요 (한 번 더 여쭤봅니다)",
}


def _ledger_paid(no, mall):
    """카드 사용 기록(장부)에 결제가 끝났다고 적힌 건인가."""
    try:
        for ln in (CONFIG_DIR / "order_ledger.jsonl").read_text(encoding="utf-8").splitlines():
            if f'"{no}"' in ln:
                pay = json.loads(ln).get("pay") or {}
                return (pay.get({"11st": "11번가", "auction": "옥션"}.get(mall, mall)) or {}).get("stage") in ("결제완료", "서류발송")
    except (OSError, ValueError, AttributeError):
        pass
    return False


def _pay_state(s, no, mall):
    if mall in s["done_malls"].get(no, {}) or _ledger_paid(no, mall):
        return "paid"
    return s["pay"].get(no, {}).get(mall, {}).get("state")


def pay_state(no, mall):
    """이 접수·쇼핑몰의 결제 상태: None(시작 안 함) · "started"(시작했는데 결과 모름) · "handoff"(직접 결제로 넘김) · "paid"(끝남)"""
    with _state_lock():
        return _pay_state(_load(), no, mall)


def set_pay_state(no, mall, state):
    with _state_lock():
        s = _load()
        s["pay"].setdefault(no, {})[mall] = {"state": state, "at": datetime.now().isoformat()}
        _save(s)


def clear_unpaid(no, mall):
    """사람이 쇼핑몰 주문내역에서 «결제 안 됨» 을 확인한 건을 다시 진행할 수 있게 한다. 결제가 끝난 건은 풀지 않는다.
    돈이 나가지 않았으니 그때 쓴 승인은 하루 한도에서도 뺀다."""
    with _state_lock():
        s = _load()
        if _pay_state(s, no, mall) not in ("started", "handoff"):
            return False
        del s["pay"][no][mall]
        a = _last_approval(s, no, mall)
        if a and a.get("consumed"):
            a["unpaid"] = True
        _save(s)
        return True


def drop_for_reject(no):
    """반려하기 전에 결제 상태 확인과 승인 정리를 한 번에 한다. 결제를 시작했거나 끝난 쇼핑몰이 있으면 그 상태를 돌려주고 아무것도 바꾸지 않는다."""
    with _state_lock():
        s = _load()
        busy = {m: st for m in ("11st", "auction") if (st := _pay_state(s, no, m))}
        if not busy:
            s["pending"].pop(no, None)
            _drop_unused(s, no)
            _save(s)
        return busy


def _save(s):
    _write_json(_paths()[1], s)


def _last_approval(s, no, mall):
    return next((x for x in reversed(s["approved"]) if x["no"] == no and x.get("mall", "11st") == mall), None)


def _today(s, now, ttl_minutes):
    """오늘 한도에 넣을 승인: 오늘 결제에 쓴 것 + 오늘 승인돼 아직 쓸 수 있는 것. 못 쓰고 만료된 승인과 «결제 안 됨» 을 확인한 승인은 세지 않는다."""
    day, ttl = now.date().isoformat(), timedelta(minutes=ttl_minutes)
    t = [a for a in s["approved"] if not a.get("unpaid")
         and ((a.get("consumed_iso") or a["time_iso"])[:10] == day if a.get("consumed")
             else a["time_iso"][:10] == day and now - datetime.fromisoformat(a["time_iso"]) <= ttl)]
    return len(t), sum(a["amount"] for a in t)


def _limit_error(c, amount, n, total):
    if amount <= 0:
        return "금액이 올바르지 않습니다"
    if amount > c["max_amount_per_order"]:
        return f"건당 한도({c['max_amount_per_order']:,}원)를 넘습니다"
    if n + 1 > c["max_orders_per_day"]:
        return f"하루 건수 한도({c['max_orders_per_day']}건)를 넘습니다"
    if total + amount > c["max_amount_per_day"]:
        return f"하루 합계 한도({c['max_amount_per_day']:,}원)를 넘습니다"
    return None


def new_request(no, amount, mall="11st", now=None):
    with _state_lock():
        return _new_request(no, int(amount), mall, now or datetime.now())


def _new_request(no, amount, mall, now):
    c, s = _cfg(), _load(now)
    if mall not in ("11st", "auction"):
        return {"error": "11번가 또는 옥션을 골라 주세요"}
    if c["paused"]:
        return {"error": "결제 승인이 일시정지 상태입니다"}
    st = _pay_state(s, no, mall)
    if st:
        return {"error": PAY_WHY[st]}
    p = s["pending"].get(no)
    if p and not p["used"] and now.isoformat() <= p["expires_iso"] and p.get("mall", "11st") != mall:
        return {"error": "같은 접수의 다른 쇼핑몰 승인을 기다리는 중입니다"}
    limits = s.copy()  # 새 승인이 나기 전까지 기존 승인은 남긴다.
    _drop_unused(limits, no, mall)
    e = _limit_error(c, amount, *_today(limits, now, c["code_ttl_minutes"]))
    if e:
        return {"error": e}
    code = f"{secrets.randbelow(10000):04d}"
    exp = now + timedelta(minutes=c["code_ttl_minutes"])
    s["pending"][no] = {"code": code, "amount": amount, "mall": mall, "created_iso": now.isoformat(),
                        "expires_iso": exp.isoformat(), "used": False, "wrong": 0}
    _save(s)
    return {"code": code, "expires_iso": exp.isoformat()}


_RE = re.compile(r"^\W*진행\s+(\d{6}-\d{3})\s+(\d{4})(?:\s+([\d,]+)\s*원?)?\s*$")


def parse_approval(text, cfg=None):
    m = _RE.match((text or "").strip())
    if not m:
        return None
    if m.group(3) is None:
        if (cfg if cfg is not None else _cfg())["require_amount_retype"]:
            return None
        return {"no": m.group(1), "code": m.group(2), "amount": None}
    return {"no": m.group(1), "code": m.group(2), "amount": int(m.group(3).replace(",", ""))}


def verify_approval(sender, text, now=None, sent=None):
    """sent = 답장 쪽지를 받은 시각. 주면 만료는 그 시각으로 본다 (제때 온 답장을 늦게 확인해도 인정)."""
    with _state_lock():
        return _verify_approval(sender, text, now or datetime.now(), sent)


def _verify_approval(sender, text, now, sent=None):
    c, s = _cfg(), _load(now)
    no = None

    def no_(reason):
        return {"ok": False, "no": no, "amount": None, "reason": reason}
    if c["paused"]:
        return no_("결제 승인이 일시정지 상태입니다")
    if not active_approver(c):
        return no_("결제 담당자가 설정되지 않았습니다")
    if re.sub(r"\s", "", sender or "") != re.sub(r"\s", "", active_approver(c)):
        return no_("승인 권한자가 아닙니다")
    a = parse_approval(text, c)
    if not a:
        return no_("형식이 «진행 접수번호 확인코드 금액» 이 아닙니다")
    no = a["no"]
    p = s["pending"].get(no)
    if not p or p["used"]:
        return no_("승인 대기 중인 건이 아니거나 이미 처리된 건입니다")
    if sent and sent < datetime.fromisoformat(p["created_iso"]) - timedelta(minutes=1):   # 쿨메신저와 이 PC 의 시계 차이 1분은 봐준다
        return no_("이번 승인 요청보다 먼저 온 답장입니다 (새 요청에 다시 답장해야 합니다)")
    st = _pay_state(s, no, p.get("mall", "11st"))
    if st:
        return no_(PAY_WHY[st])
    if min(sent or now, now).isoformat() > p["expires_iso"]:
        return no_("확인코드가 만료되었습니다 (새로 요청해야 합니다)")
    if not hmac.compare_digest(a["code"], p["code"]) or (a["amount"] is not None and a["amount"] != p["amount"]):   # 금액 되묻기를 끈 설정이면 금액 없는 답장도 인정
        p["wrong"] += 1
        msg = "확인코드 또는 금액이 맞지 않습니다"
        if p["wrong"] >= MAX_WRONG:
            del s["pending"][no]
            msg += " — 3회 틀려 이 건의 승인이 무효가 되었습니다"
        _save(s)
        return no_(msg)
    _drop_unused(s, no, p.get("mall", "11st"))
    e = _limit_error(c, p["amount"], *_today(s, now, c["code_ttl_minutes"]))
    if e:
        return no_(e)
    p["used"] = True
    s["approved"].append({"no": no, "amount": p["amount"], "mall": p.get("mall", "11st"),
                          "time_iso": now.isoformat(), "consumed": False, "by": _who(active_approver(c))})
    _save(s)
    return {"ok": True, "no": no, "amount": p["amount"], "reason": "", "mall": p.get("mall", "11st"), "at": now.isoformat()}


def _valid_approvals(s, c, now, mall):
    ttl = timedelta(minutes=c["code_ttl_minutes"])
    who = {_who(c.get(k)) for k in ("approver", "approver2") if (c.get(k) or "").strip()}      # 담당자를 지우거나 바꾸면 그 분의 안 쓴 승인은 쓰지 않는다
    return (a for a in reversed(s["approved"]) if not a.get("consumed") and who and a.get("by", next(iter(who))) in who
            and (mall is None or a.get("mall", "11st") == mall)
            and timedelta(0) <= now - datetime.fromisoformat(a["time_iso"]) <= ttl)


def latest_approval(now=None, *, mall=None):
    """아직 쓰지 않은 승인 중 유효한 가장 최근 승인을 돌려줍니다. 직접 결제로 넘긴 건은 다른 승인이 없을 때만 돌려줍니다."""
    with _state_lock():
        now = now or datetime.now()
        s = _load(now)
        found = [(_pay_state(s, a["no"], a.get("mall", "11st")), a) for a in _valid_approvals(s, _cfg(), now, mall)]
        found = [x for x in found if x[0] != "paid"]
        a = next((a for st, a in found if st is None), found[0][1] if found else None)
        return a and {"no": a["no"], "amount": a["amount"], "mall": a.get("mall", "11st")}


def limit_ok(amount, *, _snapshot=None):
    """오늘 실제로 사용 처리한 승인과 이번 금액이 한도 안인지 확인합니다."""
    if _snapshot is None:
        with _state_lock():
            now = datetime.now()
            return limit_ok(amount, _snapshot=(_load(now), _cfg(), now))
    s, c, now = _snapshot
    today = now.date().isoformat()
    used = [a for a in s["approved"] if a.get("consumed") and not a.get("unpaid")
            and (a.get("consumed_iso") or a["time_iso"])[:10] == today]
    return _limit_error(c, int(amount), len(used), sum(a["amount"] for a in used)) is None


def _matching_approval(no, amount, mall, s, c, now, handoff_ok=False):
    if c["paused"] or not limit_ok(amount, _snapshot=(s, c, now)):
        return None
    a = next((a for a in _valid_approvals(s, c, now, mall)
              if a["no"] == no and a["amount"] == int(amount)), None)
    if a and _pay_state(s, no, a.get("mall", "11st")) not in ((None, "handoff") if handoff_ok else (None,)):
        return None
    return a


def peek_approval(no, amount, mall):
    """승인이 있는지만 본다. 직접 결제로 넘긴 건도 주문서는 다시 열 수 있다 (결제 단계에서는 막힌다)."""
    with _state_lock():
        now = datetime.now()
        return _matching_approval(no, amount, mall, _load(now), _cfg(), now, handoff_ok=True) is not None


def consume_approval(no, amount, mall=None, *, now=None, require_real_pay=False):
    """결제 직전에 최신 설정과 승인을 확인하고 한 번만 사용 처리합니다."""
    with _state_lock():
        now = now or datetime.now()
        s, c = _load(now), _cfg()
        if require_real_pay and not c["allow_real_pay"]:
            return False
        a = _matching_approval(no, amount, mall, s, c, now)
        if a is None:
            return False
        a["consumed"] = True
        a["consumed_iso"] = now.isoformat()
        if require_real_pay:                       # [결제하기] 를 누르기 직전: 끝났다고 확인될 때까지 «결과 모름»
            s["pay"].setdefault(no, {})[a.get("mall", "11st")] = {"state": "started", "at": now.isoformat()}
        _save(s)
        return True


def settle(no, mall):
    """사람이 직접 결제해 서류까지 보낸 건: 남은 승인을 «사용» 으로 적는다 (하루 한도에 남고, 같은 승인으로 다시 결제되지 않는다)."""
    with _state_lock():
        s = _load()
        a = _last_approval(s, no, mall)
        if a and a.pop("unpaid", None):          # «결제 안 됨» 으로 풀었다가 그 승인으로 직접 결제한 건이다 — 한도에 다시 넣는다
            _save(s)
            return True
        if a is None or a.get("consumed"):       # 최근 승인이 이미 쓰였으면 그 결제는 적혀 있다. 그 전의 안 쓴 승인은 건드리지 않는다
            return False
        a["consumed"], a["consumed_iso"] = True, a["time_iso"]
        _save(s)
        return True


def approved_mall(no):
    """«진행» 으로 승인된 접수번호의 쇼핑몰 (승인 기록에 없으면 None)"""
    with _state_lock():
        return next((x.get("mall", "11st") for x in reversed(_load()["approved"]) if x["no"] == no), None)


def _drop_unused(s, no, mall=None):
    s["approved"] = [a for a in s["approved"] if a.get("consumed") or a["no"] != no
                     or (mall is not None and a.get("mall", "11st") != mall)]


def drop_approvals(no):
    with _state_lock():
        s = _load()
        _drop_unused(s, no)
        _save(s)


def revoke(no):
    with _state_lock():
        s = _load()
        s["pending"].pop(no, None)
        _save(s)


def late_requests(minutes=None, now=None):
    """승인 요청을 보낸 지 N분이 지나도록 «진행» 답장이 없고 아직 만료 전인 접수번호 목록 (이미 알린 건은 뺀다)."""
    now = now or datetime.now()
    m = int(minutes if minutes is not None else _cfg().get("unanswered_minutes", 20))
    with _state_lock():
        s = _load(now)
    cut = (now - timedelta(minutes=m)).isoformat()
    return [no for no, p in s["pending"].items()
            if not p["used"] and not p.get("late") and p["created_iso"] <= cut and now.isoformat() <= p["expires_iso"]]


def mark_late(no):
    with _state_lock():
        s = _load()
        if no in s["pending"]:
            s["pending"][no]["late"] = True
            _save(s)


def mark_mall_done(no, mall):
    with _state_lock():
        now = datetime.now()
        s = _load(now)
        s["done_malls"].setdefault(no, {}).setdefault(mall, now.isoformat())
        s["pay"].get(no, {}).pop(mall, None)
        _save(s)


def mall_done_set(no):
    with _state_lock():
        return set(_load()["done_malls"].get(no, {}))


def status(now=None):
    with _state_lock():
        now = now or datetime.now()
        s, c = _load(now), _cfg()
        n, total = _today(s, now, c["code_ttl_minutes"])
        unused = sum(1 for _ in _valid_approvals(s, c, now, None))
    return {"오늘_승인건수": n, "오늘_승인합계": total, "미사용_유효승인건수": unused}


def _selftest():
    global CONFIG_DIR
    with tempfile.TemporaryDirectory() as d:
        old_dir = CONFIG_DIR
        CONFIG_DIR = Path(d)
        try:
            return _run_selftest()
        finally:
            CONFIG_DIR = old_dir


def _run_selftest():
    import subprocess

    cfgp, stp = _paths()
    res = []

    def reset(**kw):
        cfg = {"approver": "담당자A", **kw}
        cfgp.write_text(json.dumps(cfg), encoding="utf-8")
        if stp.exists():
            stp.unlink()

    def chk(name, cond):
        res.append(cond)
        print(("통과 " if cond else "실패 ") + name)

    def ask(no, amt, **kw):
        return new_request(no, amt, **kw)
    reset()
    r = ask("261218-001", 100000)
    ok = verify_approval("담당자A", f"진행 261218-001 {r['code']} 100,000원")
    chk("정상 승인", ok["ok"] and ok["amount"] == 100000)
    chk("재사용 거절", not verify_approval("담당자A", f"진행 261218-001 {r['code']} 100000")["ok"])
    r = ask("261218-002", 1000)
    chk("다른 사람", not verify_approval("누군가", f"진행 261218-002 {r['code']} 1000")["ok"])
    bad = "0000" if r["code"] != "0000" else "1111"
    chk("코드 틀림", not verify_approval("담당자A", f"진행 261218-002 {bad} 1000")["ok"])
    chk("금액 틀림", not verify_approval("담당자A", f"진행 261218-002 {r['code']} 1001")["ok"])
    chk("금액 없음", not verify_approval("담당자A", f"진행 261218-002 {r['code']}")["ok"])
    chk("다른 문장 섞임", not verify_approval("담당자A", f"진행 261218-002 {r['code']} 1000 빨리요")["ok"])
    verify_approval("담당자A", f"진행 261218-002 {bad} 1000")  # 세 번째 틀림
    chk("3회 틀려 무효", not verify_approval("담당자A", f"진행 261218-002 {r['code']} 1000")["ok"]
        and "261218-002" not in _load()["pending"])
    reset()
    r = ask("261218-003", 1000, now=datetime.now() - timedelta(hours=1))
    chk("만료", not verify_approval("담당자A", f"진행 261218-003 {r['code']} 1000")["ok"])
    reset()
    old = datetime.now() - timedelta(minutes=40)
    r = ask("261218-060", 1000, now=old)
    chk("제때 온 답장은 늦게 확인해도 인정", verify_approval("담당자A", f"진행 261218-060 {r['code']} 1000", sent=old + timedelta(minutes=5))["ok"])
    r = ask("261218-061", 1000, now=old)
    chk("만료 뒤 온 답장은 거절", not verify_approval("담당자A", f"진행 261218-061 {r['code']} 1000", sent=old + timedelta(minutes=35))["ok"])
    reset(max_amount_per_day=500000)
    past = datetime.now() - timedelta(hours=2)
    if past.date() == datetime.now().date():
        r = ask("261218-062", 400000, now=past)
        verify_approval("담당자A", f"진행 261218-062 {r['code']} 400000", now=past)
        chk("못 쓰고 만료된 승인은 한도에서 뺀다", "code" in ask("261218-062", 400000))
    reset()
    r = ask("261218-063", 1000)
    verify_approval("담당자A", f"진행 261218-063 {r['code']} 1000")
    chk("직접 결제한 승인 정리", settle("261218-063", "11st") and latest_approval() is None and not settle("261218-063", "11st"))
    reset()
    past = datetime.now() - timedelta(hours=2)
    r = ask("261218-064", 1000, now=past)
    verify_approval("담당자A", f"진행 261218-064 {r['code']} 1000", now=past)
    r = ask("261218-064", 2000)
    verify_approval("담당자A", f"진행 261218-064 {r['code']} 2000")
    chk("다시 승인받아 결제하면 예전 승인은 한도에 안 넣는다", consume_approval("261218-064", 2000, "11st")
        and not settle("261218-064", "11st") and status()["오늘_승인합계"] == 2000)
    reset()
    chk("건당 한도 초과", "error" in ask("261218-004", 500001))
    reset(max_orders_per_day=2)
    for i in (5, 6):
        r = ask(f"261218-00{i}", 1000)
        verify_approval("담당자A", f"진행 261218-00{i} {r['code']} 1000")
    chk("하루 건수 초과", "error" in ask("261218-007", 1000))
    reset(max_amount_per_day=150000)
    r = ask("261218-008", 100000)
    verify_approval("담당자A", f"진행 261218-008 {r['code']} 100000")
    chk("하루 합계 초과", "error" in ask("261218-009", 100000))
    reset()
    r = ask("261218-020", 5000)
    verify_approval("담당자A", f"진행 261218-020 {r['code']} 5000")
    chk("최근 승인 조회", (latest_approval() or {}).get("no") == "261218-020")
    chk("승인 금액 다르면 사용 불가", not consume_approval("261218-020", 5001))
    chk("승인 사용", consume_approval("261218-020", 5000))
    chk("승인 재사용 불가", not consume_approval("261218-020", 5000) and latest_approval() is None)
    reset(paused=True)
    chk("일시정지", "error" in ask("261218-011", 1000))
    reset(require_amount_retype=False)                    # 금액 되묻기를 끈 설정: 금액 없는 답장도 인정, 틀린 금액은 여전히 거절
    r = ask("261218-050", 7000)
    chk("되묻기 끔: 틀린 금액 거절", not verify_approval("담당자A", f"진행 261218-050 {r['code']} 7001")["ok"])
    chk("되묻기 끔: 금액 없는 답장 인정", verify_approval("담당자A", f"진행 261218-050 {r['code']}")["ok"])
    reset()
    chk("되묻기 켬: 금액 없는 답장 거절", not verify_approval("담당자A", f"진행 261218-051 {ask('261218-051', 7000)['code']}")["ok"])
    reset(approver="")
    chk("담당자 미설정", not verify_approval("담당자A", "진행 261218-010 1234 1000")["ok"])
    reset()
    no = "261218-030"
    r = ask(no, 1000, mall="auction")
    chk("다른 쇼핑몰의 대기 승인 보호", "error" in ask(no, 1000))
    reply = f"진행 {no} {r['code']} 1000"
    save_cfg({"approver": "담당자A", "paused": True})
    chk("일시정지 후 답장 승인 거절", not verify_approval("담당자A", reply)["ok"])
    save_cfg({"approver": "담당자A"})
    chk("옥션 승인 기록", verify_approval("담당자A", reply)["ok"]
        and (latest_approval() or {}).get("mall") == "auction")
    chk("쇼핑몰 불일치 거절", not peek_approval(no, 1000, "11st") and not consume_approval(no, 1000, "11st"))
    chk("승인을 쓰지 않고 확인", peek_approval(no, 1000, "auction") and peek_approval(no, 1000, "auction"))
    save_cfg({"approver": "담당자A", "paused": True})
    chk("일시정지 후 사용 거절", not consume_approval(no, 1000, "auction"))
    save_cfg({"approver": "담당자A", "max_orders_per_day": 0})
    chk("바뀐 하루 한도 적용", not consume_approval(no, 1000, "auction"))
    save_cfg({})
    chk("담당자를 지우면 남은 승인도 못 쓴다", latest_approval() is None and not consume_approval(no, 1000, "auction"))
    save_cfg({"approver": "담당자B"})
    chk("담당자를 바꾸면 예전 담당자의 승인은 못 쓴다", latest_approval() is None and not peek_approval(no, 1000, "auction"))
    save_cfg({"approver": "담당자A", "approver2": "담당자B", "approver_away": True})
    chk("자리 비움만 켠 것은 이미 받은 승인을 지우지 않는다", peek_approval(no, 1000, "auction"))
    save_cfg({"approver": "담당자A"})
    chk("같은 쇼핑몰의 승인 사용", consume_approval(no, 1000, "auction"))
    save_cfg({"approver": "담당자A", "max_orders_per_day": 3, "max_amount_per_day": 3000})
    for count, mall in enumerate(("11st", "auction", "auction")):
        r = ask(no, 1000, mall=mall)
        assert status()["미사용_유효승인건수"] == count
        assert verify_approval(active_approver(), f"진행 {no} {r['code']} 1000")["ok"]
    chk("재승인은 한 번만 사용", consume_approval(no, 1000, "auction")
        and not consume_approval(no, 1000, "auction") and peek_approval(no, 1000, "11st"))
    drop_approvals(no)
    chk("안 쓴 승인만 정리", latest_approval() is None and len(_load()["approved"]) == 2)
    mark_mall_done(no, "auction")
    mark_mall_done(no, "11st")
    chk("몰별 완료 기록 보존 및 정리", mall_done_set(no) == {"auction", "11st"}
        and _load(datetime.now() + timedelta(days=89))["done_malls"].get(no)
        and not _load(datetime.now() + timedelta(days=91))["done_malls"])
    later = _load(datetime.now() + timedelta(days=8))
    chk("승인과 요청은 7일만 보관", not later["pending"] and not later["approved"])
    reset(max_orders_per_day=1)
    midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    before, after = midnight - timedelta(minutes=5), midnight + timedelta(minutes=5)
    for i, when in enumerate((before, after)):
        test_no = f"261218-04{i}"
        r = ask(test_no, 1000, now=when)
        verify_approval("담당자A", f"진행 {test_no} {r['code']} 1000", now=when)
    chk("자정이 지나면 사용한 날의 한도 적용", consume_approval("261218-040", 1000, now=after)
        and not consume_approval("261218-041", 1000, now=after))
    reset(allow_real_pay=True)
    no = "261218-070"

    def approve(mall="11st"):
        r = ask(no, 1000, mall=mall)
        return "code" in r and verify_approval("담당자A", f"진행 {no} {r['code']} 1000")["ok"]
    chk("결제를 시작하면 결과를 알 때까지 다시 승인받지 못한다", approve() and consume_approval(no, 1000, "11st", require_real_pay=True)
        and pay_state(no, "11st") == "started" and "주문내역" in ask(no, 1000)["error"])
    chk("결과 모르는 건은 반려도 미룬다", drop_for_reject(no) == {"11st": "started"})
    chk("다른 쇼핑몰은 그대로 진행", approve("auction") and peek_approval(no, 1000, "auction"))
    chk("결제 안 됨을 확인하면 다시 진행", clear_unpaid(no, "11st") and approve() and consume_approval(no, 1000, "11st", require_real_pay=True))
    chk("결제 안 된 승인은 하루 한도에서 뺀다", status()["오늘_승인합계"] == 2000)      # 11번가 새 승인 + 옥션. 풀어 준 첫 승인은 세지 않는다
    set_pay_state(no, "11st", "paid")
    chk("끝난 건은 풀리지 않는다", not clear_unpaid(no, "11st") and "이미 결제" in ask(no, 1000)["error"])
    (CONFIG_DIR / "order_ledger.jsonl").write_text(json.dumps({"no": no, "pay": {"옥션": {"stage": "결제완료"}}}, ensure_ascii=False) + "\n", encoding="utf-8")
    chk("장부에 결제 완료면 남은 승인도 못 쓴다", latest_approval(mall="auction") is None and not consume_approval(no, 1000, "auction", require_real_pay=True))
    no = "261218-071"
    approve()
    set_pay_state(no, "11st", "handoff")
    chk("직접 결제로 넘긴 건은 주문서만 다시 열 수 있다", peek_approval(no, 1000, "11st") and not consume_approval(no, 1000, "11st", require_real_pay=True))
    no = "261218-074"
    approve()
    set_pay_state(no, "11st", "handoff")
    chk("직접 결제로 넘긴 건만 있으면 그 건을 준다", latest_approval(mall="11st")["no"] == no)
    no = "261218-075"
    approve()
    set_pay_state("261218-076", "11st", "handoff")
    no = "261218-076"
    s = _load()
    s["approved"].append({**s["approved"][-1], "no": no, "time_iso": datetime.now().isoformat()})
    _save(s)
    chk("직접 결제로 넘긴 건이 다른 건의 결제를 막지 않는다", latest_approval(mall="11st")["no"] == "261218-075")
    reset(allow_real_pay=True)
    no = "261218-077"
    approve()
    consume_approval(no, 1000, "11st", require_real_pay=True)
    clear_unpaid(no, "11st")
    chk("풀었다가 직접 결제한 건은 한도에 다시 넣는다", status()["오늘_승인합계"] == 0 and settle(no, "11st") and status()["오늘_승인합계"] == 1000)
    no = "261218-072"
    chk("반려하면 안 쓴 승인이 사라진다", approve() and drop_for_reject(no) == {} and not consume_approval(no, 1000, "11st", require_real_pay=True))
    past = datetime.now() - timedelta(minutes=10)
    r = ask("261218-073", 1000)
    chk("새 요청보다 먼저 온 답장은 거절", "먼저 온" in verify_approval("담당자A", f"진행 261218-073 {r['code']} 1000", sent=past)["reason"]
        and verify_approval("담당자A", f"진행 261218-073 {r['code']} 1000", sent=datetime.now().replace(microsecond=0))["ok"])
    env = {**os.environ, "NEIS_CONFIG_DIR": str(CONFIG_DIR)}
    child = (
        "import order_guard as g, sys\n"
        "g.LOCK_TIMEOUT = 0.15\n"
        "try:\n"
        "    g.revoke('261218-030')\n"
        "except TimeoutError:\n"
        "    sys.exit(2)\n"
    )
    with _state_lock():
        locked = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", child],
                                cwd=Path(__file__).resolve().parent, env=env, timeout=10)
    unlocked = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", child],
                              cwd=Path(__file__).resolve().parent, env=env, timeout=10)
    chk("다른 프로세스 잠금과 시간 초과", locked.returncode == 2 and unlocked.returncode == 0)
    print("전체", "통과" if all(res) else "실패", f"({sum(res)}/{len(res)})")
    return all(res)


def setup():
    """결제 담당자 이름·한도를 물어 order_guard.json 에 저장 (이 PC 의 neis-automation 폴더. 저장소 밖)."""
    c = _cfg()
    print("결제 담당자(쿨메신저에서 «진행» 을 보낼 사람)의 쿨메신저 표시 이름을 그대로 적으세요.")
    c["approver"] = input(f"결제 담당자 [{c['approver']}]: ").strip() or c["approver"]
    for k, label in (("max_amount_per_order", "건당 상한(원)"), ("max_amount_per_day", "하루 합계 상한(원)"),
                     ("max_orders_per_day", "하루 건수 상한")):
        v = input(f"{label} [{c[k]}]: ").strip().replace(",", "")
        if v.isdigit():
            c[k] = int(v)
    save_cfg(c)
    print("저장했습니다 (결제 담당자 " + ("설정됨" if c["approver"] else "비어 있음 — 모든 승인이 거절됩니다") + ")")


if __name__ == "__main__":
    if "setup" in sys.argv:
        setup()
        sys.exit(0)
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    c = _cfg()
    print(json.dumps({**status(), "진짜결제허용": bool(c["allow_real_pay"]), "자동결제": bool(c["auto_pay"]),
                      "결제방식": "직접 입력" if c["pay_mode"] == "manual" else "자동 입력",
                      "건당한도": c["max_amount_per_order"], "하루합계한도": c["max_amount_per_day"],
                      "하루건수한도": c["max_orders_per_day"], "자리비움": bool(c["approver_away"]),
                      "제2담당자설정됨": bool((c["approver2"] or "").strip()),
                      "일시정지": bool(c["paused"]), "결제담당자설정됨": bool(c["approver"])}, ensure_ascii=False))
