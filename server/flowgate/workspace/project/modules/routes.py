"""Module/Group/Document list API (for selecting reference documents in NextActionModal).
New module creation API.

Endpoints:
  GET  /flowgate/api/v1/modules                                      Module list
  GET  /flowgate/api/v1/modules/{module}/groups                      Group list
  GET  /flowgate/api/v1/modules/{module}/groups/{group_id}/documents Document list
  POST /flowgate/api/v1/projects/{project_id}/modules                Module creation
  POST /flowgate/api/v1/projects/{project_id}/modules/{name}/archive Group archive
  POST /flowgate/api/v1/projects/{project_id}/modules/{name}/restore Group restore
  DELETE /flowgate/api/v1/projects/{project_id}/modules/{name}       Empty Group delete

Document identifier format: {module}/{group_code}/{seq}/{doc_code}
  e.g.) server/0001/1/the requirement
"""
from __future__ import annotations

import re
from typing import Any, Optional

import sqlalchemy as sa
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from flowgate.workspace.conversation.repository import conversation_turns as conversation_turn_store
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.workspace.project.listing.flow_state import flow_states
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.ai.source.auth_outbound import (
    can_read_project,
    chat_edge_refusal,
    readable_project_clause,
    reads_as_user,
    verify_bearer,
)
from flowgate.interaction.help.url import help_url
from flowgate.shared import ai_run_ports

router = APIRouter(prefix="/api/v1", tags=["Modules"])

_MODULE_NAME_RE = re.compile(r'^[a-z0-9_\-]+$')

_d = tables.documents.c
_g = tables.groups.c
_p = tables.projects.c
_pm = tables.project_modules.c


def _equals(column, value: Any):
    """``column = value`` of a nullable column (SQLite: a TEXT PRIMARY KEY too). A missing value matches no row
    (``== None`` would be IS NULL)."""
    return sa.null() if value is None else column == value


def validate_module_name(value: str) -> str:
    """Module name only allows [a-z0-9_-]."""
    if value is None:
        raise ValueError("module name cannot be None")
    value = str(value)
    if not _MODULE_NAME_RE.match(value):
        raise ValueError(f"module name format is invalid (M031): {value!r}")
    return value


def _fail(status: int, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"ok": False, "http_status": status,
                 "error_message": message, "help_url": help_url()},
    )


def _readable_clause(auth: dict, column: str) -> tuple[str, list]:
    """``AND ...`` limited to the projects the caller may read.

    The whole visibility rule (membership and permission) runs in SQL as a
    condition on ``column``; no project row is loaded to be judged in Python.
    """
    return readable_project_clause(auth, column)


def _doc_project(doc_id: str) -> Optional[str]:
    """The stored project of a document (None when it does not exist)."""
    row = db_docs.get_by_id(doc_id)
    return (row or {}).get("project_id") or None


def _group_code(group_id: str) -> str:
    """Extract short group code from group_id (third component).

    e.g.) flowgate.server.0001 → 0001
    """
    parts = group_id.split(".", 2)
    return parts[2] if len(parts) == 3 else group_id


def _doc_identifier(module: str, group_id: str, seq: int, type_code: str) -> str:
    """Required identifier format: {module}/{group_code}/{seq}/{doc_code}."""
    code = _group_code(group_id)
    doc_code = f"{seq:04d}-{type_code}" if type_code and seq else ""
    return f"{module}/{code}/{seq}/{doc_code}"


# ── GET /modules ───────────────────────────────────────────────────────────────

