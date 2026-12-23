"""System PATH directories (admin-managed, ordered).

Rows are kept in ``position`` order; list_dirs() is what the process layer prepends to
a child's PATH. add(), delete() and reorder() each run under the system_paths settings
lock, so an append never reuses a position and a reorder is checked against the ids that
are registered at the moment it is written.
"""
from __future__ import annotations

import uuid
from typing import Optional

from flowgate.infra.db.connection import get_store, now_iso
from flowgate.workspace.project.repository.env_vars import LOCK_SYSTEM_PATHS, settings_locked


class DirTakenError(Exception):
    """The directory is already registered."""

    def __init__(self, dir_: str):
        super().__init__(f"Directory already registered: {dir_}")
        self.dir = dir_


class OrderMismatchError(Exception):
    """The requested order is not exactly the registered ids, each once."""


def _new_id() -> str:
    return "sp-" + uuid.uuid4().hex[:12]


def get_by_id(path_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        "SELECT * FROM system_paths WHERE path_id = ?", [path_id]
    )


def get_by_dir(dir_: str) -> Optional[dict]:
    return get_store()._fetch_one(
        "SELECT * FROM system_paths WHERE dir = ?", [dir_]
    )


def list_paths() -> list[dict]:
    return get_store()._fetch_all(
        "SELECT * FROM system_paths ORDER BY position, created_at, path_id"
    )


def list_dirs() -> list[str]:
    """Registered directories in their saved order."""
    return [row["dir"] for row in list_paths()]


def add(dir_: str, path_id: Optional[str] = None) -> dict:
    """Append ``dir_`` after the last registered directory (DirTakenError if registered).

    ``path_id`` lets a caller recognise its own rows later; without it the row gets a random id.
    The duplicate check, MAX(position) and the INSERT run as one locked unit.
    """
    store = get_store()
    with settings_locked(store, LOCK_SYSTEM_PATHS):
        if get_by_dir(dir_) is not None:
            raise DirTakenError(dir_)
        now = now_iso()
        path_id = path_id or _new_id()
        last = store._fetch_one("SELECT MAX(position) AS max_pos FROM system_paths")
        max_pos = last["max_pos"] if last and last.get("max_pos") is not None else -1
        store._execute(
            "INSERT INTO system_paths (path_id, dir, position, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            [path_id, dir_, int(max_pos) + 1, now, now],
        )
        return get_by_id(path_id)  # type: ignore[return-value]


def delete(path_id: str) -> bool:
    """Delete one row; False when it was not registered."""
    store = get_store()
    with settings_locked(store, LOCK_SYSTEM_PATHS):
        if get_by_id(path_id) is None:
            return False
        store._execute("DELETE FROM system_paths WHERE path_id = ?", [path_id])
        return True


def reorder(path_ids: list[str]) -> list[dict]:
    """Give each id its index in ``path_ids`` as the new position.

    ``path_ids`` must hold every registered id exactly once; that is checked inside the
    same locked transaction as the update, so a concurrent add or delete cannot slip in
    between. A mismatch raises OrderMismatchError and changes nothing.
    """
    store = get_store()
    with settings_locked(store, LOCK_SYSTEM_PATHS):
        current = {row["path_id"] for row in list_paths()}
        if len(path_ids) != len(set(path_ids)) or set(path_ids) != current:
            raise OrderMismatchError()
        now = now_iso()
        for position, path_id in enumerate(path_ids):
            store._execute(
                "UPDATE system_paths SET position = ?, updated_at = ? WHERE path_id = ?",
                [position, now, path_id],
            )
        return list_paths()
