"""CRUD for the user_chat_execution_limits table.

One row per user: chat timeout, command timeout and card follow-up limit. Kept out of
``user_chat_settings`` so saving these never creates the row ``is_default`` reads.
No row or a NULL column = the default.
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

_l = tables.user_chat_execution_limits.c

COLUMNS = ("timeout_seconds", "command_timeout_seconds", "card_followup_limit")


def get(user_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(_l.user_id, _l.timeout_seconds, _l.command_timeout_seconds, _l.card_followup_limit,
                  _l.created_at, _l.updated_at).where(_l.user_id == user_id))


def upsert(user_id: str, values: dict, updated_at: str) -> None:
    """Write only the columns present in ``values`` (a subset of COLUMNS)."""
    columns = [c for c in COLUMNS if c in values]
    if not columns:
        return
    names = ", ".join(columns)
    marks = ", ".join("?" for _ in columns)
    updates = ", ".join(f"{c} = excluded.{c}" for c in columns)
    get_store()._execute(
        f"INSERT INTO user_chat_execution_limits (user_id, {names}, created_at, updated_at) "
        f"VALUES (?, {marks}, ?, ?) "
        f"ON CONFLICT (user_id) DO UPDATE SET {updates}, updated_at = excluded.updated_at",
        [user_id, *[values[c] for c in columns], updated_at, updated_at],
    )
