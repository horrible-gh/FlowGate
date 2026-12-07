"""Rejection history of a document, kept by the review reject route (``POST /api/v1/documents/{doc_id}/review_transitions/reject``)
and corrected by ``PATCH /api/v1/documents/{doc_id}/rejection_reason``: what each rejection records, how a second one adds to
the history, what an approval leaves alone and how corrections pile up on the latest rejection."""
import pytest

from testkit.seed import flow_workflow
from testkit.seed import flow_workflow_history as history


@pytest.fixture
def pending(flow, admin_user):
    """A document waiting for review."""
    return flow_workflow.filed_document(flow, admin_user, doc_review_status="pending_review")


def correct(client, document, reason):
    response = client.patch(f"/api/v1/documents/{document['doc_id']}/rejection_reason", json={"reason": reason})
    assert response.status_code == 200, response.text
    return response.json()["document"]


def test_the_first_rejection_makes_one_history_item_with_its_author_and_no_response_yet(client, pending, admin_user):
    item = history.reject(client, pending, "first rejection reason")

    assert history.history_of(pending) == [item]
    assert (item["reason"], item["rejected_by"]) == ("first rejection reason", admin_user["user_id"])
    assert item["rejected_at"] and item["rejection_id"].startswith("rej_")
    assert [item[key] for key in ("ai_response", "responded_at", "response_recorded_by", "response_revision_no")] == [None] * 4


def test_a_human_rejection_names_no_review_row(client, pending):
    item = history.reject(client, pending, "by a person")

    assert "review_id" not in item


def test_a_second_rejection_is_added_after_the_first_with_an_id_of_its_own(client, pending):
    first = history.reject(client, pending, "first rejection reason")
    history.reopen(pending)
    second = history.reject(client, pending, "second rejection reason")

    items = history.history_of(pending)
    assert [item["reason"] for item in items] == ["first rejection reason", "second rejection reason"]
    assert items[0] == first and first["rejection_id"] != second["rejection_id"]


def test_the_latest_reason_is_also_kept_in_rejection_reason(client, pending):
    history.reject(client, pending, "first rejection reason")
    history.reopen(pending)
    response = client.post(f"/api/v1/documents/{pending['doc_id']}/review_transitions/reject", json={"comment": "second"})

    assert response.status_code == 200, response.text
    assert response.json()["document"]["rejection_reason"] == "second"
    assert flow_workflow.stored_document(pending["doc_id"])["rejection_reason"] == "second"


def test_approving_leaves_the_history_as_it_was(client, pending):
    item = history.reject(client, pending, "needs work")
    history.reopen(pending)

    response = client.post(f"/api/v1/documents/{pending['doc_id']}/review_transitions/approve", json={})

    assert response.status_code == 200, response.text
    assert response.json()["document"]["doc_review_status"] == "approved"
    assert history.history_of(pending) == [item]


def test_a_document_that_was_never_rejected_has_no_history(client, pending):
    response = client.post(f"/api/v1/documents/{pending['doc_id']}/review_transitions/approve", json={})

    assert response.status_code == 200, response.text
    assert history.history_of(pending) == []


def test_a_refused_rejection_adds_nothing_to_the_history(client, flow, admin_user):
    approved = flow_workflow.filed_document(flow, admin_user, doc_review_status="approved")

    response = client.post(f"/api/v1/documents/{approved['doc_id']}/review_transitions/reject", json={"comment": "too late"})

    assert response.status_code == 409, response.text
    assert history.history_of(approved) == []
    assert flow_workflow.stored_document(approved["doc_id"])["doc_review_status"] == "approved"


def test_a_correction_rewrites_the_latest_item_in_place_and_records_who_and_what_it_replaced(client, pending, admin_user):
    first = history.reject(client, pending, "first rejection reason")

    document = correct(client, pending, "corrected reason")

    items = history.history_of(pending)
    assert document["rejection_reason"] == "corrected reason" and len(items) == 1
    assert (items[0]["reason"], items[0]["rejected_by"], items[0]["rejection_id"]) == (
        "corrected reason", admin_user["user_id"], first["rejection_id"])
    assert [(c["previous_reason"], c["corrected_by"]) for c in items[0]["corrections"]] == [
        ("first rejection reason", admin_user["user_id"])]
    assert items[0]["corrections"][0]["corrected_at"]


def test_corrections_pile_up_on_one_item_without_adding_history(client, pending):
    history.reject(client, pending, "first rejection reason")
    correct(client, pending, "first correction")
    correct(client, pending, "second correction")

    items = history.history_of(pending)
    assert len(items) == 1 and items[0]["reason"] == "second correction"
    assert [c["previous_reason"] for c in items[0]["corrections"]] == ["first rejection reason", "first correction"]


def test_a_correction_after_a_second_rejection_leaves_the_first_item_alone(client, pending):
    first = history.reject(client, pending, "first rejection reason")
    history.reopen(pending)
    history.reject(client, pending, "second rejection reason")

    correct(client, pending, "second, better")

    items = history.history_of(pending)
    assert items[0] == first and "corrections" not in items[0]
    assert items[1]["reason"] == "second, better" and len(items[1]["corrections"]) == 1


def test_a_refused_correction_changes_nothing(client, pending):
    item = history.reject(client, pending, "first rejection reason")

    blank = client.patch(f"/api/v1/documents/{pending['doc_id']}/rejection_reason", json={"reason": "  "})

    assert blank.status_code == 400, blank.text
    assert history.history_of(pending) == [item]
    assert flow_workflow.stored_document(pending["doc_id"])["rejection_reason"] == "first rejection reason"
