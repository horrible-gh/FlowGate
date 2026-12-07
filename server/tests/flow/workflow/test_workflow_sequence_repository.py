"""Workflow sequence storage: the unique constraints of ``workflow_sequences`` / ``workflow_sequence_items`` and the claim of a
slot by a result document, called through the public functions of ``flow/workflow/repository``.

A sequence belongs to one root document; an item number is unique inside its sequence; a result document can sit in one slot
only; and a claim of a slot is a conditional UPDATE, so of several claims of one slot exactly one wins.
"""
import threading

import pytest

from flowgate.flow.workflow.repository import workflow_item_results, workflow_sequences
from testkit import seed
from testkit.seed import flow_workflow

WAIT_SECONDS = 30


@pytest.fixture
def slots(decided):
    """``(sequence, items)`` of the decided root: item 1 is the instruction T, item 2 its report TR."""
    sequence = workflow_sequences.get_sequence_by_doc_id(decided["doc_id"])
    return sequence, workflow_sequences.get_sequence_items(sequence["id"])


def new_document(flow, admin_user, type_code="T"):
    return seed.documents.create_document(flow, admin_user, type_code=type_code)


def items_of(sequence):
    return workflow_sequences.get_sequence_items(sequence["id"])


# ── unique constraints ──

def test_a_root_document_has_one_sequence(root):
    workflow_sequences.insert_sequence(root["doc_id"])

    with pytest.raises(Exception):
        workflow_sequences.insert_sequence(root["doc_id"])

    assert workflow_sequences.get_sequence_by_doc_id(root["doc_id"])["doc_id"] == root["doc_id"]


def test_an_item_number_is_unique_inside_its_sequence(slots):
    sequence, items = slots

    with pytest.raises(Exception):
        workflow_sequences.insert_sequence_item(sequence["id"], items[0]["item_seq"], "N", "Again", "R", 9)

    assert [item["item_seq"] for item in items_of(sequence)] == [1, 2]


def test_items_come_back_in_sort_order_and_the_highest_number_is_the_last_one_added(slots):
    sequence, items = slots
    assert [item["type"] for item in items] == ["T", "TR"]
    assert workflow_sequences.get_max_item_seq(sequence["id"]) == 2

    workflow_sequences.insert_sequence_item(sequence["id"], 7, "N", "Late", "R", 9)

    assert [item["item_seq"] for item in items_of(sequence)] == [1, 2, 7]
    assert workflow_sequences.get_max_item_seq(sequence["id"]) == 7


def test_a_result_document_cannot_hold_two_slots(flow, admin_user, slots):
    sequence, items = slots
    report = new_document(flow, admin_user)
    workflow_sequences.claim_item_result_doc_id(items[0]["id"], report["doc_id"])

    with pytest.raises(Exception):
        workflow_sequences.claim_item_result_doc_id(items[1]["id"], report["doc_id"])

    assert [item["result_doc_id"] for item in items_of(sequence)] == [report["doc_id"], None]
    assert workflow_sequences.find_duplicate_result_doc_slots() == []


# ── claim of a slot ──

def test_claiming_an_empty_slot_fills_it_and_claiming_it_again_with_the_same_document_changes_nothing(
        flow, admin_user, slots):
    sequence, items = slots
    report = new_document(flow, admin_user)

    first = workflow_sequences.claim_item_result_doc_id(items[0]["id"], report["doc_id"])
    again = workflow_sequences.claim_item_result_doc_id(items[0]["id"], report["doc_id"])

    assert first["result_doc_id"] == again["result_doc_id"] == report["doc_id"]
    assert [item["result_doc_id"] for item in items_of(sequence)] == [report["doc_id"], None]


