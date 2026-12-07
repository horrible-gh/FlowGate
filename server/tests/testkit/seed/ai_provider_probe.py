"""Own AI rows for the probe tests of a user's connection that the settings routes would not save."""
from __future__ import annotations


def clear_own_target_agent(user: dict, provider_id: str) -> dict:
    """The user's saved remote row ``provider_id`` loses its target Agent; returns the stored row.

    The settings routes refuse a remote row without an Agent, so the row is rewritten through the provider
    repository, as the system builders in ``seed.ai_providers`` do.
    """
    from flowgate.ai.providers.repository import ai_providers as repository

    stored = repository.list_user(user["user_id"])
    existing = {row["provider_id"] for row in stored}
    for row in stored:
        if row["provider_id"] == provider_id:
            row["target_agent_id"] = None
    repository.replace_user_scope(user["user_id"], stored, existing)
    return repository.get_public_row(provider_id)
