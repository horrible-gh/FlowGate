"""POST /api/v1/documents/{doc_id}/conversation/turn: input errors and the document or Flow state that refuse a turn."""
import pytest

from testkit.seed import workspace_conversation as chats


def payload(body="hello", key="turn-key-0001", **extra):
    return {"body": body, "idempotency_key": key, **extra}


# ── input errors ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("sent", [
    {"body": "   \n ", "idempotency_key": "turn-key-0001"},
    {"body": "", "idempotency_key": "turn-key-0001"},
    {"body": "", "idempotency_key": "turn-key-0001", "images": []},
    {"idempotency_key": "turn-key-0001"},
    {"body": "hello"},
    {"body": "hello", "idempotency_key": None},
])
def test_missing_or_blank_input_is_refused(client, conversation, sent):
    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=sent)

    assert response.status_code == 422


def test_body_over_the_size_limit_is_refused(client, conversation):
    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn",
                           json=payload("x" * 65_537))

    assert response.status_code == 422
    assert "size limit" in response.json()["detail"]


@pytest.mark.parametrize("key", ["short", "k" * 201])
def test_idempotency_key_outside_8_to_200_characters_is_refused(client, conversation, key):
    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload(key=key))

    assert response.status_code == 422
    assert "8..200" in response.json()["detail"]


def test_negative_based_on_seq_is_refused_and_leaves_no_turn(client, conversation):
    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn",
                           json=payload(based_on_seq=-1))

    assert response.status_code == 422
    after = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload("ok", key="turn-key-0002"))
    assert after.json()["turn"]["seq"] == 1


def test_based_on_seq_ahead_of_the_head_is_refused_and_leaves_no_turn(client, conversation):
    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn",
                           json=payload(based_on_seq=5))

    assert response.status_code == 422
    assert "ahead of head_seq" in response.json()["detail"]
    after = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload("ok", key="turn-key-0002"))
    assert after.json()["turn"]["seq"] == 1


def test_attachment_link_to_an_unknown_file_is_refused_with_its_key(client, conversation):
    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn",
                           json=payload("see [file](fg-attachment:nosuchkey)"))

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "attachment_link_unknown"
    assert response.json()["detail"]["unknown_keys"] == ["nosuchkey"]


def test_image_ids_that_are_not_uploaded_images_are_refused(client, conversation):
    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn",
                           json=payload(images=["not-an-image-id"]))

    assert response.status_code == 422
    assert response.json()["detail"] == "message_image_invalid_link"


def test_images_without_text_that_are_unknown_or_another_persons_leave_no_turn(client, conversation, member):
    theirs = chats.upload_image(conversation, member)["image_id"]
    url = f"/api/v1/documents/{conversation['doc_id']}/conversation/turn"

    for number, ids in enumerate((["not-an-image-id"], ["img_" + "0" * 32], [theirs])):
        response = client.post(url, json=payload("", key=f"turn-key-100{number}", images=ids))
        assert response.status_code == 422 and response.json()["detail"] == "message_image_invalid_link"

    after = client.post(url, json=payload("ok", key="turn-key-0002"))
    assert after.json()["turn"]["seq"] == 1


def test_audio_id_that_is_not_an_uploaded_audio_is_refused(client, conversation):
    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn",
                           json=payload("", audio_id="not-an-audio-id"))

    assert response.status_code == 422
    assert response.json()["detail"] == "message_audio_invalid"


# ── document and flow state ─────────────────────────────────────────────────

def test_document_that_is_not_a_conversation_is_refused(client, plain_document):
    response = client.post(f"/api/v1/documents/{plain_document['doc_id']}/conversation/turn", json=payload())

    assert response.status_code == 400
    assert response.json()["detail"] == "Not a conversation document."


def test_unknown_document_is_not_found(client, flow):
    response = client.post(f"/api/v1/documents/{flow['group_id']}.0099-CH/conversation/turn", json=payload())

    assert response.status_code == 404


def test_disposed_flow_takes_no_new_turns(client, flow, conversation):
    chats.dispose_flow(flow)

    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload())

    assert response.status_code == 409
    assert "disposed" in response.json()["detail"]


def test_closed_conversation_takes_no_new_turns(client, conversation):
    chats.close_conversation(conversation)

    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload())

    assert response.status_code == 422
    assert response.json()["detail"] == "Conversation is closed for new turns."


def test_conversation_whose_migration_failed_is_read_only(client, conversation):
    chats.mark_migration_failed(conversation)

    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload())

    assert response.status_code == 409
    assert "read-only" in response.json()["detail"]