def test_claiming_a_slot_another_document_holds_leaves_the_holder_in_it(flow, admin_user, slots):
    sequence, items = slots
    holder, later = new_document(flow, admin_user), new_document(flow, admin_user)
    workflow_sequences.claim_item_result_doc_id(items[0]["id"], holder["doc_id"])

    answer = workflow_sequences.claim_item_result_doc_id(items[0]["id"], later["doc_id"])

    assert answer["result_doc_id"] == holder["doc_id"]
    assert workflow_sequences.get_item_by_result_doc_id(later["doc_id"]) is None


def test_claiming_a_slot_that_does_not_exist_answers_nothing(flow, admin_user):
    report = new_document(flow, admin_user)

    assert workflow_sequences.claim_item_result_doc_id(999999, report["doc_id"]) is None


def test_of_several_claims_of_one_slot_at_the_same_time_exactly_one_wins(flow, admin_user, slots):
    sequence, items = slots
    documents = [new_document(flow, admin_user) for _ in range(4)]
    barrier = threading.Barrier(len(documents))
    answers: dict = {}

    def claim(document):
        barrier.wait(WAIT_SECONDS)
        answers[document["doc_id"]] = workflow_sequences.claim_item_result_doc_id(items[0]["id"], document["doc_id"])

    threads = [threading.Thread(target=claim, args=(document,)) for document in documents]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(WAIT_SECONDS)

    stored = items_of(sequence)[0]["result_doc_id"]
    assert stored in {document["doc_id"] for document in documents}
    assert sorted(answers) == sorted(document["doc_id"] for document in documents)
    assert {row["result_doc_id"] for row in answers.values()} == {stored}
    assert [doc_id for doc_id, row in answers.items() if row["result_doc_id"] == doc_id] == [stored]


def test_the_slot_of_a_result_document_is_found_by_the_document(flow, admin_user, slots):
    sequence, items = slots
    report = new_document(flow, admin_user)
    workflow_sequences.claim_item_result_doc_id(items[1]["id"], report["doc_id"])

    assert workflow_sequences.get_item_by_result_doc_id(report["doc_id"])["id"] == items[1]["id"]
    assert workflow_sequences.get_sequence_for_member_doc(report["doc_id"])["id"] == sequence["id"]
    assert workflow_sequences.get_item_by_result_doc_id(f"{flow['group_id']}.9999-T") is None


def test_a_document_no_slot_holds_is_an_orphan_only_in_a_flow_with_a_decided_sequence(
        flow, admin_user, slots, root):
    sequence, items = slots
    report = new_document(flow, admin_user)
    assert workflow_sequences.is_orphaned_workflow_member(report["doc_id"]) is True

    workflow_sequences.claim_item_result_doc_id(items[0]["id"], report["doc_id"])

    assert workflow_sequences.is_orphaned_workflow_member(report["doc_id"]) is False
    assert workflow_sequences.is_orphaned_workflow_member(root["doc_id"]) is False


def test_the_effective_head_is_the_first_empty_slot_until_a_slot_holds_a_document_that_is_not_approved(
        flow, admin_user, slots):
    sequence, items = slots
    report = new_document(flow, admin_user, "TR")
    assert workflow_sequences.get_effective_head(sequence["id"])["id"] == items[0]["id"]

    workflow_sequences.claim_item_result_doc_id(items[1]["id"], report["doc_id"])

    assert workflow_sequences.get_effective_head(sequence["id"])["id"] == items[1]["id"]
    assert workflow_sequences.get_sequence_head_pending(sequence["id"])["id"] == items[0]["id"]
    flow_workflow.set_review_status(report, "approved")
    assert workflow_sequences.get_effective_head(sequence["id"])["id"] == items[0]["id"]


# ── editing pending slots ──

def test_pending_slots_are_deleted_except_the_kept_ones_and_a_slot_holding_a_document_stays(flow, admin_user, slots):
    sequence, items = slots
    report = new_document(flow, admin_user)
    workflow_sequences.claim_item_result_doc_id(items[0]["id"], report["doc_id"])
    workflow_sequences.insert_sequence_item(sequence["id"], 3, "N", "Extra", "R", 5)
    extra = items_of(sequence)[-1]

    workflow_sequences.delete_unprotected_pending_items(sequence["id"], [extra["id"]])
    assert [item["item_seq"] for item in items_of(sequence)] == [1, 3]

    workflow_sequences.delete_unprotected_pending_items(sequence["id"], [])
    assert [item["item_seq"] for item in items_of(sequence)] == [1]


