# -*- coding: utf-8 -*-
r"""안티그래비티에 쿨메신저 도구(MCP)를 자동으로 등록한다. 설치.ps1 이 부른다 — 직접 돌려도 된다.

  .\.venv\Scripts\python.exe -X utf8 mcp_등록.py [설정파일]

~/.gemini/config/mcp_config.json 의 다른 서버는 그대로 두고 coolmessenger 만 넣거나 고친다.
설정 파일이 깨져 있으면 덮어쓰지 않는다. 고치기 전 내용은 옆에 .bak 으로 남긴다.
안티그래비티가 없는 PC(~/.gemini 없음)에서는 아무것도 하지 않는다.
"""
import json
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parent


def register(cfg: Path):
    entry = {"command": str(KIT / ".venv" / "Scripts" / "python.exe"),
             "args": ["-X", "utf8", str(KIT / "쿨메신저" / "coolmessenger_mcp.py")],
             "env": {"PYTHONIOENCODING": "utf-8"}}
    old = cfg.read_text(encoding="utf-8-sig") if cfg.exists() else ""
    try:
        data = json.loads(old) if old.strip() else {}
        servers = data.setdefault("mcpServers", {})
        same = {k: v for k, v in servers.get("coolmessenger", {}).items() if k in entry} == entry
    except (ValueError, AttributeError):
        return False, "안티그래비티 MCP 설정 파일을 읽지 못해 건드리지 않았습니다"
    if same:
        return True, "쿨메신저 도구가 이미 등록돼 있습니다"
    servers["coolmessenger"] = entry
    cfg.parent.mkdir(parents=True, exist_ok=True)
    if old:
        cfg.with_name(cfg.name + ".bak").write_text(old, encoding="utf-8")
    cfg.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return True, "쿨메신저 도구를 안티그래비티에 등록했습니다 (앱을 완전히 종료했다가 다시 켜면 보입니다)"


def main():
    if len(sys.argv) > 1:
        cfg = Path(sys.argv[1])
    else:
        home = Path.home() / ".gemini"
        if not home.exists():
            print("안티그래비티 설정 폴더가 없어 도구 등록은 건너뜁니다")
            return 0
        cfg = home / "config" / "mcp_config.json"
    ok, msg = register(cfg)
    print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
