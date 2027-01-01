# -*- coding: utf-8 -*-
r"""접수한 선생님께 쿨메신저로 알림을 보낸다 (서류 확인 결과 · 결제 완료) + 접수자 이름 검사.

  .\.venv\Scripts\python.exe -X utf8 order_teacher.py 알림            밀린 알림을 «작성만» 한다 (보내지 않음, 한 번에 한 통)
  .\.venv\Scripts\python.exe -X utf8 order_teacher.py 알림 --보내기   밀린 알림을 모두 보낸다 (최대 10통)
  .\.venv\Scripts\python.exe -X utf8 order_teacher.py 목록            몇 통이 밀렸는지 (이름은 보여 주지 않는다)
  .\.venv\Scripts\python.exe -X utf8 order_teacher.py 명단올리기      조직도 이름 명단과 «조직도 사람만» 설정을 접수 화면 서버에 올린다
                                                                    (위젯 [저장] 과 접수 검증을 시작할 때 저절로도 한다)
  .\.venv\Scripts\python.exe -X utf8 order_teacher.py --selftest

접수자 이름 검사 (order_collect 가 접수를 검증할 때 부른다)
  설정 requester_mode (위젯 «접수자 이름은 쿨메신저 조직도에 있는 사람만»):
    free (기본)  이름을 그대로 받는다. 단 «전체»·«모두»·«나»·그룹 이름처럼 한꺼번에/엉뚱한 곳으로 가는 말은 거절한다.
    org          쿨메신저 조직도(받은·보낸 쪽지와 회원 목록에 남은 이름)에 있는 사람만 받는다.
                 조직도 명단을 못 읽으면 거절하지 않고 «확인필요» 로 돌린다.

알림은 화면(키보드)을 쓰는 쿨메신저 발송이라 접수 검증 중에 저절로 보내지 않는다 — 대기열에 쌓아 두고 위의 «알림» 으로 보낸다.
대기열(order_notice_queue.json)에는 접수번호·이름·알림 내용이 있다. 모두 처리하거나 7일이 지나면 지운다.
"""
import json
import msvcrt
import re
import sys
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import order_guard

CONFIG_DIR = order_guard.CONFIG_DIR
QUEUE = CONFIG_DIR / "order_notice_queue.json"
RESERVED = {"전체", "전교직원", "전직원", "모두", "전체메시지", "전체발송", "나", "나에게", "나한테", "본인"}
KEEP_DAYS = 7
MAX_PER_RUN = 10
FINAL = ("반려", "결제완료")                 # 이 알림까지 보내면 그 접수의 대기열은 끝난다


def _norm(s):
    return "".join((s or "").split())


def _cool():
    import order_notify
    return order_notify._cool_modules()


def bad_recipient(name, expand=None):
    """«전체»·«나» 같은 말이나 그룹 이름이면 이유를 (쿨메신저가 여러 사람에게 보내거나 엉뚱한 곳으로 보낸다), 아니면 빈 문자열.
    결제 담당자 칸처럼 이름 모양이 자유로운 곳에도 쓴다."""
    n = _norm(name)
    if not n:
        return "받는 사람이 비어 있습니다"
    if n in RESERVED:
        return "여러 사람에게 가거나 엉뚱한 곳으로 가는 말입니다"
    try:
        ex = expand or _cool()[0]._expand_groups
        if ex([n]) != [n]:
            return "쿨메신저의 그룹 이름과 같습니다 (한 사람 이름이어야 합니다)"
    except (Exception, SystemExit):           # 쿨메신저 도구 폴더가 없으면 sys.exit 이 불린다 — 이 검사만 건너뛴다
        pass
    return ""


def bad_name(name, expand=None):
    """쪽지 받는 사람(접수자)으로 쓸 수 없는 이름이면 이유를, 괜찮으면 빈 문자열을."""
    n = _norm(name)
    if not 2 <= len(n) <= 20 or not re.fullmatch(r"[가-힣A-Za-z·\-]+", n):
        return "접수자 이름이 올바르지 않습니다 (한글·영문 2~20자)"
    why = bad_recipient(n, expand)
    return ("접수자 이름: " + why) if why else ""


