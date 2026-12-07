"""A disposed Flow is inert: every forward action on it (group edit, document and review transitions, approval jobs, decision,
advance, sequence edit, recover, result registration, final approval, work base change) answers 409 ``group_disposed`` and
changes nothing. The Flow is disposed by the product's disposal (the file-less discard document)."""
import pytest

from testkit.seed import flow_workflow, flow_workflow_scope

STEP = {"id": 1, "type": "T", "label": "Build it"}


@pytest.fixture
def disposed_root(flow, root):
    """``root`` (its workflow not decided) after the Flow was disposed."""
    flow_workflow_scope.dispose(flow)
    return root


@pytest.fixture
def disposed_work(flow, admin_user, decided):
    """A decided Flow with a stray report, a document waiting for review and a waiting approval job, then disposed."""
    work = {
        "root": decided,
        "stray": flow_workflow.filed_document(flow, admin_user, type_code="T"),
        "pending": flow_workflow.filed_document(flow, admin_user, type_code="N", doc_review_status="pending_review"),
        "rejected": flow_workflow.filed_document(flow, admin_user, type_code="N", doc_review_status="rejected"),
        "job": flow_workflow.approval_job(flow, decided, "waiting"),
    }
    flow_workflow_scope.dispose(flow)
    return work


def disposed_detail(doc_id):
    return f"group_disposed: {doc_id} belongs to a disposed group"


def head_status(client, root):
    return client.get(f"/api/v1/workflow/{root['doc_id']}/head").json()


def test_editing_a_disposed_flow_is_refused_and_keeps_its_title(client, project, flow, disposed_root):
    response = client.put(f"/api/v1/groups/{flow['group_id']}", json={"title": "Renamed after disposal"})

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == f"group_disposed: {flow['group_id']} has been disposed"
    rows = client.get(f"/api/v1/groups?project_id={project['project_id']}").json()["groups"]
    assert next(row for row in rows if row["group_id"] == flow["group_id"])["title"] == flow["title"]


def test_changing_the_work_base_of_a_disposed_flow_is_group_disposed(client, project, flow, disposed_root):
    response = client.patch(f"/api/v1/groups/{flow['group_id']}/work-base",
                            json={"work_base_ref": "main", "expected_work_base_ref": None})

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "group_disposed"
    rows = client.get(f"/api/v1/groups?project_id={project['project_id']}").json()["groups"]
    assert next(row for row in rows if row["group_id"] == flow["group_id"])["work_base_ref"] == flow.get("work_base_ref")


def test_a_document_transition_in_a_disposed_flow_is_refused_and_keeps_the_status(client, disposed_work):
    pending = disposed_work["pending"]
    before = flow_workflow.stored_document(pending["doc_id"])["status"]

    response = client.post(f"/api/v1/documents/{pending['doc_id']}/transitions/submit", json={})
    by_body = client.post("/api/v1/documents/transitions/submit", json={"doc_id": pending["doc_id"]})

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == disposed_detail(pending["doc_id"])
    assert by_body.status_code == 409 and by_body.json()["detail"] == disposed_detail(pending["doc_id"])
    assert flow_workflow.stored_document(pending["doc_id"])["status"] == before


def test_a_review_transition_in_a_disposed_flow_is_refused_and_keeps_the_review_status(client, disposed_work):
    pending = disposed_work["pending"]

    response = client.post(f"/api/v1/documents/{pending['doc_id']}/review_transitions/approve", json={})

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == disposed_detail(pending["doc_id"])
    assert flow_workflow.stored_document(pending["doc_id"])["doc_review_status"] == "pending_review"


def test_correcting_a_rejection_reason_in_a_disposed_flow_is_refused_and_keeps_the_review_status(client, disposed_work):
    rejected = disposed_work["rejected"]

    response = client.patch(f"/api/v1/documents/{rejected['doc_id']}/rejection_reason", json={"reason": "Late wording"})

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == disposed_detail(rejected["doc_id"])
    assert flow_workflow.stored_document(rejected["doc_id"])["doc_review_status"] == "rejected"


