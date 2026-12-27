"""CRUD for the user_chat_case_self_check table: whether a person's chats approve test case self-checks at once.

Its own table for the reason ``user_chat_command_policy`` has one: saving this value alone must not create a
``user_chat_settings`` row. No row means "never chosen" and resolves to off.
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

_s = tables.user_chat_case_self_check.c


def get(user_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(_s.user_id, _s.auto_approve, _s.created_at, _s.updated_at).where(_s.user_id == user_id))


def upsert(user_id: str, auto_approve: bool, updated_at: str) -> None:
    get_store()._execute(
        "INSERT INTO user_chat_case_self_check (user_id, auto_approve, created_at, updated_at) "
        "VALUES (?, ?, ?, ?) "
        "ON CONFLICT (user_id) DO UPDATE SET auto_approve = excluded.auto_approve, "
        "updated_at = excluded.updated_at",
        [user_id, 1 if auto_approve else 0, updated_at, updated_at],
    )
