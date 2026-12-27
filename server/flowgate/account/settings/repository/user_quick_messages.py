"""CRUD for the user_quick_messages table (migration 239).

The chat quick messages of one account. Every function takes the owner's ``user_id`` and every statement carries it in
its WHERE clause, so a call made for one person can never read, change or delete another person's row. A row that does
not exist and a row that belongs to someone else look the same to the caller (None / False); the route answers both
with 404.

update() and delete() decide whether the row is there from their own owner-bound write, not from an earlier read, so a
row that another request deletes first answers None / False (404) instead of a stale success.

The old project quick messages (``project_messages`` rows with ``message_usage = 'chat'``) are not read or written here.
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.infra.db.dialect import MYSQL

UPDATABLE_COLUMNS = ("title", "message", "kind", "sort_order")

# id (sqlite INTEGER / postgres SERIAL / mysql INTEGER) and sort_order (INTEGER in all three) share the signed 32-bit
# range that every dialect stores. The routes reject a sort_order outside it with 422 before any write, and answer an id
# outside 1..ID_MAX with 404 without a query (no such row can exist).
INT32_MIN = -2_147_483_648
INT32_MAX = 2_147_483_647
SORT_ORDER_MIN = INT32_MIN
SORT_ORDER_MAX = INT32_MAX
ID_MAX = INT32_MAX

_q = tables.user_quick_messages.c
_SELECTED = (_q.id, _q.user_id, _q.title, _q.message, _q.kind, _q.sort_order, _q.created_at, _q.updated_at)

# create() and _get_current() stay SQL text: last_insert_rowid() and FOR UPDATE differ per database.
_COLUMNS = "id, user_id, title, message, kind, sort_order, created_at, updated_at"
_GET = f"SELECT {_COLUMNS} FROM user_quick_messages WHERE id = ? AND user_id = ?"
_INSERT = (
    "INSERT INTO user_quick_messages (user_id, title, message, kind, sort_order, created_at, updated_at) "
    "VALUES (?, ?, ?, ?, ?, ?, ?)"
)


def _one(user_id: str, message_id: int):
    return sa.select(*_SELECTED).where(_q.id == message_id, _q.user_id == user_id)


def list_by_user(user_id: str) -> list[dict]:
    """This user's quick messages, in display order (sort_order, then id)."""
    return get_store()._fetch_all(
        sa.select(*_SELECTED).where(_q.user_id == user_id).order_by(_q.sort_order.asc(), _q.id.asc())
    ) or []


def get(user_id: str, message_id: int) -> Optional[dict]:
    """One row of this user, or None when it does not exist or is someone else's."""
    return get_store()._fetch_one(_one(user_id, message_id))


def _get_current(store, user_id: str, message_id: int) -> Optional[dict]:
    """The row as committed now, inside the open transaction.

    MySQL's REPEATABLE READ answers a plain SELECT from the transaction's snapshot, which can still hold a row another
    transaction has since deleted; a locking read (FOR UPDATE) reads the latest committed version and keeps it until
    commit. SQLite and PostgreSQL (READ COMMITTED) already read the latest committed row.
    """
    sql = _GET
    if store.dialect == MYSQL:
        sql += " FOR UPDATE"
    return store._fetch_one(sql, [message_id, user_id])


def create(user_id: str, *, title: str, message: str, kind: str, sort_order: int) -> dict:
    """Insert a quick message for this user and return the stored row.

    INSERT and the last_insert_rowid() read share one connection inside store.transaction(), as in
    workspace/conversation/repository/messages.create; outside a transaction each call opens its own connection.
    """
    store = get_store()
    now = now_iso()
    with store.transaction() as s:
        s._execute(_INSERT, [user_id, title, message, kind, sort_order, now, now])
        row = s._fetch_one("SELECT last_insert_rowid() AS rid")
        new_id = row["rid"] if row else None
        return s._fetch_one(_GET, [new_id, user_id])


def update(user_id: str, message_id: int, updates: dict) -> Optional[dict]:
    """Change the given columns of this user's row and return it, or None when the row is not theirs or absent.

    ``updates`` holds a subset of UPDATABLE_COLUMNS; columns it leaves out keep their value. ``updated_at`` is always
    refreshed.

    The owner-bound UPDATE itself decides whether the row is there. SQLite and PostgreSQL count matched rows, so 0
    means absent (or deleted by another request first). MySQL counts changed rows only, so a same-second repeat with the
    same values also reports 0 for a row that is there: on 0 the row is read again with _get_current() (a locking read
    on MySQL), which answers None when it is really gone. After a counted write the transaction sees its own change.
    """
    unknown = set(updates) - set(UPDATABLE_COLUMNS)
    if unknown:
        raise ValueError(f"not updatable: {sorted(unknown)}")
    values = {name: updates[name] for name in UPDATABLE_COLUMNS if name in updates}
    values["updated_at"] = now_iso()
    store = get_store()
    with store.transaction() as s:
        affected = s._execute_affected(
            sa.update(tables.user_quick_messages)
            .where(_q.id == message_id, _q.user_id == user_id)
            .values(values)
        )
        if affected == 0:
            return _get_current(s, user_id, message_id)
        return s._fetch_one(_one(user_id, message_id))


def delete(user_id: str, message_id: int) -> bool:
    """Delete this user's row. False when it does not exist, is someone else's, or another request deleted it first.

    The owner-bound DELETE's own affected-row count is the answer (a deleted row counts as 1 in all three dialects).
    """
    return get_store()._execute_affected(
        sa.delete(tables.user_quick_messages).where(_q.id == message_id, _q.user_id == user_id)
    ) == 1
