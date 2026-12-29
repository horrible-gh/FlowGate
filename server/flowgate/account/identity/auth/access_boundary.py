"""Authentication and minimum project access before routing or body validation.

The checked-in inventory is deliberately exact: adding an endpoint or method
requires an access classification. Handler-specific write/ownership checks still
apply after this boundary. Database work never runs on the event loop.
"""
from __future__ import annotations

import email.message
import json
from pathlib import Path

import anyio.to_thread
from fastapi import HTTPException, Request
from fastapi.routing import APIRoute
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import ClientDisconnect
from starlette.responses import JSONResponse, Response
from starlette.routing import Match, Mount, Route

from flowgate.account.identity.auth.middleware import SignInExpired, get_current_user, verify_token
from flowgate.account.identity.rbac import access
from flowgate.infra.observability import current_request_id, mark_sign_in_expired
from flowgate.infra.process import route_logging

_log = route_logging.get_logger(__name__)

INVENTORY = json.loads(Path(__file__).with_name("access_inventory.json").read_text(encoding="utf-8"))
TARGETS = {
    "project_id": "project", "project": "project", "p": "project",
    "group_id": "group", "gid": "group", "flow_id": "group",
    "doc_id": "document", "doc_ref": "document", "document_id": "document",
    "prev_doc_id": "document", "parent_doc_id": "document",
    "target_doc_id": "document", "tr_doc_id": "document", "ts_id": "document",
}


ROUTE_ANSWERS_MISSING_PROJECT = {"GET /api/v1/projects/{project_id}/ai-overview"}
# Routes that tell a missing document with an error code of their own, to a signed-in person.
ROUTE_ANSWERS_MISSING_DOCUMENT = {"POST /api/v1/documents/{doc_id}/conversation/turns/{seq}/edge-allowance"}
# The only routes a signed-in user still on an issued password may use, matched by exact method and path.
PASSWORD_CHANGE_ROUTES = frozenset({"POST /auth/password/change", "GET /auth/me", "POST /auth/logout"})
# Routes of a Flow whose body ``group_id`` is a test case group of that Flow, not a Flow: the handler looks it up in it.
CASE_GROUP_BODY_ROUTES = frozenset({"POST /api/v1/flows/{flow_id}/test-cases",
                                    "POST /api/v1/flows/{flow_id}/test-case-groups/assign"})
# Reads the settings screen repeats every second while a tool is installed or signed in (up to 15 minutes).
# The default limit counts per address and URL: they used it up within two minutes, and the cancel with it.
FOLLOW_ROUTES = frozenset({"GET /api/v1/system/tools/installs/{install_id}",
                           "GET /api/v1/system/tools/logins/{login_id}"})
# The public help site: every page loads the same style and script files, so people sharing one address
# would use up the default limit of those files first and see broken pages.
HELP_ROUTES = frozenset({"GET /help", "GET /help/{path}"})
# Lists the notification bell and its window repeat every five seconds for as long as the app is open. Under the
# default limit new questions, runs and results stopped showing within minutes.
NOTIFICATION_ROUTES = frozenset({"GET /api/v1/q", "GET /api/v1/notifications", "GET /api/v1/merge-items",
                                 "GET /api/v1/ai-invoke/active-all", "GET /api/v1/ai-invoke/flow-activity"})


def route_key(route, method, context):
    path = route.path_format
    if context and path.startswith(context + "/"):
        path = path[len(context):]
    return method + " " + path


def annotate_access_routes(app, context):
    missing = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            if isinstance(route, Mount) and route.name != "app_assets":
                missing.append("MOUNT " + route.path)
            elif isinstance(route, Route) and route.name not in {"openapi", "swagger_ui_html", "swagger_ui_redirect", "redoc_html"}:
                missing.append("ROUTE " + route.path)
            continue
        policies = {}
        for method in sorted(route.methods):
            key = route_key(route, method, context)
            policy = INVENTORY.get(key)
            if policy not in {"public", "authenticated", "machine", "project:project.document.read",
                              "project:project.git.read", "project:project.git.write"}:
                missing.append(key)
            policies[method] = policy
        route.access_policies = policies
    if missing:
        raise RuntimeError("Unclassified access routes: " + ", ".join(missing))


