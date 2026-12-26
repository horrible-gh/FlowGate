"""Durable AI attachment upload requests (migration 181, the earlier change the discussion).

One row per file an AI run handed over for a person's approval. The row is the single
source of truth for the decision: the browser renders it and posts a decision, nothing
else. Every status change is a compare-and-set (``WHERE status IN (...)``), so two people
deciding at once, an expiry sweep and a startup recovery can never both win.

The row is deliberately NOT tied to the AI run's lifecycle: ``ai_run_id`` / ``graph_run_id``
/ ``token_id`` are audit columns, no run hook reads or closes rows here, and a decision
only uses columns copied in at request time.

Timestamps use ``now_iso()`` (JST, seconds) everywhere, so lexicographic comparison of
``expires_at`` / ``backup_expires_at`` against ``now_iso()`` is a time comparison.
"""
from __future__ import annotations

import json
from typing import Iterable, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_r = tables.attachment_upload_requests.c
_s = tables.project_attachment_request_settings.c

STATUS_PENDING = "pending"
STATUS_APPROVING = "approving"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"
STATUS_EXPIRED = "expired"
STATUS_FAILED = "failed"

STATUSES = (STATUS_PENDING, STATUS_APPROVING, STATUS_APPROVED, STATUS_REJECTED, STATUS_EXPIRED, STATUS_FAILED)
TERMINAL_STATUSES = (STATUS_APPROVED, STATUS_REJECTED, STATUS_EXPIRED, STATUS_FAILED)
OPEN_STATUSES = (STATUS_PENDING, STATUS_APPROVING)

_COLUMNS = (
    "request_id", "project_id", "group_id", "origin", "source_doc_id", "target_flow_id",
    "target_node_key", "target_doc_id", "target_title", "ai_run_id", "graph_run_id", "token_id", "requested_by",
    "provider_name", "original_filename", "filename", "size", "content_type", "content_sha256",
    "staging_path", "note", "status", "run_start_seq", "expires_at", "created_at", "updated_at",
)


def _equals(column, value):
    """``column = value`` of a nullable column. A missing value matches no row (``== None`` would be IS NULL)."""
    return sa.null() if value is None else column == value


def create(**values) -> dict:
    now = now_iso()
    row = {key: values.get(key) for key in _COLUMNS}
    row["status"] = STATUS_PENDING
    row["created_at"] = row["updated_at"] = now
    row["size"] = int(row["size"] or 0)
    if row.get("run_start_seq") is not None:
        row["run_start_seq"] = int(row["run_start_seq"])
    get_store()._execute(sa.insert(tables.attachment_upload_requests).values(row))
    return get(row["request_id"])


def get(request_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.attachment_upload_requests).where(_equals(_r.request_id, request_id))
    )


def transition(request_id: str, from_statuses: Iterable[str], to_status: str, **fields) -> Optional[dict]:
    """CAS one row from any of ``from_statuses`` to ``to_status``; None when it lost."""
    allowed = list(from_statuses)
    if not allowed:
        return None
    sets: dict = {"status": to_status, "updated_at": now_iso()}
    sets.update(fields)
    affected = get_store()._execute_affected(
        sa.update(tables.attachment_upload_requests)
        .where(_equals(_r.request_id, request_id), _r.status.in_(allowed))
        .values(sets)
    )
    return get(request_id) if affected else None


def update_fields(request_id: str, expected_status: str, **fields) -> bool:
    """Set progress fields of a row that is still in ``expected_status`` (no status move)."""
    if not fields:
        return False
    sets = dict(fields)
    sets["updated_at"] = now_iso()
    affected = get_store()._execute_affected(
        sa.update(tables.attachment_upload_requests)
        .where(_equals(_r.request_id, request_id), _r.status == expected_status)
        .values(sets)
    )
    return bool(affected)


def list_for_source_doc(doc_id: str, limit: int = 500) -> list[dict]:
    """Requests a chat (its CH document) made, oldest first."""
    rows = get_store()._fetch_all(
        sa.select(tables.attachment_upload_requests)
        .where(_equals(_r.source_doc_id, doc_id), _r.origin == "chat")
        .order_by(_r.created_at.desc(), _r.request_id.desc()).limit(int(limit))
    )
    return list(reversed(rows))


def list_for_node(flow_id: str, node_key: str, statuses: Optional[Iterable[str]] = None,
                  limit: int = 200) -> list[dict]:
    """Requests aimed at one card (Flow node), oldest first."""
    conditions = [_r.target_flow_id == flow_id, _r.target_node_key == node_key]
    wanted = list(statuses or [])
    if wanted:
        conditions.append(_r.status.in_(wanted))
    rows = get_store()._fetch_all(
        sa.select(tables.attachment_upload_requests).where(*conditions)
        .order_by(_r.created_at.desc(), _r.request_id.desc()).limit(int(limit))
    )
    return list(reversed(rows))


def count_pending_by_node(flow_id: str) -> dict[str, int]:
    rows = get_store()._fetch_all(
        sa.select(_r.target_node_key.label("node_key"), sa.func.count().label("cnt"))
        .where(_r.target_flow_id == flow_id, _r.status.in_(OPEN_STATUSES)).group_by(_r.target_node_key)
    )
    return {row["node_key"]: int(row["cnt"]) for row in rows}


