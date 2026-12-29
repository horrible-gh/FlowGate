"""CRUD for the user_chat_commit_style table: how a person wants the AI to write commit messages.

Its own table for the reason ``user_chat_edge_level`` has one: saving this value alone must neither create a
``user_chat_settings`` row nor touch another setting. The chosen mode and the written style are two columns, so the
style is still there after the default was chosen for a while. No row means "never chosen" (default).
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

_s = tables.user_chat_commit_style.c


def get(user_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(_s.user_id, _s.mode, _s.style_text, _s.created_at, _s.updated_at).where(_s.user_id == user_id))


def upsert(user_id: str, mode: str, style_text: str, updated_at: str) -> None:
    get_store()._execute(
        "INSERT INTO user_chat_commit_style (user_id, mode, style_text, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT (user_id) DO UPDATE SET mode = excluded.mode, style_text = excluded.style_text, "
        "updated_at = excluded.updated_at",
        [user_id, mode, style_text, updated_at, updated_at],
    )
