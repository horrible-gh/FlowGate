"""Numbering job queue CRUD."""
from __future__ import annotations
from typing import Optional, Any

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_j = tables.numbering_jobs.c


def _equals(column, value: Any):
    """``column = value`` that a missing value matches no row of (``== None`` would be IS NULL)."""
    return sa.null() if value is None else column == value


def get_by_id(job_id: int) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.numbering_jobs).where(_equals(_j.id, job_id))
    )


def list_by_project(project_id: str, status: str | None = None) -> list[dict]:
    store = get_store()
    if status:
        return store._fetch_all(
            sa.select(tables.numbering_jobs)
            .where(_j.project_id == project_id, _j.status == status)
            .order_by(_j.created_at.desc())
        )
    return store._fetch_all(
        sa.select(tables.numbering_jobs).where(_j.project_id == project_id).order_by(_j.created_at.desc())
    )


def create(data: dict[str, Any]) -> dict:
    store = get_store()
    now = now_iso()
    store._execute(sa.insert(tables.numbering_jobs).values(
        project_id=data["project_id"], requested_by=data["requested_by"], target=data["target"],
        from_width=data["from_width"], to_width=data["to_width"],
        status=data.get("status", "queued"), created_at=data.get("created_at", now),
    ))
    row = store._fetch_one(sa.select(tables.numbering_jobs).order_by(_j.id.desc()).limit(1))
    return row  # type: ignore[return-value]


def update(job_id: int, updates: dict[str, Any]) -> Optional[dict]:
    store = get_store()
    updates = {k: v for k, v in updates.items() if k != "id"}
    store._execute(
        sa.update(tables.numbering_jobs).where(_equals(_j.id, job_id)).values(updates)
    )
    return get_by_id(job_id)


def delete(job_id: int) -> None:
    get_store()._execute(sa.delete(tables.numbering_jobs).where(_equals(_j.id, job_id)))
