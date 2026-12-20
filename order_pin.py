# -*- coding: utf-8 -*-
r"""상세 창 «결제 담당자 확인 번호» (선택 사항, 기본은 없음).

  있으면: 현황 판에서 건을 더블클릭할 때 숫자 4~8자리를 물어본다.   없으면: 바로 열린다.
  번호는 «소금 + PBKDF2 해시» 로만 저장한다 (%LOCALAPPDATA%\neis-automation\order_pin.json). 원래 번호는 어디에도 남지 않는다.
  이 번호는 화면 가림용이다 — 결제·승인에는 쓰이지 않는다.

  .\.venv\Scripts\python.exe -X utf8 order_pin.py 설정|확인|지우기|--selftest      (입력은 getpass, 값은 출력하지 않는다)
"""
import getpass
import hashlib
import hmac
import json
import os
import sys
import tempfile
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("NEIS_CONFIG_DIR") or (Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "neis-automation"))
FILE = CONFIG_DIR / "order_pin.json"
ITER = 120_000


def _hash(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, ITER).hex()


def valid_format(pin):
    return isinstance(pin, str) and pin.isdigit() and 4 <= len(pin) <= 8


def has_pin():
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        return bool(d.get("salt") and d.get("hash"))
    except Exception:
        return False


def set_pin(pin):
    if not valid_format(pin):
        raise ValueError("숫자 4~8자리로 정해 주세요.")
    salt = os.urandom(16)
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"salt": salt.hex(), "hash": _hash(pin, salt)}), encoding="utf-8")
    tmp.replace(FILE)


def check_pin(pin):
    """번호가 없으면 항상 True (기본 = 번호 없이 열림)."""
    if not has_pin():
        return True
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        return hmac.compare_digest(_hash(str(pin), bytes.fromhex(d["salt"])), d["hash"])
    except Exception:
        return False


def clear_pin():
    try:
        FILE.unlink()
    except FileNotFoundError:
        pass


def selftest():
    global FILE
    old = FILE
    with tempfile.TemporaryDirectory() as t:
        FILE = Path(t) / "order_pin.json"
        assert not has_pin() and check_pin("anything"), "번호가 없으면 열려야 함"
        for bad in ("12", "abcd", "123456789", ""):
            try:
                set_pin(bad); raise SystemExit(f"잘못된 번호가 저장됨: {bad!r}")
            except ValueError:
                pass
        set_pin("2468")
        assert has_pin() and check_pin("2468") and not check_pin("1357") and not check_pin("")
        assert "2468" not in FILE.read_text(encoding="utf-8"), "원래 번호가 파일에 남음"
        clear_pin()
        assert not has_pin() and check_pin("x")
    FILE = old
    print("order_pin selftest OK")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "확인"
    if cmd == "--selftest":
        selftest()
    elif cmd == "설정":
        a, b = getpass.getpass("새 번호(숫자 4~8자리): "), getpass.getpass("한 번 더: ")
        if a != b:
            sys.exit("두 번이 달라 저장하지 않았습니다. 잘못하신 게 아닙니다. 다시 해 주세요.")
        set_pin(a); print("저장했습니다.")
    elif cmd == "지우기":
        clear_pin(); print("번호를 지웠습니다 (이제 번호 없이 열립니다).")
    else:
        print("번호 설정됨" if has_pin() else "번호 없음 (기본)")
