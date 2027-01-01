# -*- coding: utf-8 -*-
r"""결제 PC에서 난 오류를 모은다. 나중에 한꺼번에 보고 키트를 고치기 위한 것이다.

  프로그램은 저절로 남긴다 (order_*.py 를 돌리다 멈추거나 실패했을 때).
  AI 는 아래 «기록» 으로 남긴다 (예상과 다른 화면, 반복해서 틀린 것, 선생님이 어려워한 곳).

  .\.venv\Scripts\python.exe -X utf8 order_errors.py 기록 --단계 결제준비 --내용 "주문서 화면의 버튼 이름이 안내와 다름"
  .\.venv\Scripts\python.exe -X utf8 order_errors.py 보기          이 PC에 남은 오류
  .\.venv\Scripts\python.exe -X utf8 order_errors.py --selftest
  .\.venv\Scripts\python.exe -X utf8 feedback.py 모아보기           접수함 «피드백» 시트에 모인 것 (접수 화면 오류 포함)

남는 곳
  - 이 PC: %LOCALAPPDATA%\neis-automation\order_errors.jsonl (최근 200건)
  - 접수함(결제 담당 선생님 자신의 구글 시트) «피드백» 탭. 접수함이 연결되지 않았거나 인터넷이 없으면 다음 기회에 보낸다.
  - 키트 개발자의 «보고 수집함» (개발자 깃허브의 비공개 저장소). 위젯의 «자동으로 알리기» 를 끄면 보내지 않는다.
이름·전화번호·접수번호·확인코드·금액·폴더 경로는 지우고 남긴다. 결제 비밀번호를 다루는 프로그램은 오류 종류와 위치만 남긴다.
"""
import argparse
import collections
import datetime
import json
import os
import re
import ssl
import sys
import threading
import traceback
import urllib.request
from pathlib import Path

import feedback

HERE = Path(__file__).resolve().parent
DEFAULT_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "neis-automation"
CONFIG_DIR = Path(os.environ.get("NEIS_CONFIG_DIR") or DEFAULT_DIR)
LOG = CONFIG_DIR / "order_errors.jsonl"
KEEP = 200
SEND_PER_DAY = 30
SEND_TIMEOUT = 8
# 개발자의 보고 수집함 주소 (개발자용/보고수집). 비우면 개발자에게는 보내지 않는다
REPORT_URL = "https://script.google.com/macros/s/AKfycbxjhUoh_3FnWeb1jHV2P6NKNpErsnOs8HiIwx5nnXzuHnpxWcGvXFJaYRhjNk-9gcIjDg/exec"
REPORT_OFF = "order_report_off"    # 설정 폴더에 이 파일이 있으면 개발자에게 보내지 않는다
_LOCK = threading.Lock()
_bare = False          # True 면 오류 글을 남기지 않고 종류·위치만 (비밀번호를 다루는 프로그램)


def ssl_context():
    """파이썬 3.13 의 엄격 검사(VERIFY_X509_STRICT)는 보안 프로그램이 끼어 있는 PC 에서 «Missing Authority Key Identifier» 로 실패한다.
    인증서 검증 자체는 그대로 켜 둔 채 이 엄격 검사만 끈다."""
    c = ssl.create_default_context()
    c.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return c


def scrub(text):
    s = str(text or "")
    s = re.sub(r"(?i)[a-z]:[\\/](?:[^\\/:*?\"<>|\r\n]+[\\/])+", "", s)          # 폴더 경로는 파일 이름만 남긴다
    s = re.sub(r"([«'\"])[^«»'\"\r\n]{15,}([»'\"])", r"\1…\2", s)                 # 따옴표 속 긴 글(품명 등)
    return feedback.clean(s, [feedback._approver()])[:400]


def _read():
    try:
        return [json.loads(x) for x in LOG.read_text(encoding="utf-8").splitlines() if x.strip()]
    except Exception:
        return []


def _write(rows):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = LOG.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows[-KEEP:]), encoding="utf-8")
    tmp.replace(LOG)


def _may_send():
    """시험(--selftest, 임시 설정 폴더)에서 난 오류는 접수함에 보내지 않는다"""
    return "--selftest" not in sys.argv and CONFIG_DIR == DEFAULT_DIR


def _post(row):
    import order_collect
    if not order_collect.connected():
        raise RuntimeError("접수함 미연결")
    order_collect.call(_timeout=SEND_TIMEOUT, action="feedback", ver=row["ver"], stage=row["stage"],
                       kind=row["kind"], text=row["text"])


def report_allowed():
    """위젯의 «개발자에게 자동으로 알리기» 상태"""
    return not (CONFIG_DIR / REPORT_OFF).exists()


