"""Install app: what ``stg.py`` and the container entrypoint start until setup is finished.

Imports only the standard library and FastAPI (``db_bootstrap``, ``install_admin`` and ``tools_install`` are also
allowed; passlib, python-dotenv, ``startup_env`` and ``check_agent_pepper`` only inside
functions): ``config`` fails to import without the required values, so nothing from
``config``, ``routers.main`` or ``flowgate`` may be pulled in here.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import ipaddress
import os
import re
import secrets
import signal
import socket
import sys
import tempfile
import threading
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

import db_bootstrap
import install_admin
import tools_install

BASE_DIR = Path(__file__).resolve().parent
PREFIX = "/flowgate/install"
TOKEN_FILE_NAME = ".install_token"
ENV_FILE_ENV = "FLOWGATE_INSTALL_ENV_FILE"
RETRY_MESSAGE = "콘솔에 출력된 주소로 다시 접속하세요"
_PAGE = BASE_DIR / "templates" / "install" / "install.html"

_token: str | None = None
_server = None                      # the uvicorn.Server while serve() runs (started by stg.py)


# ── files ────────────────────────────────────────────────────────────────────

def env_file() -> Path:
    """Where the install result goes: ``server/.env``, or the data-volume file the container
    entrypoint names in FLOWGATE_INSTALL_ENV_FILE."""
    explicit = (os.environ.get(ENV_FILE_ENV) or "").strip()
    return Path(explicit) if explicit else BASE_DIR / ".env"


def _read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def install_locked() -> bool:
    """True once the install result holds INSTALL_LOCK=true (FR-1, FR-2-3)."""
    path = env_file()
    return path.is_file() and _read_env(path).get("INSTALL_LOCK", "").strip().lower() == "true"


def token_file() -> Path:
    """``.install_token`` under FLOWGATE_STORAGE_DIR when set, else under ``server/``.
    Contract: one line with the token, mode 0600 (setup scripts read it)."""
    storage = (os.environ.get("FLOWGATE_STORAGE_DIR") or "").strip()
    return (Path(storage) if storage else BASE_DIR) / TOKEN_FILE_NAME


def _write_token_file(token: str) -> None:
    target = token_file()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, temp_name = tempfile.mkstemp(prefix=target.name + ".", dir=str(target.parent))
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(token + "\n")
            os.chmod(temp_name, 0o600)
            os.replace(temp_name, target)
        except BaseException:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise
    except OSError as exc:
        print(f"[install] could not write {target}: {exc.strerror or type(exc).__name__}", file=sys.stderr)


def remove_install_token() -> None:
    """Delete ``.install_token``; called when the install completes."""
    try:
        token_file().unlink()
    except FileNotFoundError:
        pass


# ── token ────────────────────────────────────────────────────────────────────

def _display_host(host: str) -> str:
    if host not in ("", "0.0.0.0", "::"):
        return f"[{host}]" if ":" in host else host
    if not os.path.exists("/.dockerenv"):      # a container's own address is not what the browser uses
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.connect(("192.0.2.1", 9))  # UDP connect sends nothing; it only picks the route
                address = probe.getsockname()[0]
            if address and not address.startswith("0."):
                return address
        except OSError:
            pass
    return "<서버주소>"


def _console(line: str) -> None:
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        sys.stdout.buffer.write((line + "\n").encode(sys.stdout.encoding or "utf-8", "replace"))
        sys.stdout.flush()


def issue_token(host: str, port: int) -> None:
    """New token for this start: written to ``.install_token`` and printed once (FR-2-1)."""
    global _token
    _token = secrets.token_urlsafe(32)
    _write_token_file(_token)
    _console(f"[i] 설치 화면: http://{_display_host(host)}:{port}{PREFIX}?token={_token}")


class _TokenRejected(Exception):
    pass


def require_unlocked() -> None:
    if install_locked():
        raise HTTPException(status_code=404)


def require_token(request: Request) -> None:
    given = request.headers.get("x-install-token") or request.query_params.get("token") or ""
    if not (_token and hmac.compare_digest(given.encode("utf-8"), _token.encode("utf-8"))):
        raise _TokenRejected()


# Every install API: ``@app.post(PREFIX + "/api/...", dependencies=API_DEPS)``.
API_DEPS = [Depends(require_unlocked), Depends(require_token)]


# ── restart (same rule as startup_service.restart_supported / restart; not imported, FR-1-2) ──

def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def restart_supported() -> bool:
    if _server is not None:                  # under stg.py, which starts the main app itself
        return True
    if os.name == "nt" and not _env("FLOWGATE_SERVICE_MANAGED"):
        return False
    return bool(_env("INVOCATION_ID") or os.path.exists("/.dockerenv")
                or _env("FLOWGATE_SERVICE_MANAGED").lower() in ("1", "true", "yes", "on"))


def _stop() -> None:
    server = _server
    if server is not None:
        # Not a signal: uvicorn re-raises a caught SIGTERM after shutdown, which would end the
        # process before serve() returns to stg.py.
        server.should_exit = True
    else:
        os.kill(os.getpid(), signal.SIGTERM)


def restart() -> None:
    """Stop shortly after the answer is sent. Under ``stg.py``, ``serve()`` returns and stg.py
    starts the main app; as ``uvicorn install_app:app`` the process ends and the container
    entrypoint (or the service manager) starts it."""
    timer = threading.Timer(0.7, _stop)
    timer.daemon = True
    timer.start()


# ── app ──────────────────────────────────────────────────────────────────────

def _listen_port() -> int:
    try:
        return int(_env("FLOWGATE_PORT") or 8089)
    except ValueError:
        return 8089


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    if _token is None:                       # started as `uvicorn install_app:app`
        # The container entrypoint sets both from the uvicorn --host/--port it runs.
        issue_token(_env("FLOWGATE_BIND_HOST") or "0.0.0.0", _listen_port())
    yield


app = FastAPI(lifespan=_lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(_TokenRejected)
async def _token_rejected(_request: Request, _exc: _TokenRejected) -> JSONResponse:
    return JSONResponse(status_code=403, content={"ok": False, "error": "invalid_token", "message": RETRY_MESSAGE})


@app.get("/", include_in_schema=False)
@app.get("/flowgate", include_in_schema=False)
@app.get("/flowgate/", include_in_schema=False)
def _to_install() -> RedirectResponse:
    return RedirectResponse(PREFIX, status_code=307)


@app.get(PREFIX, dependencies=[Depends(require_unlocked)], include_in_schema=False)
@app.get(PREFIX + "/", dependencies=[Depends(require_unlocked)], include_in_schema=False)
def install_page() -> HTMLResponse:
    return HTMLResponse(
        _PAGE.read_text(encoding="utf-8"),
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@app.post(PREFIX + "/api/token", dependencies=API_DEPS)
def check_token() -> dict:
    return {"ok": True}


# ── wizard (F143 FR-3, FR-4, FR-5) ───────────────────────────────────────────

_HOST_NAME = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
_ORIGIN = re.compile(r"^https?://[^/\s?#]+$")
_USERNAME = re.compile(r"^[A-Za-z0-9._-]{3,64}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PASSWORD_MIN = 12          # flowgate.account.identity.auth.password: default policy on a new install
_PLAIN = re.compile(r"^[A-Za-z0-9_./:@+=,-]*$")
_LINE_KEY = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
_PEPPER = re.compile(r"^FLOWGATE_TOKEN_PEPPER_(?!ACTIVE_ID$)[A-Za-z0-9_]+$")
_DB_NAMES = ("DB_TYPE", "DB_PATH", "DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_DATABASE", "DB_SCHEMA")
_HEADER = "# Written by the FlowGate install wizard."
SECRETS_FILE_NAME = ".flowgate-secrets.env"     # the container entrypoint's persisted keys
AGENT_PEPPER = "FLOWGATE_AGENT_PEPPER"
PEPPER_ACTIVE = "FLOWGATE_TOKEN_PEPPER_ACTIVE_ID"
_env_lock = threading.Lock()        # DB_* environment swaps
_keys_lock = threading.Lock()
_install_lock = threading.Lock()
_keys: dict | None = None
_installed = False


class _Invalid(Exception):
    def __init__(self, field: str, code: str, message: str = ""):
        super().__init__(f"{field}: {code}")
        self.field, self.code, self.message = field, code, message


@app.exception_handler(_Invalid)
async def _invalid(_request: Request, exc: _Invalid) -> JSONResponse:
    content = {"ok": False, "field": exc.field, "error": exc.code}
    if exc.message:
        content["message"] = exc.message
    return JSONResponse(status_code=422, content=content)


def in_container() -> bool:
    return os.path.exists("/.dockerenv")


def _default_storage() -> str:
    return _env("FLOWGATE_STORAGE_DIR") or str(BASE_DIR.parent / "storage")


def _text(body: dict, key: str) -> str:
    value = body.get(key)
    return "" if value is None else str(value).strip()


# ── install result format ──
# Host: server/.env, read by python-dotenv (stg.py, pydantic). Container: the data-volume file,
# read by docker-entrypoint.sh, which strips one pair of quotes and knows no escapes.

def _shell_format() -> bool:
    return bool(_env(ENV_FILE_ENV))


def _line(key: str, value: str) -> str:
    if _shell_format():
        return f'{key}="{value}"'
    if _PLAIN.match(value):
        return f"{key}={value}"
    return key + "='" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _parse(text: str) -> dict[str, str]:
    """The reader that will load ``text`` at start."""
    if _shell_format():
        return _parse_shell(text)
    from dotenv import dotenv_values

    return {k: v for k, v in dotenv_values(stream=io.StringIO(text)).items() if v is not None}


def _parse_shell(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key] = value
    return values


def _check_storable(values: dict[str, str]) -> None:
    """Every value must come back unchanged from the reader used at start (FR-4)."""
    for key, value in values.items():
        if "\n" in value or "\r" in value:
            raise _Invalid(key, "value_invalid")
        if _parse(_line(key, value) + "\n").get(key) != value:
            raise _Invalid(key, "value_unsupported")


def _read_result(path: Path) -> dict[str, str]:
    if _shell_format() or not path.is_file():
        return _read_env(path)
    try:
        return _parse(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _read_env(path)


def _render_env(target: Path, values: dict[str, str]) -> str:
    """Keep the other lines of an existing file, then the wizard values, INSTALL_LOCK=true last."""
    _check_storable(values)
    drop = set(values) | {"INSTALL_LOCK", "FLOWGATE_STORAGE_DIR"}
    try:
        old = target.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        old = []
    kept = [line for line in old if line != _HEADER
            and not ((m := _LINE_KEY.match(line)) and m.group(1) in drop)]
    body = _HEADER + "\n" + "".join(line + "\n" for line in kept)
    body += "".join(_line(key, value) + "\n" for key, value in values.items())
    body += "INSTALL_LOCK=true\n"
    parsed = _parse(body)
    for key, value in values.items():
        if parsed.get(key) != value:
            raise _Invalid(key, "value_unsupported")
    if parsed.get("INSTALL_LOCK") != "true":
        raise _Invalid("INSTALL_LOCK", "value_unsupported")
    return body


def _write_env(target: Path, body: str) -> None:
    """One replace: temp file, 0600, then os.replace (FR-4-1)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(prefix=target.name + ".", dir=str(target.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(body)
        os.chmod(temp_name, 0o600)
        os.replace(temp_name, target)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


# ── DB ──

def _db_values(body: dict) -> dict[str, str]:
    """DB_* lines for the install result. sqlite keeps its file under the data folder."""
    try:
        db_type = db_bootstrap.resolve_db_type(_text(body, "db_type"))
    except db_bootstrap.BootstrapDBError:
        raise _Invalid("db_type", "db_type_invalid") from None
    if db_type == db_bootstrap.SQLITE:
        path = _text(body, "path")
        if not path or not Path(path).is_absolute():
            raise _Invalid("path", "dir_not_absolute")
        values = {"DB_TYPE": "sqlite3", "DB_PATH": path}
    else:
        port = _text(body, "port") or ("5432" if db_type == db_bootstrap.POSTGRES else "3306")
        if not port.isdigit() or not 1 <= int(port) <= 65535:
            raise _Invalid("port", "port_out_of_range")
        host, database = _text(body, "host") or "127.0.0.1", _text(body, "database")
        if not database:
            raise _Invalid("database", "required")
        values = {"DB_TYPE": db_type, "DB_HOST": host, "DB_PORT": port, "DB_USER": _text(body, "user"),
                  "DB_PASSWORD": str(body.get("password") or ""), "DB_DATABASE": database}
        if db_type == db_bootstrap.POSTGRES:
            values["DB_SCHEMA"] = _text(body, "schema") or "public"
    _check_storable(values)
    return values


@contextmanager
def _db_environment(values: dict[str, str]):
    """db_bootstrap and check_agent_pepper read DB_* from the environment."""
    with _env_lock:
        saved = {k: os.environ.get(k) for k in _DB_NAMES}
        for key in _DB_NAMES:
            os.environ.pop(key, None)
        os.environ.update(values)
        try:
            yield
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def _inspect_db(values: dict[str, str], agent_check: bool) -> tuple[str | None, str | None]:
    """Connect with ``values``. Returns (connection error, reason a new Agent pepper must not
    be generated) -- None when fine. Same rule as setup.sh / check_agent_pepper.py."""
    db_type = db_bootstrap.resolve_db_type(values["DB_TYPE"])
    if db_type == db_bootstrap.SQLITE:
        path = Path(values["DB_PATH"])
        _writable_dir("path", str(path.parent))
        if not path.exists():
            return None, None
    with _db_environment(values):
        try:
            conn = db_bootstrap.connect(db_type, str(BASE_DIR), readonly=True)
        except Exception as exc:  # noqa: BLE001 -- shown to the installer, never logged
            return str(exc) or type(exc).__name__, None
        try:
            # SELECT 1 alone succeeds on a file that is not a database.
            probe = "SELECT COUNT(*) FROM sqlite_master" if db_type == db_bootstrap.SQLITE else "SELECT 1"
            db_bootstrap.execute(conn, db_type, probe).fetchall()
            if not agent_check:
                return None, None
            import check_agent_pepper

            code, reason = check_agent_pepper.judge(conn, db_type)
            return None, None if code == check_agent_pepper.SAFE else reason
        except Exception as exc:  # noqa: BLE001
            return str(exc) or type(exc).__name__, None
        finally:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


# ── server / admin ──

def _writable_dir(field: str, text: str) -> str:
    """Same rule as startup_service._writable_dir."""
    folder = Path(text)
    if not text or not folder.is_absolute():
        raise _Invalid(field, "dir_not_absolute")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / f".flowgate-write-test-{os.getpid()}"
        probe.write_text("", encoding="utf-8")
        probe.unlink()
    except OSError:
        raise _Invalid(field, "dir_not_writable") from None
    return str(folder)


def _port_free(host: str, port: int) -> bool:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind((host, port))
        return True
    except OSError:
        return False


def _server_values(body: dict) -> dict[str, str]:
    """Service URL, port, bind address, data folder (the last three are fixed in a container)."""
    origins = [part.strip().rstrip("/") for part in _text(body, "allowed_origin").split(",") if part.strip()]
    if any(part != "*" and not _ORIGIN.match(part) for part in origins):
        raise _Invalid("allowed_origin", "origin_invalid")
    values = {"ALLOWED_ORIGIN": ",".join(origins)}
    _check_storable(values)
    if in_container():
        return values
    host = _text(body, "bind_host") or "0.0.0.0"
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not _HOST_NAME.match(host):
            raise _Invalid("bind_host", "host_invalid") from None
    port = _text(body, "port")
    if not port.isdigit() or not 1 <= int(port) <= 65535:
        raise _Invalid("port", "port_out_of_range")
    if int(port) != _listen_port() and not _port_free(host, int(port)):
        raise _Invalid("port", "port_in_use")
    values.update({"FLOWGATE_PORT": str(int(port)), "FLOWGATE_BIND_HOST": host,
                   "FLOWGATE_STORAGE_DIR": _writable_dir("storage_dir", _text(body, "storage_dir"))})
    return values


def _admin_values(body: dict) -> dict[str, str]:
    username, email = _text(body, "username"), _text(body, "email")
    password = str(body.get("password") or "")
    if not _USERNAME.match(username):
        raise _Invalid("username", "username_invalid")
    if not _EMAIL.match(email):
        raise _Invalid("email", "email_invalid")
    kinds = sum(bool(re.search(p, password)) for p in (r"[A-Z]", r"[a-z]", r"[0-9]", r"[^A-Za-z0-9]"))
    if len(password) < _PASSWORD_MIN or kinds < 3:
        raise _Invalid("password", "password_policy")
    return {"username": username, "email": email, "password": password}


def _hash_password(password: str) -> str:
    # The scheme the main app verifies with (create_dev_user / auth.password); a pinned
    # dependency, not an app module.
    from passlib.context import CryptContext

    return CryptContext(schemes=["bcrypt", "pbkdf2_sha256"], deprecated=["pbkdf2_sha256"]).hash(password)


# ── keys ──

def _startup_values() -> dict[str, str]:
    import startup_env

    return startup_env.read()


def _existing_values() -> dict[str, str]:
    """What an earlier install left, lowest priority first: the container's secrets file, the
    install result, the process environment, the start settings file (startup_env)."""
    values: dict[str, str] = {}
    if in_container() or _shell_format():
        values.update(_read_env(Path(_default_storage()) / SECRETS_FILE_NAME))
    values.update(_read_result(env_file()))
    values.update(os.environ)
    values.update(_startup_values())
    return {k: v.strip() for k, v in values.items() if v and v.strip()}


def _key_bundle() -> dict:
    """Decided once per start and never changed: existing keys are kept, missing ones made in
    the setup.sh / startup_service formats. A new Agent pepper is used only if the DB allows it."""
    global _keys
    with _keys_lock:
        if _keys is None:
            have = _existing_values()
            new_hex = lambda: secrets.token_hex(32)  # noqa: E731
            new_aes = lambda: base64.b64encode(os.urandom(32)).decode("ascii")  # noqa: E731
            values: dict[str, str] = {}
            kept: list[str] = []

            def pick(name: str, make) -> None:
                values[name] = have.get(name) or make()
                if have.get(name):
                    kept.append(name)

            pick("SECRET_KEY", new_hex)
            peppers = {k: v for k, v in have.items() if _PEPPER.match(k)}
            active = have.get(PEPPER_ACTIVE, "v1")
            if f"FLOWGATE_TOKEN_PEPPER_{active}" not in peppers:
                active = "v1"
            pick(f"FLOWGATE_TOKEN_PEPPER_{active}", new_hex)
            for name, value in sorted(peppers.items()):   # older versions verify older tokens
                if name not in values:
                    values[name] = value
                    kept.append(name)
            values[PEPPER_ACTIVE] = active
            pick("FLOWGATE_TOTP_ENCRYPT_KEY", new_aes)
            pick("FLOWGATE_GIT_ENCRYPT_KEY", new_aes)
            pick("FLOWGATE_AI_ENCRYPT_KEY", new_aes)
            pick(AGENT_PEPPER, new_hex)
            _keys = {"values": values, "kept": set(kept), "agent_new": AGENT_PEPPER not in kept}
        return _keys


def _keys_for(db: dict[str, str]) -> tuple[dict[str, str], str | None]:
    """(keys to save, why the Agent pepper is left out) for this DB. Raises on a DB error."""
    bundle = _key_bundle()
    error, agent_refused = _inspect_db(db, agent_check=bundle["agent_new"])
    if error:
        raise _Invalid("db", "db_connect_failed", error)
    values = dict(bundle["values"])
    if agent_refused:
        values.pop(AGENT_PEPPER)
    return values, agent_refused


def _fingerprint(values: dict[str, str]) -> str:
    text = "".join(f"{k}={v}\n" for k, v in sorted(values.items()))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ── restart ──

def _restart_command() -> str:
    return f'"{sys.executable}" "{BASE_DIR / "stg.py"}"'


def _restart_info() -> dict:
    container = in_container()
    info = {"restart": restart_supported(), "container": container, "command": None, "container_id": None}
    if container:
        name = socket.gethostname()
        info["container_id"] = name if re.fullmatch(r"[0-9a-f]{12,64}", name) else None
    else:
        info["command"] = _restart_command()
    return info


# ── routes ──

@app.get(PREFIX + "/api/defaults", dependencies=API_DEPS)
def defaults() -> dict:
    storage = _default_storage()
    return {
        "in_container": in_container(),
        "port": _listen_port(),
        "bind_host": _env("FLOWGATE_BIND_HOST") or "0.0.0.0",
        "storage_dir": storage,
        "sqlite_path": str(Path(storage) / "flowgate.db"),
        "restart_supported": restart_supported(),
    }


@app.post(PREFIX + "/api/db/test", dependencies=API_DEPS)
def test_db(body: dict) -> dict:
    error, _ = _inspect_db(_db_values(body), agent_check=False)
    if error:
        return {"ok": False, "message": error}
    return {"ok": True, "message": "연결했습니다."}


@app.post(PREFIX + "/api/server/check", dependencies=API_DEPS)
def check_server(body: dict) -> dict:
    _server_values(body)
    return {"ok": True}


@app.post(PREFIX + "/api/admin/check", dependencies=API_DEPS)
def check_admin(body: dict) -> dict:
    _admin_values(body)
    return {"ok": True}


@app.post(PREFIX + "/api/keys", dependencies=API_DEPS)
def keys(body: dict) -> JSONResponse:
    values, agent_refused = _keys_for(_db_values(body.get("db") or {}))
    kept = _key_bundle()["kept"]
    return JSONResponse({
        "ok": True,
        "keys": [{"name": k, "value": v, "kept": k in kept} for k, v in values.items()],
        "fingerprint": _fingerprint(values),
        "agent_pepper_refused": agent_refused,
    }, headers={"Cache-Control": "no-store"})


# ── tools (tools_install does the work; its answers are passed on unchanged) ──

@app.exception_handler(tools_install.ToolsError)
async def _tools_error(_request: Request, exc: tools_install.ToolsError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"ok": False, "error": exc.code})


def _tools_storage(text: str) -> str:
    """The data folder a tools request works on. The wizard saves it only at the end, so every
    request names it; a container's is fixed."""
    return _writable_dir("storage_dir", _default_storage() if in_container() else text.strip())


def _tool_names(body: dict, key: str) -> list:
    names = body.get(key) or []
    if not isinstance(names, list):
        raise tools_install.ToolsError("unknown_tool", 422)
    return names


@app.get(PREFIX + "/api/tools", dependencies=API_DEPS)
def tools(storage_dir: str = "", recheck: bool = False) -> dict:
    return {"ok": True, **tools_install.snapshot(_tools_storage(storage_dir), recheck)}


@app.post(PREFIX + "/api/tools/installs", dependencies=API_DEPS)
def start_tools_install(body: dict):
    # The lock of install(): nothing may start while the wizard is being finished.
    if not _install_lock.acquire(blocking=False):
        return JSONResponse(status_code=409, content={"ok": False, "error": "install_busy"})
    try:
        if _installed or install_locked():
            raise HTTPException(status_code=404)
        job = tools_install.start_install(
            _tools_storage(_text(body, "storage_dir")), _tool_names(body, "tools"), _tool_names(body, "skipped"),
            reinstall=body.get("reinstall") is True)
    finally:
        _install_lock.release()
    return {"ok": True, **job}


@app.get(PREFIX + "/api/tools/installs/{install_id}", dependencies=API_DEPS)
def tools_install_state(install_id: str, storage_dir: str = "") -> dict:
    return {"ok": True, **tools_install.get_install(_tools_storage(storage_dir), install_id)}


@app.delete(PREFIX + "/api/tools/installs/{install_id}", dependencies=API_DEPS)
def cancel_tools_install(install_id: str) -> dict:
    return {"ok": True, **tools_install.cancel_install(install_id)}


@app.post(PREFIX + "/api/install", dependencies=API_DEPS)
def install(body: dict):
    global _installed
    if not _install_lock.acquire(blocking=False):
        return JSONResponse(status_code=409, content={"ok": False, "error": "install_busy"})
    try:
        if _installed or install_locked():
            raise HTTPException(status_code=404)
        if tools_install.is_busy():              # the install app ends with this request, a running tool install too
            return JSONResponse(status_code=409, content={"ok": False, "error": "tools_installing"})
        db = _db_values(body.get("db") or {})
        server = _server_values(body.get("server") or {})
        admin = _admin_values(body.get("admin") or {})
        if body.get("keys_backed_up") is not True:
            raise _Invalid("keys", "backup_not_confirmed")
        key_values, _ = _keys_for(db)            # final connection check with these values
        if body.get("keys_fingerprint") != _fingerprint(key_values):
            return JSONResponse(status_code=409, content={"ok": False, "error": "keys_changed"})
        startup = {k: server.pop(k) for k in ("FLOWGATE_STORAGE_DIR", "FLOWGATE_PORT", "FLOWGATE_BIND_HOST")
                   if k in server}
        values = {"CONTEXT": "/flowgate", **server, **db, **key_values}
        if "FLOWGATE_PORT" in startup:           # setup.sh records them in .env as well
            values.update(FLOWGATE_PORT=startup["FLOWGATE_PORT"], FLOWGATE_BIND_HOST=startup["FLOWGATE_BIND_HOST"])
        target = env_file()
        env_body = _render_env(target, values)
        password_hash = _hash_password(admin["password"])
        result = _save(target, env_body, startup, admin, password_hash)
        if isinstance(result, JSONResponse):
            return result
        _installed = True
    finally:
        _install_lock.release()
    remove_install_token()
    # The main app inherits this PATH: tools of a data folder that was given up again must not stay in it.
    tools_install.apply_process_path(startup.get("FLOWGATE_STORAGE_DIR") or _default_storage())
    info = _restart_info()
    # The install routes answer 404 from now on; stop so the main app takes the port.
    restart()
    return {"ok": True, **info, **result}


def _save(target: Path, env_body: str, startup: dict[str, str], admin: dict[str, str], password_hash: str):
    """Start settings, then the one-time admin file, then the install result (lock last). Any
    failure puts the start settings back and removes the admin file: no INSTALL_LOCK, so the
    next start shows the install screen again (FR-4-1)."""
    import startup_env

    startup_file = startup_env.path()
    had_startup = startup_file.is_file()
    previous = startup_env.read()
    try:
        if startup:
            # Applied by stg.py over .env and the service environment, so the port and bind
            # address chosen here are the ones the main app listens on.
            startup_env.update(startup)
        install_admin.write_pending(install_admin.new_install_id(), admin["username"], admin["email"],
                                    password_hash)
        _write_env(target, env_body)
    except (OSError, ValueError) as exc:
        install_admin.discard_pending()
        try:
            if startup and had_startup:
                startup_env.write(previous)
            elif startup:
                startup_file.unlink()
        except OSError:
            pass
        message = getattr(exc, "strerror", None) or type(exc).__name__
        return JSONResponse(status_code=500, content={"ok": False, "error": "file_not_writable", "message": message})
    applied = startup_env.read() if startup else {}
    port = applied.get("FLOWGATE_PORT")
    return {"port": int(port) if port else None, "bind_host": applied.get("FLOWGATE_BIND_HOST")}


def serve(host: str, port: int) -> bool:
    """Called by ``stg.py``. No access log: request lines carry ``?token=`` (FR-2-4).

    Returns True when the wizard finished, so stg.py starts the main app; False when the
    install app was only stopped (Ctrl+C, service stop).
    """
    global _server
    import uvicorn

    issue_token(host, port)
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, access_log=False,
                                           timeout_graceful_shutdown=3))
    _server = server
    try:
        server.run()
    finally:
        _server = None
    if not server.started:                   # same as uvicorn.run(): e.g. the port is taken
        sys.exit(3)
    return _installed
