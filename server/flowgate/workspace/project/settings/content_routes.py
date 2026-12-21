"""Project settings routes for messages, test commands and template bodies.

GET/POST/PATCH/DELETE /api/v1/projects/{project_id}/messages
GET/POST/PATCH/DELETE /api/v1/projects/{project_id}/test-commands
GET/POST/PUT/PATCH/DELETE /api/v1/projects/{project_id}/templates...

The routes here sit on their own ``router``. ``routes`` includes it at the place these routes
had among its own, so every project settings route is registered in the same order as before.
``routes`` re-exports every name defined here.
"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel

from flowgate.account.identity.rbac.decorators import require_permission
from flowgate.workspace.project.settings.service import (
    KoFallbackProtected,
    delete_template,
    delete_template_content,
    get_template_content,
    list_template_contents,
    list_templates,
    put_template_content,
    register_template_content,
    update_template,
)
from flowgate.workspace.project.templates import provision as _tp
from flowgate.workspace.conversation.repository import messages as messages_db
from flowgate.delivery.verify.runs import command as test_command_service

router = APIRouter()


# ─────────────────────────────────────────────────────────────────────────────
# Project messages.
# Settings > Project management > Message management CRUD + mention-add dialog query.
# Reuses the project.settings.* RBAC keys; dedicated message keys
# are not stored here. [All] travels as doc_type="*" with no transform.
# ─────────────────────────────────────────────────────────────────────────────

def _message_to_view(row: dict) -> dict:
    """Map a project_messages row to the API response shape (project -> project_id)."""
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

    With doc_type: returns the requested type + [All]('*') union.
    Display ordering, priority and deduplication are handled by the consumer; this returns the wire set as-is.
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
