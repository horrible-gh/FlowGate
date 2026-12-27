"""Central actor-aware mutation policy and route inventory metadata."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Literal, Optional
from urllib.parse import unquote

import anyio.to_thread
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from flowgate.workspace.document.repository import documents as db_documents
from flowgate.ai.invoke.repository import group_ai_leases as db_leases

MutationResource = Literal["group", "project_substrate", "personal", "system"]
MUTATION_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MutationPrincipal:
    kind: Literal["human", "worker", "system"]
    user_id: Optional[str] = None
    token_id: Optional[str] = None
    group_id: Optional[str] = None
    doc_ref: Optional[str] = None
    run_id: Optional[str] = None
    action_scope: Optional[str] = None


class MutationPolicyError(Exception):
    def __init__(self, status_code: int, code: str, message: str, **fields: Any):
        super().__init__(message)
        self.status_code = status_code
        self.error = {"code": code, "message": message, **fields}

    def body(self) -> dict:
        return {"error": self.error}


def human_principal(user: Optional[dict] = None) -> MutationPrincipal:
    user = user or {}
    return MutationPrincipal(kind="human", user_id=user.get("user_id") or user.get("id"))


def worker_principal(token: dict) -> MutationPrincipal:
    return MutationPrincipal(
        kind="worker",
        user_id=token.get("issued_to"),
        token_id=token.get("token_id"),
        group_id=token.get("group_id"),
        doc_ref=token.get("doc_ref"),
        run_id=token.get("ai_run_id"),
        action_scope=token.get("action_scope"),
    )


def system_principal(
    *, user_id: Optional[str] = "system", group_id: Optional[str] = None,
    run_id: Optional[str] = None,
) -> MutationPrincipal:
    """Trusted internal mutation context for server-owned completion hooks."""
    return MutationPrincipal(
        kind="system", user_id=user_id, group_id=group_id, run_id=run_id
    )


def principal_from_request(request: Request) -> MutationPrincipal:
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return MutationPrincipal(kind="human")
    raw = auth[7:]
    try:
        from flowgate.account.identity.tokens import service as token_service
        token = token_service.inspect_for_replay(raw)
    except Exception:
        return MutationPrincipal(kind="human")
    return worker_principal(token)


def _lease_run_live(run_id: Optional[str]) -> bool:
    """SS3 cause 3 / is the lease's OWN run still alive?

    Shares ai_invoke_service.is_run_live so the 423 body and the screen it drives
    can never again say two different things. Deferred import -- mutation_policy is
    imported by app startup, ai_invoke_service is not (see _record_denied_mutation).
    Fails toward True ("assume it's real") on any lookup trouble, so an inability to
    answer never turns into an invitation to force-unlock a run that is actually busy.
    """
    if not run_id:
        return False
    try:
        from flowgate.ai.invoke import service as ai_invoke_service
        return ai_invoke_service.is_run_live(str(run_id))
    except Exception:
        return True


def _locked(lease: dict) -> MutationPolicyError:
    run_id = lease.get("run_id")
    return MutationPolicyError(
        423,
        "GROUP_AI_RUN_LOCKED",
        "Modification not allowed while an AI run owns this group.",
        group_id=lease.get("group_id"),
        run_id=run_id,
        run_live=_lease_run_live(run_id),
    )


def _keep_execution(run_id: str, group_id: str, operation: str) -> None:
    """The heartbeat of the worker's Graph execution; 403 when it no longer owns one."""
    from flowgate.flow.graph.ports import graph_execution_hooks
    try:
        graph_execution_hooks.call("heartbeat", run_id)
    except graph_execution_hooks.ExecutionLeaseLost as exc:
        raise MutationPolicyError(
            403, "GRAPH_EXECUTION_LEASE_LOST", "This worker no longer owns its Graph execution.",
            group_id=group_id, run_id=run_id, operation=operation,
        ) from exc