@router.get("/modules")
def list_modules(
    request: Request,
    project_id: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
):
    """Return module list.

    Query params:
      project_id  (optional) project ID filter
      limit    (default 100, max 200)
      offset   (default 0)
    """
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth

    if limit < 1 or limit > 200:
        return _fail(400, "limit must be between 1 and 200")

    store = get_store()

    if project_id and not can_read_project(auth, project_id):
        return _fail(403, "You do not have permission to read this project")

    if project_id:
        count_sql = (
            "SELECT COUNT(*) as cnt FROM project_modules WHERE project_id = ?"
        )
        data_sql = (
            "SELECT pm.module_id AS module_id, pm.name AS name, pm.title AS title, "
            "pm.work_base_ref AS work_base_ref "
            "FROM project_modules pm "
            "WHERE pm.project_id = ? "
            "ORDER BY pm.name LIMIT ? OFFSET ?"
        )
        count_row = store._fetch_one(count_sql, [project_id])
        rows = store._fetch_all(data_sql, [project_id, limit, offset])
    else:
        visible_sql, visible_params = _readable_clause(auth, "pm.project_id")
        count_sql = "SELECT COUNT(*) as cnt FROM project_modules pm WHERE 1 = 1" + visible_sql
        data_sql = (
            "SELECT pm.module_id AS module_id, pm.name AS name, pm.title AS title, "
            "pm.work_base_ref AS work_base_ref "
            "FROM project_modules pm WHERE 1 = 1" + visible_sql + " "
            "ORDER BY pm.name LIMIT ? OFFSET ?"
        )
        count_row = store._fetch_one(count_sql, visible_params)
        rows = store._fetch_all(data_sql, [*visible_params, limit, offset])

    total = count_row["cnt"] if count_row else 0
    items = [
        {
            "module_id": r["name"],   # backward compat: module_id is exposed as slug (name)
            "name": r["name"],
            "title": r["title"] or r["name"],  # fallback to name when title is empty
            "work_base_ref": r["work_base_ref"],
        }
        for r in rows
    ]
    
    # prepend if 'none' module is missing from items (backward compat: "All" label)
    has_none = any(it.get("name") == "none" for it in items)
    if not has_none:
        items.insert(0, {
            "module_id": "none",
            "name": "none",
            "title": "All",
            "work_base_ref": None,
        })
    
    return JSONResponse(content={
        "ok": True, "total": total, "offset": offset, "limit": limit, "items": items,
    })


# ── GET /modules/{module}/groups ───────────────────────────────────────────────

@router.get("/modules/{module}/groups")
def list_groups_for_module(
    request: Request,
    module: str,
    project_id: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
):
    """Return list of groups belonging to a module.

    Query params:
      project_id  (optional) project ID filter
      status   not supported (400)
      limit, offset
    """
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth

    if limit < 1 or limit > 200:
        return _fail(400, "limit must be between 1 and 200")
    if status is not None:
        return _fail(400, "status is not supported")

    try:
        validate_module_name(module)
    except ValueError as exc:
        return _fail(422, str(exc))

    store = get_store()

    if project_id and not can_read_project(auth, project_id):
        return _fail(403, "You do not have permission to read this project")

    module_title_row = store._fetch_one(
        "SELECT title FROM project_modules WHERE project_id = ? AND name = ?",
        [project_id, module],
    )
    module_title = (module_title_row["title"] if module_title_row else None) or module

    # The outer groups row is aliased ``g`` so the visibility condition is tied to
    # the listed group's own project, in both the data and the count query.
    base_sql = "SELECT g.* FROM groups g WHERE g.module = ? AND g.deleted_at IS NULL"
    count_sql = "SELECT COUNT(*) as cnt FROM groups g WHERE g.module = ? AND g.deleted_at IS NULL"
    params: list = [module]

    if project_id:
        base_sql += " AND g.project_id = ?"
        count_sql += " AND g.project_id = ?"
        params.append(project_id)
    else:
        visible_sql, visible_params = _readable_clause(auth, "g.project_id")
        base_sql += visible_sql
        count_sql += visible_sql
        params.extend(visible_params)
    if not reads_as_user(auth):
        base_sql += " AND g.group_id = ?"
        count_sql += " AND g.group_id = ?"
        params.append(auth.get("group_id"))

    count_row = store._fetch_one(count_sql, params)
    total = count_row["cnt"] if count_row else 0

    data_sql = base_sql + " ORDER BY g.group_id LIMIT ? OFFSET ?"
    rows = store._fetch_all(data_sql, params + [limit, offset])
    states = flow_states(rows)

    items = [
        {
            "group_id": r["group_id"],
            "group_code": _group_code(r["group_id"]),
            "title": r.get("title"),
            "module": r.get("module"),
            "module_title": module_title,   # new field
            "project": r.get("project_id"),
            **states[r["group_id"]],
            "created_at": r.get("created_at"),
        }
        for r in rows
    ]
    return JSONResponse(content={
        "ok": True, "module": module,
        "total": total, "offset": offset, "limit": limit, "items": items,
    })


