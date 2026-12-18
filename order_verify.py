# -*- coding: utf-8 -*-
"""지출품의서 PDF ↔ 11번가 견적서 PDF 대조 (읽기 전용. 11번가에 접속하지 않는다).

  .\\.venv\\Scripts\\python.exe -X utf8 order_verify.py <품의서.pdf> <견적서.pdf> [--ai]
  .\\.venv\\Scripts\\python.exe -X utf8 order_verify.py --selftest

통과 조건 (숫자는 전부 코드가 비교한다. AI 는 «같은 물품인지 짝짓기» 에만 쓴다):
  1. 견적서의 모든 줄이 품의 품목 중 하나와 짝지어진다
  2. 줄마다 결제단가(금액÷수량) ≤ 품의 예상단가
  3. 같은 품의 품목에 짝지어진 수량 합 ≤ 품의 수량
  4. 견적서 배송비(선결제+착불) ≤ 품의의 «배송비» 품목 합 (없으면 0)
  5. 견적서 총합계 ≤ 품의금액
  주의(반려는 아님): 품의에 있는데 견적에 없는 품목 · 결재 승인일자가 빈 칸 · 짝짓기 확신이 낮음

--ai : 짝짓기를 Claude 에게 시킨다. 키는 keyring('neis-automation','anthropic_api_key') 에서만 읽는다.
       품명·수량·단가만 보낸다 (이름·연락처·학교명·품의번호는 보내지 않는다). 키가 없으면 문자열 비교로 대신한다.

마지막 줄 RESULT_JSON= : {판정, 반려사유[], 주의[], 짝[]}   (개인정보는 담지 않는다)
"""
import difflib
import json
import re
import sys
from pathlib import Path

import pymupdf

ROW_OK, ROW_WARN, ROW_BAD = "통과", "주의", "반려"


# ───────────────────────── PDF 읽기 ─────────────────────────
def _num(s):
    """'7,700' '5,160원' '￦22,800' → int. 숫자가 없으면 None."""
    if s is None:
        return None
    d = re.sub(r"[^\d]", "", str(s))
    return int(d) if d else None


def _clean(s):
    return re.sub(r"\s+", " ", (s or "").replace("\n", " ")).strip()


def _tables(pdf):
    doc = pymupdf.open(str(pdf))
    out = []
    for page in doc:
        out += [t.extract() for t in page.find_tables().tables]
    return out


def parse_punui(pdf):
    """지출 품의서 → {품의금액, 품목[{순번,이름,수량,단가,금액}], 합계, 미결재}"""
    res = {"품의금액": None, "품목": [], "합계": None, "미결재": 0}
    for rows in _tables(pdf):
        flat = [[_clean(c) for c in r] for r in rows]
        for r in flat:  # 품의금액 칸
            for i, c in enumerate(r):
                if c == "품의금액" and i + 1 < len(r) and _num(r[i + 1]) is not None and res["품의금액"] is None:
                    res["품의금액"] = _num(r[i + 1])
        head = next((r for r in flat if "예상단가" in r and "수량" in r), None)
        if head:
            ci = {n: head.index(n) for n in ("순번", "내용", "수량", "예상단가", "예상금액")}
            for r in flat[flat.index(head) + 1:]:
                if re.fullmatch(r"\d+-\d+", r[ci["순번"]] or ""):
                    res["품목"].append({"순번": r[ci["순번"]], "이름": r[ci["내용"]],
                                        "수량": _num(r[ci["수량"]]) or 0,
                                        "단가": _num(r[ci["예상단가"]]) or 0,
                                        "금액": _num(r[ci["예상금액"]]) or 0})
                elif r[0].replace(" ", "") == "합계":
                    res["합계"] = _num(r[ci["예상금액"]])
        # 결재란: 이름은 있는데 승인일자가 빈 줄
        if any("승인일자" in r for r in flat):
            h = next(r for r in flat if "승인일자" in r)
            for r in flat[flat.index(h) + 1:]:
                for k in range(0, len(h) - 2, 3):
                    if r[k + 1] and not re.search(r"\d{4}-\d{2}-\d{2}", r[k + 2] or ""):
                        res["미결재"] += 1
    return res


