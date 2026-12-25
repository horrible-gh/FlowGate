"""The state of a subflow card as a person reads it: on the main canvas, in the project tree and in the run events that
tell a screen to read them again. ``subflow_view.progress_of`` turns the card runs into it."""
import json

import pytest

from flowgate.flow.graph.canvas import subflow_view
from flowgate.flow.graph.store import run_store
from testkit.seed import flow_graph, flow_graph_work


def tree_of(client, flow):
    response = client.get(f"/api/v1/projects/{flow['project_id']}/groups/tree")
    assert response.status_code == 200, response.text
    nodes = response.json()["data"]["nodes"]
    return next(node for node in nodes if node["id"] == flow["group_id"])


def node(key, kind="custom", inside="s"):
    return {"node_key": key, "node_type": kind, "subflow_key": inside}


RECORD = {"nodes": [node("s", "subflow", None), node("start", "subflow_start"), node("end", "subflow_end"),
                    node("x"), node("g", "gate")],
          "edges": [{"edge_id": f"e{i}", "source": a, "target": b, "condition": None}
                    for i, (a, b) in enumerate([("start", "x"), ("x", "g"), ("g", "end")])]}


@pytest.mark.parametrize("wire, state", [
    ({"node_key": "x", "status": "review", "integration_status": "conflict"}, "conflict"),
    ({"node_key": "x", "status": "review", "integration_status": "failed"}, "conflict"),
    ({"node_key": "end", "status": "open", "integration_status": "conflict"}, "conflict"),
    ({"node_key": "end", "status": "open", "integration_status": "integrating"}, "merging"),
    ({"node_key": "x", "status": "open", "dispatch": {"error_code": "ai_invoke_failed"}}, "intervention"),
    ({"node_key": "x", "status": "review", "intervention": "needs_intervention"}, "intervention"),
    ({"node_key": "x", "status": "open", "question_state": "awaiting_human"}, "intervention"),
    ({"node_key": "x", "status": "open", "question_state": "ai_answering"}, "running"),
    ({"node_key": "g", "status": "open"}, "intervention"),
    ({"node_key": "x", "status": "open"}, "running"),
    ({"node_key": "end", "status": "done"}, "done"),
    ({"node_key": "x", "status": "pending"}, "waiting"),
])
def test_one_card_run_tells_the_state(flow, wire, state):
    told = subflow_view.progress_of(flow["group_id"], RECORD, {"node_runs": [wire]})

    assert told == {"s": {"cards": 2, "done": 0, "state": state, "discarded": False}}


def test_the_tree_and_the_canvas_tell_the_same_state_while_the_run_goes_on(client, flow, admin_user):
    work = flow_graph_work.begin(flow, admin_user, ["r s b"], ["start x y end"])
    seen = []
    for alias in ("x", "y"):
        work.finish(alias)
        (row,) = tree_of(client, flow)["subflows"]
        canvas = client.get(f"/api/v1/flows/{flow['group_id']}/canvas").json()
        card = next(n for n in canvas["nodes"] if n["node_key"] == work.keys["s"])
        assert {key: row[key] for key in ("cards", "done", "state", "discarded")} == {
            key: card[key] for key in ("cards", "done", "state", "discarded")}
        assert row["node_key"] == work.keys["s"] and row["name"] == card["title"]
        assert row["card_ref"]["local"] == card["card_ref"]["local"]
        seen.append((row["cards"], row["done"], row["state"]))

    assert seen == [(2, 1, "running"), (2, 2, "done")]


def test_a_flow_without_a_subflow_has_no_subflows_in_the_tree(client, flow, admin_user):
    flow_graph.linear(flow, admin_user, 1)

    assert "subflows" not in tree_of(client, flow)


def test_run_events_name_the_subflow_of_the_card_only_for_a_card_inside(flow, admin_user):
    work = flow_graph_work.begin(flow, admin_user, ["r a s b"], ["start x end"])
    work.finish("a")
    work.finish("x")

    told = {}
    for row in run_store.events(work.run_id):
        if row.get("node_key"):
            told.setdefault(row["node_key"], set()).add(json.loads(row["payload_json"]).get("subflow_key"))

    assert {alias: told[work.keys[alias]] for alias in ("a", "b", "start", "x", "end")} == {
        "a": {None}, "b": {None}, **{alias: {work.keys["s"]} for alias in ("start", "x", "end")}}
