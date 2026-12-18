# -*- coding: utf-8 -*-
"""«진행» 승인 안전장치 — 결제는 하지 않고, 승인 메시지가 유효한지만 판정한다.

쿨메신저 한 줄이 곧 돈이 나가는 승인이므로 아래를 모두 통과해야 ok:
  ① 보낸 사람 == 결제 담당자 1명  ② 형식 «진행 <접수번호> <확인코드> <금액>»  ③ 대기 중이고 안 쓴 건
  ④ 만료 전  ⑤ 코드 일치  ⑥ 금액 되묻기 일치  ⑦ 건당·하루 합계·하루 건수 한도
상태 파일에는 접수번호·코드·금액·시각만 둔다 (이름·전화·품의명 없음).
  .\\.venv\\Scripts\\python.exe -X utf8 order_guard.py --selftest
"""
import hmac
import json
import re
import secrets
import sys
from datetime import datetime, timedelta

from pathlib import Path
import os
CONFIG_DIR = Path(os.environ.get("NEIS_CONFIG_DIR") or (Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "neis-automation"))

DEFAULTS = {"approver": "", "max_amount_per_order": 500000, "max_amount_per_day": 1000000,
            "max_orders_per_day": 5, "code_ttl_minutes": 30, "require_amount_retype": True, "paused": False,
            "pay_mode": "manual", "allow_real_pay": False}
MAX_WRONG = 3


def _paths():
    d = CONFIG_DIR
    return d / "order_guard.json", d / "order_guard_state.json"


def save_cfg(c):
    p = _paths()[0]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")


def _cfg():
    c = dict(DEFAULTS)
    p = _paths()[0]
    if p.exists():
        c.update(json.loads(p.read_text(encoding="utf-8")))
    return c


def _load():
    p = _paths()[1]
    s = {"pending": {}, "approved": []}
    if p.exists():
        s.update(json.loads(p.read_text(encoding="utf-8")))
    cut = (datetime.now() - timedelta(days=7)).isoformat()
    s["pending"] = {k: v for k, v in s["pending"].items() if v["created_iso"] >= cut}
    s["approved"] = [a for a in s["approved"] if a["time_iso"] >= cut]
    return s


def _save(s):
    p = _paths()[1]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")


def _today(s, now):
    t = [a for a in s["approved"] if a["time_iso"][:10] == now.date().isoformat()]
    return len(t), sum(a["amount"] for a in t)


def _limit_error(c, s, amount, now):
    n, total = _today(s, now)
    if amount <= 0:
        return "금액이 올바르지 않습니다"
    if amount > c["max_amount_per_order"]:
        return f"건당 한도({c['max_amount_per_order']:,}원)를 넘습니다"
    if n + 1 > c["max_orders_per_day"]:
        return f"하루 건수 한도({c['max_orders_per_day']}건)를 넘습니다"
    if total + amount > c["max_amount_per_day"]:
        return f"하루 합계 한도({c['max_amount_per_day']:,}원)를 넘습니다"
    return None


def new_request(no, amount, now=None):
    now = now or datetime.now()
    c, s = _cfg(), _load()
    if c["paused"]:
        return {"error": "결제 승인이 일시정지 상태입니다"}
    e = _limit_error(c, s, int(amount), now)
    if e:
        return {"error": e}
    code = f"{secrets.randbelow(10000):04d}"
    exp = now + timedelta(minutes=c["code_ttl_minutes"])
    s["pending"][no] = {"code": code, "amount": int(amount), "created_iso": now.isoformat(),
                        "expires_iso": exp.isoformat(), "used": False, "wrong": 0}
    _save(s)
    return {"code": code, "expires_iso": exp.isoformat()}


_RE = re.compile(r"^\W*진행\s+(\d{6}-\d{3})\s+(\d{4})(?:\s+([\d,]+)\s*원?)?\s*$")


def parse_approval(text):
    m = _RE.match((text or "").strip())
    if not m:
        return None
    if m.group(3) is None:
        if _cfg()["require_amount_retype"]:
            return None
        return {"no": m.group(1), "code": m.group(2), "amount": None}
    return {"no": m.group(1), "code": m.group(2), "amount": int(m.group(3).replace(",", ""))}


