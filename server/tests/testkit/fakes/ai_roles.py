"""Stand-ins for the AI role tests: Flow cards that count as running, a server without the first setup table,
and an account whose other first setup is still being saved.

Only this module swaps server attributes for these tests; ``tests/ai/roles/conftest.py`` imports the fixtures.

- ``running_cards``: ``running_cards.mark(*node_keys)`` makes those cards count as running (a real running card
  needs a Graph run with an executing attempt); every other card keeps its real state.
- ``first_setup_off``: migration 166 (the table of recorded setup requests) is not applied.
- ``busy_account``: ``busy_account(user)`` holds the account's first-setup lock, and a request waits only a moment for it.
"""
from __future__ import annotations

import pytest


class RunningCards:
    def __init__(self):
        self.keys: set[str] = set()

    def mark(self, *node_keys: str) -> None:
        self.keys.update(node_keys)

    def clear(self) -> None:
        self.keys.clear()


@pytest.fixture
def running_cards(monkeypatch) -> RunningCards:
    from flowgate.flow.card.settings.runtime import run_reads

    running, real = RunningCards(), run_reads.node_running
    monkeypatch.setattr(run_reads, "node_running",
                        lambda flow_id, node_key: node_key in running.keys or real(flow_id, node_key))
    return running


@pytest.fixture
def first_setup_off(monkeypatch) -> None:
    from flowgate.ai.roles import role_store

    monkeypatch.setattr(role_store, "setup_requests_available", lambda: False)


@pytest.fixture
def busy_account(monkeypatch):
    from flowgate.ai.roles import first_setup

    monkeypatch.setattr(first_setup, "ACCOUNT_LOCK_WAIT_SEC", 0.05)
    held = []

    def hold(user: dict) -> None:
        lock = first_setup._account_lock(user["user_id"])
        assert lock.acquire(timeout=5)
        held.append(lock)

    yield hold
    for lock in held:
        lock.release()


@pytest.fixture
def roles_off(monkeypatch) -> None:
    """The role tables are missing (migration 163 not applied)."""
    from flowgate.ai.roles import role_store

    monkeypatch.setattr(role_store, "available", lambda: False)


@pytest.fixture
def roles_unreadable(monkeypatch) -> None:
    """The role store cannot be read; the failure text carries a private detail the routes must not show."""
    from flowgate.ai.roles import role_store

    def broken(*args, **kwargs):
        raise RuntimeError("private store detail")

    monkeypatch.setattr(role_store, "available", broken)


@pytest.fixture
def account_save_fails(monkeypatch) -> None:
    """Writing the account role defaults fails."""
    from flowgate.ai.roles import role_store

    def broken(*args, **kwargs):
        raise RuntimeError("private store detail")

    monkeypatch.setattr(role_store, "save_account_roles", broken)


@pytest.fixture
def store_write_fails(monkeypatch):
    """``store_write_fails("write_slot")`` makes that role store write raise (the failure text carries a private
    detail the routes must not show) and returns the function that puts the real write back; every other store
    function keeps working."""
    from flowgate.ai.roles import role_store

    def fail(name: str):
        real = getattr(role_store, name)

        def broken(*args, **kwargs):
            raise RuntimeError("private store detail")

        monkeypatch.setattr(role_store, name, broken)
        return lambda: monkeypatch.setattr(role_store, name, real)

    return fail
