"""CRUD for the user_card_layout table (migration 228).

One row per user: the account's card layout preference for the cards a chat places -- ``horizontal``,
``vertical`` or ``auto``. The list and its meaning live in ``flowgate.flow.graph.model.card_layout``; a stored
value outside it reads back as no preference there.

Same shape as ``user_designer_layout``: reading never creates a row, ``upsert`` is the single write.
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_l = tables.user_card_layout.c


def get(user_id: str) -> Optional[str]:
    """This user's stored preference, or None when they have never chosen one."""
    row = get_store()._fetch_one(sa.select(_l.preference).where(_l.user_id == user_id))
    return row["preference"] if row else None


def upsert(user_id: str, preference: str) -> None:
    """Store this user's preference (last write wins)."""
    now = now_iso()
    get_store()._execute(
        "INSERT INTO user_card_layout (user_id, preference, created_at, updated_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (user_id) DO UPDATE SET preference = excluded.preference, updated_at = excluded.updated_at",
        [user_id, preference, now, now],
    )