# ── GET /modules/{module}/groups/{group_id}/documents ─────────────────────────

@router.get("/modules/{module}/groups/{group_id}/documents")
def list_documents_for_group(
    request: Request,
    module: str,
    group_id: str,
    status: Optional[str] = None,
    type: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
):
    """Return list of documents belonging to a group.

    Document identifier format: {module}/{group_code}/{seq}/{doc_code}

    Query params:
      status  (optional) document status filter
      type    (optional) doc_type prefix filter (e.g. R)
      limit, offset
    """
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth

    if limit < 1 or limit > 200:
        return _fail(400, "limit must be between 1 and 200")

    try:
        validate_module_name(module)
    except ValueError as exc:
        return _fail(422, str(exc))

    store = get_store()

    group_row = store._fetch_one(
        sa.select(tables.groups).where(_equals(_g.group_id, group_id))
    )
    if group_row is None:
        return _fail(404, f"Group {group_id} does not exist")
    if not can_read_project(auth, group_row.get("project_id")):
        return _fail(403, "You do not have permission to read this project")

    if not reads_as_user(auth) and auth.get("group_id") != group_id:
        return _fail(403, "This token is not scoped to this group")

    # module match check skipped (if URL param differs from DB value, proceed silently;
    # group_id takes precedence — allowed for development convenience)

    conditions = [_equals(_d.group_id, group_id)]
    if status:
        conditions.append(_d.status == status)
    if type:
        conditions.append(_d.type_code.like(f"{type}%"))

    count_row = store._fetch_one(
        sa.select(sa.func.count().label("cnt")).select_from(tables.documents).where(*conditions)
    )
    total = count_row["cnt"] if count_row else 0

    rows = store._fetch_all(
        sa.select(tables.documents).where(*conditions)
        .order_by(_d.seq.asc()).limit(limit).offset(offset)
    )

    grp_module = group_row.get("module") or module
    items = []
    for r in rows:
        seq = r.get("seq") or 0
        type_code = r.get("type_code") or ""
        identifier = _doc_identifier(grp_module, group_id, seq, type_code)
        items.append({
            "doc_id": r["doc_id"],
            "doc_identifier": identifier,
            "type_code": type_code,
            "seq": seq,
            "title": r.get("title"),
            "status": r.get("status"),
            "created_at": r.get("created_at"),
            "updated_at": r.get("updated_at"),
        })

    return JSONResponse(content={
        "ok": True, "group_id": group_id, "module": grp_module,
        "total": total, "offset": offset, "limit": limit, "items": items,
    })


# ── GET /documents/{doc_id}/predecessors ──────────────────────────────────────

