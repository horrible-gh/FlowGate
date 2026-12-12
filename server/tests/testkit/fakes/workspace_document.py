"""Stand-ins for the document tests: a second writer that races the status compare-and-swap, and an AI run that owns the Flow.

``transition_state`` reads the status, then swaps it only when the stored status is still the one
it read. A real race needs two requests at once; ``racing_writer`` makes the other request win at
exactly that point, so the lost swap and its 409 are deterministic.
"""
from __future__ import annotations

import pytest


class RacingWriter:
    """Arm it with the status another request writes first."""

    def __init__(self) -> None:
        self.winner: str | None = None

    def wins_next_transition(self, status: str) -> None:
        self.winner = status


@pytest.fixture
def racing_writer(store):
    racer = RacingWriter()
    original = store.update_cas

    def update_cas(table, row_id, id_col, expected_col, expected_val, updates):
        if racer.winner is not None and table == "documents" and expected_col == "status":
            winner, racer.winner = racer.winner, None
            original(table, row_id, id_col, expected_col, expected_val, {"status": winner})
        return original(table, row_id, id_col, expected_col, expected_val, updates)

    store.update_cas = update_cas
    try:
        yield racer
    finally:
        vars(store).pop("update_cas", None)


@pytest.fixture
def ai_running(flow):
    """``ai_running()`` makes an AI run own the Flow: a person's changes to its documents answer 423.

    Call it inside the test body. The lease store keeps its rows per test phase (it clears them when
    ``PYTEST_CURRENT_TEST`` changes from setup to call), so a lease taken in fixture setup is gone by the request.
    """
    from flowgate.ai.invoke.repository import group_ai_leases

    taken = []

    def hold():
        lease = group_ai_leases.acquire(group_id=flow["group_id"], project_id=flow["project_id"], run_id="run-owner",
                                        chain_id=None, action_scope="edit", worker_identity=None)
        assert lease["run_id"] == "run-owner"
        taken.append(lease)
        return lease

    try:
        yield hold
    finally:
        for lease in taken:
            group_ai_leases.release(lease["group_id"], lease["run_id"])
