"""Environment variable CRUD.

FlowGate variables are one system-wide set managed by administrators. Rows written
before that change may still carry kind='user'; they are listed and resolved like any
other row, and a system row wins when both kinds hold the same name.
"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Iterator, Optional, Any

import sqlalchemy as sa

from flowgate.infra.db import dialect as _dialect
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_e = tables.env_variables.c

# Settings locks: one row per table in ``system_settings_lock`` (migration 218).
# settings_locked(store, lock_id) opens a transaction and locks that row as its first
# statement, so writers holding the same lock run one after another across every server
# instance sharing the store, and reads inside the block see the previous holder's rows.
# system_paths.py and the commands routes use the same helper.
LOCK_ENV_VARIABLES = "env_variables"
LOCK_COMMANDS = "commands"
LOCK_SYSTEM_PATHS = "system_paths"


def _lock_row(store, lock_id: str) -> None:
    """SQLite: a no-op UPDATE takes the database write lock. PostgreSQL / MySQL: a locking
    read waits for the holder, then reads the committed row. A missing row locks nothing,
    so the write fails closed instead of running unserialized."""
    try:
        dialect = store.dialect
    except AttributeError:  # a store that does not name its database
        dialect = _dialect.SQLITE
    if dialect in (None, _dialect.SQLITE):
        sql = "UPDATE system_settings_lock SET updated_at = updated_at WHERE lock_id = ?"
        if hasattr(store, "_execute_affected"):
            locked = store._execute_affected(sql, [lock_id]) > 0
        else:  # a store without affected-row counts
            store._execute(sql, [lock_id])
            locked = store._fetch_one(
                "SELECT lock_id FROM system_settings_lock WHERE lock_id = ?",
                [lock_id]) is not None
    else:
        locked = store._fetch_one(
            "SELECT lock_id FROM system_settings_lock WHERE lock_id = ? FOR UPDATE",
            [lock_id]) is not None
    if not locked:
        raise RuntimeError(f"system_settings_lock row is missing: {lock_id}")


@contextmanager
def settings_locked(store, lock_id: str) -> Iterator[object]:
    """Run the block in one transaction that holds ``lock_id``'s row lock.

    A store without ``transaction`` cannot hold the lock, so it is refused (RuntimeError)
    rather than running the check and the write unserialized.
    """
    try:
        transaction = store.transaction
    except AttributeError:
        transaction = None
    if transaction is None:
        raise RuntimeError(f"settings lock needs a transactional store: {lock_id}")
    with transaction():
        _lock_row(store, lock_id)
        yield store


class NameTakenError(Exception):
    """Another row (of any kind) already uses the name."""

    def __init__(self, name: str):
        super().__init__(f"Variable name already exists: {name}")
        self.name = name


def _new_id() -> str:
    return "ev-" + uuid.uuid4().hex[:12]


def _equals(column, value: Any):
    """``column = value`` of a nullable column (SQLite: a TEXT PRIMARY KEY too). A missing value matches no row
    (``== None`` would be IS NULL)."""
    return sa.null() if value is None else column == value


def get_by_id(var_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.env_variables).where(_equals(_e.var_id, var_id))
    )


def find_by_name(name: str, exclude_var_id: Optional[str] = None) -> Optional[dict]:
    """First row named ``name`` of any kind (optionally skipping one row)."""
    if exclude_var_id is None:
        return get_store()._fetch_one(
            sa.select(tables.env_variables).where(_e.name == name)
        )
    return get_store()._fetch_one(
        sa.select(tables.env_variables).where(_e.name == name, _e.var_id != exclude_var_id)
    )


def list_env_vars() -> list[dict]:
    """Every row, by name (a system row before a user row of the same name)."""
    return get_store()._fetch_all(
        sa.select(tables.env_variables).order_by(_e.name, _e.kind)
    )


def create(data: dict[str, Any]) -> dict:
    store = get_store()
    now = now_iso()
    var_id = data.get("var_id") or _new_id()
    store._execute(sa.insert(tables.env_variables).values(
        var_id=var_id, kind=data.get("kind") or "system", name=data["name"], value=data.get("value"),
        is_secret=1 if data.get("is_secret") else 0,
        created_at=data.get("created_at", now), updated_at=data.get("updated_at", now),
    ))
    return get_by_id(var_id)  # type: ignore[return-value]


def update(var_id: str, updates: dict[str, Any]) -> Optional[dict]:
    store = get_store()
    updates = {
        k: v for k, v in updates.items()
        if k in ("name", "value", "is_secret")
    }
    if "is_secret" in updates:
        updates["is_secret"] = 1 if updates["is_secret"] else 0
    if not updates:
        return get_by_id(var_id)
    updates["updated_at"] = now_iso()
    store._execute(
        sa.update(tables.env_variables).where(_equals(_e.var_id, var_id)).values(updates)
    )
    return get_by_id(var_id)


def create_unique(data: dict[str, Any]) -> dict:
    """create() when no row of any kind holds ``data['name']``, else NameTakenError.

    The UNIQUE constraint only covers (kind, name), so the cross-kind check and the insert
    run under the env_variables settings lock as one unit.
    """
    with settings_locked(get_store(), LOCK_ENV_VARIABLES):
        if find_by_name(data["name"]) is not None:
            raise NameTakenError(data["name"])
        return create(data)


def update_unique(var_id: str, updates: dict[str, Any]) -> Optional[dict]:
    """update() under the env_variables settings lock. None when the row is gone; a new
    ``name`` held by another row of any kind raises NameTakenError and writes nothing."""
    with settings_locked(get_store(), LOCK_ENV_VARIABLES):
        if get_by_id(var_id) is None:
            return None
        name = updates.get("name")
        if name is not None and find_by_name(name, exclude_var_id=var_id) is not None:
            raise NameTakenError(name)
        return update(var_id, updates)


def delete(var_id: str) -> None:
    get_store()._execute(sa.delete(tables.env_variables).where(_equals(_e.var_id, var_id)))


def get_all_as_map() -> dict[str, str]:
    """Every name's preferred row as a {name: value} map.

    A system row wins over a user row of the same name. The winner is picked first and a
    NULL value is dropped afterwards, so a system row with a NULL value hides the user row
    of the same name instead of letting its value through.
    """
    rows = get_store()._fetch_all(
        sa.select(_e.kind, _e.name, _e.value)
    )
    preferred: dict[str, dict] = {}
    for row in rows:
        held = preferred.get(row["name"])
        if held is None or (held["kind"] != "system" and row["kind"] == "system"):
            preferred[row["name"]] = row
    return {
        name: row["value"] for name, row in preferred.items() if row["value"] is not None
    }


def secret_values() -> list[str]:
    """Non-empty values of every row marked secret."""
    rows = get_store()._fetch_all(
        sa.select(_e.value).where(_e.is_secret == 1)
    )
    return [row["value"] for row in rows if row["value"]]