def roster():
    """쿨메신저 조직도에 있는 이름 집합 (공백 뺀 것). 못 읽으면 None."""
    try:
        got = {_norm(p["name"]) for p in _cool()[1].collect_staff()}
        return got or None
    except BaseException:
        return None


def sync_roster(mode=None, names=None, call=None):
    """조직도 이름 명단과 «조직도 사람만» 설정을 접수함(접수 화면 서버)에 올린다 — 접수 화면이 그 자리에서 이름을 거르게 한다.
    돌려주는 것: (성공 여부, 사람이 읽을 문장). 모드가 org 인데 명단을 못 읽으면 접수함을 건드리지 않는다."""
    mode = mode or order_guard._cfg().get("requester_mode", "free")
    if names is None:
        names = roster() if mode == "org" else set()
    if mode == "org" and not names:
        return False, "쿨메신저 조직도 명단을 읽지 못해 접수 화면의 이름 제한을 바꾸지 않았습니다 (쿨메신저가 켜져 있는지 확인해 주세요)"
    try:
        if call is None:
            import order_collect
            call = order_collect.call
        res = call(action="roster", names=sorted(names), enforce=(mode == "org"))
    except BaseException as e:
        return False, f"접수함에 올리지 못했습니다 ({type(e).__name__}) — 접수함 연결을 확인해 주세요"
    if mode == "org":
        if res.get("enforced") is False:
            return False, "명단을 올렸지만 서버가 이름 제한을 켜지 않았습니다 (올린 이름이 모두 걸러졌을 수 있습니다) — 조직도 명단을 확인해 주세요"
        return True, f"접수 화면이 조직도 {res.get('count', len(names))}명의 이름만 받도록 올렸습니다"
    return True, "접수 화면의 이름 제한을 껐습니다 (전체·나 같은 말만 막습니다)"


def check_requester(name, mode=None, roster_fn=None, expand=None):
    """('ok'|'bad'|'unknown', 이유). bad → 반려, unknown → 확인필요."""
    why = bad_name(name, expand)
    if why:
        return "bad", why
    mode = mode or order_guard._cfg().get("requester_mode", "free")
    if mode != "org":
        return "ok", ""
    names = (roster_fn or roster)()
    if not names:
        return "unknown", "쿨메신저 조직도 명단을 읽지 못해 접수자 이름을 확인하지 못했습니다"
    if _norm(name) not in names:
        return "bad", "접수자 이름이 쿨메신저 조직도에 없습니다 — 이름을 다시 확인해 접수해 주세요"
    return "ok", ""


# ── 대기열 ──
def _load():
    try:
        q = json.loads(QUEUE.read_text(encoding="utf-8"))
    except Exception:
        q = {}
    cut = (datetime.now() - timedelta(days=KEEP_DAYS)).isoformat()
    return {no: e for no, e in q.items() if e.get("at", "") >= cut}


def _save(q):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = QUEUE.with_suffix(".tmp")
    tmp.write_text(json.dumps(q, ensure_ascii=False), encoding="utf-8")
    tmp.replace(QUEUE)


def _clean(lines):
    return [re.sub(r"\s+", " ", str(x)).strip()[:150] for x in (lines or []) if str(x).strip()][:5]


def enqueue(no, name, kind, lines=()):
    """검증 결과 알림을 대기열에 넣는다. kind = 검증통과·확인필요·반려. 받을 수 없는 이름이면 넣지 않는다 (False)."""
    if kind not in ("검증통과", "확인필요", "반려") or bad_name(name):
        return False
    with order_guard._state_lock():
        q = _load()
        e = q.setdefault(str(no), {"name": _norm(name), "at": datetime.now().isoformat(), "events": []})
        e["events"] = [v for v in e["events"] if v["state"] != "new"] + [{"id": uuid.uuid4().hex[:8], "kind": kind, "lines": _clean(lines), "state": "new"}]
        _save(q)
    return True


