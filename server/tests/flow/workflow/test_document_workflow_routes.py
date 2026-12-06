"""Document workflow routes: ``GET /api/v1/documents/{doc_id}/prompt`` and ``GET /api/v1/documents/prompt?doc_id=``
(document.read), ``POST /api/v1/documents/workflow/finalize`` (document.approve) and
``POST /api/v1/documents/approval-jobs/{job_id}/{action}`` (document.approve)."""
import pytest

from testkit import seed
from testkit.seed import flow_workflow


# ── prompt ──

def test_prompt_names_the_document_and_its_flow(client, flow, root):
    response = client.get(f"/api/v1/documents/{root['doc_id']}/prompt")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["doc_id"] == root["doc_id"] and root["doc_id"] in body["prompt_text"]
    assert flow["group_id"] in body["prompt_text"]
    assert {"expected_output_types", "context"} <= set(body)


@pytest.mark.xfail(strict=True, reason="server bug: GET /api/v1/documents/prompt answers 404 Resource not found instead of the prompt")
def test_prompt_by_query_form_names_the_document_in_the_query(client, root):
    response = client.get(f"/api/v1/documents/prompt?doc_id={root['doc_id']}")

    assert response.status_code == 200, response.text
    assert response.json()["doc_id"] == root["doc_id"]


def test_prompt_is_open_to_a_reader(api_client, viewer, root):
    response = api_client(viewer).get(f"/api/v1/documents/{root['doc_id']}/prompt")

    assert response.status_code == 200, response.text


@pytest.mark.xfail(strict=True, reason="server bug: GET /api/v1/documents/prompt answers 404 Resource not found instead of 422 for a missing document id")
def test_prompt_by_query_form_needs_the_document_id(client):
    assert client.get("/api/v1/documents/prompt").status_code == 422


def test_prompt_of_an_unknown_document_is_404(client, unknown_doc_id):
    response = client.get(f"/api/v1/documents/{unknown_doc_id}/prompt")

    assert response.status_code == 404, response.text


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403)])
def test_prompt_refuses_who_may_not_read(api_client, outsider, root, who, status):
    caller = api_client() if who == "anonymous" else api_client(outsider)

    response = caller.get(f"/api/v1/documents/{root['doc_id']}/prompt")

    assert response.status_code == status


# ── final approval ──

def test_finalize_closes_the_workflow_of_the_root_and_a_repeat_changes_nothing(client, root):
    first = client.post("/api/v1/documents/workflow/finalize", json={"doc_id": root["doc_id"]})
    again = client.post("/api/v1/documents/workflow/finalize", json={"doc_id": root["doc_id"]})

    assert first.status_code == 200, first.text
    assert first.json()["document"]["doc_review_status"] == "wf_done"
    assert again.status_code == 200 and again.json()["document"]["doc_review_status"] == "wf_done"


def test_finalize_waits_for_every_step_to_be_approved(client, flow, admin_user, root):
    flow_workflow.filed_document(flow, admin_user, type_code="T", doc_review_status="pending_review")

    response = client.post("/api/v1/documents/workflow/finalize", json={"doc_id": root["doc_id"]})

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "Not all workflow steps are approved"


def test_finalize_by_a_step_of_the_flow_closes_the_root_of_that_flow(client, flow, admin_user, root):
    step = flow_workflow.filed_document(flow, admin_user, type_code="T", doc_review_status="approved")

    response = client.post("/api/v1/documents/workflow/finalize", json={"doc_id": step["doc_id"]})

    assert response.status_code == 200, response.text
    assert response.json()["document"]["doc_id"] == root["doc_id"]


def test_finalize_of_an_unknown_document_is_404(client, unknown_doc_id):
    response = client.post("/api/v1/documents/workflow/finalize", json={"doc_id": unknown_doc_id})

    assert response.status_code == 404, response.text


def test_finalize_needs_the_document_id(client):
    assert client.post("/api/v1/documents/workflow/finalize", json={}).status_code == 422


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403), ("viewer", 403)])
def test_finalize_refuses_who_may_not_approve(api_client, outsider, viewer, root, who, status):
    caller = {"anonymous": api_client(), "outsider": api_client(outsider), "viewer": api_client(viewer)}[who]

    response = caller.post("/api/v1/documents/workflow/finalize", json={"doc_id": root["doc_id"]})

    assert response.status_code == status


# ── approval jobs ──

def test_approval_job_of_an_unknown_job_is_404(client, root):
    response = client.post("/api/v1/documents/approval-jobs/no-such-job/cancel", json={"doc_id": root["doc_id"]})

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Approval document or job not found."


