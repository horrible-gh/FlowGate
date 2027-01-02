from worker_guard import stop_if_worker

stop_if_worker()  # before every other import: loading config runs the migrations

import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, FileResponse
from flowgate.app.routers import include_routers
from flowgate.app.http.locale_middleware import LocaleMiddleware
from flowgate.app.http.request_scope_middleware import RequestScopeMiddleware
from flowgate.infra.observability import ClientDisconnectMiddleware, RequestIdMiddleware, install_access_log_redaction
from flowgate.delivery.gate.merge.review import GitServiceError
from flowgate.infra.git.credentials import git_error_envelope
from flowgate.flow.workflow.pipeline.service import WorkflowSlotConflictError
from flowgate.workspace.document.core.mutation_policy import (
    GroupMutationPolicyMiddleware,
    MutationPolicyError,
    annotate_mutation_routes,
    mutation_error_response,
)
from flowgate.app.http.cors import parse_allowed_origins, resolve_allow_credentials
from config import settings
from flowgate.app.lifecycle import run_all as _bootstrap, stop_periodic_sweeps
from flowgate.infra import db as _flowgate_db
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
import LogAssist.log as logger

ALLOWED_ORIGIN = parse_allowed_origins(settings.ALLOWED_ORIGIN)
CONTEXT = settings.CONTEXT

limiter = Limiter(
    key_func=get_remote_address,
    default_limits=[settings.RATE_LIMIT_DEFAULT]
)


# ── Lifespan ─────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifespan handler executed on server startup/shutdown."""
    from flowgate.workspace.tools import service as installed_tools
    installed_tools.apply_path_at_start()  # first: the recovery in the bootstrap calls git
    _bootstrap()          # console encoding + pre-build PercentileTable
    install_server_logs()  # idempotent; see its definition below
    installed_tools.register_installed()  # needs the database
    installed_tools.prepare_logins()
    _create_install_admin()  # F143 FR-5; after the migrations (config import) and bootstrap
    _recover_command_cards()  # see its definition below
    # Cooperative-shutdown signal for long-lived SSE streams. Without this, an
    # open EventSource keeps its response generator running forever, and uvicorn
    # waits on that in-flight connection — so the server only exits once the
    # browser is closed. SSE generators race this event and
    # stop promptly when it is set. (timeout_graceful_shutdown on every startup
    # path is the belt-and-suspenders backstop for any other stuck request.)
    app.state.shutdown_event = asyncio.Event()
    yield                  # ← server running
    app.state.shutdown_event.set()
    stop_periodic_sweeps()  # signal only: shutdown never waits for a sweep
    await asyncio.to_thread(installed_tools.end_logins)  # no login command may outlive the server
    from flowgate.workspace.voice.service import manager as voice_manager
    from flowgate.workspace.voice import streams as voice_streams
    await asyncio.to_thread(voice_streams.shutdown)
    await asyncio.to_thread(voice_manager.shutdown)
    try:
        # the terminal shells stay with their holder; only the connections to it end.
        from flowgate.workspace.terminal import sessions as terminal_sessions
        await asyncio.to_thread(terminal_sessions.manager.shutdown)
    except Exception:
        logger.warning("terminal session shutdown failed", exc_info=True)
    try:
        from flowgate.infra.git.locks import instance_registry
        instance_registry.shutdown()
    except Exception:
        logger.warning("server instance shutdown failed", exc_info=True)
    try:
        # the remote AI Job supervisor started by the bootstrap.
        from flowgate.ai.invoke.engine.providers import remote_supervisor
        remote_supervisor.stop_supervisor()
    except Exception:
        logger.warning("remote AI Job supervisor shutdown failed", exc_info=True)
    # this process's empty temp folders in the storage, after everything above that uses one.
    from flowgate.infra.storage import temp_root
    temp_root.release()


from flowgate.app.http.input_validation import reject_nul_input
from flowgate.app.http.upload_temp import install as install_upload_parser
from flowgate.infra.observability import unhandled_error_response

