"""FlowGate DB package.

Expose FlowGateStore/get_store/now_iso from connection.py.

Compatibility facade that re-exports path constants and CRUD functions so
process_service.py and existing tests continue to work. All data access is
delegated to get_store()-based db submodules. Legacy store.py and db.py were
removed by migration on 2026-06-09.
"""
from __future__ import annotations

import os
from pathlib import Path

import sqlite3

from flowgate.workspace.project.repository import projects as _db_projects
from flowgate.flow.workflow.repository import events as _db_events
from flowgate.workspace.project.repository import group_events as _db_group_events
from flowgate.workspace.document.repository import documents as _db_documents
from flowgate.workspace.project.repository import groups as _db_groups
from flowgate.infra.db.connection import FlowGateStore, get_store, now_iso  # noqa: F401
from flowgate.infra.storage.paths import get_storage_root


# ── Path calculation ──────────────────────────────────────────────────────────
# db/__init__.py is at server/flowgate/infra/db/__init__.py
# 4 levels up → server/
_SERVER_DIR = str(Path(__file__).resolve().parent.parent.parent.parent)
_BASE_DIR = str(Path(__file__).resolve().parent.parent.parent.parent.parent)  # repo root

STORAGE_DIR: str = os.path.normpath(str(get_storage_root()))
DB_PATH: str = os.path.normpath(os.path.join(_SERVER_DIR, "flowgate.db"))
DESIGN_REOPEN_DIR: str = os.environ.get("FLOWGATE_DESIGN_REOPEN_DIR") or os.path.join(
    _BASE_DIR, "_documents", "FlowGate", "10_requirements"
)

# ── Non-path constants ────────────────────────────────────────────────────────
VALID_STATUS_TRANSITIONS = {
    "open": {"closed", "rejected"},
    "accepted": {"closed", "cancelled"},
}
VALID_GROUP_STATUSES = {"OPEN", "CLOSED", "DISCARDED"}
# : Q/A/V removed (doc types retired). Past Q/A/V docs remain viewable via
# direct document/group lookup; they are no longer routed through inbox/outbox classifiers.
OUTBOX_TYPES = {"R", "B", "AC", "RJ"}
INBOX_PROCESS_TYPES = {"AR", "DS", "D", "DB", "P", "L", "DC", "N", "NR", "T", "TR", "TV", "TVR", "VR", "M", "CH"}


# ── Storage path helpers ──────────────────────────────────────────────────────

def storage_dir(project_id: str | None = None) -> str:
    return os.path.normpath(str(get_storage_root(project_id)))


# ── Connection ────────────────────────────────────────────────────────────────

