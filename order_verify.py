# -*- coding: utf-8 -*-
"""지출품의서 PDF ↔ 11번가 견적서 PDF 대조 (읽기 전용. 11번가에 접속하지 않는다).

  .\\.venv\\Scripts\\python.exe -X utf8 order_verify.py <품의서.pdf> <견적서> [<견적서2>] [--ai]   (견적서: 11번가 PDF·옥션 .xls)
  .\\.venv\\Scripts\\python.exe -X utf8 order_verify.py --selftest

통과 조건 (숫자는 전부 코드가 비교한다. AI 는 «같은 물품인지 짝짓기» 에만 쓴다):
  1. 견적서의 모든 줄이 품의 품목 중 하나와 짝지어진다
  2. 단위가 같은 견적 줄의 결제단가(금액÷수량) ≤ 품의 예상단가
  3. 같은 품의 품목에 짝지어진 견적 줄의 수량 합(단위가 같은 줄만) ≤ 품의 수량
  4. 품의 품목에 짝지어진 견적 줄의 금액 합 ≤ 해당 품의 품목 금액
  5. 견적서 총합계 ≤ 품의금액
  주의(반려는 아님): 품의에 있는데 견적에 없는 품목 · 결재 승인일자가 빈 칸 · 짝짓기 확신이 낮음
  결재 완료 확인: 결재선 마지막 결재자의 승인일자가 있어야 한다. 결재란·품목 표는 몇 쪽으로 나뉘어도 이어서 읽고,
                 PDF 아래의 «1/2» 쪽 표시와 실제 쪽 수가 다르면(빠진 쪽) 확인필요

--ai : 짝짓기를 Claude 에게 시킨다. 키는 keyring('neis-automation','anthropic_api_key') 에서만 읽는다.
       품명·수량·단가만 보낸다 (이름·연락처·학교명·품의번호는 보내지 않는다). 키가 없으면 문자열 비교로 대신한다.

마지막 줄 RESULT_JSON= : {판정, 반려사유[], 주의[], 짝[]}   (개인정보는 담지 않는다)
"""
import difflib
import json
import re
from html.parser import HTMLParser
import sys
from pathlib import Path

import pymupdf

ROW_OK, ROW_WARN, ROW_BAD = "통과", "주의", "반려"


# ───────────────────────── PDF 읽기 ─────────────────────────
def _num(s):
    """'7,700' '5,160원' '￦22,800' → int. 숫자가 없으면 None."""
    if s is None:
        return None
    d = re.sub(r"[^\d]", "", re.sub(r"(?<=\d)\.0+(?!\d)", "", str(s)))      # «2.0», «1,000.00» 의 소수점 아래 0은 뗀다
    return int(d) if d else None


def _is_ship(name):
    """배송비만 적힌 줄인가. «복사용지(배송비포함)» 처럼 물품 이름에 배송비가 붙은 줄은 물품이다."""
    return "배송비" in name and not re.sub(r"배송비|착불|선불|선결제|택배|추가|기본|합계|무료|일체|일괄|물품|상품|도서산간|제주|11번가|옥션|및|등|[\W\d_]", "", name)


def _clean(s):
    return re.sub(r"\s+", " ", (s or "").replace("\n", " ")).strip()


def _tables(pdf):
    """쪽 순서대로 표마다 줄 목록을 돌려준다.
    11번가 견적서처럼 맨 오른쪽 칸의 오른쪽 테두리가 없는 표는 그 칸이 빈 칸(None)으로 읽힌다(2026-12-19 실측: 줄별 금액이 0 으로 읽힘).
    그런 줄은 그 자리의 글자를 직접 읽어 채운다 (숫자 모양일 때만)."""
    out = []
    with pymupdf.open(str(pdf)) as doc:                  # 닫지 않으면 윈도우에서 임시 PDF 를 지우지 못한다
        for page in doc:
            for t in page.find_tables().tables:
                rows = t.extract()
                try:
                    col = t.rows[0].cells[-1]
                    for ri, row in enumerate(t.rows):
                        if col and ri < len(rows) and rows[ri] and rows[ri][-1] is None and row.cells and row.cells[-1] is None:
                            clip = pymupdf.Rect(col[0] - 1, row.bbox[1], min(col[2] + 40, page.rect.width), row.bbox[3])
                            txt = page.get_text("text", clip=clip).strip()
                            if re.fullmatch(r"[￦₩]?\s*[\d,]+\s*원?", txt):
                                rows[ri][-1] = txt
                except Exception:
                    pass
                out.append(rows)
    return out


def page_marks(pdf):
    """PDF 아래쪽의 «1/2» 같은 쪽 표시를 읽는다 → (표시된 전체 쪽 수 또는 None, 표시된 쪽 번호들, 실제 쪽 수)"""
    nums, totals = [], set()
    with pymupdf.open(str(pdf)) as doc:
        pages = len(doc)
        for pg in doc:
            for b in pg.get_text("blocks"):
                if b[1] > pg.rect.height * 0.85:
                    m = re.search(r"(?<![\d./:-])(\d{1,3})\s*/\s*(\d{1,3})(?![\d./:-])", b[4])
                    if m:
                        nums.append(int(m.group(1)))
                        totals.add(int(m.group(2)))
                        break
    total = totals.pop() if len(totals) == 1 else None
    return total, nums, pages


