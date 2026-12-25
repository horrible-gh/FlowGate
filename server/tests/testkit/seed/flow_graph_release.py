"""Run states of a Graph run that the tests cannot reach through the run itself: cards that ran to the end, a card
left started with nothing working on it, an attempt whose result is being merged.

    from testkit.seed import flow_graph_release as states
    states.ran(run_id, [root_key, first_key])          # those done, the rest pending, the run idle
    attempt_id = states.started(run_id, second_key)   # open, an active attempt, nothing working on it

The rows are written straight into the run tables, as the other seed modules write the rows no service makes.
"""
from __future__ import annotations

import itertools

_numbers = itertools.count(1)


def _store():
    from flowgate.infra.db.connection import get_store

    return get_store()


def ran(run_id: str, done_keys) -> None:
    """The run's history as a test input: ``done_keys`` done, every other card pending, no attempt live, the run idle
    (``completed``)."""
    store = _store()
    store._execute("UPDATE graph_node_runs SET status = 'pending' WHERE run_id = ?", [run_id])
    for key in done_keys:
        set_status(run_id, key, "done")
    store._execute("UPDATE graph_node_attempts SET status = 'ended', active_node_key = NULL WHERE run_id = ?", [run_id])
    store._execute("UPDATE graph_runs SET status = 'idle', idle_reason = 'completed' WHERE run_id = ?", [run_id])


def set_status(run_id: str, node_key: str, status: str) -> None:
    """The node run of ``node_key`` in ``status`` (nothing else changes)."""
    _store()._execute("UPDATE graph_node_runs SET status = ? WHERE run_id = ? AND node_key = ?",
                      [status, run_id, node_key])


def left_over(run_id: str, node_key: str, status: str) -> None:
    """A node run in ``status`` for a card the run has none of: the card ran before its arrows were cut."""
    from flowgate.infra.db.connection import now_iso

    _store()._execute("INSERT INTO graph_node_runs (run_id, node_key, status, root_bound, updated_at) "
                      "VALUES (?, ?, ?, 0, ?)", [run_id, node_key, status, now_iso()])


def started(run_id: str, node_key: str, status: str = "open") -> str:
    """The card as a run leaves it when its work stopped: ``status`` (open / review) with one active attempt and no
    execution; the run idle (``waiting``). Returns the attempt id."""
    from flowgate.infra.db.connection import now_iso

    store = _store()
    run = store._fetch_one("SELECT revision_no FROM graph_runs WHERE run_id = ?", [run_id])
    set_status(run_id, node_key, status)
    store._execute("UPDATE graph_node_attempts SET status = 'ended', active_node_key = NULL "
                   "WHERE run_id = ? AND node_key = ?", [run_id, node_key])
    attempt_id = f"att_started_{next(_numbers)}"
    store._execute("INSERT INTO graph_node_attempts (attempt_id, run_id, node_key, revision_no, status, "
                   "active_node_key, created_at) VALUES (?, ?, ?, ?, 'active', ?, ?)",
                   [attempt_id, run_id, node_key, int(run["revision_no"]), node_key, now_iso()])
    store._execute("UPDATE graph_runs SET status = 'idle', idle_reason = 'waiting' WHERE run_id = ?", [run_id])
    return attempt_id


def held(run_id: str, status: str) -> None:
    """The run in ``status`` (running / paused) with nothing else changed."""
    _store()._execute("UPDATE graph_runs SET status = ?, idle_reason = NULL WHERE run_id = ?", [status, run_id])


def merging(attempt_id: str) -> None:
    """The attempt's result is being merged (``integration_status`` integrating)."""
    _store()._execute("UPDATE graph_node_attempts SET integration_status = 'integrating' WHERE attempt_id = ?",
                      [attempt_id])


def attempt(attempt_id: str) -> tuple:
    """``(status, invalidated_reason)`` of the attempt."""
    row = _store()._fetch_one("SELECT status, invalidated_reason FROM graph_node_attempts WHERE attempt_id = ?",
                              [attempt_id])
    return (row["status"], row["invalidated_reason"])