app = FastAPI(lifespan=lifespan, dependencies=[Depends(reject_nul_input)])
install_upload_parser(app)  # large files of every multipart request stay in the storage
app.add_exception_handler(Exception, unhandled_error_response)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# RequestValidationError handler must be registered BEFORE SlowAPIMiddleware
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = exc.errors()
    # Machine payloads can contain one-time enrollment secrets. Never log their body.
    if request.url.path.startswith(f"{CONTEXT}/api/v1/agent/") or request.url.path.startswith(f"{CONTEXT}/api/v1/system/agents"):
        first = errors[0] if errors else {}
        loc = first.get("loc") or ("body",)
        field = str(loc[-1]) if len(loc) > 1 else "body"
        return JSONResponse(status_code=422, content={"ok": False, "error": {
            "code": "validation_failed", "message": "Invalid Agent field",
            "details": {"field": field, "reason": first.get("type", "invalid")},
        }})
    error_types = [error.get("type", "invalid") for error in errors]
    logger.debug(f"Request validation failed on {request.url.path}: {error_types}")
    return JSONResponse(
        status_code=422,
        content={"detail": jsonable_encoder(errors, custom_encoder={Exception: str})},
    )


# GitServiceError is a plain domain Exception carrying (http_status, code, message)
# — FastAPI will NOT auto-convert it to a 4xx. git_routes wraps every handler in a
# local `_guard` that turns it into the {"ok": false, "error": {...}} envelope, but
# other endpoints that reuse git_service (token/issue, ai-invoke/start build the
# conflict mention via git_service.list_conflicts) had no such guard, so a
# GitServiceError from a stale/non-open merge session leaked out as a bare 500
#. This global handler converts it once for every
# route — present and future — matching the git_routes envelope exactly.
@app.exception_handler(GitServiceError)
async def git_service_exception_handler(request: Request, exc: GitServiceError):
    if exc.diagnostic:
        logger.warning(f"Git operation failed ({exc.code}): {exc.diagnostic}")
    return JSONResponse(status_code=exc.status, content=git_error_envelope(exc))


@app.exception_handler(MutationPolicyError)
async def mutation_policy_exception_handler(request: Request, exc: MutationPolicyError):
    return mutation_error_response(exc)


# (RC2): a refused workflow slot write (the slot already holds another
# document, or the document already sits in another slot) is a workflow conflict, not a
# server fault. Uncaught it surfaced as a bare 500 the create dialog could only render as
# "an error occurred". The exception already carries the identified {"error": {...}}
# envelope (document/slot ids only, no paths), so answer it as the 409 it is — once,
# here, for every route that registers a workflow result.
@app.exception_handler(WorkflowSlotConflictError)
async def workflow_slot_conflict_exception_handler(request: Request, exc: WorkflowSlotConflictError):
    return JSONResponse(status_code=409, content=exc.body())


# the command card (node type exec): its command list and run records (server/flowgate/card_commands).
# Included before annotate_mutation_routes(app) below, like every router include_routers(app) adds.
from flowgate.card_commands.routes import router as _card_commands_router
app.include_router(_card_commands_router, prefix=f"{CONTEXT}", tags=["CardCommands"])


app.add_middleware(SlowAPIMiddleware)
# 4-8: one request = one DB read cache + one query measurement scope.
# add_middleware wraps the stack outward, so **the last middleware added runs first.**
# Placing this after SlowAPIMiddleware makes the scope outermost, measuring even requests
# rejected by rate limiting. An inner scope would omit those requests from statistics.
app.add_middleware(RequestScopeMiddleware)
# the durable group lease is the authoritative write boundary for every route.
app.add_middleware(GroupMutationPolicyMiddleware)
from flowgate.account.identity.auth.access_boundary import (
    AccessBoundaryMiddleware,
    annotate_access_routes,
    exempt_machine_routes,
)
app.add_middleware(AccessBoundaryMiddleware, routes=app.routes, context=CONTEXT)

