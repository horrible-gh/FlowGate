import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, FileResponse
from flowgate.account.identity.auth.routes import router as _auth_router
from flowgate.workspace.document.core.routes import router as _documents_router
from flowgate.workspace.conversation.turns.document_routes import router as _conversation_turns_router
from flowgate.workspace.conversation.media.image_routes import router as _message_image_router
from flowgate.flow.workplan.plan.routes import router as _work_plan_router
from flowgate.delivery.report.tr2.routes import router as _tr2_router
from flowgate.account.settings.system.routes import router as _settings_system_router
from flowgate.account.identity.users.routes import router as _settings_users_router
from flowgate.account.identity.users.system_users_routes import router as _system_users_router
from flowgate.account.identity.workspaces.routes import router as _workspaces_router
from flowgate.workspace.project.settings.routes import router as _settings_project_router
from flowgate.workspace.project.settings.env_vars_routes import router as _env_vars_commands_router
from flowgate.account.settings.ai.routes import router as _ai_settings_router
from flowgate.ai.evaluation.routes import router as _ai_evaluation_router
from flowgate.ai.providers.connection_test_routes import router as _ai_connection_test_router
from flowgate.ai.groups.routes import router as _ai_group_router
from flowgate.workspace.project.dashboard.ai_overview_routes import router as _ai_overview_router
from flowgate.account.identity.rbac.routes import router as _rbac_router
from flowgate.flow.workflow.pipeline.routes import router as _workflow_router
from flowgate.account.identity.tokens.routes import router as _token_router
from flowgate.workspace.document.inbox.routes import router as _inbox_router
from flowgate.workspace.project.listing.routes import router as _list_router
from flowgate.interaction.help.routes import router as _help_router
from flowgate.workspace.document.core.v1_routes import router as _document_router
from flowgate.workspace.project.projects.routes import router as _project_router
from flowgate.workspace.project.flows.routes import router as _group_router
from flowgate.infra.events.sse_routes import router as _sse_router
from flowgate.workspace.question.qa_routes import router as _qa_router
from flowgate.workspace.question.tapi_routes import router as _q_tapi_router
from flowgate.flow.workflow.head_routes import router as _workflow_head_router
from flowgate.flow.workflow.decision.routes import router as _workflow_decision_router
from flowgate.workspace.project.modules.routes import router as _module_router
from flowgate.app.http.legacy_misc_routes import router as _legacy_misc_router
from flowgate.workspace.project.tree.routes import router as _tree_router
from flowgate.app.http.client_report_routes import router as _client_report_router
from flowgate.workspace.project.tree.file_transfer_routes import router as _file_transfer_router
from flowgate.workspace.project.projects.slug_routes import router as _slug_router
from flowgate.workspace.project.dashboard.routes import router as _dashboard_router
from flowgate.ai.source.tools.routes import router as _remote_router
from flowgate.delivery.verify.runs.routes import router as _test_run_router
from flowgate.ai.invoke.routes import router as _ai_invoke_router
from flowgate.ai.providers.engine_recipe_routes import router as _engine_recipe_router
from flowgate.delivery.gate.git_routes import router as _git_router
from flowgate.workspace.conversation.turns.routes import router as _conversation_worker_router
from flowgate.interaction.chat.runtime.settings_routes import router as _chat_settings_router
# the v0.2 Conversation contract (server/flowgate).
from flowgate.interaction.chat.session.routes import router as _conversation_router
# the v0.2 card (Node) run settings (server/flowgate/flow/card/settings).
from flowgate.flow.card.settings.routes import router as _card_settings_router
from flowgate.ai.roles.routes import router as _ai_roles_router
# a card line's write and the v0.2 card memos (server/flowgate/flow/card/documents, card_memos).
from flowgate.flow.card.documents.routes import router as _card_documents_router
from flowgate.flow.card.document_edit.routes import router as _card_document_edit_router
from flowgate.flow.graph.read.routes import router as _ai_graph_read_router
from flowgate.interaction.chat.control.routes import router as _chat_control_router
from flowgate.flow.card.memos.routes import router as _card_memos_router
from flowgate.flow.card.merge.routes import router as _card_merge_router
from flowgate.flow.workplan.deploy.routes import router as _work_plan_deploy_router
# the Graph Time Machine (server/flowgate/flow/graph/time_machine).
from flowgate.flow.graph.time_machine.routes import router as _graph_time_machine_router
# the confirm gate decision history (server/flowgate/delivery/gate/decisions).
from flowgate.delivery.gate.decisions.routes import router as _gate_decisions_router
from flowgate.interaction.chat.runtime.command_routes import router as _chat_command_router
# AI attachment upload requests, the user side (decision, preview, settings).
from flowgate.workspace.document.attachments.requests.routes import router as _attachment_request_router
from flowgate.account.settings.ui.routes import router as _ui_settings_router
from flowgate.workspace.voice.routes import router as _voice_router
from flowgate.workspace.voice.stream_routes import router as _voice_stream_router
# the Designer terminal: admin-only shell on the server PC.
from flowgate.workspace.terminal.routes import router as _terminal_router
from flowgate.workspace.conversation.media.audio_routes import router as _message_audio_router
from flowgate.ai.source.snapshot.routes import router as _snapshot_router
from flowgate.delivery.report.self_check.routes import router as _self_check_router
from flowgate.delivery.report.self_check.card_routes import router as _self_check_card_router
from flowgate.delivery.report.self_check.routes import draft_router as _self_check_draft_router
from flowgate.delivery.report.self_check.routes import group_router as _self_check_group_router
from flowgate.delivery.report.self_check.routes import recovery_router as _self_check_recovery_router
from flowgate.ai.agents.routes import router as _agent_router
from flowgate.ai.agents.job_routes import router as _agent_job_router
from flowgate.flow.graph.http.canvas_routes import router as _graph_canvas_router
from flowgate.flow.graph.http.graph_routes import router as _graph_definition_router
from flowgate.flow.graph.http.run_routes import router as _graph_run_router
from flowgate.app.http.request_scope_middleware import RequestScopeMiddleware
from flowgate.infra.observability import RequestIdMiddleware, install_access_log_redaction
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
from startup import run_all as _bootstrap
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
    _bootstrap()          # console encoding + pre-build PercentileTable
    install_server_logs()  # idempotent; see its definition below
    # Cooperative-shutdown signal for long-lived SSE streams. Without this, an
    # open EventSource keeps its response generator running forever, and uvicorn
    # waits on that in-flight connection — so the server only exits once the
    # browser is closed. SSE generators race this event and
    # stop promptly when it is set. (timeout_graceful_shutdown on every startup
    # path is the belt-and-suspenders backstop for any other stuck request.)
    app.state.shutdown_event = asyncio.Event()
    yield                  # ← server running
    app.state.shutdown_event.set()
    from flowgate.workspace.voice.service import manager as voice_manager
    from flowgate.workspace.voice import streams as voice_streams
    await asyncio.to_thread(voice_streams.shutdown)
    await asyncio.to_thread(voice_manager.shutdown)
    try:
        # no terminal shell (or anything it started) may outlive the server.
        from flowgate.workspace.terminal import sessions as terminal_sessions
        await asyncio.to_thread(terminal_sessions.manager.shutdown)
    except Exception:
        logger.warning("terminal session shutdown failed", exc_info=True)
    try:
        from flowgate.ai.source.snapshot import materialization as snapshot_materialization_service
        snapshot_materialization_service.shutdown()
    except Exception:
        logger.warning("snapshot cleanup shutdown failed", exc_info=True)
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


