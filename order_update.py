# -*- coding: utf-8 -*-
r"""키트를 새 버전으로 바꾼다. 위젯의 [키트 업데이트] 가 부른다.

  .\.venv\Scripts\python.exe -X utf8 order_update.py 확인
  .\.venv\Scripts\python.exe -X utf8 order_update.py 적용
  .\.venv\Scripts\python.exe -X utf8 order_update.py --selftest

git 으로 받은 폴더면 git 으로, ZIP 으로 받은 폴더면 ZIP 을 다시 받아 바꾼다.
설정·접수 자료·로그인 기록은 키트 폴더 밖에 있어 건드리지 않는다. 덮어쓰는 파일은 먼저 백업한다.
"""
import io
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

import order_errors

HERE = Path(__file__).resolve().parent
ZIP_URL = "https://github.com/jeongsukim87/school-purchase-kit/archive/refs/heads/main.zip"
BACKUP = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "neis-automation" / "kit_backup"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class LocalChanges(RuntimeError):
    """이 PC에서 고친 키트 파일이 있다. 백업해도 되는지 물은 뒤 다시 부른다."""

    def __init__(self, files):
        super().__init__("이 PC에서 고친 키트 파일이 있습니다: " + ", ".join(files[:5]))
        self.files = files


def _git(root, *args):
    exe = shutil.which("git") or r"C:\Program Files\Git\cmd\git.exe"
    p = subprocess.run(
        [exe, "-c", "core.quotepath=false", "-c", "user.name=kit", "-c", "user.email=kit@localhost", *args],
        cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
        creationflags=NO_WINDOW, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )
    if p.returncode:
        lines = (p.stderr or p.stdout).strip().splitlines()
        raise RuntimeError("git " + args[0] + " 실패: " + (lines[-1] if lines else str(p.returncode)))
    return p.stdout.strip()


def _download():
    with urllib.request.urlopen(ZIP_URL, timeout=90, context=order_errors.ssl_context()) as r:
        return r.read()


def _zip_changes(root, data):
    """ZIP 안의 파일 가운데 지금 폴더와 다른 것: [(상대 경로, 새 내용)]"""
    out = []
    top = root.resolve()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            name = info.filename
            if not info.flag_bits & 0x800:                      # 한글 이름이 UTF-8 표시 없이 들어온 경우
                try:
                    name = name.encode("cp437").decode("utf-8")
                except UnicodeError:
                    pass
            parts = name.split("/")[1:]                          # 맨 위 «저장소이름-main/» 은 뗀다
            if info.is_dir() or not parts or ".git" in parts:
                continue
            target = top.joinpath(*parts).resolve()
            if top not in target.parents:                        # 폴더 밖으로 나가는 이름은 버린다
                continue
            new = z.read(info)
            old = target.read_bytes() if target.is_file() else None
            if old is not None and old.replace(b"\r\n", b"\n") == new.replace(b"\r\n", b"\n"):
                continue
            if target.suffix.lower() in (".bat", ".ps1"):
                new = new.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            out.append(("/".join(parts), new))
    return out


def check(root=HERE):
    """새 버전이 있는지 본다: {"new": 개수, "titles": [바뀐 내용], "changed": [이 PC에서 고친 파일]}"""
    if (root / ".git").exists():
        _git(root, "fetch", "-q", "origin", "main")
        titles = _git(root, "log", "--format=%s", "HEAD..origin/main").splitlines()
        changed = _git(root, "diff", "--name-only", "HEAD").splitlines()
        return {"new": len(titles), "titles": titles, "changed": changed}
    names = [n for n, _ in _zip_changes(root, _download())]
    return {"new": len(names), "titles": names, "changed": []}


def _pip(root, names):
    for req in ("requirements.txt", "쿨메신저/requirements.txt"):
        if req in names:
            p = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", str(root / req)],
                               capture_output=True, timeout=600, creationflags=NO_WINDOW)
            if p.returncode:
                raise RuntimeError("새 파일은 받았지만 필요한 프로그램 설치에 실패했습니다. 키트 폴더에서 설치.ps1 을 한 번 더 실행해 주세요.")


