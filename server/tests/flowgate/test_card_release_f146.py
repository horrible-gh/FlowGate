"""F146: a started card nothing works on goes back to pending instead of blocking the Flow.

- 폐기 취소 (``discard.write`` off): the card whose discard is cancelled goes back to pending with its attempt
  invalidated, and so do the unfinished cards below it; a done card below it stays done; a card something still works
  on keeps its state.
- The run (precheck, draft confirmation, command): a definition refused only for such a card
  (``graph_anchor_closed`` / ``graph_node_protected``) is not refused — the card goes back to pending and the run goes
  on. The precheck never writes. A done card refuses as before (a confirm card: ``test_revision_adoption_live_cards``).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # server/tests: the gate intake harness

from test_fg_card_settings import (  # noqa: E402,F401 — fixtures used by name
    FA, _h, _sql, db_path, edge, env, legacy_cards, node, put_draft)
from test_fg_gate_intake_0085 import (  # noqa: E402,F401
    LEE, _confirmed, _linear, _start, _states, product)
from test_graph_lines_f116_2 import (  # noqa: E402,F401
    _agent_pepper, _draft, _error, _group, _save, _three)

from flowgate.flow.card.settings import repository  # noqa: E402
from flowgate.flow.graph.run import discard, release  # noqa: E402
from flowgate.flow.graph.store import run_store  # noqa: E402


def _started(env, key, status):
    """The card as a run left it: ``status`` with an active attempt and nothing working on it."""
    run_id = run_store.current_run(FA)["run_id"]
    _sql(env["db"], "UPDATE graph_node_runs SET status = ? WHERE node_key = ?", (status, key))
    _sql(env["db"], "UPDATE graph_node_attempts SET status = 'ended', active_node_key = NULL WHERE node_key = ?", (key,))
    _sql(env["db"], "INSERT INTO graph_node_attempts "
         "(attempt_id,run_id,node_key,revision_no,status,active_node_key,created_at) VALUES (?,?,?,1,'active',?,'t')",
         ("att_" + key, run_id, key, key))
    _sql(env["db"], "UPDATE graph_runs SET status = 'idle', idle_reason = 'waiting'")


def _attempt(env, key):
    rows = _sql(env["db"], "SELECT status, invalidated_reason FROM graph_node_attempts WHERE attempt_id = ?",
                ("att_" + key,))
    return (rows[0]["status"], rows[0]["invalidated_reason"])


def _adoption(env):
    res = env["client"].get(f"/api/v1/flows/{FA}/runs/revision-adoption", headers=_h())
    assert res.status_code == 200, res.text
    return res.json()


def _confirm(env):
    draft = _draft()
    return env["client"].post(f"/api/v1/flows/{FA}/graph/revisions",
                              json={"draft_version": draft["draft_version"], "base_revision_no": 1}, headers=_h())


# ── 폐기 취소 ────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("status", ["open", "review"])
def test_a_cancelled_discard_puts_the_card_back_to_pending_and_it_closes_nothing(product, status):
    k = _three(product)
    _started(product, k[3], status)
    assert discard.write(_group(), k[3], True, None, "u_kim")["discarded"] is True
    assert _states(product)[k[3]] == status                     # a discard leaves the node run as it was
    answer = discard.write(_group(), k[3], False, None, "u_kim")
    assert (answer["changed"], answer["discarded"]) == (True, False)
    assert _states(product)[k[3]] == "pending"                  # 폐기 취소: back to pending, opened again in its turn
    assert _attempt(product, k[3]) == ("invalidated", release.REASON_DISCARD)
    # nothing is closed by it any more: 2 takes a new card, and 3 takes its input from another card
    res = _save(product, [node("tmp_new", "T")], [edge("tmp_en", k[2], "tmp_new")])
    assert res.status_code == 200, res.text
    from flowgate.flow.graph.run import editing
    draft = _draft()
    new = next(e["target"] for e in draft["edges"] if e["source"] == k[2] and e["target"] != k[3])
    moved = [e for e in draft["edges"] if e["target"] != k[3]] + [
        {"edge_id": "ge_moved", "source": new, "target": k[3], "condition": None}]
    editing.protect_definition(FA, draft["nodes"], moved)       # no graph_node_protected


@pytest.mark.parametrize("below,after", [("open", "pending"), ("review", "pending"), ("done", "done")])
def test_a_cancelled_discard_puts_back_the_unfinished_cards_below_it_and_leaves_a_done_one(product, below, after):
    k = _three(product)
    _sql(product["db"], "UPDATE graph_node_runs SET status = 'pending' WHERE node_key = ?", (k[2],))
    _started(product, k[2], "open")
    repository.put(FA, k[2], discard.FIELD, True, "u_kim")      # 2 discarded; 3 started while it was
    if below == "done":
        _sql(product["db"], "UPDATE graph_node_runs SET status = 'done' WHERE node_key = ?", (k[3],))
    else:
        _started(product, k[3], below)
    discard.write(_group(), k[2], False, None, "u_kim")
    states = _states(product)
    assert (states[k[1]], states[k[2]], states[k[3]]) == ("done", "pending", after)
    assert _attempt(product, k[2]) == ("invalidated", release.REASON_DISCARD)
    if below != "done":
        assert _attempt(product, k[3]) == ("invalidated", release.REASON_DISCARD)


def test_a_cancelled_discard_leaves_a_card_something_still_works_on(product, monkeypatch):
    k = _three(product)
    _started(product, k[3], "open")
    repository.put(FA, k[3], discard.FIELD, True, "u_kim")
    monkeypatch.setattr(release, "releasable", lambda *_a, **_k: frozenset())
    assert discard.write(_group(), k[3], False, None, "u_kim")["discarded"] is False
    assert _states(product)[k[3]] == "open"
    assert _attempt(product, k[3]) == ("active", None)


def test_only_a_card_nothing_works_on_is_releasable(product):
    k = _three(product)
    run = run_store.current_run(FA)
    assert release.releasable(FA, run) == frozenset()           # done / pending cards only
    _started(product, k[3], "open")
    run = run_store.current_run(FA)
    assert release.releasable(FA, run) == frozenset({k[3]})
    assert release.releasable(FA, {**run, "status": "running"}) == frozenset()
    assert release.releasable(FA, {**run, "status": "running"}, run_statuses=release.UNLOCKED) == frozenset({k[3]})
    _sql(product["db"], "UPDATE graph_node_attempts SET integration_status = 'integrating' WHERE attempt_id = ?",
         ("att_" + k[3],))
    assert release.releasable(FA, run) == frozenset()           # its result is being merged
    assert release.downstream(FA, run, k[1]) == {k[2], k[3]}
    assert release.downstream(FA, run, k[3]) == set()


# ── the run ──────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("status", ["open", "review"])
def test_the_run_puts_a_started_card_back_instead_of_refusing_the_confirmation(product, status):
    """The F143 case: a card drawn after 2 while 3 waited, then 3 looks started with nobody working on it."""
    k = _three(product)
    res = _save(product, [node("tmp_new", "T")], [edge("tmp_en", k[2], "tmp_new")])
    assert res.status_code == 200, res.text
    _started(product, k[3], status)
    assessed = _adoption(product)
    assert (assessed["adoptable"], assessed["target"]) == (True, "draft")
    assert _states(product)[k[3]] == status                     # the precheck never writes
    assert _attempt(product, k[3]) == ("active", None)
    res = _confirm(product)
    assert res.status_code == 201, res.text
    assert _states(product)[k[3]] == "pending"
    assert _attempt(product, k[3]) == ("invalidated", release.REASON_DEFINITION)
    res = product["client"].post(f"/api/v1/flows/{FA}/runs", json={"mode": "full"}, headers=_h())
    assert res.status_code == 201, res.text
    assert res.json()["run"]["revision_no"] == 2


def test_the_command_puts_a_started_card_back_when_the_revision_was_confirmed_before_it_started(product):
    k = _three(product)
    res = _save(product, [node("tmp_new", "T")], [edge("tmp_en", k[2], "tmp_new")])
    assert res.status_code == 200, res.text
    assert _confirm(product).status_code == 201                 # 3 still waits: nothing to put back
    assert _states(product)[k[3]] == "pending"
    _started(product, k[3], "open")
    assessed = _adoption(product)
    assert (assessed["adoptable"], assessed["target"]) == (True, "revision")
    assert _attempt(product, k[3]) == ("active", None)          # the precheck never writes
    res = product["client"].post(f"/api/v1/flows/{FA}/runs", json={"mode": "full"}, headers=_h())
    assert res.status_code == 201, res.text
    assert res.json()["run"]["revision_no"] == 2
    assert _attempt(product, k[3]) == ("invalidated", release.REASON_DEFINITION)


def test_a_done_card_still_refuses_the_run(product):
    k = _three(product)
    res = _save(product, [node("tmp_new", "T")], [edge("tmp_en", k[2], "tmp_new")])
    assert res.status_code == 200, res.text
    _sql(product["db"], "UPDATE graph_node_runs SET status = 'done' WHERE node_key = ?", (k[3],))
    assessed = _adoption(product)
    assert (assessed["adoptable"], assessed["error"]["code"]) == (False, "graph_anchor_closed")
    _error(_confirm(product), 409, "graph_anchor_closed")
    assert _states(product)[k[3]] == "done"


def test_the_draft_save_still_refuses_a_started_card(product):
    """Only the run puts a card back; the Canvas save keeps its rule (a save is not a run command)."""
    k = _three(product)
    _started(product, k[3], "open")
    err = _error(_save(product, [node("tmp_new", "T")], [edge("tmp_en", k[2], "tmp_new")]), 409, "graph_anchor_closed")
    assert err["params"]["blocked"][0]["started_next_node_keys"] == [k[3]]
    assert _states(product)[k[3]] == "open"
