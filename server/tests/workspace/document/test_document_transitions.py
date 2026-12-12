"""The document status table behind the transition routes."""
import pytest

from testkit import seed


# ── POST /api/v1/documents/{doc_id}/transitions: the status table ───────────

ALLOWED = [("draft", "open"), ("draft", "cancelled"), ("open", "in_review"), ("open", "cancelled"),
           ("in_review", "approved"), ("in_review", "rejected"), ("rejected", "open"),
           ("rejected", "cancelled"), ("approved", "closed"), ("approved", "archived"),
           ("closed", "archived")]
FORBIDDEN = [("draft", "approved"), ("draft", "closed"), ("open", "approved"), ("in_review", "open"),
             ("rejected", "approved"), ("approved", "open"), ("closed", "approved"),
             ("cancelled", "open"), ("archived", "closed")]


@pytest.mark.parametrize("source,target", ALLOWED)
def test_allowed_transition_moves_the_document(client, flow, admin_user, source, target):
    doc = seed.documents.create_document(flow, admin_user, type_code="N", status=source)

    response = client.post(f"/api/v1/documents/{doc['doc_id']}/transitions", json={"to_state": target})

    assert response.status_code == 200 and response.json()["status"] == target
    assert client.get(f"/api/v1/documents/{doc['doc_id']}").json()["status"] == target


@pytest.mark.parametrize("source,target", FORBIDDEN)
def test_forbidden_transition_is_refused_and_keeps_the_status(client, flow, admin_user, source, target):
    doc = seed.documents.create_document(flow, admin_user, type_code="N", status=source)

    response = client.post(f"/api/v1/documents/{doc['doc_id']}/transitions", json={"to_state": target})

    assert response.status_code == 422 and "Invalid transition" in response.json()["detail"]
    assert client.get(f"/api/v1/documents/{doc['doc_id']}").json()["status"] == source


def test_transition_walks_the_whole_review_path_and_can_resubmit_after_rejection(client, document):
    path = ["open", "in_review", "rejected", "open", "in_review", "approved", "closed", "archived"]
    for target in path:
        response = client.post(f"/api/v1/documents/{document['doc_id']}/transitions", json={"to_state": target})
        assert response.status_code == 200, (target, response.json())

    assert client.get(f"/api/v1/documents/{document['doc_id']}").json()["status"] == "archived"


def test_transition_rpc_route_moves_the_document(client, document):
    response = client.post("/api/v1/documents/transitions", json={"doc_id": document["doc_id"], "to_state": "open"})

    assert response.status_code == 200 and response.json()["status"] == "open"


def test_transition_without_credentials_is_refused(api_client, document):
    response = api_client().post(f"/api/v1/documents/{document['doc_id']}/transitions", json={"to_state": "open"})

    assert response.status_code == 401


def test_transition_without_project_membership_is_refused(api_client, outsider, document):
    response = api_client(outsider).post(f"/api/v1/documents/{document['doc_id']}/transitions",
                                         json={"to_state": "open"})

    assert response.status_code == 403


def test_transition_without_target_state_is_refused(client, document):
    assert client.post(f"/api/v1/documents/{document['doc_id']}/transitions", json={}).status_code == 422


def test_transition_of_a_missing_document_is_not_found(client, flow):
    response = client.post(f"/api/v1/documents/{flow['group_id']}.0099-T/transitions", json={"to_state": "open"})

    assert response.status_code == 404


# ── interrupted and recovered transitions ───────────────────────────────────

def test_transition_that_loses_the_race_is_a_conflict_and_keeps_the_winner(client, flow, admin_user, racing_writer):
    doc = seed.documents.create_document(flow, admin_user, type_code="N", status="in_review")
    racing_writer.wins_next_transition("rejected")

    response = client.post(f"/api/v1/documents/{doc['doc_id']}/transitions", json={"to_state": "approved"})

    assert response.status_code == 409 and "conflict" in response.json()["detail"]
    assert client.get(f"/api/v1/documents/{doc['doc_id']}").json()["status"] == "rejected"


def test_transition_retried_from_the_winning_state_after_a_conflict_succeeds(client, flow, admin_user, racing_writer):
    doc = seed.documents.create_document(flow, admin_user, type_code="N", status="in_review")
    racing_writer.wins_next_transition("rejected")
    assert client.post(f"/api/v1/documents/{doc['doc_id']}/transitions", json={"to_state": "approved"}).status_code == 409

    retry = client.post(f"/api/v1/documents/{doc['doc_id']}/transitions", json={"to_state": "open"})

    assert retry.status_code == 200 and retry.json()["status"] == "open"
    assert client.get(f"/api/v1/documents/{doc['doc_id']}").json()["status"] == "open"
