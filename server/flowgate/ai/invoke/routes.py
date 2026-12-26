"""AI invoke endpoints.

POST /api/v1/ai-invoke/start          — admit + launch a run (session auth)
GET  /api/v1/ai-invoke/{run_id}       — status (running / finished payload)
GET  /api/v1/ai-invoke/active         — active run for a group (session auth)
POST /api/v1/ai-invoke/{run_id}/cancel — tree-kill cancel

The work token is minted server-side and injected only into the run's
environment — unlike the copy-mention flow, the raw token is never returned to
the browser (notation rules).
"""
from __future__ import annotations

from typing import Optional
import functools
import json
import logging
import uuid  # noqa: F401 - re-exported

from anyio import from_thread
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from flowgate.workspace.project.repository import projects as db_projects
from flowgate.account.identity.auth.access_boundary import ai_run_targets, check_projects
from flowgate.account.identity.rbac.access import READ_PERMISSION
from flowgate.account.identity.rbac.permission import has_permission
from flowgate.ai.invoke import service as ai_invoke_service
from flowgate.ai.source.auth_outbound import verify_bearer
from flowgate.infra.observability import unhandled_error_response
from flowgate.shared.id_validators import (
    validate_doc_id,
    validate_group_id,
    validate_project_id,
)

# Request models, scope tables and helpers live in `routes_support`; re-exported so
# `routes.<name>` keeps working.
from flowgate.ai.invoke.routes_support import (  # noqa: F401
    _operator_facing_api_base, DocumentReviewLoopRequest, AiInvokeStartRequest,
    CLIENT_PROVIDER_ORIGINS, _TOKEN_SCOPE, _ALLOWED_SCOPES, _RESOLVE_BASE_DIRTY_CONTRACT, _err,
    _validation_failed, _continuation_target_error, _require_project_run, _require_run_control,
    build_rework_mention, _replayed_chat_start, ChatStartCancelRequest,
)
# The steps of `start_ai_invoke`; the modules they import are re-exported for the same reason.
from flowgate.ai.invoke import start_checks, start_fields, start_issuers, start_launch
from flowgate.ai.invoke.start_fields import (  # noqa: F401 - re-exported
    ai_execution_policy_service, chat_start_requests, token_service, workflow_decision_service,
)
from flowgate.ai.invoke.start_checks import ai_group_service, git_service  # noqa: F401 - re-exported
from flowgate.ai.invoke.start_issuers import (  # noqa: F401 - re-exported
    card_memo_hooks, db_docs, invoke_mention_service, prompt_copy_service,
)
from flowgate.ai.invoke.start_launch import (  # noqa: F401 - re-exported
    _settling_start_claim, db_project_ai_leases, graph_execution_hooks, token_scratch,
)

router = APIRouter(prefix="/api/v1/ai-invoke", tags=["AiInvoke"])
logger = logging.getLogger(__name__)

RUN_DETAILS_MAX = 20


def _require_user(request: Request):
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    if not auth.get("_is_user_jwt"):
        return JSONResponse(status_code=403, content={"code": "user_session_required",
                                                      "message": "A user session is required."})
    return auth


def _explicit_request(route):
    """A person's own AI request. A review / rework hop it asks of a
    Graph attempt is the person's explicit review request, which the Graph takes on an idle run too
    (``graph_execution_hooks.explicit_request``); nothing else about the route changes."""
    @functools.wraps(route)
    def handler(*args, **kwargs):
        with graph_execution_hooks.explicit_request():
            return route(*args, **kwargs)
    return handler


@router.post("/start")
@_explicit_request
def start_ai_invoke(body: AiInvokeStartRequest, request: Request):
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth

    fields = start_fields.check_fields(body, auth)
    if isinstance(fields, JSONResponse):
        return fields
    plan = start_checks.check_start(body, request, auth, fields)
    if isinstance(plan, JSONResponse):
        return plan
    mention_builder = start_issuers.make_mention_builder(plan)
    issue_builder, continuous_first_hop = start_issuers.select_issue_builder(plan)
    prepared = start_launch.prepare_launch(plan, continuous_first_hop)
    if isinstance(prepared, JSONResponse):
        return prepared
    project_lease_owner, start_claim = prepared
    return start_launch.launch(plan, mention_builder, issue_builder, project_lease_owner, start_claim)