@router.get("/documents/{doc_id}/predecessors")
def list_predecessor_docs(request: Request, doc_id: str, limit: int = 2):
    """Return the workflow-sequence predecessor result documents for ``doc_id``.

    NextActionModal needs to *visibly* auto-check the
    "previous + the one before it" documents (e.g. T and NR when advancing to TR), not
    just rely on the server merging them at token time. This endpoint is the single
    source of truth the modal queries so the dialog's checked set matches exactly what
    `_build_mention_for_token` / `advance_workflow` will hand the worker.

    It mirrors that token-path computation 1:1 — same sequence, same effective head,
    same `get_predecessor_result_doc_ids(limit)` helper — so there is no client/server
    drift. ``doc_id`` is the document the modal advances FROM's spine ref (the locked R
    in the non-R case, the doc itself for an R). Returns ``[]`` when the document has no
    sequence or no prior step has produced a document yet.
    """
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth

    if limit < 1 or limit > 10:
        return _fail(400, "limit must be between 1 and 10")

    target_project = _doc_project(doc_id)
    if target_project is not None and not can_read_project(auth, target_project):
        return _fail(403, "You do not have permission to read this project")

    predecessor_doc_ids: list[str] = []
    seq = db_wfseq.get_sequence_by_doc_id(doc_id)
    if seq is not None:
        head = db_wfseq.get_effective_head(seq["id"])
        head_item_id = head.get("id") if head else None
        predecessor_doc_ids = db_wfseq.get_predecessor_result_doc_ids(
            seq["id"], head_item_id, limit=limit
        )

    predecessors: list[dict] = []
    for predecessor_id in predecessor_doc_ids:
        try:
            predecessor = db_docs.get_by_id(predecessor_id)
        except Exception:
            # Metadata is additive; an unavailable document store must not break the
            # long-standing predecessor_doc_ids contract used by token creation.
            continue
        if predecessor is None:
            continue
        item = {
            "doc_id": predecessor_id,
            "type_code": predecessor.get("type_code"),
            "title": predecessor.get("title"),
        }
        if predecessor.get("type_code") == "CH":
            try:
                state = conversation_turn_store.migration_state(predecessor_id)
                item["conversation"] = {
                    "migration_state": state,
                    "turn_count": conversation_turn_store.count_turns(predecessor_id),
                    "live_content": state == "migrated",
                }
            except Exception:
                pass
        predecessors.append(item)

    return JSONResponse(content={
        "ok": True,
        "doc_id": doc_id,
        "predecessor_doc_ids": predecessor_doc_ids,
        "predecessors": predecessors,
    })


# ── POST /projects/{project_id}/modules ────────────────────────────────

def _checked_work_base_ref(project_id: str, value: Optional[str]) -> Optional[JSONResponse]:
    """The refusal of ``value`` as a Group's work base; None when it may be stored (None = not set).

    The rule is the one of a new Flow's ``work_base_ref`` (``validate_group_work_base_ref``)."""
    if value is None:
        return None
    from flowgate.delivery.gate.merge import review as git_service
    try:
        git_service.validate_group_work_base_ref(project_id, value)
    except git_service.GitServiceError as exc:
        content = {"ok": False, "http_status": exc.status, "code": exc.code,
                   "error_message": exc.message, "help_url": help_url()}
        if exc.details:
            content["details"] = exc.details
        return JSONResponse(status_code=exc.status, content=content)
    return None


class _CreateModuleBody(BaseModel):
    name: str
    title: Optional[str] = None
    # Branch new Flows of the Group start from. Omitted or null = not set.
    work_base_ref: Optional[str] = None


@router.post("/projects/{project_id}/modules", status_code=201)
def create_module(request: Request, project_id: str, body: _CreateModuleBody):
    """Create module.

    Creates a module record directly under the project and registers it as a module node in the tree.
    Returns 409 if the same project_id + name combination already exists.
    """
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth

    name = (body.name or "").strip()
    if not name:
        return _fail(400, "name is required")

    try:
        validate_module_name(name)
    except ValueError as exc:
        return _fail(422, str(exc))

    store = get_store()

    project = store._fetch_one(
        sa.select(_p.project_id).where(_equals(_p.project_id, project_id))
    )
    if project is None:
        return _fail(404, f"Project {project_id} does not exist")

    existing = store._fetch_one(
        sa.select(_pm.module_id).where(_pm.project_id == project_id, _pm.name == name)
    )
    if existing:
        return _fail(409, f"Module '{name}' already exists")

    refused = _checked_work_base_ref(project_id, body.work_base_ref)
    if refused is not None:
        return refused

    title = (body.title or "").strip() or name
    now = now_iso()
    module_id = f"{project_id}:{name}"

    store._execute(sa.insert(tables.project_modules).values(
        module_id=module_id, project_id=project_id, name=name, title=title, created_at=now, updated_at=now,
        work_base_ref=body.work_base_ref,
    ))

    return JSONResponse(status_code=201, content={
        "ok": True,
        "module_id": module_id,
        "project_id": project_id,
        "name": name,
        "title": title,
        "work_base_ref": body.work_base_ref,
        "created_at": now,
    })