def assert_group_mutation_allowed(
    group_id: Optional[str], principal: MutationPrincipal, operation: str,
) -> Optional[dict]:
    """Authorize one group mutation against the durable lease owner."""
    if not group_id:
        return None
    lease = db_leases.get_active(group_id)
    if lease is None:
        # Graph workers own an execution lease, not a group lease.
        if principal.kind == "worker" and principal.group_id == group_id and principal.run_id:
            _keep_execution(str(principal.run_id), group_id, operation)
        return None
    if principal.kind == "system":
        return lease
    if principal.kind != "worker":
        raise _locked(lease)
    owner_match = (
        principal.group_id == group_id
        and principal.token_id
        and principal.token_id == lease.get("token_id")
        and principal.run_id
        and principal.run_id == lease.get("run_id")
        and principal.action_scope
        and principal.action_scope == lease.get("action_scope")
    )
    if not owner_match:
        raise MutationPolicyError(
            403,
            "GROUP_AI_RUN_OWNER_MISMATCH",
            "This worker token does not own the active group lease.",
            group_id=group_id,
            run_id=lease.get("run_id"),
            operation=operation,
        )
    db_leases.heartbeat(group_id, str(lease["run_id"]))
    _keep_execution(str(lease["run_id"]), group_id, operation)
    return lease


def assert_project_substrate_mutation_allowed(
    project_id: Optional[str], principal: MutationPrincipal, operation: str,
) -> None:
    """Classification hook reserved for the follow-up project-level policy.

    Group 0378 intentionally does not block shared project substrate mutations; it only
    requires that they are inventory-classified instead of being mistaken for group writes.
    """
    return None


def mutation_error_response(exc: MutationPolicyError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content=exc.body())


def group_id_from_doc_id(doc_id: Optional[str]) -> Optional[str]:
    if not doc_id:
        return None
    try:
        row = db_documents.get_by_id(doc_id)
    except Exception:
        row = None
    if row and row.get("group_id"):
        return str(row["group_id"])
    match = re.match(r"^(.+)\.[^.]+$", str(doc_id))
    return match.group(1) if match else None


def _find(mapping: Any, names: set[str]) -> Optional[str]:
    if isinstance(mapping, dict):
        for key in names:
            value = mapping.get(key)
            if isinstance(value, (str, int)) and str(value).strip():
                return str(value).strip()
        for value in mapping.values():
            found = _find(value, names)
            if found:
                return found
    elif isinstance(mapping, list):
        for value in mapping:
            found = _find(value, names)
            if found:
                return found
    return None


def _json_body(raw: bytes) -> Any:
    if not raw:
        return {}
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {}


def _multipart_value(raw: bytes, name: str) -> Optional[str]:
    if not raw:
        return None
    pattern = rb'name="' + re.escape(name.encode()) + rb'"[^\r\n]*\r?\n\r?\n([^\r\n]+)'
    match = re.search(pattern, raw)
    return match.group(1).decode("utf-8", "replace").strip() if match else None


def _path_candidate(path: str, markers: tuple[str, ...]) -> Optional[str]:
    segments = [unquote(part) for part in path.split("/") if part]
    for marker in markers:
        try:
            index = segments.index(marker)
        except ValueError:
            continue
        if index + 1 < len(segments):
            value = segments[index + 1]
            if value not in {"transitions", "archive", "restore", "purge", "git"}:
                return value
    return None


# The body ``group_id`` of these is a test case group of the Flow, not the Flow.
_FLOW_CASE_GROUP_PATH = re.compile(
    r"^(?:/flowgate)?/api/v1/flows/[^/]+/(?:test-cases|test-case-groups/assign)/?$")


