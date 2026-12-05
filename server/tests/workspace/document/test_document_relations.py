"""Relations of one document: bundle neighbours, targets, referrers and workflow slot."""
import pytest

from testkit import seed


@pytest.fixture
def bundle(flow, admin_user):
    """Three documents of one Flow in seq order: first <- second (targets first) <- third (targets second)."""
    first = seed.documents.create_document(flow, admin_user, type_code="N", seq=1, title="First")
    second = seed.documents.create_document(flow, admin_user, type_code="T", seq=2, title="Second",
                                            target_id=first["doc_id"])
    third = seed.documents.create_document(flow, admin_user, type_code="N", seq=3, title="Third",
                                           target_id=second["doc_id"], triggered_by=first["doc_id"])
    return first, second, third


def relations(client, document, **params):
    return client.get(f"/api/v1/document/{document['doc_id']}/relations", params=params)


def test_relations_describe_the_neighbours_in_the_bundle(client, flow, bundle):
    first, second, third = bundle

    response = client.get(f"/api/v1/document/{second['doc_id']}/relations")

    assert response.status_code == 200
    group = response.json()["group"]
    assert group["group_id"] == flow["group_id"] and group["title"] == flow["title"]
    assert group["seq"] == 2 and group["document_total"] == 3
    assert group["prev_doc"]["doc_id"] == first["doc_id"] and group["next_doc"]["doc_id"] == third["doc_id"]


def test_relations_of_the_first_and_last_document_have_one_neighbour(client, bundle):
    first, _second, third = bundle

    assert relations(client, first).json()["group"]["prev_doc"] is None
    assert relations(client, third).json()["group"]["next_doc"] is None


def test_relations_name_the_target_and_the_referrers(client, bundle):
    first, second, third = bundle

    body = relations(client, second).json()

    assert body["target"] == {"doc_id": first["doc_id"], "type": "N", "title": "First", "status": "draft"}
    assert [r["doc_id"] for r in body["referenced_by"]] == [third["doc_id"]]
    assert body["triggered_by"] is None and body["superseded_by"] is None


def test_relations_name_the_document_that_triggered_this_one(client, bundle):
    first, _second, third = bundle

    assert relations(client, third).json()["triggered_by"]["doc_id"] == first["doc_id"]


def test_relations_of_an_unplaced_document_have_no_workflow_slot(client, bundle):
    body = relations(client, bundle[1]).json()

    assert body["workflow"]["decided"] is False and body["workflow"]["candidate_slots"] == []
    assert body["revisions"] == [] and body["answers_count"] == 0
    assert body["ai_review_count"] == 0 and body["test_run_count"] == 0


def test_relations_do_not_read_the_body(client, document):
    body = relations(client, document).json()

    assert "content" not in body and body["revision_no"] == 0


def test_relations_of_a_stale_revision_are_a_conflict(client, document):
    response = relations(client, document, revision_no=4)

    assert response.status_code == 409 and response.json()["current_revision_no"] == 0


def test_relations_work_with_the_documents_own_worker_token(worker_client, document):
    assert relations(worker_client, document).status_code == 200
