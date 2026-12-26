"""TOTP backup code CRUD.

Managed separately by the auth2fa library, but this is an MVP wrapper for cases that require direct access.
The actual table name follows the name created by the auth2fa library.
This module assumes the backup_codes table exists (created by auth2fa).
"""
from __future__ import annotations
from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_b = tables.backup_codes.c


def list_by_user(user_id: str) -> list[dict]:
    try:
        return get_store()._fetch_all(sa.select(tables.backup_codes).where(_b.user_id == user_id))
    except Exception:
        return []


def get_by_code(user_id: str, code: str) -> Optional[dict]:
    try:
        return get_store()._fetch_one(
            sa.select(tables.backup_codes).where(_b.user_id == user_id, _b.code == code))
    except Exception:
        return None


def mark_used(user_id: str, code: str) -> None:
    try:
        now = now_iso()
        get_store()._execute(
            sa.update(tables.backup_codes)
            .where(_b.user_id == user_id, _b.code == code, _b.used_at.is_(None))
            .values(used_at=now))
    except Exception:
        pass


def delete_all(user_id: str) -> None:
    try:
        get_store()._execute(sa.delete(tables.backup_codes).where(_b.user_id == user_id))
    except Exception:
        pass


def create(data: dict) -> Optional[dict]:
    try:
        get_store()._execute(
            sa.insert(tables.backup_codes).values(user_id=data["user_id"], code=data["code"]))
        return get_by_code(data["user_id"], data["code"])
    except Exception:
        return None


def list(user_id: str) -> list[dict]:
    return list_by_user(user_id)


def delete(user_id: str, code: str) -> None:
    try:
        get_store()._execute(
            sa.delete(tables.backup_codes).where(_b.user_id == user_id, _b.code == code))
    except Exception:
        pass
