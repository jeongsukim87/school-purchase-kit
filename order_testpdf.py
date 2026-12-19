"""시험용 11번가 견적서와 지출품의서 PDF를 만든다."""

import argparse
import json
import sys
import time
from pathlib import Path

import pymupdf


FONT_PATH = r"C:\Windows\Fonts\malgun.ttf"
FONT_NAME = "Malgun"
LEFT = 36
BOTTOM = 788
FONT_SIZE = 10
LINE_HEIGHT = 14
PADDING = 7
INK = (0.12, 0.16, 0.22)


def _wrap(value, width, font):
    lines = []
    line = ""
    for word in str(value).split():
        candidate = f"{line} {word}" if line else word
        if font.text_length(candidate, fontsize=FONT_SIZE) <= width:
            line = candidate
            continue
        if line:
            lines.append(line)
        line = ""
        for char in word:
            if font.text_length(line + char, fontsize=FONT_SIZE) > width:
                lines.append(line)
                line = ""
            line += char
    return lines + [line]


def _prepare_row(values, widths, font):
    cells = [_wrap(value, width - 2 * PADDING, font)
             for value, width in zip(values, widths, strict=True)]
    height = 2 * PADDING + LINE_HEIGHT * max(map(len, cells))
    return cells, height


def _draw_row(page, top, widths, row, shaded=False):
    cells, height = row
    left = LEFT
    for width, lines in zip(widths, cells, strict=True):
        rect = pymupdf.Rect(left, top, left + width, top + height)
        page.draw_rect(rect, color=(0.49, 0.54, 0.62), width=0.5,
                       fill=(0.94, 0.96, 0.98) if shaded else None)
        for index, line in enumerate(lines):
            if line:
                page.insert_text((left + PADDING, top + PADDING + FONT_SIZE
                                  + index * LINE_HEIGHT), line,
                                 fontname=FONT_NAME, fontsize=FONT_SIZE, color=INK)
        left += width
    return top + height


def _draw_table(page, top, widths, rows, font):
    for index, values in enumerate(rows):
        top = _draw_row(page, top, widths, _prepare_row(values, widths, font),
                        shaded=index == 0)
    return top


def _new_page(doc, title):
    page = doc.new_page(width=595, height=842)
    page.insert_font(fontname=FONT_NAME, fontfile=FONT_PATH)
    page.insert_text((LEFT, 57), title, fontname=FONT_NAME, fontsize=24, color=INK)
    page.insert_text((LEFT, 77), f"시험용  /  {page.number + 1}쪽",
                     fontname=FONT_NAME, fontsize=10, color=INK)
    return page


def _draw_items(doc, page, top, title, widths, header, values, total, font,
                footer_height=0):
    header = _prepare_row(header, widths, font)
    total = _prepare_row(total, widths, font)
    limit = BOTTOM - total[1] - footer_height
    top = _draw_row(page, top, widths, header, shaded=True)
    for values_row in values:
        row = _prepare_row(values_row, widths, font)
        if top + row[1] > limit:
            page = _new_page(doc, title)
            top = _draw_row(page, 100, widths, header, shaded=True)
        if top + row[1] > limit:
            raise ValueError("한 페이지에 들어가지 않는 품목 행이 있습니다.")
        top = _draw_row(page, top, widths, row)
    return page, _draw_row(page, top, widths, total, shaded=True)


def make_quote_pdf(data, path):
    """품목 표와 마지막 쪽의 견적 합계를 그린다."""
    title = "11번가 견적서"
    widths = (38, 83, 206, 42, 70, 84)
    header = ("No", "상품번호", "상품명", "수량", "단가", "금액")
    rows = [(line["번호"], line["상품번호"], line["이름"], line["수량"],
             f'{line["단가"]:,}', f'{line["금액"]:,}') for line in data["줄"]]
    total = ("합계", "", "", "", "", f'{data["합계"]:,}')
    summary = (("배송비(선결제)", f'{data["배송비"]:,}원'),
               ("총합계", f'{data["총합계"]:,}원'))
    summary_widths = (122, 120)
    font = pymupdf.Font(fontfile=FONT_PATH)
    gap = 18
    footer_height = gap + sum(_prepare_row(row, summary_widths, font)[1]
                              for row in summary)
    with pymupdf.open() as doc:
        page = _new_page(doc, title)
        page, top = _draw_items(doc, page, 100, title, widths, header, rows,
                                total, font, footer_height=footer_height)
        _draw_table(page, top + gap, summary_widths, summary, font)
        doc.save(str(path), deflate=True)


def _punui_number(value):
    number = str(value)
    return number if "-" in number else f"1-{number}"


