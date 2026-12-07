"""AI groups and the AI connections they hold: groups built through the group service, a user's own AI
and a provider switched off.

System AI comes from ``seed.providers.register_provider``; the builders here add what it cannot give:
a user's own AI (``create_personal_provider``), a disabled provider (``disable_provider``) and groups of a
given owner (``create_group``), without going through a route.
"""
from __future__ import annotations

import itertools

_numbers = itertools.count(1)


def create_personal_provider(owner: dict, *, name: str | None = None) -> dict:
    """A user's own enabled API connection (a runnable personal AI). Returns ``{"id", "name", "owner_user_id"}``."""
    from flowgate.infra.db.connection import get_store, now_iso

    number = next(_numbers)
    provider_id = f"prov_own{number}"
    label = name or f"Own AI {number}"
    stamp = now_iso()
    get_store()._execute(
        "INSERT INTO ai_providers (provider_id, name, exec_type, kind, enabled, api_base_url, api_model, "
        "owner_scope, owner_user_id, created_at, updated_at) "
        "VALUES (?, ?, 'api', 'openai', 1, 'https://api.example.test/v1', 'model-x', 'user', ?, ?, ?)",
        [provider_id, label, owner["user_id"], stamp, stamp])
    _forget_cached_settings()
    return {"id": provider_id, "name": label, "owner_user_id": owner["user_id"]}


def disable_provider(provider: dict) -> None:
    """Switch a registered provider off: it stays registered but is no longer offered."""
    from flowgate.infra.db.connection import get_store, now_iso

    get_store()._execute("UPDATE ai_providers SET enabled = 0, updated_at = ? WHERE provider_id = ?",
                         [now_iso(), provider["id"]])
    _forget_cached_settings()


def _forget_cached_settings() -> None:
    from flowgate.infra.db import request_cache

    request_cache.invalidate()


def create_group(owner: dict | None = None, *, name: str | None = None, group_type: str = "general",
                 description: str | None = None) -> dict:
    """Create a group through the group service as ``owner`` (None: as an administrator, an administrator's group)."""
    from flowgate.ai.groups import service

    label = name or f"Team {next(_numbers)}"
    data = {"group_type": group_type, "name": label}
    if description is not None:
        data["description"] = description
    with service.viewer(owner["user_id"] if owner else None, None if owner else True):
        return service.create_group(data)


def add_member(group: dict, provider: dict, *, owner: dict | None = None) -> dict:
    """Add ``provider`` to ``group`` as its owner (None: as an administrator); returns the group."""
    from flowgate.ai.groups import service

    with service.viewer(owner["user_id"] if owner else None, None if owner else True):
        return service.add_member(group["ai_group_id"], provider["id"])


def fill_members(group: dict, count: int) -> None:
    """Make ``group`` hold ``count`` members of connections that are no longer registered ("broken" ones)."""
    from flowgate.ai.groups.repository import ai_groups

    for index in range(count):
        ai_groups.add_member(group["ai_group_id"], f"aigm_fill{index}", f"prov_gone{index}")


def fill_roles(group: dict, count: int, *, owner: dict | None = None) -> None:
    """Give ``group`` ``count`` custom roles."""
    from flowgate.ai.groups import service

    with service.viewer(owner["user_id"] if owner else None, None if owner else True):
        for index in range(count):
            service.create_role(group["ai_group_id"], {"name": f"Filler {index}"})


def create_group_with_hash_collision(name: str, owner: dict | None = None) -> dict:
    """A group whose stored name hash equals the hash of ``name`` while its stored name key differs (what a
    SHA-256 collision would leave behind). Written straight to the group store: the service cannot make one."""
    import hashlib
    import uuid

    from flowgate.ai.groups.repository import ai_groups

    key = name.casefold()
    row = {"ai_group_id": f"aig_{uuid.uuid4().hex[:12]}", "name": f"{name} (collision)",
           "name_key": f"{key}-not-the-same-key", "name_key_hash": hashlib.sha256(key.encode("utf-8")).hexdigest(),
           "description": None, "group_type": "general", "owner_user_id": owner["user_id"] if owner else None}
    ai_groups.create(row)
    return ai_groups.get(row["ai_group_id"])