def get_connection():
    """Return the main DB connection (raw sqlite3 on DB_PATH)."""
    conn = sqlite3.connect(os.path.normpath(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


# ── Numbering ─────────────────────────────────────────────────────────────────

def get_next_doc_id(project: str, module: str, doc_type: str) -> str:
    return _db_documents.get_next_doc_id(project, module, doc_type)


def issue_group_id(project: str, module: str) -> str:
    return _db_groups.issue_group_id(project, module)


# ── Allowed Projects ─────────────────────────────────────────────────────

def add_allowed_project(project: str, module: str = "") -> None:
    _db_projects.add_allowed_project(project, module)


def remove_allowed_project(project: str, module: str = "") -> None:
    _db_projects.remove_allowed_project(project, module)


def get_allowed_projects() -> list:
    return _db_projects.get_allowed_projects()


def get_allowed_project_names() -> set:
    return _db_projects.get_allowed_project_names()


def get_project_modules(project_id: str) -> list:
    return _db_projects.get_project_modules(project_id)


# ── Document CRUD ────────────────────────────────────────────────────────

def insert_document(doc_id, doc_type, project, module, title, **kw):
    return _db_documents.insert_document(doc_id, doc_type, project, module, title, **kw)


def insert_event(doc_id, event_type, **kw):
    return _db_events.insert_event(doc_id, event_type, **kw)


def get_created_memo_file(doc_id):
    return _db_events.get_created_memo_file(doc_id)


def get_created_memo_files_map_by_project(project_id):
    return _db_events.get_created_memo_files_map_by_project(project_id)

def get_created_memo_files_map_by_doc_ids(doc_ids):
    return _db_events.get_created_memo_files_map_by_doc_ids(doc_ids)


def get_recent_events_by_doc_id(doc_id, limit: int = 5):
    return _db_events.get_recent_events_by_doc_id(doc_id, limit)


def get_recent_events(limit: int = 5):
    return _db_events.get_recent_events(limit)


def get_latest_events_map(doc_ids):
    return _db_events.get_latest_events_map(doc_ids)


def get_conflict_events(limit: int = 50):
    return _db_events.get_conflict_events(limit)


def is_file_processed(memo_file):
    return _db_events.is_file_processed(memo_file)


def is_hash_processed(file_hash):
    return _db_events.is_hash_processed(file_hash)


def get_document_by_pk(pk: int):
    return _db_documents.get_document_by_pk(pk)


def get_documents_by_group_id(group_id, exclude_types=None, exclude_statuses=None):
    return _db_documents.get_documents_by_group_id(group_id, exclude_types, exclude_statuses)


def get_document_by_id(doc_id):
    return _db_documents.get_document_by_id(doc_id)


def get_documents_by_target_id(target_id, types=None, statuses=None):
    return _db_documents.get_documents_by_target_id(target_id, types, statuses)


def get_documents_by_ids(doc_ids):
    """Return a doc_id -> document map for the given ids (batched)."""
    return _db_documents.get_documents_by_ids(doc_ids)


def get_all_documents():
    return _db_documents.get_all_documents()


def get_documents_filtered(
    project=None, doc_type=None, status=None,
    owner=None, priority=None, query=None,
):
    return _db_documents.get_documents_filtered(project, doc_type, status, owner, priority, query)


def get_documents_by_status(status):
    return _db_documents.get_documents_by_status(status)


def get_documents_by_status_and_types(status, types):
    return _db_documents.get_documents_by_status_and_types(status, types)


def get_documents_grouped_by_status():
    return _db_documents.get_documents_grouped_by_status()


def get_open_documents():
    return _db_documents.get_open_documents()


def get_pending_nr_tr_documents():
    return _db_documents.get_pending_nr_tr_documents()


def get_recently_closed_or_rejected_documents(limit: int = 10):
    return _db_documents.get_recently_closed_or_rejected_documents(limit)


def get_rejected_documents_with_reasons():
    return _db_documents.get_rejected_documents_with_reasons()


def get_next_outbox_seq(group_id, doc_type):
    return _db_documents.get_next_outbox_seq(group_id, doc_type)


def set_triggered_by(doc_id, triggered_by):
    return _db_documents.set_triggered_by(doc_id, triggered_by)


def get_latest_t_number_in_group(group_id):
    return _db_documents.get_latest_t_number_in_group(group_id)


def get_followup_type_map(types):
    """Map target_id -> set of follow-up type_codes, for the given types."""
    return _db_documents.get_followup_type_map(types)

def update_document_status(doc_id: str, new_status: str) -> tuple[bool, str]:
    """Change the document status. Returns (success, message)."""
    if new_status not in ("closed", "rejected", "cancelled"):
        return False, f"Invalid status: {new_status}"
    doc = _db_documents.get_document_by_id(doc_id)
    if doc is None:
        return False, f"Document not found: {doc_id}"
    current = doc["status"]
    allowed = VALID_STATUS_TRANSITIONS.get(current)
    if allowed is None or new_status not in allowed:
        return False, f"Transition from '{current}' to '{new_status}' not allowed"
    _db_documents.update_document_status(doc_id, new_status)
    return True, f"{doc_id}: {current} → {new_status}"


def update_document_metadata(
    doc_id: str,
    owner,
    priority,
    due_date,
) -> tuple[bool, str]:
    """Update document operational metadata (owner/priority/due_date)."""
    doc = _db_documents.get_document_by_id(doc_id)
    if doc is None:
        return False, f"Document not found: {doc_id}"
    _db_documents.update_document_metadata(doc_id, owner, priority, due_date)
    return True, f"{doc_id}: metadata updated"


# ── Event lookup ──────────────────────────────────────────────────────────────

def get_events_by_doc_id(doc_id):
    return _db_events.get_events_by_doc_id(doc_id)


# ── Group-level event lookup (group_events table, migration 048) ───────────────

def insert_group_event(group_id, event_type, reason=None, note=None):
    return _db_group_events.insert_group_event(group_id, event_type, reason=reason, note=note)


# ── Project Settings ─────────────────────────────────────────────────────

def upsert_project_settings(project, docs_root, project_root) -> None:
    _db_projects.upsert_project_settings(project, docs_root, project_root)


def remove_project_settings(project) -> None:
    _db_projects.remove_project_settings(project)


# ── Groups CRUD ───────────────────────────────────────────────────────────────

def insert_group(
    group_id, project, module, title, priority=None, work_base_ref=None,
) -> None:
    _db_groups.insert_group(
        group_id, project, module, title, priority, work_base_ref,
    )


def get_group(group_id):
    return _db_groups.get_group(group_id)


def get_groups_by_projects(project_ids):
    return _db_groups.get_groups_by_projects(project_ids)


def update_group_status(group_id: str, new_status: str) -> tuple[bool, str]:
    """Change the group status."""
    target_status = (new_status or "").strip().upper()
    if target_status not in VALID_GROUP_STATUSES:
        return False, f"Invalid group status: {new_status}"
    group = _db_groups.get_group(group_id)
    if group is None:
        return False, f"Group not found: {group_id}"
    current_status = (group["status"] or "OPEN").upper()
    if current_status == target_status:
        return False, f"Already in {target_status} status: {group_id}"
    if current_status in {"CLOSED", "DISCARDED"}:
        return False, f"Terminal-state groups cannot be modified further: {group_id} ({current_status})"
    _db_groups.update_group_status(group_id, target_status)
    return True, f"{group_id}: {current_status} → {target_status}"


def close_group(group_id):
    return update_group_status(group_id, "CLOSED")


# ── Document tree lookup ───────────────────────────────────────────────────────

def get_docs_for_tree_by_group(group_id: str) -> list:
    """List documents by group_id (for get_group_tree only)."""
    return _db_documents.get_docs_for_tree_by_group(group_id)


def get_docs_for_tree_by_project(project_id: str) -> list:
    """List every document of a project in one query (for get_group_tree only)."""
    return _db_documents.get_docs_for_tree_by_project(project_id)

def get_docs_for_hidden_tree(project_id: str, visible_group_ids: set[str]) -> list:
    return _db_documents.get_docs_for_hidden_tree(project_id, visible_group_ids)

def get_terminal_group_ids(project_id: str) -> set[str]:
    return _db_documents.get_terminal_group_ids(project_id)

def get_tree_summary_rows(project_id: str) -> list:
    return _db_documents.get_tree_summary_rows(project_id)


# ── Sealed fallback ────────────────────────────────────────────────────────────
# With store.py retired, delegation to legacy _store is no longer allowed.
# Access to attributes absent from explicit wrappers/db submodules now raises
# AttributeError immediately; the old __getattr__ -> _store backdoor is gone.

def __getattr__(name: str):
    raise AttributeError(f"module 'flow_gate.db' has no attribute {name!r}")


__all__ = [
    "FlowGateStore", "get_store", "now_iso",
    # Path constants
    "STORAGE_DIR", "DB_PATH", "DESIGN_REOPEN_DIR",
    # Non-path constants
    "VALID_STATUS_TRANSITIONS", "VALID_GROUP_STATUSES",
    "OUTBOX_TYPES", "INBOX_PROCESS_TYPES",
    # Storage path helpers
    "storage_dir",
    # Functions
    "get_connection",
    "add_allowed_project", "remove_allowed_project",
    "insert_document", "insert_event", "insert_group",
    "get_document_by_pk",
    "get_documents_by_group_id", "get_next_doc_id",
    "issue_group_id", "upsert_project_settings",
    "remove_project_settings", "get_created_memo_file",
    "get_created_memo_files_map_by_project", "get_created_memo_files_map_by_doc_ids",
    "get_allowed_projects", "get_allowed_project_names",
    "get_document_by_id",
    "get_documents_by_target_id", "get_documents_by_ids",
    "get_followup_type_map",
    "get_events_by_doc_id",
    "update_document_status", "update_document_metadata",
    "get_all_documents", "get_documents_filtered",
    "get_documents_by_status", "get_group",
    "update_group_status", "close_group",
    "get_docs_for_tree_by_group", "get_docs_for_tree_by_project",
    "get_docs_for_hidden_tree", "get_terminal_group_ids", "get_tree_summary_rows",
]