def parse_punui(pdf):
    """지출 품의서 → {품의금액, 품목[{순번,이름,수량,단가,금액}], 합계, 미결재}"""
    res = {"품의금액": None, "품목": [], "합계": None, "미결재": 0,
           "결재행": 0, "최종결재일": None, "품의번호": None, "품의명": None, "쪽수": None, "표시쪽수": None, "쪽번호": []}
    ci, ncols = None, None   # 품목 표의 열 위치. 제목 줄이 있는 쪽에서 읽어 두고, 제목 없이 이어지는 쪽에서도 같은 열로 읽는다
    appr_n = None            # 결재란 «직위·이름·승인일자» 제목 줄의 칸 수. 줄들은 다음 쪽의 제목 없는 표로 이어질 수 있다
    last_front = None        # 결재선(왼쪽) 마지막 결재자의 승인일자 칸
    for rows in _tables(pdf):
        flat = [[_clean(c) for c in r] for r in rows]
        for r in flat:  # 품의금액·품의번호 칸
            for i, c in enumerate(r):
                if c == "품의금액" and i + 1 < len(r) and _num(r[i + 1]) is not None and res["품의금액"] is None:
                    res["품의금액"] = _num(r[i + 1])
                if c == "품의번호" and i + 1 < len(r) and r[i + 1] and res["품의번호"] is None:
                    res["품의번호"] = r[i + 1]
                if c in ("제목", "품의명", "건명") and i + 1 < len(r) and r[i + 1] and res["품의명"] is None:
                    res["품의명"] = r[i + 1][:60]          # 양식마다 이름이 달라 세 가지를 본다. 못 읽으면 None
        # 품목 표 (쪽이 넘어가도 이어서)
        head = next((r for r in flat if "예상단가" in r and "수량" in r), None)
        body = None
        if head:
            ci = {n: head.index(n) for n in ("순번", "내용", "수량", "예상단가", "예상금액")}
            ncols = len(head)
            body = flat[flat.index(head) + 1:]
        elif ci is not None and flat and len(flat[0]) == ncols:
            body = flat
        for r in body or []:
            if len(r) <= max(ci.values()):
                continue
            if re.fullmatch(r"\d+-\d+", r[ci["순번"]] or ""):
                res["품목"].append({"순번": r[ci["순번"]], "이름": r[ci["내용"]],
                                    "수량": _num(r[ci["수량"]]) or 0,
                                    "단가": _num(r[ci["예상단가"]]) or 0,
                                    "금액": _num(r[ci["예상금액"]]) or 0})
            elif r[0].replace(" ", "") == "합계":
                res["합계"] = _num(r[ci["예상금액"]])
        # 결재란 (결재선 왼쪽 · 협조 오른쪽 …): 제목 줄 아래, 다음 쪽까지 이어지는 줄을 모두 본다
        hdr = next((r for r in flat if "승인일자" in r), None)
        if hdr:
            appr_n, appr_rows = len(hdr), flat[flat.index(hdr) + 1:]
        elif appr_n and flat and all(len(r) == appr_n for r in flat):
            appr_rows = flat
        else:
            appr_rows = []     # 중간에 다른 표가 끼어도 결재란 이어 읽기는 끊지 않는다 (칸 수·내용이 맞는 줄만 결재 줄로 센다)
        for r in appr_rows:
            groups = [(r[k], r[k + 1], r[k + 2]) for k in range(0, len(r) - 2, 3)]
            if not any(g[0] or g[1] for g in groups) or any(len(x) > 12 for g in groups for x in g):
                continue            # 빈 줄이거나 결재란이 아닌 표
            res["결재행"] += 1
            for gi, (pos, name, day) in enumerate(groups):
                if not (pos or name):
                    continue
                has = bool(re.search(r"\d{4}-\d{2}-\d{2}", day or ""))
                if not has:
                    res["미결재"] += 1
                if gi == 0:
                    last_front = day if has else None
    res["최종결재일"] = last_front
    res["표시쪽수"], res["쪽번호"], res["쪽수"] = page_marks(pdf)
    return res


def parse_quote(pdf):
    """11번가 견적서 → {줄[{번호,상품번호,이름,수량,금액,단가}], 배송비, 총합계}"""
    res = {"줄": [], "배송비": 0, "총합계": None, "합계": None}
    ci, ncols = None, None   # 제목 줄이 있는 쪽에서 열 위치를 읽어 두고, 제목 없이 이어지는 쪽에서도 쓴다
    for rows in _tables(pdf):
        flat = [[_clean(c) for c in r] for r in rows]
        head = next((r for r in flat if "상품번호" in r), None)
        body = None
        if head:
            ci = {n: next(i for i, c in enumerate(head) if c.startswith(n)) for n in ("No", "상품번호", "상품명", "수", "금액")}
            ncols = len(head)
            body = flat[flat.index(head) + 1:]
        elif ci is not None and flat and len(flat[0]) == ncols:
            body = flat
        if body is not None:
            for r in body:
                if len(r) > max(ci.values()) and r[ci["No"]].isdigit():
                    q = _num(r[ci["수"]]) or 1
                    amt = _num(r[ci["금액"]]) or 0
                    res["줄"].append({"번호": int(r[ci["No"]]), "상품번호": r[ci["상품번호"]],
                                      "이름": r[ci["상품명"]], "수량": q, "금액": amt,
                                      "단가": round(amt / q)})
                elif r and r[0] == "합계":
                    res["합계"] = _num(r[-1])
        for r in flat:
            for i, c in enumerate(r):
                if c.startswith("배송비") and i + 1 < len(r):
                    res["배송비"] += _num(r[i + 1]) or 0
                elif c.startswith("착불배송비") and i + 1 < len(r):
                    res["배송비"] += _num(r[i + 1]) or 0
                elif c == "총합계" and i + 1 < len(r):
                    res["총합계"] = _num(r[i + 1])
    # '배송비(선결제)' 와 '착불배송비' 가 한 줄에 같이 있으면 위 루프가 둘 다 더한다 (의도대로)
    return res