include_routers(app)
# Every mutation route must carry an inventory classification. Group routes also name
# the standard resolver used by GroupMutationPolicyMiddleware.
annotate_mutation_routes(app)
# inside CORS, outside the access and write boundaries: their refusals already know the request's language.
app.add_middleware(LocaleMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGIN,
    allow_credentials=resolve_allow_credentials(ALLOWED_ORIGIN),
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition", "X-Request-ID"],
)
# outside every layer that reads a request body, inside the request id: a client that goes away
# in the middle of its body leaves one debug line instead of "Exception in ASGI application".
app.add_middleware(ClientDisconnectMiddleware)
# added last, so it is the outermost layer -- every response
# (CORS preflight, rate-limit rejections, errors) carries X-Request-ID, and handlers such as
# /auth/refresh can put the same id in their log lines.
app.add_middleware(RequestIdMiddleware)
# The SSE stream passes the access token as ?token=; keep its value out of the uvicorn access log.
install_access_log_redaction()


def install_server_logs() -> None:
    """Every WARNING+ record (root logger and uvicorn.error) also goes to the
    server_logs table. logs/default.log and the console are unchanged. Idempotent. Not under TESTING=1, whose store
    has no DB: the server_logs tests install it themselves."""
    import os as _server_logs_os
    if _server_logs_os.environ.get("TESTING") == "1":
        return
    try:
        from flowgate.infra.process import server_logs as _server_logs
        _server_logs.install()
    except Exception:  # noqa: BLE001 -- recording logs must never stop the server from starting
        import logging as _server_logs_logging
        _server_logs_logging.getLogger(__name__).warning("server_logs handler install failed", exc_info=True)


# At import (uvicorn has already configured its loggers) and again at startup, in case anything reconfigured them.
install_server_logs()


def _create_install_admin() -> None:
    """The administrator the install wizard left in a one-time file. On failure the file stays
    for the next start and the login screen shows a notice (login-options)."""
    try:
        import install_admin

        created, message = install_admin.create_pending()
    except Exception as exc:
        created, message = False, f"[install] administrator setup failed: {type(exc).__name__}"
    if created is True:
        logger.info(message)
    elif created is False:
        logger.error(message)


def _recover_command_cards() -> None:
    """Command card runs a dead server left running are closed as interrupted, never resumed. Runs once the
    bootstrap above (lifespan) has finished, as the last step of the old startup sequence did."""
    try:
        from flowgate.card_commands import engine as command_cards

        closed = command_cards.recover()
        if closed:
            logger.info(f"[startup] closed {closed} interrupted command card run(s)")
    except Exception as exc:
        logger.warning(f"[startup] command card recovery failed: {exc}")


# ── Built client (staging/prod) ──────────────────────────────────
# Serve client_gui/dist when present (produced by client_gui/build.sh). the earlier change:
# client_gui is the only client. Its build has two HTML entries — index.html is the /app SPA
# (every /app/* deep link), login.html the sign-in page served at / and /login (invitation
# links are /login?invite=<token>). v0.1's old /main and /settings addresses redirect into
# /app. In dev (no dist) Vite serves the client on its own port; the redirects still apply.
import os as _os
from typing import Optional as _Optional
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from urllib.parse import quote as _quote
from flowgate.account.settings.system import help_site as _help_site
from .client_fallback import api_aware_fallback, is_install_path

_CLIENT_GUI_DIST = _os.path.normpath(
    _os.path.join(_os.path.dirname(__file__), "..", "..", "client_gui", "dist")
)
_LOGIN_HTML = "login.html"


def _dist_ready(dist_dir: str) -> bool:
    """A dist dir counts as ready only once it has an index.html, not merely once the
    directory exists — a half-written or emptied dist must give the clean 404 a missing
    build gives, not a FileResponse error on a file that isn't there."""
    return _os.path.isdir(dist_dir) and _os.path.isfile(_os.path.join(dist_dir, "index.html"))


