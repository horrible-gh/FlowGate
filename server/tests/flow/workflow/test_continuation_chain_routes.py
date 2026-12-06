"""The unmanned continuous run, seen through ``POST /api/v1/workflow/{doc_id}/advance``, ``POST /api/v1/workflow/decision-request`` and
``POST /api/v1/workflow/{doc_id}/decide``: which instruction steps (N/T) the server writes and approves itself, which it hands to
the worker, where the run stops, how the selection is refused and what the decision token carries into the first step."""
import pytest

from flowgate.flow.workflow.decision import service
from testkit import seed
from testkit.seed import flow_workflow

CHAIN = ("N", "T", "TS")        # item_seq: N 1, NR 2, T 3, TR 4, TS 5, TSR 6


@pytest.fixture
def chain(client, root):
    """``root`` decided with the steps N, T and TS (each instruction is followed by its report step)."""
    assert flow_workflow.decide(client, root, CHAIN).status_code == 201
    return root


def advance(client, doc, **body):
    return client.post(f"/api/v1/workflow/{doc['doc_id']}/advance", json=body)


def run(client, doc, **body):
    """A continuous advance; ``continuation_target_seq`` defaults to the last step."""
    return advance(client, doc, continuous=True, **{"continuation_target_seq": 6, **body})


def sequence(client, doc):
    return client.get(f"/api/v1/workflow/{doc['doc_id']}/sequence").json()["sequence"]


def finish(client, flow, admin_user, doc, type_code, item_seq):
    """Fill the step ``item_seq`` with an approved document of ``type_code``."""
    step = flow_workflow.filed_document(flow, admin_user, type_code=type_code, doc_review_status="approved")
    recovered = client.post(f"/api/v1/documents/{step['doc_id']}/workflow/recover", json={"item_seq": item_seq})
    assert recovered.status_code == 200, recovered.text
    return step


# ── what the server handles itself ──

def test_a_run_in_auto_approved_mode_writes_and_approves_the_instruction_and_hands_the_report_to_the_worker(client, chain):
    response = run(client, chain, continuation_instruction_mode="auto_approved")

    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["continuous"], body["action_scope"], body["worker_document_type"], body["worker_item_seq"]) == (
        True, "new", "NR", 2)
    assert body["auto_handled_item_seqs"] == [1] and body["continuation_remaining"] == 5
    assert (body["continuation_instruction_mode"], body["continuation_instruction_mode_fallback_applied"]) == (
        "auto_approved", False)
    first = sequence(client, chain)[0]
    assert (first["status"], first["type"]) == ("done", "N") and first["result_doc_id"]
    assert flow_workflow.stored_document(first["result_doc_id"])["doc_review_status"] == "approved"


def test_a_run_in_ai_direct_mode_hands_the_instruction_to_the_worker(client, chain):
    response = run(client, chain, continuation_instruction_mode="ai_direct")

    body = response.json()
    assert response.status_code == 201, response.text
    assert (body["worker_document_type"], body["worker_item_seq"], body["auto_handled_item_seqs"]) == ("N", 1, [])
    assert body["continuation_instruction_mode"] == "ai_direct" and body["continuation_remaining"] == 6
    assert sequence(client, chain)[0]["status"] == "pending"


def test_ai_direct_still_writes_the_instruction_the_selection_names(client, chain):
    response = run(client, chain, continuation_instruction_mode="ai_direct", continuation_auto_approve_item_seqs=[1])

    body = response.json()
    assert response.status_code == 201, response.text
    assert (body["worker_document_type"], body["auto_handled_item_seqs"]) == ("NR", [1])
    assert body["continuation_auto_approve_item_seqs"] == [1]


def test_ai_direct_leaves_an_instruction_the_selection_does_not_name_to_the_worker(client, chain):
    response = run(client, chain, continuation_instruction_mode="ai_direct", continuation_auto_approve_item_seqs=[3])

    body = response.json()
    assert response.status_code == 201, response.text
    assert (body["worker_document_type"], body["worker_item_seq"], body["auto_handled_item_seqs"]) == (
        "N", 1, [])