def set_report(on):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if on:
        (CONFIG_DIR / REPORT_OFF).unlink(missing_ok=True)
    else:
        (CONFIG_DIR / REPORT_OFF).touch()


def _post_dev(row):
    """개발자의 보고 수집함으로 보낸다. 보내는 것은 버전·단계·종류·가린 글뿐이다."""
    body = json.dumps({k: row[k] for k in ("ver", "stage", "kind", "text")}).encode("utf-8")
    req = urllib.request.Request(REPORT_URL, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=SEND_TIMEOUT, context=ssl_context()) as r:
        if not json.loads(r.read().decode("utf-8")).get("ok"):
            raise RuntimeError("보고 수집함이 받지 않았습니다")


def _send_pending(rows, mark, post, limit):
    """mark 칸이 빈 것을 post 로 보낸다 (하루 SEND_PER_DAY 건까지). 보낸 건수"""
    n = 0
    today = datetime.date.today().isoformat()
    used = sum(1 for r in rows if str(r.get(mark, "")).startswith(today))
    try:
        for r in [r for r in rows if not r.get(mark)][:max(0, min(limit, SEND_PER_DAY - used))]:
            post(r)
            r[mark] = datetime.datetime.now().isoformat(timespec="seconds")
            n += 1
            _write(rows)
    except (Exception, SystemExit):
        pass
    return n


def flush(limit=5):
    """아직 못 보낸 것을 보낸다. 접수함에 보낸 건수를 돌려준다. 어떤 경우에도 예외를 올리지 않는다."""
    n = 0
    try:
        if not _may_send():
            return 0
        with _LOCK:
            rows = _read()
            n = _send_pending(rows, "sent_at", _post, limit)
            if REPORT_URL and report_allowed():
                _send_pending(rows, "dev_sent_at", _post_dev, limit)
    except (Exception, SystemExit):
        pass
    return n


def record(stage, text, kind="자동오류", send=True):
    """한 건 남긴다. 같은 단계의 같은 글은 24시간 안에 한 번만. 남겼으면 True. 어떤 경우에도 예외를 올리지 않는다."""
    try:
        stage = stage if stage in feedback.STAGES else "기타"
        text = scrub(text)
        if len(text) < 2:
            return False
        now = datetime.datetime.now()
        with _LOCK:
            rows = _read()
            since = (now - datetime.timedelta(hours=24)).isoformat(timespec="seconds")
            if any(r.get("text") == text and r.get("stage") == stage and r.get("time", "") >= since for r in rows):
                return False
            rows.append({"time": now.isoformat(timespec="seconds"), "ver": feedback.KIT_VERSION,
                         "stage": stage, "kind": kind, "text": text})
            _write(rows)
        if send and _may_send():
            threading.Thread(target=flush).start()          # 화면이 멈추지 않게 따로 보낸다 (끝날 때까지 기다려 준다)
        return True
    except (Exception, SystemExit):
        return False


def _script():
    return Path(sys.argv[0] or "?").name


def describe(etype, value, tb):
    """오류 한 건을 «어느 파일 몇 번째 줄에서 무슨 오류» 한 줄로"""
    frames = traceback.extract_tb(tb) if tb else []
    ours = [f for f in frames if Path(f.filename).resolve().parent in (HERE, HERE / "쿨메신저")]
    last = (ours or frames or [None])[-1]
    where = f" @ {Path(last.filename).name}:{last.lineno} {last.name}" if last else ""
    msg = "" if _bare else f": {str(value)[:200]}"
    return f"{_script()} {getattr(etype, '__name__', etype)}{msg}{where}"


def install(stage, bare=False):
    """잡지 못한 오류가 나면 남기고, 원래대로 화면에도 보여 준다"""
    global _bare
    _bare = bare
    old_hook, old_thook = sys.excepthook, threading.excepthook

    def hook(etype, value, tb):
        if not issubclass(etype, KeyboardInterrupt):
            record(stage, describe(etype, value, tb))
        old_hook(etype, value, tb)

    def thook(a):
        if not issubclass(a.exc_type, (KeyboardInterrupt, SystemExit)):
            record(stage, describe(a.exc_type, a.exc_value, a.exc_traceback))
        old_thook(a)

    sys.excepthook, threading.excepthook = hook, thook


def tk_hook(stage):
    """창(tkinter)의 단추에서 난 오류: root.report_callback_exception 에 건다 (검은 창이 없으면 아무 흔적이 없던 것)"""
    def report(etype, value, tb):
        record(stage, describe(etype, value, tb))
        if sys.stderr is not None:
            traceback.print_exception(etype, value, tb)
    return report


