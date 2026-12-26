"""Command CRUD."""
from __future__ import annotations

import uuid
from typing import Optional, Any

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_c = tables.commands.c


def _new_id() -> str:
    return "cmd-" + uuid.uuid4().hex[:12]


def _with_id(command_id):
    """SQLite lets the text primary key hold NULL, which ``== None`` would match: a missing id matches no row."""
    return sa.null() if command_id is None else _c.command_id == command_id


def get_by_id(command_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.commands).where(_with_id(command_id))
    )


def list_commands(include_system: bool = False) -> list[dict]:
    store = get_store()
    if include_system:
        return store._fetch_all(
            sa.select(tables.commands).order_by(_c.kind, _c.name)
        )
    return store._fetch_all(
        sa.select(tables.commands).where(_c.kind == "user").order_by(_c.name)
    )


def create(data: dict[str, Any]) -> dict:
    store = get_store()
    now = now_iso()
    command_id = data.get("command_id") or _new_id()
    store._execute(sa.insert(tables.commands).values(
        command_id=command_id,
        kind=data["kind"],
        name=data["name"],
        template=data["template"],
        created_at=data.get("created_at", now),
        updated_at=data.get("updated_at", now),
    ))
    return get_by_id(command_id)  # type: ignore[return-value]


def update(command_id: str, updates: dict[str, Any]) -> Optional[dict]:
    store = get_store()
    updates = {k: v for k, v in updates.items() if k not in ("command_id", "kind", "created_at")}
    if not updates:
        return get_by_id(command_id)
    updates["updated_at"] = now_iso()
    store._execute(sa.update(tables.commands).where(_with_id(command_id)).values(updates))
    return get_by_id(command_id)


def delete(command_id: str) -> None:
    get_store()._execute(sa.delete(tables.commands).where(_with_id(command_id)))