async def resolve_request_group(
    request: Request, principal: MutationPrincipal,
) -> Optional[str]:
    for name in ("group_id", "gid", "group_name"):
        value = request.query_params.get(name)
        if value:
            return value
    path = request.url.path
    direct = _path_candidate(path, ("groups", "group"))
    if direct:
        return direct

    raw = await request.body()
    body = _json_body(raw)
    if isinstance(body, dict) and _FLOW_CASE_GROUP_PATH.search(path):
        body = {name: value for name, value in body.items() if name != "group_id"}
    direct = _find(body, {"group_id", "gid", "group_name"})
    if not direct:
        direct = _multipart_value(raw, "group_id")
    if direct:
        return direct

    doc_id = _find(body, {"doc_id", "doc_ref", "document_id", "target_doc_id"})
    if not doc_id:
        doc_id = _path_candidate(path, ("documents", "document", "workflow", "queries"))
    # this reads one document from the DB — run off the event loop for the
    # same reason as the dispatch comment above.
    resolved = await anyio.to_thread.run_sync(group_id_from_doc_id, doc_id)
    if resolved:
        return resolved

    # Worker-only surfaces such as /remote/write carry the group on the token, not the URL.
    return principal.group_id if principal.kind == "worker" else None


_SYSTEM_PATHS = (
    re.compile(r"/(?:api/v1/)?ai-invoke(?:/|$)"),
    re.compile(r"/(?:auth|rbac)(?:/|$)"),
    re.compile(r"/(?:events|health)(?:/|$)"),
)
_PERSONAL_PATHS = (
    re.compile(r"/(?:chat-settings|notification-seen|ui-settings|user-chat-settings)(?:/|$)"),
)


def is_policy_control_path(path: str) -> bool:
    """Run start/resume, cancel/pause, the manual lease release, and the explicit
    paused-chain release all own the lease lifecycle, so none of them may self-block
    (the earlier implementation adds the lease-release case; the earlier implementation adds the paused-
    chain DELETE -- its own internal active-run/lease conflict judgement in
    release_paused_chain still runs, this only keeps the group mutation lease
    middleware from pre-empting it).

    adds the finished-card removal for the same reason as the paused DELETE:
    clearing a leftover card is how a user gets rid of the wreckage a stuck group left
    behind, so the very lease that group is holding must not be what refuses it. The
    service still makes its own judgement -- a run that is genuinely still live answers
    409 `run_still_active`."""
    if "ai-invoke" not in path:
        return False
    return bool(
        re.search(r"/(?:start|resume)$", path)
        or re.search(r"/(?:cancel|pause)$", path)
        or re.search(r"/leases/[^/]+/release$", path)
        or re.search(r"/paused/[^/]+$", path)
        or re.search(r"/runs/[^/]+/card$", path)
    )


# the two human routes the group AI-run lease must
# never block. [new chat] creates a standalone CH (no worktree, no sequence; the number
# is protected by the numbering CAS/retry), and a command decision is how the user
# answers the very run that holds the lease while it waits. Matched with or without the
# /flowgate context prefix. The CLI `POST /chat-commands` is NOT exempt: its worker token
# passes the lease check as the lease owner.
_CONVERSATION_CREATE_PATH = re.compile(r"^(?:/flowgate)?/api/v1/conversations/?$")
# the one AI title of a just-created standalone CH. The first send may
# start the chat's AI run at once, and the title write must not then be refused by it;
# the handler only ever touches that CH's title, compare-and-set.
_CONVERSATION_AUTO_TITLE_PATH = re.compile(r"^(?:/flowgate)?/api/v1/conversations/[^/]+/auto-title/?$")
_CHAT_COMMAND_DECISION_PATH = re.compile(r"^(?:/flowgate)?/api/v1/chat-commands/[^/]+/decision/?$")
_CHAT_COMMAND_WORKER_PATH = re.compile(r"^(?:/flowgate)?/api/v1/chat-commands(?:/[^/]+)?/?$")
# A chat AI's self-check of test cases, decided and waited for like a chat command: the person answers the run that
# holds the lease, and the run's own token passes the lease check as its owner.
_CASE_SELF_CHECK_DECISION_PATH = re.compile(r"^(?:/flowgate)?/api/v1/case-self-checks/[^/]+/decision/?$")
_CASE_SELF_CHECK_WORKER_PATH = re.compile(r"^(?:/flowgate)?/api/v1/case-self-checks/?$")
# AI attachment upload requests. A person's decision is how the
# user answers a request while (or after) the AI that made it works in the same group, so the
# AI-run lease must never refuse it -- the handler checks project.document.update, the archived /
# disposed group and the document guard itself. The AI's own intake only stages a file in a
# server-owned area (no document, no group state changes) and authenticates its live run
# token itself, so it is not held up by another run's lease either: a request is never what
# stops an AI run.
_ATTACHMENT_REQUEST_DECISION_PATH = re.compile(r"^(?:/flowgate)?/api/v1/attachment-requests/[^/]+/decision/?$")
_ATTACHMENT_REQUEST_WORKER_PATH = re.compile(r"^(?:/flowgate)?/api/v1/attachment-requests/?$")
# The bulk decision (approve all / reject all) runs every item through the same single decision.
_ATTACHMENT_REQUEST_BULK_DECISION_PATH = re.compile(r"^(?:/flowgate)?/api/v1/attachment-requests/decisions/?$")
# Chat AI evidence delete requests, the same way: the chat AI's request changes nothing until a person decides, and a
# person's decision answers while (or after) the chat run works in the same group.
_EVIDENCE_DELETE_REQUEST_DECISION_PATH = re.compile(
    r"^(?:/flowgate)?/api/v1/evidence-delete-requests/(?:[^/]+/decision|decisions)/?$")