# Declared before ``/{run_id}/cancel`` on purpose: that pattern would otherwise take
# ``/start/cancel`` with run_id="start".
@router.post("/start/cancel")
def cancel_chat_start(body: ChatStartCancelRequest, request: Request):
    """Stop a chat AI-call press by its ``client_request_id``.

    The browser has no run id until /start answers, and that answer can take many seconds
    (worktree, scratch and token preparation). This stops the press wherever it is:

    * ``cancelled`` -- nothing was started and nothing will be (a /start still on its way
      with this id is refused with 409 ``start_cancelled``);
    * ``cancel_pending`` -- admission is still running; the run is cancelled as soon as it
      is admitted, and the /start answer names that run (``start_cancelled: true``);
    * ``cancelling`` / ``finished`` -- the run already existed; it was cancelled like
      ``POST /{run_id}/cancel`` (``finished``: it had ended already).

    Scoped to the caller and the chat document, like the start registry itself."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    errors: list[dict] = []
    if not (body.doc_ref or "").strip():
        errors.append({"loc": "doc_ref", "msg": "doc_ref is required"})
    if not chat_start_requests.valid(body.client_request_id):
        errors.append({"loc": chat_start_requests.FIELD,
                       "msg": "must be 8..200 letters, digits, '.', '_', ':' or '-'"})
    if errors:
        return _validation_failed(errors)
    denied = _require_project_run(auth, body.doc_ref.split(".", 1)[0])
    if denied is not None:
        return denied
    outcome = chat_start_requests.cancel(auth["issued_to"], body.doc_ref, body.client_request_id)
    if outcome.state == chat_start_requests.STARTED and outcome.run_id:
        try:
            answer = ai_invoke_service.cancel_run(outcome.run_id)
            status = (answer or {}).get("status")
        except HTTPException as exc:
            if exc.status_code != 404:
                return _err(exc)
            status = "finished"  # purged from memory: the run has ended
        return JSONResponse(status_code=200, content={
            "ok": True, "run_id": outcome.run_id,
            "state": "finished" if status == "finished" else "cancelling",
        })
    return JSONResponse(status_code=200, content={
        "ok": True, "run_id": None,
        "state": "cancel_pending" if outcome.state == chat_start_requests.PENDING else "cancelled",
    })


@router.get("/providers")
def get_ai_invoke_providers(project: str, request: Request):
    """Return only safe provider briefs for the header runtime selector."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        validate_project_id(project)
    except ValueError as exc:
        return _validation_failed([{"loc": "project", "msg": str(exc)}])
    if db_projects.get_by_id(project) is None:
        return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                      "message": f"Project not found: {project}"})
    user_id = auth["issued_to"]
    if not (bool(auth.get("is_admin")) or has_permission(user_id, project, "project.document.read")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.document.read required"})
    effective = ai_invoke_service.list_runtime_providers(project, user_id)
    from flowgate.infra.db.connection import get_store
    from flowgate.workspace.conversation.media.image import provider_accepts_images
    for provider in effective.get("providers", []):
        row = get_store()._fetch_one(
            "SELECT exec_type, kind, exec_location FROM ai_providers WHERE provider_id = ?",
            [provider["id"]])
        provider["accepts_images"] = provider_accepts_images(row or {})
    return JSONResponse(status_code=200, content=effective)


@router.get("/active")
def get_active_ai_invoke(group_id: str, request: Request, conflict_progress: bool = False,
                         conflict_resolve: bool = False):
    """Restore the group-scoped progress indicator after navigation or reload.

    ``conflict_progress=1`` adds ``conflict_progress``
    (``{"done", "total"}`` or null) for a live conflict resolver. Opt-in, because counting reads the
    session's files; every other caller gets the answer unchanged.

    With ``conflict_resolve=1``, conflict screens see the previous run ID as ``running`` with scope
    ``resolve_conflict`` between attempts. This keeps the stop action available until the next run starts."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        validate_group_id(group_id)
    except ValueError as exc:
        return _validation_failed([{"loc": "group_id", "msg": str(exc)}])
    project = group_id.split(".", 1)[0]
    if db_projects.get_by_id(project) is None:
        return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                      "message": f"Project not found: {project}"})
    user_id = auth["issued_to"]
    if not (bool(auth.get("is_admin")) or has_permission(user_id, project, "project.document.read")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.document.read required"})
    content = ai_invoke_service.get_active_status(group_id)
    if conflict_resolve and not content.get("active"):
        try:
            from flowgate.delivery.gate.merge import resolver_continue
            going_on = resolver_continue.going_on(group_id)
        except Exception:  # noqa: BLE001 - the plain answer stands
            going_on = None
        if going_on is not None:
            content = {**content, "active": True, "run_id": going_on["run_id"], "status": "running",
                       "action_scope": "resolve_conflict"}
    if conflict_progress:
        from flowgate.ai.invoke.engine import diagnostics as _diagnostics
        content = {**content, "conflict_progress": _diagnostics.conflict_progress(content)}
    return JSONResponse(status_code=200, content=content)


@router.get("/active-all")
def get_active_all_ai_invoke(request: Request):
    """Miniplayer bootstrap: every live run the requesting user
    started plus every chain they paused, in one shot — restores the widget list after
    a reload or a server restart (runs are in-memory, paused rows are DB-persisted)."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    return JSONResponse(status_code=200, content=ai_invoke_service.active_all(auth["issued_to"]))


@router.get("/flow-activity")
def get_flow_ai_activity(request: Request, project_id: Optional[str] = None):
    """the AI runs inside the project's Flows that every viewer of a Flow sees in the bell's run tab —
    the automatic Q&A responders with the card whose question each answers (``flow_activity``). ``/active-all``
    stays the requesting user's own runs. Needs the project's read permission (the Flow read permission); without a
    ``project_id`` it lists every project the user may read."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    if project_id is not None:
        try:
            validate_project_id(project_id)
        except ValueError as exc:
            return _validation_failed([{"loc": "project_id", "msg": str(exc)}])
        if db_projects.get_by_id(project_id) is None:
            return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                          "message": f"Project not found: {project_id}"})
        if not (bool(auth.get("is_admin")) or has_permission(auth["issued_to"], project_id, "project.document.read")):
            return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                          "message": "project.document.read required"})
    from flowgate.ai.invoke import flow_activity  # noqa: PLC0415

    reader = {"user_id": auth["issued_to"], "is_admin": bool(auth.get("is_admin"))}
    return JSONResponse(status_code=200, content=flow_activity.flow_ai_activity(project_id, reader))


@router.get("/project-activity")
def get_project_activity(project_id: str, request: Request):
    """Graph run state and live chat per Flow of the project (mobile tree). Same checks as /flow-activity."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        return _validation_failed([{"loc": "project_id", "msg": str(exc)}])
    if db_projects.get_by_id(project_id) is None:
        return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                      "message": f"Project not found: {project_id}"})
    if not (bool(auth.get("is_admin")) or has_permission(auth["issued_to"], project_id, "project.document.read")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.document.read required"})
    from flowgate.ai.invoke import project_activity  # noqa: PLC0415

    return JSONResponse(status_code=200, content=project_activity.project_activity(project_id))


@router.post("/resume")
@_explicit_request
def resume_ai_invoke(body: dict, request: Request):
    """Resume a user-paused continuous chain. Group-keyed:
    a paused chain has no live run to address."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    group_id = str(body.get("group_id") or "")
    try:
        validate_group_id(group_id)
    except ValueError as exc:
        return _validation_failed([{"loc": "group_id", "msg": str(exc)}])
    project = group_id.split(".", 1)[0]
    if db_projects.get_by_id(project) is None:
        return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                      "message": f"Project not found: {project}"})
    user_id = auth["issued_to"]
    if not (bool(auth.get("is_admin")) or has_permission(user_id, project, "project.run")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.run required"})

    locale = request.headers.get("x-locale") or "ko"
    try:
        result = ai_invoke_service.resume_chain(
            group_id=group_id,
            user_id=user_id,
            api_base_url=_operator_facing_api_base(request),
            locale=locale,
            is_admin=bool(auth.get("is_admin")),
        )
    except HTTPException as exc:
        return _err(exc)
    return JSONResponse(status_code=200, content=result)


@router.delete("/paused/{group_id}")
def release_paused_ai_invoke(group_id: str, request: Request):
    """Explicit user cancel/release of a group-keyed PAUSED CHAIN row.

    Paused-row release ONLY: this is neither a live-run cancel (POST
    /{run_id}/cancel) nor a lease force-release (POST /leases/{group_id}/release) --
    the name and the service it calls (release_paused_chain, never
    force_release_group_lease) both say so. Declared ahead of GET /{run_id} for the
    same path-shadowing reason as GET /leases and POST /leases/{group_id}/release.
    """
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        validate_group_id(group_id)
    except ValueError as exc:
        return _validation_failed([{"loc": "group_id", "msg": str(exc)}])
    project = group_id.split(".", 1)[0]
    if db_projects.get_by_id(project) is None:
        return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                      "message": f"Project not found: {project}"})
    user_id = auth["issued_to"]
    if not (bool(auth.get("is_admin")) or has_permission(user_id, project, "project.run")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.run required"})
    try:
        result = ai_invoke_service.release_paused_chain(
            group_id=group_id,
            user_id=user_id,
            is_admin=bool(auth.get("is_admin")),
        )
    except HTTPException as exc:
        return _err(exc)
    return JSONResponse(status_code=200, content=result)


@router.delete("/runs/{run_id}/card")
def dismiss_ai_invoke_run_card(run_id: str, request: Request):
    """Durable [remove from list] for a FINISHED run's monitor card.

    The finished-card counterpart of DELETE /paused/{group_id}: that one releases a
    paused-chain row, this one marks a document-review-loop card as removed so
    /ai-invoke/active-all stops rebuilding it on every bootstrap. Neither deletes any
    history -- the run and its loop stay readable through GET /ai-invoke/{run_id}.

    Declared ahead of GET /{run_id} for the same path-shadowing reason as GET /runs
    below: "runs" must never be read as a run id.
    """
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    denied = _require_run_control(auth, run_id)
    if denied is not None:
        return denied
    try:
        return JSONResponse(status_code=200, content=ai_invoke_service.dismiss_review_loop_card(
            run_id=run_id,
            user_id=auth["issued_to"],
            is_admin=bool(auth.get("is_admin")),
        ))
    except HTTPException as exc:
        return _err(exc)


@router.get("/runs")
def list_ai_invoke_runs(
    request: Request,
    group_id: Optional[str] = None,
    project: Optional[str] = None,
    limit: Optional[int] = None,
    cursor: Optional[str] = None,
    doc_ref: Optional[str] = None,
):
    """Browse past runs by number — until now a run was only
    reachable by its id, so a dead chain with no card left could not be found at
    all. Declared ahead of GET /{run_id} so "runs" is never read as a run id."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    if (group_id is None) == (project is None):
        return _validation_failed([{"loc": "group_id",
                                    "msg": "exactly one of group_id or project is required"}])
    if group_id is not None:
        try:
            validate_group_id(group_id)
        except ValueError as exc:
            return _validation_failed([{"loc": "group_id", "msg": str(exc)}])
    if project is not None:
        try:
            validate_project_id(project)
        except ValueError as exc:
            return _validation_failed([{"loc": "project", "msg": str(exc)}])
    project_id = project if project is not None else group_id.split(".", 1)[0]
    if db_projects.get_by_id(project_id) is None:
        return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                      "message": f"Project not found: {project_id}"})
    user_id = auth["issued_to"]
    if not (bool(auth.get("is_admin")) or has_permission(user_id, project_id, "project.document.read")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.document.read required"})
    try:
        options = {"cursor": cursor, "doc_ref": doc_ref} if cursor is not None or doc_ref is not None else {}
        result = ai_invoke_service.list_runs(group_id=group_id, project=project, limit=limit, **options)
    except HTTPException as exc:
        return _err(exc)
    return JSONResponse(status_code=200, content=result)


@router.get("/runs/details")
def list_ai_invoke_run_details(request: Request, run_id: list[str] = Query(default=[])):
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    if not 1 <= len(run_id) <= RUN_DETAILS_MAX:
        return _validation_failed([{"loc": "run_id",
                                    "msg": f"1 to {RUN_DETAILS_MAX} run_id values are required"}])
    items = [_run_detail_item(value, request, auth) for value in run_id]
    failed = [f"{item['run_id']!r}={item['status']}" for item in items if item["status"] != 200]
    if failed:
        logger.warning("ai-invoke run details refused or failed: %s", ", ".join(failed))
    return JSONResponse(status_code=200, content={"ok": True, "items": items})


def _run_detail_item(run_id: str, request: Request, auth: dict) -> dict:
    try:
        check_projects(request.state.access_identity, ai_run_targets(run_id), READ_PERMISSION, read_request=True)
        response = _run_detail_response(run_id, auth)
        body = json.loads(response.body)
    except HTTPException as exc:
        return {"run_id": run_id, "status": exc.status_code, "body": {"detail": exc.detail}}
    except Exception as exc:  # noqa: BLE001
        logger.exception("ai-invoke run detail failed: run_id=%r", run_id)
        response = from_thread.run(unhandled_error_response, request, exc)
        body = response.body.decode("utf-8")
    return {"run_id": run_id, "status": response.status_code, "body": body}


@router.get("/rework-hint")
def get_ai_invoke_rework_hint(group_id: str, doc_ref: str, request: Request):
    """Return the previous-run timeout kind used by the rework prompt handoff."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    errors = []
    try:
        validate_group_id(group_id)
    except ValueError as exc:
        errors.append({"loc": "group_id", "msg": str(exc)})
    try:
        validate_doc_id(doc_ref)
    except ValueError as exc:
        errors.append({"loc": "doc_ref", "msg": str(exc)})
    if errors:
        return _validation_failed(errors)
    project = group_id.split(".", 1)[0]
    if db_projects.get_by_id(project) is None:
        return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                      "message": f"Project not found: {project}"})
    user_id = auth["issued_to"]
    if not (bool(auth.get("is_admin")) or has_permission(user_id, project, "project.document.read")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.document.read required"})
    handoff = ai_invoke_service.previous_timeout_handoff(group_id, doc_ref)
    return JSONResponse(status_code=200, content={
        "ok": True,
        "timeout_kind": handoff.get("timeout_kind") if handoff else None,
    })


@router.get("/leases")
def list_ai_invoke_leases(project: str, request: Request):
    """Locked-group inventory for the manual-unlock screen.
    Declared ahead of GET /{run_id} so "leases" is never read as a run id."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        validate_project_id(project)
    except ValueError as exc:
        return _validation_failed([{"loc": "project", "msg": str(exc)}])
    if db_projects.get_by_id(project) is None:
        return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                      "message": f"Project not found: {project}"})
    user_id = auth["issued_to"]
    if not (bool(auth.get("is_admin")) or has_permission(user_id, project, "project.document.read")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.document.read required"})
    from flowgate.ai.invoke.repository import group_ai_leases as db_leases

    items = []
    for lease in db_leases.list_active_by_project(project):
        run_id = str(lease.get("run_id") or "")
        items.append({
            "group_id": lease.get("group_id"),
            "run_id": run_id,
            "state": lease.get("state"),
            "acquired_at": lease.get("acquired_at"),
            "heartbeat_at": lease.get("heartbeat_at"),
            "expires_at": lease.get("expires_at"),
            "run_live": ai_invoke_service.is_run_live(run_id),
        })
    return JSONResponse(status_code=200, content={"ok": True, "project": project, "items": items})


@router.post("/leases/{group_id}/release")
def release_ai_invoke_lease(group_id: str, request: Request):
    """Manual escape hatch for a lease its owning process can never release again.
    Declared ahead of GET /{run_id} for the same path-shadowing
    reason as GET /leases above."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        validate_group_id(group_id)
    except ValueError as exc:
        return _validation_failed([{"loc": "group_id", "msg": str(exc)}])
    project = group_id.split(".", 1)[0]
    if db_projects.get_by_id(project) is None:
        return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                      "message": f"Project not found: {project}"})
    user_id = auth["issued_to"]
    if not (bool(auth.get("is_admin")) or has_permission(user_id, project, "project.run")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.run required"})
    try:
        result = ai_invoke_service.force_release_group_lease(group_id)
    except HTTPException as exc:
        return _err(exc)
    return JSONResponse(status_code=200, content=result)


@router.get("/lease-events")
def list_ai_invoke_lease_events(
    group_id: str, request: Request,
    run_id: Optional[str] = None, token_id: Optional[str] = None,
    event_type: Optional[str] = None, since: Optional[str] = None,
    until: Optional[str] = None, limit: int = 200,
):
    """Durable lease/admission forensic history.

    Admin-only on purpose: this is the append-only audit trail behind a
    group's lease acquire/activate/handoff/release/reclaim/admission-reject
    decisions, not a signal ordinary document readers are meant to see -- unlike
    GET /leases above, `project.document.read` is not enough here.
    Declared ahead of GET /{run_id} for the same path-shadowing reason as
    /leases and /leases/{group_id}/release.

    ``since``/``until`` are the time-range filter: inclusive ISO-8601
    bounds on ``created_at`` so an incident window can be isolated instead of
    always pulling the whole group history."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        validate_group_id(group_id)
    except ValueError as exc:
        return _validation_failed([{"loc": "group_id", "msg": str(exc)}])
    if not bool(auth.get("is_admin")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "admin required"})
    from flowgate.ai.invoke.repository import group_ai_lease_events as db_lease_events

    items = db_lease_events.list_for_group(
        group_id, run_id=run_id, token_id=token_id, event_type=event_type,
        since=since, until=until, limit=limit,
    )
    return JSONResponse(status_code=200, content={"ok": True, "group_id": group_id, "items": items})


