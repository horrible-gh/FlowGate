"""Document CRUD."""
from __future__ import annotations
import importlib
import os
from typing import Optional, Any
from flowgate.infra.db.connection import get_store, now_iso


def get_by_id(doc_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        "SELECT * FROM documents WHERE doc_id = ?", [doc_id]
    )


def get_by_rowid(row_id: int) -> Optional[dict]:
    return get_store()._fetch_one(
        "SELECT * FROM documents WHERE id = ?", [row_id]
    )


def list_documents(
    project_id: str,
    module: str | None = None,
    group_id: str | None = None,
    type_code: str | None = None,
    status: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict]:
    store = get_store()
    sql = "SELECT * FROM documents WHERE project_id = ?"
    params: list = [project_id]
    if module is not None:
        sql += " AND module = ?"
        params.append(module)
    if group_id is not None:
        sql += " AND group_id = ?"
        params.append(group_id)
    if type_code is not None:
        sql += " AND type_code = ?"
        params.append(type_code)
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY updated_at DESC LIMIT ? OFFSET ?"
    params += [limit, offset]
    return store._fetch_all(sql, params)


def list_live_roots(project_id: str, group_id: str, type_code: str, limit: int = 1) -> list[dict]:
    """Rows of ``type_code`` (R/B) in a group that are live roots: not cancelled, not superseded.

    2.10 P4: the narrow fallback of the parent-root lookup, the same order as ``list_documents``.
    """
    return get_store()._fetch_all(
        "SELECT * FROM documents WHERE project_id = ? AND group_id = ? "
        "AND (superseded_by IS NULL OR superseded_by = '') AND (status IS NULL OR status <> 'cancelled') "
        "AND type_code = ? ORDER BY updated_at DESC LIMIT ?",
        [project_id, group_id, type_code, limit],
    )


def find_by_content_fingerprint(
    content_sha256: str,
    exclude_group_id: Optional[str] = None,
    key: str = "content_sha256",
) -> Optional[dict]:
    """Return one document whose body fingerprint matches, optionally excluding a group.

    Backs the inbox duplicate-body guard: a substantial body
    byte-identical to an existing document in a *different* group is the
    submission-layer contamination signature (correct title, stale/reused body).

    ``key`` selects which fingerprint to match: the default ``content_sha256``
    (byte-exact) or ``content_sha256_norm`` (whitespace-normalized near-duplicate,
    c). Both live inside the meta JSON rather than a dedicated column,
    so this matches a stable substring with LIKE — no schema migration and
    dialect-portable (the same literal lands in sqlite/mysql/postgres). Returns the
    earliest-created match so the guard's error names the original.
    """
    if not content_sha256:
        return None
    needle = f'"{key}": "{content_sha256}"'
    sql = "SELECT * FROM documents WHERE meta LIKE ?"
    params: list = [f"%{needle}%"]
    if exclude_group_id is not None:
        sql += " AND group_id != ?"
        params.append(exclude_group_id)
    sql += " ORDER BY created_at ASC LIMIT 1"
    return get_store()._fetch_one(sql, params)


def create(data: dict[str, Any]) -> dict:
    from flowgate.flow.graph.ports import card_document_ports
    return card_document_ports.write_gate("create", data, lambda: _insert_document(data))


def _insert_document(data):
    store = get_store()
    now = now_iso()
    cols = [
        "doc_id", "project_id", "branch", "module", "group_id", "sub_group_id",
        "type_code", "seq", "title", "file_path", "filename", "status", "owner_id",
        "priority", "due_date", "direction", "review_required",
        "tv_type", "pass_criteria", "worker_tier",
        "target_id", "triggered_by", "superseded_by",
        "previous_tv", "previous_t", "previous_ds",
        "created_at", "meta", "updated_at", "commit_message",
        "origin_provider_name", "origin_ai_run_id",
    ]
    fp = data.get("file_path")
    derived_filename = data.get("filename") or (os.path.basename(fp) if fp else None)
    vals = [
        data["doc_id"], data["project_id"], data.get("branch", "main"), data.get("module", "none"),
        data.get("group_id"), data.get("sub_group_id"),
        data["type_code"], data["seq"], data["title"],
        fp, derived_filename, data.get("status", "draft"), data.get("owner_id"),
        data.get("priority"), data.get("due_date"), data.get("direction"),
        data.get("review_required", 0),
        data.get("tv_type"), data.get("pass_criteria", "all"), data.get("worker_tier"),
        data.get("target_id"), data.get("triggered_by"), data.get("superseded_by"),
        data.get("previous_tv"), data.get("previous_t"), data.get("previous_ds"),
        data.get("created_at", now), data.get("meta"), data.get("updated_at", now),
        data.get("commit_message"),
        data.get("origin_provider_name"), data.get("origin_ai_run_id"),
    ]
    placeholders = ", ".join(["?"] * len(cols))
    store._execute(
        f"INSERT INTO documents ({', '.join(cols)}) VALUES ({placeholders})", vals
    )
    return get_by_id(data["doc_id"])  # type: ignore[return-value]