_EVIDENCE_DELETE_REQUEST_WORKER_PATH = re.compile(r"^(?:/flowgate)?/api/v1/evidence-delete-requests/?$")
# B: a chat error record is the user's own history of a refused request
# (a send, an AI call, a command decision) -- often refused while the chat's own AI run holds
# the lease. It writes only a per-user event row, so the lease must not refuse it.
_CHAT_ERROR_RECORD_PATH = re.compile(r"^(?:/flowgate)?/api/v1/chat-activity/[^/]+/errors/?$")
# The user's own chat settings (mode, AI, limits). Pressing read is how a user takes the edit right from the very chat
# run that holds the lease, so the lease must not refuse the save. It writes only that user's rows.
_CHAT_SETTINGS_PATH = re.compile(r"^(?:/flowgate)?/api/v1/me/chat-settings/?$")


_FLOW_ATTACHMENT_PATH = re.compile(r"^(?:/flowgate)?/api/v1/flows/[^/]+/attachments(?:/[^/]+)?/?$")
_FLOW_ATTACHMENT_ZIP_PATH = re.compile(r"^(?:/flowgate)?/api/v1/flows/[^/]+/attachments-zip/?$")


_MESSAGE_IMAGE_PATH = re.compile(r"^(?:/flowgate)?/api/v1/flows/[^/]+/message-(?:images|texts|audio)(?:/[^/]+)?/?$")
_SESSION_TURN_PATH = re.compile(r"^(?:/flowgate)?/api/v1/documents/[^/]+/conversation/turn/?$")


def is_group_lease_exempt_path(path: str, method: str = "POST") -> bool:
    """Explicit lease exemptions, next to -- not inside --
    ``is_policy_control_path``, whose ai-invoke meaning stays unchanged. The handlers
    still check permission and group state themselves."""
    verb = str(method or "").upper()
    # Message images and session appends do not modify the worker's source tree.
    # Their handlers retain project permission and disposed/closed document checks.
    if _MESSAGE_IMAGE_PATH.search(path) and verb in {"POST", "DELETE"}:
        return True
    if _SESSION_TURN_PATH.search(path) and verb == "POST":
        return True
    # Files are outside the source worktree. Their handlers enforce project RBAC,
    # open Flow state, expected hashes and the same Flow guard used by AI approval.
    if _FLOW_ATTACHMENT_PATH.search(path) and verb in {"POST", "DELETE"}:
        return True
    if _FLOW_ATTACHMENT_ZIP_PATH.search(path) and verb == "POST":
        return True
    if _CHAT_SETTINGS_PATH.search(path) and verb == "PATCH":
        return True
    if verb != "POST":
        return False
    return bool(_CONVERSATION_CREATE_PATH.search(path) or _CONVERSATION_AUTO_TITLE_PATH.search(path)
                or _CHAT_COMMAND_DECISION_PATH.search(path)
                or _CASE_SELF_CHECK_DECISION_PATH.search(path)
                or _ATTACHMENT_REQUEST_DECISION_PATH.search(path)
                or _ATTACHMENT_REQUEST_BULK_DECISION_PATH.search(path)
                or _ATTACHMENT_REQUEST_WORKER_PATH.search(path)
                or _EVIDENCE_DELETE_REQUEST_DECISION_PATH.search(path)
                or _EVIDENCE_DELETE_REQUEST_WORKER_PATH.search(path)
                or _CHAT_ERROR_RECORD_PATH.search(path))


