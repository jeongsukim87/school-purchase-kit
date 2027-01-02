# -*- coding: utf-8 -*-
r"""접수 기록 모으기(수집) + 현황 보고서 만들기(가공). 개인정보(이름·전화·접수코드·품의번호 원문)는 기록하지 않는다.

  .\.venv\Scripts\python.exe -X utf8 order_report.py               이번 달 현황을 화면에 보여 준다
  .\.venv\Scripts\python.exe -X utf8 order_report.py --월 2026-12   그 달
  .\.venv\Scripts\python.exe -X utf8 order_report.py --전체         처음부터 지금까지
  .\.venv\Scripts\python.exe -X utf8 order_report.py --csv          보고서와 같은 내용을 엑셀로 열리는 CSV 로도 저장 (보고서 폴더)
  .\.venv\Scripts\python.exe -X utf8 order_report.py --selftest

기록은 order_collect.py 가 접수를 검증할 때마다 한 줄씩 쌓인다 (설정 폴더의 order_ledger.jsonl, 같은 접수번호는 덮어쓴다).
적는 것: 접수번호 · 접수일 · 쇼핑몰 · 품의금액 · 견적 총합계 · 판정 · 주의 분류 · 품의서 쪽 수 · 결재 완료 여부.
결제 단계(주문서준비 → 결제완료 → 서류발송)는 order_pay·order_pay_auction·order_checkout·order_done 이 record_pay 로 쇼핑몰별로 덧붙인다.
«아직 처리 안 된 건» 은 접수함 시트의 상태를 읽어 보여 준다 (연결이 없으면 검증·결제 기록만).
"""
import csv
import json
import msvcrt
import os
import re
import sys
import time
from contextlib import contextmanager
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("NEIS_CONFIG_DIR") or (Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "neis-automation"))
LEDGER = CONFIG_DIR / "order_ledger.jsonl"
REPORT_DIR = CONFIG_DIR / "보고서"

# 주의 문구에 이 글자가 있으면 이 분류로 센다 (앞쪽이 우선)
KINDS = [("총액만 맞춰", "품목 이름 불일치"), ("쪽 수", "쪽 빠짐"), ("승인일자", "결재 미완료"), ("결재란", "결재란 못 읽음"), ("같은 품의번호", "중복 접수"),
         ("품의번호를 읽지", "품의번호 못 읽음"), ("단가", "단가 초과"), ("수량", "수량 초과"), ("이번 견적서에 없", "품목 누락"),
         ("같은 물품을 못", "짝 못 찾음"), ("확신이 낮", "짝 확신 낮음"), ("합계", "합계 불일치"), ("읽지 못", "읽기 실패")]


