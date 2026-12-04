"""F116-2 lines and placement rules: the line computation, the join rule, the card attach rule, the line API.

Pure line computation (``line_model``) first, then the real routes and chat service on the SQLite harness of
``test_fg_card_settings`` with the product policies (``test_fg_gate_intake_0085.product``). Run states are set with SQL
only where a run's history is the test's input (every card of the six-card Flow done, a confirm card rejected before
rejecting one was removed); the rejected confirm card is put back with the real Time Machine route.

The shared ``put_draft`` helper seeds Flows as drawn before the join rule; every save these tests judge goes through
the person's real Canvas route (``_save``, ``_resave``) or the chat's ``service.place`` with the rule on.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # server/tests: the gate intake harness

from test_fg_card_settings import (  # noqa: E402,F401 — fixtures used by name
    FA, _h, _sql, db_path, edge, env, legacy_cards, node, put_draft)
from test_fg_gate_intake_0085 import (  # noqa: E402,F401
    LEE, _confirmed, _linear, _start, _states, product)

from flowgate.flow.graph.engine.errors import GraphApiError  # noqa: E402
from flowgate.flow.graph.model import line_model as lm  # noqa: E402


@pytest.fixture(autouse=True)
def _agent_pepper(monkeypatch):
    """The product paths these tests drive may set the agent pepper id; keep the process value as it was."""
    monkeypatch.setenv("FLOWGATE_AGENT_PEPPER_ID", os.environ.get("FLOWGATE_AGENT_PEPPER_ID", "primary"))


def N(*keys, join=()):
    return [{"node_key": k, "node_type": "join" if k in join else "document"} for k in keys]


def E(*pairs):
    return [{"edge_id": f"e{i}", "source": s, "target": t} for i, (s, t) in enumerate(pairs)]


def link(a, b):
    return {"source": a, "target": b}


# ── line computation (requirement 3.1) ───────────────────────────────────────────────────────────────────────────────

def test_start_card_is_line_one_and_a_single_arrow_keeps_the_line():
    got = lm.compute(N("R", "A", "B", "X"), E(("R", "A"), ("A", "B")))
    assert got.line_of == {"R": 1, "A": 1, "B": 1, "X": None}
    assert got.heads == {1: "R"}
    assert lm.compute(N("R"), []).line_of == {"R": 1}
    assert (lm.line_suffix(1), lm.line_suffix(2), lm.line_suffix(12)) == (None, "_02", "_12")


@pytest.mark.parametrize("order", [("A", "B", "C", "D"), ("A", "B", "D", "C"), ("D", "C", "B", "A"),
                                   ("C", "A", "D", "B")])
def test_new_lines_are_numbered_in_arrow_order_whatever_the_stored_card_order(order):
    nodes = N(*order, "C2", "D2")
    got = lm.compute(nodes, E(("A", "B"), ("A", "C"), ("A", "D"), ("C", "C2"), ("D", "D2")))
    assert got.line_of == {"A": 1, "B": 1, "C": 2, "D": 3, "C2": 2, "D2": 3}
    # the arrows decide: connect A -> D before A -> C and the two numbers swap
    swapped = lm.compute(nodes, E(("A", "B"), ("A", "D"), ("A", "C"), ("C", "C2"), ("D", "D2")))
    assert (swapped.line_of["D"], swapped.line_of["C"]) == (2, 3)


def test_branches_of_branches_are_numbered_as_the_arrows_reach_them():
    edges = E(("A", "B"), ("A", "C"), ("B", "B1"), ("B", "B2"), ("C", "C1"), ("C", "C2"))
    for nodes in (N("A", "B", "C", "B1", "B2", "C1", "C2"), N("C2", "C1", "B2", "B1", "C", "B", "A")):
        got = lm.compute(nodes, edges)
        assert got.line_of == {"A": 1, "B": 1, "C": 2, "B1": 1, "B2": 3, "C1": 2, "C2": 4}


def test_continue_the_line_renumbers_unpinned_lines_and_never_a_pinned_one():
    nodes = N("A", "B", "C", "D", "B1", "C1", "D1")
    edges = E(("A", "B"), ("A", "C"), ("A", "D"), ("B", "B1"), ("C", "C1"), ("D", "D1"))
    assert [lm.compute(nodes, edges).line_of[k] for k in "BCD"] == [1, 2, 3]
    moved = lm.compute(nodes, edges, {"A": "C"})
    assert [moved.line_of[k] for k in "BCD"] == [2, 1, 3] and moved.line_of["C1"] == 1
    assert moved.mainlines == {"A": "C"}
    # D's line got its branch as _03 (pinned): moving the line again renumbers the others, never D
    again = lm.compute(nodes, edges, {"A": "D"}, {3: "D"})
    assert (again.line_of["D"], again.line_of["D1"], again.line_of["B"], again.line_of["C"]) == (3, 3, 2, 4)
    assert not again.continues("A", "D")
    # a stale choice (its arrow gone) falls back to the arrow connected first
    assert lm.compute(nodes, edges, {"A": "gone"}).line_of["B"] == 1
    # a pinned number is never handed to another line, also after its card is removed
    gone = lm.compute(N("A", "B", "C", "B1", "C1"), E(("A", "B"), ("A", "C"), ("B", "B1"), ("C", "C1")), {}, {2: "D"})
    assert gone.line_of["C"] == 3


def test_an_arrow_into_a_card_pinned_on_another_line_never_continues_the_line():
    # B got its branch as _02 while A -> C continued the line; then A -> B is the default arrow again
    got = lm.compute(N("A", "B", "C"), E(("A", "B"), ("A", "C")), {}, {2: "B"})
    assert got.line_of == {"A": 1, "B": 2, "C": 3}
    assert got.mainlines == {"A": "B"}
    assert not got.continues("A", "B") and not got.continues("A", "C")
    assert got.node_block("B") == {"line_no": 2, "suffix": "_02", "head": True, "pinned": True}


def test_a_plain_card_fed_by_two_lines_is_a_violation_and_a_join_card_is_not():
    edges = E(("R", "A"), ("R", "B"), ("A", "C"), ("B", "C"), ("C", "D"))
    plain = lm.compute(N("R", "A", "B", "C", "D"), edges)
    assert plain.violations == [{"node_key": "C", "lines": [1, 2], "edge_ids": ["e2", "e3"]}]
    assert (plain.line_of["C"], plain.line_of["D"]) == (1, 1)
    joined = lm.compute(N("R", "A", "B", "C", "D", join=("C",)), edges)
    assert joined.violations == [] and joined.line_of["C"] == 1
    # a violation already there with no new arrow into it stays allowed; a new arrow into it does not
    assert lm.new_violations(plain, plain, set()) == []
    assert lm.new_violations(plain, plain, {("B", "C")}) == plain.violations
    before = lm.compute(N("R", "A", "B", "C", "D"), E(("R", "A"), ("R", "B"), ("A", "C"), ("C", "D")))
    assert [v["node_key"] for v in lm.new_violations(plain, before, {("B", "C")})] == ["C"]


def test_a_branch_arrow_straight_into_a_join_point_starts_its_own_line():
    # A -> B connected first, then B -> C and A -> C: A -> C starts line 2 although it lands where line 1 goes on
    edges = E(("A", "B"), ("B", "C"), ("A", "C"))
    got = lm.compute(N("A", "B", "C"), edges)
    assert got.line_of == {"A": 1, "B": 1, "C": 1}
    assert got.edge_line == {"e0": 1, "e1": 1, "e2": 2}
    assert got.continues("A", "B") and got.continues("B", "C") and not got.continues("A", "C")
    assert got.violations == [{"node_key": "C", "lines": [1, 2], "edge_ids": ["e1", "e2"]}]
    assert [(line["line_no"], line["head_node_key"], line["edge_ids"]) for line in got.as_wire()["lines"]] == [
        (1, "A", ["e0", "e1"]), (2, None, ["e2"])]
    before = lm.compute(N("A", "B", "C"), E(("A", "B"), ("B", "C")))
    assert [v["node_key"] for v in lm.new_violations(got, before, {("A", "C")})] == ["C"]
    joined = lm.compute(N("A", "B", "C", join=("C",)), edges)
    assert joined.violations == [] and joined.line_of["C"] == 1 and not joined.continues("A", "C")


def test_the_arrow_connected_first_comes_from_the_connection_order_never_the_listed_order():
    nodes = N("A", "B", "C", "D")
    listed = [{"edge_id": "eC", "source": "A", "target": "C"}, {"edge_id": "eB", "source": "A", "target": "B"},
              {"edge_id": "eD", "source": "A", "target": "D"}]
    got = lm.compute(nodes, listed, order={"eB": 1, "eC": 2, "eD": 3})
    assert got.line_of == {"A": 1, "B": 1, "C": 2, "D": 3} and got.mainlines == {"A": "B"}
    assert lm.compute(nodes, listed).line_of["C"] == 1          # the listed order alone would move the line to C
    # an arrow with no recorded sequence (the one a save connects) comes after every recorded one
    late = lm.compute(nodes, listed, order={"eD": 1, "eC": 2})
    assert (late.line_of["D"], late.line_of["C"], late.line_of["B"]) == (1, 2, 3)


def test_a_pinned_first_card_keeps_its_number_with_no_arrow_left():
    # A -> B and A -> C, C's line pinned as _02, then A -> C removed: C stays in the definition and keeps _02
    got = lm.compute(N("A", "B", "C", "X"), E(("A", "B")), {}, {2: "C"})
    assert got.line_of == {"A": 1, "B": 1, "C": 2, "X": None}
    assert got.node_block("C") == {"line_no": 2, "suffix": "_02", "head": True, "pinned": True}
    assert [(line["line_no"], line["head_node_key"], line["pinned"]) for line in got.as_wire()["lines"]] == [
        (1, "A", False), (2, "C", True)]
    later = lm.compute(N("A", "B", "C", "D"), E(("A", "B"), ("A", "D")), {}, {2: "C"})
    assert (later.line_of["C"], later.line_of["D"]) == (2, 3)    # a branch drawn later never takes the number


def test_the_join_card_type_is_saved_and_no_longer_held_by_the_validator():
    # F116-4 runs the join card: a draft save keeps it (no document type) and the validator holds nothing for it
    from flowgate.flow.graph.model import draft_request, graph_model, graph_validator
    assert graph_model.JOIN_NODE_TYPE in graph_model.NODE_TYPES
    req = draft_request.parse_draft({"draft_version": 0, "edges": [], "nodes": [
        {"node_key": None, "client_key": "tmp_j", "node_type": "join", "doc_type": None, "palette_item_id": None,
         "label": "Join", "assignee": None}]})
    assert req.errors == [] and req.nodes[0].node_type == "join" and req.nodes[0].doc_type is None
    g = graph_model.Graph(nodes=(graph_model.GraphNode("gn_j", "join", None, "Join"),), edges=())
    assert [i for i in graph_validator.structural_issues(g, {}) if i.get("structure") == "join_node"] == []
    assert graph_model.node_kind(g.nodes[0], lambda t: t) == "join"


# ── harness ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def _group():
    from flowgate.flow.graph.canvas import canvas as canvas_service
    return canvas_service.load_flow(FA)


def _draft():
    from flowgate.flow.graph.store import definition_store
    return definition_store.draft(FA)


def _latest():
    from flowgate.flow.graph.store import definition_store
    return definition_store.revision(FA, definition_store.latest_revision_no(FA))


def _save(env, nodes=(), edges=()):
    """A person's Canvas save through the real route: the current draft (else the latest revision) plus ``nodes`` and
    ``edges``. Returns the response; nothing is asserted."""
    from flowgate.interaction.chat.control.placement import _wire_node
    draft = _draft()
    record = draft or _latest()
    body = {"draft_version": draft["draft_version"] if draft else 0,
            "nodes": [_wire_node(n) for n in record["nodes"]] + list(nodes),
            "edges": [{"edge_id": e["edge_id"], "client_key": None, "source": e["source"], "target": e["target"],
                       "condition": e.get("condition")} for e in record["edges"]] + list(edges)}
    return env["client"].put(f"/api/v1/flows/{FA}/graph/draft", json=body, headers=_h())


def _error(res, status, code):
    assert res.status_code == status, res.text
    err = res.json()["error"]
    assert err["code"] == code, res.text
    return err


def _ran(env, keys, run=None):
    """The run's history as the test's input: ``keys`` done, every other card pending, the run idle (no attempt live)."""
    _sql(env["db"], "UPDATE graph_node_runs SET status = 'pending'")
    for key in keys:
        _sql(env["db"], "UPDATE graph_node_runs SET status = 'done' WHERE node_key = ?", (key,))
    _sql(env["db"], "UPDATE graph_node_attempts SET status = 'ended'")
    _sql(env["db"], "UPDATE graph_runs SET status = 'idle', idle_reason = 'completed'")


def _six(env):
    """1 -> 2 -> 3 and 1 -> 4 -> 5 -> 6, confirmed and run: every card done, the run idle. -> {1..6: node key}"""
    nodes = [node("tmp_1", "R")] + [node(f"tmp_{i}", "T", assignee=LEE) for i in range(2, 7)]
    edges = [edge("tmp_a", "tmp_1", "tmp_2"), edge("tmp_b", "tmp_2", "tmp_3"), edge("tmp_c", "tmp_1", "tmp_4"),
             edge("tmp_d", "tmp_4", "tmp_5"), edge("tmp_e", "tmp_5", "tmp_6")]
    keys = _confirmed(env, nodes, edges)
    k = {i: keys[f"tmp_{i}"] for i in range(1, 7)}
    _start(env)
    _ran(env, k.values())
    return k


def _three(env):
    """1 -> 2 -> 3 confirmed and run: 1 and 2 done, 3 not started, the run idle."""
    keys = _confirmed(env, [node("tmp_1", "R"), node("tmp_2", "T", assignee=LEE), node("tmp_3", "T", assignee=LEE)],
                      [edge("tmp_a", "tmp_1", "tmp_2"), edge("tmp_b", "tmp_2", "tmp_3")])
    k = {i: keys[f"tmp_{i}"] for i in range(1, 4)}
    _start(env)
    _ran(env, (k[1], k[2]))
    return k


def _resave(env, edges):
    """A person's Canvas save of the current draft's cards with exactly ``edges`` (stored edge dicts, in this order)."""
    from flowgate.interaction.chat.control.placement import _wire_node
    draft = _draft()
    body = {"draft_version": draft["draft_version"], "nodes": [_wire_node(n) for n in draft["nodes"]],
            "edges": [{"edge_id": e["edge_id"], "client_key": None, "source": e["source"], "target": e["target"],
                       "condition": e.get("condition")} for e in edges]}
    return env["client"].put(f"/api/v1/flows/{FA}/graph/draft", json=body, headers=_h())


def _canvas(env):
    """The draft Canvas: (body, {node_key: line number}, {(source, target): (arrow's line, continues_line)})."""
    res = env["client"].get(f"/api/v1/flows/{FA}/canvas?view=draft", headers=_h())
    assert res.status_code == 200, res.text
    body = res.json()
    lines = {n["node_key"]: (n["line"] or {}).get("line_no") for n in body["nodes"]}
    arrows = {(e["source"], e["target"]): (e["line_no"], e["continues_line"]) for e in body["edges"]
              if e.get("edge_class") == "execution"}
    return body, lines, arrows


# ── card attach rule (requirement 3.5, completion 7) ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("anchor", [1, 2, 4, 5])
def test_a_person_cannot_attach_after_a_card_whose_next_card_ran_and_is_told_3_and_6(product, anchor):
    k = _six(product)
    err = _error(_save(product, [node("tmp_new", "T")], [edge("tmp_en", k[anchor], "tmp_new")]),
                 409, "graph_anchor_closed")
    assert err["params"]["node_keys"] == [k[anchor]] and err["params"]["actor"] == "human"
    assert err["params"]["attachable_node_keys"] == [k[3], k[6]]
    assert [c["ref"] for c in err["params"]["attachable_cards"]] == ["#3", "#6"]
    assert err["message"] == "이 카드는 다음 카드가 이미 실행돼서 붙일 수 없습니다. 붙일 수 있는 카드: #3, #6"
    assert _draft() is None


@pytest.mark.parametrize("end", [3, 6])
def test_each_line_end_takes_one_card_then_several_and_existing_arrows_are_never_judged(product, end):
    k = _six(product)
    res = _save(product)                                   # the same definition: no new arrow, nothing to judge
    assert res.status_code == 200, res.text
    res = _save(product, [node("tmp_x", "T")], [edge("tmp_e1", k[end], "tmp_x")])
    assert res.status_code == 200, res.text                # one card
    res = _save(product, [node("tmp_y", "T"), node("tmp_z", "T")],
                [edge("tmp_e2", k[end], "tmp_y"), edge("tmp_e3", k[end], "tmp_z")])
    assert res.status_code == 200, res.text                # several cards
    assert len([e for e in _draft()["edges"] if e["source"] == k[end]]) == 3


def test_the_chat_is_refused_after_a_closed_card_by_after_or_by_a_branch_link_and_gets_3_and_6(product, legacy_cards):
    from flowgate.interaction.chat.control import service
    k = _six(product)

    def refused(body, anchor):
        with pytest.raises(GraphApiError) as caught:
            service.place(_group(), "u_kim", body)
        assert caught.value.code == "graph_anchor_closed"
        assert caught.value.params["actor"] == "ai" and caught.value.params["node_keys"] == [k[anchor]]
        assert caught.value.params["attachable_node_keys"] == [k[3], k[6]]
        assert [c["ref"] for c in caught.value.params["attachable_cards"]] == ["#3", "#6"]
        assert caught.value.message.endswith("Cards you can attach to: #3, #6")

    for anchor in (1, 2, 4, 5):
        refused({"cards": [{}], "after": k[anchor], "gate": False}, anchor)
        for end in (3, 6):                  # a branch link out of the closed card, the placement anchored on a line end
            refused({"cards": [{}, {}], "after": k[end], "gate": False,
                     "links": [link("$after", "card:0"), link(k[anchor], "card:1")]}, anchor)
    assert _draft() is None


SHAPES = {"one": (1, None), "chain": (2, [("$after", "card:0"), ("card:0", "card:1")]),
          "fan": (3, [("$after", "card:0"), ("$after", "card:1"), ("$after", "card:2")])}


@pytest.mark.parametrize("end", [3, 6])
@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_the_chat_attaches_one_or_several_cards_to_either_line_end(product, legacy_cards, end, shape):
    from flowgate.interaction.chat.control import service
    k = _six(product)
    count, links = SHAPES[shape]
    body = {"cards": [{} for _ in range(count)], "after": k[end], "gate": False}
    if links:
        body["links"] = [link(s, t) for s, t in links]
    placed = service.place(_group(), "u_kim", body)
    assert len(placed["cards"]) == count
    refs = {"$after": k[end], **{f"card:{i}": c["node_key"] for i, c in enumerate(placed["cards"])}}
    pairs = {(e["source"], e["target"]) for e in _draft()["edges"]}
    assert {(refs[s], refs[t]) for s, t in (links or [("$after", "card:0")])} <= pairs


def test_the_actor_constant_set_to_ai_only_lets_a_person_save_and_still_stops_the_ai(product, legacy_cards,
                                                                                      monkeypatch):
    from flowgate.flow.graph.run import editing
    from flowgate.interaction.chat.control import service
    monkeypatch.setattr(editing, "ANCHOR_RULE_ACTORS", frozenset({editing.AI}))
    k = _six(product)
    with pytest.raises(GraphApiError) as caught:
        service.place(_group(), "u_kim", {"cards": [{}], "after": k[2], "gate": False})
    assert caught.value.code == "graph_anchor_closed"
    res = _save(product, [node("tmp_new", "T")], [edge("tmp_en", k[2], "tmp_new")])
    assert res.status_code == 200, res.text


def test_a_done_card_takes_a_card_while_its_next_card_waits_but_confirming_after_it_finished_is_refused(product):
    """F146: a next card that only started (open / review, nothing working on it) is put back to pending by the run
    instead (``test_card_release_f146``); a next card that is done still refuses."""
    from flowgate.flow.graph.run import revision
    from flowgate.flow.graph.store import run_store
    k = _three(product)
    res = _save(product, [node("tmp_new", "T")], [edge("tmp_en", k[2], "tmp_new")])
    assert res.status_code == 200, res.text                     # 2 is done, 3 has not started: 2 takes the card
    _sql(product["db"], "UPDATE graph_node_runs SET status = 'done' WHERE node_key = ?", (k[3],))
    draft = _draft()
    res = product["client"].post(f"/api/v1/flows/{FA}/graph/revisions",
                                 json={"draft_version": draft["draft_version"], "base_revision_no": 1}, headers=_h())
    err = _error(res, 409, "graph_anchor_closed")
    assert err["params"]["node_keys"] == [k[2]]
    # the third check point: the run's adoption of a new definition refuses it as well
    with pytest.raises(GraphApiError) as caught:
        revision.check_revision_adoption(_group(), run_store.current_run(FA), draft, 2)
    assert caught.value.code == "graph_anchor_closed"


def test_a_rejected_confirm_card_closes_its_anchor_until_the_time_machine_puts_it_back(product):
    from flowgate.flow.graph.time_machine import routes
    product["client"].app.include_router(routes.router)
    g, t = _linear(product)                                     # R -> confirm -> T
    root = next(n["node_key"] for n in _latest()["nodes"] if n.get("doc_type") == "R")
    run_id = _start(product)["run_id"]
    # A confirm card can no longer be rejected (409 gate_reject_removed); a rejected one is stored history from before
    # that change, which the Time Machine still puts back. The row is set to that stored state; the rest is real.
    _sql(product["db"], "UPDATE graph_node_runs SET status = 'rejected' WHERE node_key = ?", (g,))
    _sql(product["db"], "UPDATE graph_node_attempts SET status = 'ended'")
    _sql(product["db"], "UPDATE graph_runs SET status = 'idle', idle_reason = 'waiting'")
    assert _states(product)[g] == "rejected"
    err = _error(_save(product, [node("tmp_new", "T")], [edge("tmp_en", root, "tmp_new")]), 409, "graph_anchor_closed")
    assert err["params"]["blocked"][0]["started_next_node_keys"] == [g]
    res = product["client"].post(f"/api/v1/runs/{run_id}/nodes/{g}/time-machine", json={}, headers=_h())
    assert res.status_code == 200, res.text
    assert _states(product)[g] == "pending"
    res = _save(product, [node("tmp_new", "T")], [edge("tmp_en", root, "tmp_new")])
    assert res.status_code == 200, res.text


@pytest.mark.parametrize("status", ["open", "review"])
def test_a_discarded_next_card_does_not_close_its_anchor_until_the_discard_is_cancelled(product, status):
    """F146: a discarded card is never waited for (F137); its node run keeps open / review, yet it closes no anchor at
    the draft save, the confirmation or the run's adoption. 폐기 취소 counts it as started again."""
    from flowgate.flow.card.settings import repository
    from flowgate.flow.graph.run import discard, revision
    from flowgate.flow.graph.store import run_store
    k = _three(product)
    _sql(product["db"], "UPDATE graph_node_runs SET status = ? WHERE node_key = ?", (status, k[3]))
    repository.put(FA, k[3], discard.FIELD, True, "u_kim")
    res = _save(product, [node("tmp_new", "T")], [edge("tmp_en", k[2], "tmp_new")])
    assert res.status_code == 200, res.text                     # the discarded 3 does not close 2
    draft = _draft()
    revision.check_revision_adoption(_group(), run_store.current_run(FA), draft, 2)
    repository.remove(FA, k[3], discard.FIELD)
    err = _error(_save(product, [node("tmp_new2", "T")], [edge("tmp_en2", k[2], "tmp_new2")]),
                 409, "graph_anchor_closed")
    assert err["params"]["node_keys"] == [k[2]]
    assert err["params"]["blocked"][0]["started_next_node_keys"] == [k[3]]
    repository.put(FA, k[3], discard.FIELD, True, "u_kim")
    res = product["client"].post(f"/api/v1/flows/{FA}/graph/revisions",
                                 json={"draft_version": draft["draft_version"], "base_revision_no": 1}, headers=_h())
    assert res.status_code in (200, 201), res.text


def test_a_flow_never_run_takes_cards_anywhere(product):
    keys = put_draft(product, FA, 0, [node("tmp_1", "R"), node("tmp_2", "T"), node("tmp_3", "T")],
                     [edge("tmp_a", "tmp_1", "tmp_2"), edge("tmp_b", "tmp_2", "tmp_3")])["key_map"]
    for i, anchor in enumerate(("tmp_1", "tmp_2")):
        res = _save(product, [node(f"tmp_n{i}", "T")], [edge(f"tmp_e{i}", keys[anchor], f"tmp_n{i}")])
        assert res.status_code == 200, res.text


# ── join rule (requirement 3.4, completion 3) and a Flow drawn before it ─────────────────────────────────────────────

def test_a_person_cannot_feed_a_plain_card_from_two_lines(product):
    keys = put_draft(product, FA, 0, [node("tmp_r", "R"), node("tmp_a", "T"), node("tmp_b", "T")],
                     [edge("tmp_1", "tmp_r", "tmp_a"), edge("tmp_2", "tmp_r", "tmp_b")])["key_map"]
    err = _error(_save(product, [node("tmp_c", "T")], [edge("tmp_3", keys["tmp_a"], "tmp_c"),
                                                       edge("tmp_4", keys["tmp_b"], "tmp_c")]),
                 422, "graph_join_card_required")
    assert err["message"] == "여러 라인의 화살표는 합류 카드만 받을 수 있습니다. 합류 카드를 넣으세요."
    assert err["params"]["refusals"][0]["lines"] == [1, 2]
    assert len(_draft()["nodes"]) == 3


def test_the_chat_cannot_join_two_lines_in_a_plain_card_and_nothing_is_written(product, legacy_cards):
    from flowgate.interaction.chat.control import service
    put_draft(product, FA, 0, [node("tmp_r", "R")])
    before = _draft()
    with pytest.raises(GraphApiError) as caught:
        service.place(_group(), "u_kim", {"cards": [{"label": "A"}, {"label": "B"}, {"label": "C"}], "links": [
            link("$after", "card:0"), link("$after", "card:1"), link("card:0", "card:2"), link("card:1", "card:2"),
            link("card:2", "$end")]})
    assert caught.value.code == "graph_join_card_required"
    assert "join card" in caught.value.message
    assert _draft() == before


def test_a_branch_arrow_into_where_its_line_goes_on_is_refused_for_a_person_and_the_ai(product, legacy_cards):
    from flowgate.interaction.chat.control import service
    keys = put_draft(product, FA, 0, [node("tmp_r", "R"), node("tmp_b", "T"), node("tmp_c", "T")],
                     [edge("tmp_1", "tmp_r", "tmp_b"), edge("tmp_2", "tmp_b", "tmp_c")])["key_map"]
    r, b, c = keys["tmp_r"], keys["tmp_b"], keys["tmp_c"]
    before = _draft()
    # the person: R -> C beside R -> B -> C; R -> C starts line 2 and the plain card C would take lines 1 and 2
    err = _error(_save(product, edges=[edge("tmp_3", r, c)]), 422, "graph_join_card_required")
    assert err["params"]["node_keys"] == [c]
    refusal = err["params"]["refusals"][0]
    assert refusal["lines"] == [1, 2]
    assert {(s["source"], s["line_no"], s["source_line_no"], s["new"]) for s in refusal["sources"]} == {
        (b, 1, 1, False), (r, 2, 1, True)}
    assert _draft() == before
    # the AI: a new card after C that B's second (branch) arrow reaches as well
    with pytest.raises(GraphApiError) as caught:
        service.place(_group(), "u_kim", {"cards": [{}], "after": c, "gate": False,
                                           "links": [link("$after", "card:0"), link(b, "card:0")]})
    assert caught.value.code == "graph_join_card_required"
    assert caught.value.params["refusals"][0]["lines"] == [1, 2]
    assert _draft() == before


def test_the_canvas_gives_a_branch_arrow_into_a_join_point_its_own_line(product):
    # drawn before the rule (seeded): R -> B, B -> C, then R -> C
    keys = put_draft(product, FA, 0, [node("tmp_r", "R"), node("tmp_b", "T"), node("tmp_c", "T")],
                     [edge("tmp_1", "tmp_r", "tmp_b"), edge("tmp_2", "tmp_b", "tmp_c"),
                      edge("tmp_3", "tmp_r", "tmp_c")])["key_map"]
    r, b, c = keys["tmp_r"], keys["tmp_b"], keys["tmp_c"]
    body, lines, arrows = _canvas(product)
    assert (lines[r], lines[b], lines[c]) == (1, 1, 1)
    assert arrows == {(r, b): (1, True), (b, c): (1, True), (r, c): (2, False)}
    shown = {n["node_key"]: n for n in body["nodes"]}
    assert shown[c]["join_card_needed"] is True and shown[b]["join_card_needed"] is False
    line_two = next(line for line in body["lines"]["lines"] if line["line_no"] == 2)
    assert line_two["head_node_key"] is None and line_two["edge_ids"] == [keys["tmp_3"]]
    assert [(v["node_key"], v["lines"]) for v in body["lines"]["violations"]] == [(c, [1, 2])]


def test_a_flow_drawn_before_the_join_rule_opens_saves_confirms_and_runs_with_the_rule_on(product):
    from flowgate.flow.graph.engine import graph_service
    from flowgate.flow.graph.model.draft_request import parse_draft
    body = {"draft_version": 0,
            "nodes": [node("tmp_r", "R"), node("tmp_a", "T", assignee=LEE), node("tmp_b", "T", assignee=LEE),
                      node("tmp_c", "T", assignee=LEE)],
            "edges": [edge("tmp_1", "tmp_r", "tmp_a"), edge("tmp_2", "tmp_r", "tmp_b"),
                      edge("tmp_3", "tmp_a", "tmp_c"), edge("tmp_4", "tmp_b", "tmp_c")]}
    # stored as before the rule: the internal draft writer (no placement path), so the plain card C joins two lines
    keys = graph_service.save_draft(_group(), "u_kim", parse_draft(body), None)["key_map"]
    a, b, c = keys["tmp_a"], keys["tmp_b"], keys["tmp_c"]
    canvas = product["client"].get(f"/api/v1/flows/{FA}/canvas?view=draft", headers=_h())
    assert canvas.status_code == 200, canvas.text
    shown = {n["node_key"]: n for n in canvas.json()["nodes"]}
    assert shown[c]["join_card_needed"] is True and shown[a]["join_card_needed"] is False
    assert [v["node_key"] for v in canvas.json()["lines"]["violations"]] == [c]
    assert _save(product).status_code == 200                                  # unchanged: saved as it is
    res = _save(product, [node("tmp_d", "T", assignee=LEE)], [edge("tmp_5", c, "tmp_d")])
    assert res.status_code == 200, res.text                                   # a card after the old join is fine
    err = _error(_save(product, [node("tmp_e", "T")], [edge("tmp_6", keys["tmp_r"], "tmp_e"),
                                                        edge("tmp_7", "tmp_e", c)]), 422, "graph_join_card_required")
    assert err["params"]["node_keys"] == [c]                                  # a new arrow into it is not
    res = product["client"].post(f"/api/v1/flows/{FA}/graph/revisions",
                                 json={"draft_version": _draft()["draft_version"]}, headers=_h())
    assert res.status_code == 201, res.text
    _start(product)
    states = _states(product)
    assert states[c] == "pending" and states[a] == states[b] == "open"


# ── "continue the line" API and the Canvas fields (completion 6, F116-5's input) ─────────────────────────────────────

def test_the_mainline_api_renumbers_unpinned_lines_and_the_canvas_marks_only_real_continuations(product):
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
    from flowgate.flow.graph.engine import line_service
    client = product["client"]
    keys = put_draft(product, FA, 0, [node("tmp_a", "R"), node("tmp_b", "T"), node("tmp_c", "T")],
                     [edge("tmp_1", "tmp_a", "tmp_b"), edge("tmp_2", "tmp_a", "tmp_c")])["key_map"]
    a, b, c = (keys[f"tmp_{x}"] for x in "abc")
    url = f"/api/v1/flows/{FA}/graph/lines/mainline"

    def canvas():
        res = client.get(f"/api/v1/flows/{FA}/canvas?view=draft", headers=_h())
        assert res.status_code == 200, res.text
        body = res.json()
        lines = {n["node_key"]: (n["line"] or {}).get("line_no") for n in body["nodes"] if n["node_key"] in (a, b, c)}
        goes_on = {(e["source"], e["target"]): e["continues_line"] for e in body["edges"]
                   if e.get("edge_class") == "execution"}
        return body, lines, goes_on

    _, lines, goes_on = canvas()
    assert lines == {a: 1, b: 1, c: 2} and goes_on == {(a, b): True, (a, c): False}
    res = client.put(url, json={"source": a, "target": c}, headers=_h())
    assert res.status_code == 200, res.text
    assert res.json()["line_of"][c]["line_no"] == 1 and res.json()["line_of"][b]["suffix"] == "_02"
    _, lines, goes_on = canvas()
    assert lines == {a: 1, b: 2, c: 1} and goes_on == {(a, b): False, (a, c): True}
    # B's line gets its branch (F116-3 pins it there), then A -> B is the default arrow again: B keeps _02
    assert with_flow_guard(FA, lambda: line_service.pin_line(FA, b)) == 2
    res = client.put(url, json={"source": a, "target": None}, headers=_h())
    assert res.status_code == 200, res.text
    body, lines, goes_on = canvas()
    assert lines == {a: 1, b: 2, c: 3} and goes_on == {(a, b): False, (a, c): False}
    assert {line["line_no"]: line["pinned"] for line in body["lines"]["lines"]} == {1: False, 2: True, 3: False}
    shown = {n["node_key"]: n for n in body["nodes"]}
    assert shown[b]["line"] == {"line_no": 2, "suffix": "_02", "head": True, "pinned": True}
    _error(client.put(url, json={"source": a, "target": "gn_nope"}, headers=_h()), 422, "graph_line_mainline_invalid")
    _error(client.put(url, json={"source": a}, headers=_h()), 422, "invalid_request")


def test_the_mainline_api_never_moves_a_card_that_has_started(product):
    """A run Flow: "continue the line" may not put a started card on another line (409, nothing stored, the Canvas
    unchanged); while only the start card ran, the two cards after it still swap lines."""
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
    from flowgate.flow.graph.engine import line_service
    from flowgate.flow.graph.store import line_store
    nodes = [node("tmp_1", "R"), node("tmp_2", "T", assignee=LEE), node("tmp_3", "T", assignee=LEE)]
    keys = _confirmed(product, nodes, [edge("tmp_a", "tmp_1", "tmp_2"), edge("tmp_b", "tmp_1", "tmp_3")])
    k = {i: keys[f"tmp_{i}"] for i in range(1, 4)}
    _start(product)
    client, url = product["client"], f"/api/v1/flows/{FA}/graph/lines/mainline"
    _ran(product, (k[1],))
    res = client.put(url, json={"source": k[1], "target": k[3]}, headers=_h())
    assert res.status_code == 200, res.text
    assert res.json()["line_of"][k[3]]["line_no"] == 1 and res.json()["line_of"][k[2]]["line_no"] == 2
    res = client.put(url, json={"source": k[1], "target": None}, headers=_h())
    assert res.status_code == 200, res.text
    # 2 ran on line 1 (the Flow branch), 3 on its branch _02 (pinned when the branch was created)
    assert with_flow_guard(FA, lambda: line_service.pin_line(FA, k[3])) == 2
    _ran(product, k.values())
    err = _error(client.put(url, json={"source": k[1], "target": k[3]}, headers=_h()), 409, "graph_line_mainline_started")
    assert err["params"]["node_keys"] == [k[2]] and [c["ref"] for c in err["params"]["cards"]] == ["#2"]
    assert err["message"] == "이미 실행된 카드는 라인을 바꿀 수 없습니다. 라인이 바뀌는 카드: #2"
    assert line_store.mainlines(FA) == {}
    lines = line_service.lines_of(FA, _latest()).line_of
    assert (lines[k[1]], lines[k[2]], lines[k[3]]) == (1, 1, 2)
    # choosing the arrow that already continues the line moves nobody
    res = client.put(url, json={"source": k[1], "target": k[2]}, headers=_h())
    assert res.status_code == 200, res.text


def test_resending_the_arrows_in_another_order_keeps_the_arrow_connected_first(product):
    from flowgate.flow.graph.engine import line_service
    keys = put_draft(product, FA, 0, [node("tmp_a", "R"), node("tmp_b", "T")], [edge("tmp_1", "tmp_a", "tmp_b")])
    a, b = keys["key_map"]["tmp_a"], keys["key_map"]["tmp_b"]
    res = _save(product, [node("tmp_c", "T")], [edge("tmp_2", a, "tmp_c")])
    assert res.status_code == 200, res.text
    c = res.json()["key_map"]["tmp_c"]
    res = _save(product, [node("tmp_d", "T")], [edge("tmp_3", a, "tmp_d")])
    assert res.status_code == 200, res.text
    d = res.json()["key_map"]["tmp_d"]
    by_target = {e["target"]: e for e in _draft()["edges"]}
    # the same arrows (same ids, same ends), listed A -> C, A -> B, A -> D
    res = _resave(product, [by_target[c], by_target[b], by_target[d]])
    assert res.status_code == 200, res.text
    draft = _draft()
    assert [e["target"] for e in draft["edges"]] == [c, b, d]                  # the draft keeps the request's order
    assert lm.compute(draft["nodes"], draft["edges"]).line_of[c] == 1          # which alone would move the line
    _, lines, arrows = _canvas(product)
    assert (lines[a], lines[b], lines[c], lines[d]) == (1, 1, 2, 3)
    assert arrows[(a, b)] == (1, True) and arrows[(a, c)] == (2, False) and arrows[(a, d)] == (3, False)
    assert line_service.lines_of(FA, draft).mainlines == {a: b}


def test_a_pinned_first_card_keeps_its_line_when_its_arrow_is_removed(product):
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
    from flowgate.flow.graph.engine import line_service
    keys = put_draft(product, FA, 0, [node("tmp_a", "R"), node("tmp_b", "T"), node("tmp_c", "T")],
                     [edge("tmp_1", "tmp_a", "tmp_b"), edge("tmp_2", "tmp_a", "tmp_c")])["key_map"]
    a, c = keys["tmp_a"], keys["tmp_c"]
    assert with_flow_guard(FA, lambda: line_service.pin_line(FA, c)) == 2
    res = _resave(product, [e for e in _draft()["edges"] if e["target"] != c])     # A -> C removed, C stays
    assert res.status_code == 200, res.text
    assert c in {n["node_key"] for n in _draft()["nodes"]}
    body, lines, _ = _canvas(product)
    assert lines[c] == 2
    shown = {n["node_key"]: n for n in body["nodes"]}
    assert shown[c]["line"] == {"line_no": 2, "suffix": "_02", "head": True, "pinned": True}
    assert {line["line_no"]: (line["head_node_key"], line["pinned"]) for line in body["lines"]["lines"]} == {
        1: (a, False), 2: (c, True)}


def test_cards_on_a_line_are_auto_placed_on_their_lines_row():
    from flowgate.flow.graph.model.auto_layout import layout
    placed = layout("graph", graph_nodes=["A", "B", "C", "D"], graph_edges=[("A", "B"), ("A", "C"), ("C", "D")],
                    lines={"A": 1, "B": 1, "C": 3, "D": 3})
    assert [placed[k]["y"] for k in "ABCD"] == [0, 0, 280, 280]
    assert placed["D"]["x"] == 520
