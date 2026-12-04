"""F116-4 join card on the real routes: stored (migration 219 widens the node type CHECK), confirmed, placed by a
person and by the AI, and run without git.

The SQLite harness of ``test_fg_card_settings`` (every migration applied, TestClient over the Graph routes) with the
product policies (``test_fg_gate_intake_0085.product``), as ``test_graph_lines_f116_2``. The lines meet in a join card
behind two confirm cards; the confirms go through the real gate decision route, so the join card is opened, merged
(a document-only run: nothing to merge) and made done by the run itself, and the card after it opens.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # server/tests: the gate intake harness

from test_fg_card_settings import (  # noqa: E402,F401 — fixtures used by name
    FA, _h, _sql, db_path, edge, env, legacy_cards, node, put_draft)
from test_fg_gate_intake_0085 import (  # noqa: E402,F401
    LEE, _confirmed, _current, _decide, _nodes, _start, _states, product)


@pytest.fixture(autouse=True)
def _agent_pepper(monkeypatch):
    monkeypatch.setenv("FLOWGATE_AGENT_PEPPER_ID", os.environ.get("FLOWGATE_AGENT_PEPPER_ID", "primary"))


def _draft():
    from flowgate.flow.graph.store import definition_store
    return definition_store.draft(FA)


def _group():
    from flowgate.flow.graph.canvas import canvas as canvas_service
    return canvas_service.load_flow(FA)


def _join(ref):
    return node(ref, None, "join")


def _save(env, nodes=(), edges=()):
    """A person's Canvas save through the real route: the current draft plus ``nodes`` and ``edges``."""
    from flowgate.interaction.chat.control.placement import _wire_node
    draft = _draft()
    body = {"draft_version": draft["draft_version"],
            "nodes": [_wire_node(n) for n in draft["nodes"]] + list(nodes),
            "edges": [{"edge_id": e["edge_id"], "client_key": None, "source": e["source"], "target": e["target"],
                       "condition": e.get("condition")} for e in draft["edges"]] + list(edges)}
    return env["client"].put(f"/api/v1/flows/{FA}/graph/draft", json=body, headers=_h())


def test_a_person_puts_a_join_card_where_two_lines_meet_and_it_is_stored(product):
    keys = put_draft(product, FA, 0, [node("tmp_r", "R"), node("tmp_a", "T"), node("tmp_b", "T")],
                     [edge("tmp_1", "tmp_r", "tmp_a"), edge("tmp_2", "tmp_r", "tmp_b")])["key_map"]
    res = _save(product, [_join("tmp_j")], [edge("tmp_3", keys["tmp_a"], "tmp_j"), edge("tmp_4", keys["tmp_b"], "tmp_j")])
    assert res.status_code == 200, res.text                    # the join rule takes it; the node type CHECK too
    joins = [n for n in _draft()["nodes"] if n["node_type"] == "join"]
    assert len(joins) == 1 and joins[0]["doc_type"] is None
    stored = _sql(product["db"], "SELECT node_type, doc_type FROM graph_draft_nodes WHERE group_id = ? "
                                 "AND node_type = 'join'", (FA,))
    assert stored == [{"node_type": "join", "doc_type": None}]
    # the pre-run validation no longer holds a join card (F116-2's ``join_node``) and the draft confirms
    checked = product["client"].post(f"/api/v1/flows/{FA}/graph/draft/validate",
                                     json={"draft_version": _draft()["draft_version"]}, headers=_h())
    assert checked.status_code == 200, checked.text
    assert "join_node" not in checked.text
    confirmed = product["client"].post(f"/api/v1/flows/{FA}/graph/revisions",
                                       json={"draft_version": _draft()["draft_version"]}, headers=_h())
    assert confirmed.status_code == 201, confirmed.text
    assert _sql(product["db"], "SELECT node_type FROM graph_revision_nodes WHERE group_id = ? AND node_type = 'join'",
                (FA,)) == [{"node_type": "join"}]


