"""F137: a discarded card's active attempt holds back neither the Flow archive nor the end cleanup.

A card that failed or was rejected keeps its attempt active (only done / gate_rejected end one), so before the fix a
Flow blocked by such a card stayed ``work_unfinished`` even after the card was discarded. Shared fixtures remain in
test_flow_archive_v02test_0002.py.
"""
from __future__ import annotations

import json

from tests.modules.flow_gate.test_flow_archive_v02test_0002 import FLOW, call, env, pytest, seed_decision, seed_run, sql  # noqa: F401


def _attempt(env, node_key, ident=None, run_id="current"):
    sql(env, "INSERT INTO graph_node_attempts(attempt_id, run_id, node_key, revision_no, status, active_node_key, "
             "created_at) VALUES (?, ?, ?, 1, 'active', ?, '2026-01-02')",
        [ident or "att-" + node_key, run_id, node_key, node_key])


def _discard(env, node_key, on=True):
    if on:
        sql(env, "INSERT INTO graph_node_settings(group_id, node_key, field, value_json, updated_at, updated_by) "
                 "VALUES (?, ?, 'discarded', ?, '2026-01-02', 'reader')", [FLOW, node_key, json.dumps(True)])
    else:
        sql(env, "DELETE FROM graph_node_settings WHERE group_id = ? AND node_key = ? AND field = 'discarded'",
            [FLOW, node_key])


def test_discarding_the_blocked_card_lets_the_flow_archive_and_cancelling_blocks_it_again(env):
    seed_run(env, reason="needs_intervention")
    _attempt(env, "blocked")
    view = call(env)
    assert view["eligible"] is False and view["reason"] == "work_unfinished"
    assert call(env, "post", expected=409)["error"]["code"] == "work_unfinished"

    _discard(env, "blocked")
    view = call(env)
    assert view["eligible"] is True and view["reason"] is None
    assert call(env, "post")["archived"] is True
    assert call(env, "post", "restore")["archived"] is False

    _discard(env, "blocked", on=False)
    assert call(env)["reason"] == "work_unfinished"


def test_another_live_attempt_still_blocks_the_archive(env):
    seed_run(env, reason="needs_intervention")
    _attempt(env, "blocked")
    _attempt(env, "other")
    _discard(env, "blocked")
    assert call(env)["reason"] == "work_unfinished"


def test_a_discarded_card_on_its_own_still_waits_for_its_ending_execution(env, monkeypatch):
    from flowgate.flow.graph.run.execution import store as execution_store
    seed_run(env, reason="needs_intervention")
    _attempt(env, "blocked")
    _discard(env, "blocked")
    monkeypatch.setattr(execution_store, "working", lambda _: True)
    assert call(env)["reason"] == "work_unfinished"


def test_the_end_cleanup_is_not_held_back_by_a_discarded_card(env):
    from flowgate.delivery.gate.decisions.publish import cleanup
    seed_run(env)
    seed_decision(env)
    _attempt(env, "blocked")
    assert cleanup.blocker(FLOW, "current") == "work_unfinished"
    _discard(env, "blocked")
    assert cleanup.blocker(FLOW, "current") is None
