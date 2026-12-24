"""Card discard on a started Flow (``POST``/``DELETE .../discard``): a discarded card is never opened and never waited
for. The card below it and a join it fed go on without it once every card before it is done, a discarded card the run
has not reached stays unopened, and taking the discard back lets the next command open it. The cards are confirm cards
a person decides with no Git work, so every move is the run's own."""
from types import SimpleNamespace

import pytest

from flowgate.flow.graph.model.frontier import NodeRun, RunState
from flowgate.flow.graph.run.execution import scheduling
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401  (fixtures)
from testkit.seed import flow_graph


def discard(client, flow, node_key, on=True):
    path = f"/api/v1/flows/{flow['group_id']}/nodes/{node_key}/discard"
    response = client.post(path, json={"reason": "Not needed"}) if on else client.delete(path)
    assert response.status_code == 200, response.text
    assert response.json()["changed"] is True and response.json()["discarded"] is on
    return response.json()


def confirm(client, run_id, node_key):
    response = client.post(f"/api/v1/runs/{run_id}/nodes/{node_key}/gate-decision",
                           json={"decision": "confirm", "request_id": f"confirm-{node_key}"})
    assert response.status_code == 200, response.text


def go_on(flow, user, run_id):
    """The next command of a run waiting for a person (a running run settles by itself)."""
    if flow_graph.run_row(run_id)["status"] == "idle":
        assert flow_graph.start(flow, user)["run_id"] == run_id


@pytest.fixture
def started(client, card_flow, admin_user):
    """``started(gates, edges, joins=())``: confirm cards ``gates`` (no automatic approval, ``merge_mode`` hold) and
    join cards ``joins`` after a root ``r``, confirmed and started. Returns ``(run_id, {alias: node_key})``."""
    def make(gates, edges, joins=()):
        nodes = [flow_graph.root("r")] + [flow_graph.gate(a) for a in gates] + [flow_graph.join(a) for a in joins]
        keys = flow_graph.confirm(card_flow, admin_user, nodes, edges)["keys"]
        for alias in gates:
            for field, value in (("auto_approve", False), ("merge_mode", "hold")):
                response = client.patch(f"/api/v1/flows/{card_flow['group_id']}/nodes/{keys[alias]}/settings",
                                        json={"field": field, "value": value})
                assert response.status_code == 200, response.text
        return flow_graph.start(card_flow, admin_user)["run_id"], keys

    return make


def states_of(run_id, keys, *aliases):
    states = flow_graph.node_states(run_id)
    return tuple(states[keys[alias]] for alias in aliases)


def test_open_card_discarded_lets_the_card_below_open_and_stays_unfinished(client, card_flow, admin_user, started):
    run_id, keys = started(["a", "b"], [("r", "a"), ("a", "b")])
    go_on(card_flow, admin_user, run_id)
    waiting = states_of(run_id, keys, "a", "b")

    discard(client, card_flow, keys["a"])
    go_on(card_flow, admin_user, run_id)

    assert waiting == ("open", "pending")
    assert states_of(run_id, keys, "a", "b") == ("open", "open")
    causes = [cause for key, old, new, cause in flow_graph.run_events(run_id) if key == keys["a"] and old == new]
    assert "discarded" in causes


def test_discarded_card_not_reached_stays_unopened_until_the_discard_is_taken_back(client, card_flow, admin_user,
                                                                                  started):
    run_id, keys = started(["a", "b", "c"], [("r", "a"), ("a", "b"), ("b", "c")])
    discard(client, card_flow, keys["b"])

    confirm(client, run_id, keys["a"])
    go_on(card_flow, admin_user, run_id)
    passed = states_of(run_id, keys, "a", "b", "c")
    discard(client, card_flow, keys["b"], on=False)
    go_on(card_flow, admin_user, run_id)

    assert passed == ("done", "pending", "open")
    assert states_of(run_id, keys, "b") == ("open",)


