"""System settings CRUD."""
from __future__ import annotations
from typing import Optional, Any
from flowgate.infra.db.connection import get_store, now_iso


def get(setting_key: str) -> Optional[dict]:
    return get_store()._fetch_one(
        "SELECT * FROM system_settings WHERE setting_key = ?", [setting_key]
    )


def get_value(setting_key: str, default: str | None = None) -> str | None:
    row = get(setting_key)
    if row is None:
        return default
    return row.get("setting_value", default)


def list_settings() -> list[dict]:
    return get_store()._fetch_all(
        "SELECT * FROM system_settings ORDER BY setting_key"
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
        "DELETE FROM system_settings WHERE setting_key = ?", [setting_key]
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
            "INSERT INTO system_settings "
            "(setting_key, setting_value, value_type, description, updated_at, updated_by) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [setting_key, setting_value, value_type, description, now_iso(), updated_by],
            "system_setting_insert",
        )


def replace_if(setting_key: str, expected: str, setting_value: str, updated_by: str | None = None) -> bool:
    """Replace the value only while it is still ``expected``. True when this call replaced it."""
    return get_store()._execute_affected(
        "UPDATE system_settings SET setting_value = ?, updated_at = ?, updated_by = ? "
        "WHERE setting_key = ? AND setting_value = ?",
        [setting_value, now_iso(), updated_by, setting_key, expected],
    ) == 1


def delete_if(setting_key: str, expected: str) -> bool:
    """Delete the key only while its value is still ``expected``. True when this call deleted it."""
    return get_store()._execute_affected(
        "DELETE FROM system_settings WHERE setting_key = ? AND setting_value = ?",
        [setting_key, expected],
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