def test_a_started_slot_and_the_report_slot_right_after_it_are_protected(flow, admin_user, slots):
    sequence, items = slots
    assert workflow_sequences.protected_row_ids(items_of(sequence)) == set()
    report = new_document(flow, admin_user)

    workflow_sequences.claim_item_result_doc_id(items[0]["id"], report["doc_id"])

    assert workflow_sequences.protected_row_ids(items_of(sequence)) == {items[0]["id"], items[1]["id"]}


# ── result registrations ──

def test_a_registered_result_is_pending_and_the_newest_registration_is_the_latest(slots):
    sequence, items = slots
    item_id = items[0]["id"]

    workflow_item_results.insert_result(item_id, "docs/first.md", "L001", "2026-01-01T00:00:00Z")
    workflow_item_results.insert_result(item_id, "docs/second.md", "L002", "2026-01-02T00:00:00Z")

    latest = workflow_item_results.get_latest_result_by_item(item_id)
    pending = workflow_item_results.get_pending_result_by_item(item_id)
    assert (latest["registered_doc_id"], latest["status"]) == ("L002", "pending_approval")
    assert pending["id"] == latest["id"]
    assert workflow_item_results.get_latest_result_by_item(items[1]["id"]) is None


def test_reviewing_a_result_takes_it_out_of_the_pending_ones_and_keeps_it_as_the_latest(slots):
    sequence, items = slots
    item_id = items[0]["id"]
    workflow_item_results.insert_result(item_id, "docs/first.md", "L001", "2026-01-01T00:00:00Z")
    workflow_item_results.insert_result(item_id, "docs/second.md", "L002", "2026-01-02T00:00:00Z")
    second = workflow_item_results.get_latest_result_by_item(item_id)

    workflow_item_results.update_result_status(second["id"], "rejected", "2026-01-03T00:00:00Z", "reviewer")
    pending_after_rejection = workflow_item_results.get_pending_result_by_item(item_id)
    workflow_item_results.update_result_status(pending_after_rejection["id"], "approved", "2026-01-04T00:00:00Z", "reviewer")

    assert pending_after_rejection["registered_doc_id"] == "L001"
    assert workflow_item_results.get_pending_result_by_item(item_id) is None
    latest = workflow_item_results.get_latest_result_by_item(item_id)
    assert (latest["registered_doc_id"], latest["status"]) == ("L002", "rejected")
    assert (latest["reviewed_by"], latest["reviewed_at"]) == ("reviewer", "2026-01-03T00:00:00Z")


def test_a_result_status_outside_the_three_known_ones_is_refused_and_the_row_is_kept(slots):
    sequence, items = slots
    workflow_item_results.insert_result(items[0]["id"], "docs/first.md", "L001", "2026-01-01T00:00:00Z")
    result = workflow_item_results.get_latest_result_by_item(items[0]["id"])

    with pytest.raises(Exception):
        workflow_item_results.update_result_status(result["id"], "published", "2026-01-02T00:00:00Z", "reviewer")

    assert workflow_item_results.get_latest_result_by_item(items[0]["id"])["status"] == "pending_approval"


def test_a_document_of_a_flow_without_a_decided_sequence_is_not_an_orphan(flow, admin_user, root):
    report = new_document(flow, admin_user)

    assert workflow_sequences.is_orphaned_workflow_member(report["doc_id"]) is False


@pytest.mark.parametrize("type_code", ["M", "Q"])
def test_documents_that_never_take_a_slot_are_not_orphans(flow, admin_user, slots, type_code):
    document = new_document(flow, admin_user, type_code)

    assert workflow_sequences.is_orphaned_workflow_member(document["doc_id"]) is False
