"""``GET /api/v2/ai/flows/{flow_id}/nodes/{node_key}``: the one-card read of a card's AI, which reads only its own card
of the executed revision, without neighbours; another card and the latest definition are refused before the Flow is
read."""


def node_get(api_client, card_ai, node_key, **params):
    flow_id = card_ai["flow"]["group_id"]
    return api_client(token=card_ai["token"]).get(f"/api/v2/ai/flows/{flow_id}/nodes/{node_key}", params=params)


def test_the_card_ai_reads_its_own_card_detail(api_client, card_ai):
    response = node_get(api_client, card_ai, card_ai["key"])

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["flow_id"] == card_ai["flow"]["group_id"] and body["flow_name"]
    assert body["scope"]["kind"] == "node" and body["scope"]["node_key"] == card_ai["key"]
    assert body["scope_limited"] is True
    assert body["view"]["mode"] == "revision"
    assert body["card"]["node_key"] == card_ai["key"]
    assert body["canvas"]["node_key"] == card_ai["key"] and body["canvas"]["card_name"]
    assert body["canvas"]["editable"] == {"structure": False, "position": False, "title": False}
    assert "integration_blocked_by" not in (body["canvas"]["node_run"] or {})


def test_the_card_ai_cannot_read_a_card_that_is_not_its_own(api_client, card_ai):
    response = node_get(api_client, card_ai, "no_such_card")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "flow_access_denied"


def test_the_card_ai_cannot_read_the_latest_definition_of_its_card(api_client, card_ai):
    response = node_get(api_client, card_ai, card_ai["key"], view="latest")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "flow_access_denied"


def test_the_card_detail_read_takes_no_query_but_a_view(api_client, card_ai):
    response = node_get(api_client, card_ai, card_ai["key"], color="red")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_a_card_detail_read_without_a_token_is_unauthorized(api_client, flow):
    response = api_client().get(f"/api/v2/ai/flows/{flow['group_id']}/nodes/any_card")

    assert response.status_code == 401
