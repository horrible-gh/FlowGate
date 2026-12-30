"""DELETE /api/v2/chat/flows/{flow_id}/nodes/{node_key}: the cards a chat cannot delete and the requests refused."""
import pytest

from testkit.seed import flow_graph


@pytest.mark.parametrize("body", [["words"], {"user_words": 3}, {"reason": "room"}])
def test_a_body_that_does_not_fit_deletes_nothing(worker_client, flow_id, laid_key, body):
    response = worker_client.delete(f"/api/v2/chat/flows/{flow_id}/nodes/{laid_key}", json=body)

    assert (response.status_code, response.json()["error"]["code"]) == (422, "invalid_request")


def test_the_start_card_cannot_be_deleted(worker_client, flow_id, laid, draft_of):
    root_key = laid["root"]["node_key"]

    response = worker_client.delete(f"/api/v2/chat/flows/{flow_id}/nodes/{root_key}")

    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "chat_card_started"
    assert "requirement_card" in error["params"]["reasons"]
    assert root_key in {node["node_key"] for node in draft_of()["nodes"]}


def test_a_card_that_started_cannot_be_deleted(client, worker_client, flow_id, laid_key):
    started = worker_client.post(f"/api/v2/chat/flows/{flow_id}/runs", json={"allow_instruction_ai": True})
    assert started.status_code == 201, started.text

    response = worker_client.delete(f"/api/v2/chat/flows/{flow_id}/nodes/{laid_key}")

    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "chat_card_started"
    assert error["params"]["node_key"] == laid_key and error["params"]["reasons"]
    canvas = client.get(f"/api/v1/flows/{flow_id}/canvas")
    assert canvas.status_code == 200, canvas.text
    assert laid_key in {node["node_key"] for node in canvas.json()["nodes"]}


@pytest.mark.parametrize("name", ["start", "end"])
def test_the_start_and_end_card_of_a_subflow_cannot_be_deleted(worker_client, flow, admin_user, name):
    keys = flow_graph.with_subflow(flow, admin_user)

    response = worker_client.delete(f"/api/v2/chat/flows/{flow['group_id']}/nodes/{keys[name]}")

    assert response.status_code == 409, response.text
    assert response.json()["error"]["params"]["reasons"] == ["subflow_card"]


def test_an_unknown_card_is_not_found(worker_client, flow_id, laid):
    response = worker_client.delete(f"/api/v2/chat/flows/{flow_id}/nodes/n99")

    assert response.status_code == 404, response.text
    assert response.json()["error"]["code"] == "node_not_found"


def test_a_reading_mode_chat_deletes_nothing(api_client, read_run, flow_id):
    reader_client = api_client(token=read_run.token)

    response = reader_client.delete(f"/api/v2/chat/flows/{flow_id}/nodes/n1")

    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "chat_read_mode_forbidden"


def test_a_delete_without_a_token_is_unauthorized(anonymous_client, flow):
    response = anonymous_client.delete(f"/api/v2/chat/flows/{flow['group_id']}/nodes/n1")

    assert response.status_code == 401
