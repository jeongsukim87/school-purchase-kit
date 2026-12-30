"""안내/*.md 6개를 안내/연수자료.html 뒤쪽 «부록» 으로 넣는다 (연수자료 파일 하나로 다 보이게).

  python -X utf8 개발자용/연수자료_부록.py          부록 다시 만들기
  python -X utf8 개발자용/연수자료_부록.py 확인      md 와 부록이 같은지만 보기 (다르면 1로 끝남)

부록은 손으로 고치지 않는다. md 를 고친 뒤 이 파일을 다시 돌린다.
"""
import html
import re
import sys
from pathlib import Path

GUIDE = Path(__file__).resolve().parent.parent / "안내"
PAGE = GUIDE / "연수자료.html"
DOCS = [  # (번호, 파일, 제목)
    ("1", "03_AI에게_붙여넣을_프롬프트.md", "AI에게 붙여넣을 프롬프트 모음"),
    ("2", "04_문제해결.md", "막혔을 때 화면 문구로 찾아보기"),
    ("3", "06_인증서PC_첫날_점검.md", "인증서 PC 첫날 점검"),
    ("4", "07_옥션_추가.md", "옥션도 함께 쓰기"),
    ("5", "08_피드백_보내기.md", "쓰다가 알게 된 것 개발자에게 알리기"),
    ("6", "09_답장_도우미.md", "AI 답장 도우미"),
]
SKIP_SECTIONS = {"개발자용"}          # 선생님이 볼 필요 없는 절
OTHER = {                             # 부록에 없는 문서 → 연수자료 본문의 같은 내용
    "02_설치와_연결_순서.md": ("#dev-1-2", None),
    "설치안내.md": ("#dev-2-1", None),
}
MARK = {k: (f"<!-- 부록 {k} 시작 (개발자용/연수자료_부록.py 가 만듦) -->", f"<!-- 부록 {k} 끝 -->")
        for k in ("차례", "본문")}


def target(name):
    """문서 이름 → (연결할 곳, 보일 이름)"""
    base = re.split(r"[\\/]", name)[-1]
    for no, fn, title in DOCS:
        if fn == base:
            return f"#ap-{no}", f"부록 {no} «{title}»"
    return OTHER.get(base, (None, None))


def inline(s):
    keep = []

    def hold(x):
        keep.append(x)
        return f"\0{len(keep) - 1}\0"

    def code(m):
        t = m.group(1)
        href, label = target(t) if t.endswith(".md") else (None, None)
        if href and label:
            return hold(f'<a href="{href}">{html.escape(label)}</a>')
        if t == "연수자료.html":
            return hold("이 연수자료")
        return hold(f'<code class="inline">{html.escape(t)}</code>')

    def link(m):
        text, url = m.group(1), m.group(2)
        href, _ = target(url)
        if href:
            text = re.sub(r"^02의 6단계$", "개발자 1-2 · AI와 첫 점검", text)          # 파일 번호 대신 연수자료 안의 이름으로
            text = re.sub(r"^03의 ", "부록 1의 ", text)
            return hold(f'<a href="{href}">{html.escape(text)}</a>')
        if url.startswith("http"):
            return hold(f'<a href="{html.escape(url)}">{html.escape(text)}</a>')
        return hold(f'{html.escape(text)}(<code class="inline">{html.escape(url.split("/")[-1])}</code>)')

    s = re.sub(r"`([^`]+)`", code, s)
    s = re.sub(r"\[([^\[\]]+)\]\(([^)]+)\)", link, s)
    s = html.escape(s, quote=False)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub("(«개발자 5-2» 지시문)", r'<a href="#dev-5-2">«개발자 5-2 · AI 답장 도우미»</a> 지시문', s)
    while "\0" in s:
        s = re.sub("\0(\\d+)\0", lambda m: keep[int(m.group(1))], s)
    return s


ITEM = re.compile(r"^(\s*)(- \[ \]|-|\d+\.)\s+(.*)$")


