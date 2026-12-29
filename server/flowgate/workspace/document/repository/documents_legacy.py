"""Document rows: the legacy compatibility API (reads, status queries and row writes).

Split out of ``documents``, which re-exports every name here on first use.
"""
from __future__ import annotations
import json
import os
import re
from datetime import datetime
from typing import Any, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.shared import commit_style

_d = tables.documents.c
_e = tables.events.c


# ─────────────────────────────────────────────────────────────────────────────
# Legacy compatibility API (migrated from store.py, phase 'documents').
# Ports the store.FlowGateStore document methods with identical return shapes.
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


def _equals(column, value: Any):
    """``column = value`` of a nullable column. A missing value matches no row (``== None`` would be IS NULL)."""
    return sa.null() if value is None else column == value


def get_document_by_id(doc_id: str) -> Optional[dict]:
    return _normalize_document_row(
        get_store()._fetch_one(sa.select(tables.documents).where(_d.doc_id == doc_id))
    )


def get_document_by_pk(pk: int) -> Optional[dict]:
    return _normalize_document_row(
        get_store()._fetch_one(sa.select(tables.documents).where(_d.id == pk))
    )


def get_documents_by_group_id(
    group_id: str, exclude_types: tuple = None, exclude_statuses: tuple = None
) -> list[dict]:
    conditions = [_equals(_d.group_id, group_id)]
    if exclude_types:
        conditions.append(_d.type_code.not_in(list(exclude_types)))
    if exclude_statuses:
        conditions.append(_d.status.not_in(list(exclude_statuses)))
    rows = get_store()._fetch_all(
        sa.select(tables.documents).where(*conditions).order_by(_d.created_at, _d.id)
    )
    return [_normalize_document_row(r) for r in rows]


def get_latest_tr_commit_message(group_id: str, statuses: tuple) -> Optional[str]:
    """Commit-message draft of the most recent accepted TR in a group.

    rank 1: the resolver's top fallback. Only TRs
    whose doc_review_status is in ``statuses`` (approved / wf_done) qualify; the
    latest by created_at, doc_id-desc tiebreak, with a non-empty draft wins.
    Returns None when there is no qualifying draft. Of a message received with a
    commit message style only the subject, its first line.
    """
    if not group_id or not statuses:
        return None
    row = get_store()._fetch_one(
        sa.select(_d.commit_message, _d.meta)
        .where(_d.group_id == group_id, _d.type_code == "TR", _d.doc_review_status.in_(list(statuses)),
               _d.commit_message.is_not(None), _d.commit_message != "")
        .order_by(_d.created_at.desc(), _d.doc_id.desc()).limit(1)
    )
    if not row:
        return None
    message = row.get("commit_message")
    return commit_style.subject_of(message) if commit_style.is_marked(row) else message


def get_documents_by_target_id(
    target_id: str, types: tuple = None, statuses: tuple = None
) -> list[dict]:
    conditions = [_equals(_d.target_id, target_id)]
    if types:
        conditions.append(_d.type_code.in_(list(types)))
    if statuses:
        conditions.append(_d.status.in_(list(statuses)))
    rows = get_store()._fetch_all(
        sa.select(tables.documents).where(*conditions).order_by(_d.created_at, _d.id)
    )
    return [_normalize_document_row(r) for r in rows]


def get_all_documents() -> list[dict]:
    rows = get_store()._fetch_all(sa.select(tables.documents).order_by(_d.id.desc()))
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


def _facets(project: Optional[str], doc_type: Optional[str], status: Optional[str],
            allowed_projects: Optional[list[str]]) -> list:
    """The metadata conditions of a search. An empty ``allowed_projects`` matches no row, ``None`` leaves it out."""
    conditions: list = []
    if allowed_projects is not None:
        conditions.append(_d.project_id.in_(list(allowed_projects)) if allowed_projects else sa.null())
    if project:
        conditions.append(_d.project_id == project)
    if doc_type:
        conditions.append(_d.type_code.like(f"{doc_type}%"))
    if status:
        conditions.append(_d.status == status)
    return conditions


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
    conditions = _facets(project, doc_type, status, allowed_projects)
    if q:
        like = f"%{q.lower()}%"
        conditions.append(sa.or_(sa.func.lower(_d.title).like(like), sa.func.lower(_d.doc_id).like(like)))
    store = get_store()
    total_row = store._fetch_one(
        sa.select(sa.func.count().label("cnt")).select_from(tables.documents).where(*conditions)
    )
    total = total_row["cnt"] if total_row else 0
    rows = store._fetch_all(
        sa.select(tables.documents).where(*conditions)
        .order_by(_d.updated_at.desc(), _d.id.desc()).limit(limit).offset(offset)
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
    rows = get_store()._fetch_all(
        sa.select(tables.documents).where(*_facets(project, doc_type, status, allowed_projects))
        .order_by(_d.updated_at.desc(), _d.id.desc())
    )
    return [_normalize_document_row(r) for r in rows]


def get_documents_by_status_and_types(status: str, types: tuple) -> list[dict]:
    if not types:
        return []
    return get_store()._fetch_all(
        sa.select(tables.documents).where(_d.status == status, _d.type_code.in_(list(types)))
        .order_by(_d.updated_at, _d.id)
    )


def get_documents_by_status(status: str) -> list[dict]:
    return get_store()._fetch_all(
        sa.select(tables.documents).where(_d.status == status).order_by(_d.id.desc())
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
        sa.select(tables.documents).where(_d.status.in_(["closed", "rejected"]))
        .order_by(_d.updated_at.desc(), _d.id.desc()).limit(limit)
    )


def get_rejected_documents_with_reasons() -> list[dict]:
    store = get_store()
    docs = store._fetch_all(
        sa.select(tables.documents).where(_d.status == "rejected")
        .order_by(_d.updated_at.desc(), _d.id.desc())
    )
    result = []
    for doc in docs:
        events = store._fetch_all(
            sa.select(_e.event_id, _e.event_type, _e.memo_file, _e.reason, _e.related_doc_id,
                      _e.related_target_id, _e.note, _e.created_at)
            .where(_e.doc_id == doc["doc_id"],
                   sa.or_(_e.reason == "rejected",
                          sa.and_(_e.note.is_not(None),
                                  sa.or_(sa.func.lower(_e.note).like("%rejected%"), _e.note.like("%rejected%")))))
            .order_by(_e.event_id.desc())
        )
        doc["reject_events"] = events
        result.append(doc)
    return result


def get_next_outbox_seq(group_id: str, doc_type: str) -> int:
    row = get_store()._fetch_one(
        sa.select(sa.func.count().label("cnt")).select_from(tables.documents)
        .where(_equals(_d.group_id, group_id), _d.type_code == doc_type)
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
        sa.update(tables.documents).where(_d.doc_id == doc_id).values(status=new_status, updated_at=now)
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


def set_superseded_by(doc_id: str, superseded_by: str) -> None:
    now = datetime.now().isoformat()
    get_store()._execute(
        sa.update(tables.documents).where(_d.doc_id == doc_id).values(superseded_by=superseded_by, updated_at=now)
    )


def set_triggered_by(doc_id: str, triggered_by: str) -> None:
    now = datetime.now().isoformat()
    get_store()._execute(
        sa.update(tables.documents).where(_d.doc_id == doc_id).values(triggered_by=triggered_by, updated_at=now)
    )
