r"""구글 접수 화면을 만들고 같은 주소에 새 버전을 올린다.

  .\.venv\Scripts\python.exe -X utf8 order_site.py 상태
  만들기 / 업데이트     검사만 한다. 실제로 하려면 뒤에 --진행
  구글 MCP·데스크톱 열쇠 파일이 없으면 클랩으로 로그인한다.
  선생님이 허락했을 때만 --대신누르기 추가. 계정 선택·비밀번호·2단계 인증은 직접 한다.
  시트열기              크롬에서 접수 시트를 연다.
"""
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from contextlib import nullcontext
from pathlib import Path

SITE = Path(__file__).resolve().parent / "접수사이트"
STATE = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "neis-automation/order_site.json"
TOKEN, FIRST = "order_site_login", "order_site_first"
SCOPES = ["https://www.googleapis.com/auth/script." + s for s in ("projects", "deployments")]
CLASP_SCOPES = SCOPES + ["https://www.googleapis.com/auth/userinfo.email"]
CLASP_VERSION = "3.4.1"
ROOT = "https://script.googleapis.com/v1/projects"
TITLE = "물품결제접수"
MANUAL = ("손으로 만든 접수함은 편집기에 최신 파일 4개를 붙여 저장하세요.\n"
          "[배포] → [배포 관리] → 연필 → [새 버전] → [배포]를 누르세요.")
NET = "인터넷 연결을 확인한 뒤 다시 실행하세요."
EXPIRED = "로그인이 만료됐습니다. 다시 실행해 접수함 주인 계정으로 로그인하세요."
PERMISSION = "권한이 부족합니다. 접수함 주인 계정으로 다시 로그인해 [모두 선택]을 누르세요."
INSTALL = "google-auth-oauthlib가 필요합니다. requirements.txt 설치를 다시 해 주세요."


class Stop(Exception):
    """선생님께 보여 드려도 되는 안내만 담는다."""


class Slow(Stop):
    """접수함이 늦거나 잠깐 끊겼다. 기다리는 동안에는 다시 본다."""


class Rejected(Stop):
    """구글이 만들기 요청을 받지 않았다고 응답했다."""


def downloads():
    try:
        import winreg
        path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
            value = winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")[0]
            return Path(os.path.expandvars(value))
    except (ImportError, OSError):
        return Path.home() / "Downloads"