def blocks(lines, no, label=""):
    """우리 안내 문서에 쓰인 만큼만 다루는 작은 마크다운 변환기."""
    out, i = [], 0
    while i < len(lines):
        ln = lines[i]
        if not ln.strip():
            i += 1
        elif ln.lstrip().startswith("```"):
            j = i + 1
            while not lines[j].lstrip().startswith("```"):
                j += 1
            pad = len(ln) - len(ln.lstrip())
            body = "\n".join(x[pad:] for x in lines[i + 1:j])
            blocks.n += 1
            pid = f"ap-{no}-p{blocks.n}"
            out.append(f'<div class="prompt-wrap"><div class="prompt-header"><span class="prompt-label">'
                       f'{html.escape(label or "붙여 넣을 내용")}</span><button type="button" class="copy-btn" '
                       f'data-target="{pid}" aria-label="내용 복사">복사</button></div>'
                       f'<pre id="{pid}">{html.escape(body, quote=False)}</pre></div>')
            i = j + 1
        elif ln.startswith("#"):
            title = ln.lstrip("#").strip()
            label = title
            blocks.h += 1
            out.append(f'<h3 id="ap-{no}-h{blocks.h}">{inline(title)}</h3>')
            i += 1
        elif ln.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            if any(len(r) != len(rows[0]) for r in rows):
                raise SystemExit(f"표 칸 수가 다릅니다: 부록 {no}")
            out.append('<div class="table-wrap"><table><thead><tr>'
                       + "".join(f'<th scope="col">{inline(c)}</th>' for c in rows[0]) + "</tr></thead><tbody>"
                       + "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in rows[2:])
                       + "</tbody></table></div>")
        elif ITEM.match(ln):
            base = len(ITEM.match(ln).group(1))
            kind = ITEM.match(ln).group(2)
            items = []
            while i < len(lines):
                m = ITEM.match(lines[i])
                if m and len(m.group(1)) == base:
                    if m.group(2)[0].isdigit() != kind[0].isdigit():
                        break
                    items.append([m.group(3)])
                elif lines[i].startswith(" " * (base + 2)) or (not lines[i].strip() and _more(lines, i, base)):
                    items[-1].append(lines[i])
                else:
                    break
                i += 1
            tag, cls = ("ol", "") if kind[0].isdigit() else ("ul", ' class="ap-check"' if "[" in kind else "")
            out.append(f"<{tag}{cls}>")
            for it in items:
                sub = [x for x in it[1:]]
                pad = min((len(x) - len(x.lstrip()) for x in sub if x.strip()), default=0)
                sub = [x[pad:] for x in sub]
                text = [it[0]]
                while sub and sub[0].strip() and not ITEM.match(sub[0]) and not sub[0].startswith("```"):
                    text.append(sub.pop(0).strip())
                box = '<input type="checkbox" aria-label="했음"> ' if "[" in kind else ""
                out.append(f'<li>{box}{"<br>".join(inline(t) for t in text)}'
                           f'{chr(10).join(blocks(sub, no, label)) if sub else ""}</li>')
            out.append(f"</{tag}>")
        else:
            para = []
            while i < len(lines) and lines[i].strip() and not lines[i].startswith(("#", "|", "```")) \
                    and not ITEM.match(lines[i]):
                para.append(inline(lines[i].strip()))
                i += 1
            out.append("<p>" + "<br>".join(para) + "</p>")
    return out


def _more(lines, i, base):
    """빈 줄 다음에도 같은 목록이 이어지는가"""
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i >= len(lines):
        return False
    m = ITEM.match(lines[i])
    return lines[i].startswith(" " * (base + 2)) or bool(m and len(m.group(1)) == base)


def read(fn):
    out, skip, fence = [], False, False
    for ln in (GUIDE / fn).read_text(encoding="utf-8").splitlines():
        if ln.startswith("```"):
            fence = not fence
        if not fence and re.match(r"#{1,2} ", ln):
            skip = ln.startswith("## ") and ln[3:].strip() in SKIP_SECTIONS
        if not skip:
            out.append(ln)
    return out[1:]   # 첫 줄 제목은 접는 칸 제목으로 쓴다


def build():
    nav = ['<div class="s-group">부록 · 더 자세한 안내</div>']
    body = ['<div class="native" id="appendix"><div class="pane-head">📎 부록 — 더 자세한 안내'
            '<div class="ap-lead">필요할 때만 펼쳐 보세요. 처음부터 다 읽지 않으셔도 됩니다.</div></div>']
    for no, fn, title in DOCS:
        blocks.n = blocks.h = 0
        nav.append(f'<a class="s-ch" href="#ap-{no}" data-t="ap-{no}" data-open="ap-{no}">'
                   f'<b>부록 {no}</b> {html.escape(title)}</a>')
        body.append(f'<details class="chapter" id="ap-{no}"><summary><div class="summary-left">'
                    f'<span class="chapter-code">부록 {no}</span><span class="chapter-title">{html.escape(title)}</span>'
                    f'</div><div class="summary-right"><span class="chevron" aria-hidden="true">▼</span></div></summary>'
                    f'<div class="chapter-body ap-body">')
        body += blocks(read(fn), no)
        body.append("</div></details>")
    body.append("</div>")
    return {"차례": "".join(nav), "본문": "\n".join(body)}


def main():
    old = PAGE.read_bytes().decode("utf-8")
    crlf = "\r\n" in old
    new = old.replace("\r\n", "\n")
    for k, text in build().items():
        a, b = MARK[k]
        if new.count(a) != 1 or new.count(b) != 1:
            raise SystemExit(f"연수자료.html 에서 자리 표시를 찾지 못했습니다: {a}")
        new = new[:new.index(a) + len(a)] + "\n" + text + "\n" + new[new.index(b):]
    if crlf:
        new = new.replace("\n", "\r\n")
    if "확인" in sys.argv[1:]:
        print("같음" if new == old else "다름 — 이 파일을 다시 돌리세요")
        return int(new != old)
    PAGE.write_bytes(new.encode("utf-8"))
    print(f"부록 {len(DOCS)}개 넣음" if new != old else "바뀐 것 없음")
    return 0


if __name__ == "__main__":
    sys.exit(main())