def make_punui_pdf(data, path):
    """품의금액, 가상 결재 내역과 품목 표를 그린다."""
    title = "지출품의서"
    widths = (49, 242, 48, 90, 94)
    header = ("순번", "내용", "수량", "예상단가", "예상금액")
    rows = [(_punui_number(item["순번"]), item["이름"], item["수량"],
             f'{item["단가"]:,}', f'{item["금액"]:,}') for item in data["품목"]]
    total = ("합계", "", "", "", f'{data["합계"]:,}')
    font = pymupdf.Font(fontfile=FONT_PATH)
    with pymupdf.open() as doc:
        page = _new_page(doc, title)
        top = _draw_table(page, 100, (90, 433),
                          (("제목", data["제목"]),
                           ("품의금액", f'{data["품의금액"]:,}원'),
                           ("품의번호", data.get("품의번호") or f"TEST{int(time.time())}")), font)
        top = _draw_table(page, top + 18, (75, 85, 102, 74, 85, 102),
                          (("직위", "이름", "승인일자") * 2,
                           ("담당", "담당자A", "2000-01-01",
                            "검토", "담당자B", "2000-01-02")), font)
        _draw_items(doc, page, top + 18, title, widths, header, rows, total, font)
        doc.save(str(path), deflate=True)


def _read_json(path):
    with path.open(encoding="utf-8-sig") as stream:
        return json.load(stream)


def _row_checks(label, expected, actual, fields):
    checks = [(f"{label} 줄 수", len(expected), len(actual))]
    for field in fields:
        checks.append((f"{label} {field}", [row[field] for row in expected],
                       [row[field] for row in actual]))
    return checks


def selftest():
    # 저장소 안에 import용 캐시 파일을 만들지 않는다.
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        from order_verify import parse_punui, parse_quote
    finally:
        sys.dont_write_bytecode = previous

    import tempfile
    folder = Path(tempfile.mkdtemp(prefix="testpdf_"))
    quote_path = folder / "quote_sample.pdf"
    punui_path = folder / "punui_sample.pdf"
    quote = {   # 가짜 시험 자료 (실제 물품·사람 아님)
        "줄": [{"번호": i + 1, "상품번호": str(9000000000 + i), "이름": n, "수량": q, "금액": a * q, "단가": a}
               for i, (n, q, a) in enumerate([("시험용 색종이 100매", 2, 4800), ("시험용 보드게임 A", 1, 21000),
                                              ("시험용 간식 세트 24입", 3, 12500), ("시험용 파스텔 크레용", 4, 3900)])],
        "배송비": 3000}
    quote["합계"] = sum(x["금액"] for x in quote["줄"])
    quote["총합계"] = quote["합계"] + quote["배송비"]
    items = [{"순번": f"1-{i + 1}", "이름": x["이름"], "수량": x["수량"], "단가": x["단가"], "금액": x["금액"]}
             for i, x in enumerate(quote["줄"])]
    punui = {"제목": "시험용 지출품의", "품목": items, "합계": quote["합계"], "품의금액": quote["총합계"] + 2000}
    make_quote_pdf(quote, quote_path)
    make_punui_pdf(punui, punui_path)
    parsed_quote = parse_quote(quote_path)
    parsed_punui = parse_punui(punui_path)

    fields = ("수량", "단가", "금액")
    checks = _row_checks("견적서", quote["줄"], parsed_quote["줄"], fields)
    checks += [(f"견적서 {key}", quote[key], parsed_quote[key])
               for key in ("합계", "배송비", "총합계")]
    checks += _row_checks("품의서", punui["품목"], parsed_punui["품목"], fields)
    checks += [("품의서 순번", [_punui_number(row["순번"]) for row in punui["품목"]],
                [row["순번"] for row in parsed_punui["품목"]]),
               ("품의서 합계", punui["합계"], parsed_punui["합계"]),
               ("품의서 품의금액", punui["품의금액"], parsed_punui["품의금액"]),
               ("품의서 미결재", 0, parsed_punui["미결재"])]
    passed = True
    for label, expected, actual in checks:
        if expected == actual:
            print(f"{label} 일치 ({actual})")
        else:
            print(f"{label} 불일치 (입력 {expected}, PDF {actual})")
            passed = False
    print("통과" if passed else "실패")
    return 0 if passed else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("selftest")
    generators = {"quote": make_quote_pdf, "punui": make_punui_pdf}
    for command in generators:
        generate = commands.add_parser(command)
        generate.add_argument("in_json", type=Path)
        generate.add_argument("out_pdf", type=Path)
    args = parser.parse_args()
    if args.command == "selftest":
        return selftest()
    generators[args.command](_read_json(args.in_json), args.out_pdf)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