_client_gui_dist_exists = _dist_ready(_CLIENT_GUI_DIST)
# Symlink-resolved once at startup so every per-request containment check below
# compares against the real on-disk directory, not a path an on-disk symlink
# could redirect elsewhere.
_CLIENT_GUI_DIST_REAL = _os.path.realpath(_CLIENT_GUI_DIST)


def _safe_dist_file(dist_dir_real: str, relative: str):
    """Resolve `relative` under `dist_dir_real` and return the real path, or None if
    it escapes the dist directory.

    `full_path` is the URL-decoded value Starlette's `{full_path:path}` converter
    hands the route — a request for `/app/%2e%2e/%2e%2e/server/.env` arrives here as
    the string "app/../../server/.env". Joining that onto `_CLIENT_GUI_DIST` without
    resolving `..`/symlinks first would let FileResponse serve arbitrary files outside
    dist (e.g. server/.env). Every candidate must clear this check before FileResponse.
    """
    candidate = _os.path.realpath(_os.path.join(dist_dir_real, relative))
    if candidate != dist_dir_real and not candidate.startswith(dist_dir_real + _os.sep):
        return None
    return candidate


# v0.1 address -> v0.2 address. A prefix matches itself and
# everything below it (`/settings/users/123` -> /app/settings/system/users); the v0.1 sub-path
# itself is not carried over because the v0.2 routes are laid out differently. More specific
# prefixes come first: settings/system/agents and settings/system/ai before settings/system,
# and the bare `settings` catch-all last.
_LEGACY_REDIRECTS = (
    ("main", "/app"),
    ("settings/security", "/app/settings/me/security"),
    ("settings/users", "/app/settings/system/users"),
    ("settings/projects", "/app/settings/system/projects"),
    ("settings/system/agents", "/app/settings/system/agents"),
    ("settings/system/ai", "/app/ai"),
    ("settings/system", "/app/settings/system/general"),
    ("settings/project", "/app/settings/project"),
    ("settings/ai-run-monitor", "/app/settings/me/account"),
    ("settings", "/app/settings"),
)


def _legacy_redirect_target(full_path: str) -> _Optional[str]:
    """The v0.2 address for a v0.1 /main or /settings path, or None for any other path."""
    path = full_path.strip("/")
    for prefix, target in _LEGACY_REDIRECTS:
        if path == prefix or path.startswith(prefix + "/"):
            return target
    return None


if _client_gui_dist_exists:
    _app_assets_dir = _os.path.join(_CLIENT_GUI_DIST, "assets")
    if _os.path.isdir(_app_assets_dir):
        app.mount("/app/assets", StaticFiles(directory=_app_assets_dir), name="app_assets")

_CTX = CONTEXT.strip("/")


# The HTML entry shells (index.html, login.html) are NOT content-hashed, so a browser that
# heuristically caches them keeps loading an OLD shell that still references a pre-rebuild
# `main-<oldhash>.js` — the app renders entirely from cache and a fresh rebuild never reaches
# the screen (the earlier change). Force the shells to revalidate every load; the hashed
# /app/assets/* stay immutably cacheable.
def _html(path: str) -> FileResponse:
    return FileResponse(path, headers={"Cache-Control": "no-cache, max-age=0"})


def _not_found() -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": "Not Found"})


