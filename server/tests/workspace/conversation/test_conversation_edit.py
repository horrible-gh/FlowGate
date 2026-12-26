"""PATCH /api/v1/documents/{doc_id}/conversation/turns/{seq}: an author edits or deletes their own message."""
import pytest

from testkit.seed import workspace_conversation as chats


def edit(version=1, **fields):
    return {"expected_version": version, **fields}


# ── edit and delete ─────────────────────────────────────────────────────────

def test_author_edits_the_body_and_the_version_moves_on(client, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "original")
    chats.add_user_turn(conversation, admin_user, "later turn")

    response = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1", json=edit(body="fixed"))

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True and body["head_seq"] == 2
    assert body["turn"]["seq"] == 1 and body["turn"]["body"] == "fixed" and body["turn"]["message_version"] == 2
    assert body["turn"]["edited_at"] is not None and body["turn"]["deleted_at"] is None
    turns = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns").json()["turns"]
    assert [t["body"] for t in turns] == ["fixed", "later turn"]


def test_edited_body_is_normalized(client, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "original")

    response = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1",
                            json=edit(body="  fixed  \r\nagain \r\n"))

    assert response.json()["turn"]["body"] == "fixed\nagain"


def test_author_deletes_the_message_and_its_seq_stays(client, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "original")

    response = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1", json=edit(delete=True))

    assert response.status_code == 200
    turn = response.json()["turn"]
    assert turn["seq"] == 1 and turn["body"] == "" and turn["deleted_at"] is not None and turn["message_version"] == 2
    assert response.json()["head_seq"] == 1


def test_deleting_an_already_deleted_message_is_accepted(client, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "original")
    client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1", json=edit(delete=True))

    response = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1", json=edit(2, delete=True))

    assert response.status_code == 200
    assert response.json()["turn"]["deleted_at"] is not None


def test_editing_a_deleted_message_is_a_conflict(client, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "original")
    client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1", json=edit(delete=True))

    response = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1",
                            json=edit(2, body="again"))

    assert response.status_code == 409
    assert "deleted" in response.json()["detail"]


def test_edit_with_an_outdated_version_is_a_conflict(client, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "original")
    client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1", json=edit(body="first edit"))

    response = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1",
                            json=edit(1, body="second edit"))

    assert response.status_code == 409
    assert "Reload" in response.json()["detail"]


def test_member_edits_their_own_message(api_client, conversation, member):
    chats.add_user_turn(conversation, member, "mine")

    response = api_client(member).patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1",
                                        json=edit(body="still mine"))

    assert response.status_code == 200
    assert response.json()["turn"]["body"] == "still mine"


# ── input errors ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("sent", [
    {"expected_version": 1, "extra": "field", "body": "x"},
    {"expected_version": 1, "delete": "yes"},
    {"expected_version": 1},
    {"expected_version": 1, "body": 5},
    {"body": "x"},
    {"body": "x", "expected_version": 0},
    {"body": "x", "expected_version": "1"},
    {"body": "x", "expected_version": True},
])
def test_invalid_patch_is_refused(client, conversation, admin_user, sent):
    chats.add_user_turn(conversation, admin_user, "original")

    response = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1", json=sent)

    assert response.status_code == 422
    assert isinstance(response.json()["detail"], str)


def test_blank_edited_body_is_refused(client, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "original")

    response = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1", json=edit(body="  \n "))

    assert response.status_code == 422
    assert "must not be empty" in response.json()["detail"]


def test_text_of_a_message_with_images_can_be_emptied(client, conversation, admin_user):
    image, _ = chats.add_image_turn(conversation, admin_user)

    response = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1", json=edit(body=" "))

    assert response.status_code == 200
    turn = response.json()["turn"]
    assert turn["body"] == "" and turn["deleted_at"] is None
    assert [i["image_id"] for i in turn["images"]] == [image["image_id"]]


def test_edit_that_links_an_unknown_file_is_refused_with_its_key(client, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "original")

    response = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1",
                            json=edit(body="see [f](fg-attachment:nosuchkey)"))

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "attachment_link_unknown"
    assert response.json()["detail"]["unknown_keys"] == ["nosuchkey"]


def test_non_numeric_seq_is_refused(client, conversation):
    response = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/first", json=edit(body="x"))

    assert response.status_code == 422


# ── whose message, which conversation ───────────────────────────────────────

def test_message_that_does_not_exist_is_not_found(client, conversation):
    response = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/9", json=edit(body="x"))

    assert response.status_code == 404
    assert response.json()["detail"] == "Message not found."


def test_another_persons_message_may_not_be_changed(api_client, conversation, admin_user, member):
    chats.add_user_turn(conversation, admin_user, "not yours")

    response = api_client(member).patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1",
                                        json=edit(body="mine now"))

    assert response.status_code == 403
    assert response.json()["detail"] == "Only the author may change a user message."


def test_an_ai_message_may_not_be_changed(client, conversation, admin_user):
    chats.add_ai_turn(conversation, admin_user, "answer", display_name="Codex")

    response = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1", json=edit(body="x"))

    assert response.status_code == 403


def test_disposed_flow_keeps_its_messages(client, flow, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "original")
    chats.dispose_flow(flow)

    response = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1", json=edit(body="x"))

    assert response.status_code == 409
    assert "disposed" in response.json()["detail"]


def test_document_that_is_not_a_conversation_is_refused(client, plain_document):
    response = client.patch(f"/api/v1/documents/{plain_document['doc_id']}/conversation/turns/1", json=edit(body="x"))

    assert response.status_code == 400
    assert response.json()["detail"] == "Not a conversation document."


def test_unknown_document_is_not_found(client, flow):
    response = client.patch(f"/api/v1/documents/{flow['group_id']}.0099-CH/conversation/turns/1", json=edit(body="x"))

    assert response.status_code == 404


# ── who may edit ────────────────────────────────────────────────────────────

def test_viewer_may_not_edit(api_client, conversation, viewer, admin_user):
    chats.add_user_turn(conversation, admin_user, "original")

    response = api_client(viewer).patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1",
                                        json=edit(body="x"))

    assert response.status_code == 403


def test_person_without_a_role_on_the_project_may_not_edit(api_client, conversation, outsider):
    response = api_client(outsider).patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1",
                                          json=edit(body="x"))

    assert response.status_code == 403


def test_edit_without_credentials_is_refused(api_client, conversation):
    response = api_client().patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1",
                                  json=edit(body="x"))

    assert response.status_code == 401


def test_worker_token_may_not_edit(api_client, conversation, chat_token):
    response = api_client(token=chat_token["raw_token"]).patch(
        f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/1", json=edit(body="x"))

    assert response.status_code == 401


def test_deleting_a_message_scrubs_its_images_from_the_turn(client, conversation, admin_user):
    chats.add_image_turn(conversation, admin_user)
    url = f"/api/v1/documents/{conversation['doc_id']}/conversation/turns"
    before = client.get(url).json()["turns"][0]["images"]

    response = client.patch(f"{url}/1", json=edit(delete=True))

    assert len(before) == 1
    assert response.status_code == 200 and response.json()["turn"]["images"] == []
    assert client.get(url).json()["turns"][0]["images"] == []