def test_a_test_scenario_is_never_written_by_the_server_in_either_mode(client, flow, admin_user, chain):
    for type_code, item_seq in (("N", 1), ("NR", 2), ("T", 3), ("TR", 4)):
        finish(client, flow, admin_user, chain, type_code, item_seq)

    response = run(client, chain, continuation_instruction_mode="auto_approved")

    body = response.json()
    assert response.status_code == 201, response.text
    assert (body["worker_document_type"], body["worker_item_seq"], body["auto_handled_item_seqs"]) == ("TS", 5, [])


def test_a_run_whose_head_is_already_a_report_writes_nothing(client, flow, admin_user, chain):
    finish(client, flow, admin_user, chain, "N", 1)
    before = len(sequence(client, chain))

    response = run(client, chain, continuation_instruction_mode="auto_approved")

    body = response.json()
    assert response.status_code == 201, response.text
    assert (body["worker_document_type"], body["auto_handled_item_seqs"], len(sequence(client, chain))) == ("NR", [], before)


def test_a_run_does_not_write_past_its_stop_point(client, chain):
    response = run(client, chain, continuation_target_seq=0, continuation_instruction_mode="auto_approved")

    body = response.json()
    assert response.status_code == 201, response.text
    assert (body["worker_document_type"], body["auto_handled_item_seqs"], body["continuation_remaining"]) == ("N", [], 0)
    assert sequence(client, chain)[0]["status"] == "pending"


def test_a_run_waits_for_an_instruction_document_that_is_still_in_review(client, flow, admin_user, chain):
    step = flow_workflow.filed_document(flow, admin_user, type_code="N", doc_review_status="pending_review")
    assert client.post(f"/api/v1/documents/{step['doc_id']}/workflow/recover", json={}).status_code == 200

    response = run(client, chain, continuation_instruction_mode="auto_approved")

    assert response.status_code == 409, response.text
    assert response.json()["error"] == "head_in_progress" and response.json()["head_type"] == "N"
    assert sequence(client, chain)[0]["result_doc_id"] == step["doc_id"]


def test_an_ordinary_advance_writes_nothing_and_carries_no_run_fields(client, chain):
    response = advance(client, chain)

    body = response.json()
    assert response.status_code == 201, response.text
    assert (body["continuous"], body["worker_document_type"], body["auto_handled_item_seqs"]) == (False, "N", [])
    assert (body["continuation_target_seq"], body["continuation_instruction_mode"], body["continuation_remaining"]) == (
        None, None, None)
    assert sequence(client, chain)[0]["status"] == "pending"


def test_an_ordinary_advance_ignores_a_selection_that_names_a_report_step(client, chain):
    response = advance(client, chain, continuation_auto_approve_item_seqs=[2])

    assert response.status_code == 201, response.text
    assert response.json()["continuation_auto_approve_item_seqs"] is None


def test_a_run_without_a_mode_is_read_as_auto_approved(client, chain):
    response = run(client, chain)

    body = response.json()
    assert response.status_code == 201, response.text
    assert (body["continuation_instruction_mode"], body["auto_handled_item_seqs"]) == ("auto_approved", [1])


def test_the_service_says_when_the_mode_it_was_given_was_missing_or_unknown(client, chain, admin_user):
    api = "http://testserver/flowgate/api/v1"

    missing = service.advance_workflow(chain["doc_id"], admin_user["user_id"], api, continuous=True,
                                       continuation_target_seq=0)
    unknown = service.advance_workflow(chain["doc_id"], admin_user["user_id"], api, continuous=True,
                                       continuation_target_seq=0, continuation_instruction_mode="weird")
    named = service.advance_workflow(chain["doc_id"], admin_user["user_id"], api, continuous=True,
                                     continuation_target_seq=0, continuation_instruction_mode="ai_direct")

    assert [(r["continuation_instruction_mode_requested"], r["continuation_instruction_mode"],
             r["continuation_instruction_mode_fallback_applied"]) for r in (missing, unknown, named)] == [
        (None, "auto_approved", True), ("weird", "auto_approved", True), ("ai_direct", "ai_direct", False)]


