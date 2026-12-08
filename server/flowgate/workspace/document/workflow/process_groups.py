"""FlowGate — Group close, discard, create and update of the process flow service.

Split out of ``process.py``, which re-exports every name defined here.
"""
from __future__ import annotations

from datetime import datetime

from flowgate.infra import db
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.workspace.project.numbering import service as numbering_service
from flowgate.workspace.document.core.roots.live import is_live_root as _is_live_root
from flowgate.infra.git.credentials import GitServiceError
from flowgate.workspace.document.workflow.process_constants import WORKFLOW_ROOT_TYPES
from flowgate.workspace.document.workflow.process_helpers import (
    _build_group_action_note, _can_close_group, _normalize_group_reason_option,
)


def close_group(group_id: str, reason_option: str = "", reason_detail: str = "") -> dict:
    """Close the group."""
    group = db.get_group(group_id)
    if group is None:
        return {"status": "error", "message": f"Group not found: {group_id}"}
    current_status = (group.get("status") or "").upper()
    if current_status == "CLOSED":
        return {"status": "error", "message": f"Group is already closed: {group_id}"}
    if current_status == "DISCARDED":
        return {"status": "error", "message": f"Disposed groups cannot be closed: {group_id}"}

    return _apply_group_terminal_action(
        group_id=group_id,
        target_status="CLOSED",
        event_type="group_closed",
        action_label="Group Closed",
        success_message="The group has been closed.",
        reason_option=reason_option,
        reason_detail=reason_detail,
    )


# Group discard is modelled exactly like the final-approval AC document (the earlier implementation.0008
# review #3): a file-less "virtual" documents row records the action. Critically, the
# group's status column is NOT flipped — the previous code wrote "DISCARDED", which is
# not in the groups.status CHECK constraint (OPEN/CLOSED/CANCELLED) and raised
# sqlite3.IntegrityError on first real use (review #1). AC works the same way: it never
# writes a bespoke group status, it creates a file-less doc and derives state from it.
#
# Type code is "DC" (=Discard), per the earlier implementation.0008 review r2 #1: the reviewer directed
# that discard use the code "DC" rather than the invented "GD". This is safe in the
# live registry — "DC" is NOT a seeded/registered document type there (GET
# /help/doc_type lists no DC), so the action-series Discard label below is the only DC
# the live system knows. The dormant design-completion ("Design Completed") DC paths in
# process_service fire only for last-doc/stage computation; the discard DC doc is added
# to GROUP_HISTORY_EXCLUDED_TYPES (like AC) so it is never the last doc and those paths
# never mislabel a discarded group.
_GROUP_DISCARD_TYPE = "DC"  # action-series code for Discard (review r2 #1)


def _ensure_group_discard_type() -> None:
    """Idempotently register the file-less group-discard action doc type (DC=Discard).

    Symmetric to the seeded AC (Approve)/RJ (Reject) action types. Registered lazily so DBs
    that predate this feature get the label without depending on a migration run.
    Any failure is non-fatal — get_type_name falls back to the bare code, so the
    discard itself never breaks because of a label.
    """
    try:
        from flowgate.workspace.document.repository import templates as _tpl
        if _tpl.get_document_type_by_code(_GROUP_DISCARD_TYPE, "action", None):
            return
        row = _tpl.create_document_type({
            "type_code": _GROUP_DISCARD_TYPE,
            "series": "action",
            "color": "#dc2626",
            "is_system": 1,
            "is_active": 1,
            "sort_order": 30,
            "type_name": "폐기",
            "locale": "ko",
        })
        if row:
            from flowgate.infra.db.connection import get_store as _get_store
            store = _get_store()
            for loc, name in (("en", "Discard"), ("ja", "廃棄")):
                try:
                    store._execute(
                        "INSERT INTO document_type_names"
                        " (document_type_id, locale, type_name) VALUES (?, ?, ?)"
                        " ON CONFLICT(document_type_id, locale) DO UPDATE SET"
                        " type_name = excluded.type_name",
                        [row["id"], loc, name],
                    )
                except Exception:
                    pass
        from flowgate.workspace.document.repository.document_type_labels import invalidate_type_label_cache
        invalidate_type_label_cache()
    except Exception:
        pass


def is_group_disposed(group_id: str | None) -> bool:
    """True when the group has been disposed (a terminal DC discard document exists).

    Single source of truth for the "disposed group" signal — the same file-less DC
    document that the dashboard exclusion (dashboard_service) and the document-detail
    ``group_disposed`` flag (documents.py) key off. Server-side action endpoints call
    this to REJECT any forward workflow action on a document whose group was discarded
    : hiding the action bar on the client is UX only and depends on
    SSE arriving, so a stale or un-refreshed client could still fire approve/reject/
    advance — this guard makes a disposed group's documents inert at the source.
    """
    if not group_id:
        return False
    try:
        return any(
            d.get("type_code") == _GROUP_DISCARD_TYPE
            for d in db.get_documents_by_group_id(group_id)
        )
    except Exception:
        # Fail open: a lookup failure must not block legitimate work on live groups.
        return False


