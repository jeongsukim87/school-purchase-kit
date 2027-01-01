# -*- coding: utf-8 -*-
r"""키트를 쓰다가 알게 된 문제·불편·배운 점을 개발자에게 보낸다 (비공개 접수함의 «피드백» 시트로 간다).

  .\.venv\Scripts\python.exe -X utf8 feedback.py 보내기 --단계 검증 --종류 오류 --내용 "연락처 칸이 비었을 때 멈춥니다"
  .\.venv\Scripts\python.exe -X utf8 feedback.py 모아보기              (개발자용: 아직 안 읽은 피드백 보기)
  .\.venv\Scripts\python.exe -X utf8 feedback.py 모아보기 --확인표시    (읽은 것에 «확인» 표시)
  .\.venv\Scripts\python.exe -X utf8 feedback.py --selftest

지켜야 할 것
  - 이름·전화번호·접수번호·확인코드·품명·금액·학교·인증서는 쓰지 않는다. 쓰더라도 아래에서 한 번 가리고,
    접수함 서버가 또 한 번 가린다. 그래도 선생님이 «보낼 내용» 을 눈으로 보고 y 를 눌러야만 간다.
  - «보내기» 는 선생님이 앉아 있는 CMD 창에서만 된다 (AI 가 대신 y 를 누를 수 없다).
"""
import argparse
import json
import re
import sys

KIT_VERSION = "2026-12-26-2판"      # 뒤의 «판» 이 없으면 시트가 날짜로 바꿔 버린다
STAGES = ["접수", "검증", "승인", "결제준비", "결제", "서류발송", "설치", "안내문서", "기타"]
KINDS = ["오류", "불편", "제안", "배운점"]

_PATTERNS = [
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[메일]"),
    (re.compile(r"\d{6}-\d{3}"), "[접수번호]"),
    (re.compile(r"\d{12,}"), "[숫자]"),
    (re.compile(r"0\d{1,2}[-.\s]?\d{3,4}[-.\s]?\d{4}"), "[전화]"),
    (re.compile(r"(?i)[a-z]:\\users\\[^\\\s]+"), r"C:\\Users\\[사용자]"),
    (re.compile(r"https?://\S+"), "[주소]"),
    (re.compile(r"(?<=확인코드)\s*[:=]?\s*\d{4}"), " [코드]"),
    (re.compile(r"[가-힣]{2,4}\s?(?:선생님|쌤|님|담당자)"), "[이름]"),
    (re.compile(r"\d{5,}"), "[숫자]"),
    (re.compile(r"[\d,]{4,}\s*원"), "[금액]"),
]


def clean(text, extra=()):
    s = str(text or "")
    for w in extra:
        if w:
            s = s.replace(w, "[이름]")
    for rx, rep in _PATTERNS:
        s = rx.sub(rep, s)
    return re.sub(r"\s+", " ", s).strip()[:600]


def _approvers():
    try:
        import order_guard
        c = order_guard._cfg()
        return sorted((c.get(k) or "" for k in ("approver", "approver2")), key=len, reverse=True)      # 긴 이름부터 가린다
    except Exception:
        return []


def _real_console():
    """키보드가 달린 진짜 콘솔 창인가 (파이프·NUL 로 답을 미리 넣어 주는 것을 막는다)"""
    try:
        import ctypes
        k = ctypes.windll.kernel32
        mode = ctypes.c_uint()
        return bool(sys.stdin.isatty() and k.GetConsoleMode(k.GetStdHandle(-10), ctypes.byref(mode)))
    except Exception:
        return False


def send(a):
    stage = a.단계 if a.단계 in STAGES else "기타"
    text = clean(a.내용, _approvers())
    if len(text) < 5:
        sys.exit("내용이 너무 짧습니다. 무엇이 어떻게 됐는지 한두 문장으로 적어 주세요.")
    print("\n보낼 내용 (개인정보는 가렸습니다)")
    print(f"  키트 버전: {KIT_VERSION}\n  단계: {stage}\n  종류: {a.종류}\n  내용: {text}\n")
    if not _real_console():
        sys.exit("이 명령은 선생님이 직접 연 CMD 창에서만 보낼 수 있습니다. (AI 가 대신 보내지 못하게 막아 둔 것입니다)")
    if input("이대로 개발자에게 보낼까요? 이름·전화·품명이 보이면 n 을 누르세요 [y/N]: ").strip().lower() != "y":
        print("보내지 않았습니다.")
        return 0
    import order_collect
    order_collect.call(action="feedback", ver=KIT_VERSION, stage=stage, kind=a.종류, text=text)
    print("보냈습니다. 고맙습니다.")
    return 0


def collect(a):
    import order_collect
    items = order_collect.call(action="feedback_list")["list"]
    print(f"안 읽은 피드백 {len(items)}건")
    for x in items:
        print(f"- [{x['time']}] v{x['ver']} {x['stage']}/{x['kind']}: {x['text']}")
    if a.확인표시 and items:
        order_collect.call(action="feedback_mark", rows=[x["row"] for x in items])
        print("읽은 것으로 표시했습니다.")
    return 0


def selftest():
    t = ("261219-001 건에서 홍길동 선생님 010-1234-5678 로 연락, 확인코드 4821, 금액 45,000원, "
         "메일 a.b@school.go.kr, C:\\Users\\kim\\kit, https://x.y/z, 주문번호 20261219123456 문제")
    c = clean(t, ["담당자A"])
    bad = ["261219-001", "홍길동", "010-1234", "4821", "45,000", "a.b@", "kim", "https", "20261219123456"]
    left = [b for b in bad if b in c]
    print(c)
    print("통과" if not left else f"실패: {left}")
    ok = not left and clean("검증 단계에서 단가 초과가 확인필요로 나왔습니다") == "검증 단계에서 단가 초과가 확인필요로 나왔습니다"
    print("보통 문장은 그대로", "통과" if ok else "실패")
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("명령", nargs="?", choices=["보내기", "모아보기"])
    ap.add_argument("--단계", default="기타", choices=STAGES)
    ap.add_argument("--종류", default="오류", choices=KINDS)
    ap.add_argument("--내용", default="")
    ap.add_argument("--확인표시", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if a.명령 == "보내기":
        return send(a)
    if a.명령 == "모아보기":
        return collect(a)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
