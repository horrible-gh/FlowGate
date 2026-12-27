"""Workflow event CRUD."""
from __future__ import annotations
from typing import Optional, Any

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_e = tables.workflow_events.c


def get_by_id(event_id: int) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.workflow_events).where(_e.id == event_id)
    )


def list_by_project(project_id: str, limit: int = 100, offset: int = 0) -> list[dict]:
    return get_store()._fetch_all(
        sa.select(tables.workflow_events).where(_e.project_id == project_id)
        .order_by(_e.created_at.desc()).limit(limit).offset(offset)
    )


def list_by_document(document_id: int, limit: int = 100) -> list[dict]:
    # The column is nullable and ``== None`` would match a stored NULL: a missing value matches no row.
    of_document = sa.null() if document_id is None else _e.document_id == document_id
    return get_store()._fetch_all(
        sa.select(tables.workflow_events).where(of_document).order_by(_e.created_at.desc()).limit(limit)
    )


def create(data: dict[str, Any]) -> dict:
    store = get_store()
    now = now_iso()
    store._execute(sa.insert(tables.workflow_events).values(
        event_type=data["event_type"], project_id=data["project_id"], group_id=data.get("group_id"),
        document_id=data.get("document_id"), actor_user_id=data["actor_user_id"],
        from_state=data.get("from_state"), to_state=data.get("to_state"),
        metadata=data.get("metadata"), created_at=data.get("created_at", now),
    ))
    row = store._fetch_one(
        sa.select(tables.workflow_events).order_by(_e.id.desc()).limit(1)
    )
    return row  # type: ignore[return-value]


def delete(event_id: int) -> None:
    get_store()._execute(sa.delete(tables.workflow_events).where(_e.id == event_id))
