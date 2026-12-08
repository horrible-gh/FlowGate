"""Workflow FastAPI router (D017 r1 §7).

Endpoints:
  POST  /api/v1/groups                              create a new group
  PUT   /api/v1/groups/{group_id}                   update a group (T191)
  GET /api/v1/groups/{group_id}/work-base an existing group's work base
  PATCH /api/v1/groups/{group_id}/work-base         change it before Git work starts (§5.4)
  POST  /api/v1/groups/{gid}/transitions/{action}  transition a group state
  GET   /api/v1/groups/{gid}/timeline               group event log
  POST  /api/v1/documents/{id}/transitions/{action} transition a document state
  GET   /api/v1/documents/{id}/prompt               generate the next-action prompt

RBAC: ``_get_user_permissions`` resolves the caller's grant on the target's stored
project through ``rbac.access``.
"""
from __future__ import annotations

import json
from typing import Any, Optional

import anyio.to_thread

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.flow.workflow.repository import workflow_events as db_events
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.infra.db.connection import now_iso
from flowgate.workspace.document.core.constants import NON_SLOT_WORKFLOW_TYPES
from flowgate.delivery.report.tr2 import service as tr2_service
from flowgate.delivery.report.tr2.errors import TR2_ERRORS, error_payload
from flowgate.infra.storage import paths as storage_paths
from flowgate.workspace.document.workflow import process as process_service
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.report.commit import commit as tr_commit_service
from flowgate.delivery.report.commit import scope as tr_scope_service
from flowgate.delivery.gate.merge.review import GitServiceError
from flowgate.workspace.document.core.mutation_policy import MutationPolicyError, human_principal

from flowgate.flow.workflow.pipeline.service import (
    PermissionError as WFPermissionError,
    TransitionError,
    create_group,
    precheck_document_review_transition,
    WorkflowSlotConflictError,
    enrich_rejection_history_provenance,
    register_workflow_result,
    transition_document,
    transition_document_review,
    transition_group,
)
from flowgate.flow.workflow.pipeline.prompt_copy import build_prompt
from flowgate.flow.workflow.pipeline.rejection_identity import new_rejection_id

router = APIRouter(prefix="/api/v1", tags=["workflow"])
rpc_router = APIRouter(prefix="/api/v1", tags=["workflow"])


def _parse_rejection_history(raw: Any) -> list:
    """Convert the DB rejection_history JSON string to a Python list; return an empty list on parse failure."""
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except (json.JSONDecodeError, TypeError):
        return []


# ── Workflow permission lookup ────────────────────────────────────────────────
# The workflow pipeline speaks dotted permission names. `_get_user_permissions` is
# the ceiling a user may ever hold; `_project_permissions` narrows it to what the
# real RBAC grant (rbac.access.can) allows on the target's stored project.

_ADMIN_WORKFLOW_PERMISSIONS = frozenset({
    "project.group.manage",
    "document.create",
    "document.read",
    "document.update",
    "document.approve",
    "document.reject",
    "document.delete",
    "document.delete.own.draft",
    "own.draft",
})

# Project group management follows the target project RBAC grant.
# Document approve/reject retain their existing workflow ceiling.
_MEMBER_WORKFLOW_CEILING = frozenset({
    "project.group.manage",
    "document.create",
    "document.read",
    "document.update",
    "own.draft",
    "document.delete.own.draft",
})

# Which RBAC permission on the project unlocks which workflow names.
_RBAC_TO_WORKFLOW = {
    "project.group.manage": ("project.group.manage",),
    "project.document.create": ("document.create",),
    "project.document.read": ("document.read",),
    "project.document.update": ("document.update", "own.draft", "document.delete.own.draft"),
}


def _get_user_permissions(user: dict) -> set[str]:
    """The most a user may hold on any project (administrators: everything)."""
    if user.get("is_admin"):
        return set(_ADMIN_WORKFLOW_PERMISSIONS)
    return set(_MEMBER_WORKFLOW_CEILING)


def _project_permissions(user: dict, project_id: Optional[str]) -> set[str]:
    """The caller's workflow permissions on ``project_id``.

    Administrators keep the full set. Anyone else only gets the names their
    project role grants on that exact project, so a non-member (or an unknown
    target) gets nothing.
    """
    from flowgate.account.identity.rbac import access

    ceiling = _get_user_permissions(user)
    if access.is_admin(user):
        return ceiling
    if not project_id:
        return set()
    granted: set[str] = set()
    for rbac_permission, names in _RBAC_TO_WORKFLOW.items():
        if access.can(user, project_id, rbac_permission):
            granted.update(names)
    return ceiling & granted


def _member_permissions(user: dict, project_id: Optional[str]) -> set[str]:
    """``_project_permissions`` that refuses a caller with no grant on the project.

    Transition rules may let an action through with an empty requirement, so the
    transition endpoints refuse a non-member before the pipeline runs.
    """
    granted = _project_permissions(user, project_id)
    if not granted:
        raise HTTPException(status_code=403, detail="Forbidden")
    return granted


def _group_project(group_id: Optional[str]) -> Optional[str]:
    """The stored project of a group (None when the group does not exist)."""
    row = db_groups.get_by_id(group_id) if group_id else None
    return (row or {}).get("project_id") or None


def _doc_project(doc_id: Optional[str]) -> Optional[str]:
    """The stored project of a document (None when the document does not exist)."""
    row = db_docs.get_by_id(doc_id) if doc_id else None
    return (row or {}).get("project_id") or None


# ── Disposed-group action guard ──────────────────────────
# The review feedback asked for an authoritative server-side block on actions
# against documents in a disposed (DC) group — hiding the action bar client-side
# is UX only and can be bypassed by a stale tab that never received the SSE
# refresh. Every forward workflow action endpoint calls this so the disposed
# group's documents are inert regardless of client state ("reject even if an action is taken").

def _guard_group_not_disposed(doc: Optional[dict], doc_id: str) -> None:
    """Raise 409 group_disposed when the document's group has been disposed.

    No-op for live groups and for unknown documents (the caller's own 404 path
    handles a missing document). The check is centralized in process_service so
    the dashboard exclusion, the document-detail flag, and this guard share one
    definition of "disposed".
    """
    group_id = (doc or {}).get("group_id")
    if group_id and process_service.is_group_disposed(group_id):
        raise HTTPException(
            status_code=409,
            detail=f"group_disposed: {doc_id} belongs to a disposed group",
        )


def _guard_group_not_ai_running(doc: Optional[dict], doc_id: str) -> None:
    """Compatibility entry point backed by the authoritative DB mutation policy."""
    from flowgate.workspace.document.core.mutation_policy import (
        assert_group_mutation_allowed,
        human_principal,
    )

    assert_group_mutation_allowed(
        (doc or {}).get("group_id"), human_principal(), f"workflow mutation: {doc_id}"
    )

# ── Request/response schemas ──────────────────────────────────────────────────

class GroupCreateRequest(BaseModel):
    project_id: str
    module: str = "none"
    title: str
    group_id: Optional[str] = None   # Auto-reserved when omitted
    parent_id: Optional[str] = None
    priority: Optional[str] = None
    # Durable first-worktree source. Immutable after group creation; omitted
    # legacy callers resolve through project_git_config.base_branch.
    work_base_ref: Optional[str] = None
    # F157-2: true = the server also places the Flow's requirement (R) start card (its R document and the Graph
    # draft's start card) before answering; a failure fails the whole create. Only the desktop "New Flow" sends
    # it; mobile / API / chat creates leave it false and get no card.
    with_requirement: bool = False