def dispose_group(group_id: str, reason_option: str = "", reason_detail: str = "") -> dict:
    """Discard a group by creating a file-less discard document (AC-style).

    Mirrors the final-approval AC flow: a documents row with file_path=None records the
    discard as a first-class workflow artifact (header / tab / history), and NO
    out-of-constraint group status is written. The reason is required by the UI and is
    stored on the group_disposed event. Idempotent: one un-reverted discard per group.
    """
    group = db.get_group(group_id)
    if group is None:
        return {"status": "error", "message": f"Group not found: {group_id}"}

    project = group.get("project_id") or ""
    module = group.get("module") or "none"

    group_docs = db.get_documents_by_group_id(group_id)
    if any(d.get("type_code") == _GROUP_DISCARD_TYPE for d in group_docs):
        return {"status": "error", "message": f"Group is already disposed: {group_id}"}

    _ensure_group_discard_type()

    # Anchor the discard to the group's workflow root (like AC's target_id), when present.
    # the first live root (a succeeded root is history); none -> as before.
    root_doc = next((d for d in group_docs if _is_live_root(d)), None) or next(
        (d for d in group_docs if d.get("type_code") in WORKFLOW_ROOT_TYPES),
        None,
    )

    doc_code = numbering_service.reserve_document(group_id, _GROUP_DISCARD_TYPE, module=module)
    doc_id = f"{group_id}.{doc_code}"

    reason_value, reason_label = _normalize_group_reason_option(reason_option)
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    note = _build_group_action_note(
        action_label="Group Disposed",
        at=now,
        reason_value=reason_value,
        reason_label=reason_label,
        reason_detail=(reason_detail or "").strip(),
        warning="",
    )

    # (atomicity): previously insert_document committed on its own and the
    # group_disposed event was written afterward. When the event failed (the FK bug
    # below) the DC placeholder document was already committed, and the §2080 idempotency guard then
    # refused to retry — leaving a half-disposed "zombie" group. Wrap the document
    # creation, review-status reset, and the event in ONE transaction (re-entrant: the
    # inner insert_document/insert_group_event reuse this txn) so a failure rolls back
    # the DC document and the discard can be retried cleanly.
    from flowgate.infra.db.connection import get_store as _get_store
    with _get_store().transaction() as _s:
        db.insert_document(
            doc_id=doc_id,
            doc_type=_GROUP_DISCARD_TYPE,
            project=project,
            module=module,
            title="Group Discard",
            group_id=group_id,
            target_id=(root_doc or {}).get("doc_id"),
            status="closed",      # terminal: the discard action is complete (no review step)
            direction="outbox",
            file_path=None,       # file-less by design (placeholder document)
        )
        # The discard record is a terminal action, never a review target: clear any
        # review-status default so the header/info panel cannot render "awaiting review"
        # (review r2 #3) and the review action bar stays empty (review r2 #4).
        try:
            _s._execute(
                "UPDATE documents SET doc_review_status=NULL, review_required=0 WHERE doc_id=?",
                [doc_id],
            )
        except Exception:
            pass
        # fix: the group-level event belongs in group_events (FK → groups), NOT the
        # document-scoped events table (events.doc_id FK → documents). Writing it with
        # doc_id=group_id raised FOREIGN KEY constraint failed → 500. See migration 048.
        db.insert_group_event(group_id, "group_disposed", reason=reason_value, note=note)

    return {
        "status": "success",
        "group_id": group_id,
        # project is returned so the dispose route can scope its SSE refresh broadcast
        # to the disposed group's project (.0003 — SSE-driven action-bar refresh).
        "project": project,
        "doc_id": doc_id,
        "discarded_at": now,
        "message": "The group has been disposed.",
    }


def create_group(
    project_id: str,
    title: str,
    module: str = "none",
    parent_id: str | None = None,
    priority: str | None = None,
    work_base_ref: str | None = None,
) -> dict:
    """Create a group and return {group_id, created_at}."""
    project_id = (project_id or "").strip()
    title = (title or "").strip()
    module = (module or "none").strip() or "none"

    if not project_id:
        return {"status": "error", "message": "project_id is required."}
    if not title:
        return {"status": "error", "message": "title is required."}

    if parent_id:
        parent = db.get_group(parent_id)
        if parent is None:
            return {"status": "error", "message": f"Parent group not found: {parent_id}"}

    stored_work_base_ref = None
    if work_base_ref is not None:
        try:
            from flowgate.delivery.gate.merge import review as git_service
            stored_work_base_ref = git_service.validate_group_work_base_ref(
                project_id, work_base_ref
            )
        except GitServiceError as exc:
            return {
                "status": "error",
                "http_status": exc.status,
                "code": exc.code,
                "message": exc.message,
                "details": exc.details,
            }

    if stored_work_base_ref is None:
        # pin the creation-time project base (Git projects only).
        from flowgate.delivery.gate.merge import review as git_service
        try:
            stored_work_base_ref = git_service.default_work_base_ref_for_new_group(project_id)
        except GitServiceError as exc:
            return {
                "status": "error",
                "http_status": exc.status,
                "code": exc.code,
                "message": exc.message,
                "details": exc.details,
            }

    group_code = numbering_service.reserve_group(project_id, module)
    group_id = f"{project_id}.{module}.{group_code}"
    now = db.now_iso()
    group = db_groups.create({
        "group_id": group_id,
        "project_id": project_id,
        "module": module,
        "parent_id": parent_id,
        "title": title,
        "priority": priority,
        "status": "draft",
        "created_at": now,
        "updated_at": now,
        "work_base_ref": stored_work_base_ref,
    })
    from flowgate.delivery.gate.merge import review as git_service
    return {
        "status": "success",
        "group_id": group["group_id"],
        "created_at": group["created_at"],
        "work_base_ref": group.get("work_base_ref"),
        "effective_work_base_ref": git_service.resolve_group_work_base_ref(
            project_id, group["group_id"], group=group
        ),
    }


