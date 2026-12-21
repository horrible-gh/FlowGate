"""Document rows: the legacy compatibility API (reads, status queries and row writes).

Split out of ``documents``, which re-exports every name here on first use.
"""
from __future__ import annotations
import json
import os
import re
from datetime import datetime
from typing import Optional
from flowgate.infra.db.connection import get_store


# ─────────────────────────────────────────────────────────────────────────────
# Legacy compatibility API (migrated from store.py, phase 'documents').
# Ports the store.FlowGateStore document methods with identical SQL and return shapes.
# Uses the `documents` table. _normalize_document_row fills compatibility keys
# (type/project/owner and next_action/next) exactly as store.py did.
# ─────────────────────────────────────────────────────────────────────────────

_VALID_STATUS_TRANSITIONS: dict[str, set] = {
    "open": {"closed", "rejected"},
    "accepted": {"closed", "cancelled"},
}


def _normalize_document_row(row) -> Optional[dict]:
    if row is None:
        return None
    doc = dict(row)
    if "type" not in doc and "type_code" in doc:
        doc["type"] = doc["type_code"]
    if "project" not in doc and "project_id" in doc:
        doc["project"] = doc["project_id"]
    if "owner" not in doc and "owner_id" in doc:
        doc["owner"] = doc["owner_id"]
    if doc.get("next_action") is None and doc.get("meta"):
        try:
            meta = json.loads(doc["meta"])
        except Exception:
            meta = None
        if isinstance(meta, dict) and meta.get("next_action") is not None:
            doc["next_action"] = meta["next_action"]
    if doc.get("next") is None and doc.get("next_action") is not None:
        doc["next"] = doc["next_action"]
    return doc


def _read_target_id_from_memo_file(memo_file: str) -> Optional[str]:
    """Extract target_id from a processed memo file."""
    if not memo_file:
        return None
    from flowgate.infra.storage.paths import get_storage_root
    storage_root = str(get_storage_root())
    memo_path = os.path.join(storage_root, "processed", memo_file)
    if not os.path.exists(memo_path):
        return None
    try:
        with open(memo_path, "r", encoding="utf-8") as f:
            content = f.read()
        content = content.strip()
        if not content.startswith("---"):
            return None
        end_idx = content.find("---", 3)
        if end_idx == -1:
            return None
        yaml_block = content[3:end_idx].strip()
        for line in yaml_block.split("\n"):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            match = re.match(r"^target_id\s*:\s*(.+)$", line)
            if match:
                return match.group(1).strip()
        return None
    except Exception:
        return None


def get_document_by_id(doc_id: str) -> Optional[dict]:
    return _normalize_document_row(
        get_store()._fetch_one("SELECT * FROM documents WHERE doc_id = ?", [doc_id])
    )


def get_document_by_pk(pk: int) -> Optional[dict]:
    return _normalize_document_row(
        get_store()._fetch_one("SELECT * FROM documents WHERE id = ?", [pk])
    )


def get_documents_by_group_id(
    group_id: str, exclude_types: tuple = None, exclude_statuses: tuple = None
) -> list[dict]:
    clauses = ["group_id = ?"]
    params: list = [group_id]
    if exclude_types:
        placeholders = ",".join(["?"] * len(exclude_types))
        clauses.append(f"type_code NOT IN ({placeholders})")
        params.extend(exclude_types)
    if exclude_statuses:
        placeholders = ",".join(["?"] * len(exclude_statuses))
        clauses.append(f"status NOT IN ({placeholders})")
        params.extend(exclude_statuses)
    rows = get_store()._fetch_all(
        f"SELECT * FROM documents WHERE {' AND '.join(clauses)} ORDER BY created_at ASC, id ASC",
        params,
    )
    return [_normalize_document_row(r) for r in rows]


def get_latest_tr_commit_message(group_id: str, statuses: tuple) -> Optional[str]:
    """Commit-message draft of the most recent accepted TR in a group.

    rank 1: the resolver's top fallback. Only TRs
    whose doc_review_status is in ``statuses`` (approved / wf_done) qualify; the
    latest by created_at, doc_id-desc tiebreak, with a non-empty draft wins.
    Returns None when there is no qualifying draft.
    """
    if not group_id or not statuses:
        return None
    placeholders = ",".join(["?"] * len(statuses))
    row = get_store()._fetch_one(
        f"SELECT commit_message FROM documents "
        f"WHERE group_id = ? AND type_code = 'TR' "
        f"AND doc_review_status IN ({placeholders}) "
        f"AND commit_message IS NOT NULL AND commit_message != '' "
        f"ORDER BY created_at DESC, doc_id DESC LIMIT 1",
        [group_id, *statuses],
    )
    return row.get("commit_message") if row else None