# ── PATCH /projects/{project_id}/modules/{module_name} ────────────────

class _PatchModuleBody(BaseModel):
    # Display name. Omitted (or unchanged) keeps the current title.
    title: Optional[str] = None
    # New exposed identifier. Omitted keeps it.
    name: Optional[str] = None
    # Omitted keeps the Group's work base, null clears it, a name stores it (``model_fields_set``).
    work_base_ref: Optional[str] = None


def _fail_code(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"ok": False, "http_status": status, "code": code,
                 "error_message": message, "help_url": help_url()},
    )


@router.patch("/projects/{project_id}/modules/{module_name}")
def patch_module(request: Request, project_id: str, module_name: str, body: _PatchModuleBody):
    """Update a module's display name (title), its identifier and/or its work base branch.

    The identifier is the module's key itself. Changing it renames the key everywhere
    (``services.module_rename.rename_module``): ``groups.module``, ``documents.module``, every
    group / document id, ``id_counter``, the storage directories, front matter and the group
    branches / worktrees. The old identifier is free afterwards. Refused while anything runs in the
    module's groups (409 ``module_rename_busy``) or when another group uses the identifier
    (409 ``module_identifier_taken``, ``details`` names that group).
    Title and identifier are independent: either, both or neither may change.
    ``work_base_ref`` is the branch new Flows of the Group start from: omitted keeps it, null clears it, a name
    is validated before anything is saved. Existing Flows keep their own work base.
    """
    from flowgate.workspace.project.repository import module_identifiers
    from flowgate.workspace.project.repository.module_rename import ModuleRenameRefused
    from flowgate.workspace.document.core import module_rename

    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth

    work_base_sent = "work_base_ref" in body.model_fields_set
    if body.title is None and body.name is None and not work_base_sent:
        return _fail_code(400, "module_patch_empty", "title, name or work_base_ref is required")
    title_in = None if body.title is None else body.title.strip()
    if title_in is not None and not title_in:
        return _fail_code(400, "module_title_required", "title is required")
    if title_in is not None and len(title_in) > 100:
        return _fail_code(422, "module_title_too_long", "title must be 100 characters or fewer")

    try:
        validate_module_name(module_name)
    except ValueError as exc:
        return _fail(422, str(exc))

    store = get_store()
    existing = store._fetch_one(
        sa.select(_pm.module_id, _pm.name, _pm.title, _pm.work_base_ref)
        .where(_pm.project_id == project_id, _pm.name == module_name)
    )
    if existing is None:
        # A module known only through groups.module (created before project_modules) can still be
        # edited: give it its project_modules row first.
        in_groups = store._fetch_one(
            sa.select(_g.group_id).where(_g.project_id == project_id, _g.module == module_name).limit(1)
        )
        if in_groups is None or module_name == "none":
            return _fail_code(404, "module_not_found", f"Module '{module_name}' not found")

    current_title = ((existing or {}).get("title") or "").strip() or module_name
    new_title = title_in if title_in is not None else current_title
    new_identifier = module_name if body.name is None else body.name.strip()
    title_changed = new_title != current_title
    identifier_changed = new_identifier != module_name

    if identifier_changed:
        try:
            module_identifiers.validate_identifier_format(new_identifier)
        except module_identifiers.ModuleIdentifierError as exc:
            return _fail_code(exc.status, exc.code, exc.message)
        refused = chat_edge_refusal(auth, needs_write=True)
        if refused is not None:
            return refused

    work_base_ref = body.work_base_ref if work_base_sent else (existing or {}).get("work_base_ref")
    changes: dict = {"title": new_title}
    if work_base_sent:
        refused = _checked_work_base_ref(project_id, work_base_ref)
        if refused is not None:
            return refused
        changes["work_base_ref"] = work_base_ref

    now = now_iso()
    module_id = (existing or {}).get("module_id") or f"{project_id}:{module_name}"
    if existing is None or title_changed or work_base_sent:
        with store.transaction():
            if existing is None:
                store._execute(sa.insert(tables.project_modules).values(
                    module_id=module_id, project_id=project_id, name=module_name,
                    created_at=now, updated_at=now, **changes,
                ))
            else:
                store._execute(
                    sa.update(tables.project_modules)
                    .where(_pm.project_id == project_id, _pm.name == module_name)
                    .values(updated_at=now, **changes)
                )

    renamed = None
    if identifier_changed:
        try:
            renamed = module_rename.rename_module(
                project_id, module_name, new_identifier, actor=_actor_id(auth),
            )
        except ModuleRenameRefused as exc:
            return JSONResponse(
                status_code=exc.status,
                content={"ok": False, "http_status": exc.status, "code": exc.code,
                         "error_message": exc.message, "details": exc.details,
                         "help_url": help_url(),
                         # The title and work base above are already saved; say so, so the client does not resend them.
                         "title_changed": title_changed, "title": new_title, "work_base_ref": work_base_ref},
            )
        module_id = f"{project_id}:{new_identifier}"
        ai_run_ports.chat_edge_source_changed(auth)

    return JSONResponse(content={
        "ok": True,
        "module_id": module_id,
        "project_id": project_id,
        "name": new_identifier,
        "previous_name": module_name,
        "title": new_title,
        "work_base_ref": work_base_ref,
        "title_changed": title_changed,
        "identifier_changed": identifier_changed,
        # Old id -> new id for every renamed group (the client follows open tabs, recents, the tree).
        "renamed_groups": (renamed or {}).get("groups", {}),
        "updated_at": now,
    })