def update(doc_id: str, updates: dict[str, Any]) -> Optional[dict]:
    if {"file_path", "filename", "revision_no", "project_id", "branch"}.intersection(updates):
        from flowgate.flow.graph.ports import card_document_ports
        return card_document_ports.write_gate("row", doc_id, updates, lambda: _update_document(doc_id, updates))
    return _update_document(doc_id, updates)


def _update_document(doc_id, updates):
    store = get_store()
    updates = {k: v for k, v in updates.items() if k not in ("doc_id", "id", "created_at")}
    # auto-derive filename from file_path if file_path is updated and filename not explicitly set
    if "file_path" in updates and "filename" not in updates:
        fp = updates["file_path"]
        updates["filename"] = os.path.basename(fp) if fp else None
    updates["updated_at"] = now_iso()
    set_clause = ", ".join(f"{k} = ?" for k in updates)
    store._execute(
        f"UPDATE documents SET {set_clause} WHERE doc_id = ?",
        [*updates.values(), doc_id],
    )
    return get_by_id(doc_id)


def update_review_status_cas(
    doc_id: str,
    expected_status: str,
    next_status: str,
) -> Optional[dict]:
    """Conditionally update a review status and report an exact CAS outcome.

    Unlike the legacy generic ``update_cas`` helper, this boundary uses the
    driver's affected-row count.  Final approval depends on distinguishing a
    committed transition from a concurrent no-op inside one transaction.
    """
    store = get_store()
    affected = store._execute_affected(
        "UPDATE documents SET doc_review_status = ?, updated_at = ? "
        "WHERE doc_id = ? AND doc_review_status = ?",
        [next_status, now_iso(), doc_id, expected_status],
    )
    return get_by_id(doc_id) if affected == 1 else None

def update_review_cas(doc_id: str, expected_revision: int,
                      expected_review_status: str, updates: dict[str, Any]) -> bool:
    """Atomically approve one unchanged document revision and review round."""
    allowed = {"doc_review_status", "updated_at", "meta"}
    if not updates or set(updates) - allowed:
        raise ValueError("Invalid review CAS update")
    fields = dict(updates)
    fields.setdefault("updated_at", now_iso())
    clause = ", ".join(f"{key} = ?" for key in fields)
    return get_store()._execute_affected(
        f"UPDATE documents SET {clause} WHERE doc_id = ? "
        "AND revision_no = ? AND doc_review_status = ?",
        [*fields.values(), doc_id, expected_revision, expected_review_status],
    ) == 1


def update_meta_cas(doc_id: str, expected_meta: str, meta: str) -> bool:
    """Replace ``meta`` only while it still is ``expected_meta`` (exact affected-row CAS)."""
    return get_store()._execute_affected(
        "UPDATE documents SET meta = ? WHERE doc_id = ? AND meta = ?",
        [meta, doc_id, expected_meta],
    ) == 1