def test_the_chat_places_a_join_card_where_its_two_lines_meet(product, legacy_cards):
    from flowgate.interaction.chat.control import service
    put_draft(product, FA, 0, [node("tmp_r", "R")])
    placed = service.place(_group(), "u_kim", {"cards": [{"label": "A"}, {"label": "B"}, {"kind": "join"},
                                                         {"label": "C"}], "gate": False, "links": [
        {"source": "$after", "target": "card:0"}, {"source": "$after", "target": "card:1"},
        {"source": "card:0", "target": "card:2"}, {"source": "card:1", "target": "card:2"},
        {"source": "card:2", "target": "card:3"}]})
    by_label = {c["label"]: c for c in placed["cards"]}
    assert by_label["합류"]["node_type"] == "join" and by_label["합류"]["doc_type"] is None
    assert "roles" not in by_label["합류"]
    draft = _draft()
    join_key = by_label["합류"]["node_key"]
    assert next(n for n in draft["nodes"] if n["node_key"] == join_key)["node_type"] == "join"
    assert sorted(e["source"] for e in draft["edges"] if e["target"] == join_key) == sorted(
        [by_label["A"]["node_key"], by_label["B"]["node_key"]])


def test_a_join_card_item_takes_only_a_label():
    from flowgate.flow.graph.engine.errors import GraphApiError
    from flowgate.interaction.chat.control import placement, service
    cards, _after, _gate = service.parse_place({"cards": [{"kind": "join"}, {"kind": "join", "label": "Gather"}]}, "en")
    assert cards == [{"node_type": "join", "doc_type": None, "label": "Join", "palette_item_id": "join"},
                     {"node_type": "join", "doc_type": None, "label": "Gather", "palette_item_id": "join"}]
    for bad, field in (({"kind": "merge"}, "cards[0].kind"), ({"kind": "join", "doc_type": "T"}, "cards[0].doc_type"),
                       ({"kind": "join", "roles": {}}, "cards[0].roles"),
                       ({"kind": "join", "settings": {}}, "cards[0].settings")):
        with pytest.raises(GraphApiError) as caught:
            service.parse_place({"cards": [bad]}, "ko")
        assert caught.value.params["errors"][0]["field"] == field
    body = placement.draft_body({"nodes": [], "edges": []}, 0, placement.Plan(anchor="gn_x"), cards[:1], "confirm")
    assert [(n["node_type"], n["doc_type"], n["palette_item_id"]) for n in body["nodes"]] == [("join", None, "join")]


def test_without_git_the_run_opens_the_join_card_once_both_lines_end_and_goes_on_after_it(product):
    keys = _confirmed(product, [node("tmp_r", "R"), node("tmp_g1", None, "gate"), node("tmp_g2", None, "gate"),
                                _join("tmp_j"), node("tmp_t", "T", assignee=LEE)],
                      [edge("tmp_1", "tmp_r", "tmp_g1"), edge("tmp_2", "tmp_r", "tmp_g2"),
                       edge("tmp_3", "tmp_g1", "tmp_j"), edge("tmp_4", "tmp_g2", "tmp_j"),
                       edge("tmp_5", "tmp_j", "tmp_t")])
    g1, g2, j, t = (keys[k] for k in ("tmp_g1", "tmp_g2", "tmp_j", "tmp_t"))
    run_id = _start(product)["run_id"]
    assert (_states(product)[g1], _states(product)[g2], _states(product)[j]) == ("open", "open", "pending")
    _decide(product, run_id, g1, {"decision": "confirm", "request_id": "req-g1"})
    assert _states(product)[j] == "pending"                      # line 2 has not ended: the join card waits
    _decide(product, run_id, g2, {"decision": "confirm", "request_id": "req-g2"})
    current = _current(product)
    nodes = _nodes(current)
    assert nodes[j]["status"] == "done" and nodes[t]["status"] == "open"
    assert nodes[j]["dispatch"] is None                          # nothing handed out: no token, no AI
    [done] = _sql(product["db"], "SELECT cause, payload_json FROM graph_run_events WHERE node_key = ? "
                                 "AND to_status = 'done'", (j,))
    assert done["cause"] == "join_merged"
    told = json.loads(done["payload_json"])["join"]
    assert told["lines"] == [] and told["commit"] is None       # document-only: nothing merged
    [attempt] = _sql(product["db"], "SELECT status, integration_status FROM graph_node_attempts WHERE node_key = ?",
                     (j,))
    assert (attempt["status"], attempt["integration_status"]) == ("ended", "integrated")