def apply(root=HERE, backup_local=False):
    """새 버전으로 바꾼다. 바뀐 파일 이름 목록을 돌려준다."""
    if (root / ".git").exists():
        _git(root, "fetch", "-q", "origin", "main")
        changed = _git(root, "diff", "--name-only", "HEAD").splitlines()
        if changed:
            if not backup_local:
                raise LocalChanges(changed)
            _git(root, "stash", "push", "-q", "-m", "업데이트 전 백업 " + time.strftime("%Y-%m-%d %H:%M"))
        before = _git(root, "rev-parse", "HEAD")
        _git(root, "merge", "-q", "--ff-only", "origin/main")
        names = _git(root, "diff", "--name-only", before, "HEAD").splitlines()
    else:
        files = _zip_changes(root, _download())
        folder = BACKUP / time.strftime("%Y%m%d_%H%M%S")
        for name, new in files:
            target = root / name
            if target.is_file():
                (folder / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, folder / name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(new)
        names = [n for n, _ in files]
    _pip(root, names)
    return names


def selftest():
    import tempfile
    global BACKUP, _download
    keep = BACKUP, _download
    bad = []
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            d = Path(d)
            BACKUP = d / "backup"
            origin, clone = d / "origin", d / "clone"
            origin.mkdir()
            _git(origin, "init", "-q", "-b", "main")
            (origin / "가.py").write_text("1\n", encoding="utf-8")
            _git(origin, "add", "-A")
            _git(origin, "commit", "-q", "-m", "처음")
            _git(d, "clone", "-q", str(origin), str(clone))
            if check(clone)["new"] != 0:
                bad.append("새 것이 없는데 있다고 함")
            (origin / "가.py").write_text("2\n", encoding="utf-8")
            _git(origin, "commit", "-q", "-am", "고침")
            (clone / "가.py").write_text("내가 고침\n", encoding="utf-8")
            if check(clone) != {"new": 1, "titles": ["고침"], "changed": ["가.py"]}:
                bad.append("확인 결과")
            try:
                apply(clone)
                bad.append("고친 파일이 있는데 덮음")
            except LocalChanges:
                pass
            if apply(clone, backup_local=True) != ["가.py"] or (clone / "가.py").read_text(encoding="utf-8") != "2\n":
                bad.append("git 업데이트")
            if "백업" not in _git(clone, "stash", "list"):
                bad.append("git 백업")

            plain = d / "plain"
            plain.mkdir()
            (plain / "가.py").write_bytes(b"old\r\n")
            (plain / "same.md").write_bytes(b"a\r\nb\r\n")
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("kit-main/가.py", b"new\n")
                z.writestr("kit-main/same.md", b"a\nb\n")
                z.writestr("kit-main/안내/새.bat", b"@echo off\n")
                z.writestr("kit-main/../밖.txt", b"x")
            _download = buf.getvalue
            got = sorted(apply(plain))
            if got != ["가.py", "안내/새.bat"]:
                bad.append(f"ZIP 바꾼 파일 {got}")
            if (plain / "안내" / "새.bat").read_bytes() != b"@echo off\r\n" or (d / "밖.txt").exists():
                bad.append("ZIP 쓰기")
            if [p.read_bytes() for p in BACKUP.rglob("가.py")] != [b"old\r\n"]:
                bad.append("ZIP 백업")
    finally:
        BACKUP, _download = keep
    print("✅ 업데이트 자체 시험 통과" if not bad else f"실패: {bad}")
    return 0 if not bad else 1


def main(argv):
    if "--selftest" in argv:
        return selftest()
    if argv[:1] == ["확인"]:
        r = check()
        print(f"새 내용 {r['new']}건" if r["new"] else "지금이 최신입니다.")
        for t in r["titles"][:10]:
            print(" -", t)
        return 0
    if argv[:1] == ["적용"]:
        try:
            names = apply()
        except LocalChanges as e:
            print(e)
            print("위젯의 [키트 업데이트] 를 누르면 백업할지 물어보고 진행합니다.")
            return 1
        print(f"{len(names)}개 파일을 새 버전으로 바꿨습니다. 위젯과 도우미 창을 껐다가 다시 켜 주세요." if names else "지금이 최신입니다.")
        return 0
    print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(order_errors.run("설치", main, sys.argv[1:]))