class _Tail:
    """화면에 찍는 글의 마지막 몇 줄을 기억해 둔다 (실패로 끝났을 때 까닭을 남기려고)"""

    def __init__(self, stream):
        self._s = stream
        self.lines = collections.deque(maxlen=3)

    def write(self, t):
        try:
            self.lines.extend(x.strip() for x in str(t).splitlines() if x.strip())
        except Exception:
            pass
        return self._s.write(t)

    def __getattr__(self, name):
        return getattr(self._s, name)


def run(stage, fn, *args, bare=False):
    """프로그램 시작점을 감싼다: 멈추거나(예외), 까닭을 말하며 끝내거나(sys.exit), 실패 코드로 끝나면 남긴다"""
    install(stage, bare)
    tail = None
    if sys.stdout is not None and not bare:
        sys.stdout = tail = _Tail(sys.stdout)
    try:
        code = fn(*args)
        if isinstance(code, int) and not isinstance(code, bool) and code != 0:
            record(stage, f"{_script()} 실패로 끝남({code}): " + " / ".join(tail.lines if tail else []), kind="막힘")
        return code
    except SystemExit as e:
        if isinstance(e.code, str):
            record(stage, f"{_script()} 멈춤" + ("" if bare else f": {e.code}"), kind="막힘")
        raise


def selftest():
    import tempfile
    global LOG, CONFIG_DIR
    keep = LOG, CONFIG_DIR, sys.stdout, sys.excepthook, threading.excepthook
    bad = []
    try:
        with tempfile.TemporaryDirectory() as d:
            CONFIG_DIR, LOG = Path(d), Path(d) / "order_errors.jsonl"
            s = scrub(r"C:\Users\kim\학교 폴더\키트\order_pay.py 에서 010-1234-5678 홍길동 선생님 '아주 긴 품명 크린백 삼백매 묶음 상품' 45,000원 261219-001")
            for w in ("kim", "학교 폴더", "010-1234", "홍길동", "크린백", "45,000", "261219-001"):
                if w in s:
                    bad.append("가리기: " + w)
            if "order_pay.py" not in s:
                bad.append("파일 이름이 지워짐")
            if not record("검증", "같은 오류", send=False) or record("검증", "같은 오류", send=False):
                bad.append("같은 글 두 번")
            if _may_send():
                bad.append("임시 폴더에서 보내려 함")
            set_report(False)
            off = report_allowed()
            set_report(True)
            if off or not report_allowed():
                bad.append("자동 보고 끄기")
            got = []
            rows = _read()
            if _send_pending(rows, "dev_sent_at", got.append, 5) != 1 or _send_pending(rows, "dev_sent_at", got.append, 5) != 0:
                bad.append("개발자 보고 한 번만")

            def stop():
                sys.exit("장바구니에서 찾지 못했습니다")

            def fail():
                print("주문서를 열지 못했습니다")
                return 1

            def boom():
                raise ValueError("시험")

            for fn in (stop, fail, boom):
                try:
                    run("결제준비", fn)
                except SystemExit:
                    pass
                except ValueError:
                    record("결제준비", describe(*sys.exc_info()), send=False)
                sys.stdout = keep[2]
            texts = " || ".join(r["text"] for r in _read())
            for w in ("장바구니에서 찾지 못했습니다", "주문서를 열지 못했습니다", "ValueError", "order_errors.py:"):
                if w not in texts:
                    bad.append("안 남음: " + w)
            install("결제", bare=True)
            try:
                raise ValueError("비밀 123456")
            except ValueError:
                one = describe(*sys.exc_info())
            if "비밀" in one or "ValueError" not in one:
                bad.append("bare 모드")
    finally:
        global _bare
        LOG, CONFIG_DIR, sys.stdout, sys.excepthook, threading.excepthook = keep
        _bare = False
    print("통과" if not bad else f"실패: {bad}")
    return 0 if not bad else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("명령", nargs="?", choices=["기록", "보기"])
    ap.add_argument("--단계", default="기타", choices=feedback.STAGES)
    ap.add_argument("--내용", default="")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.명령 == "기록":
        if len(a.내용.strip()) < 5:
            print("--내용 에 무엇이 어떻게 됐는지 한두 문장으로 적어 주세요.")
            return 2
        new = record(a.단계, a.내용, kind="AI기록", send=False)
        n = flush()
        print(("남겼습니다." if new else "같은 내용이 이미 남아 있습니다.") + (f" 접수함에 {n}건 보냈습니다." if n else ""))
        return 0
    if a.명령 == "보기":
        rows = _read()
        print(f"이 PC에 남은 오류 {len(rows)}건")
        for r in rows[-30:]:
            print(f"- [{r['time']}] {r['stage']}/{r['kind']}{'' if r.get('sent_at') else ' (아직 안 보냄)'}: {r['text']}")
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
