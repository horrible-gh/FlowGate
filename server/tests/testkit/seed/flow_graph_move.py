"""Cards moved into a subflow or out of it: the request, its refusal and a run of the Flow."""
from __future__ import annotations

from flowgate.flow.graph.store import definition_store, layout_store
from testkit.seed import flow_graph
from testkit.seed import flow_graph_release as states


def move(client, flow, cards, subflow, version=None, **more):
    """The answer to a move of ``cards`` into ``subflow``, out of theirs without one."""
    if version is None:
        version = (definition_store.draft(flow["group_id"]) or {"draft_version": 0})["draft_version"]
    return client.post(f"/api/v1/flows/{flow['group_id']}/graph/draft/move",
                       json={"draft_version": version, "cards": cards, "subflow": subflow, **more})


def refusal(response, status):
    """The code and the params of a refusal with ``status``, which has to tell a message."""
    error = response.json().get("error") or {}
    if response.status_code != status or not error.get("message"):
        raise AssertionError((response.status_code, response.json()))
    return error["code"], error["params"]


def ran(flow, user, keys, **statuses):
    """The confirmed Flow with an idle run in which the named cards have these statuses."""
    flow_graph.confirm_stored(flow, user)
    run_id = flow_graph.start(flow, user)["run_id"]
    states.ran(run_id, [])
    for name, status in statuses.items():
        write = states.set_status if flow_graph.node_row(run_id, keys[name]) else states.left_over
        write(run_id, keys[name], status)
    return run_id


def refused_unchanged(client, flow, cards, subflow, status):
    """The refusal of a move, which has to leave the draft and the places as they were."""
    flow_id = flow["group_id"]
    before = (definition_store.draft(flow_id), layout_store.positions(flow_id))
    answer = refusal(move(client, flow, cards, subflow), status)
    if (definition_store.draft(flow_id), layout_store.positions(flow_id)) != before:
        raise AssertionError("the refused move changed the draft")
    return answer