class GroupUpdateRequest(BaseModel):
    graph_execution_limit: Optional[int] = Field(default=None, strict=True, gt=0)
    title: Optional[str] = None
    priority: Optional[str] = None
    module: Optional[str] = None


class GroupTransitionRequest(BaseModel):
    comment: Optional[str] = None


class DocumentTransitionRequest(BaseModel):
    comment: Optional[str] = None
    expected_revision: Optional[int] = None
    request_key: Optional[str] = None
    expected_command_admission_fingerprint: Optional[str] = None


class RejectionReasonRequest(BaseModel):
    reason: str


class DocumentBodyRequest(BaseModel):
    doc_id: str
    comment: Optional[str] = None
    expected_revision: Optional[int] = None
    request_key: Optional[str] = None
    expected_command_admission_fingerprint: Optional[str] = None
    # final-approval git ride-along (merge/push/wait).
    # Only honored on approve of a git-active group's AC document.
    git_action: Optional[str] = None
    # the local branch the git_action's merge lands
    # on. Omitted → the project base (legacy behavior). Validated server-side.
    git_target_branch: Optional[str] = None


class RejectionReasonBodyRequest(BaseModel):
    doc_id: str
    reason: str


class OrphanRecoveryRequest(BaseModel):
    item_seq: Optional[int] = None


class RegisterResultBodyRequest(BaseModel):
    doc_id: str


# ── Group endpoints ───────────────────────────────────────────────────────────