def get_documents_by_target_id(
    target_id: str, types: tuple = None, statuses: tuple = None
) -> list[dict]:
    clauses = ["target_id = ?"]
    params: list = [target_id]
    if types:
        placeholders = ",".join(["?"] * len(types))
        clauses.append(f"type_code IN ({placeholders})")
        params.extend(types)
    if statuses:
        placeholders = ",".join(["?"] * len(statuses))
        clauses.append(f"status IN ({placeholders})")
        params.extend(statuses)
    rows = get_store()._fetch_all(
        f"SELECT * FROM documents WHERE {' AND '.join(clauses)} ORDER BY created_at ASC, id ASC",
        params,
    )
    return [_normalize_document_row(r) for r in rows]


def get_all_documents() -> list[dict]:
    rows = get_store()._fetch_all("SELECT * FROM documents ORDER BY id DESC")
    return [_normalize_document_row(r) for r in rows]


def get_documents_filtered(
    project: str = None, doc_type: str = None, status: str = None,
    owner: str = None, priority: str = None, query: str = None,
) -> list[dict]:
    clauses: list = []
    params: list = []
    if project:
        clauses.append("project_id = ?")
        params.append(project)
    if doc_type:
        clauses.append("type_code = ?")
        params.append(doc_type)
    if status:
        clauses.append("status = ?")
        params.append(status)
    if owner:
        clauses.append("owner = ?")
        params.append(owner)
    if priority:
        clauses.append("priority = ?")
        params.append(priority)
    if query:
        clauses.append("(LOWER(title) LIKE ? OR LOWER(doc_id) LIKE ?)")
        q = f"%{query.lower()}%"
        params.extend([q, q])
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    return get_store()._fetch_all(
        f"SELECT * FROM documents {where_sql} ORDER BY updated_at DESC, id DESC", params
    )


def search_documents(
    q: str,
    project: str = None,
    doc_type: str = None,
    status: str = None,
    limit: int = 50,
    offset: int = 0,
    allowed_projects: list[str] = None,
) -> tuple[list[dict], int]:
    """Title/doc_id text search with optional metadata facets (Phase 1).

    Multi-dialect safe: uses ``LOWER(col) LIKE ?`` which behaves identically on
    SQLite / MySQL / PostgreSQL (no FTS syntax → no dialect.py branching needed).
    Returns ``(rows, total_count)`` where total ignores limit/offset for paging.
    """
    clauses: list = []
    params: list = []
    if allowed_projects is not None:
        clauses.append("project_id IN (" + ",".join("?" for _ in allowed_projects) + ")"
                       if allowed_projects else "1 = 0")
        params.extend(allowed_projects)
    if project:
        clauses.append("project_id = ?")
        params.append(project)
    if doc_type:
        clauses.append("type_code LIKE ?")
        params.append(f"{doc_type}%")
    if status:
        clauses.append("status = ?")
        params.append(status)
    if q:
        clauses.append("(LOWER(title) LIKE ? OR LOWER(doc_id) LIKE ?)")
        like = f"%{q.lower()}%"
        params.extend([like, like])
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    store = get_store()
    total_row = store._fetch_one(
        f"SELECT COUNT(*) AS cnt FROM documents {where_sql}", params
    )
    total = total_row["cnt"] if total_row else 0
    rows = store._fetch_all(
        f"SELECT * FROM documents {where_sql}"
        f" ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?",
        params + [limit, offset],
    )
    return [_normalize_document_row(r) for r in rows], total


def list_documents_for_fulltext(
    project: str = None, doc_type: str = None, status: str = None,
    allowed_projects: list[str] = None,
) -> list[dict]:
    """Return facet-filtered documents (no text predicate) for body full-text search.

    Phase 2: the body markdown lives on the filesystem (no ``content`` column),
    so the content-search service reads each candidate file rather than matching in
    SQL. This helper applies only the cheap metadata facets (project/type/status, the
    same prefix-``type_code LIKE`` semantics as the Phase 1 endpoint) to narrow the
    candidate set the service must read, ordered ``updated_at DESC`` so the service can
    keep that ordering without re-sorting. Multi-dialect safe (plain equality/LIKE).
    """
    clauses: list = []
    params: list = []
    if allowed_projects is not None:
        clauses.append("project_id IN (" + ",".join("?" for _ in allowed_projects) + ")"
                       if allowed_projects else "1 = 0")
        params.extend(allowed_projects)
    if project:
        clauses.append("project_id = ?")
        params.append(project)
    if doc_type:
        clauses.append("type_code LIKE ?")
        params.append(f"{doc_type}%")
    if status:
        clauses.append("status = ?")
        params.append(status)
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = get_store()._fetch_all(
        f"SELECT * FROM documents {where_sql} ORDER BY updated_at DESC, id DESC", params
    )
    return [_normalize_document_row(r) for r in rows]