@pytest.mark.parametrize("gates, edges, joins, gone, before, last", [
    (["a", "b", "c"], [("r", "a"), ("a", "b"), ("b", "c")], [], ["b"], ["a"], "c"),
    (["a", "b", "c", "d"], [("r", "a"), ("a", "b"), ("b", "c"), ("c", "d")], [], ["b", "c"], ["a"], "d"),
    (["a", "b", "x"], [("r", "a"), ("r", "b"), ("b", "x"), ("a", "j"), ("x", "j")], ["j"], ["x"], ["a", "b"], "j"),
    (["a", "b", "c"], [("r", "a"), ("r", "b"), ("a", "j"), ("b", "j"), ("j", "c")], ["j"], ["j"], ["a", "b"], "c"),
], ids=["one", "two_in_a_row", "before_a_join", "several_cards_before_it"])
def test_card_behind_a_discarded_one_opens_with_the_last_card_before_it(client, card_flow, admin_user, started, gates,
                                                                        edges, joins, gone, before, last):
    run_id, keys = started(gates, edges, joins)
    for alias in gone:
        discard(client, card_flow, keys[alias])
    go_on(card_flow, admin_user, run_id)
    waiting = [states_of(run_id, keys, last)]
    for alias in before[:-1]:
        confirm(client, run_id, keys[alias])
        go_on(card_flow, admin_user, run_id)
        waiting.append(states_of(run_id, keys, last))

    confirm(client, run_id, keys[before[-1]])                    # no further command: the approval itself opens it

    assert waiting == [("pending",)] * len(before)
    assert states_of(run_id, keys, last) != ("pending",)
    assert set(states_of(run_id, keys, *gone)) == {"pending"}


def test_newer_revision_passes_over_a_discarded_card_to_the_cards_before_it(card_flow, admin_user):
    nodes = [flow_graph.root("r")] + [flow_graph.gate(alias) for alias in ("a", "b", "c")]
    edges = [("r", "a"), ("a", "b"), ("b", "c")]
    keys = flow_graph.confirm(card_flow, admin_user, nodes, edges)["keys"]
    renamed = [flow_graph.kept({**node, "label": f"New {node['alias']}"}, keys[node["alias"]]) for node in nodes]
    flow_graph.confirm(card_flow, admin_user, renamed, [(keys[source], keys[target]) for source, target in edges])
    ctx = SimpleNamespace(flow_id=card_flow["group_id"], run={"revision_no": 1})

    def ready(a_status):
        statuses = {"r": "done", "a": a_status, "b": "pending", "c": "pending"}
        state = RunState("running", {keys[k]: NodeRun(keys[k], v) for k, v in statuses.items()},
                         discarded=frozenset({keys["b"]}))
        return scheduling.confirmed_inputs_ready(ctx, [keys["c"]], state)

    assert ready("open") == []
    assert ready("done") == [keys["c"]]


def test_join_opens_once_its_live_line_is_done_and_the_other_line_is_discarded(client, card_flow, admin_user,
                                                                               started):
    run_id, keys = started(["a", "b"], [("r", "a"), ("r", "b"), ("a", "j"), ("b", "j")], joins=["j"])
    confirm(client, run_id, keys["a"])
    go_on(card_flow, admin_user, run_id)
    held_back = states_of(run_id, keys, "a", "b", "j")

    discard(client, card_flow, keys["b"])
    go_on(card_flow, admin_user, run_id)

    assert held_back == ("done", "open", "pending")
    b, j = states_of(run_id, keys, "b", "j")
    assert b == "open" and j != "pending"


def test_discard_while_a_person_decides_keeps_the_card_from_being_waited_for(client, card_flow, admin_user, started):
    run_id, keys = started(["a"], [("r", "a")])

    discard(client, card_flow, keys["a"])

    row = flow_graph.run_row(run_id)
    assert states_of(run_id, keys, "a") == ("open",)
    assert (row["status"], row["idle_reason"]) == ("idle", "completed")
