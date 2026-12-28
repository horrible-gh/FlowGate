"""CRUD for the user_chat_edge_level table: the edge level a person picked for their chats.

Its own table for the reason ``user_chat_command_policy`` has one: saving this value alone must neither create a
``user_chat_settings`` row nor touch the saved mode and its edit-once claim. No row means "never chosen" (base).
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

_l = tables.user_chat_edge_level.c


def get(user_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(_l.user_id, _l.level, _l.created_at, _l.updated_at).where(_l.user_id == user_id))


def upsert(user_id: str, level: str, updated_at: str) -> None:
    get_store()._execute(
        "INSERT INTO user_chat_edge_level (user_id, level, created_at, updated_at) "
        "VALUES (?, ?, ?, ?) "
        "ON CONFLICT (user_id) DO UPDATE SET level = excluded.level, "
        "updated_at = excluded.updated_at",
        [user_id, level, updated_at, updated_at],
    )
