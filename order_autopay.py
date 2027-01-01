# -*- coding: utf-8 -*-
r"""자동 결제 — 결제 담당자가 쿨메신저로 «진행» 답장을 보내면, 위젯 단추 없이 11번가 결제를 끝까지 진행한다.

  .\.venv\Scripts\python.exe -X utf8 order_autopay.py            감시 시작 (이 창을 켜 두는 동안 20초마다 «진행» 답장을 본다. 끄려면 Ctrl+C)
  .\.venv\Scripts\python.exe -X utf8 order_autopay.py --한번     한 번만 확인하고 끝낸다
  .\.venv\Scripts\python.exe -X utf8 order_autopay.py --selftest

켜져 있어도 아래가 모두 맞아야만 결제한다 (하나라도 아니면 아무것도 누르지 않고, 위젯 단추로 진행하면 된다):
  ① «진행» 승인이 order_guard.verify_approval 에서 ok (담당자 본인·확인코드·금액 되묻기·만료·한도)
  ② 위젯 «실결제 허용» 켜짐  ③ 위젯 «자동 결제» 켜짐 (기본 꺼짐)  ④ 결제 방식 «자동 입력»
  ⑤ 결제 비밀번호가 보관돼 있음 (order_secret.py)  ⑥ 일시정지 아님  ⑦ 11번가 건 (옥션은 사람이)
  그리고 order_pay.py(주문서 준비)와 order_checkout.py(금액 일치 확인·승인 1회 사용)의 기존 안전장치를 그대로 지난다.
한 승인으로는 한 번만 시도한다 (실패해도 같은 건을 다시 시도하지 않는다). 결과는 결제 담당자에게 쿨메신저로 알린다.
기록(order_autopay.log)에는 접수번호와 결과 글자만 남긴다 — 이름·금액 외 개인정보·비밀번호는 남기지 않는다.
"""
import argparse
import json
import msvcrt
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

import order_guard
import order_secret

HERE = Path(__file__).resolve().parent
CONFIG_DIR = order_guard.CONFIG_DIR
KEEP_DAYS = 14


def _paths():
    return CONFIG_DIR / "order_autopay_done.json", CONFIG_DIR / "order_autopay.log", CONFIG_DIR / "order_autopay.lock"


def _done():
    try:
        return json.loads(_paths()[0].read_text(encoding="utf-8"))
    except Exception:
        return {}