def _actor_id(auth) -> Optional[str]:
    if isinstance(auth, dict):
        return auth.get("issued_to") or auth.get("user_id") or auth.get("sub")
    return auth.user_id if hasattr(auth, "user_id") else None


# ── POST /projects/{project_id}/modules/{module_name}/archive | /restore ─────────

def _module_archive_view(row: dict, project_id: str, module_name: str) -> dict:
    return {
        "ok": True,
        "module_id": row.get("module_id") or f"{project_id}:{module_name}",
        "project_id": project_id,
        "name": module_name,
        "title": (row.get("title") or "").strip() or module_name,
        "archived": row.get("archived_at") is not None,
        "archived_at": row.get("archived_at"),
        "archived_by": row.get("archived_by"),
    }


def _change_module_archive(request: Request, project_id: str, module_name: str, archived: bool):
    """Group archive / restore (``group_archive.change``): the Group's mark and, Flow by Flow, the Flow archive's
    source cleanup or restore. As the Flow archive / restore: a person only (a worker token answers 403
    ``token_kind_not_allowed``) with ``project.document.update`` on the project (403 ``project_access_denied``).
    Already archived / not archived answer 409 ``already_archived`` / ``not_archived``; a refusal because of the
    Group's Flows answers its code with ``details.flows``. The answer carries each Flow's ``outcome`` (``flows``).
    """
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    if not (isinstance(auth, dict) and auth.get("_is_user_jwt")):
        return _fail_code(403, "token_kind_not_allowed", "A worker token cannot archive or restore a module")

    try:
        validate_module_name(module_name)
    except ValueError as exc:
        return _fail(422, str(exc))
    if module_name == "none":
        # The "All" bucket of Flows without a Group is not a Group of its own (as in patch_module).
        return _fail_code(404, "module_not_found", f"Module '{module_name}' not found")

    from flowgate.flow.graph.canvas import group_archive
    try:
        done = group_archive.change(project_id, module_name, archived, _actor_id(auth))
    except group_archive.Refused as exc:
        return JSONResponse(
            status_code=exc.status,
            content={"ok": False, "http_status": exc.status, "code": exc.code, "error_message": exc.message,
                     "details": exc.details, "help_url": help_url()},
        )
    return JSONResponse(content={**_module_archive_view(done["row"] or {}, project_id, module_name),
                                 "flows": done["flows"]})