def exempt_machine_routes(app, limiter):
    """Exempt machine-authenticated Agent routes from the rate limiter.

    Call after annotate_access_routes. AccessBoundaryMiddleware runs before
    SlowAPIMiddleware and authenticates these routes first, so the default
    per-client-address limit only ever counted requests from Agents holding
    a valid credential. Heartbeats had their own counter, so an exhausted
    claim counter left the Agent online while every claim was refused with
    429 before it was recorded. Agents pace their own polling and back off
    on 429/5xx. Public routes, including enrollment, stay limited.

    slowapi exempts by handler name, so a handler shared with a non-machine
    route would exempt that route too; that is refused at startup.
    """
    machine, other = {}, set()
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        name = f"{route.endpoint.__module__}.{route.endpoint.__name__}"
        policies = set(getattr(route, "access_policies", {}).values())
        if policies == {"machine"}:
            machine[name] = route.endpoint
        else:
            other.add(name)
    shared = sorted(set(machine) & other)
    if shared:
        raise RuntimeError("Machine route handlers are shared with other routes: " + ", ".join(shared))
    for endpoint in machine.values():
        limiter.exempt(endpoint)
    return sorted(machine)


def authenticate(raw, *, replay=False, machine=False, key=""):
    if not raw:
        raise HTTPException(401, "Not authenticated", headers={"WWW-Authenticate": "Bearer"})
    if machine:
        from flowgate.ai.agents.routes import svc
        from flowgate.ai.agents.registry import AgentError
        try:
            return {"machine": svc().authenticate(raw)}
        except AgentError as exc:
            raise HTTPException(exc.status, exc.code) from exc
    # JWT errors cannot turn a signed session into a worker identity.
    if raw.count(".") == 2:
        user = get_current_user(verify_token(raw))
        if user.get("first_login_required") and key not in PASSWORD_CHANGE_ROUTES:
            raise HTTPException(403, "password_change_required")
        return {"user": user}
    from flowgate.account.identity.tokens import service as token_service
    token = token_service.inspect_for_replay(raw) if replay else token_service.verify(raw)
    from flowgate.ai.source.auth_outbound import _load_active_user
    user = _load_active_user(token.get("issued_to"))
    if not user or not user.get("is_active"):
        raise HTTPException(401, "User account is inactive")
    access.require(user, token.get("project"), access.READ_PERMISSION)
    return {"user": user, "worker": token}


def fastapi_reads_json(content_type):
    """Mirror FastAPI's body parsing: no Content-Type, application/json or application/*+json."""
    if not content_type:
        return True
    message = email.message.Message()
    message["content-type"] = content_type
    if message.get_content_maintype() != "application":
        return False
    subtype = message.get_content_subtype()
    return subtype == "json" or subtype.endswith("+json")