def _mark(key):
    d = _done()
    cut = (datetime.now() - timedelta(days=KEEP_DAYS)).isoformat()
    d[key] = datetime.now().isoformat()
    d = {k: v for k, v in d.items() if v >= cut}
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = _paths()[0].with_suffix(".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    tmp.replace(_paths()[0])


def _log(msg):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with _paths()[1].open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
    print(msg, flush=True)


def watching():
    """자동 결제 감시(loop)가 지금 켜져 있는가 — 잠금 파일로 확인한다."""
    p = _paths()[2]
    try:
        with p.open("r+b") as f:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        return False
    except FileNotFoundError:
        return False
    except OSError:
        return True


def blocker():
    return order_guard.auto_pay_blocker(order_guard._cfg(), order_secret.exists())


def _run(args, timeout):
    """키트 파이썬으로 다른 스크립트를 돌려 (종료코드, 출력) 을 돌려준다. 출력은 로그에 통째로 남기지 않는다."""
    try:
        r = subprocess.run([sys.executable, "-X", "utf8", *args], cwd=str(HERE), capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "시간 초과"


def _result_line(out):
    """스크립트 출력에서 사람이 읽을 결과 한 줄(마지막 ✓/✗/결과 문장)을 뽑는다."""
    lines = [l.strip() for l in out.splitlines() if l.strip() and not l.startswith("RESULT_JSON=") and not l.startswith("▶")]
    return lines[-1][:160] if lines else "(출력 없음)"


def _tell(title, body):
    """결제 담당자에게 쿨메신저로 결과를 알린다 (실패해도 결제 흐름은 막지 않는다)."""
    try:
        import order_notify
        c = order_guard._cfg()
        to = order_guard.active_approver(c)
        if not to:
            return
        cm = order_notify._cool_modules()[0]
        cm.send_coolmessenger_message([to], title, body, send=True)
    except BaseException as e:
        print(f"(결과 쪽지를 보내지 못했습니다: {type(e).__name__})")


def _already_paid(no, mall):
    """이 접수의 이 쇼핑몰 결제가 이미 끝났다고 적혀 있는가."""
    try:
        import order_report
        p = (order_report._read().get(no, {}).get("pay") or {}).get(order_report.MALL_NAMES.get(mall, mall)) or {}
        return p.get("stage") in ("결제완료", "서류발송") or mall in order_guard.mall_done_set(no)
    except Exception:
        return False


def _look_first(no):
    """사람이 먼저 봐야 하는 건이면 이유를. 같은 품의서가 또 올라왔거나 품의서의 마지막 결재를 확인하지 못한 건은 저절로 결제하지 않는다."""
    try:
        import order_report
        kinds = order_report._read().get(no, {}).get("kinds") or []
    except Exception:
        return ""
    why = {"중복 접수": "같은 품의번호의 접수가 또 있습니다 (이미 산 물품인지 확인)", "결재 미완료": "품의서의 마지막 결재 날짜를 확인하지 못했습니다 (결재가 끝났는지 확인)",
           "결재란 못 읽음": "품의서의 결재란을 읽지 못했습니다 (결재가 끝났는지 확인)"}
    return " · ".join(why[k] for k in why if k in kinds)


def process(approved, run=_run, tell=_tell, now=None):
    """승인된 건들을 처리한다. 돌려주는 값: [(접수번호, 결과)] — 결제를 시도한 건만."""
    out = []
    for a in approved:
        no, amount = a["no"], int(a["amount"])
        why = blocker()
        if why:
            _log(f"자동 결제 안 함 — 접수 {no}: {why}. 위젯 [승인된 11번가 건 결제 진행] 으로 진행하세요.")
            continue
        mall = a.get("mall")
        if mall != "11st":
            _log(f"자동 결제 안 함 — 접수 {no}: " + ("옥션은 사람이 진행합니다." if mall == "auction" else "쇼핑몰을 확인하지 못했습니다."))
            continue
        key = f"{no}|{mall}|{a.get('at', '')}"      # 새 «진행» 승인을 받으면 다시 시도할 수 있다
        if key in _done():
            _log(f"자동 결제 건너뜀 — 접수 {no}: 이 승인으로는 이미 한 번 시도했습니다.")
            continue
        if _already_paid(no, mall):
            _log(f"자동 결제 건너뜀 — 접수 {no}: 이미 결제가 끝난 건입니다.")
            continue
        look = _look_first(no)
        if look:
            _mark(key)
            _log(f"자동 결제 안 함 — 접수 {no}: {look}")
            tell(f"[확인 필요 · 자동 결제 안 함] {no}", f"접수 {no} 건은 승인됐지만 저절로 결제하지 않았습니다.\n확인할 점: {look}\n"
                 "문제가 없으면 승인 유효 시간 안에 결제용 PC 위젯의 [11번가 결제] 를 눌러 주세요.")
            continue
        _mark(key)                                  # 먼저 적는다 — 중간에 죽어도 같은 승인으로 다시 시도하지 않는다
        _log(f"자동 결제 시작 — 접수 {no}")
        code, text = run(["order_pay.py", no, "--이어서"], 900)
        if code != 0:
            res = "주문서 준비 실패: " + _result_line(text)
            _log(f"자동 결제 중단 — 접수 {no}: {res}")
            tell(f"[자동 결제 멈춤] {no}", f"접수 {no} 건은 주문서 준비에서 멈췄습니다 (아무것도 결제되지 않았습니다).\n사유: {res}\n"
                 "11번가 전용 크롬 로그인과 주문서를 확인한 뒤, 위젯의 [승인된 11번가 건 결제 진행] 으로 이어 가세요 (승인 유효 시간 안에만 가능).")
            out.append((no, res))
            continue
        code, text = run(["order_checkout.py", "--접수번호", no, "--금액", str(amount), "--방식", "web", "--실결제", "--자동", "--끝나면발송"], 1800)
        line = _result_line(text)
        done = line.startswith("결제 완료") or "결제 완료" in text.split("RESULT_JSON=")[0]
        res = ("결제 완료" if done else "결제 멈춤") + ": " + line
        _log(f"자동 결제 {'끝' if done else '중단'} — 접수 {no}: {line}")
        if done and code == 3:                       # order_done.SENT_NOT_RECORDED
            tell(f"[결제 완료 · 접수함 기록만 실패] {no}", f"접수 {no} 건은 결제도 끝났고 서류 3종도 보냈습니다. 접수함에 «결제완료» 를 적는 것만 실패했습니다.\n"
                 "다시 결제하지 마시고, 결제용 PC 위젯의 «서류 3종 보내기» 에서 이 접수번호를 한 번 더 눌러 주세요. 서류는 다시 가지 않고 기록만 다시 합니다.")
        elif done and code == 4:                     # order_done.SENT_NOT_MARKED
            tell(f"[결제 완료 · 보냄 표시 실패] {no}", f"접수 {no} 건은 결제도 끝났고 서류 3종도 보냈습니다. 결제용 PC에 «보냄» 표시를 남기지 못했습니다.\n"
                 "다시 결제하거나 서류를 다시 보내지 마시고, 접수 시트에서 이 건의 상태를 «결제완료» 로 바꿔 주세요.")
        elif done and code != 0:
            tell(f"[결제 완료 · 서류 발송 실패] {no}", f"접수 {no} 건 결제는 끝났지만 서류 3종 발송이 실패했습니다. 다시 결제하지 마시고, 결제용 PC 위젯의 «서류 3종 보내기» 로 서류만 보내 주세요.")
        elif done:
            tell(f"[자동 결제 완료] {no}", f"접수 {no} 건 결제가 끝났습니다. 서류 3종이 발송됐는지 쪽지로 확인해 주세요.")
        else:
            tell(f"[자동 결제 멈춤] {no}", f"접수 {no} 건은 결제 도중 멈췄습니다.\n사유: {line}\n"
                 "11번가 주문내역에서 결제됐는지 먼저 확인하세요. 확인 전에는 다시 결제하지 않습니다. 결제되지 않았다면 위젯에서 승인 요청을 다시 보내세요.")
        out.append((no, res))
    return out


def once(check=None, **kw):
    import order_notify
    approved, rejected = (check or order_notify.check)(minutes=60)
    if order_guard._cfg().get("paused"):         # 멈춘 동안 남겨 둔 답장을 20초마다 거듭 알리지 않는다
        rejected = [r for r in rejected if not str(r.get("reason", "")).startswith("일시정지")]
    order_notify._report(approved, rejected)
    for a in approved:                           # 쇼핑몰은 승인 기록에서 찾는다 (모르면 자동 결제를 하지 않는다)
        a["mall"] = a.get("mall") or order_guard.approved_mall(a["no"])
    return process(approved, **kw)


def _why_error(e):
    if isinstance(e, FileNotFoundError) or (isinstance(e, SystemExit) and "쿨메신저" in str(e)):
        return ("이 컴퓨터에서 쿨메신저 쪽지함을 찾지 못했습니다. «진행» 답장은 쿨메신저를 깔고 로그인한 PC에서만 볼 수 있습니다. "
                "쿨메신저가 없는 PC라면 이 창을 닫으세요.")
    return f"확인 중 오류가 났습니다 ({type(e).__name__}). 계속 다시 확인합니다."


def loop(interval=20):
    p = _paths()[2]
    p.parent.mkdir(parents=True, exist_ok=True)
    f = p.open("a+b")
    try:
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        print("자동 결제 감시가 이미 켜져 있습니다 (다른 검은 창). 두 개를 켜지 않습니다.")
        return 1
    why = blocker()
    print("자동 결제 감시를 시작합니다. 끄려면 이 창에서 Ctrl+C 를 누르거나 창을 닫으세요.")
    print("지금 상태:", "결제할 수 있음 ✅" if not why else f"아직 결제하지 않음 — {why} (켜질 때까지 «진행» 답장만 확인합니다)")
    last, paused = None, False
    try:
        while True:
            now_paused = bool(order_guard._cfg().get("paused"))
            if now_paused != paused:
                print("«결제 잠시 멈추기» 가 켜져 있어 결제하지 않습니다. 그사이 온 답장은 남겨 둡니다." if now_paused else "멈춤이 풀렸습니다. 다시 확인합니다.")
                paused = now_paused
            try:
                once()
                if last:
                    print("다시 정상으로 확인합니다.")
                last = None
            except (Exception, SystemExit) as e:
                why_now = _why_error(e)
                if why_now != last:                # 같은 말은 한 번만 적는다
                    print(f"⚠ {why_now}\n  잘못하신 게 아닙니다.")
                    import order_errors
                    order_errors.record("승인", order_errors.describe(type(e), e, e.__traceback__))
                last = why_now
            time.sleep(interval)
    except KeyboardInterrupt:
        print("감시를 껐습니다.")
        return 0


def selftest():
    global CONFIG_DIR
    with tempfile.TemporaryDirectory() as d:
        os.environ["NEIS_CONFIG_DIR"] = d
        order_guard.CONFIG_DIR = CONFIG_DIR = Path(d)
        base = {**order_guard.DEFAULTS, "approver": "담당자A", "allow_real_pay": True, "auto_pay": True, "pay_mode": "web"}
        has_pw = [True]
        order_secret.exists = lambda: has_pw[0]
        calls, told = [], []

        def run_ok(args, t):
            calls.append(args[0])
            return 0, "✓ 주문서 준비 완료\nRESULT_JSON={}" if args[0] == "order_pay.py" else "결제 완료\nRESULT_JSON={}"

        def run_pay_fail(args, t):
            calls.append(args[0])
            return 1, "✗ 장바구니와 견적서가 맞지 않아 멈춥니다"
        tell = lambda t, b: told.append(t)
        A = lambda no, mall="11st": [{"no": no, "amount": 12000, "mall": mall}]
        # 스위치별 거절
        for patch, word in (({"paused": True}, "일시정지"), ({"allow_real_pay": False}, "실결제 허용"),
                            ({"auto_pay": False}, "자동 결제"), ({"pay_mode": "manual"}, "자동 입력")):
            order_guard.save_cfg({**base, **patch})
            calls.clear()
            assert process(A("261219-001"), run_ok, tell) == [] and not calls and word in order_guard.auto_pay_blocker(order_guard._cfg(), True)
        order_guard.save_cfg(base)
        has_pw[0] = False
        assert process(A("261219-001"), run_ok, tell) == [] and not calls
        assert order_guard.auto_pay_blocker(order_guard._cfg(), False) == "저장된 결제 비밀번호가 없습니다"
        has_pw[0] = True
        assert order_guard.auto_pay_blocker(order_guard._cfg(), True) is None
        # 옥션은 사람이
        assert process(A("261219-002", "auction"), run_ok, tell) == [] and not calls
        # 정상: 주문서 준비 → 결제 순서
        r = process(A("261219-003"), run_ok, tell)
        assert calls == ["order_pay.py", "order_checkout.py"] and r[0][1].startswith("결제 완료") and told[-1].startswith("[자동 결제 완료]"), (calls, r)
        # 같은 승인은 두 번 시도하지 않는다
        calls.clear()
        assert process(A("261219-003"), run_ok, tell) == [] and not calls
        # 새 승인을 받으면 다시 시도한다
        fail = lambda args, t: (calls.append(args[0]) or (1, "✗ 로그인 필요"))
        first = [{**A("261219-005")[0], "at": "t1"}]
        assert process(first, fail, tell) and process(first, fail, tell) == []
        assert process([{**first[0], "at": "t2"}], run_ok, tell)[0][1].startswith("결제 완료")
        # 주문서 준비가 실패하면 결제 단계로 가지 않는다
        calls.clear()
        r = process(A("261219-004"), run_pay_fail, tell)
        assert calls == ["order_pay.py"] and "주문서 준비 실패" in r[0][1] and told[-1].startswith("[자동 결제 멈춤]")
        # 중복 의심·결재 확인이 안 된 건은 사람이 본다
        import order_report
        order_report.CONFIG_DIR, order_report.LEDGER = CONFIG_DIR, CONFIG_DIR / "order_ledger.jsonl"
        order_report._write({n: {"no": n, "kinds": [k]} for n, k in (("261219-021", "중복 접수"), ("261219-022", "결재 미완료"), ("261219-023", "단가 초과"))})
        calls.clear()
        for n in ("261219-021", "261219-022"):
            assert process(A(n), run_ok, tell) == [] and not calls and told[-1].startswith("[확인 필요")
        assert process(A("261219-023"), run_ok, tell)
        # 결제 뒤 어디서 실패했는지에 따라 안내가 다르다
        for n, (rc, word) in enumerate(((1, "서류 발송 실패"), (3, "접수함 기록만 실패"), (4, "보냄 표시 실패"))):
            process(A(f"261219-01{n}"), lambda args, t, rc=rc: (0, "✓") if args[0] == "order_pay.py" else (rc, "결제 완료\nRESULT_JSON={}"), tell)
            assert word in told[-1], told[-1]
        # 로그에 비밀번호·이름이 없다
        log = _paths()[1].read_text(encoding="utf-8")
        assert "261219-003" in log and "pw" not in log.lower()
        assert not watching()
        with _paths()[2].open("a+b") as f:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            assert watching()
        assert not watching()
        # 감시 상태가 켜져 있는지만 본다 (실제로 결제하지 않는다)
        assert blocker() is None
    print("자동 결제 자체 시험 통과")


def main():
    if "--selftest" in sys.argv:
        return selftest()
    ap = argparse.ArgumentParser()
    ap.add_argument("--한번", action="store_true")
    a = ap.parse_args()
    if a.한번:
        once()                                   # 새 답장이 없는 것은 오류가 아니다
        return 0
    return loop()


if __name__ == "__main__":
    import order_errors
    sys.exit(order_errors.run("승인", main))