def test_approval_job_names_the_actions_it_knows(client, root):
    response = client.post("/api/v1/documents/approval-jobs/no-such-job/explode", json={"doc_id": root["doc_id"]})

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "Unknown approval job action."


def test_approval_job_needs_the_document_id(client):
    assert client.post("/api/v1/documents/approval-jobs/no-such-job/cancel", json={}).status_code == 422


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403), ("viewer", 403)])
def test_approval_job_refuses_who_may_not_approve(api_client, outsider, viewer, root, who, status):
    caller = {"anonymous": api_client(), "outsider": api_client(outsider), "viewer": api_client(viewer)}[who]

    response = caller.post("/api/v1/documents/approval-jobs/no-such-job/cancel", json={"doc_id": root["doc_id"]})

    assert response.status_code == status


def test_cancel_of_an_approval_job_waiting_before_its_freeze_ends_it(client, flow, root):
    job = flow_workflow.approval_job(flow, root, "waiting")

    response = client.post(f"/api/v1/documents/approval-jobs/{job['job_id']}/cancel", json={"doc_id": root["doc_id"]})

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["ok"] is True and body["job"]["job_id"] == job["job_id"] and "error" not in body
    assert (body["job"]["status"], body["job"]["outcome"], body["job"]["cancelable"]) == ("cancelled", "cancelled", False)


def test_discard_of_an_approval_job_in_recovery_asks_for_its_release(client, flow, root):
    job = flow_workflow.approval_job(flow, root, "recovery")

    response = client.post(f"/api/v1/documents/approval-jobs/{job['job_id']}/discard", json={"doc_id": root["doc_id"]})

    assert response.status_code == 202, response.text
    view = response.json()["job"]
    assert (view["status"], view["cancel_requested"], view["cancelable"]) == ("freeze_wait", True, False)


def test_rejudge_of_an_approval_job_in_recovery_queues_the_same_job_again(client, flow, root):
    job = flow_workflow.approval_job(flow, root, "recovery")

    response = client.post(f"/api/v1/documents/approval-jobs/{job['job_id']}/rejudge", json={"doc_id": root["doc_id"]})

    assert response.status_code == 202, response.text
    view = response.json()["job"]
    assert (view["job_id"], view["status"], view["rejudgeable"]) == (job["job_id"], "freeze_wait", False)


def test_cancel_of_a_job_whose_request_still_holds_its_lease_is_not_actionable(client, flow, root):
    job = flow_workflow.approval_job(flow, root, "freezing")

    response = client.post(f"/api/v1/documents/approval-jobs/{job['job_id']}/cancel", json={"doc_id": root["doc_id"]})

    assert response.status_code == 409, response.text
    body = response.json()
    assert body["ok"] is False and body["error"] == {"code": "approval_job_not_actionable"}
    assert (body["job"]["status"], body["job"]["cancel_requested"]) == ("freezing", False)


def test_rejudge_of_a_job_that_is_not_in_recovery_is_not_actionable(client, flow, root):
    job = flow_workflow.approval_job(flow, root, "waiting")

    response = client.post(f"/api/v1/documents/approval-jobs/{job['job_id']}/rejudge", json={"doc_id": root["doc_id"]})

    assert response.status_code == 409, response.text
    assert response.json()["error"] == {"code": "approval_job_not_actionable"}
    assert response.json()["job"]["status"] == "blocked"


def test_cancel_of_a_job_that_already_ended_is_not_actionable_and_keeps_its_end(client, flow, root):
    job = flow_workflow.approval_job(flow, root, "failed")

    response = client.post(f"/api/v1/documents/approval-jobs/{job['job_id']}/cancel", json={"doc_id": root["doc_id"]})

    assert response.status_code == 409, response.text
    assert response.json()["error"] == {"code": "approval_job_not_actionable"}
    assert (response.json()["job"]["status"], response.json()["job"]["outcome"]) == ("failed", "failed")


def test_approval_job_of_another_document_is_a_document_mismatch(client, flow, admin_user, root):
    job = flow_workflow.approval_job(flow, root, "waiting")
    other = flow_workflow.filed_document(flow, admin_user, type_code="N")

    response = client.post(f"/api/v1/documents/approval-jobs/{job['job_id']}/cancel", json={"doc_id": other["doc_id"]})

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "approval_job_document_mismatch"
    again = client.post(f"/api/v1/documents/approval-jobs/{job['job_id']}/rejudge", json={"doc_id": root["doc_id"]})
    assert again.json()["job"]["status"] == "blocked"


def test_a_job_that_is_not_an_approval_job_is_not_found(client, flow, root):
    job = flow_workflow.provision_job(flow)

    response = client.post(f"/api/v1/documents/approval-jobs/{job['job_id']}/cancel", json={"doc_id": root["doc_id"]})

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Approval document or job not found."