def count_pending_for_graph_run(graph_run_id: str) -> int:
    row = get_store()._fetch_one(
        sa.select(sa.func.count().label("cnt")).select_from(tables.attachment_upload_requests)
        .where(_equals(_r.graph_run_id, graph_run_id), _r.status.in_(OPEN_STATUSES))
    )
    return int(row["cnt"]) if row else 0


def count_pending_for_flow(flow_id: str) -> int:
    row = get_store()._fetch_one(
        sa.select(sa.func.count().label("cnt")).select_from(tables.attachment_upload_requests)
        .where(_r.target_flow_id == flow_id, _r.status.in_(OPEN_STATUSES))
    )
    return int(row["cnt"]) if row else 0


def count_open_for_node(flow_id: str, node_key: str) -> int:
    row = get_store()._fetch_one(
        sa.select(sa.func.count().label("cnt")).select_from(tables.attachment_upload_requests)
        .where(_r.target_flow_id == flow_id, _r.target_node_key == node_key, _r.status.in_(OPEN_STATUSES))
    )
    return int(row["cnt"]) if row else 0


def count_for_run(ai_run_id: str) -> int:
    row = get_store()._fetch_one(
        sa.select(sa.func.count().label("cnt")).select_from(tables.attachment_upload_requests)
        .where(_equals(_r.ai_run_id, ai_run_id))
    )
    return int(row["cnt"]) if row else 0


def pending_bytes_for_project(project_id: str) -> int:
    row = get_store()._fetch_one(
        sa.select(sa.func.coalesce(sa.func.sum(_r.size), 0).label("total"))
        .where(_r.project_id == project_id, _r.status.in_(OPEN_STATUSES))
    )
    return int((row or {}).get("total") or 0)


def list_expired_pending(now: str, limit: int = 200) -> list[dict]:
    due = sa.null() if now is None else _r.expires_at <= now
    return get_store()._fetch_all(
        sa.select(tables.attachment_upload_requests).where(_r.status == STATUS_PENDING, due)
        .order_by(_r.expires_at.asc()).limit(int(limit))
    )


def list_by_status(status: str, limit: int = 500) -> list[dict]:
    return get_store()._fetch_all(
        sa.select(tables.attachment_upload_requests).where(_r.status == status)
        .order_by(_r.updated_at.asc()).limit(int(limit))
    )


def list_expired_backups(now: str, limit: int = 200) -> list[dict]:
    due = sa.null() if now is None else _r.backup_expires_at <= now
    return get_store()._fetch_all(
        sa.select(tables.attachment_upload_requests)
        .where(_r.backup_path.is_not(None), _r.backup_expires_at.is_not(None), due)
        .order_by(_r.backup_expires_at.asc()).limit(int(limit))
    )


def clear_backup(request_id: str, backup_path: str) -> bool:
    affected = get_store()._execute_affected(
        sa.update(tables.attachment_upload_requests)
        .where(_equals(_r.request_id, request_id), _equals(_r.backup_path, backup_path))
        .values(backup_path=None, backup_expires_at=None, updated_at=now_iso())
    )
    return bool(affected)


def known_staging_ids(project_id: str) -> set[str]:
    """Request ids of a project whose staged file must stay (open rows, and failed rows
    kept for a person to look at until they expire)."""
    rows = get_store()._fetch_all(
        sa.select(_r.request_id).where(_r.project_id == project_id, _r.status.in_(OPEN_STATUSES))
    )
    return {row["request_id"] for row in rows}


def known_backup_paths(project_id: str) -> set[str]:
    rows = get_store()._fetch_all(
        sa.select(_r.backup_path).where(_r.project_id == project_id, _r.backup_path.is_not(None))
    )
    return {row["backup_path"] for row in rows if row.get("backup_path")}


# ── per-project settings overrides ──────────────────────────────────────────

def get_project_settings(project_id: str) -> Optional[dict]:
    row = get_store()._fetch_one(
        sa.select(tables.project_attachment_request_settings).where(_equals(_s.project_id, project_id))
    )
    if row is None:
        return None
    try:
        values = json.loads(row.get("settings_json") or "{}")
    except (TypeError, ValueError):
        values = {}
    return {
        "project_id": project_id,
        "values": values if isinstance(values, dict) else {},
        "updated_at": row.get("updated_at"),
        "updated_by": row.get("updated_by"),
    }


def set_project_settings(project_id: str, values: dict, updated_by: Optional[str]) -> dict:
    store = get_store()
    payload = json.dumps(values, ensure_ascii=False, sort_keys=True)
    now = now_iso()
    with store.transaction():
        existing = store._fetch_one(
            sa.select(_s.project_id).where(_equals(_s.project_id, project_id))
        )
        if not values:
            if existing:
                store._execute(sa.delete(tables.project_attachment_request_settings)
                               .where(_equals(_s.project_id, project_id)))
        elif existing:
            store._execute(
                sa.update(tables.project_attachment_request_settings).where(_equals(_s.project_id, project_id))
                .values(settings_json=payload, updated_at=now, updated_by=updated_by)
            )
        else:
            store._execute(
                sa.insert(tables.project_attachment_request_settings)
                .values(project_id=project_id, settings_json=payload, updated_at=now, updated_by=updated_by)
            )
    return get_project_settings(project_id) or {"project_id": project_id, "values": {}, "updated_at": now,
                                                  "updated_by": updated_by}
