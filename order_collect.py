r"""접수함(구글 앱스크립트)에서 새 접수를 받아 order_verify 로 검증하고, 결과를 접수함 시트에 적는다.

  .\.venv\Scripts\python.exe -X utf8 order_collect.py setup     처음 한 번: 접수 주소와 «결제용 컴퓨터 열쇠» 를 넣는다 (열쇠는 keyring 에만 저장)
  .\.venv\Scripts\python.exe -X utf8 order_collect.py           새 접수(상태 «접수») 검증 → 시트에 «검증통과»/«반려» 적기
  .\.venv\Scripts\python.exe -X utf8 order_collect.py --list    대기 목록만 보기 (이름·전화는 가려서)
  --ai                                                        물품 짝짓기에 Claude 를 쓴다 (키가 keyring 에 있을 때)

개인정보 규칙: PDF 는 임시 폴더에 받아 검증 직후 지운다. 이름·전화번호는 화면에 찍지 않는다.
결제 단계(order_pay)는 «검증통과» 인 건만 다룬다.
"""
import base64
import getpass
import json
import os
import shutil
import ssl
import sys
import tempfile
import urllib.request
from pathlib import Path

import keyring

import order_verify

SERVICE, KEYNAME = "neis-automation", "order_inbox_key"
CFG = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "neis-automation" / "order_collect.json"


def _cfg():
    if not CFG.exists():
        sys.exit("먼저 `order_collect.py setup` 으로 접수 주소와 열쇠를 넣어 주세요.")
    return json.loads(CFG.read_text(encoding="utf-8"))["url"], keyring.get_password(SERVICE, KEYNAME)


def _ctx():
    # 파이썬 3.13 의 엄격 검사(VERIFY_X509_STRICT)는 보안 프로그램이 끼어 있는 PC 에서 «Missing Authority Key Identifier» 로 실패한다.
    # 인증서 검증 자체는 그대로 켜 둔 채 이 엄격 검사만 끈다.
    c = ssl.create_default_context()
    c.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return c


def call(**req):
    url, key = _cfg()
    body = json.dumps({"key": key, **req}).encode("utf-8")
    r = urllib.request.Request(url, data=body, headers={"Content-Type": "text/plain;charset=utf-8"})
    with urllib.request.urlopen(r, timeout=120, context=_ctx()) as resp:      # 앱스크립트는 302 로 넘기는데 urllib 이 따라간다
        out = json.loads(resp.read().decode("utf-8"))
    if not out.get("ok"):
        raise RuntimeError(out.get("error", "알 수 없는 오류"))
    return out


def setup():
    url = input("접수 주소(…/exec 로 끝나는 주소): ").strip()
    key = getpass.getpass("결제용 컴퓨터 열쇠(시트 «설정» B2 칸, 입력은 안 보입니다): ").strip()
    CFG.parent.mkdir(parents=True, exist_ok=True)
    CFG.write_text(json.dumps({"url": url}), encoding="utf-8")
    keyring.set_password(SERVICE, KEYNAME, key)
    call(action="list")
    print("연결 확인 완료")


def main(argv):
    if argv[:1] == ["setup"]:
        return setup()
    items = call(action="list")["list"]
    todo = [x for x in items if x["status"] == "접수"]
    print(f"대기 {len(todo)}건 (검증 통과해 결제 대기 {len(items) - len(todo)}건)")
    if "--list" in argv:
        for x in items:
            print(f"  {x['no']} {x['time']} {x['status']}")
        return
    tmp = Path(tempfile.mkdtemp(prefix="order_"))
    results = []
    try:
        for x in todo:
            files = {}
            for kind, ext in (("punui", "pdf"), ("quote", "pdf"), ("quote2", "xls")):
                try:
                    data = call(action="file", no=x["no"], kind=kind)["data"]
                except RuntimeError:
                    if kind == "punui":
                        raise
                    continue                                   # 견적서는 11번가·옥션 중 한쪽만 올릴 수도 있다
                p = tmp / f"{x['no']}_{kind}.{ext}"
                p.write_bytes(base64.b64decode(data))
                files[kind] = str(p)
            quotes = [files[k] for k in ("quote", "quote2") if k in files]
            try:
                r, _, _ = order_verify.verify(files["punui"], quotes, use_ai="--ai" in argv)
                ok = r["판정"] != order_verify.ROW_BAD
                note = "; ".join(r["반려사유"]) if not ok else ("확인: " + "; ".join(r["주의"])[:400] if r["주의"] else "")
            except Exception as e:                               # 읽을 수 없는 PDF 등
                ok, note = False, f"PDF 를 읽지 못했습니다 ({type(e).__name__})"
            status = ("검증통과" if r["판정"] == order_verify.ROW_OK else "확인필요") if ok else "반려"
            call(action="status", no=x["no"], status=status, note=note)
            results.append({"접수번호": x["no"], "상태": status, "사유": note})
            print(f"  {x['no']} → {status}" + (f" — {note[:80]}" if note else ""))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("RESULT_JSON=" + json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1:])
