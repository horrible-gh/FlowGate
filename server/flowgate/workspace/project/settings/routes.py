"""Project settings API router (D018 r1 §C, D-3).

GET/POST/PATCH/DELETE /api/v1/projects/{project_id}/document-types
POST                  /api/v1/projects/{project_id}/templates
GET/PATCH             /api/v1/projects/{project_id}/settings
GET/PATCH             /api/v1/projects/{project_id}/paths  (→ settings alias)
GET                   /api/v1/projects/{project_id}/storage-root
GET                   /api/v1/projects/{project_id}/numbering/impact
POST                  /api/v1/projects/{project_id}/numbering/migrate
POST                  /api/v1/projects/{project_id}/numbering/verify
GET                   /api/v1/jobs/{job_id}/status
"""
from __future__ import annotations

import os
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.account.identity.rbac.decorators import require_permission
from flowgate.workspace.project.settings.service import (
    KoFallbackProtected,
    create_document_type,
    delete_document_type,
    delete_template,
    delete_template_content,
    enqueue_numbering_migrate,
    get_numbering_impact,
    get_numbering_job,
    get_project_settings,
    get_template_content,
    get_template_registry,
    list_document_types,
    list_template_contents,
    list_templates,
    put_template_content,
    register_template_content,
    update_document_type,
    update_project_settings,
    update_template,
    verify_numbering,
)
from flowgate.account.settings.system import source_mode as source_mode_service
from flowgate.workspace.project.templates import provision as _tp
from flowgate.workspace.project.repository import projects as projects_db
from flowgate.workspace.conversation.repository import messages as messages_db
from flowgate.shared.id_validators import validate_project_id
from flowgate.infra.storage.migration import apply_storage_change
from flowgate.infra.storage.paths import describe_storage_root
from flowgate.delivery.verify.runs import command as test_command_service

router = APIRouter(tags=["ProjectSettings"])


def _status_to_is_active(status: str) -> int | None:
    normalized = (status or "active").strip().lower()
    if normalized == "all":
        return None
    if normalized == "active":
        return 1
    if normalized in {"inactive", "archive", "archived"}:
        return 0
    raise HTTPException(status_code=422, detail="status must be one of: all, active, inactive")


def _attach_project_modules(projects: list[dict]) -> list[dict]:
    """Attach each project's module list with one batch read (0559 B0001).

    The per-project list_modules() loop here was what made GET /projects cost
    1 + 2N queries. list_modules_bulk() answers the whole page in one chunked
    query pair, so both callers — the N-project list endpoint and
    _project_state_response()'s single-project list — read the same rows they
    read before, at a query count that no longer follows the project count.
    """
    modules_by_project = projects_db.list_modules_bulk(
        [p["project_id"] for p in projects]
    )
    for p in projects:
        modules = modules_by_project.get(p["project_id"], [])
        p["modules"] = [
            {"name": m["name"], "title": m.get("title") or m["name"]}
            for m in modules
        ]
    return projects


@router.get("/projects")
def list_projects_endpoint(
    status: str = Query("active"),
    user=Depends(get_current_user),
):
    """Project list with an explicit management scope.

    General consumers receive active projects by default. Archive/restore
    management views pass status=all to render both states. A system
    administrator sees every project; anyone else only the projects they are a
    member of (filtered in SQL).
    """
    from flowgate.account.identity.rbac.access import visible_project_clause

    projects = projects_db.list_projects(
        is_active=_status_to_is_active(status),
        visible_clause=visible_project_clause(user),
    )
    from flowgate.account.identity.rbac import capabilities

    _attach_project_modules(projects)
    for project in projects:
        project["capabilities"] = capabilities.project(user, project)
    return {"projects": projects}


@router.get("/projects/{project_id}/capabilities")
def get_project_capabilities(project_id: str, user=Depends(get_current_user)):
    from flowgate.infra.db.connection import get_store
    from flowgate.account.identity.rbac import access, capabilities

    access.require(user, project_id, "project.view")
    row = get_store()._fetch_one("SELECT * FROM projects WHERE project_id = ?", [project_id])
    if not row or project_id == "__SYSTEM__":
        raise HTTPException(status_code=404, detail="project_not_found")
    return {"project_id": project_id, "capabilities": capabilities.project(user, row)}