def get_documents_by_status_and_types(status: str, types: tuple) -> list[dict]:
    if not types:
        return []
    placeholders = ",".join(["?"] * len(types))
    return get_store()._fetch_all(
        f"SELECT * FROM documents WHERE status = ? AND type_code IN ({placeholders})"
        f" ORDER BY updated_at ASC, id ASC",
        [status, *types],
    )


def get_documents_by_status(status: str) -> list[dict]:
    return get_store()._fetch_all(
        "SELECT * FROM documents WHERE status = ? ORDER BY id DESC", [status]
    )


def get_documents_grouped_by_status() -> dict[str, list[dict]]:
    return {
        "open": get_documents_by_status("open"),
        "closed": get_documents_by_status("closed"),
        "rejected": get_documents_by_status("rejected"),
    }


def get_open_documents() -> list[dict]:
    return get_documents_by_status("open")


def get_pending_nr_tr_documents() -> list[dict]:
    open_docs = get_open_documents()
    pending = []
    for doc in open_docs:
        if doc.get("type") not in ("N", "T"):
            continue
        linked = get_documents_by_target_id(doc["doc_id"], types=("NR", "TR"))
        if not linked:
            pending.append(doc)
    return pending


def get_recently_closed_or_rejected_documents(limit: int = 10) -> list[dict]:
    return get_store()._fetch_all(
        "SELECT * FROM documents WHERE status IN ('closed', 'rejected')"
        " ORDER BY updated_at DESC, id DESC LIMIT ?",
        [limit],
    )


def get_rejected_documents_with_reasons() -> list[dict]:
    store = get_store()
    docs = store._fetch_all(
        "SELECT * FROM documents WHERE status = 'rejected' ORDER BY updated_at DESC, id DESC"
    )
    result = []
    for doc in docs:
        events = store._fetch_all(
            "SELECT event_id, event_type, memo_file, reason, related_doc_id,"
            " related_target_id, note, created_at"
            " FROM events WHERE doc_id = ? AND (reason = 'rejected' OR (note IS NOT NULL"
            " AND (LOWER(note) LIKE '%rejected%' OR note LIKE '%rejected%')))"
            " ORDER BY event_id DESC",
            [doc["doc_id"]],
        )
        doc["reject_events"] = events
        result.append(doc)
    return result


def get_outbox_documents(group_id: str = None) -> list[dict]:
    OUTBOX_TYPES = ("R", "B", "AC", "RJ")  # : A/V removed (doc types retired)
    placeholders = ",".join(["?"] * len(OUTBOX_TYPES))
    params = list(OUTBOX_TYPES)
    where_extra = ""
    if group_id:
        where_extra = " AND group_id = ?"
        params.append(group_id)
    return get_store()._fetch_all(
        f"SELECT * FROM documents WHERE type_code IN ({placeholders}){where_extra}"
        f" ORDER BY created_at DESC, id DESC",
        params,
    )


def get_inbox_process_documents(group_id: str = None, doc_type: str = None) -> list[dict]:
    INBOX_PROCESS_TYPES = ("AR", "DS", "D", "DB", "P", "L", "DC", "N", "NR",  # : Q removed
                           "T", "TR", "TV", "TVR", "VR", "M", "CH")  # : conversation
    placeholders = ",".join(["?"] * len(INBOX_PROCESS_TYPES))
    params = list(INBOX_PROCESS_TYPES)
    where_extra = ""
    if group_id:
        where_extra += " AND group_id = ?"
        params.append(group_id)
    if doc_type:
        where_extra += " AND type_code = ?"
        params.append(doc_type)
    return get_store()._fetch_all(
        f"SELECT * FROM documents WHERE type_code IN ({placeholders}){where_extra}"
        f" ORDER BY created_at DESC, id DESC",
        params,
    )


def get_next_outbox_seq(group_id: str, doc_type: str) -> int:
    row = get_store()._fetch_one(
        "SELECT COUNT(*) as cnt FROM documents WHERE group_id = ? AND type_code = ?",
        [group_id, doc_type],
    )
    return (row["cnt"] if row else 0) + 1