def test_an_approval_job_of_a_disposed_flow_cannot_be_cancelled(client, disposed_work):
    job, root = disposed_work["job"], disposed_work["root"]

    response = client.post(f"/api/v1/documents/approval-jobs/{job['job_id']}/cancel", json={"doc_id": root["doc_id"]})

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == disposed_detail(root["doc_id"])
    assert flow_workflow_scope.stored_job(job)["status"] == "blocked"


def test_deciding_the_workflow_of_a_disposed_flow_is_refused_and_leaves_it_undecided(client, disposed_root):
    response = client.post(f"/api/v1/workflow/{disposed_root['doc_id']}/decide", json={"doc_class": "R", "sequence": [STEP]})

    assert response.status_code == 409, response.text
    assert response.json() == {"error": "group_disposed", "doc_id": disposed_root["doc_id"]}
    assert head_status(client, disposed_root)["decided"] is False


def test_advancing_a_disposed_flow_is_refused_and_leaves_the_head_pending(client, disposed_work):
    root = disposed_work["root"]

    response = client.post(f"/api/v1/workflow/{root['doc_id']}/advance")

    assert response.status_code == 409, response.text
    assert response.json() == {"error": "group_disposed", "doc_id": root["doc_id"]}
    assert head_status(client, root)["head"]["status"] == "pending"


def test_editing_the_sequence_of_a_disposed_flow_is_refused_and_keeps_the_steps(client, disposed_work):
    root = disposed_work["root"]

    response = client.patch("/api/v1/workflow/sequence", json={"doc_id": root["doc_id"], "items": [
        {"type": "N", "label": "Look around"}]})

    assert response.status_code == 409, response.text
    assert response.json() == {"error": "group_disposed", "doc_id": root["doc_id"]}
    rows = client.get(f"/api/v1/workflow/{root['doc_id']}/sequence").json()["sequence"]
    assert [row["type"] for row in rows] == ["T", "TR"]


def test_the_requests_for_a_decision_review_or_sequence_edit_of_a_disposed_flow_are_refused(client, disposed_work):
    root = disposed_work["root"]

    review = client.post("/api/v1/documents/review-request", json={"doc_id": root["doc_id"]})
    sequence_edit = client.post("/api/v1/workflow/sequence-edit-request", json={"doc_id": root["doc_id"]})

    for response in (review, sequence_edit):
        assert response.status_code == 409, response.text
        assert response.json() == {"error": "group_disposed", "doc_id": root["doc_id"]}


def test_recovering_a_document_into_a_disposed_flow_is_refused_and_leaves_the_slot_empty(client, disposed_work):
    stray, root = disposed_work["stray"], disposed_work["root"]

    response = client.post(f"/api/v1/documents/{stray['doc_id']}/workflow/recover", json={})

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == disposed_detail(stray["doc_id"])
    rows = client.get(f"/api/v1/workflow/{root['doc_id']}/sequence").json()["sequence"]
    assert rows[0]["result_doc_id"] is None


def test_registering_a_result_in_a_disposed_flow_is_refused_and_fills_no_slot(client, disposed_work):
    root = disposed_work["root"]

    response = client.post(f"/api/v1/documents/{root['doc_id']}/register_result")

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == disposed_detail(root["doc_id"])
    rows = client.get(f"/api/v1/workflow/{root['doc_id']}/sequence").json()["sequence"]
    assert rows[0]["result_doc_id"] is None


def test_final_approval_of_a_disposed_flow_is_refused_and_keeps_the_workflow_open(client, disposed_work):
    root = disposed_work["root"]
    before = flow_workflow.stored_document(root["doc_id"])["doc_review_status"]

    response = client.post("/api/v1/documents/workflow/finalize", json={"doc_id": root["doc_id"]})

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == disposed_detail(root["doc_id"])
    assert flow_workflow.stored_document(root["doc_id"])["doc_review_status"] == before != "wf_done"