def check_projects(identity, values, permission, *, route_answers_missing_project=False,
                   route_answers_missing_document=False, read_request=False):
    from flowgate.workspace.document.repository import documents
    from flowgate.workspace.project.repository import groups, projects
    resolved = set()
    explicit = set()
    stored = set()
    for field, value in values:
        kind = TARGETS.get(field)
        if not kind or value is None or value == "":
            continue
        if not isinstance(value, (str, int)) or isinstance(value, bool):
            raise HTTPException(422, "Invalid resource identifier")
        value = str(value).strip()
        if not value:
            continue
        row = {"project": projects, "group": groups, "document": documents}[kind].get_by_id(value)
        if not row:
            if (kind == "project" and route_answers_missing_project
                    or kind == "document" and route_answers_missing_document):
                continue
            raise HTTPException(404, "Resource not found")
        project = row.get("project_id")
        if not project:
            raise HTTPException(403, "Resource has no project")
        resolved.add(project)
        (explicit if kind == "project" else stored).add(project)
    # A caller may not pair its own project's URL with another project's target,
    # even when the caller happens to have membership in both projects.
    if explicit and stored and not stored.issubset(explicit):
        raise HTTPException(403, "Project/resource mismatch")
    worker = identity.get("worker")
    # A chat token reads as the user who called the chat: a read request
    # (GET/HEAD on a document-read route) may target another project, which that
    # user must still be allowed to read (``access.require`` below). Every other
    # worker token, and every chat request that is not such a read, stays on the
    # token's own project.
    chat_read = bool(read_request and worker and worker.get("action_scope") == "chat"
                     and permission == access.READ_PERMISSION)
    for project in resolved:
        if worker and worker.get("project") != project and not chat_read:
            raise HTTPException(403, "Worker project mismatch")
        access.require(identity["user"], project, permission)


class AccessBoundaryMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, *, routes, context):
        super().__init__(app)
        self.routes = routes
        self.context = context.rstrip("/")

    async def dispatch(self, request: Request, call_next):
        route = None
        child = {}
        for candidate in self.routes:
            match, candidate_scope = candidate.matches(request.scope)
            if match == Match.FULL:
                route, child = candidate, candidate_scope
                break
        if route is None:
            return await call_next(request)
        if not isinstance(route, APIRoute):
            # Static mounts are public. FastAPI documentation is authenticated.
            if getattr(route, "name", None) == "app_assets":
                return await call_next(request)
            policy = "authenticated" if getattr(route, "name", None) in {
                "openapi", "swagger_ui_html", "swagger_ui_redirect", "redoc_html"
            } else None
        else:
            policy = getattr(route, "access_policies", {}).get(request.method)
        if policy == "public":
            if route_key(route, request.method, self.context) in HELP_ROUTES:
                # Same mark as for FOLLOW_ROUTES below.
                request.state._rate_limiting_complete = True
            return await call_next(request)
        if not policy:
            return JSONResponse({"detail": "Unclassified access route"}, status_code=403)
        try:
            auth = request.headers.get("authorization", "")
            raw = auth[7:] if auth.startswith("Bearer ") else None
            key = route_key(route, request.method, self.context) if isinstance(route, APIRoute) else ""
            if key == "GET /api/v1/events/stream":
                raw = request.query_params.get("token") or raw
            replay = key == "POST /api/v1/conversation/{doc_id}/turn"
            identity = await anyio.to_thread.run_sync(
                lambda: authenticate(raw, replay=replay, machine=policy == "machine", key=key)
            )
            if policy != "machine":
                path_params = child.get("path_params", {})
                values = list(path_params.items())
                values += await anyio.to_thread.run_sync(
                    lambda: indirect_targets(request.url.path, path_params, self.context)
                )
                values += list(request.query_params.multi_items())
                # Only JSON request objects carry source target identifiers here;
                # multipart uploads retain their route's existing resource checks.
                # Read the body whenever FastAPI would parse it as JSON, so a
                # missing or variant Content-Type cannot hide a body target.
                if fastapi_reads_json(request.headers.get("content-type")):
                    try:
                        body = await request.json()
                    except ClientDisconnect:
                        # The body's target ids are unknown, so neither the access check nor the route may run.
                        # Nobody receives this response; the middleware has to return one.
                        # A closed tab or a dropped network is ordinary, so the line is for debugging only.
                        _log.debug("client disconnected before the request body was read: route=%s request_id=%s",
                                   key or request.method, current_request_id())
                        return Response(status_code=400)
                    except (ValueError, UnicodeDecodeError):
                        body = None
                    if isinstance(body, dict):
                        values += [(name, value) for name, value in body.items()
                                   if name != "group_id" or key not in CASE_GROUP_BODY_ROUTES]
                # Creation payloads name a new resource, not an existing target.
                if key in {"POST /api/v1/projects", "POST /api/v1/groups", "POST /api/v1/documents",
                           "POST /api/v1/conversations", "POST /api/v1/inbox"}:
                    keep = "project" if key != "POST /api/v1/projects" else None
                    values = [(k, v) for k, v in values if TARGETS.get(k) == keep and keep]
                permission = policy.split(":", 1)[1] if policy.startswith("project:") else access.READ_PERMISSION
                answers_missing = key in ROUTE_ANSWERS_MISSING_PROJECT
                read_request = request.method in {"GET", "HEAD"}
                await anyio.to_thread.run_sync(
                    lambda: check_projects(identity, values, permission, route_answers_missing_project=answers_missing,
                                           route_answers_missing_document=key in ROUTE_ANSWERS_MISSING_DOCUMENT,
                                           read_request=read_request)
                )
            request.state.access_identity = identity
            if key in FOLLOW_ROUTES or key in NOTIFICATION_ROUTES:
                # slowapi's own "already checked" mark. Its exempt() goes by handler, and for a GET it finds
                # the client fallback, the last route that matches, instead of the route that answers.
                request.state._rate_limiting_complete = True
        except HTTPException as exc:
            if isinstance(exc, SignInExpired):
                mark_sign_in_expired(request.scope)
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)
        return await call_next(request)

