"""Discarding a subflow card (``POST`` / ``DELETE /flows/{flow_id}/nodes/{node_key}/discard``) closes the cards inside
with it; only the subflow card keeps the setting, so taking it back leaves a card that was discarded on its own as it
was. The start and end card go with their subflow card only."""
import pytest

from testkit.seed import flow_graph, flow_graph_work
from testkit.seed import flow_graph_release as states


def discard(client, flow, node_key, on=True):
    path = f"/api/v1/flows/{flow['group_id']}/nodes/{node_key}/discard"
    return client.post(path, json={}) if on else client.delete(path)


def turned(client, flow, node_key, on=True):
    response = discard(client, flow, node_key, on)
    assert response.status_code == 200, response.json()
    assert response.json()["changed"] is True and response.json()["discarded"] is on


def refusal(response, status):
    assert response.status_code == status, response.json()
    assert response.json()["error"]["message"]
    return response.json()["error"]["code"]


def discarded(client, work):
    run = client.get(f"/api/v1/runs/{work.run_id}").json()["run"]
    names = {key: alias for alias, key in work.keys.items()}
    return {names[row["node_key"]] for row in run["node_runs"] if row["discarded"]}


def card_of(client, work):
    nodes = client.get(f"/api/v1/flows/{work.flow_id}/canvas").json()["nodes"]
    return next(node for node in nodes if node["node_key"] == work.keys["s"])


def test_a_discarded_subflow_closes_the_cards_inside_and_the_run_goes_on(client, flow, admin_user):
    work = flow_graph_work.begin(flow, admin_user, ["r s b"], ["start x y end"])
    work.finish("x")

    turned(client, flow, work.keys["s"])

    assert discarded(client, work) == {"y", "end"}          # what is done stays done
    assert card_of(client, work)["discarded"] is True
    work.start()                                            # the run waited for a person: the next command goes on
    assert work.told("open") == {"y", "b"}
    work.finish("b")
    assert work.idle_reason() == "completed"


def test_taking_the_discard_back_leaves_a_card_discarded_before_it_as_it_was(client, flow, admin_user):
    work = flow_graph_work.begin(flow, admin_user, ["r s t"], ["start t1 end", "start t2 end"])
    turned(client, flow, work.keys["t2"])
    turned(client, flow, work.keys["s"])
    work.start()
    behind = work.states()["t"]

    turned(client, flow, work.keys["s"], on=False)

    assert discarded(client, work) == {"t2"}
    assert card_of(client, work)["discarded"] is False
    # the cards that had started inside and behind the subflow start again in their turn
    assert behind == "open" and {"t1", "t", "end"} <= work.told("pending")
    work.start()
    assert work.told("open") == {"t1", "t2"}


def test_the_end_card_waits_for_the_cards_before_a_discarded_one(client, flow, admin_user):
    work = flow_graph_work.begin(flow, admin_user, ["r s b"], ["start x y end"])

    turned(client, flow, work.keys["y"])
    early = (work.states()["end"], work.states()["b"])
    work.finish("x")

    assert early == ("pending", "pending")
    assert (work.states()["y"], work.states()["end"], work.states()["b"]) == ("pending", "done", "open")


@pytest.mark.parametrize("alias", ["start", "end"])
@pytest.mark.parametrize("on", [True, False])
def test_the_start_and_end_card_are_not_discarded_alone(client, flow, admin_user, alias, on):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"], ["start x end"])

    assert refusal(discard(client, flow, keys[alias], on), 422) == "subflow_card_not_discardable"


def test_a_card_inside_a_discarded_subflow_has_no_discard_of_its_own(client, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"], ["start x end"])
    turned(client, flow, keys["s"])

    assert refusal(discard(client, flow, keys["x"], on=False), 409) == "subflow_discarded"


@pytest.mark.parametrize("status, code", [("done", "graph_discard_done_node"), ("open", "subflow_merging")])
def test_a_subflow_that_is_done_or_merging_is_not_discarded(client, flow, admin_user, status, code):
    work = flow_graph_work.begin(flow, admin_user, ["r s b"], ["start x end"])
    states.set_status(work.run_id, work.keys["end"], status)

    assert refusal(discard(client, flow, work.keys["s"]), 409) == code