class ProjectCreate(BaseModel):
    project_name: str
    project_id: str | None = None
    description: str | None = None
    color: str | None = None
    # the workspace the project belongs to (default workspace when omitted).
    workspace_id: str | None = None


class ProjectStatusPatch(BaseModel):
    is_active: bool | None = None
    status: str | None = None


def _project_state_response(project_id: str) -> dict:
    row = projects_db.get_by_id(project_id)
    if not row:
        raise HTTPException(status_code=404, detail="Project not found")
    return _attach_project_modules([row])[0]


def _set_project_active(project_id: str, is_active: bool) -> dict:
    current = projects_db.get_by_id(project_id)
    if not current:
        raise HTTPException(status_code=404, detail="Project not found")

    target = 1 if is_active else 0
    if int(current.get("is_active", 1)) != target:
        if is_active:
            projects_db.add_allowed_project(project_id)
        else:
            projects_db.remove_allowed_project(project_id)
    return _project_state_response(project_id)


@router.patch("/projects/{project_id}/status")
def patch_project_status(
    project_id: str,
    body: ProjectStatusPatch,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    if body.is_active is not None:
        return _set_project_active(project_id, bool(body.is_active))
    if body.status is not None:
        is_active = _status_to_is_active(body.status)
        if is_active is None:
            raise HTTPException(status_code=422, detail="status must be active or inactive")
        return _set_project_active(project_id, is_active == 1)
    raise HTTPException(status_code=422, detail="is_active or status is required")


@router.post("/projects/{project_id}/archive")
def archive_project(
    project_id: str,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    return _set_project_active(project_id, False)


@router.post("/projects/{project_id}/restore")
def restore_project(
    project_id: str,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    return _set_project_active(project_id, True)


def _is_archived(row: dict) -> bool:
    value = row.get("is_active")
    return value is not None and not int(value)


def _project_conflict(row: dict, field: str, message: str) -> HTTPException:
    """422 for a create that collides with an existing project (flowgate.v02.0152).

    The Designer only lists active projects, so a collision with an archived one
    used to look like "already exists" for a project nobody could see. The code
    tells the two apart, and the existing row's id/name let the screen point at
    the project to restore.
    """
    archived = _is_archived(row)
    if archived:
        code = "project_archived_conflict"
    elif field == "project_name":
        code = "project_name_conflict"
    else:
        code = "project_id_conflict"
    return HTTPException(
        status_code=422,
        detail={
            "code": code,
            "field": field,
            "archived": archived,
            "project_id": row.get("project_id"),
            "project_name": row.get("project_name"),
            "message": message + (" (archived; restore it or choose another value)" if archived else ""),
        },
    )


@router.post("/projects", status_code=201)
def create_project_endpoint(
    body: ProjectCreate,
    user=Depends(get_current_user),
):
    from flowgate.account.identity.workspaces import service as workspace_service

    # 워크스페이스 › 공용 정책 › 새 프로젝트를 만들 수 있는 사람 (flowgate.v02.0020).
    try:
        workspace_id = workspace_service.resolve_create_workspace(user, body.workspace_id)
    except workspace_service.WorkspaceError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code}) from None
    same_name = projects_db.get_by_name(body.project_name)
    if same_name:
        raise _project_conflict(
            same_name,
            "project_name",
            f"A project with the same name already exists: {body.project_name}",
        )
    if body.project_id:
        try:
            project_id = validate_project_id(body.project_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    else:
        try:
            from flowgate.shared.slug import project_name_to_slug

            project_id = project_name_to_slug(body.project_name)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=f"Failed to convert project name: {e}")
    same_id = projects_db.get_by_id(project_id)
    if same_id:
        raise _project_conflict(
            same_id,
            "project_id",
            f"A project with the same ID already exists: {project_id}"
            if body.project_id
            else f"Slug conversion result conflicts with an existing project ID: {project_id!r}",
        )
    project = projects_db.create({
        "project_id": project_id,
        "project_name": body.project_name,
        "description": body.description or "",
        "color": body.color,
        "is_active": 1,
    })
    workspace_service.on_project_created(user, project_id, workspace_id)
    return projects_db.get_by_id(project_id) or project


def _doc_type_to_view(row: dict) -> dict:
    """Map a DB row to frontend field names."""
    from flowgate.flow.workplan.plan import service as work_plan_service

    template_path = row.get("template_path")
    annotated = work_plan_service.annotate_types([row])[0]
    view = {
        "id": row.get("id"),
        "project_id": row.get("project_id"),
        "code": row.get("type_code"),
        "label": row.get("type_name"),
        "category": row.get("series"),
        "color": row.get("color"),
        "template": os.path.basename(template_path) if template_path else None,
        "template_path": template_path,
        "is_system": row.get("is_system"),
        "is_active": row.get("is_active"),
        "sort_order": row.get("sort_order"),
        # "can this type be counted in a work plan, and in what unit".
        # Additive — every key above keeps its meaning.
        "countable": annotated.get("countable"),
        "unit": annotated.get("unit"),
    }
    if annotated.get("pair_code"):
        view["pair_code"] = annotated["pair_code"]
    return view


def _work_plan_countable_view(entry: dict) -> dict:
    """0429 T0004 task 2: the work-plan-only sort/dedup registry, additive to `data`.

    Field names mirror _doc_type_to_view (code/label/category/unit/pair_code) so the
    client can read both shapes the same way, without hardcoding the type order itself.
    """
    view = {
        "code": entry.get("code"),
        "label": entry.get("name"),
        "category": entry.get("series"),
        "unit": entry.get("unit"),
    }
    if entry.get("pair_code"):
        view["pair_code"] = entry["pair_code"]
    if entry.get("pair_name"):
        view["pair_name"] = entry["pair_name"]
    return view


@router.get("/projects/{project_id}/document-types")
def list_doc_types(
    project_id: str,
    locale: str = Query("ko"),
    user=Depends(require_permission("project.settings.read", "project_id")),
):
    from flowgate.flow.workplan.plan import service as work_plan_service

    types = list_document_types(project_id, locale=locale)
    # task 2: additive — the existing `data` shape/order (series, sort_order,
    # type_code) stays exactly as settings screens expect it. This second array is the
    # sole work-plan-scope sort/dedup registry (list_countable_types), so the create
    # dialog / editor / proposal dialog never re-derive it by hand from `data`.
    countable_types = work_plan_service.list_countable_types(project_id, locale)
    return {
        "data": [_doc_type_to_view(t) for t in types],
        "work_plan_countable_types": [_work_plan_countable_view(e) for e in countable_types],
    }


class DocTypeCreate(BaseModel):
    # Frontend sends: code, label, category, color, i18n_key
    # Legacy server format: type_code, type_name, series
    code: str | None = None
    type_code: str | None = None
    label: str | None = None
    type_name: str | None = None
    category: str | None = None
    series: str | None = None
    color: str | None = None
    is_active: int = 1
    sort_order: int = 0
    i18n_key: str | None = None  # accepted but not stored (schema removed)


@router.post("/projects/{project_id}/document-types", status_code=201)
def create_doc_type(
    project_id: str,
    body: DocTypeCreate,
    user=Depends(require_permission("project.document_type.manage", "project_id")),
):
    resolved_code = body.code or body.type_code
    resolved_name = body.label or body.type_name
    resolved_series = body.category or body.series
    if not resolved_code:
        raise HTTPException(status_code=422, detail="type_code (or code) is required")
    if not resolved_series:
        raise HTTPException(status_code=422, detail="series (or category) is required")
    data = {
        "type_code": resolved_code,
        "type_name": resolved_name,
        "series": resolved_series,
        "color": body.color,
        "is_active": body.is_active,
        "sort_order": body.sort_order,
    }
    try:
        return create_document_type(project_id, data)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc))