def classify_mutation_route(path: str, methods: set[str]) -> tuple[MutationResource, str]:
    if not (methods & MUTATION_METHODS):
        return "system", "read_only"
    if _MESSAGE_IMAGE_PATH.search(path):
        return "group", "message_images_lease_exempt"
    if _SESSION_TURN_PATH.search(path):
        return "group", "conversation_turn_lease_exempt"
    # explicit reasons for the Conversation routes.
    if _CONVERSATION_CREATE_PATH.search(path):
        return "group", "conversation_create_lease_exempt"
    if _CONVERSATION_AUTO_TITLE_PATH.search(path):
        return "group", "conversation_auto_title_lease_exempt"
    if _CHAT_COMMAND_DECISION_PATH.search(path):
        return "personal", "chat_command_decision"
    if _CHAT_COMMAND_WORKER_PATH.search(path):
        return "system", "chat_command_worker"
    if _CASE_SELF_CHECK_DECISION_PATH.search(path):
        return "personal", "case_self_check_decision"
    if _CASE_SELF_CHECK_WORKER_PATH.search(path):
        return "system", "case_self_check_worker"
    if _CHAT_ERROR_RECORD_PATH.search(path):
        return "personal", "chat_error_record"
    if _ATTACHMENT_REQUEST_DECISION_PATH.search(path):
        return "group", "attachment_request_decision_lease_exempt"
    if _ATTACHMENT_REQUEST_BULK_DECISION_PATH.search(path):
        return "group", "attachment_request_bulk_decision_lease_exempt"
    if _ATTACHMENT_REQUEST_WORKER_PATH.search(path):
        return "system", "attachment_request_worker"
    if _EVIDENCE_DELETE_REQUEST_DECISION_PATH.search(path):
        return "group", "evidence_delete_request_decision_lease_exempt"
    if _EVIDENCE_DELETE_REQUEST_WORKER_PATH.search(path):
        return "system", "evidence_delete_request_worker"
    if _FLOW_ATTACHMENT_PATH.search(path) or _FLOW_ATTACHMENT_ZIP_PATH.search(path):
        return "group", "flow_attachments_lease_exempt"
    if any(p.search(path) for p in _PERSONAL_PATHS):
        return "personal", "per_user_state"
    if any(p.search(path) for p in _SYSTEM_PATHS):
        return "system", "run_or_auth_control"
    if (
        any(token in path for token in ("{group_id}", "{gid}", "{doc_id}", "{doc_ref}"))
        or any(token in path for token in ("/inbox", "/remote/", "/workflow/", "/documents", "/queries", "/answers", "/git/", "/files/upload"))
    ):
        return "group", "standard_group_resolver"
    if "/projects" in path or "/settings" in path:
        return "project_substrate", "0378_follow_up_scope"
    return "system", "explicit_non_group_route"


def iter_mutation_routes(app: FastAPI):
    """Yield (APIRoute, effective_path) through FastAPI's lazy included routers."""
    seen: set[tuple[int, str]] = set()

    def walk(routes, prefix: str = ""):
        for route in routes:
            if isinstance(route, APIRoute):
                effective_path = f"{prefix}{route.path}"
                key = (id(route), effective_path)
                if key not in seen:
                    seen.add(key)
                    if set(route.methods or set()) & MUTATION_METHODS:
                        yield route, effective_path
                continue
            original = getattr(route, "original_router", None)
            context = getattr(route, "include_context", None)
            if original is not None:
                child_prefix = f"{prefix}{getattr(context, 'prefix', '') or ''}"
                yield from walk(getattr(original, "routes", []), child_prefix)

    yield from walk(app.routes)


