# -*- coding: utf-8 -*-
r"""결제창(ISP) 인증서 비밀번호를 이 PC 의 keyring(윈도우 자격 증명)에만 보관한다 — 나이스 인증서와 같은 방식.

  .\.venv\Scripts\python.exe -X utf8 order_secret.py 저장     비밀번호를 (글자가 안 보이게) 직접 입력해 보관
  .\.venv\Scripts\python.exe -X utf8 order_secret.py 확인     보관돼 있는지만 알려 준다 (값은 절대 보여 주지 않는다)
  .\.venv\Scripts\python.exe -X utf8 order_secret.py 삭제     보관된 비밀번호를 지운다
  .\.venv\Scripts\python.exe -X utf8 order_secret.py --selftest

비밀번호는 코드·설정 파일·대화·로그 어디에도 남기지 않는다. AI(클로드·안티·코덱스)에게 알려 주지 말고
이 창이나 위젯의 «결제 비밀번호 저장…» 칸에 선생님이 직접 넣는다.
"""
import getpass
import sys

import keyring

SERVICE = "kit-order-pay"
USER = "isp-cert-password"


def save(pw):
    if not pw:
        raise ValueError("비밀번호가 비어 있습니다")
    keyring.set_password(SERVICE, USER, pw)


def get():
    try:
        return keyring.get_password(SERVICE, USER)
    except Exception:
        return None


def exists():
    return bool(get())


def delete():
    try:
        keyring.delete_password(SERVICE, USER)
        return True
    except Exception:
        return False


def selftest():
    store = {}

    class Fake:
        @staticmethod
        def set_password(s, u, p): store[(s, u)] = p

        @staticmethod
        def get_password(s, u): return store.get((s, u))

        @staticmethod
        def delete_password(s, u):
            if (s, u) not in store:
                raise KeyError
            del store[(s, u)]
    global keyring
    real, keyring = keyring, Fake
    try:
        assert not exists() and get() is None
        save("pw-테스트")
        assert exists() and get() == "pw-테스트"
        try:
            save("")
            assert False
        except ValueError:
            pass
        assert delete() and not exists() and not delete()
    finally:
        keyring = real
    print("결제 비밀번호 보관 자체 시험 통과")


def main():
    if "--selftest" in sys.argv:
        return selftest()
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "저장":
        a = getpass.getpass("결제창 인증서 비밀번호 (글자가 안 보입니다): ")
        b = getpass.getpass("한 번 더: ")
        if not a or a != b:
            print("두 번 입력한 값이 다르거나 비어 있어 저장하지 않았습니다.")
            return 1
        save(a)
        print("✓ 저장했습니다 (이 PC 의 윈도우 자격 증명에만 보관됩니다).")
        return 0
    if cmd == "확인":
        print("저장되어 있습니다 ✅" if exists() else "저장된 비밀번호가 없습니다.")
        return 0 if exists() else 1
    if cmd == "삭제":
        print("지웠습니다." if delete() else "지울 비밀번호가 없었습니다.")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    import order_errors
    sys.exit(order_errors.run("설치", main, bare=True))