class _TableReader(HTMLParser):
    """옥션 견적서(표 모양 HTML) → 행마다 셀 글자 목록 (+ 견적 아래 «배송비 / 총 구매금액» 줄)"""
    def __init__(self):
        super().__init__()
        self.rows, self.row, self.cell, self.in_cell, self.labels = [], None, None, False, []
        self.label, self.in_label, self.last_label = None, False, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "tr":
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell, self.in_cell = [], True
            self.row.append({"t": "", "cs": int(a.get("colspan", 1) or 1), "rs": int(a.get("rowspan", 1) or 1)})
        elif tag == "span" and "text__label" in (a.get("class") or ""):
            self.in_label, self.label = True, []
        elif tag == "br" and self.in_cell:
            self.cell.append("\n")

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.in_cell:
            self.row[-1]["t"] = "".join(self.cell).strip()
            self.in_cell = False
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None
        elif tag == "span" and self.in_label:
            self.in_label = False
            self.last_label = "".join(self.label).strip()

    def handle_data(self, data):
        if self.in_cell:
            self.cell.append(data)
        if self.in_label:
            self.label.append(data)
        elif self.last_label and data.strip() and re.fullmatch(r"[\d,]+", data.strip()):
            self.labels.append((self.last_label, _num(data)))
            self.last_label = None


def parse_quote_auction(path):
    """옥션 견적서(.xls = 표 모양 HTML) → parse_quote 와 같은 모양. 옵션이 여럿이면 한 줄로 합친다(수량 합, 금액=공급합계)."""
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "cp949"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("옥션 견적서 글자 모양을 읽지 못했습니다")
    if "<table" not in text.lower():
        raise ValueError("옥션 견적서(표 모양 파일)가 아닙니다")
    tr = _TableReader()
    tr.feed(text)
    res = {"줄": [], "배송비": 0, "총합계": None, "합계": None}
    cur = None
    for row in tr.rows:
        t = [c["t"] for c in row]
        if row and row[0]["rs"] >= 1 and t[0].isdigit() and len(row) == 2 and row[1]["cs"] >= 5:   # «NO | 상품명» 줄
            cur = {"번호": int(t[0]), "상품번호": "", "이름": _clean(t[1]), "수량": 0, "금액": 0, "옵션": []}
            res["줄"].append(cur)
        elif cur is not None and len(t) in (3, 6):                                                    # 옵션 줄
            opt = _clean(t[0])
            if len(t) == 6:      # 옵션 | 공급자 | 수량 | 공급가격 | 할인 | 공급합계
                q, tot = _num(t[2]) or 1, _num(t[5]) or 0
            else:                # 옵션 | 수량 | 공급가격  (공급자·할인·합계는 위 줄과 합쳐져 있다)
                q, tot = _num(t[1]) or 1, 0
            cur["수량"] += q
            cur["금액"] += tot
            if opt:
                cur["옵션"].append(opt)
    for ln in res["줄"]:
        if ln["옵션"]:
            ln["이름"] = ln["이름"] + " / " + " / ".join(ln["옵션"])
        del ln["옵션"]
        ln["단가"] = round(ln["금액"] / ln["수량"]) if ln["수량"] else ln["금액"]
    res["합계"] = sum(x["금액"] for x in res["줄"]) if res["줄"] else None
    for k, v in tr.labels:
        if k.startswith("배송비"):
            res["배송비"] += v or 0
        elif "총 구매금액" in k or k.replace(" ", "") == "총구매금액":
            res["총합계"] = v
    if res["총합계"] is None and res["합계"] is not None:
        res["총액누락"] = True
        res["총합계"] = res["합계"] + res["배송비"]
    for ln in res["줄"]:
        ln["몰"] = "옥션"
    return res


def parse_quote_any(path):
    """파일 맨 앞을 보고 11번가(PDF) / 옥션(표 모양 HTML) 을 가려 읽는다"""
    head = Path(path).read_bytes()[:8].lstrip()
    if head.startswith(b"%PDF"):
        q = parse_quote(path)
        for ln in q["줄"]:
            ln["몰"] = "11번가"
        return q
    return parse_quote_auction(path)


def merge_quotes(quotes):
    """견적서가 여러 장(11번가 + 옥션)이면 한 장처럼 합친다. 줄 번호는 이어서 다시 매긴다."""
    if len(quotes) == 1:
        return quotes[0]
    out = {"줄": [], "배송비": 0, "총합계": 0, "합계": 0}
    if any(q.get("총액누락") for q in quotes):
        out["총액누락"] = True
    for q in quotes:
        for ln in q["줄"]:
            ln = dict(ln)
            ln["번호"] = len(out["줄"]) + 1
            out["줄"].append(ln)
        out["배송비"] += q["배송비"] or 0
        out["총합계"] = None if out["총합계"] is None or q["총합계"] is None else out["총합계"] + q["총합계"]
        out["합계"] = None if out["합계"] is None or q["합계"] is None else out["합계"] + q["합계"]
    return out


