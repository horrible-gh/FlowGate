"""Retry, restart and discard: bodies the API does not accept."""
import pytest

RETRIES = [
    pytest.param({}, id="empty"),
    pytest.param({"request_id": "retry-request-0003"}, id="no-context"),
]
RESTARTS = [
    pytest.param({"request_id": "restart-request-0003"}, id="no-context"),
    pytest.param({"request_id": "restart-request-0004", "expected_context": "old"}, id="context-not-an-object"),
    pytest.param({"request_id": "bad id", "expected_context": {}}, id="request-id-with-a-space"),
]
DISCARDS = [
    pytest.param({"color": "red"}, id="unknown-field"),
]


@pytest.mark.parametrize("body", RETRIES)
def test_retry_with_a_bad_body_is_a_422(worker_client, flow_id, card_key, started, body):
    response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/retry", json=body)

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "invalid_request"


@pytest.mark.parametrize("body", DISCARDS)
def test_discard_with_a_bad_body_is_a_422(worker_client, flow_id, card_key, started, body):
    response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/discard", json=body)

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "invalid_request"


def test_discard_of_a_card_that_is_not_there_is_a_404(worker_client, flow_id, placed):
    response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/nodes/n99/discard", json={})

    assert response.status_code == 404, response.text


@pytest.mark.parametrize("body", RESTARTS)
def test_restart_with_a_bad_body_is_a_422(worker_client, flow_id, placed, body):
    response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/restart", json=body)

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "invalid_request"