def add_event(no, kind, lines=()):
    """이미 대기열에 이름이 있는 접수에 알림(예: 결제완료)을 더한다. 없으면 건너뛴다 (False).
    «결제완료» 는 한 접수에 한 번만 — 접수함 기록을 다시 시도해도 알림이 겹치지 않는다."""
    with order_guard._state_lock():
        q = _load()
        e = q.get(str(no))
        if not e or (kind == "결제완료" and any(v["kind"] == kind for v in e["events"])):
            return False
        e["events"].append({"id": uuid.uuid4().hex[:8], "kind": kind, "lines": _clean(lines), "state": "new"})
        _save(q)
    return True


def pending():
    return sum(1 for e in _load().values() for v in e["events"] if v["state"] == "new")


def build_message(no, kind, lines):
    t = f"[물품 결제 접수] {no} "
    if kind == "검증통과":
        return t + "서류 확인 완료", (f"접수하신 물품 결제 건(접수번호 {no})의 서류 확인이 끝났습니다.\n"
                                      "결제 담당 선생님이 결제를 진행합니다. 따로 하실 일은 없습니다.")
    if kind == "확인필요":
        body = f"접수하신 물품 결제 건(접수번호 {no})은 담당 선생님이 한 번 더 확인합니다.\n"
        body += ("확인할 내용:\n" + "\n".join("- " + x for x in lines) + "\n") if lines else ""
        return t + "확인 중", body + "필요하면 담당 선생님이 따로 연락드립니다."
    if kind == "반려":
        body = f"접수하신 물품 결제 건(접수번호 {no})이 반려되었습니다.\n"
        body += ("이유:\n" + "\n".join("- " + x for x in lines) + "\n") if lines else ""
        return t + "반려", body + "서류를 바로잡아 접수 화면에서 다시 접수해 주세요."
    if kind == "승인대기":
        return t + "결제 담당자 응답 대기", (f"접수하신 물품 결제 건(접수번호 {no})은 서류 확인이 끝났지만, 아직 결제 담당 선생님의 승인 답장이 오지 않았습니다.\n"
                                          "담당 선생님께 다시 안내드리는 중이니 잠시 기다려 주세요. 급하면 담당 선생님께 직접 말씀해 주셔도 됩니다.")
    return t + "결제 완료", (f"접수하신 물품 결제 건(접수번호 {no})의 결제가 끝났습니다.\n"
                              "배송과 수령은 쇼핑몰 안내에 따라 진행됩니다.")


def send_pending(send=False, cool=None, limit=MAX_PER_RUN):
    """밀린 알림을 쓰거나 보낸다. send=False 는 전송창을 하나만 쓰므로 한 번에 한 통만 쓴다. (처리한 통수, 실패한 통수)"""
    done = failed = 0
    guard = _try_send_lock()
    if guard is None:
        print("다른 창에서 알림을 보내는 중입니다. 끝난 뒤 다시 눌러 주세요 (같은 알림이 두 번 가지 않게 하려는 것입니다).")
        return 0, 0
    try:
        return _send_pending(send, cool, limit)
    finally:
        guard.close()