# ───────────────────────── 짝짓기 ─────────────────────────
_UNIT = r"(mah|wh|mm|cm|kg|ml|ea|a|w|v|g|l|m|개|매|권|입|팩|롤|ml)"


def _tokens(s):
    """상품명 → {토큰: 가중치}. 모델명·숫자(3000mAh, 30Q)는 무겁게, 한글 일반어는 가볍게 센다."""
    s = s.lower()
    s = re.sub(r"(\d)\s+" + _UNIT + r"\b", r"\1\2", s)       # '3000 mAh' → '3000mah'
    out = {}
    for t in re.findall(r"[a-z0-9]+|[가-힣]+", s):
        if len(t) < 2 and not t.isdigit():
            continue
        out[t] = 3 if re.search(r"\d", t) else (2 if re.fullmatch(r"[a-z]+", t) else 1)
    return out


def _same(a, b):
    """토큰 하나가 맞나: 같거나, 한쪽이 다른 쪽의 앞부분/속에 들어 있으면(돌출 ↔ 돌출형) 맞는 것으로 본다."""
    if a == b:
        return True
    if min(len(a), len(b)) >= 2 and not re.search(r"\d", a + b):
        return a in b or b in a
    return False


def _cover(src, dst):
    """src 토큰 중 dst 에 있는 것의 가중치 비율"""
    tot = sum(src.values())
    if not tot:
        return 0.0
    hit = sum(w for t, w in src.items() if any(_same(t, u) for u in dst))
    return hit / tot


def match_text(punui_items, quote_lines):
    """문자열 비교로 짝짓기 — 일부만 맞아도, 특징(모델명·용량 등)이 맞으면 같은 물품으로 본다.
    점수 = 품의 단어가 견적 상품명에 들어 있는 비율 75% + 그 반대 25%.
    1등과 2등이 비슷하면(애매) 단가가 싼 쪽에 맞춰 본다 — 비싼 쪽에 붙여 과다결제를 가리는 일을 막으려고.
    반환: [(견적줄 idx, 품의 idx|None, 확신 0~1)]"""
    prod = [(i, _tokens(p["이름"])) for i, p in enumerate(punui_items) if not _is_ship(p["이름"])]
    out = []
    for qi, q in enumerate(quote_lines):
        qt = _tokens(q["이름"])
        sc = sorted(((0.75 * _cover(pt, qt) + 0.25 * _cover(qt, pt), i) for i, pt in prod), reverse=True)
        if not sc or sc[0][0] < 0.30:
            out.append((qi, None, round(sc[0][0], 2) if sc else 0.0))
            continue
        top = sc[0][0]
        close = [i for s, i in sc if top - s <= 0.08 and s >= 0.30]
        pick = min(close, key=lambda i: punui_items[i]["단가"]) if len(close) > 1 else sc[0][1]
        conf = round(top - (0.2 if len(close) > 1 else 0), 2)   # 애매하면 확신을 깎아 «주의» 로 알린다
        out.append((qi, pick, conf))
    return out


def match_ai(punui_items, quote_lines, model="claude-sonnet-5-5"):
    """Claude 로 짝짓기. 키가 없거나 실패하면 None (→ 문자열 비교로 대신)."""
    try:
        import keyring
        key = keyring.get_password("neis-automation", "anthropic_api_key")
    except Exception:
        key = None
    if not key:
        return None
    import urllib.request
    prod = [{"id": i, "이름": p["이름"], "수량": p["수량"], "단가": p["단가"]}
            for i, p in enumerate(punui_items) if not _is_ship(p["이름"])]
    lines = [{"id": i, "이름": q["이름"], "수량": q["수량"], "단가": q["단가"]} for i, q in enumerate(quote_lines)]
    prompt = ("학교 지출품의서 품목(A)과 쇼핑몰 견적서 줄(B)이 같은 물품인지 짝지어라. "
              "같은 상품의 색·옵션만 다른 줄은 같은 A 에 짝지을 수 있다. 확실하지 않으면 A 를 null 로 하고 낮은 confidence 를 줘라. "
              "가격·수량의 크고 작음은 판단하지 마라(코드가 한다). "
              'JSON 배열만 답해라: [{"b":<B id>,"a":<A id 또는 null>,"confidence":0~1}]\n'
              f"A={json.dumps(prod, ensure_ascii=False)}\nB={json.dumps(lines, ensure_ascii=False)}")
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=json.dumps({"model": model, "max_tokens": 1500,
                         "messages": [{"role": "user", "content": prompt}]}).encode(),
        headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            text = json.loads(r.read())["content"][0]["text"]
        arr = json.loads(re.search(r"\[.*\]", text, re.S).group(0))
        got = {int(x["b"]): (x["a"], float(x.get("confidence", 0))) for x in arr}
        return [(qi, got.get(qi, (None, 0))[0], got.get(qi, (None, 0))[1]) for qi in range(len(quote_lines))]
    except Exception as e:  # 네트워크·형식 오류 → 대신 문자열 비교
        print(f"(AI 짝짓기 실패: {type(e).__name__} → 문자열 비교로 대신합니다)")
        return None


# ───────────────────────── 대조 ─────────────────────────
# 기준(결제 담당 선생님 정함): 품의가 11번가 물건만 있는 것도 아니고, 할인으로 싸지기도 비싸지기도 한다.
#   ▸ 총액·줄 금액 합과 함께, 단위가 같은 줄은 단가와 수량도 각각 확인한다.
#   ▸ 묶음(색상·옵션별로 나뉜 줄, «+배송비포함», «총 3개») 은 줄 하나씩이 아니라 «품의 줄 단위로 합쳐서» 비교한다.
#   ▸ 반려 = 총액이 품의금액 초과 / 읽기 실패 / 견적 대부분이 품의와 무관.   확인필요 = 사람이 한 번 보면 되는 것.
ROW_CHECK = "확인필요"