def find_client():
    home = Path.home()
    paths = [home / "agy-mcp/google-mcp/credentials.json"]
    try:
        cfg = json.loads((home / ".gemini/config/mcp_config.json").read_text(encoding="utf-8-sig"))
        for server in cfg["mcpServers"].values():
            for arg in server.get("args", []):
                p = Path(os.path.expandvars(str(arg).strip('"')))
                if p.name.lower() == "server.py":
                    paths.append(p.with_name("credentials.json"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    for p in paths:
        if p.is_file():
            return p
    return max((p for p in downloads().glob("client_secret*.json") if p.is_file()),
               key=lambda p: p.stat().st_mtime_ns, default=None)


def client():
    saved = get(TOKEN)
    if saved and CLASP_SCOPES[-1] in (json.loads(saved).get("scopes") or []):
        return None
    path = find_client()
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if "installed" not in data and "web" in data:
            raise Stop("데스크톱 앱으로 다시 받으세요.")
        app = data["installed"]
        if app["client_id"] and app["client_secret"]:
            # 내려받은 파일에서 임의의 로그인 주소를 열지 않는다.
            return {"installed": dict(app, auth_uri="https://accounts.google.com/o/oauth2/auth",
                                      token_uri="https://oauth2.googleapis.com/token")}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    raise Stop("구글 열쇠를 읽지 못했습니다. 데스크톱 앱으로 다시 받으세요.")


def get(name):
    return keyring.get_password(collect.SERVICE, name)


def put(name, value):
    if value:
        keyring.set_password(collect.SERVICE, name, value)
    elif get(name):
        keyring.delete_password(collect.SERVICE, name)


def check_scopes(scopes):
    if isinstance(scopes, str):
        scopes = scopes.split()
    if not set(SCOPES).issubset(scopes or []):
        raise Stop(PERMISSION)


def clasp_command():
    folder = STATE.parent / "clasp"
    folder.mkdir(parents=True, exist_ok=True)
    node = shutil.which("node") or r"C:\Program Files\nodejs\node.exe"
    npm = shutil.which("npm.cmd") or str(Path(node).with_name("npm.cmd"))
    if not Path(node).is_file():
        raise Stop("설치.ps1을 다시 실행해 Node.js LTS를 설치하고 새 창에서 시작하세요.")
    package = folder / "node_modules/@google/clasp"

    def installed():
        try:
            meta = json.loads((package / "package.json").read_text(encoding="utf-8"))
            entry = meta["bin"]
            js = package / (entry["clasp"] if isinstance(entry, dict) else entry)
            if meta["version"] == CLASP_VERSION and js.is_file():
                return [node, str(js)]
        except (OSError, ValueError, KeyError, TypeError):
            pass

    command = installed()
    if command:
        return command
    for _ in range(4):  # 첫 시도 + 최대 세 번 재시도
        try:
            subprocess.run([npm, "install", "--ignore-scripts", "--prefix", str(folder),
                            "@google/clasp@" + CLASP_VERSION], cwd=folder, timeout=180,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            command = installed()
            if command:
                return command
        except (OSError, subprocess.SubprocessError):
            time.sleep(1)
    raise Stop("클랩을 설치하지 못했습니다. Node.js와 인터넷 연결을 확인하세요.")


def run_clasp(args, cwd, timeout=480):
    """클랩이 여는 로그인 창은 안 뜨거나 뒤에 숨기도 한다. 주소를 받아 새 창으로 맨 앞에 띄운다."""
    import order_click
    # 클랩이 연 창이 같이 떠도 어느 쪽에서 로그인하든 된다.
    p = subprocess.Popen(args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         text=True, encoding="utf-8", errors="replace")

    def watch():
        for line in p.stdout:
            found = re.search(r"https://accounts\.google\.com/[^\s`]+", line)
            if found:
                order_click.open_window(found.group())
                print("크롬 새 창에 구글 로그인 화면을 띄웠습니다. 안 보이면 작업 표시줄의 크롬을 눌러 보세요.", flush=True)

    threading.Thread(target=watch, daemon=True).start()
    try:
        if p.wait(timeout=timeout):
            raise subprocess.CalledProcessError(p.returncode, "clasp")
    finally:
        if p.poll() is None:
            p.kill()


def clasp_login(command):
    with tempfile.TemporaryDirectory(dir=STATE.parent) as tmp:
        work = Path(tmp)
        auth = work / "auth.json"
        for name, data in (("appsscript.json", {"oauthScopes": CLASP_SCOPES}),
                           (".clasp.json", {"scriptId": "x", "rootDir": "."})):
            (work / name).write_text(json.dumps(data), encoding="utf-8")
        try:
            run_clasp(command + ["login", "--use-project-scopes", "--auth", str(auth)], work)
            data = json.loads(auth.read_text(encoding="utf-8"))
            token = data.get("tokens", {}).get("default") or data["token"]
            info = {k: token[k] for k in ("client_id", "client_secret", "refresh_token")}
            if not all(info.values()):
                raise ValueError
            check_scopes(token.get("scope", CLASP_SCOPES))
            put(TOKEN, json.dumps(dict(info, scopes=CLASP_SCOPES)))
        except subprocess.TimeoutExpired:
            raise Stop("8분이 지나 클랩을 종료했습니다. 다시 실행하세요.")
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            raise Stop("클랩 로그인을 마치지 못했습니다. 구글 계정과 권한 허용을 확인하세요.")


def login(config):
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import AuthorizedSession, Request
        from google.auth.exceptions import RefreshError, TransportError
        from requests import Session, RequestException
        from requests.adapters import HTTPAdapter
    except ImportError:
        raise Stop(INSTALL)

    class School(HTTPAdapter):
        def init_poolmanager(self, *args, **kw):
            super().init_poolmanager(*args, ssl_context=collect._ctx(), **kw)

        def proxy_manager_for(self, proxy, **kw):
            return super().proxy_manager_for(proxy, ssl_context=collect._ctx(), **kw)

    # 로그인 콜백에는 일회용 코드가 있다. 라이브러리의 요청 로그도 남기지 않는다.
    logging.getLogger("google_auth_oauthlib.flow").disabled = True
    refresh = Session()
    refresh.mount("https://", School())
    request = Request(session=refresh)
    saved = get(TOKEN)
    try:
        if saved:
            info = json.loads(saved)
            check_scopes(info.get("scopes"))
            cred = Credentials.from_authorized_user_info(info)
            if not cred.valid:
                cred.refresh(request)
        else:
            flow = InstalledAppFlow.from_client_config(config, SCOPES)
            flow.oauth2session.mount("https://", School())
            cred = flow.run_local_server(port=0, prompt="select_account consent", timeout_seconds=480,
                                         authorization_prompt_message="",
                                         success_message="로그인 창을 닫고 키트로 돌아가세요.")
            check_scopes(flow.oauth2session.token.get("scope", cred.granted_scopes))
        check_scopes(cred.granted_scopes if cred.granted_scopes is not None else cred.scopes)
    except (RequestException, TransportError):
        raise Stop(NET)
    except (RefreshError, Stop, Warning, ValueError) as e:
        put(TOKEN, None)
        raise Stop(PERMISSION if isinstance(e, (Stop, Warning)) else EXPIRED)
    except Exception:
        raise Stop("로그인을 마치지 못했습니다. 다시 실행해 구글 권한을 모두 허용하세요.")
    put(TOKEN, cred.to_json(strip=["token", "expiry"]))      # 윈도우 자격 증명은 1,280자까지라 금방 만료되는 값은 뺀다
    session = AuthorizedSession(cred, auth_request=request, max_refresh_attempts=0)
    session.mount("https://", School())
    return session


def api(session, method, path="", body=None):
    try:
        r = session.request(method, ROOT + path, json=body, timeout=60)
    except Exception:
        raise Stop(NET)
    if r.status_code >= 400:
        raw = r.text.lower()
        if "usersettings" in raw or "user has not enabled" in raw or "user has disabled" in raw:
            if getattr(session, "click_title", None):
                import order_click
                title, session.click_title = session.click_title, None
                order_click.enable_api(title)
                return api(session, method, path, body)
            msg = "https://script.google.com/home/usersettings 에서 Apps Script API 스위치를 켜세요."
        elif any(s in raw for s in ("service_disabled", "accessnotconfigured", "has not been used", "disabled")):
            msg = "열쇠를 만든 구글 클라우드 프로젝트에서 Apps Script API를 켜세요."
        elif r.status_code in (401, 403):
            put(TOKEN, None)
            msg = EXPIRED if r.status_code == 401 else PERMISSION
        else:
            msg = "구글에서 처리하지 못했습니다. 잠시 뒤 다시 실행하세요."
        error = Rejected if 400 <= r.status_code < 500 else Stop
        raise error(f"{msg} ({r.status_code})")
    return r.json()


def files():
    return [{"name": p.stem, "type": "JSON" if p.suffix == ".json" else "SERVER_JS",
             "source": p.read_text(encoding="utf-8-sig")}
            for p in (SITE / f for f in ("Code.gs", "Screen.gs", "Api.gs", "appsscript.json"))]


def save(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    for left in range(49, -1, -1):      # 백신이 파일을 잠깐 붙잡으면 저장이 막힌다. 5초까지 다시 해 본다
        try:
            return tmp.replace(STATE)
        except PermissionError:
            if not left:
                raise
            time.sleep(0.1)


def deploy(session, state, first=None, version=None):
    path = "/" + state["script"]
    if version is None:
        source = files()
        if first:
            source.append({"name": "FirstKey", "type": "SERVER_JS", "source": f"var FIRST_KEY = '{first}';"})
        api(session, "PUT", path + "/content", {"files": source})
        version = api(session, "POST", path + "/versions", {"description": TITLE})
    config = {"versionNumber": version["versionNumber"], "manifestFileName": "appsscript", "description": TITLE}
    if state.get("deployment"):
        api(session, "PUT", path + "/deployments/" + state["deployment"], {"deploymentConfig": config})
    else:
        result = api(session, "POST", path + "/deployments", config)
        state["deployment"] = result["deploymentId"]
        save(state)


def prepare(session, state, first):
    if state.get("deployment"):
        return first
    if not state:
        # 두 창에서 동시에 시작하거나 구글이 만든 직후 응답을 잃어도 두 번 만들지 않는다.
        STATE.parent.mkdir(parents=True, exist_ok=True)
        try:
            with STATE.open("x", encoding="utf-8") as f:
                f.write("{}")
        except FileExistsError:
            raise Stop("프로젝트 생성 결과가 확인되지 않습니다. 앱스 스크립트에서 물품결제접수를 확인하세요.")
        try:
            state["script"] = api(session, "POST", body={"title": TITLE})["scriptId"]
        except Rejected:
            STATE.unlink()
            raise
        save(state)
    else:
        # 배포 직후 응답이 끊겼다면 같은 프로젝트에서 배포를 찾아 쓴다.
        path = "/" + state["script"]
        for d in api(session, "GET", path + "/deployments").get("deployments", []):
            if d.get("deploymentConfig", {}).get("description") == TITLE:
                state["deployment"] = d["deploymentId"]
                save(state)
                if not first:
                    raise Stop("이미 만든 화면입니다. 위젯에서 접수함을 연결하세요.")
                return first
        # 버전은 만들었는데 배포 직전에 끊겼을 때도 열쇠를 다시 올리지 않는다.
        for v in api(session, "GET", path + "/versions").get("versions", []):
            if v.get("description") == TITLE:
                if not first:
                    raise Stop("임시 열쇠가 없습니다. 연수자료의 손으로 만들기를 확인하세요.")
                deploy(session, state, version=v)
                return first
    if not first:
        first = secrets.token_hex(16)
        put(FIRST, first)
    deploy(session, state, first)
    return first


def address(state):
    return "https://script.google.com/macros/s/" + state.get("deployment", "") + "/exec"


def inbox(url, key=None, action="list", timeout=20):
    req = urllib.request.Request(url)
    if key:
        req.data = json.dumps({"key": key, "action": action}).encode()
        req.add_header("Content-Type", "text/plain;charset=utf-8")
    try:
        with urllib.request.urlopen(req, context=collect._ctx(), timeout=timeout) as r:
            text = r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return None if key else False
        raise Slow(f"접수함이 응답하지 않습니다. 배포를 확인하세요. ({e.code})")
    except OSError:
        raise Slow(NET)
    if not key:
        return "물품 결제 접수" in text
    if text.lstrip().startswith("<"):
        return None
    out = json.loads(text)
    if out.get("ok") is True:
        return out
    error = out.get("error", "")
    if "열쇠가 맞지 않습니다" in error:
        raise Stop("열쇠가 맞지 않습니다. 위젯에서 [설정] B2로 직접 연결하세요.")
    if "10분" in error:
        raise Stop("열쇠가 잠겼습니다. 10분 뒤 위젯에서 연결하세요.")
    if "바쁩니다" in error:
        raise Slow("접수함이 바쁩니다. 잠시 뒤 다시 실행하세요.")
    if "알 수 없는 요청" in error:
        raise Stop("업데이트를 먼저 해 주세요.")
    raise Stop("접수함에서 처리하지 못했습니다. 접수 화면 권한을 확인하세요.")


def connect(url, key):
    print("접수함을 만든 계정으로 크롬에서 권한을 확인하세요.\n"
          "[권한 검토] → 내 계정 → [고급] → «물품결제접수(안전하지 않음)로 이동» → [허용]", flush=True)
    import order_click
    if not order_click.open_window(url):
        raise Stop("기본 브라우저를 크롬으로 설정한 뒤 다시 실행하세요.")
    end = time.monotonic() + 480
    while (left := end - time.monotonic()) > 0:
        try:
            ready = inbox(url, key, timeout=min(60, max(5, left)))
        except Slow:      # 첫 응답은 시트·폴더를 만드느라 늦을 수 있다
            ready = None
        if ready:
            collect.save_connection(url, key)
            return
        time.sleep(max(0, min(5, end - time.monotonic())))
    raise Stop("8분이 지났습니다. 권한을 허용한 뒤 만들기 --진행을 다시 실행하세요.")


def sheet():
    if not collect.connected():
        raise Stop("먼저 위젯에서 접수함을 연결하세요.")
    result = inbox(*collect._cfg(), action="sheet")
    url = (result or {}).get("url", "")
    if not re.fullmatch(r"https://docs\.google\.com/spreadsheets/d/[\w-]+(?:/edit)?", url):
        raise Stop("업데이트를 먼저 해 주세요.")
    for folder in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        if not os.environ.get(folder):
            continue
        chrome = Path(os.environ[folder]) / "Google/Chrome/Application/chrome.exe"
        if chrome.is_file():
            subprocess.Popen([str(chrome), url])
            print("접수 시트의 [설정] 탭 B4가 선생님께 보낼 안내 링크입니다.")
            return
    raise Stop("크롬을 설치해 주세요.")


def table(state, page=None):
    rows = {"로그인": get(TOKEN),
            "접수 화면 만들기": state.get("deployment"), "접수함 연결": collect.connected()}
    if page is not None:
        rows["접수 화면 열기"] = page
    for name, ok in rows.items():
        print(name, "됨" if ok else "안 됨", sep="\t")


def run(cmd, go, click=False):
    if cmd == "시트열기":
        return sheet()
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    if cmd == "상태":
        return table(state)
    updating = cmd == "업데이트"
    pending = get(FIRST)
    linked = collect.connected()
    if linked:
        url, _ = collect._cfg()
        if not updating:
            try:
                collect.call(action="list", _timeout=20)
            except Exception:
                raise Stop("연결값이 있지만 접수함이 응답하지 않습니다. 위젯에서 연결을 확인하세요.")
            if not pending or url != address(state):
                print("이미 연결됐습니다.")
                return
        if url != address(state):
            raise Stop("이 접수함의 배포 기록이 없습니다. " + MANUAL)
    elif collect.CFG.exists() or get(collect.KEYNAME):
        raise Stop("연결 설정이 일부 남아 있습니다. 위젯에서 먼저 확인하세요.")
    if updating and not state.get("deployment"):
        raise Stop("이 PC에 배포 기록이 없습니다. " + MANUAL)
    if updating and pending and not linked:
        raise Stop("만들기 --진행으로 연결을 먼저 마치세요.")
    if state.get("deployment") and not linked and not updating and not pending:
        raise Stop("이미 만든 화면입니다. 위젯에서 접수함을 연결하세요.")
    if pending and not re.fullmatch("[0-9a-f]{32}", pending):
        raise Stop("임시 열쇠를 확인할 수 없습니다. 위젯에서 접수함을 연결하세요.")
    config = client()
    files()
    if not go:
        table(state)
        if not get(TOKEN):
            print("구글 열쇠 파일로 로그인합니다." if config else "구글 열쇠 파일 없이 클랩으로 로그인합니다. Node.js가 필요합니다.")
        if updating or linked:
            print("같은 주소에 최신 접수 화면을 올립니다.")
        else:
            print("물품결제접수 화면과 비공개 시트·폴더를 만들고 이 PC에 연결합니다.")
            print("주소를 아는 누구나 화면을 열 수 있습니다. 시트와 폴더는 나만 봅니다.")
        print(f"실제로 하려면 {cmd} --진행을 실행하세요.")
        return
    import order_click
    saved = get(TOKEN)
    app = (config or {}).get("installed", {})
    title = app.get("app_name") or app.get("project_id")
    if not app:
        title = "clasp" if not saved or CLASP_SCOPES[-1] in (json.loads(saved).get("scopes") or []) else TITLE
    if not saved:
        print("구글 계정 선택과 로그인은 직접 하세요. 권한 화면이 멈춰 있으면 직접 확인해 주세요.", flush=True)
    command = clasp_command() if not saved and not config else None
    with order_click.watching(title) if click and title and not saved else nullcontext():
        if command:
            clasp_login(command)
        session = login(config)
    session.click_title = title if click else None
    if not updating and not linked:
        pending = prepare(session, state, pending)
        with order_click.watching(TITLE) if click else nullcontext():
            connect(address(state), pending)
    # 연결 저장 직후 끊겨도 임시 열쇠가 남아 있으면 여기서 마무리한다.
    deploy(session, state)
    if pending:
        put(FIRST, None)
    page = inbox(address(state))
    table(state, page)
    if not collect.connected():
        print("다음은 위젯에서 이 PC를 연결하세요.")
    else:
        print("다음은 시트열기로 [설정] B4를 확인하세요." if page else "접수 화면을 다시 열고 [설정] B4를 확인하세요.")


def selftest():
    """실제 로그인·브라우저·저장소를 불러오지 않는다."""
    import io
    import tempfile
    from contextlib import redirect_stdout
    from types import SimpleNamespace
    from unittest.mock import Mock, patch

    store, uploads, requests, posts = {}, [], [], []
    script, deployment = "mockScriptId", "mockDeploymentId"
    url = address({"deployment": deployment})
    output = io.StringIO()
    sleep = time.sleep
    fail = ""

    def http(method, target, json, timeout):
        nonlocal fail
        path = target.removeprefix(ROOT)
        requests.append((method, path))
        result = {}
        if path == "":
            result = {"scriptId": script}
        elif path.endswith("/content"):
            uploads.append({f["name"]: f["source"] for f in json["files"]})
        elif path.endswith("/versions") and method == "POST":
            result = {"versionNumber": len(uploads)}
        elif path.endswith("/deployments") and method == "POST":
            result = {"deploymentId": deployment}
        elif path.endswith("/" + deployment):
            assert json["deploymentConfig"]["versionNumber"] == len(uploads)
        if fail and fail == path:
            fail = ""
            raise OSError(url)
        return SimpleNamespace(status_code=200, json=lambda: result)

    def web(req, **kw):
        assert req.full_url == url
        if not req.data:
            return io.BytesIO("물품 결제 접수".encode())
        posts.append(json.loads(req.data))
        if posts[-1]["action"] == "sheet" and fail == "old":
            return io.BytesIO('{"ok":false,"error":"알 수 없는 요청"}'.encode())
        if posts[-1]["action"] == "sheet":
            return io.BytesIO(b'{"ok":true,"url":"https://docs.google.com/spreadsheets/d/fake/edit"}')
        if fail == "wrong":
            return io.BytesIO('{"ok":false,"error":"열쇠가 맞지 않습니다."}'.encode())
        if len(posts) == 1:
            return io.BytesIO(b"<html>")
        if len(posts) == 2:
            raise TimeoutError
        return io.BytesIO(b'{"ok":true,"list":[]}')

    def expect_stop(fn, expected):
        try:
            fn()
        except Stop as e:
            assert expected in str(e)
            print(e)
            return
        raise AssertionError

    with tempfile.TemporaryDirectory(dir=SITE.parent) as folder:
        root = Path(folder)
        path = root / "client_secret_fake.json"
        ring = SimpleNamespace(get_password=lambda s, k: store.get(k),
                               set_password=lambda s, k, v: store.update({k: v}),
                               delete_password=lambda s, k: store.pop(k))
        fake = Mock(SERVICE="test", KEYNAME="test", CFG=root / "connection.json")
        fake.connected.side_effect = lambda: fake.CFG.exists()
        fake.save_connection.side_effect = lambda u, k: fake.CFG.write_text(u, encoding="utf-8")
        fake._cfg.return_value = (url, "unused")
        session = SimpleNamespace(request=http)
        with (patch.dict(globals(), STATE=root / "state.json", keyring=ring, collect=fake,
                         downloads=lambda: root, login=lambda c: session),
              patch.object(Path, "home", return_value=root),
              patch.object(webbrowser, "open"), patch("order_click.open_window"), patch.object(time, "sleep", lambda s: sleep(min(s, 0.1))),
              patch.object(urllib.request, "urlopen", web), redirect_stdout(output)):
            import order_click
            assert order_click.trusted("accounts.google.com/auth")
            assert not order_click.trusted("https://accounts.google.com.invalid/")
            assert not order_click.trusted("http://script.google.com/")
            buttons = [("Text", "clasp"), ("Button", "허용"), ("CheckBox", "모두 선택")]
            assert order_click.next_button(buttons, "clasp") == 2
            assert order_click.next_button(buttons, TITLE) is None
            assert order_click.next_button(buttons + [("Text", "계정 선택")], "clasp") is None
            assert order_click.next_button([("Text", TITLE), ("CheckBox", "Apps Script API")], TITLE, True) == 1
            assert client() is None
            run("만들기", False)
            with (patch.object(shutil, "which", return_value=sys.executable),
                  patch.object(subprocess, "run", side_effect=OSError) as npm):
                expect_stop(clasp_command, "설치하지")
                args = npm.call_args.args[0]
                assert npm.call_count == 4 and "--ignore-scripts" in args and "@google/clasp@3.4.1" in args

            def fake_login(args, cwd):
                assert args[2:-1] == ["login", "--use-project-scopes", "--auth"]
                assert json.loads((cwd / "appsscript.json").read_text()) == {"oauthScopes": CLASP_SCOPES}
                assert json.loads((cwd / ".clasp.json").read_text()) == {"scriptId": "x", "rootDir": "."}
                Path(args[-1]).write_text(json.dumps(payload))

            token = dict.fromkeys(("client_id", "client_secret", "refresh_token"), "hidden-value")
            command = ["node", "clasp.js"]
            with patch.dict(globals(), run_clasp=Mock(side_effect=fake_login)):
                proc = run_clasp
                for payload in ({"token": token}, {"tokens": {"default": token}}):
                    clasp_login(command)
                    assert not proc.call_args.args[1].exists()
                    assert client() is None and json.loads(store.pop(TOKEN)) == dict(token, scopes=CLASP_SCOPES)
                proc.side_effect = subprocess.TimeoutExpired("node", 480)
                expect_stop(lambda: clasp_login(command), "8분")
                assert not proc.call_args.args[1].exists()
            disabled = SimpleNamespace(status_code=403, text="usersettings")
            retry = Mock(click_title="clasp")
            retry.request.side_effect = [disabled, disabled]
            with patch.object(order_click, "enable_api") as switch, redirect_stdout(io.StringIO()):
                expect_stop(lambda: api(retry, "GET"), "스위치")
                assert retry.request.call_count == 2 and switch.call_count == 1
            assert "hidden-value" not in output.getvalue()
            path.write_text('{"web":{}}')
            expect_stop(client, "데스크톱 앱")
            expect_stop(lambda: check_scopes(SCOPES[:1]), "권한")
            path.write_text('{"installed":{"client_id":"fake","client_secret":"fake"}}')
            run("상태", False)
            run("만들기", False)
            assert not requests and not store and not STATE.exists()
            run("만들기", True)
            key = posts[0]["key"]
            assert len(key) == 32 and key in uploads[0]["FirstKey"]
            assert len(uploads) == 2 and "FirstKey" not in uploads[-1] and FIRST not in store
            screen, code = uploads[-1]["Screen"], uploads[-1]["Code"]
            assert "crypto.randomUUID()" in screen and "crypto.getRandomValues(" in screen
            assert "v !== lastSubmission[i]" in screen and "rid = newRid()" in screen and "rid: rid" in screen
            assert code.index("cache.get('rid:'") < code.index("sh.appendRow([no") < code.index("cache.put('rid:' + rid, no, 21600)")
            assert fake.CFG.read_text() == url
            run("만들기", True)
            assert len(uploads) == 2
            run("업데이트", True)
            assert requests[-1] == ("PUT", f"/{script}/deployments/{deployment}")
            assert "FirstKey" not in uploads[-1]
            fail = "old"
            expect_stop(sheet, "업데이트를 먼저")
            fail = ""
            with (patch.dict(os.environ, PROGRAMFILES=folder), patch.object(Path, "is_file", return_value=True),
                  patch.object(subprocess, "Popen") as chrome):
                sheet()
                assert chrome.call_count == 1
            assert set(json.loads(STATE.read_text())) == {"script", "deployment"}
            fake.call.side_effect = OSError(url)
            expect_stop(lambda: run("만들기", True), "응답하지")
            fake.call.side_effect = None
            fake.CFG.unlink()
            STATE.unlink()
            requests.clear()
            posts.clear()
            fail = f"/{script}/content"
            expect_stop(lambda: run("만들기", True), "인터넷")
            second = store[FIRST]
            fail = "wrong"
            expect_stop(lambda: run("만들기", True), "맞지")
            assert len(posts) == 1 and posts[0]["key"] == second
            fail = f"/{script}/deployments/{deployment}"
            expect_stop(lambda: run("만들기", True), "인터넷")
            assert FIRST in store and fake.connected()
            run("만들기", True)
            assert FIRST not in store and "FirstKey" not in uploads[-1]
            assert requests.count(("POST", "")) == requests.count(("POST", f"/{script}/deployments")) == 1
            assert not any(x in output.getvalue() for x in
                           (key, second, url, script, deployment, path.name, str(root), "FirstKey", "Code.gs", "https://"))
    print("접수 화면 자체 시험 통과")


def main(args):
    global collect, keyring
    if args == ["--selftest"]:
        return selftest()
    if not (args in (["상태"], ["시트열기"]) or
            (args and args[0] in ("만들기", "업데이트") and set(args[1:]) <= {"--진행", "--대신누르기"})):
        raise Stop("상태 / 만들기·업데이트 [--진행] [--대신누르기] / 시트열기 / --selftest 중 골라 주세요.")
    import keyring
    import order_collect as collect
    run(args[0], "--진행" in args, "--대신누르기" in args)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Stop as e:
        print("잘못하신 게 아닙니다.", e)
        sys.exit(1)
    except KeyboardInterrupt:
        print("멈췄습니다. 같은 명령으로 이어서 하세요.")
        sys.exit(1)
    except Exception:
        print("잘못하신 게 아닙니다. 접수 화면 작업을 마치지 못했습니다. 연수자료의 접수함 준비를 확인하세요.")
        sys.exit(1)