async def _serve_client(full_path: str, request: Request):
    # Never shadow the API surface; let those 404 as JSON.
    if _CTX and (full_path == _CTX or full_path.startswith(f"{_CTX}/")):
        return _not_found()
    if full_path == "api" or full_path.startswith("api/"):
        return _not_found()
    if is_install_path(full_path):
        return _not_found()

    # v0.1's old addresses (bookmarks, links in old documents) — whether or not a build is
    # present. The query string is kept; an unauthenticated visitor is sent on to
    # /login?next=... by the /app guard.
    target = _legacy_redirect_target(full_path)
    if target:
        query = request.url.query
        return RedirectResponse(f"{target}?{query}" if query else target, status_code=302)

    if not _client_gui_dist_exists:
        return _not_found()

    # /app and every /app/* deep-link/refresh resolve to the SPA shell.
    if full_path == "app" or full_path.startswith("app/"):
        # /app/assets/* is served by the mount above; a request that still reaches
        # here under app/assets/ is a genuine miss (e.g. a stale hashed filename),
        # not a route to fall back to the SPA shell for.
        if full_path == "app/assets" or full_path.startswith("app/assets/"):
            return _not_found()
        app_relative = full_path[len("app/") :] if full_path != "app" else ""
        if app_relative:
            app_candidate = _safe_dist_file(_CLIENT_GUI_DIST_REAL, app_relative)
            if app_candidate and _os.path.isfile(app_candidate) and not app_candidate.endswith(".html"):
                return FileResponse(app_candidate)
        return _html(_os.path.join(_CLIENT_GUI_DIST, "index.html"))

    # Everything else is the sign-in page: / and /login (also /login?invite=<token> and
    # /login?next=...), and any other unknown path, as v0.1's index.html shell was before.
    login_html = _os.path.join(_CLIENT_GUI_DIST, _LOGIN_HTML)
    if not _os.path.isfile(login_html):
        return _not_found()
    return _html(login_html)


# ── Help site ────────────────────────────────────────────────────
# manual/dist, shown to everyone without signing in. These are plain (threadpool) handlers: they read
# the settings and the disk on every request, so a save or a build made after the start applies at once.
def _help_file(dist_dir: str, path: str, query: str):
    """The answer to ``/help/<path>`` from the build in ``dist_dir``."""
    root = _os.path.realpath(dist_dir)
    found = _safe_dist_file(root, path)
    if found is None:
        return _not_found()
    if _os.path.isdir(found):
        index = _safe_dist_file(root, _os.path.join(path, "index.html"))
        if index is None or not _os.path.isfile(index):
            return _not_found()
        if path and not path.endswith("/"):
            # The pages link relatively, so a folder needs its closing slash. The target is built from the
            # folder that was found, always below /help/: nothing in the request can point it at another site.
            folder = _os.path.relpath(found, root).replace(_os.sep, "/")
            target = f"{_help_site.BASE_PATH}{_quote(folder)}/"
            return RedirectResponse(f"{target}?{query}" if query else target, status_code=302)
        return _html(index)
    if path.endswith("/") or not _os.path.isfile(found):
        return _not_found()
    return _html(found) if found.endswith(".html") else FileResponse(found)


def _help_shown_here() -> bool:
    return _help_site.base_url() == _help_site.BASE_PATH and _help_site.is_built(_help_site.DIST_DIR)


def _serve_help_root(request: Request):
    if not _help_shown_here():
        return _not_found()
    query = request.url.query
    return RedirectResponse(_help_site.BASE_PATH + (f"?{query}" if query else ""), status_code=302)


def _serve_help(path: str, request: Request):
    if not _help_shown_here():
        return _not_found()
    return _help_file(str(_help_site.DIST_DIR), path, request.url.query)


# Before the client fallback below, which answers every other address with the sign-in page.
app.router.add_api_route("/help", _serve_help_root, methods=["GET"], include_in_schema=False)
app.router.add_api_route("/help/{path:path}", _serve_help, methods=["GET"], include_in_schema=False)

app.router.add_api_route(
    "/{full_path:path}", _serve_client, methods=["GET"], include_in_schema=False,
    route_class_override=api_aware_fallback(CONTEXT),
)

# Include the static client fallback in the same closed route inventory.
annotate_access_routes(app, CONTEXT.rstrip("/"))
# Agent (machine) routes are authenticated before rate limiting and paced by the
# Agent itself; the per-address limit must not refuse their claims.
exempt_machine_routes(app, limiter)