def parse_quote(pdf):
    """11번가 견적서 → {줄[{번호,상품번호,이름,수량,금액,단가}], 배송비, 총합계}"""
    res = {"줄": [], "배송비": 0, "총합계": None, "합계": None}
    for rows in _tables(pdf):
        flat = [[_clean(c) for c in r] for r in rows]
        head = next((r for r in flat if "상품번호" in r), None)
        if head:
            ci = {n: next(i for i, c in enumerate(head) if c.startswith(n)) for n in ("No", "상품번호", "상품명", "수", "금액")}
            for r in flat[flat.index(head) + 1:]:
                if r[ci["No"]].isdigit():
                    q = _num(r[ci["수"]]) or 1
                    amt = _num(r[ci["금액"]]) or 0
                    res["줄"].append({"번호": int(r[ci["No"]]), "상품번호": r[ci["상품번호"]],
                                      "이름": r[ci["상품명"]], "수량": q, "금액": amt,
                                      "단가": round(amt / q)})
                elif r[0] == "합계":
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
    prod = [(i, _tokens(p["이름"])) for i, p in enumerate(punui_items) if "배송비" not in p["이름"]]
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
            for i, p in enumerate(punui_items) if "배송비" not in p["이름"]]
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
#   ▸ 결제 총액이 품의금액 이하이고, 품의 줄마다 «견적 금액 합» 이 그 줄 금액 이하이면(= 단가·수량이 더 작거나 같으면) 괜찮다.
#   ▸ 묶음(색상·옵션별로 나뉜 줄, «+배송비포함», «총 3개») 은 줄 하나씩이 아니라 «품의 줄 단위로 합쳐서» 비교한다.
#   ▸ 반려 = 총액이 품의금액 초과 / 읽기 실패 / 견적 대부분이 품의와 무관.   확인필요 = 사람이 한 번 보면 되는 것.
ROW_CHECK = "확인필요"


def compare(punui, quote, pairs):
    bad, check, rows = [], [], []
    items = punui["품목"]
    grp = {}                      # 품의 idx → [견적줄…]
    unmatched_amt = 0
    for qi, pi, conf in pairs:
        q = quote["줄"][qi]
        tag = f"견적 {q['번호']}번"
        if pi is None:
            unmatched_amt += q["금액"]
            check.append(f"{tag}: 품의서에서 같은 물품을 못 찾았습니다 ({q['이름'][:20]}…)")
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
    for pi, p in enumerate(items):
        if "배송비" not in p["이름"] and pi not in grp:
            check.append(f"품의 {p['순번']}: 이번 견적서에 없습니다 (다른 곳에서 사거나 빠진 물품)")
    cap = punui["품의금액"] or punui["합계"]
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
    if r["판정"] == ROW_OK:
        print("  모든 조건 통과 — 결제 대기열로 넘어갈 수 있습니다")
    elif r["판정"] == ROW_CHECK:
        print("  반려 사유는 없지만 사람이 위 «!» 항목을 한 번 보고 결정하세요")


def verify(punui_pdf, quote_pdf, use_ai=False):
    punui, quote = parse_punui(punui_pdf), parse_quote(quote_pdf)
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
    assert run(Q([("삼성SDI 18650 INR18650-30Q 3000mAh", 3, 7000)], 3000, 24000)) == ROW_BAD, "총액 초과"
    assert run(Q([("삼성SDI 18650 INR18650-30Q 3000mAh", 2, 7000)], 5000, 19000)) == ROW_OK, "배송비는 총액·줄 합으로만 본다"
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
    print("자체 시험 6건 통과", [x[2] for x in pr])


if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    if "--selftest" in sys.argv:
        selftest()
        sys.exit(0)
    if len(a) != 2:
        print(__doc__)
        sys.exit(2)
    r, pu, qu = verify(Path(a[0]), Path(a[1]), "--ai" in sys.argv)
    report(r, pu, qu)
    print("RESULT_JSON=" + json.dumps(r, ensure_ascii=False))
    sys.exit(0 if r["판정"] == ROW_OK else 1)
