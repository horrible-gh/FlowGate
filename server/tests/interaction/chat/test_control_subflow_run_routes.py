"""``subflow`` of POST /api/v2/chat/flows/{flow_id}/runs: a chat runs only the cards inside one subflow."""
import pytest

from testkit.seed import flow_graph


@pytest.fixture
def drawn(worktree_flow, admin_user, root_doc):
    def go(main, inside=("start x end",)):
        return flow_graph.drawn(worktree_flow, admin_user, main, inside)

    return go


@pytest.fixture
def start(worker_client, flow_id):
    def go(**body):
        return worker_client.post(f"/api/v2/chat/flows/{flow_id}/runs", json=body)

    return go


def test_a_chat_starts_the_cards_inside_the_subflow_only(start, drawn):
    keys = drawn(["r s b"])

    response = start(allow_instruction_ai=True, subflow=keys["s"])

    assert response.status_code == 201, response.text
    run = response.json()["run"]
    assert run["subflow"] == keys["s"]
    states = flow_graph.node_states(run["run_id"])
    assert states[keys["start"]] == "done" and states[keys["x"]] != "pending" and states[keys["b"]] == "pending"


def add_task(flow, user, canvas, source, target) -> str:
    """Put a task card (its instruction not written) between two cards of ``canvas``; its node key."""
    from flowgate.flow.graph.engine import graph_service
    from flowgate.flow.graph.model import draft_request

    body = flow_graph.canvas_request(flow, canvas)
    body["nodes"].append({"client_key": "tmp_t", "node_type": "document", "doc_type": "T", "label": "Task"})
    body["edges"] = [edge for edge in body["edges"] if (edge["source"], edge["target"]) != (source, target)]
    body["edges"] += [{"client_key": "tmp_in", "source": source, "target": "tmp_t"},
                      {"client_key": "tmp_out", "source": "tmp_t", "target": target}]
    return graph_service.save_draft(flow, user["user_id"], draft_request.parse_draft(body), None)["key_map"]["tmp_t"]


def test_only_the_cards_inside_are_asked_for_their_instruction(start, drawn, worktree_flow, admin_user):
    keys = drawn(["r s b"])
    inside = add_task(worktree_flow, admin_user, keys["s"], keys["start"], keys["x"])
    after = add_task(worktree_flow, admin_user, "main", keys["s"], keys["b"])

    response = start(subflow=keys["s"])

    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert (error["code"], error["params"]["node_keys"]) == ("chat_run_instruction_missing", [inside])
    assert start().json()["error"]["params"]["node_keys"] == sorted([inside, after])


def test_a_subflow_that_cannot_run_yet_is_refused(start, drawn):
    keys = drawn(["r a s b"])

    waiting = start(allow_instruction_ai=True, subflow=keys["s"])
    unknown = start(allow_instruction_ai=True, subflow=keys["a"])
    invalid = start(allow_instruction_ai=True, subflow=7)

    assert waiting.status_code == 409, waiting.text
    assert waiting.json()["error"]["code"] == "subflow_not_ready"
    assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "subflow_not_found", unknown.text
    assert invalid.status_code == 422, invalid.text