def delete(doc_id: str) -> None:
    store = get_store()
    doc = get_by_id(doc_id)
    # Wrap in a transaction so the SQLite backend has FK enforcement ON for the
    # DELETE (connection.transaction() enables `PRAGMA foreign_keys = ON`). Outside a
    # transaction the live sqlite backend leaves FKs OFF, so declared ON DELETE
    # SET NULL / CASCADE actions would not fire and could orphan dependent rows
    # (rec #3). transaction is reentrant, so callers that already
    # opened a transaction (e.g. document_service.delete_document) pass straight
    # through without nesting.
    with store.transaction():
        if doc is not None:
            # Preserve workflow history while releasing the FK to documents.id. This
            # mirrors document_service.delete_document and protects internal cleanup
            # paths that intentionally call the low-level delete helper.
            try:
                store._execute(
                    "UPDATE workflow_events SET document_id = NULL WHERE document_id = ?",
                    [doc["id"]],
                )
            except Exception:
                pass
        store._execute("DELETE FROM documents WHERE doc_id = ?", [doc_id])


def fetch_recent_group_docs(
    group_id: str,
    before_seq: int,
    limit: int = 5,
) -> list[dict]:
    """Retrieve up to limit records in the group with seq less than or equal to the reference value (seq DESC).

    Returned items: {"doc_id": <canonical>, "doc_type": str, "seq": int, "title": str, "status": str}
    """
    if not group_id or not before_seq:
        return []
    rows = get_store()._fetch_all(
        "SELECT doc_id, type_code, seq, title, status FROM documents "
        "WHERE group_id = ? AND seq <= ? ORDER BY seq DESC LIMIT ?",
        [group_id, before_seq, limit],
    )
    return [
        {
            "doc_id": r["doc_id"],
            "doc_type": r.get("type_code", ""),
            "seq": r.get("seq"),
            "title": r.get("title", ""),
            "status": r.get("status", ""),
        }
        for r in rows
    ]


def get_group_max_seq(group_id: str) -> int:
    """Return the highest documents.seq in the group (0 when the group is empty).

    Used to anchor the "5 most recent documents in the group" mention section at
    the group's latest document rather than at the workflow-owning parent (whose
    seq is the lowest in the group), so docs created after the parent (e.g. a memo)
    are not silently excluded from the recent-docs context.
    """
    if not group_id:
        return 0
    row = get_store()._fetch_one(
        "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM documents WHERE group_id = ?",
        [group_id],
    )
    return row.get("max_seq", 0) if row else 0


# The legacy compatibility API (migrated from store.py) lives in documents_legacy and
# documents_legacy_tree. This module is on the import-time cycle and those modules import
# infra.db, so importing them here at load time would pull them into the cycle; their
# names are re-exported on first use instead.
_MOVED_NAMES = {
    "documents_legacy": (
        "_VALID_STATUS_TRANSITIONS", "_normalize_document_row", "_read_target_id_from_memo_file",
        "get_document_by_id", "get_document_by_pk", "get_documents_by_group_id", "get_latest_tr_commit_message",
        "get_documents_by_target_id", "get_all_documents", "get_documents_filtered", "search_documents",
        "list_documents_for_fulltext", "get_documents_by_status_and_types", "get_documents_by_status",
        "get_documents_grouped_by_status", "get_open_documents", "get_pending_nr_tr_documents",
        "get_recently_closed_or_rejected_documents", "get_rejected_documents_with_reasons",
        "get_outbox_documents", "get_inbox_process_documents", "get_next_outbox_seq", "insert_document",
        "update_document_status", "update_document_status_validated", "update_document_status_by_pk",
        "update_document_metadata", "update_document_metadata_validated", "update_document_fields",
        "set_review_required", "set_superseded_by", "set_triggered_by",
    ),
    "documents_legacy_tree": (
        "get_latest_t_number_in_group", "get_latest_ds_in_group", "get_latest_d_in_group",
        "get_docs_for_tree_by_group", "TREE_DOC_COLUMNS", "get_docs_for_tree_by_project",
        "get_terminal_group_ids", "get_docs_for_hidden_tree", "get_tree_summary_rows",
        "get_linked_result_documents_map", "get_linked_result_documents", "get_followup_type_map",
        "get_documents_by_ids", "group_root_wf_done", "groups_root_wf_done", "has_open_result_for_target",
        "get_next_number", "get_next_doc_id",
    ),
}
_MOVED_NAME_MODULES = {name: module for module, names in _MOVED_NAMES.items() for name in names}


def __getattr__(name: str):
    module_name = _MOVED_NAME_MODULES.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(f"{__package__}.{module_name}"), name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(_MOVED_NAME_MODULES))