def update_group(
    group_id: str,
    title: str | None = None,
    priority: str | None = None,
    module: str | None = None,
    graph_execution_limit: int | None = None,
) -> dict:
    """Update group information (title/priority/module) and return {group_id, updated_at}."""
    group = db.get_group(group_id)
    if group is None:
        return {"status": "error", "message": f"Group not found: {group_id}"}

    updates: dict = {}
    if graph_execution_limit is not None:
        if type(graph_execution_limit) is not int or graph_execution_limit < 1:
            return {"status": "error", "message": "graph_execution_limit must be a positive integer."}
        updates["graph_execution_limit"] = graph_execution_limit
    if title is not None:
        title = title.strip()
        if not title:
            return {"status": "error", "message": "title cannot be blank."}
        updates["title"] = title
    if priority is not None:
        updates["priority"] = priority
    if module is not None:
        updates["module"] = module

    if not updates:
        return {
            "status": "success",
            "group_id": group_id,
            "updated_at": group.get("updated_at", ""),
            "graph_execution_limit": group.get("graph_execution_limit", 4),
        }

    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
    from flowgate.flow.graph.engine.graph_service import require_writable

    def write():
        require_writable(group_id)
        if "title" in updates:
            from flowgate.flow.graph.canvas.first_names_store import mark_flow_manual
            mark_flow_manual(group_id)
        return db_groups.update(group_id, updates)

    updated = with_flow_guard(group_id, write)
    return {
        "status": "success",
        "group_id": group_id,
        "updated_at": updated["updated_at"],
        "graph_execution_limit": updated.get("graph_execution_limit", 4),
    }


def _apply_group_terminal_action(
    *,
    group_id: str,
    target_status: str,
    event_type: str,
    action_label: str,
    success_message: str,
    reason_option: str,
    reason_detail: str,
) -> dict:
    """Handle group close/discard actions in a shared path."""
    docs = db.get_documents_by_group_id(group_id)
    can_close, close_reason = _can_close_group(group_id, docs)
    warning = ""
    if not can_close and close_reason:
        warning = f"Pending items note: {close_reason}"

    ok, msg = db.update_group_status(group_id, target_status)
    if not ok:
        return {"status": "error", "message": msg}

    reason_value, reason_label = _normalize_group_reason_option(reason_option)
    detail_text = (reason_detail or "").strip()
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    note = _build_group_action_note(
        action_label=action_label,
        at=now,
        reason_value=reason_value,
        reason_label=reason_label,
        reason_detail=detail_text,
        warning=warning,
    )
    # fix: group_closed is a group-level event → group_events (FK → groups). The
    # close path has no carrier document to anchor to, which is exactly why anchoring
    # group events to documents was never viable; the dedicated channel resolves close
    # and dispose consistently. See the review / migration 048.
    db.insert_group_event(
        group_id,
        event_type,
        reason=reason_value,
        note=note,
    )

    return {
        "status": "success",
        "group_id": group_id,
        "group_status": target_status,
        "closed_at": now,
        "message": success_message,
        "warning": warning,
    }


# ── Module list queries ───────────────────────────────────────────────────────

def get_modules_for_project(project: str) -> list[str]:
    """Return the list of modules belonging to the project."""
    allowed = db.get_allowed_projects()
    modules: list[str] = []
    for row in allowed:
        if row.get("project") == project:
            m = (row.get("module") or "").strip()
            if m:
                modules.append(m)
    return sorted(set(modules))


def get_projects_with_modules() -> list[dict]:
    """Build the module list and creation-time Git context by project."""
    from flowgate.delivery.gate.repository import git_integration as db_git

    allowed = db.get_allowed_projects()
    project_map: dict[str, list[str]] = {}
    for row in allowed:
        p = row.get("project", "")
        m = (row.get("module") or "").strip()
        if p:
            project_map.setdefault(p, [])
            if m:
                project_map[p].append(m)

    projects = []
    for project_id, modules in sorted(project_map.items()):
        config = db_git.get_config(project_id)
        git_enabled = bool(config and config.get("enabled"))
        projects.append({
            "project": project_id,
            "modules": sorted(set(modules)),
            "git_enabled": git_enabled,
            "base_branch": (
                (config.get("base_branch") or "main") if git_enabled and config else None
            ),
        })
    return projects
