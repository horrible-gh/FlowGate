"""The worker submission endpoint: a worker token sends a whole document body to POST /inbox."""
import pytest

from testkit import seed


@pytest.fixture
def saved_document(document, save_body):
    save_body(document, "# Deploy instruction\n\nFirst draft.\n")
    return document


def revision_of(client, document):
    return client.get(f"/api/v1/document/{document['doc_id']}").json()["revision_no"]


def edit_body(document, content, **extra):
    return {"action": "edit", "project": document["project_id"], "module": document["module"],
            "group_name": document["group_id"], "doc_id": document["doc_id"],
            "edit_reason": "user_comment", "content": content, **extra}


def test_a_worker_dry_run_edit_is_checked_and_not_stored(client, saved_document, worker_client):
    revision = revision_of(client, saved_document)

    response = worker_client.post("/api/v1/inbox", json=edit_body(
        saved_document, "# Deploy instruction\n\nSecond draft.\n", dry_run=True))

    assert response.status_code == 200, response.json()
    assert response.json()["ok"] is True
    assert revision_of(client, saved_document) == revision


def test_an_expected_revision_on_a_document_outside_a_card_is_an_unknown_field(client, saved_document, worker_client):
    revision = revision_of(client, saved_document)

    response = worker_client.post("/api/v1/inbox", json=edit_body(
        saved_document, "# Deploy instruction\n\nSecond draft.\n", expected_revision=revision))

    assert response.status_code == 422, response.json()
    assert response.json()["error"]["params"]["errors"] == [{"field": "expected_revision", "reason": "unknown_field"}]
    assert revision_of(client, saved_document) == revision


def test_a_submission_without_a_bearer_is_unauthorized(api_client, document):
    response = api_client().post("/api/v1/inbox", json=edit_body(document, "x"))

    assert response.status_code == 401


def test_a_submission_with_an_unknown_token_is_unauthorized(api_client, document):
    response = api_client(token="not-a-real-token").post("/api/v1/inbox", json=edit_body(document, "x"))

    assert response.status_code == 401


def test_a_submission_with_an_unknown_action_is_an_input_error(api_client, document, admin_user):
    token = seed.tokens.issue_worker_token(document, admin_user, action_scope="new")["raw_token"]

    response = api_client(token=token).post("/api/v1/inbox", json={"action": "dance", "project": document["project_id"]})

    assert response.status_code == 400


def test_a_submission_that_is_not_json_is_an_input_error(api_client, document, admin_user):
    token = seed.tokens.issue_worker_token(document, admin_user, action_scope="new")["raw_token"]

    response = api_client(token=token).post("/api/v1/inbox", content=b"{not json",
                                            headers={"Content-Type": "application/json"})

    assert response.status_code == 400