@router.get("/{run_id}")
def get_ai_invoke_status(run_id: str, request: Request):
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    return _run_detail_response(run_id, auth)


def _run_detail_response(run_id: str, auth: dict) -> JSONResponse:
    try:
        payload = ai_invoke_service.get_run_detail(run_id)
    except HTTPException as exc:
        return _err(exc)
    # a persisted run outlives its worktree session, so a run id
    # alone could otherwise open another project's run — checked after the lookup,
    # so an unknown id is still a 404 regardless of the caller's permissions.
    project_id = str(payload.get("project_id") or payload.get("group_id") or "").split(".", 1)[0]
    user_id = auth["issued_to"]
    if not (bool(auth.get("is_admin")) or has_permission(user_id, project_id, "project.document.read")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.document.read required"})
    return JSONResponse(status_code=200, content=payload)


@router.post("/{run_id}/pause")
def pause_ai_invoke(run_id: str, request: Request):
    """Boundary pause for a continuous run: the in-flight step
    completes, the chain stops before the next token — never a mid-step freeze."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    denied = _require_run_control(auth, run_id)
    if denied is not None:
        return denied
    try:
        return JSONResponse(status_code=200,
                            content=ai_invoke_service.pause_run(run_id, auth["issued_to"]))
    except HTTPException as exc:
        return _err(exc)


@router.post("/{run_id}/cancel")
def cancel_ai_invoke(run_id: str, request: Request):
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    denied = _require_run_control(auth, run_id)
    if denied is not None:
        return denied
    try:
        return JSONResponse(status_code=200, content=ai_invoke_service.cancel_run(run_id))
    except HTTPException as exc:
        return _err(exc)