class DocTypePatch(BaseModel):
    # Frontend sends: code, label, category, color, i18n_key (or just is_active for toggle)
    # Legacy server format: type_name, series, color, is_active, sort_order
    label: str | None = None
    type_name: str | None = None
    category: str | None = None
    series: str | None = None
    color: str | None = None
    is_active: int | None = None
    sort_order: int | None = None
    code: str | None = None      # accepted but ignored (code change not supported)
    i18n_key: str | None = None  # accepted but not stored


@router.patch("/projects/{project_id}/document-types/{type_id}")
def update_doc_type(
    project_id: str,
    type_id: int,
    body: DocTypePatch,
    user=Depends(require_permission("project.document_type.manage", "project_id")),
):
    updates: dict = {}
    resolved_name = body.label if body.label is not None else body.type_name
    if resolved_name is not None:
        updates["type_name"] = resolved_name
    resolved_series = body.category if body.category is not None else body.series
    if resolved_series is not None:
        updates["series"] = resolved_series
    for field in ("color", "is_active", "sort_order"):
        val = getattr(body, field)
        if val is not None:
            updates[field] = val
    row = update_document_type(project_id, type_id, updates)
    if not row:
        raise HTTPException(status_code=404, detail="Document type not found")
    return row


@router.delete("/projects/{project_id}/document-types/{type_id}")
def delete_doc_type(
    project_id: str,
    type_id: int,
    user=Depends(require_permission("project.document_type.manage", "project_id")),
):
    try:
        if not delete_document_type(project_id, type_id):
            raise HTTPException(status_code=404, detail="Document type not found")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"detail": "deleted"}


