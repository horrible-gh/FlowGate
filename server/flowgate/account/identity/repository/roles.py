"""Role CRUD."""
from __future__ import annotations
from typing import Optional, Any

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_r = tables.roles.c


def get_by_id(role_id: str) -> Optional[dict]:
    return get_store()._fetch_one(sa.select(tables.roles).where(_r.role_id == role_id))


def list_roles() -> list[dict]:
    return get_store()._fetch_all(sa.select(tables.roles).order_by(_r.role_id))


def create(data: dict[str, Any]) -> dict:
    store = get_store()
    now = now_iso()
    store._execute(sa.insert(tables.roles).values(
        role_id=data["role_id"], role_name=data["role_name"], description=data.get("description"),
        is_system=data.get("is_system", 0), created_at=data.get("created_at", now),
        updated_at=data.get("updated_at", now)))
    return get_by_id(data["role_id"])  # type: ignore[return-value]


def update(role_id: str, updates: dict[str, Any]) -> Optional[dict]:
    store = get_store()
    updates = {k: v for k, v in updates.items() if k not in ("role_id", "created_at")}
    updates["updated_at"] = now_iso()
    store._execute(sa.update(tables.roles).where(_r.role_id == role_id).values(updates))
    return get_by_id(role_id)


def delete(role_id: str) -> None:
    store = get_store()
    row = get_by_id(role_id)
    if row and row.get("is_system"):
        raise ValueError(f"System role {role_id} cannot be deleted.")
    store._execute(sa.delete(tables.roles).where(_r.role_id == role_id))
