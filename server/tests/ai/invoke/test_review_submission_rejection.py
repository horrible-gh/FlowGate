"""A refused review submission is told apart from a reviewer that never submitted (F192-23).

The reviewer of F192-23 posted its verdict without the receipt of a dry run. The inbox answered 400
``review_receipt_rejected`` (``receipt_missing``), no review row was written, and the stop read only "no
verdict" / "no expected durable progress". The inbox now notes every refused submission of a run-bound review
token on its live run (``runtime.record_review_submission_rejection``), a stored verdict clears the note, and
the stop texts of both review paths name the refusal.
"""
import pytest

from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.invoke.engine import review_loop_checkpoint as checkpoint
from flowgate.ai.invoke.engine import runtime
from flowgate.ai.invoke.engine.finalize_stop import _stop_reason_text
from flowgate.ai.invoke.engine.review_gate import _review_no_verdict_excerpt
from testkit import seed

RUN_ID = "aiv2_20261218_900001"
REFUSAL = {"http_status": 400, "code": "review_receipt_rejected", "reason": "receipt_missing"}
LABEL = "review_receipt_rejected: receipt_missing (HTTP 400)"


@pytest.fixture
def reviewer(storage_root, admin_user, api_client):
    """A live review run and the review token bound to it, for one open document."""
    project = seed.projects.create_project(admin_user)
    flow = seed.flows.create_flow(project)
    doc = seed.documents.create_document(flow, admin_user, type_code="R", status="open")
    seam = runtime._svc()
    run = {"run_id": RUN_ID, "group_id": "detached-test-group", "status": "running", "doc_ref": doc["doc_id"]}
    with runtime._runs_lock:
        seam._runs[RUN_ID] = run
    issued = token_service.issue(
        project=project["project_id"], action_scope="review", group_id=flow["group_id"],
        doc_ref=doc["doc_id"], issued_to=admin_user["user_id"], ai_run_id=RUN_ID)
    client = api_client(token=issued["raw_token"])
    payload = {"action": "review", "project": project["project_id"], "doc_id": doc["doc_id"],
               "verdict": "issues", "findings": [{"locus": "TC-001", "note": "13 tests skipped, 0 ran"}],
               "comment": "exit code 0 alone does not prove a pass"}
    yield client, payload, run
    with runtime._runs_lock:
        seam._runs.pop(RUN_ID, None)


def test_a_verdict_sent_without_a_receipt_is_refused_and_noted_on_its_run(reviewer):
    client, payload, run = reviewer

    response = client.post("/api/v1/inbox", json=payload)

    assert response.status_code == 400, response.text
    assert (response.json()["code"], response.json()["reason"]) == ("review_receipt_rejected", "receipt_missing")
    noted = run["review_submission_rejection"]
    assert {key: noted[key] for key in REFUSAL} == REFUSAL
    assert noted["dry_run"] is False and noted["message"]
    assert runtime.review_submission_rejection_label(run) == LABEL


def test_a_stored_verdict_clears_the_refusal_note(reviewer):
    client, payload, run = reviewer
    assert client.post("/api/v1/inbox", json=payload).status_code == 400
    assert "review_submission_rejection" in run

    preflight = client.post("/api/v1/inbox", json=dict(payload, dry_run=True))
    assert preflight.status_code == 200, preflight.text
    assert "review_submission_rejection" in run          # a dry run stores nothing, so it clears nothing
    stored = client.post("/api/v1/inbox", json=dict(payload, receipt=preflight.json()["receipt"]))

    assert stored.status_code == 201, stored.text
    assert "review_submission_rejection" not in run


def test_a_finished_run_is_not_touched():
    assert runtime.record_review_submission_rejection("aiv2_20261218_absent", dict(REFUSAL)) is False
    assert runtime.record_review_submission_rejection(None, dict(REFUSAL)) is False


def test_the_chain_stop_texts_name_the_refusal():
    run = {"provider": {"name": "Codex Terra"}, "exit_code": 0, "attempts_used": 1, "attempts_max": 1,
           "last_message": "verdict: issues", "review_submission_rejection": dict(REFUSAL)}

    excerpt = _review_no_verdict_excerpt(run)
    reason = _stop_reason_text(runtime.REVIEW_NO_VERDICT_STOP_CODE, run)

    assert excerpt.startswith(f"The server rejected the review verdict submission ({LABEL}).")
    assert f"The reviewer did submit a verdict, but the server rejected it ({LABEL})." in reason


def test_a_silent_reviewer_keeps_the_no_verdict_texts():
    run = {"provider": {"name": "Codex Terra"}, "exit_code": 0, "attempts_used": 1, "attempts_max": 1}

    assert _review_no_verdict_excerpt(run) == (
        '"Codex Terra" exited 0 on attempt 1 without recording a review verdict.')
    assert _stop_reason_text(runtime.REVIEW_NO_VERDICT_STOP_CODE, run) == (
        "The review hop finished without recording a verdict (1 of 1 attempts used). "
        "The chain stopped and can be resumed.")


def review_loop(storage_root, admin_user, run_id: str) -> dict:
    """A document review loop standing on its first review round of an open TS, with no retry budget left."""
    from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as loops
    from flowgate.infra.db.connection import now_iso

    project = seed.projects.create_project(admin_user)
    flow = seed.flows.create_flow(project)
    doc = seed.documents.create_document(flow, admin_user, type_code="TS", status="open")
    reviewer, reworker = seed.providers.register_provider(), seed.providers.register_provider()
    stamp = now_iso()
    loops.insert({
        "run_id": run_id, "group_id": flow["group_id"], "doc_ref": doc["doc_id"],
        "review_count": 1, "reviewer_provider_id": reviewer["id"], "review_criteria": "document_type_default",
        "rework_provider_id": reworker["id"], "rework_timeout_sec": 1800, "failure_restart_max_attempts": 0,
        "total_timeout_sec": 3600, "review_baseline_id": 0, "baseline_revision_no": 0, "starts_with_rework": False,
        "started_at": stamp, "deadline_at": stamp, "current_stage": "review"})
    return {"run_id": run_id, "group_id": flow["group_id"], "outcome": "complete",
            "document_review_loop": {"current_stage": "review"}}


@pytest.mark.parametrize("refused, detail", [
    (True, f"review verdict submission rejected by the server ({LABEL})"),
    (False, "review hop produced no expected durable progress"),
], ids=["refused", "silent"])
def test_the_card_review_loop_stop_detail_names_the_refusal(storage_root, admin_user, refused, detail):
    from flowgate.infra.db.connection import get_store

    run = review_loop(storage_root, admin_user, f"aiv2_20261218_90010{int(refused)}")
    if refused:
        run["review_submission_rejection"] = dict(REFUSAL)

    with get_store().transaction():
        checkpoint._checkpoint_document_review_loop_tx(run)

    loop = run["document_review_loop"]
    assert (loop["current_stage"], loop["stop_reason"]) == ("stopped", "retry_exhausted")
    assert loop["stop_detail"] == detail
