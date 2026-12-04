"""Install app: what ``stg.py`` and the container entrypoint start until setup is finished.

Imports only the standard library and FastAPI (``db_bootstrap`` is also allowed): ``config``
fails to import without the required values, so nothing from ``config``, ``routers.main`` or
``flowgate`` may be pulled in here.
"""
from __future__ import annotations

import hmac
import os
import secrets
import signal
import socket
import sys
import tempfile
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

BASE_DIR = Path(__file__).resolve().parent
PREFIX = "/flowgate/install"
TOKEN_FILE_NAME = ".install_token"
ENV_FILE_ENV = "FLOWGATE_INSTALL_ENV_FILE"
RETRY_MESSAGE = "콘솔에 출력된 주소로 다시 접속하세요"
_PAGE = BASE_DIR / "templates" / "install" / "install.html"

_token: str | None = None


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
    if os.name == "nt" and not _env("FLOWGATE_SERVICE_MANAGED"):
        return False
    return bool(_env("INVOCATION_ID") or os.path.exists("/.dockerenv")
                or _env("FLOWGATE_SERVICE_MANAGED").lower() in ("1", "true", "yes", "on"))


def restart() -> None:
    """Stop shortly after the answer is sent; the service manager starts FlowGate again."""
    timer = threading.Timer(0.7, lambda: os.kill(os.getpid(), signal.SIGTERM))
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


def serve(host: str, port: int) -> None:
    """Called by ``stg.py``. No access log: request lines carry ``?token=`` (FR-2-4)."""
    import uvicorn

    issue_token(host, port)
    uvicorn.run(app, host=host, port=port, access_log=False, timeout_graceful_shutdown=3)
