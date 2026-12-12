"""POST /api/v1/documents/{doc_id}/conversation/read: a signed-in person records how far they have read."""
import pytest

from testkit.seed import workspace_conversation as chats


def seed_turns(conversation, user, count):
    for number in range(1, count + 1):
        chats.add_user_turn(conversation, user, f"turn {number}")


# ── POST read ───────────────────────────────────────────────────────────────

def test_read_boundary_moves_forward_and_is_returned(client, conversation, admin_user):
    seed_turns(conversation, admin_user, 3)

    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/read", json={"last_read_seq": 2})

    assert response.status_code == 200
    assert response.json()["ok"] is True and response.json()["head_seq"] == 3
    assert response.json()["me"]["last_read_seq"] == 2 and response.json()["me"]["kind"] == "user"


def test_read_boundary_never_passes_the_head(client, conversation, admin_user):
    seed_turns(conversation, admin_user, 3)

    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/read", json={"last_read_seq": 99})

    assert response.json()["me"]["last_read_seq"] == 3


def test_read_boundary_never_moves_backward(client, conversation, admin_user):
    seed_turns(conversation, admin_user, 3)
    client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/read", json={"last_read_seq": 3})

    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/read", json={"last_read_seq": 1})

    assert response.status_code == 200
    assert response.json()["me"]["last_read_seq"] == 3


def test_delivered_reason_moves_the_read_boundary_too(client, conversation, admin_user):
    seed_turns(conversation, admin_user, 3)

    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/read",
                           json={"last_read_seq": 2, "reason": "delivered"})

    assert response.status_code == 200
    assert response.json()["me"]["last_read_seq"] == 2


def test_reader_who_never_wrote_gets_a_participant_row(api_client, conversation, admin_user, member):
    seed_turns(conversation, admin_user, 2)

    response = api_client(member).post(f"/api/v1/documents/{conversation['doc_id']}/conversation/read",
                                       json={"last_read_seq": 1})

    me = response.json()["me"]
    assert response.status_code == 200
    assert me["participant_key"] == f"user:{member['user_id']}" and me["last_read_seq"] == 1
    assert me["first_seen_seq"] == 0 and me["last_written_seq"] == 0


@pytest.mark.parametrize("sent", [{"last_read_seq": -1}, {"last_read_seq": 1, "reason": "seen"}, {}, {"last_read_seq": "two"}])
def test_invalid_read_mark_is_refused(client, conversation, sent):
    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/read", json=sent)

    assert response.status_code == 422


def test_viewer_may_record_a_read_boundary(api_client, conversation, viewer, admin_user):
    seed_turns(conversation, admin_user, 1)

    response = api_client(viewer).post(f"/api/v1/documents/{conversation['doc_id']}/conversation/read",
                                       json={"last_read_seq": 1})

    assert response.status_code == 200
    assert response.json()["me"]["last_read_seq"] == 1


def test_person_without_a_role_on_the_project_may_not_record_a_read_boundary(api_client, conversation, outsider):
    response = api_client(outsider).post(f"/api/v1/documents/{conversation['doc_id']}/conversation/read",
                                         json={"last_read_seq": 1})

    assert response.status_code == 403


def test_recording_a_read_boundary_without_credentials_is_refused(api_client, conversation):
    response = api_client().post(f"/api/v1/documents/{conversation['doc_id']}/conversation/read",
                                 json={"last_read_seq": 1})

    assert response.status_code == 401


def test_read_boundary_of_a_document_that_is_not_a_conversation_is_refused(client, plain_document):
    response = client.post(f"/api/v1/documents/{plain_document['doc_id']}/conversation/read", json={"last_read_seq": 1})

    assert response.status_code == 400
    assert response.json()["detail"] == "Not a conversation document."


def test_read_boundary_of_an_unknown_document_is_not_found(client, flow):
    response = client.post(f"/api/v1/documents/{flow['group_id']}.0099-CH/conversation/read",
                           json={"last_read_seq": 1})

    assert response.status_code == 404
