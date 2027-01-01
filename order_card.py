# -*- coding: utf-8 -*-
r"""결제 승인 요청 «요약 카드» 이미지(PNG, 작은 용량)를 만든다. 쿨메신저 쪽지에 참고용으로 붙인다.

  .\.venv\Scripts\python.exe -X utf8 order_card.py --예시        모의 데이터로 카드를 만들어 경로를 알려 준다
  (order_notify.py 가 --카드 옵션으로 이 함수를 부른다)

카드에는 품의자·품의명·접수번호·구매처·금액·품의금액·견적서 금액·서류 검증 결과만 넣는다.
확인코드·이름·전화번호·카드 정보는 넣지 않는다. 승인 판단은 늘 «텍스트 답장» 으로만 한다 — 카드는 보기 편하게 하는 보조일 뿐이다.
"""
import sys
import tempfile
import time
from pathlib import Path

W, H = 640, 360
FONTS = [r"C:\Windows\Fonts\malgunbd.ttf", r"C:\Windows\Fonts\malgun.ttf"]
NAVY, GRAY, LINE, OK, WARN, BG = "#1F3A5F", "#5B6573", "#D9DEE5", "#1E8E5A", "#C77700", "#FFFFFF"


def _font(size, bold=False):
    from PIL import ImageFont
    for p in (FONTS if bold else FONTS[::-1]):
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _won(v):
    return f"{int(v):,}원" if v not in (None, "") else "-"


def _fit(d, text, font, width):
    """글자가 칸을 넘으면 …로 줄인다."""
    text = str(text or "")
    while text and d.textlength(text, font=font) > width:
        text = text[:-2] + "…" if not text.endswith("…") else text[:-2] + "…"
        if len(text) <= 1:
            break
    return text


def make_card(no, amount, mall_name, row=None, requester=None, out_dir=None):
    """요약 카드 PNG 를 만들어 경로(문자열)를 돌려준다. 못 만들면 None. requester = 접수한 선생님 이름(품의자)."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    row = row or {}
    H2 = 410
    img = Image.new("RGB", (W, H2), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 56], fill=NAVY)
    d.text((24, 12), "결제 승인 요청", font=_font(28, True), fill="white")
    d.text((W - 24, 20), mall_name, font=_font(22, True), fill="white", anchor="ra")
    d.text((24, 74), "품의자", font=_font(18), fill=GRAY)
    d.text((90, 70), _fit(d, requester or "(확인 못 함)", _font(24, True), 210), font=_font(24, True), fill=NAVY)
    d.text((330, 74), "접수번호", font=_font(18), fill=GRAY)
    d.text((412, 70), str(no), font=_font(22, True), fill=NAVY)
    d.text((24, 112), "품의명", font=_font(18), fill=GRAY)
    d.text((90, 108), _fit(d, row.get("title") or "(읽지 못함)", _font(22, True), W - 114), font=_font(22, True), fill="#222222")
    d.line([24, 150, W - 24, 150], fill=LINE, width=2)
    d.text((24, 162), "결제 금액", font=_font(18), fill=GRAY)
    d.text((24, 184), _won(amount), font=_font(52, True), fill=NAVY)
    d.line([24, 262, W - 24, 262], fill=LINE, width=2)
    d.text((24, 276), "품의 금액", font=_font(18), fill=GRAY)
    d.text((24, 300), _won(row.get("cap")), font=_font(26, True), fill="#222222")
    d.text((230, 276), "견적서 금액", font=_font(18), fill=GRAY)
    d.text((230, 300), _won(row.get("total")), font=_font(26, True), fill="#222222")
    verdict = row.get("verdict") or "확인 안 됨"
    kinds = row.get("kinds") or []
    color = OK if verdict == "통과" and not kinds else WARN
    d.text((436, 276), "서류 검증", font=_font(18), fill=GRAY)
    d.text((436, 300), str(verdict), font=_font(26, True), fill=color)
    if kinds:
        d.text((436, 338), "주의: " + ", ".join(map(str, kinds))[:14], font=_font(16), fill=WARN)
    d.rectangle([0, H2 - 40, W, H2], fill="#F2F4F7")
    d.text((24, H2 - 31), "금액을 확인한 뒤, 쪽지 아래의 답장 한 줄로 승인해 주세요.", font=_font(16), fill=GRAY)
    folder = Path(out_dir) if out_dir else Path(tempfile.gettempdir())
    folder.mkdir(parents=True, exist_ok=True)
    if not out_dir:
        for old in folder.glob("결제요청_*.png"):      # 하루 지난 초안 카드(이름이 적힌 그림)는 지운다
            try:
                if time.time() - old.stat().st_mtime > 86400:
                    old.unlink()
            except OSError:
                pass
    path = folder / f"결제요청_{no}.png"
    img.convert("P", palette=Image.ADAPTIVE, colors=32).save(path, optimize=True)
    return str(path)


def main(argv):
    if "--예시" in argv:
        p = make_card("261219-001", 16600, "옥션", {"cap": 19000, "total": 19000, "verdict": "통과", "kinds": ["금액차이"], "title": "3학년 과학 실험 재료 구입"}, requester="홍길동")
        print("만든 카드:", p, f"({Path(p).stat().st_size:,} 바이트)" if p else "")
        return 0
    print(__doc__)
    return 0


if __name__ == "__main__":
    import order_errors
    sys.exit(order_errors.run("기타", main, sys.argv[1:]))