_PACK = re.compile(
    r"(?:총\s*)?\d+\s*(?:개\s*(?:입|들이|묶음)?|매|입|권|팩|롤|봉|병|장|통|세트|묶음|박스|ea)\b"
    r"|세트|묶음|낱개|단품|박스",
    re.I,
)


def _pack_units(name):
    """상품명에 적힌 묶음 수와 낱개 표시를 단위 비교에 쓴다."""
    units = set()
    for part in _PACK.findall(name.lower()):
        part = re.sub(r"\s+", "", part)
        if part not in {"1개", "1ea", "낱개", "단품"}:
            units.add(part)
    return units


LUMP_WORDS = ("일체", "일괄", "총액")


def is_lump(punui, quote, pairs):
    """«간식비 일체 1개 43,350» 처럼 품의서에 물품 이름을 풀어 쓰지 않고 총액만 맞춰 올린 품의인가.
    ① 품의 품목이 모두 «일체·일괄·총액» 이름이거나 ② 품목이 하나도 짝지어지지 않는데 견적 총합계가 품의금액과 정확히 같을 때.
    이때는 물품 이름·단가·수량을 비교하지 않고 금액만 본다 (잔액 처리 품의)."""
    items = punui.get("품목") or []
    if not items:
        return False
    if all(any(w in p["이름"] for w in LUMP_WORDS) for p in items if not _is_ship(p["이름"])) and \
            any(not _is_ship(p["이름"]) for p in items):
        return True
    cap = punui.get("품의금액") or punui.get("합계")
    return (not any(pi is not None for _, pi, _ in pairs) and cap is not None
            and quote.get("총합계") is not None and quote["총합계"] == cap)


def compare_lump(punui, quote):
    """총액 대조: 견적 총합계가 품의금액과 같으면 통과, 모자라면 확인(잔액), 넘으면 반려. 결재·쪽 수 점검은 그대로 한다."""
    bad, check = [], []
    cap = punui["품의금액"] or punui["합계"]
    tot = quote.get("총합계")
    if tot is None or quote.get("총액누락"):
        check.append("견적서에서 총합계를 읽지 못했습니다. 원본에서 금액을 확인해 주세요.")
    elif cap is None:
        check.append("품의서에서 품의금액을 읽지 못했습니다. 원본에서 금액을 확인해 주세요.")
    elif tot > cap:
        bad.append(f"총액: 품의금액 {cap:,}원 < 견적 총합계 {tot:,}원")
    elif tot < cap:
        check.append(f"총액 대조: 견적 총합계 {tot:,}원이 품의금액 {cap:,}원보다 적습니다 (잔액 {cap - tot:,}원 — 의도한 것인지 확인)")
    if punui["미결재"]:
        check.append(f"품의서 결재란에 승인일자가 빈 칸이 {punui['미결재']}곳 있습니다 (결재가 끝난 품의인지 확인)")
    if "결재행" in punui:
        if punui["결재행"] == 0:
            check.append("품의서에서 결재란(직위·이름·승인일자)을 읽지 못했습니다. 결재가 끝난 문서인지 확인해 주세요.")
        elif not punui["최종결재일"]:
            check.append("결재선 마지막 결재자의 승인일자가 없습니다 (결재가 끝나지 않은 품의일 수 있음)")
        total, marks, pages = punui.get("표시쪽수"), punui.get("쪽번호") or [], punui.get("쪽수")
        if total and pages and (total != pages or sorted(marks) != list(range(1, total + 1))):
            check.append(f"품의서 쪽 수가 맞지 않습니다 (문서에 표시된 전체 {total}쪽, 올라온 PDF {pages}쪽) — 일부 쪽이 빠졌을 수 있습니다")
    if not quote["줄"]:
        bad.append("견적서에서 물품을 읽지 못했습니다 (양식이 다르거나 스캔본)")
    verdict = ROW_BAD if bad else (ROW_CHECK if check else ROW_OK)
    return {"판정": verdict, "반려사유": bad, "주의": check, "짝": [], "총액대조": True}


