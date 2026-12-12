"""Probe of a user's own AI connection: a provider store that cannot read the user's rows."""
from __future__ import annotations

import pytest


class UnreadableOwnRows:
    def __init__(self):
        self.reads: list[str] = []


@pytest.fixture
def unreadable_own_rows(monkeypatch, store):
    """Reading a user's own AI row raises (as when the database is down); ``.reads`` lists the asked ids."""
    from flowgate.ai.providers.repository import ai_providers

    fake = UnreadableOwnRows()

    def get_user_row(provider_id):
        fake.reads.append(provider_id)
        raise RuntimeError("db down")

    monkeypatch.setattr(ai_providers, "get_user_row", get_user_row)
    return fake
