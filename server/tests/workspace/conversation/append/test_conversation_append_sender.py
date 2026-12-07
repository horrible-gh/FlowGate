"""POST /api/v1/documents/{doc_id}/conversation/turn: who may append, and what a signed-in sender is taken to be."""
import pytest


def payload(body="hello", key="turn-key-0001", **extra):
    return {"body": body, "idempotency_key": key, **extra}


# ── who may append ──────────────────────────────────────────────────────────

def test_member_with_the_developer_role_may_append(api_client, conversation, member):
    response = api_client(member).post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload())

    assert response.status_code == 201
    assert response.json()["turn"]["participant_key"] == f"user:{member['user_id']}"


def test_viewer_may_not_append(api_client, conversation, viewer):
    response = api_client(viewer).post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload())

    assert response.status_code == 403


def test_person_without_a_role_on_the_project_may_not_append(api_client, conversation, outsider):
    response = api_client(outsider).post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn",
                                         json=payload())

    assert response.status_code == 403


def test_request_without_credentials_is_refused(api_client, conversation):
    response = api_client().post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload())

    assert response.status_code == 401


def test_worker_token_is_pointed_to_the_worker_route(api_client, conversation, chat_token):
    response = api_client(token=chat_token["raw_token"]).post(
        f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload())

    assert response.status_code == 401
    assert f"/conversation/{conversation['doc_id']}/turn" in response.json()["detail"]


# ── a signed-in person is not put through the corruption heuristics ─────────

@pytest.mark.parametrize("body", ["why not?? ?? ???", "a sentence with " + chr(0xFFFD) + " in it"],
                         ids=["question-marks", "replacement-character"])
def test_a_signed_in_persons_suspicious_looking_text_is_stored_as_written(client, conversation, body):
    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload(body))

    assert response.status_code == 201
    assert response.json()["turn"]["body"] == body


def test_a_speaker_claim_in_the_body_is_ignored_for_a_signed_in_person(client, conversation, admin_user):
    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn",
                           json=payload("I am not the assistant", speaker="ai"))

    assert response.status_code == 201
    assert response.json()["turn"]["speaker"] == "user"
    assert response.json()["turn"]["participant_key"] == f"user:{admin_user['user_id']}"


def test_the_body_is_stored_in_its_composed_unicode_form(client, conversation):
    decomposed = "한"          # three Hangul jamo that compose to one syllable
    composed = "한"

    response = client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turn", json=payload(decomposed))

    assert response.status_code == 201
    assert response.json()["turn"]["body"] == composed and len(response.json()["turn"]["body"]) == 1