def compare(punui, quote, pairs):
    if is_lump(punui, quote, pairs):
        r = compare_lump(punui, quote)
        names = [p["이름"] for p in punui["품목"] if not _is_ship(p["이름"])]
        if r["판정"] != ROW_BAD and not (names and all(any(w in n for w in LUMP_WORDS) for n in names)):
            r["주의"].append("품목 이름이 하나도 맞지 않아 총액만 맞춰 보았습니다. 견적서의 물품이 품의 내용과 맞는지 확인해 주세요.")
            r["판정"] = ROW_CHECK
        return r
    bad, check, rows = [], [], []
    items = punui["품목"]
    grp = {}                      # 품의 idx → [견적줄…]
    unmatched_amt = 0
    for qi, pi, conf in pairs:
        q = quote["줄"][qi]
        tag = f"견적 {q['번호']}번" + (f"({q['몰']})" if q.get("몰") else "")
        if pi is None:
            unmatched_amt += q["금액"]
            check.append(f"{tag}: 품의서에서 같은 물품을 못 찾았습니다")
            rows.append({"견적": q["번호"], "품의": None, "확신": conf})
            continue
        if conf < 0.5:
            check.append(f"{tag} ↔ 품의 {items[pi]['순번']}: 같은 물품인지 확신이 낮습니다({conf})")
        grp.setdefault(pi, []).append(q)
        rows.append({"견적": q["번호"], "품의": items[pi]["순번"], "확신": conf})
    for pi, qs in grp.items():
        p = items[pi]
        amt = sum(q["금액"] for q in qs)
        if amt > p["금액"]:
            check.append(f"품의 {p['순번']}: 견적 {len(qs)}줄 합 {amt:,}원 > 품의 {p['금액']:,}원 (배송비·단위 차이일 수 있음)")
        units = _pack_units(p["이름"])
        # 묶음 수 표기가 다르면 같은 단위라고 가정하지 않고 줄 금액 합만 본다.
        comparable = [q for q in qs if _pack_units(q["이름"]) == units]
        for q in comparable:
            if q["단가"] > p["단가"]:
                check.append(f"품의 {p['순번']}: 견적 {q['번호']}번 단가 {q['단가']:,}원이 품의 단가 {p['단가']:,}원보다 높습니다")
        qty = sum(q["수량"] for q in comparable)
        if qty > p["수량"]:
            check.append(f"품의 {p['순번']}: 견적 수량이 품의 수량보다 많습니다 (견적 {qty:,}, 품의 {p['수량']:,})")
    for pi, p in enumerate(items):
        if not _is_ship(p["이름"]) and pi not in grp:
            check.append(f"품의 {p['순번']}: 이번 견적서에 없습니다 (다른 곳에서 사거나 빠진 물품)")
    cap = punui["품의금액"] or punui["합계"]
    if quote["총합계"] is None or quote["합계"] is None or quote.get("총액누락"):
        check.append("견적서에서 합계나 총합계를 읽지 못했습니다. 원본에서 금액을 확인해 주세요.")
    if cap is not None and quote["총합계"] is not None and quote["총합계"] > cap:
        bad.append(f"총액: 품의금액 {cap:,}원 < 견적 총합계 {quote['총합계']:,}원")
    goods = sum(q["금액"] for q in quote["줄"]) or 1
    if quote["줄"] and unmatched_amt / goods > 0.5:
        bad.append("견적서 금액의 절반 넘게가 품의서 물품과 무관해 보입니다 (다른 품의의 견적서일 수 있음)")
    if quote["합계"] is not None and quote["총합계"] is not None and quote["합계"] + quote["배송비"] != quote["총합계"]:
        check.append("견적서 합계+배송비가 총합계와 다릅니다 (읽기 오류일 수 있음)")
    if punui["합계"] is not None and sum(p["금액"] for p in items) != punui["합계"]:
        check.append("품의서 품목 합이 합계와 다릅니다 (읽기 오류일 수 있음)")
    if punui["미결재"]:
        check.append(f"품의서 결재란에 승인일자가 빈 칸이 {punui['미결재']}곳 있습니다 (결재가 끝난 품의인지 확인)")
    if "결재행" in punui:   # 결재가 끝난 문서인지: 결재선 마지막 결재자의 승인일자가 있어야 한다 (쪽이 몇 쪽으로 나뉘어도 결재란 전체를 읽는다)
        if punui["결재행"] == 0:
            check.append("품의서에서 결재란(직위·이름·승인일자)을 읽지 못했습니다. 결재가 끝난 문서인지 확인해 주세요.")
        elif not punui["최종결재일"] and not punui["미결재"]:
            check.append("결재선 마지막 결재자의 승인일자가 없습니다 (결재가 끝나지 않은 품의일 수 있음)")
        elif not punui["최종결재일"]:
            check.append("결재선 마지막 결재자의 승인일자가 없어 결재가 끝났다고 볼 수 없습니다")
        total, marks, pages = punui.get("표시쪽수"), punui.get("쪽번호") or [], punui.get("쪽수")
        if total and pages and (total != pages or sorted(marks) != list(range(1, total + 1))):
            check.append(f"품의서 쪽 수가 맞지 않습니다 (문서에 표시된 전체 {total}쪽, 올라온 PDF {pages}쪽) — 일부 쪽이 빠졌을 수 있습니다")
    if not quote["줄"] or not items:
        bad.append("PDF 에서 품목을 읽지 못했습니다 (양식이 다르거나 스캔본)")
    verdict = ROW_BAD if bad else (ROW_CHECK if check else ROW_OK)
    return {"판정": verdict, "반려사유": bad, "주의": check, "짝": rows}


def report(r, punui, quote):
    cap = punui["품의금액"] or punui["합계"]
    print(f"품의 {len(punui['품목'])}줄 (품의금액 {cap:,}원) ↔ 견적 {len(quote['줄'])}줄 (총합계 {quote['총합계']:,}원, 배송비 {quote['배송비']:,}원)"
          if cap is not None and quote["총합계"] is not None else "금액을 읽지 못했습니다")
    print(f"\n판정: {r['판정']}")
    for b in r["반려사유"]:
        print("  ✗", b)
    for w in r["주의"]:
        print("  ! ", w)
    if r.get("총액대조"):
        print("  ※ 총액 대조 — 물품 이름·단가·수량은 보지 않고 금액만 확인했습니다")
    if r["판정"] == ROW_OK:
        print("  모든 조건 통과 — 결제 대기열로 넘어갈 수 있습니다")
    elif r["판정"] == ROW_CHECK:
        print("  반려 사유는 없지만 사람이 위 «!» 항목을 한 번 보고 결정하세요")