def verify_approval(sender, text, now=None):
    now = now or datetime.now()
    c, s = _cfg(), _load()
    no = None

    def no_(reason):
        return {"ok": False, "no": no, "amount": None, "reason": reason}
    if c["paused"]:
        return no_("결제 승인이 일시정지 상태입니다")
    if not c["approver"]:
        return no_("결제 담당자가 설정되지 않았습니다")
    if re.sub(r"\s", "", sender or "") != re.sub(r"\s", "", c["approver"]):
        return no_("승인 권한자가 아닙니다")
    a = parse_approval(text)
    if not a:
        return no_("형식이 «진행 접수번호 확인코드 금액» 이 아닙니다")
    no = a["no"]
    p = s["pending"].get(no)
    if not p or p["used"]:
        return no_("승인 대기 중인 건이 아니거나 이미 처리된 건입니다")
    if now.isoformat() > p["expires_iso"]:
        return no_("확인코드가 만료되었습니다 (새로 요청해야 합니다)")
    if not hmac.compare_digest(a["code"], p["code"]) or a["amount"] != p["amount"]:
        p["wrong"] += 1
        msg = "확인코드 또는 금액이 맞지 않습니다"
        if p["wrong"] >= MAX_WRONG:
            del s["pending"][no]
            msg += " — 3회 틀려 이 건의 승인이 무효가 되었습니다"
        _save(s)
        return no_(msg)
    e = _limit_error(c, s, p["amount"], now)
    if e:
        return no_(e)
    p["used"] = True
    s["approved"].append({"no": no, "amount": p["amount"], "time_iso": now.isoformat(), "consumed": False})
    _save(s)
    return {"ok": True, "no": no, "amount": p["amount"], "reason": ""}


def latest_approval(now=None):
    """아직 결제에 쓰지 않은, 유효 시간 안의 가장 최근 승인 {no, amount} 또는 None"""
    now = now or datetime.now()
    ttl = timedelta(minutes=_cfg()["code_ttl_minutes"])
    ok = [a for a in _load()["approved"] if not a.get("consumed") and now - datetime.fromisoformat(a["time_iso"]) <= ttl]
    return {"no": ok[-1]["no"], "amount": ok[-1]["amount"]} if ok else None


def consume_approval(no, amount, now=None):
    """결제 진행 직전에 부른다. 승인이 있고(미사용·유효 시간 안·금액 일치) 처음 쓰는 것이면 사용 처리하고 True"""
    now = now or datetime.now()
    s = _load()
    ttl = timedelta(minutes=_cfg()["code_ttl_minutes"])
    for a in s["approved"]:
        if (a["no"] == no and a["amount"] == int(amount) and not a.get("consumed")
                and now - datetime.fromisoformat(a["time_iso"]) <= ttl):
            a["consumed"] = True
            _save(s)
            return True
    return False


def revoke(no):
    s = _load()
    s["pending"].pop(no, None)
    _save(s)


def status(now=None):
    n, total = _today(_load(), now or datetime.now())
    return {"오늘_승인건수": n, "오늘_승인합계": total}


def _selftest():
    import os
    import tempfile
    d = tempfile.mkdtemp()
    os.environ["NEIS_CONFIG_DIR"] = d
    global CONFIG_DIR
    CONFIG_DIR = Path(d)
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
    reset(approver="")
    chk("담당자 미설정", not verify_approval("담당자A", "진행 261218-010 1234 1000")["ok"])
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
    p = _paths()[0]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
    print("저장했습니다 (결제 담당자 " + ("설정됨" if c["approver"] else "비어 있음 — 모든 승인이 거절됩니다") + ")")


if __name__ == "__main__":
    if "setup" in sys.argv:
        setup()
        sys.exit(0)
    if "--selftest" in sys.argv:
        sys.exit(0 if _selftest() else 1)
    print(json.dumps(status(), ensure_ascii=False))
