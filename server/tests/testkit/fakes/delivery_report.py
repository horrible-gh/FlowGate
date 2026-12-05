"""Stand-ins for the delivery/report tests: a store read that fails, a Self-check run another writer fenced first."""
from __future__ import annotations

import pytest


@pytest.fixture
def reflection_attempts_unreadable():
    """The Graph's attempts of a card cannot be read, so the card's commits cannot be checked."""
    from flowgate.delivery.report.reflection import store

    original = store.card_attempt_commits

    def unreadable(group_id, node_key):
        raise RuntimeError("attempts unreadable")

    store.card_attempt_commits = unreadable
    try:
        yield
    finally:
        store.card_attempt_commits = original


@pytest.fixture
def reverify_lost_race():
    """Another writer fences a protected Self-check run just before the re-verification's own fence.

    The other writer moves the run ``incomplete -> recovering`` (what a restart recovery or a gate pass does), so
    the re-verification's compare-and-swap finds nothing to move and the run stays in the other writer's hands.
    """
    from flowgate.delivery.report.repository import tr_self_check_runs as runs

    original = runs.retry_recovery_incomplete

    def lost(run_id):
        original(run_id)
        return original(run_id)

    runs.retry_recovery_incomplete = lost
    try:
        yield
    finally:
        runs.retry_recovery_incomplete = original