# ─────────────────────────────────────────────────────────────────────────────
# Project messages (the earlier change; the plan, the earlier implementation, ).
# Settings > Project management > Message management CRUD + mention-add dialog query.
# Reuses the project.settings.* RBAC keys; dedicated message keys
# were DEFERRED by DB0008. [All] travels as doc_type="*" with no transform (§3.4).
# ─────────────────────────────────────────────────────────────────────────────

def _message_to_view(row: dict) -> dict:
    """Map a project_messages row to the P0006 §3.3 wire shape (project -> project_id)."""
    return {
        "id": row.get("id"),
        "project_id": row.get("project"),
        "doc_type": row.get("doc_type"),
        "message": row.get("message"),
        "updated_at": row.get("updated_at"),
        "usage": row.get("message_usage"),
        "title": row.get("title"),
        "kind": row.get("kind"),
        "sort_order": row.get("sort_order"),
    }


@router.get("/projects/{project_id}/messages")
def list_messages(
    project_id: str,
    doc_type: str | None = Query(None),
    usage: Literal["document", "chat"] = Query("document"),
    user=Depends(require_permission("project.settings.read", "project_id")),
):
    """Management list (no doc_type) or mention-add dialog union (doc_type given).

    With doc_type: returns the requested type + [All]('*') union (P0006 §4.5).
    Display order/priority/dedup is L0007's concern; this returns the wire set as-is.
    """
    if usage == "chat":
        rows = messages_db.list_by_project(project_id, "chat")
    elif doc_type is not None:
        rows = messages_db.list_for_dialog(project_id, doc_type)
    else:
        rows = messages_db.list_by_project(project_id)
    return {"data": [_message_to_view(r) for r in rows]}


class MessageCreate(BaseModel):
    doc_type: str | None = None
    message: str | None = None
    usage: Literal["document", "chat"] = "document"
    title: str | None = None
    kind: Literal["sticky", "once"] = "once"
    sort_order: int = 0


def _message_title(title: str | None, required: bool) -> str:
    if title is None and not required:
        return ""
    title = (title or "").strip()
    if not title or len(title) > 12:
        raise HTTPException(status_code=422, detail="title must contain 1 to 12 characters")
    return title