@contextmanager
def _ledger_lock():
    """장부를 읽고 고쳐 쓰는 동안 다른 프로그램이 같은 장부를 쓰지 못하게 한다 (끝나면 운영체제가 잠금을 푼다)."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with LEDGER.with_suffix(".lock").open("a+b") as f:
        end = time.monotonic() + 10
        while True:
            f.seek(0)
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= end:
                    raise TimeoutError("장부가 사용 중입니다. 잠시 뒤 다시 시도해 주세요.")
                time.sleep(0.05)
        yield


def _write(rows):
    """임시 파일에 다 쓴 뒤 바꿔 넣는다 — 쓰다가 멈춰도 예전 장부가 그대로 남는다."""
    tmp = LEDGER.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows.values()), encoding="utf-8")
    for i in range(20):                        # 위젯·백신이 장부를 읽는 순간에는 윈도우가 바꿔 넣기를 막는다 — 2초쯤 다시 해 본다
        try:
            tmp.replace(LEDGER)
            return
        except PermissionError:
            if i == 19:
                raise
            time.sleep(0.1)


def classify(notes):
    out = []
    for n in notes or []:
        out.append(next((k for w, k in KINDS if w in n), "기타"))
    return out


def _read():
    rows = {}
    if LEDGER.exists():
        for ln in LEDGER.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(ln)
                rows[r["no"]] = r
            except Exception:
                pass
    return rows


def record(no, result, punui, quote, now=None):
    """한 접수를 기록한다 (같은 접수번호는 덮어쓴다). 실패해도 검증 흐름을 막지 않도록 부르는 쪽에서 try 로 감싼다."""
    now = now or datetime.now()
    malls = sorted({ln.get("몰") or "11번가" for ln in quote["줄"]})
    row = {"no": str(no), "date": now.strftime("%Y-%m-%d"), "mall": "+".join(malls),
           "cap": punui.get("품의금액") or punui.get("합계"), "total": quote.get("총합계"),
           "verdict": result["판정"], "kinds": classify(result["주의"] + result["반려사유"]),
           "pages": punui.get("쪽수"), "signed": bool(punui.get("최종결재일")),
           "title": punui.get("품의명")}
    with _ledger_lock():
        rows = _read()
        if rows.get(row["no"], {}).get("pay"):
            row["pay"] = rows[row["no"]]["pay"]          # 다시 검증해도 결제 기록은 지우지 않는다
        rows[row["no"]] = row
        _write(rows)


PAY_STAGES = ["주문서준비", "결제완료", "서류발송"]       # 쇼핑몰마다 이 순서로 한 단계씩 앞으로만 간다
MALL_NAMES = {"11st": "11번가", "auction": "옥션"}
NO_RECORD = "검증 기록 없음"                            # 다른 PC 에서 검증해 어느 쇼핑몰 견적인지 이 PC 가 모르는 건


def record_rejected(no):
    with _ledger_lock():
        rows = _read()
        row = rows.get(str(no))
        if row is None:
            return
        row["verdict"] = "반려"
        if "pay" in row:
            row["pay"] = {m: p for m, p in row["pay"].items() if p.get("stage") != "주문서준비"}
        _write(rows)


def paid_elsewhere(no, mall):
    """이 접수에서 다른 쇼핑몰에 이미 결제한 금액."""
    try:
        pay = _read().get(str(no), {}).get("pay", {})
        return sum(int(p.get("amount") or 0) for m, p in pay.items()
                   if MALL_NAMES.get(m, m) != MALL_NAMES.get(mall, mall)
                   and p.get("stage") in ("결제완료", "서류발송"))
    except Exception:
        return 0


def record_pay(no, mall, stage, amount=None, now=None, fallback=False, paid_at=None):
    """결제 단계를 접수 기록에 덧붙인다 (쇼핑몰별, 뒤로 가지 않는다).
    접수 기록이 없으면(검증 때 장부 저장이 실패한 건) 실제로 결제한 단계일 때만 빈 기록을 만들어 적는다 — 카드 사용 기록에서 빠지지 않게.
    적는 것: 단계 · 금액 · 시각 뿐 — 주문번호·카드·이름은 적지 않는다. 부르는 쪽에서 try 로 감싼다.
    fallback=True 면 이미 적힌 금액이 없을 때만 amount 를 쓴다 (견적서 총합계처럼 «짐작값» 이 실제 금액을 덮지 않게).
    그렇게 적은 금액에는 guess 표시가 붙어 카드 사용 합계에서 빠진다 (confirm_pay 로 실제 금액을 적으면 풀린다).
    paid_at: 결제한 날(시각)을 알 때 «2026-12-20» 또는 «2026-12-20 14:05». 없으면 지금.
    «서류발송» 단계는 금액을 바꾸지 않는다 (이미 적힌 결제 금액을 지킨다)."""
    assert stage in PAY_STAGES, stage
    now = now or datetime.now()
    mall = MALL_NAMES.get(mall, mall)
    with _ledger_lock():
        rows = _read()
        row = rows.get(str(no))
        if row is None:
            if stage == "주문서준비":
                return False
            row = rows[str(no)] = {"no": str(no), "date": now.strftime("%Y-%m-%d"), "mall": mall, "cap": None, "total": None,
                                   "verdict": NO_RECORD, "kinds": [], "pages": None, "signed": False, "title": None}
        if row["verdict"] == NO_RECORD and mall not in row["mall"].split("+"):
            row["mall"] += "+" + mall      # 나머지 쇼핑몰도 결제해서 알게 됐다
        pay = row.setdefault("pay", {})
        old = pay.get(mall)
        if old and PAY_STAGES.index(old["stage"]) >= PAY_STAGES.index(stage):
            return False                   # 같은 단계를 다시 적거나 뒤로 가지 않는다 (먼저 적힌 실제 금액을 지키려고)
        keep = old or {}
        guess = bool(keep.get("guess")) or (fallback and not keep.get("amount"))
        if stage == "서류발송" or (fallback and keep.get("amount")) or amount is None:
            amount = keep.get("amount") if (keep.get("amount") is not None) else amount
        pay[mall] = {"stage": stage, "amount": amount,
                     "at": now.strftime("%Y-%m-%d %H:%M"),
                     "paid_at": ((paid_at or now.strftime("%Y-%m-%d %H:%M")) if stage == "결제완료" else keep.get("paid_at"))}
        if guess:
            pay[mall]["guess"] = True
        _write(rows)
        return True


def confirm_pay(no, mall, amount=None, paid_at=None):
    """결제 담당 선생님이 확인한 실제 결제 금액·날짜로 고친다. 결제 기록이 없으면 False."""
    with _ledger_lock():
        rows = _read()
        p = ((rows.get(str(no)) or {}).get("pay") or {}).get(MALL_NAMES.get(mall, mall))
        if not p or p["stage"] not in ("결제완료", "서류발송"):
            return False
        if amount:
            p["amount"] = int(amount)
            p.pop("guess", None)
        if paid_at and (p.get("paid_at") or "")[:10] != paid_at[:10]:
            p["paid_at"] = paid_at
        _write(rows)
        return True


def fill_title(no, title):
    """검증 때 장부를 못 적은 건의 품의명을 나중에 채운다 (이미 있으면 그대로)."""
    with _ledger_lock():
        rows = _read()
        row = rows.get(str(no))
        if row and title and not row.get("title"):
            row["title"] = title
            _write(rows)


def record_checked(no, mall, amount, now=None):
    """«주문서 금액 확인» 에서 읽은 금액을 적는다 (승인 요청 창이 자동으로 채운다). 보고서 장부와는 따로 둔다."""
    now = now or datetime.now()
    with _ledger_lock():
        data = _read_checked()
        data.setdefault(str(no), {})[MALL_NAMES.get(mall, mall)] = {"amount": int(amount), "at": now.strftime("%Y-%m-%d %H:%M:%S")}
        cut = (now - timedelta(days=30)).strftime("%Y-%m-%d")
        data = {k: v for k, v in data.items() if any(x.get("at", "") >= cut for x in v.values())}
        tmp = _checked_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(_checked_path())


def _checked_path():
    return CONFIG_DIR / "order_checked.json"


def _read_checked():
    try:
        data = json.loads(_checked_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def checked_amount(no, mall, since=None):
    entry = _read_checked().get(str(no), {}).get(MALL_NAMES.get(mall, mall), {})
    if since and entry.get("at", "") < since.strftime("%Y-%m-%d %H:%M:%S"):
        return None
    amount = entry.get("amount")
    return amount if isinstance(amount, int) and amount > 0 else None


def candidates(rows, open_status=None, now=None):
    """승인을 요청할 수 있는 (접수, 쇼핑몰) 목록 — 새 접수가 위. open_status = 접수함 {접수번호: 상태}, 못 읽었으면 None(이 PC 기록만)."""
    now = now or datetime.now()
    if open_status is not None:
        nos = {no: s for no, s in open_status.items() if s in ("검증통과", "확인필요")}
    else:
        cut = (now - timedelta(days=30)).strftime("%Y-%m-%d")
        nos = {no: ("검증통과" if x.get("verdict") == "통과" else "확인필요")
               for no, x in rows.items() if x.get("verdict") in ("통과", "확인필요") and x.get("date", "") >= cut}
    out, checked = [], _read_checked()
    for no in sorted(nos, reverse=True):
        row = rows.get(no, {})
        known = row and row.get("verdict") != NO_RECORD
        for name in ((row.get("mall") or "11번가") if known else "11번가+옥션").split("+"):      # 다른 PC 에서 검증한 건은 몰을 몰라 둘 다
            pay = (row.get("pay") or {}).get(name) or {}
            if pay.get("stage") in ("결제완료", "서류발송"):
                continue
            seen = [x for x in (checked.get(no, {}).get(name), pay) if x and x.get("amount")]
            amount = max(seen, key=lambda x: x.get("at", ""))["amount"] if seen else None
            out.append({"no": no, "mall": "auction" if name == "옥션" else "11st", "name": name, "status": nos[no],
                        "title": row.get("title") or "", "total": row.get("total"), "amount": amount})
    return out


def _paid_status():
    """접수함 시트의 상태 {접수번호: 상태} — 결제완료까지 보려면 필요. 연결이 없으면 빈 dict"""
    try:
        import order_collect
        # list 는 «접수·검증통과·확인필요» 만 준다 → 거기 없는 건은 결제완료·반려로 본다
        return {x["no"]: x["status"] for x in order_collect.call(action="list")["list"]}
    except BaseException:
        return None


def build(rows, period, open_status=None):
    sel = [r for r in rows if period is None or r["date"].startswith(period)]
    verd = Counter(r["verdict"] for r in sel)
    mall = Counter(r["mall"] for r in sel)
    kinds = Counter(k for r in sel for k in r["kinds"])
    ok_amt = sum(r["total"] or 0 for r in sel if r["verdict"] == "통과")
    all_amt = sum(r["total"] or 0 for r in sel)
    waiting = None
    if open_status is not None:
        waiting = sum(1 for r in sel if r["no"] in open_status)       # 아직 시트에 «접수·검증통과·확인필요» 로 남은 건
    stages = Counter(p["stage"] for r in sel for p in (r.get("pay") or {}).values())
    paid = [p for r in sel for p in (r.get("pay") or {}).values() if p["stage"] in ("결제완료", "서류발송")]
    paid_amt = sum(p.get("amount") or 0 for p in paid if not p.get("guess"))
    diff = [r["no"] for r in sel if r.get("cap")        # 실제로 결제한 금액(주문서 준비 금액은 뺀다)을 쇼핑몰마다 더해 품의금액과 비교
            and sum((p.get("amount") or 0) for p in (r.get("pay") or {}).values() if p["stage"] in ("결제완료", "서류발송")) > r["cap"]]
    return {"기간": period or "전체", "건수": len(sel), "판정": dict(verd), "몰": dict(mall), "견적총액": all_amt,
            "통과총액": ok_amt, "주의분류": dict(kinds.most_common()), "처리대기": waiting, "행": sel,
            "결제단계": dict(stages), "결제건수": len(paid), "결제총액": paid_amt, "품의초과": diff,
            "금액미확인": sum(1 for p in paid if p.get("guess"))}


def show(rep):
    print(f"■ 접수 현황 — {rep['기간']}")
    print(f"  접수 {rep['건수']}건 · 견적 총액 {rep['견적총액']:,}원 (검증통과 건만 {rep['통과총액']:,}원)")
    if rep["판정"]:
        print("  판정: " + ", ".join(f"{k} {v}건" for k, v in rep["판정"].items()))
    if rep["몰"]:
        print("  쇼핑몰: " + ", ".join(f"{k} {v}건" for k, v in rep["몰"].items()))
    if rep["주의분류"]:
        print("  «확인필요·반려» 이유: " + ", ".join(f"{k} {v}번" for k, v in rep["주의분류"].items()))
    if rep["결제단계"]:
        print("  결제 단계(쇼핑몰별 건수): " + ", ".join(f"{k} {rep['결제단계'].get(k, 0)}" for k in PAY_STAGES))
        print(f"  결제 완료 {rep['결제건수']}건 · 결제 금액 합계 {rep['결제총액']:,}원")
        if rep["금액미확인"]:
            print(f"  ! 실제 결제 금액을 확인하지 못해 합계에서 뺀 건: {rep['금액미확인']}건 — 위젯 «서류 3종 보내기» 에서 실제 결제 금액을 적어 주세요")
        if rep["품의초과"]:
            print(f"  ! 결제 금액이 품의금액을 넘은 접수: {len(rep['품의초과'])}건 — 확인해 주세요")
    if rep["처리대기"] is not None:
        print(f"  아직 결제·반려 처리 안 된 건: {rep['처리대기']}건 (접수함 시트 기준)")
    elif rep["건수"]:
        print("  (접수함에 연결되지 않아 결제완료 여부는 보여 드리지 못했습니다)")
    if not rep["건수"]:
        print("  이 기간에 기록된 접수가 없습니다. (기록은 order_collect.py 로 검증할 때부터 쌓입니다)")


def save_csv(rep):
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    p = REPORT_DIR / f"접수현황_{rep['기간']}.csv"
    with p.open("w", encoding="utf-8-sig", newline="") as f:      # utf-8-sig: 엑셀에서 한글이 안 깨진다
        w = csv.writer(f)
        w.writerow(["접수번호", "접수일", "쇼핑몰", "품의금액", "견적총합계", "판정", "확인필요·반려 이유", "품의서 쪽 수", "결재 완료",
                    "결제 단계", "결제 금액", "결제 시각"])
        for r in sorted(rep["행"], key=lambda r: r["no"]):
            pay = r.get("pay") or {}
            w.writerow([r["no"], r["date"], r["mall"], r["cap"] or "", r["total"] or "", r["verdict"],
                        ", ".join(r["kinds"]), r["pages"] or "", "예" if r["signed"] else "아니오",
                        " / ".join(f"{m} {p['stage']}" for m, p in pay.items()),
                        " / ".join(f"{m} {p['amount']:,}" + ("(예정)" if p["stage"] == "주문서준비" else "(견적 금액·확인 필요)" if p.get("guess") else "") for m, p in pay.items() if p.get("amount")),
                        " / ".join(f"{m} {p['paid_at']}" for m, p in pay.items() if p.get("paid_at"))])
    return p


def selftest():
    global CONFIG_DIR, LEDGER, REPORT_DIR
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        CONFIG_DIR = Path(d); LEDGER = CONFIG_DIR / "l.jsonl"; REPORT_DIR = CONFIG_DIR / "r"
        P = {"품의금액": 50000, "합계": 50000, "쪽수": 2, "최종결재일": "2026-12-01"}
        Q = {"줄": [{"몰": "11번가"}, {"몰": "옥션"}], "총합계": 30000}
        record("261201-001", {"판정": "통과", "주의": [], "반려사유": []}, P, Q, datetime(2026, 12, 1))
        record("261202-001", {"판정": "확인필요", "주의": ["품의서 쪽 수가 맞지 않습니다", "같은 품의번호의 접수가 이미 검증통과했습니다"], "반려사유": []},
               {**P, "최종결재일": None}, {"줄": [{}], "총합계": 10000}, datetime(2026, 12, 2))
        record("261201-001", {"판정": "통과", "주의": [], "반려사유": []}, P, Q, datetime(2026, 12, 1))     # 덮어쓰기
        rep = build(list(_read().values()), "2026-12", open_status={"261202-001": "확인필요"})
        assert rep["건수"] == 2 and rep["판정"] == {"통과": 1, "확인필요": 1}, rep
        assert rep["몰"] == {"11번가+옥션": 1, "11번가": 1}, rep["몰"]
        assert rep["견적총액"] == 40000 and rep["통과총액"] == 30000
        assert rep["주의분류"] == {"쪽 빠짐": 1, "중복 접수": 1} and rep["처리대기"] == 1
        assert build(list(_read().values()), "2027-01")["건수"] == 0
        assert record_pay("261201-001", "11st", "주문서준비", 30000, datetime(2026, 12, 1, 10, 0))
        assert record_pay("261201-001", "11st", "결제완료", 30000, datetime(2026, 12, 1, 10, 5))
        assert not record_pay("261201-001", "11st", "주문서준비", 30000)               # 뒤로 가지 않는다
        assert not record_pay("261201-001", "11st", "결제완료", 99999)                   # 같은 단계 재기록 안 함
        assert record_pay("261201-001", "11st", "서류발송")                              # 금액·결제시각 유지
        assert not record_pay("999999-999", "11st", "주문서준비", 1) and "999999-999" not in _read()   # 준비 단계로는 기록을 새로 만들지 않는다
        # 검증 때 장부 저장이 실패한 건도 결제하면 남는다 (#415)
        assert record_pay("261101-001", "11st", "결제완료", 700, datetime(2026, 11, 1, 9, 0)) and record_pay("261101-001", "11st", "서류발송")
        fill_title("261101-001", "가상 품의"); fill_title("261101-001", "다른 이름")
        lost = _read()["261101-001"]
        assert lost["title"] == "가상 품의" and lost["pay"]["11번가"]["amount"] == 700 and lost["pay"]["11번가"]["paid_at"] == "2026-11-01 09:00", lost
        assert build(list(_read().values()), "2026-11")["결제총액"] == 700 and save_csv(build(list(_read().values()), "2026-11")).exists()
        record("261101-001", {"판정": "통과", "주의": [], "반려사유": []}, P, Q, datetime(2026, 11, 1))
        assert _read()["261101-001"]["pay"]["11번가"]["amount"] == 700                       # 다시 검증해도 결제 기록은 남는다
        import threading
        held = LEDGER.open("rb")                                                            # 다른 프로그램이 읽는 중이어도 잠깐 기다려 적는다
        threading.Timer(0.3, held.close).start()
        fill_title("261101-001", "x"); confirm_pay("261101-001", "11st", 700)
        # 직접 결제한 건의 견적 금액은 합계에서 빠지고, 확인하면 들어간다 (#414)
        record("261102-001", {"판정": "통과", "주의": [], "반려사유": []}, P, Q, datetime(2026, 11, 2))
        assert not confirm_pay("261102-001", "auction", 9000)
        record_pay("261102-001", "auction", "결제완료", 10000, fallback=True, paid_at="2026-11-02")
        record_pay("261102-001", "auction", "서류발송", 10000, fallback=True)
        rep = build(list(_read().values()), "2026-11")
        assert rep["결제총액"] == 700 and rep["금액미확인"] == 1 and "확인 필요" in save_csv(rep).read_text(encoding="utf-8-sig"), rep
        assert confirm_pay("261102-001", "auction", 9000, "2026-10-30")
        p = _read()["261102-001"]["pay"]["옥션"]
        assert p["amount"] == 9000 and p["paid_at"] == "2026-10-30" and "guess" not in p and p["stage"] == "서류발송", p
        record("261201-001", {"판정": "통과", "주의": [], "반려사유": []}, P, Q, datetime(2026, 12, 1))   # 재검증
        p = _read()["261201-001"]["pay"]["11번가"]
        assert p["stage"] == "서류발송" and p["amount"] == 30000 and p["paid_at"] == "2026-12-01 10:05", p
        record_pay("261201-001", "auction", "주문서준비", 60000)
        assert paid_elsewhere("261201-001", "11st") == 0 and paid_elsewhere("261201-001", "auction") == 30000
        rep = build(list(_read().values()), "2026-12")
        assert rep["결제건수"] == 1 and rep["결제총액"] == 30000 and rep["품의초과"] == [], rep   # 주문서 준비 금액은 초과 검사에 넣지 않는다
        record_pay("261201-001", "auction", "결제완료", 99999, fallback=True)            # 이미 적힌 주문서 금액(60000)이 짐작값에 밀리지 않는다
        assert paid_elsewhere("261201-001", "11st") == 60000 and paid_elsewhere("261202-001", "11st") == 0
        assert _read()["261201-001"]["pay"]["옥션"]["amount"] == 60000
        record_pay("261201-001", "auction", "서류발송", 12345)                              # 서류발송은 금액을 바꾸지 않는다
        assert _read()["261201-001"]["pay"]["옥션"]["amount"] == 60000
        rep = build(list(_read().values()), "2026-12")
        assert rep["결제건수"] == 2 and rep["결제총액"] == 90000 and rep["품의초과"] == ["261201-001"], rep   # 두 몰 합계 90000 > 품의 50000
        record_pay("261202-001", "11st", "결제완료", 8000, fallback=True)                 # 적힌 금액이 없으면 짐작값을 쓴다
        assert _read()["261202-001"]["pay"]["11번가"]["amount"] == 8000
        assert rep["결제단계"] == {"서류발송": 2}, rep["결제단계"]
        csvtxt = save_csv(rep).read_text(encoding="utf-8-sig")
        assert "11번가 서류발송" in csvtxt and "옥션 서류발송" in csvtxt and "(예정)" not in csvtxt
        txt = save_csv(rep).read_text(encoding="utf-8-sig")
        assert "261202-001" in txt and "쪽 빠짐" in txt and "이름" not in txt.splitlines()[0]
        record("261204-001", {"판정": "통과", "주의": [], "반려사유": []}, P, Q, datetime(2026, 12, 4))
        record_checked("261204-001", "auction", 12345)
        record_checked("261205-009", "11st", 500)                  # 이 PC 장부에 없는 접수
        assert [(x["mall"], x["amount"]) for x in candidates(_read(), {"261205-009": "검증통과"})] == [("11st", 500), ("auction", None)]
        assert "261205-009" not in _read()                        # 보고서 장부는 늘지 않는다
        both = [("261204-001", "11st", None), ("261204-001", "auction", 12345)]
        c = candidates(_read(), {"261204-001": "검증통과", "261201-001": "검증통과", "261203-001": "접수"})
        assert [(x["no"], x["mall"], x["amount"]) for x in c] == both, c      # 결제 끝난 몰·아직 검증 전 접수는 빠진다
        c = candidates(_read(), None, datetime(2026, 12, 5))                   # 접수함을 못 읽으면 이 PC 기록으로
        assert [(x["no"], x["mall"], x["amount"]) for x in c] == both, c
        for bad in ([], ["../x"], ["2026-13"]):
            try:
                main(["--월", *bad])
                raise AssertionError(bad)
            except SystemExit:
                pass
    print("접수 현황 자체 시험 통과")


def main(argv):
    if "--selftest" in argv:
        return selftest()
    if "--전체" in argv:
        period = None
    elif "--월" in argv:
        period = "".join(argv[argv.index("--월") + 1:][:1])
        if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", period):      # 파일 이름에도 쓰이므로 이 모양만 받는다
            sys.exit("--월 뒤에 2026-11 처럼 연도-월을 적어 주세요.")
    else:
        period = datetime.now().strftime("%Y-%m")
    rep = build(list(_read().values()), period, _paid_status())
    show(rep)
    if "--csv" in argv:
        print(f"  CSV 저장: {save_csv(rep)}")


if __name__ == "__main__":
    import order_errors
    order_errors.run("기타", main, sys.argv[1:])
