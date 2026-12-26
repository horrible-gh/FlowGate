"""System settings CRUD."""
from __future__ import annotations
from typing import Optional, Any

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_s = tables.system_settings.c


def get(setting_key: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.system_settings).where(_s.setting_key == setting_key)
    )


def get_value(setting_key: str, default: str | None = None) -> str | None:
    row = get(setting_key)
    if row is None:
        return default
    return row.get("setting_value", default)


def list_settings() -> list[dict]:
    return get_store()._fetch_all(
        sa.select(tables.system_settings).order_by(_s.setting_key)
    )


def set_value(
    setting_key: str,
    setting_value: str,
    value_type: str = "string",
    description: str | None = None,
    updated_by: str | None = None,
) -> dict:
    store = get_store()
    now = now_iso()
    store._execute(
        "INSERT INTO system_settings "
        "(setting_key, setting_value, value_type, description, updated_at, updated_by) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(setting_key) DO UPDATE SET "
        "setting_value=excluded.setting_value, value_type=excluded.value_type, "
        "description=COALESCE(excluded.description, system_settings.description), "
        "updated_at=excluded.updated_at, updated_by=excluded.updated_by",
        [setting_key, setting_value, value_type, description, now, updated_by],
    )
    return get(setting_key)  # type: ignore[return-value]


def delete(setting_key: str) -> None:
    get_store()._execute(
        sa.delete(tables.system_settings).where(_s.setting_key == setting_key)
    )


def insert_if_absent(
    setting_key: str,
    setting_value: str,
    value_type: str = "string",
    description: str | None = None,
    updated_by: str | None = None,
) -> bool:
    """Write the key only when it is not there yet. True when this call wrote it."""
    store = get_store()
    with store.transaction():
        return store.insert_isolated(
            sa.insert(tables.system_settings).values(
                setting_key=setting_key, setting_value=setting_value, value_type=value_type,
                description=description, updated_at=now_iso(), updated_by=updated_by),
            None,
            "system_setting_insert",
        )


def replace_if(setting_key: str, expected: str, setting_value: str, updated_by: str | None = None) -> bool:
    """Replace the value only while it is still ``expected``. True when this call replaced it."""
    # The column is nullable and ``== None`` would match a stored NULL: a missing value matches no row.
    held = sa.null() if expected is None else _s.setting_value == expected
    return get_store()._execute_affected(
        sa.update(tables.system_settings)
        .where(_s.setting_key == setting_key, held)
        .values(setting_value=setting_value, updated_at=now_iso(), updated_by=updated_by)
    ) == 1


def delete_if(setting_key: str, expected: str) -> bool:
    """Delete the key only while its value is still ``expected``. True when this call deleted it."""
    # Same as replace_if: a missing value matches no row.
    held = sa.null() if expected is None else _s.setting_value == expected
    return get_store()._execute_affected(
        sa.delete(tables.system_settings).where(_s.setting_key == setting_key, held)
    ) == 1


def create(data: dict[str, Any]) -> dict:
    return set_value(
        data["setting_key"],
        data.get("setting_value", ""),
        data.get("value_type", "string"),
        data.get("description"),
        data.get("updated_by"),
    )


def update(setting_key: str, updates: dict[str, Any]) -> Optional[dict]:
    row = get(setting_key)
    if row is None:
        return None
    merged = {**row, **updates}
    return set_value(
        setting_key,
        merged.get("setting_value", ""),
        merged.get("value_type", "string"),
        merged.get("description"),
        merged.get("updated_by"),
    )
