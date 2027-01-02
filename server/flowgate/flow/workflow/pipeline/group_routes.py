"""Workflow group endpoints: list, create, update, work base, state transitions, archive and timeline."""
from __future__ import annotations

import json
from typing import Any, Optional

import anyio.to_thread
import sqlalchemy as sa

from fastapi import Depends, HTTPException, Query, Request

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.infra.db import tables
from flowgate.infra.db.connection import now_iso
from flowgate.shared import locale as request_locale
from flowgate.shared import stored_messages
from flowgate.workspace.document.workflow import process as process_service
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.gate.merge.review import GitServiceError

from flowgate.flow.workflow.pipeline.service import (
    PermissionError as WFPermissionError,
    TransitionError,
    transition_group,
)
from flowgate.flow.workflow.pipeline.routes_common import (
    GroupCreateRequest, GroupTransitionRequest, GroupUpdateRequest, _group_project, _member_permissions,
    _project_permissions, router,
)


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
    """The new Flow's requirement (R) start card, placed by the server in the create request.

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
    """Create a new group.

    Automatically reserve group_id when omitted.
    ``with_requirement`` true also places the requirement start card (``_place_requirement_card``); the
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
    """Update a group (title / priority / module).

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

    Display only; the PATCH judges again.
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
    """The PATCH body as a JSON object.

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

    ``expected_work_base_ref`` must equal the stored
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
    Permission: varies by action.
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
    """Soft-delete a group.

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


_RESPONDER_EVENTS = ("qna_responder_failed", "qna_user_decision_required")


def _localized_event(row: dict, locale: str) -> dict:
    """A timeline row with its stored responder message in ``locale``; any other row as it is."""
    if row.get("event_type") not in _RESPONDER_EVENTS:
        return row
    try:
        meta = json.loads(row.get("metadata") or "")
        message = meta.get("message")
        shown = stored_messages.responder_message(meta.get("error_code"), message, locale)
    except (ValueError, TypeError, AttributeError):
        return row
    if shown == message:
        return row
    return {**row, "metadata": json.dumps({**meta, "message": shown}, ensure_ascii=False)}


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
    columns = tables.workflow_events.c
    in_group = sa.null() if gid is None else columns.group_id == gid    # ``== None`` would be IS NULL
    events = store._fetch_all(
        sa.select(tables.workflow_events).where(in_group).order_by(columns.created_at.desc()).limit(limit)
    )
    locale = request_locale.current_locale()
    return {"group_id": gid, "events": [_localized_event(dict(row), locale) for row in events], "total": len(events)}