def _try_send_lock():
    """알림 보내기는 한 번에 하나만. 이미 다른 프로그램이 보내는 중이면 None."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    f = QUEUE.with_suffix(".send.lock").open("a+b")
    try:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        return f
    except OSError:
        f.close()
        return None


def _send_pending(send, cool, limit):
    done = failed = 0
    with order_guard._state_lock():
        q = _load()
        for e in q.values():
            for v in e["events"]:
                v.setdefault("id", uuid.uuid4().hex[:8])         # 예전에 쌓인 알림에도 번호를 붙인다
        _save(q)
    for no, e in list(q.items()):
        for v in e["events"]:
            if v["state"] != "new" or done + failed >= (limit if send else 1):
                continue
            why = bad_name(e["name"])
            title, body = build_message(no, v["kind"], v["lines"])
            try:
                if why:
                    raise RuntimeError(why)
                cm = cool or _cool()[0]
                res = cm.send_coolmessenger_message([e["name"]], title, body, send=send)
                want = "[전송 완료]" if send else "[작성 완료 / 보내지 않음]"
                if not isinstance(res, str) or not res.startswith(want) or "실패" in res:
                    raise RuntimeError("완료 확인 못 함")
            except BaseException as ex:
                failed += 1
                print(f"✗ 접수 {no} 알림({v['kind']}) 실패: {type(ex).__name__} — 쿨메신저 창과 조직도의 이름을 확인해 주세요.")
                continue
            v["state"] = "sent" if send else "drafted"
            done += 1
            print(f"✓ 접수 {no} 알림({v['kind']}) " + ("보냄" if send else "작성만 함 — 쿨메신저 창에서 받는 사람을 확인하고 직접 [보내기]"))
    with order_guard._state_lock():
        cur = _load()
        for no, e in q.items():
            if no in cur:                                    # 보내는 사이 더해지거나 바뀐 알림은 그대로 두고, 처리한 알림의 상태만 번호로 찾아 고친다
                state = {v["id"]: v["state"] for v in e["events"] if v["state"] != "new"}
                for v in cur[no]["events"]:
                    if v.get("id") in state:
                        v["state"] = state[v["id"]]
        for no in list(cur):
            ev = cur[no]["events"]
            if ev and all(v["state"] != "new" for v in ev) and ev[-1]["kind"] in FINAL:
                del cur[no]
        _save(cur)
    return done, failed


def selftest():
    global CONFIG_DIR, QUEUE
    with tempfile.TemporaryDirectory() as d:
        order_guard.CONFIG_DIR = CONFIG_DIR = Path(d)
        QUEUE = CONFIG_DIR / "q.json"
        none = lambda xs: xs
        assert bad_name("홍 길동", none) == "" and bad_name("전체", none) and bad_name("나", none)
        assert bad_name("홍", none) and bad_name("홍길동1", none) and bad_name("", none) and bad_name("a" * 21, none)
        assert bad_name("1학년담임", none) and "그룹" in bad_name("가나다", lambda xs: ["x", "y"])
        R = {"홍길동", "김철수"}
        assert check_requester("홍 길동", "org", lambda: R, none) == ("ok", "")
        assert check_requester("이영희", "org", lambda: R, none)[0] == "bad"
        assert check_requester("홍길동", "org", lambda: None, none)[0] == "unknown"
        assert check_requester("이영희", "free", lambda: R, none) == ("ok", "")
        assert check_requester("전체", "free", lambda: R, none)[0] == "bad"          # 자유 입력이어도 전체 발송은 막는다
        order_guard.save_cfg({**order_guard.DEFAULTS, "requester_mode": "org"})
        assert order_guard._cfg()["requester_mode"] == "org"
        got = []
        ok, msg = sync_roster("org", {"홍길동", "김철수"}, lambda **r: got.append(r) or {"count": len(r["names"]), "enforced": True})
        assert ok and got[0]["enforce"] is True and got[0]["names"] == ["김철수", "홍길동"] and "2명" in msg, (ok, msg)
        assert sync_roster("free", set(), lambda **r: got.append(r) or {})[0] and got[1]["enforce"] is False and got[1]["names"] == []
        ok, msg = sync_roster("org", set(), lambda **r: got.append(r))                         # 명단을 못 읽으면 건드리지 않는다
        assert not ok and len(got) == 2, (ok, msg)
        assert not sync_roster("org", {"홍길동"}, lambda **r: {"count": 0, "enforced": False})[0]   # 서버가 제한을 안 켰으면 성공으로 말하지 않는다
        assert bad_recipient("전체", none) and bad_recipient("", none) and not bad_recipient("김철수(교감)", none)
        def boom(**r): raise OSError("연결 안 됨")
        assert not sync_roster("org", {"홍길동"}, boom)[0]
        assert not enqueue("261219-001", "전체", "반려", ["x"])
        assert enqueue("261219-001", "홍 길동", "확인필요", ["쪽 수가 맞지 않습니다", "  "])
        assert enqueue("261219-002", "김철수", "검증통과")
        assert add_event("261219-002", "결제완료") and not add_event("999999-999", "결제완료")
        assert not add_event("261219-002", "결제완료")                       # 같은 완료 알림은 한 번만
        assert pending() == 3

        class Fake:
            sent = []

            @classmethod
            def send_coolmessenger_message(cls, to, title, body, attachments=None, send=True, **kw):
                cls.sent.append((to, title, body, send))
                return "[전송 완료]" if send else "[작성 완료 / 보내지 않음]"
        import builtins
        orig = builtins.print
        builtins.print = lambda *a, **k: None
        try:
            assert send_pending(False, Fake) == (1, 0) and pending() == 2          # 작성만은 한 통씩
            assert Fake.sent[0][0] == ["홍길동"] and Fake.sent[0][3] is False
            assert send_pending(True, Fake) == (2, 0) and pending() == 0
        finally:
            builtins.print = orig
        assert len(Fake.sent) == 3 and Fake.sent[2][1].endswith("결제 완료"), [s[1] for s in Fake.sent]
        assert "261219-002" not in _load() and "261219-001" in _load()                  # 결제완료까지 간 건만 지운다
        t, b = build_message("261219-001", "확인필요", ["쪽 수가 맞지 않습니다"])
        assert "- 쪽 수가 맞지 않습니다" in b and "261219-001" in t
        assert "이유:" in build_message("261219-003", "반려", ["x"])[1]

        assert enqueue("261219-005", "박민수", "검증통과")
        before = pending()

        class Racing:
            @staticmethod
            def send_coolmessenger_message(to, title, body, attachments=None, send=True, **kw):
                add_event("261219-005", "결제완료")                       # 보내는 중에 새 알림이 더해진다
                return "[전송 완료]"
        builtins.print, orig = (lambda *a, **k: None), builtins.print
        try:
            assert send_pending(True, Racing)[0] >= 1
        finally:
            builtins.print = orig
        ev = _load()["261219-005"]["events"]
        assert [v["state"] for v in ev] == ["sent", "new"], ev            # 처리한 것만 sent, 더해진 것은 살아 있다
        held = _try_send_lock()                                           # 다른 창이 보내는 중이면 건너뛴다
        try:
            builtins.print, orig = (lambda *a, **k: None), builtins.print
            try:
                assert send_pending(True, Fake) == (0, 0)
            finally:
                builtins.print = orig
        finally:
            held.close()
        class Broken:
            @staticmethod
            def send_coolmessenger_message(*a, **k):
                raise RuntimeError("창 없음")
        assert enqueue("261219-004", "이영희", "반려", ["x"])
        orig = builtins.print
        builtins.print = lambda *a, **k: None
        try:
            assert send_pending(True, Broken)[1] >= 1
        finally:
            builtins.print = orig
        assert pending() >= 1                                                           # 실패한 알림은 남아 다시 시도된다
    print("접수자 알림 자체 시험 통과")


def main(argv):
    if "--selftest" in argv:
        return selftest()
    if argv[:1] == ["명단올리기"]:
        ok, msg = sync_roster()
        print(("✓ " if ok else "✗ ") + msg)
        return 0 if ok else 1
    if argv[:1] == ["목록"]:
        print(f"보내지 못한 접수자 알림 {pending()}통")
        return 0
    if argv[:1] == ["알림"]:
        n = pending()
        if not n:
            print("보낼 알림이 없습니다.")
            return 0
        print(f"밀린 알림 {n}통")
        done, failed = send_pending("--보내기" in argv)
        if "--보내기" not in argv and pending():
            print("작성만 하면 한 번에 한 통씩입니다. 쿨메신저에서 보낸 뒤 같은 명령을 다시 실행하세요.")
        return 1 if failed else 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    import order_errors
    sys.exit(order_errors.run("승인", main, sys.argv[1:]))
