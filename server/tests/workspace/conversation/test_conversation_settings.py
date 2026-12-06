"""GET and PATCH /api/v1/documents/{doc_id}/conversation/settings: one person's context checkpoint of a chat."""
import pytest

from testkit.seed import workspace_conversation as chats


def seed_turns(conversation, user, count):
    for number in range(1, count + 1):
        chats.add_user_turn(conversation, user, f"turn {number}")


# ── GET ─────────────────────────────────────────────────────────────────────

def test_chat_without_saved_settings_answers_nulls(client, conversation):
    response = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "doc_id": conversation["doc_id"], "settings": {
        "context_checkpoint_seq": None, "context_checkpoint_kind": None, "updated_at": None}}


def test_settings_are_kept_per_person(api_client, client, conversation, admin_user, member):
    seed_turns(conversation, admin_user, 3)
    client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings", json={"context_checkpoint_seq": 2})

    mine = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings")
    theirs = api_client(member).get(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings")

    assert mine.json()["settings"]["context_checkpoint_seq"] == 2
    assert theirs.json()["settings"]["context_checkpoint_seq"] is None


def test_viewer_may_read_settings(api_client, conversation, viewer):
    response = api_client(viewer).get(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings")

    assert response.status_code == 200


def test_person_without_a_role_on_the_project_may_not_read_settings(api_client, conversation, outsider):
    response = api_client(outsider).get(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings")

    assert response.status_code == 403


def test_reading_settings_without_credentials_is_refused(api_client, conversation):
    response = api_client().get(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings")

    assert response.status_code == 401


def test_settings_of_a_document_that_is_not_a_conversation_are_refused(client, plain_document):
    response = client.get(f"/api/v1/documents/{plain_document['doc_id']}/conversation/settings")

    assert response.status_code == 400
    assert response.json()["detail"] == "Not a conversation document."


def test_settings_of_an_unknown_document_are_not_found(client, flow):
    response = client.get(f"/api/v1/documents/{flow['group_id']}.0099-CH/conversation/settings")

    assert response.status_code == 404


# ── PATCH ───────────────────────────────────────────────────────────────────

def test_checkpoint_without_a_kind_includes_its_message(client, conversation, admin_user):
    seed_turns(conversation, admin_user, 3)

    response = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings",
                            json={"context_checkpoint_seq": 2})

    assert response.status_code == 200
    settings = response.json()["settings"]
    assert settings["context_checkpoint_seq"] == 2 and settings["context_checkpoint_kind"] == "include"
    assert settings["updated_at"] is not None
    stored = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings")
    assert stored.json()["settings"] == settings


def test_checkpoint_with_the_exclude_kind_is_saved(client, conversation, admin_user):
    seed_turns(conversation, admin_user, 3)

    response = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings",
                            json={"context_checkpoint_seq": 3, "context_checkpoint_kind": "exclude"})

    assert response.status_code == 200
    assert response.json()["settings"]["context_checkpoint_kind"] == "exclude"


def test_kind_alone_changes_the_kind_of_the_checkpoint_already_set(client, conversation, admin_user):
    seed_turns(conversation, admin_user, 3)
    client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings", json={"context_checkpoint_seq": 2})

    response = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings",
                            json={"context_checkpoint_kind": "exclude"})

    assert response.status_code == 200
    assert response.json()["settings"]["context_checkpoint_seq"] == 2
    assert response.json()["settings"]["context_checkpoint_kind"] == "exclude"


def test_null_seq_clears_the_checkpoint_and_its_kind(client, conversation, admin_user):
    seed_turns(conversation, admin_user, 3)
    client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings",
                 json={"context_checkpoint_seq": 2, "context_checkpoint_kind": "exclude"})

    response = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings",
                            json={"context_checkpoint_seq": None})

    assert response.status_code == 200
    assert response.json()["settings"]["context_checkpoint_seq"] is None
    assert response.json()["settings"]["context_checkpoint_kind"] is None


def test_viewer_may_save_their_own_checkpoint(api_client, conversation, viewer, admin_user):
    seed_turns(conversation, admin_user, 2)

    response = api_client(viewer).patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings",
                                        json={"context_checkpoint_seq": 1})

    assert response.status_code == 200
    assert response.json()["settings"]["context_checkpoint_seq"] == 1


@pytest.mark.parametrize("sent, field, reason", [
    ({"context_limit": 3}, "context_limit", "unknown_field"),
    ({"context_checkpoint_seq": 99}, "context_checkpoint_seq", "out_of_range"),
    ({"context_checkpoint_seq": 0}, "context_checkpoint_seq", "out_of_range"),
    ({"context_checkpoint_seq": "2"}, "context_checkpoint_seq", "invalid"),
    ({"context_checkpoint_seq": True}, "context_checkpoint_seq", "invalid"),
    ({"context_checkpoint_seq": 1, "context_checkpoint_kind": "later"}, "context_checkpoint_kind", "invalid"),
    ({"context_checkpoint_kind": "exclude"}, "context_checkpoint_kind", "no_checkpoint"),
])
def test_invalid_settings_are_refused_with_the_field_and_reason(client, conversation, admin_user, sent, field, reason):
    seed_turns(conversation, admin_user, 2)

    response = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings", json=sent)

    assert response.status_code == 422
    assert response.json()["ok"] is False and response.json()["code"] == "validation_failed"
    assert response.json()["field"] == field and response.json()["reason"] == reason


def test_refused_settings_leave_the_saved_ones_alone(client, conversation, admin_user):
    seed_turns(conversation, admin_user, 2)
    client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings", json={"context_checkpoint_seq": 1})

    refused = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings",
                           json={"context_checkpoint_seq": 99})

    assert refused.status_code == 422
    stored = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings")
    assert stored.json()["settings"]["context_checkpoint_seq"] == 1


def test_body_that_is_not_an_object_is_refused(client, conversation):
    response = client.patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings", json=[1, 2])

    assert response.status_code == 422


def test_person_without_a_role_on_the_project_may_not_save_settings(api_client, conversation, outsider):
    response = api_client(outsider).patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings",
                                          json={"context_checkpoint_seq": 1})

    assert response.status_code == 403


def test_saving_settings_without_credentials_is_refused(api_client, conversation):
    response = api_client().patch(f"/api/v1/documents/{conversation['doc_id']}/conversation/settings",
                                  json={"context_checkpoint_seq": 1})

    assert response.status_code == 401


def test_saving_settings_of_a_document_that_is_not_a_conversation_is_refused(client, plain_document):
    response = client.patch(f"/api/v1/documents/{plain_document['doc_id']}/conversation/settings",
                            json={"context_checkpoint_seq": 1})

    assert response.status_code == 400
    assert response.json()["detail"] == "Not a conversation document."


def test_saving_settings_of_an_unknown_document_is_not_found(client, flow):
    response = client.patch(f"/api/v1/documents/{flow['group_id']}.0099-CH/conversation/settings",
                            json={"context_checkpoint_seq": 1})

    assert response.status_code == 404