def verify(punui_pdf, quote_files, use_ai=False):
    """quote_files: 견적서 파일 하나 또는 여러 개(11번가 PDF·옥션 엑셀). 여러 장이면 합쳐서 품의서와 맞춘다."""
    if isinstance(quote_files, (str, Path)):
        quote_files = [quote_files]
    punui, quote = parse_punui(punui_pdf), merge_quotes([parse_quote_any(f) for f in quote_files])
    pairs = (match_ai(punui["품목"], quote["줄"]) if use_ai else None) or match_text(punui["품목"], quote["줄"])
    r = compare(punui, quote, pairs)
    return r, punui, quote


# ───────────────────────── 자체 시험 (PDF 없이, 가상 값) ─────────────────────────
def selftest():
    P = {"품의금액": 22800, "합계": 18400, "미결재": 0, "품목": [
        {"순번": "1-1", "이름": "삼성 18650 INR18650-30Q 3000mAh", "수량": 2, "단가": 7700, "금액": 15400},
        {"순번": "1-2", "이름": "배송비", "수량": 1, "단가": 3000, "금액": 3000}]}
    def Q(lines, ship, total):
        return {"줄": [{"번호": i + 1, "상품번호": "1", "이름": n, "수량": q, "금액": a * q, "단가": a} for i, (n, q, a) in enumerate(lines)],
                "배송비": ship, "총합계": total, "합계": total - ship}
    def run(q):
        return compare(P, q, match_text(P["품목"], q["줄"]))["판정"]
    ok = Q([("삼성SDI 18650 INR18650-30Q 3000mAh 보호회로", 2, 7000)], 3000, 17000)
    assert run(ok) == ROW_OK, "통과 사례"
    assert run(Q([("삼성SDI 18650 INR18650-30Q 3000mAh", 2, 8000)], 3000, 19000)) == ROW_CHECK, "단가 초과(총액은 안 넘음) → 확인필요"
    name = P["품목"][0]["이름"]
    assert run(Q([(name, 1, 8000)], 3000, 11000)) == ROW_CHECK, "총액과 줄 금액은 이내, 단가만 초과"
    assert run(Q([(name, 2, 4000), (name, 1, 4000)], 3000, 15000)) == ROW_CHECK, "같은 품목의 견적 수량 합만 초과"
    assert run(Q([(name + " 총 2개", 1, 14000)], 3000, 17000)) == ROW_OK, "묶음 단위를 맞출 수 없으면 줄 금액 합만 비교"
    assert run({**ok, "총합계": None}) == ROW_CHECK, "총합계 누락"
    assert run({**ok, "합계": None}) == ROW_CHECK, "합계 누락"
    assert run(Q([(name, 1, 0)], 0, 0)) == ROW_OK, "0원은 누락이 아님"
    assert run(Q([("삼성SDI 18650 INR18650-30Q 3000mAh", 3, 7000)], 3000, 24000)) == ROW_BAD, "총액 초과"
    assert run(Q([("삼성SDI 18650 INR18650-30Q 3000mAh", 2, 7000)], 5000, 19000)) == ROW_OK, "배송비는 총액·줄 합으로만 본다"
    assert [_num(x) for x in ("2.0", "1,000.00", "7,700원", "", None)] == [2, 1000, 7700, None, None], "소수점 아래 0"
    assert _is_ship("배송비(선결제)") and _is_ship("11번가 배송비") and not _is_ship("A4 복사용지 (배송비포함)"), "배송비 줄 가리기"
    assert match_text([{"이름": "A4 복사용지 80g (배송비포함)", "단가": 1}], [{"이름": "더블에이 A4 복사용지 80g"}])[0][1] == 0, "배송비포함 물품도 짝짓기"
    assert run(Q([("공주 생일 파티 용품 세트", 1, 5000)], 3000, 8000)) == ROW_BAD, "다른 물품"
    # 실제처럼 표기가 달라도(순서·띄어쓰기·'돌출형'·옵션 꼬리) 짝지어지는지
    R = {"품의금액": 50000, "합계": 50000, "미결재": 0, "품목": [
        {"순번": "1-1", "이름": "메가캐논 18650 삼성SDI INR18650-30Q 15A 3000mAh 보호회로 돌출", "수량": 1, "단가": 7700, "금액": 7700},
        {"순번": "1-2", "이름": "메가캐논 18650 삼성SDI INR18650-25R 20A 2500mAh 보호회로 돌출", "수량": 1, "단가": 6900, "금액": 6900},
        {"순번": "1-3", "이름": "메가캐논 18650 삼성SDI INR18650-25R 7A 2500mAh 보호회로 돌출", "수량": 1, "단가": 5200, "금액": 5200}]}
    names = ["[삼성SDI] 리튬이온 배터리 18650 INR18650-30Q 3000 mAh 15A 돌출형 보호회로 / 단품",
             "메가캐논 삼성 18650 25R 2500mAh 20A 돌출형 보호회로 / 1개",
             "삼성SDI 18650 INR18650-25R 2500mAh 7A 보호회로 돌출 / 1개"]
    pr = match_text(R["품목"], Q([(n, 1, 5000) for n in names], 0, 15000)["줄"])
    assert [x[1] for x in pr] == [0, 1, 2], f"표기 달라도 짝지어야 함: {pr}"
    # 한 품의를 11번가·옥션 두 곳에 나눠 산 경우: 견적서 둘을 합쳐 품의서 한 장과 맞춘다
    S = {"품의금액": 60000, "합계": 56000, "미결재": 0, "품목": [
        {"순번": "1-1", "이름": "시험용 색종이 100매", "수량": 2, "단가": 4800, "금액": 9600},
        {"순번": "1-2", "이름": "시험용 보드게임 A", "수량": 1, "단가": 21000, "금액": 21000},
        {"순번": "1-3", "이름": "시험용 간식 세트 24입", "수량": 2, "단가": 12700, "금액": 25400}]}
    a = Q([("시험용 색종이 100매", 2, 4800)], 3000, 12600); a["줄"][0]["몰"] = "11번가"
    b = {"줄": [{"번호": 1, "상품번호": "", "이름": "시험용 보드게임 A / 소형", "수량": 1, "금액": 21000, "단가": 21000, "몰": "옥션"},
                {"번호": 2, "상품번호": "", "이름": "시험용 간식 세트 24입 / 기본", "수량": 2, "금액": 25000, "단가": 12500, "몰": "옥션"}],
         "배송비": 0, "총합계": 46000, "합계": 46000}
    m = merge_quotes([a, b])
    assert [x["번호"] for x in m["줄"]] == [1, 2, 3] and m["총합계"] == 58600 and m["배송비"] == 3000, "견적서 합치기"
    rm = compare(S, m, match_text(S["품목"], m["줄"]))
    assert rm["판정"] == ROW_OK, f"두 곳에 나눠 산 품의는 합쳐서 통과해야 함: {rm}"
    incomplete = merge_quotes([a, {**b, "총합계": None}])
    assert compare(S, incomplete, match_text(S["품목"], incomplete["줄"]))["판정"] == ROW_CHECK, "두 견적 중 한 장의 총합계 누락"
    only = compare(S, a, match_text(S["품목"], a["줄"]))
    assert only["판정"] == ROW_CHECK, "한 곳 견적서만 있으면 빠진 물품 때문에 확인필요"
    # 결재 완료 확인: 결재란 전체(여러 쪽)를 읽은 결과(결재행·최종결재일·쪽 표시)를 compare 가 점검한다
    done = {**P, "결재행": 3, "미결재": 0, "최종결재일": "2026-12-17", "표시쪽수": 2, "쪽번호": [1, 2], "쪽수": 2}
    run2 = lambda p: compare(p, ok, match_text(p["품목"], ok["줄"]))["판정"]
    assert run2(done) == ROW_OK, "결재 끝난 문서는 통과"
    assert run2({**done, "최종결재일": None}) == ROW_CHECK, "마지막 결재자 날짜가 없으면 확인필요"
    assert run2({**done, "결재행": 0, "최종결재일": None}) == ROW_CHECK, "결재란을 못 읽으면 확인필요"
    assert run2({**done, "쪽수": 1}) == ROW_CHECK, "쪽이 빠졌으면(표시 2쪽, 실제 1쪽) 확인필요"
    assert run2({**done, "쪽번호": [1, 1]}) == ROW_CHECK, "쪽 번호가 1부터 이어지지 않으면 확인필요"
    # 총액 대조(간식비 일체 1개 43,350): 물품 이름이 달라도 총액만 맞으면 통과, 모자라면 확인, 넘으면 반려
    L = {"품의금액": 43350, "합계": 43350, "미결재": 0, "품목": [{"순번": "1-1", "이름": "3학년 축구로봇대회 간식비 일체", "수량": 1, "단가": 43350, "금액": 43350}]}
    snack = Q([("초코파이 12입", 3, 4000), ("오렌지주스 10입", 2, 9000), ("사탕 대용량", 1, 7350)], 6000, 43350)
    snack["줄"][2]["금액"] = 7350
    assert compare(L, snack, match_text(L["품목"], snack["줄"]))["판정"] == ROW_OK, "일체 품의: 총액이 같으면 통과"
    assert compare(L, {**snack, "총합계": 40000}, [])["판정"] == ROW_CHECK, "총액이 모자라면 확인필요(잔액)"
    assert compare(L, {**snack, "총합계": 44000}, [])["판정"] == ROW_BAD, "총액이 넘으면 반려"
    assert compare(L, {**snack, "총합계": None}, [])["판정"] == ROW_CHECK, "총합계 못 읽으면 확인필요"
    L2 = {**L, "품목": [{"순번": "1-1", "이름": "행사 물품 구입", "수량": 1, "단가": 43350, "금액": 43350}]}
    assert compare(L2, snack, match_text(L2["품목"], snack["줄"]))["판정"] == ROW_CHECK, "이름이 하나도 안 맞으면 총액이 같아도 사람이 본다"
    assert compare(L2, {**snack, "총합계": 40000}, match_text(L2["품목"], snack["줄"]))["판정"] == ROW_BAD, "이름도 안 맞고 총액도 다르면 기존대로 반려"
    print("서류 대조 자체 시험 모두 통과")


if __name__ == "__main__":
    import order_errors
    order_errors.install("검증")
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    if "--selftest" in sys.argv:
        selftest()
        sys.exit(0)
    if len(a) < 2:
        print(__doc__)
        sys.exit(2)
    r, pu, qu = verify(Path(a[0]), [Path(x) for x in a[1:]], "--ai" in sys.argv)
    report(r, pu, qu)
    print("RESULT_JSON=" + json.dumps(r, ensure_ascii=False))
    sys.exit(0 if r["판정"] == ROW_OK else 1)
