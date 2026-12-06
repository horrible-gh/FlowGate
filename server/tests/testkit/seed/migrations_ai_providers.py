"""AI provider rows for the 165 tombstone upgrade: rows written before the file runs, read back after it."""
from __future__ import annotations

from testkit.seed.migrations import Scratch

OWNER = "alice"
STAMP = "2026-01-01T00:00:00Z"

# provider_id -> (name, owner_user_id or None for a system provider)
PROVIDERS = {
    "prov-system": ("Original System", None),
    "prov-user": ("Original User", OWNER),
    "prov-system-freed": ("Freed System", None),
    "prov-user-freed": ("Freed User", OWNER),
}
SNAPSHOT_COLUMNS = "provider_id, name, owner_scope, owner_user_id, api_key, cli_command, api_base_url"


def add_provider(scratch: Scratch, provider_id: str, name: str, owner_user_id: "str | None" = None) -> None:
    """One provider row with every secret filled, a system provider or the user's own."""
    scratch.execute(
        "INSERT INTO ai_providers (provider_id, name, exec_type, kind, owner_scope, owner_user_id, api_key, "
        "cli_command, api_base_url, created_at, updated_at) VALUES (?, ?, 'cli', 'codex', ?, ?, 'cipher', "
        "'command', 'url', ?, ?)",
        [provider_id, name, "user" if owner_user_id else "system", owner_user_id, STAMP, STAMP])


def seed_providers(scratch: Scratch) -> None:
    scratch.add_user(OWNER)
    for provider_id, (name, owner) in PROVIDERS.items():
        add_provider(scratch, provider_id, name, owner)


def snapshot(scratch: Scratch) -> list[dict]:
    return scratch.query(f"SELECT {SNAPSHOT_COLUMNS} FROM ai_providers ORDER BY provider_id")


def tombstone(scratch: Scratch, provider_id: str) -> None:
    scratch.execute("UPDATE ai_providers SET deleted_at = ? WHERE provider_id = ?", [STAMP, provider_id])


def deleted_marks(scratch: Scratch) -> dict:
    rows = scratch.query("SELECT provider_id, deleted_at FROM ai_providers ORDER BY provider_id")
    return {row["provider_id"]: row["deleted_at"] for row in rows}
