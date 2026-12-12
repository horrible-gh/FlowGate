"""POST /api/v1/conversation/{doc_id}/turn: input, token and conversation-state errors."""
from testkit import seed
from testkit.seed import workspace_conversation as chats


def payload(token, body="done", **extra):
    return {"body": body, "idempotency_key": token["token_id"], **extra}


# ── input and identity errors ───────────────────────────────────────────────

def test_idempotency_key_must_be_the_token_id(worker_client, conversation):
    response = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn",
                                  json={"body": "done", "idempotency_key": "sess_not_the_token"})

    assert response.status_code == 422
    assert "token id" in response.json()["error_message"]


def test_body_that_is_not_json_is_refused(worker_client, conversation):
    response = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn", content=b"{not json",
                                  headers={"Content-Type": "application/json"})

    assert response.status_code == 400
    assert response.json()["error_message"] == "Request body is not valid JSON"


def test_missing_body_field_is_refused_with_the_field_name(worker_client, conversation, chat_token):
    response = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn",
                                  json={"idempotency_key": chat_token["token_id"]})

    assert response.status_code == 422
    assert response.json()["error_message"].startswith("body")


def test_blank_body_is_refused(worker_client, conversation, chat_token):
    response = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn",
                                  json=payload(chat_token, body="  \n "))

    assert response.status_code == 422
    assert "must not be empty" in response.json()["error_message"]


def test_token_of_another_conversation_is_refused(worker_client, flow, conversation, admin_user):
    other = seed.conversations.create_conversation(flow, admin_user, title="Other chat")

    response = worker_client.post(f"/api/v1/conversation/{other['doc_id']}/turn",
                                  json={"body": "done", "idempotency_key": "tok"})

    assert response.status_code == 403
    assert response.json()["error_message"] == "Context binding mismatch. Use the correct token."


def test_token_that_is_not_a_chat_token_is_refused(api_client, conversation, admin_user):
    edit_token = seed.tokens.issue_worker_token(conversation, admin_user, action_scope="edit")

    response = api_client(token=edit_token["raw_token"]).post(
        f"/api/v1/conversation/{conversation['doc_id']}/turn", json=payload(edit_token))

    assert response.status_code == 403


def test_request_without_a_token_is_refused(api_client, conversation):
    response = api_client().post(f"/api/v1/conversation/{conversation['doc_id']}/turn",
                                 json={"body": "done", "idempotency_key": "tok"})

    assert response.status_code == 401


def test_signed_in_session_is_not_a_worker_token(client, conversation):
    response = client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn",
                           json={"body": "done", "idempotency_key": "tok"})

    assert response.status_code == 401


def test_unknown_conversation_is_not_found(worker_client, flow, chat_token):
    response = worker_client.post(f"/api/v1/conversation/{flow['group_id']}.0099-CH/turn", json=payload(chat_token))

    assert response.status_code == 404


def test_disposed_flow_takes_no_worker_turn(worker_client, flow, conversation, chat_token):
    chats.dispose_flow(flow)

    response = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn", json=payload(chat_token))

    assert response.status_code == 409
    assert "disposed" in response.json()["error_message"]


def test_closed_conversation_takes_no_worker_turn(worker_client, conversation, chat_token):
    chats.close_conversation(conversation)

    response = worker_client.post(f"/api/v1/conversation/{conversation['doc_id']}/turn", json=payload(chat_token))

    assert response.status_code == 422
    assert "closed" in response.json()["error_message"]