# Indirect resource URLs must resolve their owner before handler validation.
# SQL identifiers here are fixed server constants; request values remain parameters.
INDIRECT = (
    ("/api/v1/chat-commands/", "request_id", "chat_command_requests", "request_id"),
    ("/api/v1/case-self-checks/", "request_id", "case_self_check_requests", "request_id"),
    ("/api/v1/attachment-requests/", "request_id", "attachment_upload_requests", "request_id"),
    ("/api/v1/evidence-delete-requests/", "request_id", "evidence_delete_requests", "request_id"),
    ("/api/v1/runs/", "run_id", "graph_runs", "run_id"),
    ("/api/v1/self-check/", "run_id", "tr_self_check_runs", "self_check_run_id"),
    ("/api/v1/documents/test-run/", "run_id", "test_runs", "run_id"),
)


def indirect_targets(path, params, context):
    from flowgate.infra.db.connection import get_store
    relative = path[len(context):] if context and path.startswith(context + "/") else path
    for prefix, parameter, table, column in INDIRECT:
        value = params.get(parameter)
        if relative.startswith(prefix) and value:
            store = get_store()
            # Use the transaction adapter's rollback on lookup failure so a
            # PostgreSQL connection cannot return to the pool in aborted state.
            with store.transaction():
                row = store._fetch_one(
                    f"SELECT * FROM {table} WHERE {column} = ?", [value]
                )
            if not row:
                raise HTTPException(404, "Resource not found")
            targets = next(([(k, row[k])] for k in ("project_id", "group_id", "doc_id") if row.get(k)), [])
            if not targets:
                raise HTTPException(403, "Resource has no project")
            return targets
    if relative.startswith("/api/v1/ai-invoke/") and params.get("run_id"):
        return ai_run_targets(params["run_id"], live_only=relative.endswith(("/pause", "/cancel")))
    return []


def ai_run_targets(run_id, *, live_only=False):
    from flowgate.ai.invoke import service as ai_invoke_service
    row = ai_invoke_service.get_run_record(run_id)
    if not row and not live_only:
        row = ai_invoke_service.get_stored_run(run_id)
    if not row:
        raise HTTPException(404, "Resource not found")
    targets = next(([(k, row[k])] for k in ("project_id", "group_id", "doc_ref") if row.get(k)), [])
    if not targets:
        raise HTTPException(403, "Resource has no project")
    return targets