def insert_document(
    doc_id: str, doc_type: str, project: str, module: str,
    title: str, target_id: str = None, group_id: str = None,
    owner: str = None, priority: str = None, due_date: str = None,
    next_action: str = None, direction: str = None, status: str = "open",
    file_path: str = None,
) -> int:
    """Create a document using D009, derive seq within group_id+type_code, and return lastrowid."""
    now = datetime.now().isoformat()
    meta = json.dumps({"next_action": next_action}) if next_action else None
    filename = os.path.basename(file_path) if file_path else None
    store = get_store()
    with store.transaction() as s:
        if group_id is not None:
            row = s._fetch_one(
                "SELECT COUNT(*) as cnt FROM documents WHERE group_id = ? AND type_code = ?",
                [group_id, doc_type],
            )
        else:
            row = s._fetch_one(
                "SELECT COUNT(*) as cnt FROM documents"
                " WHERE group_id IS NULL AND type_code = ? AND project_id = ?",
                [doc_type, project],
            )
        seq = (row["cnt"] if row else 0) + 1
        s._execute(
            "INSERT INTO documents"
            " (doc_id, type_code, project_id, module, target_id, group_id, owner_id,"
            "  priority, due_date, title, status, direction, meta, seq, file_path,"
            "  filename, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [doc_id, doc_type, project, module, target_id, group_id, owner, priority,
             due_date, title, status, direction, meta, seq, file_path, filename, now, now],
        )
        rid = s._fetch_one("SELECT last_insert_rowid() AS rid")
    return rid["rid"] if rid else None


def update_document_status(doc_id: str, new_status: str) -> bool:
    now = datetime.now().isoformat()
    get_store()._execute(
        "UPDATE documents SET status = ?, updated_at = ? WHERE doc_id = ?",
        [new_status, now, doc_id],
    )
    return True


def update_document_status_validated(doc_id: str, new_status: str) -> tuple:
    if new_status not in ("closed", "rejected", "cancelled"):
        return False, f"Invalid status: {new_status}"
    doc = get_document_by_id(doc_id)
    if doc is None:
        return False, f"Document not found: {doc_id}"
    current = doc["status"]
    allowed = _VALID_STATUS_TRANSITIONS.get(current)
    if allowed is None or new_status not in allowed:
        return False, f"Cannot transition from '{current}' to '{new_status}'"
    update_document_status(doc_id, new_status)
    return True, f"{doc_id}: {current} → {new_status}"


def update_document_status_by_pk(pk: int, new_status: str) -> None:
    now = datetime.now().isoformat()
    get_store()._execute(
        "UPDATE documents SET status = ?, updated_at = ? WHERE id = ?",
        [new_status, now, pk],
    )


def update_document_metadata(doc_id: str, owner: str = None, priority: str = None,
                             due_date: str = None) -> bool:
    now = datetime.now().isoformat()
    get_store()._execute(
        "UPDATE documents SET owner = ?, priority = ?, due_date = ?, updated_at = ? WHERE doc_id = ?",
        [owner, priority, due_date, now, doc_id],
    )
    return True


def update_document_metadata_validated(doc_id: str, owner: str = None,
                                       priority: str = None, due_date: str = None) -> tuple:
    if get_document_by_id(doc_id) is None:
        return False, f"Document not found: {doc_id}"
    update_document_metadata(doc_id, owner, priority, due_date)
    return True, f"{doc_id}: metadata updated"


def update_document_fields(doc_id: str, **fields) -> None:
    allowed = {
        "title", "target_id", "group_id", "owner", "priority", "due_date",
        "next", "direction", "status",
        "tv_type", "pass_criteria", "worker_tier", "author_type", "requested_by",
        "review_required", "superseded_by", "previous_tv", "previous_t",
        "previous_ds", "triggered_by", "seq_num",
    }
    sets: list = []
    params: list = []
    for key, value in fields.items():
        if key not in allowed:
            continue
        sets.append(f"{key} = ?")
        params.append(value)
    if not sets:
        return
    now = datetime.now().isoformat()
    sets.append("updated_at = ?")
    params.append(now)
    params.append(doc_id)
    get_store()._execute(
        f"UPDATE documents SET {', '.join(sets)} WHERE doc_id = ?", params
    )


def set_review_required(doc_id: str, flag: bool) -> None:
    now = datetime.now().isoformat()
    get_store()._execute(
        "UPDATE documents SET review_required = ?, updated_at = ? WHERE doc_id = ?",
        [1 if flag else 0, now, doc_id],
    )


def set_superseded_by(doc_id: str, superseded_by: str) -> None:
    now = datetime.now().isoformat()
    get_store()._execute(
        "UPDATE documents SET superseded_by = ?, updated_at = ? WHERE doc_id = ?",
        [superseded_by, now, doc_id],
    )


def set_triggered_by(doc_id: str, triggered_by: str) -> None:
    now = datetime.now().isoformat()
    get_store()._execute(
        "UPDATE documents SET triggered_by = ?, updated_at = ? WHERE doc_id = ?",
        [triggered_by, now, doc_id],
    )