@router.post("/projects/{project_id}/modules/{module_name}/archive")
def archive_module(request: Request, project_id: str, module_name: str):
    """Archive the Group and each of its Flows (hidden from the default tree; ``include_archived=true`` shows it)."""
    return _change_module_archive(request, project_id, module_name, True)


@router.post("/projects/{project_id}/modules/{module_name}/restore")
def restore_module(request: Request, project_id: str, module_name: str):
    """Restore the Group and the Flows its archive archived; a Flow archived on its own before stays archived."""
    return _change_module_archive(request, project_id, module_name, False)


# ── DELETE /projects/{project_id}/modules/{module_name} ──────────────────

@router.delete("/projects/{project_id}/modules/{module_name}")
def delete_module(request: Request, project_id: str, module_name: str):
    """Delete an empty Group.

    "Empty" = no Flow of the Group (``groups`` row with ``deleted_at IS NULL``) at all, whatever its
    Flow archive or discard (DC) state: a discarded Flow is history too. Only the Group's
    ``project_modules`` row is removed; ``groups``, documents, runs and Git tables are never touched
    (deleting a ``groups`` row would cascade into the run history). The emptiness check and the
    delete are one conditional statement, so a Flow created in between keeps the Group.
    A Group with Flows answers 409 ``module_not_empty`` with ``flow_count``; an unknown Group (or
    the ``none`` "All" bucket) 404 ``module_not_found``. Same authentication as create / archive.
    """
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth

    try:
        validate_module_name(module_name)
    except ValueError as exc:
        return _fail(422, str(exc))
    if module_name == "none":
        return _fail_code(404, "module_not_found", f"Module '{module_name}' not found")

    store = get_store()
    flows_of_module = [_g.project_id == project_id, _g.module == module_name, _g.deleted_at.is_(None)]
    with store.transaction():
        row = store._fetch_one(
            sa.select(tables.project_modules).where(_pm.project_id == project_id, _pm.name == module_name)
        )
        deleted = 0
        if row is not None:
            deleted = store._execute_affected(
                sa.delete(tables.project_modules).where(
                    _pm.project_id == project_id, _pm.name == module_name,
                    sa.not_(sa.exists(sa.select(_g.group_id).where(*flows_of_module))),
                )
            )
        flow_count = 0
        if not deleted:
            counted = store._fetch_one(
                sa.select(sa.func.count().label("n")).select_from(tables.groups).where(*flows_of_module)
            ) or {}
            flow_count = int(counted.get("n") or 0)

    if not deleted:
        if flow_count > 0:
            return JSONResponse(status_code=409, content={
                "ok": False, "http_status": 409, "code": "module_not_empty", "flow_count": flow_count,
                "error_message": f"Module '{module_name}' still has {flow_count} Flow(s)",
                "help_url": help_url(),
            })
        return _fail_code(404, "module_not_found", f"Module '{module_name}' not found")

    actor = _actor_id(auth)
    try:
        from flowgate.flow.graph.canvas import canvas_events
        canvas_events.publish_module_deleted(project_id=project_id, module=module_name, actor_user_id=actor)
    except Exception:
        pass  # Best-effort refresh signal; the stored state is the source of truth.
    return JSONResponse(content={
        "ok": True,
        "deleted": True,
        "module_id": row.get("module_id") or f"{project_id}:{module_name}",
        "project_id": project_id,
        "name": module_name,
    })
