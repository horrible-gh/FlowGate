"""A flow from its root requirement to the final approval, through the routes a person and a worker use: submit the root, decide the
steps, advance, fill each step with a document, approve it, watch the head move, finish the workflow. Also the review transitions of
the official document types."""
import pytest

from testkit import seed
from testkit.seed import flow_workflow
from testkit.seed import flow_workflow_history as history

# DC is the discard type: a DC document disposes its Flow, so it has no review transitions of its own.
TYPES = ["DS", "N", "T", "TR", "NR", "VR", "AR"]


def fill(client, flow, admin_user, type_code, review_status="pending_review"):
    """A document of ``type_code`` attached to the head step."""
    step = flow_workflow.filed_document(flow, admin_user, type_code=type_code, doc_review_status=review_status)
    recovered = client.post(f"/api/v1/documents/{step['doc_id']}/workflow/recover", json={})
    assert recovered.status_code == 200, recovered.text
    return step


def approve(client, document):
    response = client.post(f"/api/v1/documents/{document['doc_id']}/review_transitions/approve", json={})
    assert response.status_code == 200, response.text
    return response.json()["document"]


def head(client, doc):
    return client.get(f"/api/v1/workflow/{doc['doc_id']}/head").json()["head"]


def statuses(client, doc):
    return [row["status"] for row in client.get(f"/api/v1/workflow/{doc['doc_id']}/sequence").json()["sequence"]]


# ── the whole flow ──

def test_a_flow_runs_from_the_submitted_root_to_the_final_approval(client, flow, admin_user):
    root = seed.documents.create_document(flow, admin_user, type_code="R", status="draft")
    assert client.post(f"/api/v1/documents/{root['doc_id']}/transitions/submit", json={}).status_code == 200
    assert flow_workflow.decide(client, root, ("N",)).status_code == 201
    assert flow_workflow.stored_document(root["doc_id"])["doc_review_status"] == "wf_in_progress"

    advanced = client.post(f"/api/v1/workflow/{root['doc_id']}/advance")
    assert advanced.status_code == 201, advanced.text
    assert (advanced.json()["worker_document_type"], advanced.json()["worker_item_seq"]) == ("N", 1)

    instruction = fill(client, flow, admin_user, "N")
    assert (head(client, root)["type"], head(client, root)["status"]) == ("N", "in_progress")
    approve(client, instruction)
    assert (head(client, root)["type"], head(client, root)["status"]) == ("NR", "pending")

    report = fill(client, flow, admin_user, "NR")
    approve(client, report)

    sequence = client.get(f"/api/v1/workflow/{root['doc_id']}/sequence").json()
    assert sequence["decided"] is True and sequence["head"] is None
    assert [(row["type"], row["status"], row["result_doc_id"]) for row in sequence["sequence"]] == [
        ("N", "done", instruction["doc_id"]), ("NR", "done", report["doc_id"])]
    assert flow_workflow.stored_document(root["doc_id"])["doc_review_status"] == "wf_in_progress"
    exhausted = client.post(f"/api/v1/workflow/{root['doc_id']}/advance")
    assert (exhausted.status_code, exhausted.json()["error"]) == (409, "sequence_exhausted")

    done = client.post("/api/v1/documents/workflow/finalize", json={"doc_id": root["doc_id"]})
    assert done.status_code == 200, done.text
    assert done.json()["document"]["doc_review_status"] == "wf_done"


def test_the_steps_turn_done_one_by_one_as_their_documents_are_approved(client, flow, admin_user, root):
    assert flow_workflow.decide(client, root, ("N", "DS")).status_code == 201
    assert statuses(client, root) == ["pending", "pending", "pending"]

    seen = []
    for type_code in ("N", "NR", "DS"):
        approve(client, fill(client, flow, admin_user, type_code))
        seen.append(statuses(client, root))

    assert seen == [["done", "pending", "pending"], ["done", "done", "pending"], ["done", "done", "done"]]
    assert head(client, root) is None


@pytest.mark.parametrize("instruction,report", [("N", "NR"), ("T", "TR")])
def test_approving_an_instruction_makes_its_report_the_pending_head(client, flow, admin_user, root, instruction, report):
    assert flow_workflow.decide(client, root, (instruction,)).status_code == 201

    approve(client, fill(client, flow, admin_user, instruction))

    current = head(client, root)
    assert (current["type"], current["status"], current["item_seq"]) == (report, "pending", 2)


# ── a rejected step ──

def test_a_rejected_step_keeps_its_slot_is_resubmitted_and_moves_the_head_only_when_approved(client, flow, admin_user, root):
    assert flow_workflow.decide(client, root, ("N",)).status_code == 201
    instruction = fill(client, flow, admin_user, "N")

    rejected = history.reject(client, instruction, "Say more about the edge cases")
    blocked = client.post(f"/api/v1/workflow/{root['doc_id']}/advance")
    resubmitted = client.post(f"/api/v1/documents/{instruction['doc_id']}/review_transitions/submit", json={})
    approved = approve(client, instruction)

    assert resubmitted.status_code == 200, resubmitted.text
    assert resubmitted.json()["document"]["doc_review_status"] == "revised"
    assert (blocked.status_code, blocked.json()["error"], blocked.json()["head_type"]) == (409, "head_in_progress", "N")
    assert approved["doc_review_status"] == "approved"
    assert history.history_of(instruction) == [rejected]
    assert (head(client, root)["type"], head(client, root)["status"]) == ("NR", "pending")


# ── the review transitions of the official types ──

@pytest.mark.parametrize("type_code", TYPES)
def test_a_document_of_each_official_type_is_approved_from_review(client, flow, admin_user, type_code):
    document = flow_workflow.filed_document(flow, admin_user, type_code=type_code, doc_review_status="pending_review")

    assert approve(client, document)["doc_review_status"] == "approved"


@pytest.mark.parametrize("type_code", TYPES)
def test_a_document_of_each_official_type_is_rejected_from_review_with_its_reason(client, flow, admin_user, type_code):
    document = flow_workflow.filed_document(flow, admin_user, type_code=type_code, doc_review_status="pending_review")

    response = client.post(f"/api/v1/documents/{document['doc_id']}/review_transitions/reject", json={"comment": "Reason for rejection"})

    assert response.status_code == 200, response.text
    assert response.json()["document"]["doc_review_status"] == "rejected"
    assert history.history_of(document)[0]["reason"] == "Reason for rejection"


@pytest.mark.parametrize("type_code", TYPES)
def test_a_revised_document_of_each_official_type_is_approved_again(client, flow, admin_user, type_code):
    document = flow_workflow.filed_document(flow, admin_user, type_code=type_code, doc_review_status="revised")

    assert approve(client, document)["doc_review_status"] == "approved"


def test_a_discard_document_in_review_disposes_its_flow_and_cannot_be_approved(client, flow, admin_user):
    document = flow_workflow.filed_document(flow, admin_user, type_code="DC", doc_review_status="pending_review")

    response = client.post(f"/api/v1/documents/{document['doc_id']}/review_transitions/approve", json={})

    assert response.status_code == 409, response.text
    assert response.json() == {"detail": f"group_disposed: {document['doc_id']} belongs to a disposed group"}
    assert flow_workflow.stored_document(document["doc_id"])["doc_review_status"] == "pending_review"