# ── what is refused ──

@pytest.mark.parametrize("selection,reason", [
    ([0], "invalid_auto_approve_item_seq_type:0"), ([-2], "invalid_auto_approve_item_seq_type:-2"),
    ([99], "unknown_auto_approve_item_seq:99"), ([2], "ineligible_auto_approve_item_seq:2"),
    ([5], "ineligible_auto_approve_item_seq:5"), ([3], "out_of_range_auto_approve_item_seq:3")])
def test_a_selection_that_names_a_step_the_server_may_not_write_is_refused_and_nothing_is_written(
        client, chain, selection, reason):
    response = run(client, chain, continuation_target_seq=2, continuation_instruction_mode="ai_direct",
                   continuation_auto_approve_item_seqs=selection)

    assert response.status_code == 422, response.text
    assert response.json()["error"] == "invalid_auto_approve_item_seq" and response.json()["detail"] == reason
    assert all(row["result_doc_id"] is None for row in sequence(client, chain))


def test_a_selection_that_names_a_finished_step_is_refused(client, flow, admin_user, chain):
    finish(client, flow, admin_user, chain, "N", 1)

    response = run(client, chain, continuation_instruction_mode="ai_direct", continuation_auto_approve_item_seqs=[1])

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "already_done_auto_approve_item_seq:1"


def test_a_non_positive_selection_is_refused_even_when_the_run_is_ordinary(client, chain):
    response = advance(client, chain, continuation_auto_approve_item_seqs=[0])

    assert response.status_code == 422, response.text
    assert response.json()["error"] == "invalid_auto_approve_item_seq"


# ── the decision token ──

def decision_token(client, root, **body):
    response = client.post("/api/v1/workflow/decision-request", json={"doc_id": root["doc_id"], **body})
    assert response.status_code == 201, response.text
    return response.json()


def test_a_continuous_decision_request_carries_the_review_flag_and_the_mode(client, root):
    body = decision_token(client, root, continuous=True, continuation_review_mode=True,
                          continuation_instruction_mode="ai_direct")

    assert (body["continuous"], body["continuation_review_mode"], body["continuation_instruction_mode"]) == (
        True, True, "ai_direct")


def test_a_continuous_decision_request_without_a_mode_is_read_as_auto_approved(client, root):
    assert decision_token(client, root, continuous=True)["continuation_instruction_mode"] == "auto_approved"


def test_an_ordinary_decision_request_carries_no_run_fields_even_when_they_are_sent(client, root):
    body = decision_token(client, root, continuation_review_mode=True, continuation_instruction_mode="ai_direct")

    assert (body["continuous"], body["continuation_review_mode"], body["continuation_instruction_mode"]) == (
        False, False, None)


def test_deciding_with_a_continuous_token_starts_the_first_step_in_the_answer(api_client, client, root):
    token = decision_token(client, root, continuous=True, continuation_instruction_mode="ai_direct")["raw_token"]

    response = api_client(token=token).post(f"/api/v1/workflow/{root['doc_id']}/decide", json={
        "doc_class": "R", "sequence": [{"id": 1, "type": "T", "label": "Build"}]})

    body = response.json()
    assert response.status_code == 201, response.text
    assert (body["continuation"], body["continuation_instruction_mode"], body["continuation_target_seq"]) == (
        True, "ai_direct", 2)
    assert body["next_token"] and body["next_mention"] and body["continuation_remaining"] == 2


def test_deciding_with_an_ordinary_token_starts_nothing(api_client, client, root, admin_user):
    token = seed.tokens.issue_worker_token(root, admin_user, action_scope="workflow_decide")

    response = api_client(token=token["raw_token"]).post(f"/api/v1/workflow/{root['doc_id']}/decide", json={
        "doc_class": "R", "sequence": [{"id": 1, "type": "T", "label": "Build"}]})

    assert response.status_code == 201, response.text
    assert "continuation" not in response.json() and "next_token" not in response.json()