@router.get("/groups")
def list_groups_endpoint(
    project_id: str = Query(...),
    module: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """List groups (project_id required).

    Permission: document.read
    """
    user_permissions = _project_permissions(current_user, project_id)
    if "document.read" not in user_permissions:
        raise HTTPException(status_code=403, detail="document.read permission required.")
    groups = db_groups.list_groups(project_id=project_id, module=module, status=status)
    config = git_service.db_git.get_config(project_id)
    # one batch lookup for the whole project
    # (never one per group) so the requirement dialog can tell an editable
    # existing-group Base Branch from one that Git work has already locked.
    locked_ids = git_service.locked_group_ids(project_id)
    enriched = []
    for group in groups:
        row = dict(group)
        row["work_base_ref"] = row.get("work_base_ref")
        row["effective_work_base_ref"] = git_service.resolve_group_work_base_ref(
            project_id, row["group_id"], group=row, config=config
        )
        row["work_base_locked"] = row["group_id"] in locked_ids
        enriched.append(row)
    return {"groups": enriched, "total": len(enriched)}


def _place_requirement_card(group_id: str, user_id: Optional[str], locale: str) -> dict:
    """F157-2: the new Flow's requirement (R) start card, placed by the server in the create request.

    The same card the chat's R placement makes (``chat_control.requirement.place``: one guarded draft save of a
    ``document`` / ``R`` / palette ``requirement`` card named by the root default title, with its own R document on
    the requirement line). Any failure rolls the Flow back: the guarded save is one transaction (nothing of the card
    stays), and the just created group row is soft-deleted (``deleted_at``, as ``archive_group_endpoint``) so no
    card-less Flow is left behind. The refusal is raised as the create's HTTP error.
    """
    from flowgate.flow.graph.canvas.flow_default_names import default_title
    from flowgate.flow.graph.engine.errors import GraphApiError
    from flowgate.interaction.chat.control import requirement as chat_requirement

    try:
        group = db_groups.get_by_id(group_id)
        if group is None:
            raise GraphApiError(404, "flow_not_found", {"flow_id": group_id})
        locale = locale if locale in ("ko", "ja", "en") else "ko"
        placed = chat_requirement.place(group, user_id,
                                        {"doc_type": "R", "label": default_title("root", locale, doc_type="R")},
                                        locale)
        card = placed["cards"][0]
        return {"node_key": card["node_key"], "doc_type": "R", "doc_id": card["requirement"]["doc_id"],
                "label": card["label"], "draft_version": placed.get("draft_version")}
    except Exception as exc:
        try:
            db_groups.update(group_id, {"deleted_at": now_iso()})
        except Exception:  # noqa: BLE001 -- the refusal below is what the caller must see
            import logging
            logging.getLogger(__name__).warning("[create_group] %s: rollback after a failed requirement card "
                                                "failed", group_id, exc_info=True)
        if isinstance(exc, GraphApiError):
            raise HTTPException(status_code=exc.status, detail={
                "code": exc.code, "message": exc.message or "The Flow's requirement card could not be created.",
                "details": exc.params or {}}) from exc
        raise HTTPException(status_code=500, detail={
            "code": "flow_requirement_card_failed",
            "message": "The Flow's requirement card could not be created; the Flow was not created.",
            "details": {"flow_id": group_id}}) from exc


@router.post("/groups", status_code=201)
def create_group_endpoint(
    body: GroupCreateRequest,
    current_user: dict = Depends(get_current_user),
    request: Request = None,
) -> dict[str, Any]:
    """Create a new group (D017 r1 Step 1 / T191).

    Automatically reserve group_id when omitted.
    F157-2: ``with_requirement`` true also places the requirement start card (``_place_requirement_card``); the
    answer then carries it as ``requirement``. A failure there fails the create (no Flow is left).
    Permission: project.group.manage
    """
    user_permissions = _project_permissions(current_user, body.project_id)
    if "project.group.manage" not in user_permissions:
        raise HTTPException(status_code=403, detail="project.group.manage permission required.")

    result = process_service.create_group(
        project_id=body.project_id,
        title=body.title,
        module=body.module,
        parent_id=body.parent_id,
        priority=body.priority,
        work_base_ref=body.work_base_ref,
    )
    if result.get("status") == "error":
        detail: Any = result.get("message")
        if result.get("code"):
            detail = {
                "code": result["code"],
                "message": result.get("message"),
                "details": result.get("details") or {},
            }
        raise HTTPException(status_code=result.get("http_status", 400), detail=detail)
    requirement = None
    if body.with_requirement:
        locale = (request.headers.get("x-locale") if request is not None else None) or "ko"
        requirement = _place_requirement_card(result["group_id"], current_user.get("user_id"), locale)
    from flowgate.flow.graph.canvas import canvas_events
    canvas_events.publish_flow_tree_changed(project_id=body.project_id, flow_id=result["group_id"],
                                            reason="flow_created", actor_user_id=current_user.get("user_id"))
    response = {
        "group_id": result["group_id"],
        "created_at": result["created_at"],
        "work_base_ref": result.get("work_base_ref"),
        "effective_work_base_ref": result.get("effective_work_base_ref"),
    }
    if requirement is not None:
        response["requirement"] = requirement
    return response


@router.put("/groups/{group_id}")
def update_group_endpoint(
    group_id: str,
    body: GroupUpdateRequest,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Update a group (title / priority / module) (T191).

    Changing parent_id is out of scope here.
    Permission: project.group.manage
    """
    user_permissions = _project_permissions(current_user, _group_project(group_id))
    if "project.group.manage" not in user_permissions:
        raise HTTPException(status_code=403, detail="project.group.manage permission required.")

    # (3rd pass): a disposed (DC) group's title (group-name change) must
    # not be editable. _guard_group_not_disposed keys off a document; here we have the
    # group_id directly, so call the shared signal straight. Fails open for live groups.
    if process_service.is_group_disposed(group_id):
        raise HTTPException(
            status_code=409,
            detail=f"group_disposed: {group_id} has been disposed",
        )

    from flowgate.flow.graph.engine.errors import GraphApiError
    try:
        result = process_service.update_group(
            group_id=group_id,
            title=body.title,
            priority=body.priority,
            module=body.module,
            graph_execution_limit=body.graph_execution_limit,
        )
    except GraphApiError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.message}) from exc
    if result.get("status") == "error":
        message = result.get("message", "")
        status_code = 404 if "not found" in message else 400
        raise HTTPException(status_code=status_code, detail=message)
    if body.title is not None or body.module is not None:
        from flowgate.flow.graph.canvas import canvas_events
        canvas_events.publish_flow_tree_changed(project_id=_group_project(group_id), flow_id=group_id,
                                                reason="flow_updated", actor_user_id=current_user.get("user_id"))
    return {"group_id": result["group_id"], "updated_at": result["updated_at"],
            "graph_execution_limit": result["graph_execution_limit"]}


def _work_base_http_error(exc: GitServiceError) -> HTTPException:
    """The structured error of the create POST (code / message / details)."""
    return HTTPException(
        status_code=exc.status,
        detail={"code": exc.code, "message": exc.message, "details": exc.details or {}},
    )


def _work_base_input_error(code: str, message: str, field: str) -> HTTPException:
    return HTTPException(
        status_code=422, detail={"code": code, "message": message, "details": {"field": field}},
    )


@router.get("/groups/{group_id}/work-base")
def get_group_work_base_endpoint(
    group_id: str,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """An existing group's stored / effective work base and whether it may change.

    flowgate.v02.0104 D0004 §5.3. Display only; the PATCH judges again.
    Permission: document.read (``can_edit`` = project.group.manage)
    """
    user_permissions = _project_permissions(current_user, _group_project(group_id))
    if "document.read" not in user_permissions:
        raise HTTPException(status_code=403, detail="document.read permission required.")
    try:
        view = git_service.group_work_base_view(group_id)
    except GitServiceError as exc:
        raise _work_base_http_error(exc)
    view["can_edit"] = "project.group.manage" in user_permissions
    return view


def _work_base_update_body(raw: bytes) -> dict:
    """The PATCH body as a JSON object (D0004 §5.4).

    Read by the route itself, not by a pydantic model: no body, a JSON null, an array
    or scalar and malformed JSON would otherwise answer the app's RequestValidationError
    list instead of the structured 422. No body at all leaves ``work_base_ref`` missing.
    """
    if not raw.strip():
        return {}
    try:
        body = json.loads(raw)
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise _work_base_input_error(
            "group_work_base_invalid", "request body must be a JSON object", "body",
        )
    return body


def _update_group_work_base(group_id: str, raw: bytes, current_user: dict) -> dict[str, Any]:
    user_permissions = _project_permissions(current_user, _group_project(group_id))
    if "project.group.manage" not in user_permissions:
        raise HTTPException(status_code=403, detail="project.group.manage permission required.")
    # Both fields are checked here so a missing/blank ref and a missing expected answer
    # the structured 422 codes; ``expected_work_base_ref`` absent and null differ.
    body = _work_base_update_body(raw)
    ref = body.get("work_base_ref")
    if not isinstance(ref, str) or not ref.strip():
        raise _work_base_input_error(
            "group_work_base_invalid", "work_base_ref must be a non-blank branch name",
            "work_base_ref",
        )
    if "expected_work_base_ref" not in body:
        raise _work_base_input_error(
            "group_work_base_expected_required", "expected_work_base_ref is required",
            "expected_work_base_ref",
        )
    expected = body["expected_work_base_ref"]
    if expected is not None and not isinstance(expected, str):
        raise _work_base_input_error(
            "group_work_base_invalid", "expected_work_base_ref must be a string or null",
            "expected_work_base_ref",
        )
    try:
        return git_service.change_group_work_base_ref(group_id, ref, expected=expected)
    except GitServiceError as exc:
        raise _work_base_http_error(exc)


@router.patch("/groups/{group_id}/work-base")
async def update_group_work_base_endpoint(
    group_id: str,
    request: Request,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Change an existing group's work base while no Git work has started.

    flowgate.v02.0104 D0004 §5.4: ``expected_work_base_ref`` must equal the stored
    value read before (null for a legacy NULL row). The project is the group row's,
    never the body's. 403 stays the plain string of the other group APIs; every body
    error is the structured 422.
    Permission: project.group.manage
    """
    raw = await request.body()
    return await anyio.to_thread.run_sync(
        lambda: _update_group_work_base(group_id, raw, current_user))


@router.post("/groups/{gid}/transitions/{action}")
def group_transition_endpoint(
    gid: str,
    action: str,
    body: GroupTransitionRequest = GroupTransitionRequest(),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Transition the group state.

    action: approve | close | start | clarify | resume
    Permission: varies by action (D017 r1 §4-1, §9-1).
    """
    user_permissions = _member_permissions(current_user, _group_project(gid))
    try:
        result = transition_group(
            group_id=gid,
            action=action,
            actor_user_id=current_user["user_id"],
            user_permissions=user_permissions,
            comment=body.comment,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except WFPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except TransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"group": result, "warnings": result.pop("__warnings", [])}


@router.put("/groups/{group_id}/archive")
def archive_group_endpoint(
    group_id: str,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Soft-delete a group (D019).

    Set the deleted_at field to the current time. The DB row is not physically deleted.
    Permission: project.group.manage
    """
    from flowgate.infra.db.connection import now_iso
    user_permissions = _project_permissions(current_user, _group_project(group_id))
    if "project.group.manage" not in user_permissions:
        raise HTTPException(status_code=403, detail="project.group.manage permission required.")
    row = db_groups.get_by_id(group_id)
    if not row:
        raise HTTPException(status_code=404, detail="Group not found.")
    if row.get("deleted_at"):
        raise HTTPException(status_code=409, detail="Group already deleted.")
    updated = db_groups.update(group_id, {"deleted_at": now_iso()})
    return {"group_id": group_id, "deleted_at": updated["deleted_at"]}


@router.get("/groups/{gid}/timeline")
def group_timeline_endpoint(
    gid: str,
    limit: int = Query(default=50, ge=1, le=200),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Fetch the group event timeline.

    Permission: document.read
    """
    user_permissions = _project_permissions(current_user, _group_project(gid))
    if "document.read" not in user_permissions:
        raise HTTPException(status_code=403, detail="document.read permission required.")

    group = db_groups.get_by_id(gid)
    if not group:
        raise HTTPException(status_code=404, detail=f"Group not found: {gid}")

    store = __import__(
        "flowgate.infra.db.connection", fromlist=["get_store"]
    ).get_store()
    events = store._fetch_all(
        "SELECT * FROM workflow_events WHERE group_id = ? "
        "ORDER BY created_at DESC LIMIT ?",
        [gid, limit],
    )
    return {"group_id": gid, "events": events, "total": len(events)}


# ── Document transition endpoints ─────────────────────────────────────────────

@router.post("/documents/transitions/{action}")
def document_transition_rpc(
    action: str,
    body: DocumentBodyRequest,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    return document_transition_endpoint(
        body.doc_id,
        action,
        DocumentTransitionRequest(comment=body.comment, expected_revision=body.expected_revision,
                                  request_key=body.request_key,
                                  expected_command_admission_fingerprint=body.expected_command_admission_fingerprint),
        current_user,
    )


class ApprovalJobActionRequest(BaseModel):
    doc_id: str


@router.post("/documents/approval-jobs/{job_id}/{action}")
def approval_job_action_rpc(
    job_id: str, action: str, body: ApprovalJobActionRequest,
    current_user: dict = Depends(get_current_user),
):
    """0134 T#2: discard means safe freeze release; rejudge keeps this job's evidence."""
    from flowgate.delivery.gate.publish import approval as ap
    from flowgate.delivery.gate.jobs import store as jobs

    if "document.approve" not in _project_permissions(current_user, _doc_project(body.doc_id)):
        raise HTTPException(status_code=403, detail="document.approve permission required.")
    if action not in ("cancel", "discard", "rejudge"):
        raise HTTPException(status_code=422, detail="Unknown approval job action.")
    doc = db_docs.get_by_id(body.doc_id)
    job = jobs.get_job(job_id)
    if doc is None or job is None or job.get("kind") != ap.KIND:
        raise HTTPException(status_code=404, detail="Approval document or job not found.")
    if (job.get("group_id") != doc.get("group_id")
            or job.get("project_id") != doc.get("project_id")
            or ap._payload(job).get("doc_id") != body.doc_id):
        raise HTTPException(status_code=409, detail="approval_job_document_mismatch")
    _guard_group_not_disposed(doc, body.doc_id)
    if action == "rejudge" or (action == "discard" and job.get("status") == "recovery_required"
                               and job.get("release_intent")):
        # An existing release keeps its recorded outcome and bounded retry counter.
        accepted = jobs.request_approval_rejudge(job_id)
    else:
        result = jobs.request_cancel(job_id, by=current_user["user_id"])
        accepted = result in (jobs.CANCELLED, jobs.CANCEL_PENDING)
    fresh = jobs.get_job(job_id) or job
    ap.notify_progress(fresh)
    return JSONResponse(status_code=202 if accepted else 409, content={
        "ok": accepted, "job": ap.job_view(fresh),
        **({} if accepted else {"error": {"code": "approval_job_not_actionable"}}),
    })


@router.post("/documents/review_transitions/{action}")
async def document_review_transition_rpc(
    action: str,
    body: DocumentBodyRequest,
    current_user: dict = Depends(get_current_user),
    request: Request = None,
):
    guarded_doc = db_docs.get_by_id(body.doc_id)
    if guarded_doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {body.doc_id}")
    _guard_group_not_disposed(guarded_doc, body.doc_id)
    _guard_group_not_ai_running(guarded_doc, body.doc_id)

    git_action = body.git_action
    # the merge target rides along with git_action only.
    git_target_branch = body.git_target_branch
    if git_target_branch is not None and git_action is None:
        return JSONResponse(
            status_code=422,
            content={"ok": False, "error": {
                "code": "invalid_request",
                "message": "git_target_branch is only accepted together with git_action",
            }},
        )
    if git_action is None and action == "approve" and guarded_doc.get("type_code") == "AC":
        # A11/B8: a terminal Git result may outlive its coupled approval
        # transaction. Clean attempts live on group_git_state; conflict attempts
        # keep using their closed merge-session context. Both paths only retry the
        # approval and revalidate the exact AC/group under the project Git lock.
        group_id = guarded_doc.get("group_id") or ""
        git_state, clean_retry = git_service.approval_intent.find_clean_retry(group_id)
        git_state = git_state or {}
        parked_session, parked_intent = git_service.approval_intent.find_intent_session(group_id)
        retry_source = None
        retry_intent = None
        terminal_status = None
        merge_commit = None
        mismatch_reason = None

        if clean_retry is not None:
            _retry_doc, mismatch_reason = git_service.approval_intent.validate_clean_retry(
                clean_retry, group_id=group_id, expected_ac_doc_id=body.doc_id,
            )
            if mismatch_reason is None:
                retry_source = "group_state"
                retry_intent = clean_retry.get("intent") or {}
                terminal_status = clean_retry.get("terminal_status")
                merge_commit = clean_retry.get("merge_commit")
        elif parked_intent is not None:
            terminal_status = git_state.get("status")
            if (
                parked_session is not None
                and parked_intent.get("ac_doc_id") == body.doc_id
                and terminal_status in {"merged", "pushed", "archived", "stashed"}
            ):
                retry_source = "merge_session"
                retry_intent = parked_intent
                merge_commit = git_state.get("merge_commit")
            else:
                mismatch_reason = "intent_document_or_terminal_mismatch"

        if mismatch_reason is not None:
            error = {
                "code": "final_approval_retry_mismatch",
                "message": mismatch_reason,
            }
            return JSONResponse(status_code=409, content={"ok": False, "error": error})

        if retry_source is not None:
            # unit 6b (D 3.7 approval-retry): while this Group's approval job is
            # still queued or running it owns the approval — answer with its state.
            # A job parked in recovery_required leaves the retry to the person here.
            from flowgate.delivery.gate.publish import approval as approval_publish
            live_job = approval_publish.active_job_of_group(group_id)
            if live_job is not None and live_job.get("status") != "recovery_required":
                status_code, payload = approval_publish.response_payload(
                    approval_publish.describe(live_job)
                )
                return JSONResponse(status_code=status_code, content=payload)

            def _retry_terminal_approval() -> tuple[int, dict]:
                user_permissions = _member_permissions(current_user, _doc_project(body.doc_id))
                locale = (request.headers.get("x-locale") if request is not None else None) or "ko"
                try:
                    precheck_document_review_transition(
                        doc_id=body.doc_id, action="approve",
                        actor_user_id=current_user["user_id"],
                        user_permissions=user_permissions, comment=body.comment, locale=locale,
                    )
                except (TransitionError, WFPermissionError, ValueError) as exc:
                    status = 403 if isinstance(exc, WFPermissionError) else 409
                    error = {"code": "approval_precheck_failed", "message": str(exc)}
                    return status, {"ok": False, "error": error}
                project_id = git_service._project_of_group(group_id)
                # unit 9b: the Group's G, no wait, instead of the project mutex. No
                # freeze guard: a recovery_required approval job may still hold the claim,
                # and this retry only records the approval (no source change).
                from flowgate.infra.git.locks import manager as git_locks
                from flowgate.infra.git.worktree.service import _slot_lock, _slot_unlock
                lock_ctx, held, refused = _slot_lock(
                    project_id, group_id, holder_kind="approval_retry",
                    mode=git_locks.NO_WAIT, guard=False,
                )
                if held is None:
                    error = {"code": "git_busy", "message": "Another git operation is in progress",
                             "details": refused}
                    return 409, {"ok": False, "error": error}
                try:
                    if retry_source == "group_state":
                        approval = git_service.approval_intent.commit_clean_retry(
                            group_id, clean_retry
                        )
                    else:
                        approval = git_service.approval_intent.commit_deferred_approval(
                            group_id, int(parked_session["merge_id"]), parked_intent
                        )
                finally:
                    _slot_unlock(lock_ctx, held)
                result = {
                    "status": terminal_status,
                    "merge_commit": merge_commit,
                    "approval_retry": True,
                    "retry_source": retry_source,
                }
                git = {"ok": True, "terminal": True, "result": result}
                git_service.complete_approve_git_action(
                    group_id, retry_intent.get("git_action") or "merge", git,
                    approved=bool(approval.get("approved")),
                )
                if approval.get("approved"):
                    git_service.realize_wf_done_transition(group_id)
                    return 200, {
                        "ok": True, "document": db_docs.get_by_id(body.doc_id),
                        "git": git, "approval": approval,
                    }
                error = approval.get("error") or {
                    "code": "approval_commit_failed", "message": "approval retry failed"
                }
                status = 409 if approval.get("stage") == "intent_mismatch" else 500
                return status, {"ok": False, "error": error, "git": git, "approval": approval}

            status_code, payload = await anyio.to_thread.run_sync(_retry_terminal_approval)
            return JSONResponse(status_code=status_code, content=payload)
    if git_action is None:
        return await document_review_transition_endpoint(
            body.doc_id,
            action,
            DocumentTransitionRequest(
                comment=body.comment, expected_revision=body.expected_revision,
                request_key=body.request_key,
                expected_command_admission_fingerprint=body.expected_command_admission_fingerprint,
            ),
            current_user,
            request,
        )
    if action != "approve":
        return JSONResponse(status_code=422, content={"ok": False, "error": {
            "code": "invalid_request",
            "message": "git_action is only accepted on an approve transition",
        }})

    def _orchestrate_final_approval() -> tuple[int, dict]:
        user_permissions = _member_permissions(current_user, _doc_project(body.doc_id))
        locale = (request.headers.get("x-locale") if request is not None else None) or "ko"
        pending = {
            "approved": False,
            "document_status": "pending_review",
            "root_status": "wf_in_progress",
            "stage": "precheck",
            "deferred": False,
        }
        try:
            precheck_document_review_transition(
                doc_id=body.doc_id,
                action="approve",
                actor_user_id=current_user["user_id"],
                user_permissions=user_permissions,
                comment=body.comment,
                locale=locale,
            )
            fresh_doc = db_docs.get_by_id(body.doc_id)
            group_id = git_service.precheck_approve_git_action(fresh_doc, git_action)
            if git_target_branch is not None and group_id:
                # an invalid/stale target refuses the approval
                # before it is applied, exactly like an invalid git_action.
                git_service.precheck_approve_git_target(
                    group_id, git_action, git_target_branch
                )
        except (GitServiceError, TransitionError, WFPermissionError, ValueError) as exc:
            status = exc.status if isinstance(exc, GitServiceError) else (
                403 if isinstance(exc, WFPermissionError) else 409
            )
            code = exc.code if isinstance(exc, GitServiceError) else "approval_precheck_failed"
            error = {"code": code, "message": str(getattr(exc, "message", exc))}
            if isinstance(exc, GitServiceError) and getattr(exc, "details", None):
                # a refused target names itself (target_branch/action).
                error["details"] = exc.details
            pending["stage"] = "precheck"
            return status, {"ok": False, "error": error, "git": {"ok": False, "error": error}, "approval": pending}

        # unit 6b: the approval is a final_approval_publish job. The
        # request freezes the Group and makes one publish attempt with the job's lease;
        # a busy lock leaves the job queued (approval.stage="queued") instead of the old
        # project-lock `git_busy` 409 that dropped the approval intent.
        from flowgate.delivery.gate.publish import approval as approval_publish
        try:
            outcome = approval_publish.start(
                doc=fresh_doc, group_id=group_id, git_action=git_action,
                target_branch=git_target_branch, actor_user_id=current_user["user_id"],
                locale=locale,
            )
        except GitServiceError as exc:
            error = {"code": exc.code, "message": str(getattr(exc, "message", exc))}
            if getattr(exc, "details", None):
                # a merge_target_busy refusal names its blocker here too.
                error["details"] = exc.details
            pending["stage"] = "precheck"
            return exc.status, {"ok": False, "error": error, "git": {"ok": False, "error": error}, "approval": pending}
        return approval_publish.response_payload(outcome)

    status_code, payload = await anyio.to_thread.run_sync(_orchestrate_final_approval)
    return JSONResponse(status_code=status_code, content=payload)


# sync DB/git work only — plain `def` runs in the
# threadpool instead of blocking the event loop.
@router.post("/documents/workflow/finalize")
def finalize_workflow_endpoint(
    body: DocumentBodyRequest,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Final approval (the AC step): move the group's R/B workflow root from
    wf_in_progress → wf_done.

    This is NOT a document review transition — AC is not a persisted document.
    The root document's workflow is finalized only after every workflow-step
    document in the group is approved (i.e. the computed head is AC).
    """
    user_permissions = _project_permissions(current_user, _doc_project(body.doc_id))
    if "document.approve" not in user_permissions:
        raise HTTPException(status_code=403, detail="document.approve permission required")

    doc = db_docs.get_by_id(body.doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail=f"Document not found: {body.doc_id}")
    project_id = doc.get("project_id")
    group_id = doc.get("group_id")
    if not project_id or not group_id:
        raise HTTPException(status_code=400, detail="Document has no project/group")

    _guard_group_not_disposed(doc, body.doc_id)
    _guard_group_not_ai_running(doc, body.doc_id)

    # Resolve the group's workflow-root document.
    if doc.get("type_code") in {"R", "B"}:
        root_doc = doc
    else:
        group_docs = db_docs.list_documents(
            project_id=project_id, group_id=group_id, limit=200
        )
        roots = [item for item in group_docs if item.get("type_code") in {"R", "B"}]
        roots.sort(key=lambda item: (item.get("seq") or 0, item.get("doc_id") or ""))
        root_doc = roots[0] if roots else None
    if not root_doc:
        raise HTTPException(status_code=404, detail="Workflow root document not found for group")

    # Guard: every workflow-step doc must be approved (head must be AC).
    group_docs = db_docs.list_documents(project_id=project_id, group_id=group_id, limit=100)
    NON_HEAD = {"R", "B", "Q"}
    APPROVED = {"approved", "wf_done"}
    pending = [
        c for c in group_docs
        if c.get("type_code") not in NON_HEAD
        and c.get("doc_review_status") not in APPROVED
    ]
    if pending:
        raise HTTPException(status_code=409, detail="Not all workflow steps are approved")

    if root_doc.get("doc_review_status") == "wf_done":
        return {"document": root_doc}  # idempotent

    scope = tr_scope_service.evaluate_group_unreported(project_id, group_id)
    if scope.get("blocking"):
        work_base_error = scope.get("work_base_error") or {}
        raise HTTPException(
            status_code=409,
            detail={
                "code": work_base_error.get("code") or scope.get("reason"),
                "message": (
                    "Final approval is blocked because this group's work-base commit "
                    "is not verified, so its real change set cannot be measured. An "
                    "administrator must confirm the work-base commit first."
                ),
                "details": work_base_error.get("details") or {},
            },
        )
    unresolved = scope.get("unreported") or []
    if unresolved:
        limit = tr_scope_service.FINALIZE_UNREPORTED_LIST_MAX
        raise HTTPException(
            status_code=409,
            detail={
                "code": "unresolved_unreported_changes",
                "message": (
                    "Final approval is blocked because actual worktree changes remain "
                    "unreported. Investigate EACH path. If it is intended output, submit "
                    "a new TR/TS that reports it; if it is unnecessary or accidental, "
                    "remove or revert it in a new TR/TS. After that document passes review "
                    "and the path is no longer unresolved, retry final approval."
                ),
                "unresolved_count": len(unresolved),
                "unresolved": unresolved[:limit],
                "truncated": len(unresolved) > limit,
            },
        )

    updated = db_docs.update(root_doc["doc_id"], {"doc_review_status": "wf_done"})
    # same eager realization as the AC-approve cascade — emit the
    # git_pending_changed SSE at final-approval time. Never raises.
    git_service.realize_wf_done_transition(group_id)
    return {"document": updated or root_doc}


@rpc_router.patch("/documents/rejection_reason")
async def update_rejection_reason_rpc(
    body: RejectionReasonBodyRequest,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    return await update_rejection_reason_endpoint(
        body.doc_id,
        RejectionReasonRequest(reason=body.reason),
        current_user,
    )


@router.post("/documents/register_result", status_code=201)
async def register_document_result_rpc(
    body: RegisterResultBodyRequest,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    return await register_document_result_endpoint(
        body.doc_id,
        DocumentTransitionRequest(),
        current_user,
    )


@rpc_router.get("/documents/prompt")
def document_prompt_rpc(
    doc_id: str = Query(...),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    return document_prompt_endpoint(doc_id, current_user)


@router.post("/documents/{doc_id}/transitions/{action}")
def document_transition_endpoint(
    doc_id: str,
    action: str,
    body: DocumentTransitionRequest = DocumentTransitionRequest(),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Transition the document state (CAS pattern).

    action: submit | approve | reject | cancel | resubmit | redraft | close
    Permission: varies by action (D017 r1 §7-3, §9-1).
    """
    user_permissions = _member_permissions(current_user, _doc_project(doc_id))
    _guard_group_not_disposed(db_docs.get_by_id(doc_id), doc_id)
    try:
        result = transition_document(
            doc_id=doc_id,
            action=action,
            actor_user_id=current_user["user_id"],
            user_permissions=user_permissions,
            comment=body.comment,
        )
    except ValueError as exc:
        # Missing document or missing comment
        detail = str(exc)
        status_code = 404 if "not found" in detail else 400
        raise HTTPException(status_code=status_code, detail=detail)
    except WFPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except TransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"document": result}


@router.post("/documents/{doc_id}/workflow/recover")
def recover_orphaned_workflow_document_endpoint(
    doc_id: str,
    body: OrphanRecoveryRequest = OrphanRecoveryRequest(),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Attach an orphaned document to a compatible empty workflow slot.

    item_seq defaults to the group's effective head. Reattachment changes
    workflow progression, so it deliberately reuses document.approve.
    """
    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")

    _guard_group_not_disposed(doc, doc_id)
    _guard_group_not_ai_running(doc, doc_id)
    if "document.approve" not in _project_permissions(current_user, _doc_project(doc_id)):
        raise HTTPException(
            status_code=403,
            detail="document.approve permission required to recover an orphaned document.",
        )

    type_code = str(doc.get("type_code") or "").upper()
    if type_code in NON_SLOT_WORKFLOW_TYPES:
        raise MutationPolicyError(
            409,
            "slot_type_not_recoverable",
            f"Document type {type_code} is not a recoverable workflow slot type.",
        )

    if not db_wfseq.is_orphaned_workflow_member(doc_id):
        raise MutationPolicyError(
            409,
            "not_orphaned",
            f"Document {doc_id} is not an orphaned workflow member.",
        )

    group_id = doc.get("group_id")
    project_id = doc.get("project_id")
    if not group_id or not project_id:
        raise MutationPolicyError(
            409,
            "no_group_or_project",
            "The orphaned document has no group or project and cannot be recovered.",
        )

    target = None
    if body.item_seq is None:
        target = db_wfseq.get_pending_head_by_group(group_id, project_id)
    else:
        sequence = db_wfseq.find_sequence_by_group_root(group_id)
        if sequence is not None:
            target = next(
                (
                    item for item in (db_wfseq.get_sequence_items(sequence["id"]) or [])
                    if item.get("item_seq") == body.item_seq
                ),
                None,
            )

    if target is None:
        requested = "the current workflow head" if body.item_seq is None else f"item_seq={body.item_seq}"
        raise MutationPolicyError(
            409,
            "no_available_slot",
            f"Cannot recover {doc_id}: {requested} does not identify an available slot.",
        )
    if target.get("result_doc_id"):
        raise MutationPolicyError(
            409,
            "slot_occupied",
            (
                f"Cannot recover {doc_id}: workflow slot item_seq={target.get('item_seq')} "
                f"is already filled by {target.get('result_doc_id')}."
            ),
        )

    expected_type = str(target.get("type") or "").upper()
    actual_type = str(doc.get("type_code") or "").upper()
    if expected_type != actual_type:
        raise MutationPolicyError(
            409,
            "slot_type_mismatch",
            (
                f"Cannot recover {doc_id}: workflow slot item_seq={target.get('item_seq')} "
                f"expects type {expected_type}, but the document type is {actual_type}."
            ),
        )

    file_path = doc.get("file_path")
    if not file_path:
        raise MutationPolicyError(
            409,
            "no_file_path",
            f"Cannot recover {doc_id}: the document has no registered file path.",
        )

    # the occupancy check above reads the slot, this claims it, and between
    # the two another registration can land. register_workflow_result refuses to evict
    # in that case; surface the refusal as the same 409 the pre-check would have given
    # instead of a 500. The pre-check stays — it answers before any write and can name
    # item_seq, which the exception (slot id only) cannot.
    try:
        registered = register_workflow_result(
            item_id=target["id"],
            registered_path=storage_paths.to_storage_relative(file_path, project_id),
            registered_doc_id=doc_id,
            registered_at=now_iso(),
            actor_user_id=current_user["user_id"],
        )
    except WorkflowSlotConflictError as exc:
        raise MutationPolicyError(
            409,
            "slot_occupied",
            (
                f"Cannot recover {doc_id}: workflow slot item_seq={target.get('item_seq')} "
                f"is already filled by {exc.existing_doc_id}."
            ),
        ) from exc
    return {
        "document": registered,
        "item_seq": target.get("item_seq"),
        "recovered": True,
    }


@router.post("/documents/{doc_id}/review_transitions/{action}")
async def document_review_transition_endpoint(
    doc_id: str,
    action: str,
    body: DocumentTransitionRequest = DocumentTransitionRequest(),
    current_user: dict = Depends(get_current_user),
    request: Request = None,
) -> dict[str, Any]:
    """Transition the document review state (doc_review_status column).

    action: approve | reject | mark_revised
    Permission: approve → document.approve, reject → document.reject, mark_revised → document.update
    M026 §8-1.
    """
    # the transition + AC cascade are sync DB/git
    # work — run them in the threadpool so a slow transition cannot stall the
    # event loop. Only the SSE broadcast below needs the loop; HTTPExceptions
    # raised inside the closure propagate unchanged through run_sync.
    def _transition_sync():
        user_permissions = _member_permissions(current_user, _doc_project(doc_id))
        # task 4: pipeline_service's approval-rejection messages (empty body /
        # "not the current workflow head") became ko/en/ja dictionaries, and this is the
        # human approve/reject path — the one surface where a reviewer actually reads
        # them. Without this hop the dictionary would exist with nothing selecting a
        # branch. `request` is optional (older tests and the git-action RPC call this
        # function directly), and an absent header keeps the previous "ko".
        locale = (request.headers.get("x-locale") if request is not None else None) or "ko"

        # Capture the pre-transition state for SSE emission
        prev_doc = db_docs.get_by_id(doc_id)
        prev_review_status = prev_doc.get("doc_review_status") if prev_doc else None

        _guard_group_not_disposed(prev_doc, doc_id)
        _guard_group_not_ai_running(prev_doc, doc_id)

        # Git-active AC approval is owned by the RPC orchestrator above.  The
        # path-shaped legacy endpoint has no git_action field and must not bypass
        # finalize-before-approval by approving the document directly.
        #
        # git-active alone used to be enough to demand git_action, which
        # blocked approval for groups whose worktree is still registered but that
        # provably have nothing left to merge/push (no-work / already-applied).
        # group_finalize_is_noop() is the same real-Git-state judgment the finalize
        # panel/gate already use -- only require
        # git_action when there is an actual pending choice.
        if action == "approve" and str((prev_doc or {}).get("type_code") or "").upper() == "AC":
            group_id = (prev_doc or {}).get("group_id") or ""
            project_id = group_id.split(".", 1)[0] if group_id else ""
            cfg = git_service.db_git.get_config(project_id) if project_id else None
            state = git_service.db_git.get_state(group_id) if group_id else None
            if (
                cfg and cfg.get("enabled") and state and state.get("worktree_registered")
                and not git_service.group_finalize_is_noop(group_id)
            ):
                raise HTTPException(
                    status_code=422,
                    detail="git_action is required for final approval of a git-active group",
                )

        try:
            result = transition_document_review(
                doc_id=doc_id,
                action=action,
                actor_user_id=current_user["user_id"],
                user_permissions=user_permissions,
                comment=body.comment,
                locale=locale,
                mutation_principal=human_principal(current_user),
                expected_revision=body.expected_revision,
                request_key=body.request_key,
                expected_command_admission_fingerprint=body.expected_command_admission_fingerprint,
            )
        except (tr2_service.Tr2ValidationError, MutationPolicyError):
            raise
        except ValueError as exc:
            detail = str(exc)
            status_code = 404 if "not found" in detail else 400
            raise HTTPException(status_code=status_code, detail=detail)
        except WFPermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc))
        except TransitionError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        # AC (final approval) approval finalizes the group's R/B workflow (wf_done).
        if action == "approve" and (result or {}).get("type_code") == "AC":
            try:
                project_id = result.get("project_id")
                group_id = result.get("group_id")
                if project_id and group_id:
                    group_docs = db_docs.list_documents(
                        project_id=project_id, group_id=group_id, limit=200
                    )
                    roots = [item for item in group_docs if item.get("type_code") in {"R", "B"}]
                    roots.sort(key=lambda item: (item.get("seq") or 0, item.get("doc_id") or ""))
                    if roots:
                        db_docs.update(roots[0]["doc_id"], {"doc_review_status": "wf_done"})
                        # realize the git none→awaiting_choice transition
                        # NOW so the header badge SSE (git_pending_changed) fires at
                        # approval time instead of on the next status query. Never raises.
                        git_service.realize_wf_done_transition(group_id)
            except Exception:
                pass

        # a Graph-owned Flow hands the decision to the result binder.
        from flowgate.flow.graph.http import v01_contact as _graph_contact
        _graph_contact.after_review_decided((result or {}).get("group_id"), doc_id, action)

        # K1 — TR approval commit point. It belongs here for three reasons:
        #   * The approval transition is already committed to the DB (pipeline_service does not open
        #     its own transaction). Approval therefore stands regardless of what Git does.
        #   * This closure already runs inside anyio.to_thread, so synchronous Git commands cannot
        #     block the event loop; no additional to_thread wrapper is needed.
        #   * Both path-based and RPC approvals converge here, so one line covers both surfaces.
        # The hook itself checks whether this is a TR and Git is enabled, and never raises.
        tr_commit = (
            tr_commit_service.on_document_approved(doc_id, result)
            if action == "approve" else None
        )

        return prev_review_status, result, tr_commit

    try:
        prev_review_status, result, tr_commit = await anyio.to_thread.run_sync(_transition_sync)
    except tr2_service.Tr2ValidationError as exc:
        return JSONResponse(status_code=TR2_ERRORS[exc.code].http_status,
                            content=error_payload(exc.code, details=exc.details))
    except MutationPolicyError as exc:
        return JSONResponse(status_code=exc.status_code, content=exc.body())

    # SSE broadcast (M026 §8-1 Phase 5-C)
    try:
        from flowgate.infra.events.publisher import broadcast_event, FlowEvent
        from flowgate.infra.events.event_types import EventType
        payload: dict[str, Any] = {
            "doc_id": doc_id,
            "prev_status": prev_review_status,
            "next_status": result.get("doc_review_status"),
            "rejection_reason": body.comment if action == "reject" else None,
            # DocHeader's fg:doc_review_status_changed listener replaces
            # the open tab's whole (already-enriched, from GET /document) rejection_history
            # array with whatever this payload carries -- enrich here too, the same way
            # GET /document does.
            "rejection_history": enrich_rejection_history_provenance(
                _parse_rejection_history(result.get("rejection_history"))
            ),
        }
        # the strip marker and the Git panel repaint off this event,
        # so the commit result rides along instead of forcing a poll. Only present on a
        # TR approval — every other event stays byte-identical.
        if tr_commit is not None:
            payload["metadata"] = {"tr_commit": tr_commit}
        await broadcast_event(FlowEvent(
            event_type=EventType.DOC_REVIEW_STATUS_CHANGED,
            payload=payload,
            audience="*",
            doc_id=doc_id,
            project=result.get("project_id"),
        ))
    except Exception:
        pass  # SSE emission failure does not affect the transition result

    # the key exists only for a TR approval. A non-TR approval response is
    # byte-identical to what it was before this feature, so no existing caller changes.
    if tr_commit is not None:
        return {"document": result, "tr_commit": tr_commit}
    return {"document": result}


@router.patch("/documents/{doc_id}/rejection_reason")
async def update_rejection_reason_endpoint(
    doc_id: str,
    body: RejectionReasonRequest,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Correct the reason text of the document's most recent rejection.

    0419 T0006 (NR0003 follow-up-T recommendation 4): this is a CORRECTION of the latest
    rejection_history entry's wording, not a new rejection — it overwrites that
    entry's `reason` in place and appends to its `corrections` audit trail
    (previous_reason/corrected_at/corrected_by) instead of appending a new
    top-level history item, so the "rejected N times" count does not grow just because the
    wording was fixed. Only reachable while the document is currently
    'rejected'; a stale/disposed/AI-running document is rejected with 409.
    Permission: document.reject
    """
    user_permissions = _project_permissions(current_user, _doc_project(doc_id))
    if "document.reject" not in user_permissions:
        raise HTTPException(status_code=403, detail="document.reject permission required.")

    reason = body.reason.strip()
    if not reason:
        raise HTTPException(status_code=400, detail="reason must not be empty")

    # the whole read-guard-write sequence is sync DB work, so it
    # runs in the threadpool (event-loop-blocking guard) just like the sibling
    # review-transition endpoint above; only the SSE broadcast needs the loop.
    def _correct_sync() -> dict[str, Any]:
        doc = db_docs.get_by_id(doc_id)
        if not doc:
            raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")

        _guard_group_not_disposed(doc, doc_id)
        _guard_group_not_ai_running(doc, doc_id)

        if doc.get("doc_review_status") != "rejected":
            raise HTTPException(
                status_code=409,
                detail=f"Cannot correct rejection reason: {doc_id} is not currently rejected.",
            )

        from flowgate.infra.db.connection import now_iso as _now_iso
        history = _parse_rejection_history(doc.get("rejection_history"))
        if not history:
            raise HTTPException(
                status_code=409,
                detail=f"Cannot correct rejection reason: {doc_id} has no rejection history.",
            )

        latest = dict(history[-1])
        corrections = latest.get("corrections")
        corrections = list(corrections) if isinstance(corrections, list) else []
        corrections.append({
            "previous_reason": latest.get("reason"),
            "corrected_at": _now_iso(),
            "corrected_by": current_user["user_id"],
        })
        latest["reason"] = reason
        latest["corrections"] = corrections
        history = history[:-1] + [latest]

        updated = db_docs.update(doc_id, {
            "rejection_reason": reason,
            "rejection_history": json.dumps(history, ensure_ascii=False),
            "updated_at": _now_iso(),
        })
        if not updated:
            raise HTTPException(status_code=500, detail="Failed to save rejection reason")
        return updated

    updated = await anyio.to_thread.run_sync(_correct_sync)

    # SSE broadcast so other open tabs pick up the corrected reason/history without a
    # manual refresh (risk 4). next_status is unchanged ('rejected'); the
    # existing DocHeader listener applies rejection_reason/rejection_history from any
    # DOC_REVIEW_STATUS_CHANGED event regardless of whether the status itself moved.
    try:
        from flowgate.infra.events.publisher import broadcast_event, FlowEvent
        from flowgate.infra.events.event_types import EventType
        await broadcast_event(FlowEvent(
            event_type=EventType.DOC_REVIEW_STATUS_CHANGED,
            payload={
                "doc_id": doc_id,
                "prev_status": "rejected",
                "next_status": updated.get("doc_review_status"),
                "rejection_reason": reason,
                # same DocHeader whole-array replacement as above.
                "rejection_history": enrich_rejection_history_provenance(
                    _parse_rejection_history(updated.get("rejection_history"))
                ),
            },
            audience="*",
            doc_id=doc_id,
            project=updated.get("project_id"),
        ))
    except Exception:
        pass  # SSE emission failure does not affect the correction result

    return {"document": updated}


@router.post("/documents/{doc_id}/register_result", status_code=201)
async def register_document_result_endpoint(
    doc_id: str,
    body: DocumentTransitionRequest = DocumentTransitionRequest(),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Register a workflow result + automatically transition a rejected document to 'revised' (M026 §8-1 Phase 5-E).

    Re-registering a result for a document in rejected state automatically
    transitions doc_review_status to 'revised'.
    """
    from flowgate.infra.db.connection import now_iso as _now_iso
    from flowgate.flow.workflow.repository import workflow_sequences as _db_wseq

    # permission check, result registration and the
    # auto submit transition are sync DB work — run them in the threadpool so
    # they cannot stall the event loop. Only the SSE broadcast below needs the
    # loop; HTTPExceptions raised inside the closure propagate through run_sync.
    def _register_sync():
        user_permissions = _project_permissions(current_user, _doc_project(doc_id))
        if "document.update" not in user_permissions and "own.draft" not in user_permissions:
            raise HTTPException(status_code=403, detail="document.update or own.draft permission required.")

        doc = db_docs.get_by_id(doc_id)
        if not doc:
            raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")

        # (6th pass): register_result mutates the document
        # (register_workflow_result + rejected->revised transition). A disposed (DC)
        # group must not accept result re-registration that flips review_status. This
        # endpoint lives in workflow.py, so documents.py's _reject_if_group_disposed
        # never covered it — the exact gap the review flagged. Fails open for live groups.
        _guard_group_not_disposed(doc, doc_id)
        _guard_group_not_ai_running(doc, doc_id)

        # Look up the workflow sequence and head item (item_id required)
        seq = _db_wseq.get_sequence_by_doc_id(doc_id)
        if not seq:
            raise HTTPException(status_code=404, detail="Workflow sequence not found.")
        head_item = _db_wseq.get_effective_head(seq["id"])
        if not head_item:
            raise HTTPException(status_code=404, detail="Workflow head item not found.")

        prev_review_status = doc.get("doc_review_status")
        result = register_workflow_result(
            item_id=head_item["id"],
            registered_path=doc.get("file_path") or "",
            registered_doc_id=doc_id,
            registered_at=_now_iso(),
            actor_user_id=current_user["user_id"],
        )

        # DB004 §6.1: route doc_review_status transitions through
        # transition_document_review() (single writer)
        next_review_status = prev_review_status
        try:
            _updated = transition_document_review(
                doc_id=doc_id,
                action="submit",
                actor_user_id=current_user["user_id"],
                user_permissions=user_permissions,
            )
            if _updated:
                next_review_status = _updated.get("doc_review_status", prev_review_status)
        except TransitionError:
            # submit transition not needed in the current state
            # (pending_review/revised, etc.) — normal path
            pass
        except Exception:
            pass

        return doc, prev_review_status, next_review_status, result

    doc, prev_review_status, next_review_status, result = await anyio.to_thread.run_sync(_register_sync)

    # Broadcast SSE when an automatic transition occurs
    if next_review_status != prev_review_status:
        try:
            from flowgate.infra.events.publisher import broadcast_event, FlowEvent
            from flowgate.infra.events.event_types import EventType
            await broadcast_event(FlowEvent(
                event_type=EventType.DOC_REVIEW_STATUS_CHANGED,
                payload={
                    "doc_id": doc_id,
                    "prev_status": prev_review_status,
                    "next_status": next_review_status,
                    "rejection_reason": None,
                },
                audience="*",
                doc_id=doc_id,
                project=doc.get("project_id"),
            ))
        except Exception:
            pass

    return {"document": result or doc}


@router.get("/documents/{doc_id}/prompt")
def document_prompt_endpoint(
    doc_id: str,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Generate the next-action prompt (D017 r1 §5, Hook §10).

    Permission: document.read
    Record the prompt_copied event (PM decision No.5).
    """
    user_permissions = _project_permissions(current_user, _doc_project(doc_id))
    if "document.read" not in user_permissions:
        raise HTTPException(status_code=403, detail="document.read permission required.")

    try:
        result = build_prompt(
            doc_id=doc_id,
            actor_user_id=current_user["user_id"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    return result