def annotate_mutation_routes(app: FastAPI) -> None:
    """Attach mandatory inventory metadata to every mutation APIRoute."""
    for route, effective_path in iter_mutation_routes(app):
        methods = set(route.methods or set())
        resource, reason = classify_mutation_route(effective_path, methods)
        route.mutation_resource = resource
        route.mutation_reason = reason
        route.group_resolver = "path_query_body_doc_or_worker" if resource == "group" else None
        extra = dict(route.openapi_extra or {})
        extra["x-flowgate-mutation-resource"] = resource
        extra["x-flowgate-mutation-reason"] = reason
        if route.group_resolver:
            extra["x-flowgate-group-resolver"] = route.group_resolver
        route.openapi_extra = extra

class GroupMutationPolicyMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if (
            request.method.upper() not in MUTATION_METHODS
            or is_policy_control_path(request.url.path)
            # [new chat] and command decisions.
            or is_group_lease_exempt_path(request.url.path, request.method)
        ):
            return await call_next(request)
        # the two steps below read the DB synchronously (token lookup, lease
        # lookup) and write to it (heartbeat). dispatch is an async function **every** mutating
        # request passes through, so calling those reads inline stalls every other request for
        # that duration — the exact defect 0275/0279 removed from route handlers, still sitting
        # where all traffic passes. (It stayed hidden because that guard only looked at
        # `@router.*` and never at middleware.) It moves to a worker thread — same verdicts, same order, only a different thread.
        principal = await anyio.to_thread.run_sync(principal_from_request, request)
        group_id = await resolve_request_group(request, principal)
        if group_id:
            try:
                await anyio.to_thread.run_sync(
                    assert_group_mutation_allowed,
                    group_id,
                    principal,
                    f"{request.method.upper()} {request.url.path}",
                )
            except MutationPolicyError as exc:
                await _record_denied_mutation(exc, request, principal)
                return mutation_error_response(exc)
        return await call_next(request)


async def _record_denied_mutation(
    exc: MutationPolicyError, request: Request, principal: Optional[MutationPrincipal] = None,
) -> None:
    """Leave the refusal on the AI run that owns the lease.

    Until now a denial was a bare 403/423 on the wire and nothing else: the run record kept
    an empty error list and exit code 0, so the only account of the regression's three dead reviews
    was a sentence each worker volunteered in its last message. The lease names the run, so
    the run can be told.

    Two hard constraints, both from the earlier implementation:

    * `dispatch` is async. Calling the DB/registry write inline would trip the event-loop
      blocking guard (`test_event_loop_blocking_*`), and wrapping it in a helper does not
      launder it — the work goes to a worker thread via `anyio.to_thread`.
    * Observability must never break the gate. The import is deferred (mutation_policy is
      imported by app startup, ai_invoke_service is not) and every failure is swallowed, so
      the original 403/423 always reaches the caller.
    """
    run_id = exc.error.get("run_id")
    if not run_id:
        return
    group_id = exc.error.get("group_id")
    code = str(exc.error.get("code") or "")
    operation = f"{request.method.upper()} {request.url.path}"
    # WHOSE refusal this is decides where it lands. A worker turned away is the run failing
    # — that belongs in the run's own error list and ends the run. A person turned
    # away is the lease doing its job while the AI works; filing that as the AI's error
    # would put a row on nearly every run and would eventually relabel a healthy run as
    # failed. Both are still recorded, in the two different places.
    by_worker = principal is not None and principal.kind == "worker"

    def _mark() -> None:
        from flowgate.ai.invoke import service as ai_invoke_service

        ai_invoke_service.mark_group_lease_denied(
            group_id=str(group_id) if group_id else None,
            run_id=str(run_id),
            code=code,
            operation=operation,
            status_code=exc.status_code,
            by_worker=by_worker,
        )

    try:
        await anyio.to_thread.run_sync(_mark)
    except Exception:
        logger.warning(
            "group lease denial record failed for run %s (ignored)", run_id, exc_info=True,
        )