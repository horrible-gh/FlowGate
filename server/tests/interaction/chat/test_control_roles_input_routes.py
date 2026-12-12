"""PATCH /api/v2/chat/flows/{flow_id}/nodes/{node_key}/roles: bodies the API does not accept."""
import pytest

NOT_USED = {"execution": {"kind": "not_used"}}
BAD_BODIES = [
    pytest.param({}, id="empty"),
    pytest.param({"roles": {"boss": {"kind": "not_used"}}, "expected_settings_version": 0}, id="unknown-role"),
    pytest.param({"roles": NOT_USED, "expected_settings_version": -1}, id="negative-version"),
]


@pytest.mark.parametrize("patch", BAD_BODIES)
def test_roles_change_with_a_bad_body_is_a_422(worker_client, flow_id, placed, card_key, patch):
    response = worker_client.patch(f"/api/v2/chat/flows/{flow_id}/nodes/{card_key}/roles", json=patch)

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "invalid_request"