@router.post("/projects/{project_id}/messages", status_code=201)
def create_message(
    project_id: str,
    body: MessageCreate,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    doc_type = "*" if body.usage == "chat" else (body.doc_type or "").strip()
    title = _message_title(body.title, body.usage == "chat")
    message = (body.message or "").strip()
    if not doc_type:
        raise HTTPException(status_code=422, detail="doc_type is required")
    if not message:
        raise HTTPException(status_code=422, detail="message is required")
    row = messages_db.create(project_id, doc_type, message, usage=body.usage,
                             title=title, kind=body.kind, sort_order=body.sort_order)
    return _message_to_view(row)


class MessagePatch(BaseModel):
    doc_type: str | None = None
    message: str | None = None
    title: str | None = None
    kind: Literal["sticky", "once"] | None = None
    sort_order: int | None = None


@router.patch("/projects/{project_id}/messages/{message_id}")
def update_message_endpoint(
    project_id: str,
    message_id: int,
    body: MessagePatch,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    current = messages_db.get_by_id(message_id)
    if not current or current["project"] != project_id:
        raise HTTPException(status_code=404, detail="Message not found")
    updates: dict = {}
    provided = body.model_dump(exclude_unset=True)
    if any(value is None for value in provided.values()):
        raise HTTPException(status_code=422, detail="message fields must not be null")
    if "title" in provided:
        updates["title"] = _message_title(body.title, True)
    for field in ("kind", "sort_order"):
        if field in provided:
            updates[field] = provided[field]
    if body.doc_type is not None:
        doc_type = body.doc_type.strip()
        if not doc_type:
            raise HTTPException(status_code=422, detail="doc_type must not be empty")
        updates["doc_type"] = "*" if current["message_usage"] == "chat" else doc_type
    if body.message is not None:
        message = body.message.strip()
        if not message:
            raise HTTPException(status_code=422, detail="message must not be empty")
        updates["message"] = message
    row = messages_db.update(message_id, updates, project=project_id)
    if not row:
        raise HTTPException(status_code=404, detail="Message not found")
    return _message_to_view(row)


@router.delete("/projects/{project_id}/messages/{message_id}")
def delete_message_endpoint(
    project_id: str,
    message_id: int,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    if not messages_db.delete(message_id, project=project_id):
        raise HTTPException(status_code=404, detail="Message not found")
    return {"detail": "deleted"}


# -----------------------------------------------------------------------------
# Project test commands.
# Settings > Project > "Test commands" CRUD. Reuses the project.settings.* RBAC keys
# (P section auth). A user DELETE never physically deletes — the service flips the row to
# status='suppressed' (a tombstone). Auto-reflection from passed remote runs and the TS-mention
# "Verified test commands" block read the same store (test_command_service).
# -----------------------------------------------------------------------------

@router.get("/projects/{project_id}/test-commands")
def list_test_commands(
    project_id: str,
    user=Depends(require_permission("project.settings.read", "project_id")),
):
    return {"data": test_command_service.list_for_view(project_id)}


class TestCommandCreate(BaseModel):
    command: str | None = None
    description: str | None = None


@router.post("/projects/{project_id}/test-commands", status_code=201)
def create_test_command(
    project_id: str,
    body: TestCommandCreate,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    try:
        return test_command_service.create_manual(
            project_id, body.command or "", body.description or ""
        )
    except test_command_service.TestCommandConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except test_command_service.TestCommandValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


class TestCommandPatch(BaseModel):
    command: str | None = None
    description: str | None = None


@router.patch("/projects/{project_id}/test-commands/{command_id}")
def update_test_command(
    project_id: str,
    command_id: int,
    body: TestCommandPatch,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    try:
        row = test_command_service.patch(
            project_id, command_id, body.model_dump(exclude_unset=True)
        )
    except test_command_service.TestCommandConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except test_command_service.TestCommandValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if row is None:
        raise HTTPException(status_code=404, detail="Test command not found")
    return row


@router.delete("/projects/{project_id}/test-commands/{command_id}")
def delete_test_command(
    project_id: str,
    command_id: int,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    if not test_command_service.delete(project_id, command_id):
        raise HTTPException(status_code=404, detail="Test command not found")
    return {"detail": "deleted"}


# ── Template-body provision ───────────────────────
# Registered BEFORE the /templates/{template_id}/... management routes so the
# reserved literal `active` is never mistaken for a numeric {template_id}.

def _resolve_locale(request: Request, x_locale: str | None) -> str:
    header = x_locale if x_locale is not None else request.headers.get("x-locale")
    return _tp.normalize_locale(header)


@router.get("/projects/{project_id}/templates/active/{type_code}")
def get_active_template(
    project_id: str,
    type_code: str,
    request: Request,
    x_locale: str | None = Header(default=None, alias="x-locale"),
    user=Depends(require_permission("project.document.create", "project_id")),
):
    """G1 — resolve and return the active template body for (type, x-locale)."""
    req_locale = _resolve_locale(request, x_locale)
    try:
        r = _tp.resolve_active_template(project_id, type_code, req_locale)
    except _tp.UnknownDesignType:
        raise HTTPException(status_code=404, detail=f"Unknown document type '{type_code}'")
    return {
        "project_id": project_id,
        "type_code": type_code,
        "requested_locale": req_locale,
        "resolved_locale": r["resolved_locale"],
        "resolution": r["resolution"],
        "scope": r["scope"],
        "is_active": r["is_active"],
        "bytes": r["bytes"],
        "content": r["content"],
    }


@router.get("/projects/{project_id}/templates/active/{type_code}/meta")
def get_active_template_meta(
    project_id: str,
    type_code: str,
    request: Request,
    x_locale: str | None = Header(default=None, alias="x-locale"),
    user=Depends(require_permission("project.document.create", "project_id")),
):
    """G2 — resolution meta (no body): resolved_locale / available_locales / bytes."""
    req_locale = _resolve_locale(request, x_locale)
    try:
        return _tp.resolve_active_meta(project_id, type_code, req_locale)
    except _tp.UnknownDesignType:
        raise HTTPException(status_code=404, detail=f"Unknown document type '{type_code}'")


# ── Template-body management ──────────────────────

@router.get("/projects/{project_id}/templates")
def list_tpls(
    project_id: str,
    type_code: str | None = Query(None),
    user=Depends(require_permission("project.settings.read", "project_id")),
):
    """E1 — registry rows for the project (+ held locales per row)."""
    return {"templates": list_templates(project_id, type_code)}


class TemplateContentBody(BaseModel):
    type_code: str
    locale: str
    content: str


@router.post("/projects/{project_id}/templates", status_code=201)
def register_tpl(
    project_id: str,
    body: TemplateContentBody,
    user=Depends(require_permission("project.document_type.manage", "project_id")),
):
    """E4 — JSON body registration: ensure registry (is_active=0) + first body."""
    try:
        return register_template_content(
            project_id, body.type_code, body.locale, body.content,
            user_id=user.get("user_id"),
        )
    except _tp.TemplateValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/projects/{project_id}/templates/{template_id}/contents")
def list_tpl_contents(
    project_id: str,
    template_id: int,
    user=Depends(require_permission("project.settings.read", "project_id")),
):
    """E2 — locale body metadata (no content)."""
    rows = list_template_contents(project_id, template_id)
    if rows is None:
        raise HTTPException(status_code=404, detail="Template not found")
    return {"template_id": template_id, "contents": rows}


@router.get("/projects/{project_id}/templates/{template_id}/contents/{locale}")
def get_tpl_content(
    project_id: str,
    template_id: int,
    locale: str,
    user=Depends(require_permission("project.settings.read", "project_id")),
):
    """E3 — single locale body (full content)."""
    row = get_template_content(project_id, template_id, locale)
    if row is None:
        raise HTTPException(status_code=404, detail="Template not found")
    return row


class TemplateContentPut(BaseModel):
    content: str


@router.put("/projects/{project_id}/templates/{template_id}/contents/{locale}")
def put_tpl_content(
    project_id: str,
    template_id: int,
    locale: str,
    body: TemplateContentPut,
    user=Depends(require_permission("project.document_type.manage", "project_id")),
):
    """E5 — register/replace a locale body (no redeploy, idempotent)."""
    try:
        result = put_template_content(
            project_id, template_id, locale, body.content, user_id=user.get("user_id"),
        )
    except _tp.TemplateValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if result is None:
        raise HTTPException(status_code=404, detail="Template not found")
    return result


@router.delete("/projects/{project_id}/templates/{template_id}/contents/{locale}")
def delete_tpl_content(
    project_id: str,
    template_id: int,
    locale: str,
    user=Depends(require_permission("project.document_type.manage", "project_id")),
):
    """E6 — delete a locale body (ko-fallback protected)."""
    try:
        result = delete_template_content(project_id, template_id, locale)
    except KoFallbackProtected as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if result is None:
        raise HTTPException(status_code=404, detail="Template not found")
    if not result:
        raise HTTPException(status_code=404, detail="Template content not found")
    return {"detail": "deleted", "template_id": template_id, "locale": locale}


class TemplatePatch(BaseModel):
    is_active: int | None = None


@router.patch("/projects/{project_id}/templates/{template_id}")
def update_tpl(
    project_id: str,
    template_id: int,
    body: TemplatePatch,
    user=Depends(require_permission("project.document_type.manage", "project_id")),
):
    """E7 — activation toggle (existing contract)."""
    row = update_template(project_id, template_id, body.model_dump())
    if not row:
        raise HTTPException(status_code=404, detail="Template not found")
    return row


@router.delete("/projects/{project_id}/templates/{template_id}")
def delete_tpl(
    project_id: str,
    template_id: int,
    user=Depends(require_permission("project.document_type.manage", "project_id")),
):
    if not delete_template(project_id, template_id):
        raise HTTPException(status_code=404, detail="Template not found")
    return {"detail": "deleted"}


@router.get("/projects/{project_id}/settings")
@router.get("/projects/{project_id}/paths")
def get_settings(
    project_id: str,
    user=Depends(require_permission("project.settings.read", "project_id")),
):
    row = get_project_settings(project_id)
    return row or {}


@router.get("/projects/{project_id}/storage-root")
def get_project_storage_root(
    project_id: str,
    user=Depends(require_permission("project.settings.read", "project_id")),
):
    if not projects_db.get_by_id(project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    return describe_storage_root(project_id)


class ProjectSettingsPatch(BaseModel):
    group_structure: int | None = None
    digits_group: int | None = None
    digits_sub_group: int | None = None
    digits_type: int | None = None
    storage_root_override: str | None = None
    source_mode_override: str | None = None
    tr_self_check_enabled: bool | None = None


class GlobalSourceModeBody(BaseModel):
    mode: str


class ProjectSourceModeBody(BaseModel):
    override: str | None = None


def _source_mode_error(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"ok": False, "error": {"code": code, "message": message}},
    )


@router.get("/settings/mode")
def get_global_source_mode(user=Depends(require_permission("system.settings.manage"))):
    return {"ok": True, "scope": "global", "mode": source_mode_service.get_global_mode()}


@router.put("/settings/mode")
def put_global_source_mode(
    body: GlobalSourceModeBody,
    user=Depends(require_permission("system.settings.manage")),
):
    try:
        return source_mode_service.set_global_mode(body.mode, updated_by=user.get("user_id"))
    except ValueError as exc:
        return _source_mode_error(422, "invalid_request", str(exc))


@router.get("/settings/project/{project_id}/mode")
def get_project_source_mode(
    project_id: str,
    user=Depends(require_permission("project.settings.read", "project_id")),
):
    try:
        return source_mode_service.get_project_mode(project_id)
    except LookupError as exc:
        return _source_mode_error(404, "not_found", str(exc))


@router.put("/settings/project/{project_id}/mode")
def put_project_source_mode(
    project_id: str,
    body: ProjectSourceModeBody,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    try:
        return source_mode_service.set_project_mode(project_id, body.override)
    except LookupError as exc:
        return _source_mode_error(404, "not_found", str(exc))
    except ValueError as exc:
        return _source_mode_error(422, "invalid_request", str(exc))


@router.patch("/projects/{project_id}/settings")
@router.patch("/projects/{project_id}/paths")
def patch_settings(
    project_id: str,
    body: ProjectSettingsPatch,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    updates = body.model_dump(exclude_unset=True)
    try:
        return update_project_settings(project_id, updates)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get("/projects/{project_id}/numbering/impact")
def numbering_impact(
    project_id: str,
    user=Depends(require_permission("project.settings.read", "project_id")),
):
    return get_numbering_impact(project_id)


class NumberingMigrateBody(BaseModel):
    target: str
    from_width: int
    to_width: int


@router.post("/projects/{project_id}/numbering/migrate", status_code=202)
def numbering_migrate(
    project_id: str,
    body: NumberingMigrateBody,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    try:
        job = enqueue_numbering_migrate(
            project_id,
            body.target,
            body.from_width,
            body.to_width,
            requested_by=user.get("user_id", ""),
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"job": job}


@router.post("/projects/{project_id}/numbering/verify")
def numbering_verify(
    project_id: str,
    user=Depends(require_permission("project.settings.read", "project_id")),
):
    return verify_numbering(project_id)


@router.get("/jobs/{job_id}/status")
def job_status(job_id: int, user=Depends(get_current_user)):
    """A numbering job's status; the caller needs ``project.settings.read`` on the job's project."""
    from flowgate.account.identity.rbac import access

    row = get_numbering_job(job_id)
    if not row:
        raise HTTPException(status_code=404, detail="Job not found")
    access.require(user, row.get("project_id"), "project.settings.read")
    return row


class StorageMigrateBody(BaseModel):
    new_root: str
    confirm: bool = False


@router.post("/projects/{project_id}/storage/migrate")
def storage_migrate(
    project_id: str,
    body: StorageMigrateBody,
    user=Depends(require_permission("project.settings.edit", "project_id")),
):
    """Change project storage path + migrate old data + verify + permanently delete legacy.

    Synchronous call. Response includes per-stage results.
    On verification failure, legacy data is preserved and ok=False.
    """
    if not body.confirm:
        raise HTTPException(status_code=422, detail="confirm=true is required")
    new_root = (body.new_root or "").strip()
    if not new_root:
        raise HTTPException(status_code=422, detail="new_root is empty")
    try:
        result = apply_storage_change(project_id, new_root)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    return result