from flowgate.app.http.input_validation import reject_nul_input
from flowgate.infra.observability import unhandled_error_response

app = FastAPI(lifespan=lifespan, dependencies=[Depends(reject_nul_input)])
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


app.add_middleware(SlowAPIMiddleware)
# 4-8: one request = one DB read cache + one query measurement scope.
# add_middleware wraps the stack outward, so **the last middleware added runs first.**
# Placing this after SlowAPIMiddleware makes the scope outermost, measuring even requests
# rejected by rate limiting. An inner scope would omit those requests from statistics.
app.add_middleware(RequestScopeMiddleware)
# the durable group lease is the authoritative write boundary for every route.
app.add_middleware(GroupMutationPolicyMiddleware)
from flowgate.account.identity.auth.access_boundary import AccessBoundaryMiddleware, annotate_access_routes
app.add_middleware(AccessBoundaryMiddleware, routes=app.routes, context=CONTEXT)

# Legacy login/register endpoints removed — replaced by /flowgate/auth/login (B001 fix)
# app.include_router(login.router, prefix=f"{CONTEXT}/login", tags=["Login"])
# app.include_router(logout.router, prefix=f"{CONTEXT}/logout", tags=["Logout"])
# app.include_router(register.router, prefix=f"{CONTEXT}/register", tags=["Register"])
app.include_router(_auth_router, prefix=f"{CONTEXT}/auth", tags=["Auth"])
app.include_router(_documents_router, prefix=f"{CONTEXT}/api/v1", tags=["Documents"])
app.include_router(_conversation_turns_router, prefix=f"{CONTEXT}/api/v1", tags=["Documents"])
app.include_router(_message_image_router, prefix=f"{CONTEXT}/api/v1")
# Work plan (WP) routes live under the same /documents prefix but in their own module:
# documents.py is already 112KB and the plan paths share nothing with it but the prefix.
app.include_router(_work_plan_router, prefix=f"{CONTEXT}/api/v1", tags=["Documents"])
app.include_router(_tr2_router, prefix=f"{CONTEXT}/api/v1", tags=["Documents"])
app.include_router(_settings_system_router, prefix=f"{CONTEXT}/api/v1", tags=["SystemSettings"])
app.include_router(_settings_users_router, prefix=f"{CONTEXT}/api/v1", tags=["UserAdmin"])
app.include_router(_system_users_router, prefix=f"{CONTEXT}/api/v1", tags=["SystemUsers"])
app.include_router(_workspaces_router, prefix=f"{CONTEXT}/api/v1", tags=["Workspaces"])
app.include_router(_settings_project_router, prefix=f"{CONTEXT}/api/v1", tags=["ProjectSettings"])
app.include_router(_env_vars_commands_router, prefix=f"{CONTEXT}/api/v1", tags=["EnvVarsCommands"])
app.include_router(_ai_settings_router, prefix=f"{CONTEXT}/api/v1", tags=["AiSettings"])
app.include_router(_ai_evaluation_router, prefix=f"{CONTEXT}/api/v1", tags=["AiEvaluation"] )
app.include_router(_ai_connection_test_router, prefix=f"{CONTEXT}/api/v1", tags=["AiConnectionTest"])
app.include_router(_ai_group_router, prefix=f"{CONTEXT}/api/v1", tags=["AiGroups"])
app.include_router(_ai_overview_router, prefix=f"{CONTEXT}/api/v1", tags=["AiOverview"])
app.include_router(_rbac_router, prefix=f"{CONTEXT}/rbac", tags=["RBAC"])
app.include_router(_workflow_router, prefix=f"{CONTEXT}", tags=["Workflow"])
app.include_router(_token_router, prefix=f"{CONTEXT}", tags=["TokenIssue"])
app.include_router(_inbox_router, prefix=f"{CONTEXT}", tags=["Inbox"])
app.include_router(_list_router, prefix=f"{CONTEXT}", tags=["OutboundList"])
app.include_router(_help_router, prefix=f"{CONTEXT}", tags=["Help"])
app.include_router(_document_router, prefix=f"{CONTEXT}", tags=["OutboundDocument"])
app.include_router(_self_check_router, prefix=f"{CONTEXT}", tags=["TR Self-check"] )
app.include_router(_self_check_draft_router, prefix=f"{CONTEXT}", tags=["TR Self-check"])
app.include_router(_self_check_group_router, prefix=f"{CONTEXT}", tags=["TR Self-check"])
app.include_router(_self_check_recovery_router, prefix=f"{CONTEXT}", tags=["TR Self-check"])
app.include_router(_self_check_card_router, prefix=f"{CONTEXT}", tags=["TR Self-check"])
app.include_router(_project_router, prefix=f"{CONTEXT}", tags=["OutboundProject"])
app.include_router(_group_router, prefix=f"{CONTEXT}", tags=["OutboundGroup"])
app.include_router(_sse_router, prefix=f"{CONTEXT}", tags=["SSE"])
app.include_router(_qa_router, prefix=f"{CONTEXT}", tags=["QA"])
app.include_router(_q_tapi_router, prefix=f"{CONTEXT}", tags=["QTapi"])
app.include_router(_workflow_head_router, prefix=f"{CONTEXT}", tags=["WorkflowHead"])
app.include_router(_workflow_decision_router, prefix=f"{CONTEXT}", tags=["WorkflowDecision"])
app.include_router(_module_router, prefix=f"{CONTEXT}", tags=["Modules"])
app.include_router(_legacy_misc_router, prefix=f"{CONTEXT}", tags=["LegacyMisc"])
app.include_router(_tree_router, prefix=f"{CONTEXT}", tags=["Tree"])
app.include_router(_client_report_router, prefix=f"{CONTEXT}", tags=["Tree"])
app.include_router(_file_transfer_router, prefix=f"{CONTEXT}", tags=["FileTransfer"])
app.include_router(_slug_router, prefix=f"{CONTEXT}", tags=["Slug"])
app.include_router(_dashboard_router, prefix=f"{CONTEXT}", tags=["Dashboard"])
app.include_router(_remote_router, prefix=f"{CONTEXT}", tags=["RemoteTool"])
app.include_router(_test_run_router, prefix=f"{CONTEXT}", tags=["TestRun"])
app.include_router(_ai_invoke_router, prefix=f"{CONTEXT}", tags=["AiInvoke"])
app.include_router(_engine_recipe_router, prefix=f"{CONTEXT}", tags=["EngineRecipes"])
app.include_router(_git_router, prefix=f"{CONTEXT}", tags=["Git"])
app.include_router(_conversation_worker_router, prefix=f"{CONTEXT}", tags=["Conversation"])
app.include_router(_chat_settings_router, prefix=f"{CONTEXT}/api/v1", tags=["ChatSettings"])
app.include_router(_conversation_router, prefix=f"{CONTEXT}/api/v1", tags=["Conversation"])
# registered after the v0.2 Conversation router, which serves the same
# /chat-commands and /chat-activity paths first.
app.include_router(_chat_command_router, prefix=f"{CONTEXT}/api/v1", tags=["ChatCommands"])
app.include_router(_ui_settings_router, prefix=f"{CONTEXT}/api/v1", tags=["UiSettings"])
app.include_router(_voice_router, prefix=f"{CONTEXT}/api/v1")
app.include_router(_voice_stream_router, prefix=f"{CONTEXT}/api/v1")
app.include_router(_terminal_router, prefix=f"{CONTEXT}", tags=["Terminal"])
app.include_router(_message_audio_router, prefix=f"{CONTEXT}/api/v1")
app.include_router(_attachment_request_router, prefix=f"{CONTEXT}/api/v1", tags=["AttachmentRequests"])
app.include_router(_snapshot_router, prefix=f"{CONTEXT}", tags=["Snapshots"])
app.include_router(_agent_router, prefix=f"{CONTEXT}/api/v1", tags=["Agents"])
app.include_router(_agent_job_router, prefix=f"{CONTEXT}/api/v1", tags=["AgentJobs"])
app.include_router(_graph_canvas_router, prefix=f"{CONTEXT}", tags=["GraphCanvas"])
app.include_router(_graph_definition_router, prefix=f"{CONTEXT}", tags=["GraphDefinition"])
app.include_router(_graph_run_router, prefix=f"{CONTEXT}", tags=["GraphRun"])
app.include_router(_card_settings_router, prefix=f"{CONTEXT}", tags=["CardSettings"])
app.include_router(_ai_roles_router, prefix=f"{CONTEXT}", tags=["AiSettings"])
app.include_router(_card_documents_router, prefix=f"{CONTEXT}", tags=["CardDocuments"])
app.include_router(_card_document_edit_router, prefix=f"{CONTEXT}", tags=["CardDocumentEdit"])
app.include_router(_ai_graph_read_router, prefix=f"{CONTEXT}", tags=["AiGraphRead"])
# chat control tower stage 1 (CLI chat: place work cards, start the Flow's run).
app.include_router(_chat_control_router, prefix=f"{CONTEXT}", tags=["ChatControl"])
app.include_router(_card_memos_router, prefix=f"{CONTEXT}", tags=["CardMemos"])
app.include_router(_card_merge_router, prefix=f"{CONTEXT}", tags=["CardMerge"])   # 
app.include_router(_work_plan_deploy_router, prefix=f"{CONTEXT}", tags=["WorkPlanDeploy"])
app.include_router(_graph_time_machine_router, prefix=f"{CONTEXT}", tags=["GraphTimeMachine"])
app.include_router(_gate_decisions_router, prefix=f"{CONTEXT}", tags=["GateDecisions"])
# Every mutation route must carry an inventory classification. Group routes also name
# the standard resolver used by GroupMutationPolicyMiddleware.
annotate_mutation_routes(app)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGIN,
    allow_credentials=resolve_allow_credentials(ALLOWED_ORIGIN),
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition", "X-Request-ID"],
)
# added last, so it is the outermost layer -- every response
# (CORS preflight, rate-limit rejections, errors) carries X-Request-ID, and handlers such as
# /auth/refresh can put the same id in their log lines.
app.add_middleware(RequestIdMiddleware)
# The SSE stream passes the access token as ?token=; keep its value out of the uvicorn access log.
install_access_log_redaction()


def install_server_logs() -> None:
    """flowgate.v02test.0050 T0005: every WARNING+ record (root logger and uvicorn.error) also goes to the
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
from .client_fallback import api_aware_fallback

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


app.router.add_api_route(
    "/{full_path:path}", _serve_client, methods=["GET"], include_in_schema=False,
    route_class_override=api_aware_fallback(CONTEXT),
)

# Include the static client fallback in the same closed route inventory.
annotate_access_routes(app, CONTEXT.rstrip("/"))

