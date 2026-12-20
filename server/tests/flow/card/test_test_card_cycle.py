"""A test card's cycle is a work card's: the execution AI writes the scenario and runs its cases, its self-check returns
the work without a review, the review AI's rejection goes to the execution AI's rework, and a spent review count
approves the card only when it stores ``continue`` (a test card stops by default). The server never runs a case by
itself, and old case records read as execution / result."""
from __future__ import annotations

import importlib.util
import json
from types import SimpleNamespace

import pytest

from flowgate.ai.invoke.engine import review_loop_gate, review_loop_view
from flowgate.delivery.verify.runs import basis as test_basis
from flowgate.delivery.verify.runs import spec, spec_results
from flowgate.flow.card.settings import fields, test_cycle, ts_execution
from flowgate.flow.card.settings.review import assigned, exhaustion
from flowgate.flow.card.settings.stages import assignment as sa
from testkit.fakes.card_cycle import (
    TEST_NODE, CardWorld, approval_admission, finish_direct, finishing_spec_run, no_stored_card_values, open_cases_of,
    review_assignment, review_submission_route, scenario_on_cards, stored_requests, verdict_refusal_of)


def _loop_step(loop, **state):
    """The review loop's next stage (``resolve_document_review_loop_gate``) for the card's loop request ``loop``."""
    return review_loop_gate.resolve_document_review_loop_gate({**loop, "review_run_id": "loop-1", **state})


def test_review_count_one_reviews_once_then_the_execution_ai_reworks_then_the_card_moves_on(monkeypatch):
    assert sa.stage_plan_of(fields.TEST, TEST_NODE, {}) == {"instruction_type": None, "result_type": "TS"}
    review = review_assignment(monkeypatch, "TS", review_count=1)
    assert (review["review_rounds"], review["provider_id"], review["rework_provider_id"]) == (1, "review-ai", "exec-ai")
    no_stored_card_values(monkeypatch)
    loop = assigned.review_loop_request("flow", review)
    rev1, rev2 = {"doc_id": "ts", "revision_no": 1}, {"doc_id": "ts", "revision_no": 2}

    # review 1: the review AI judges the scenario
    first = _loop_step(loop, reviews=[], doc=rev1)
    assert first["current_stage"] == "review"
    assert review_loop_view.resolve_loop_provider(loop, first["current_stage"]) == "review-ai"
    # rejected: the execution AI reworks it (never a person's wait)
    rejected = [{"id": 1, "review_run_id": "loop-1", "revision_no": 1, "verdict": "issues",
                 "findings": [{"locus": "TC-002", "note": "wrong total"}]}]
    second = _loop_step(loop, reviews=rejected, doc=rev1, last_hop_kind="review", last_hop_outcome="succeeded")
    assert second["current_stage"] == "rework"
    assert review_loop_view.resolve_loop_provider(loop, second["current_stage"]) == "exec-ai"
    # the rework wrote revision 2: the count is spent, the loop stops without a second review
    third = _loop_step(loop, reviews=rejected, doc=rev2, last_hop_kind="rework", last_hop_outcome="succeeded")
    assert (third["current_stage"], third["stop_reason"]) == ("stopped", exhaustion.EXHAUSTED)

    # the stopped loop is consumed on a card that stores ``continue`` (go on after approval): the reworked revision is approved
    # automatically, the node moves to the next card
    a = {**review, "basis_doc_id": "ts", "basis_revision_no": 1, "basis_rejection_count": 0}
    world = CardWorld(monkeypatch, a, {"doc_id": "ts", "type_code": "TS", "revision_no": 2, "rejection_count": 1,
                                        "doc_review_status": "submitted"}, stored={"after_review_exhausted": "continue"})
    jobs = []
    assigned.consume_loop_verdict("flow", a, {**loop, **third}, assigned.AUTO, jobs)

    assert world.rows[world.key]["verdict"] == sa.AUTO_APPROVED
    assert world.approved == [("ts", 2, assigned.auto_approval.AUTOMATION, "k")]
    assert [cause for cause, _ in world.events] == [exhaustion.DECIDED, exhaustion.APPROVED]
    assert world.person == []                       # no review again, no take-over, no person's wait (B-1)


def test_a_spent_review_count_stops_a_test_card_that_stores_no_choice(monkeypatch):
    review = review_assignment(monkeypatch, "TS", review_count=1)
    no_stored_card_values(monkeypatch)
    loop = assigned.review_loop_request("flow", review)
    rejected = [{"id": 1, "review_run_id": "loop-1", "revision_no": 1, "verdict": "issues",
                 "findings": [{"locus": "TC-002", "note": "wrong total"}]}]
    stopped = _loop_step(loop, reviews=rejected, doc={"doc_id": "ts", "revision_no": 2}, last_hop_kind="rework",
                         last_hop_outcome="succeeded")
    a = {**review, "basis_doc_id": "ts", "basis_revision_no": 1, "basis_rejection_count": 0}
    world = CardWorld(monkeypatch, a, {"doc_id": "ts", "type_code": "TS", "revision_no": 2, "rejection_count": 1,
                                        "doc_review_status": "submitted"})

    assigned.consume_loop_verdict("flow", a, {**loop, **stopped}, assigned.AUTO, [])

    assert world.rows[world.key]["verdict"] != sa.AUTO_APPROVED
    assert world.approved == []                     # not passed: the card waits for a person's ✓ or a run again
    assert exhaustion.APPROVED not in [cause for cause, _ in world.events]


def test_an_attempt_opened_before_the_cycle_keeps_its_report_review_without_rework(monkeypatch):
    review = review_assignment(monkeypatch, "TSR", review_count=1)

    assert (review["review_rounds"], review["rework_provider_id"]) == (1, None)


def test_a_self_check_return_goes_back_to_the_execution_ai_and_spends_no_review(monkeypatch):
    outcome, calls = finish_direct(monkeypatch, [{"case_id": "TC-002", "execution": "not_run", "stale": False}])

    assert outcome == ts_execution.RETURNED
    assert calls == {"returned": {"self_check": ["TC-002"]}}          # no review opened, no review count spent


def test_every_required_case_run_takes_the_scenario_to_its_review(monkeypatch):
    outcome, calls = finish_direct(monkeypatch, [])

    assert (outcome, calls) == (ts_execution.TAKEN, {"review": "ts"})


def test_returns_past_the_cards_restart_fail_the_stage(monkeypatch):
    outcome, calls = finish_direct(monkeypatch, [{"case_id": "TC-001"}], may_return=False)

    assert (outcome, calls) == (ts_execution.FAILED, {"failed": test_cycle.SELF_CHECK_FAILED})


def test_the_returns_are_counted_from_the_attempts_returned_requests(monkeypatch):
    rows = [{"request_json": json.dumps({"job": {"self_check": ["TC-001"]}})},
            {"request_json": json.dumps({"job": {}})}, {"request_json": "not json"}]
    stored_requests(monkeypatch, rows)

    assert test_cycle.returns_used("att") == 1
    assert test_cycle.self_check_case_ids({"self_check": ["TC-001"]}) == ["TC-001"]


def test_the_server_never_runs_a_case_again_by_itself(monkeypatch):
    assert importlib.util.find_spec("flowgate.flow.card.settings.review.report_rerun") is None
    assert not hasattr(assigned, "report_rerun")

    run = {"run_id": "r1", "overall": "FAIL", "result_meta": json.dumps(
        {"live_verdict": {"state": "valid", "reasons": [], "live_basis_id": "b1"}})}
    finishing_spec_run(monkeypatch, run)

    outcome = spec_results.finalize_spec_results({"doc_id": "ts", "group_id": "flow"}, run)

    assert (outcome["tsr_doc_id"], outcome["failure_origin"], outcome["continuation"]) == (None, None, None)


def test_a_scenario_on_a_test_card_writes_no_report_whatever_the_plan_or_a_failed_judgment(monkeypatch):
    ts = {"doc_id": "ts", "type_code": "TS", "group_id": "flow"}
    scenario_on_cards(monkeypatch, [TEST_NODE])

    assert not test_cycle.scenario_only(ts)            # an attempt of the old path is running it
    assert spec_results.writes_no_report(ts)           # still no report

    scenario_on_cards(monkeypatch, [])
    assert not spec_results.writes_no_report(ts)       # a TS on no card (v0.1) keeps its report

    scenario_on_cards(monkeypatch, RuntimeError("lines unreadable"))
    assert spec_results.writes_no_report(ts)           # not judged: no report


def test_the_approval_admission_opens_no_report_for_a_test_cards_scenario(monkeypatch):
    admit_on_approval = approval_admission(monkeypatch)

    admitted = admit_on_approval({"doc_id": "ts"}, {"cases": []}, [{"case_id": "TC-001"}],
                                 runner_id="u", locale="ko")

    assert (admitted["tsr_doc_id"], admitted["selected_case_ids"]) == (None, ["TC-001"])


@pytest.mark.parametrize("status, skip_reason, execution", [
    ("PASS", "", "done"),
    ("FAIL", "", "done"),              # ran to the end but failed: execution done; the review AI writes a fail
    ("BLOCKED", "", "broken"),
    ("BLOCKED", "no device", "skipped"),
    ("NOT_RUN", "", "not_run"),
    (None, "", "not_run"),
])
def test_old_case_records_read_as_execution_and_no_result(status, skip_reason, execution):
    stored = {"case_no": "TC-001", "case_title": "t", "case_status": status,
              "case_meta": json.dumps({"skip_reason": skip_reason})}

    row = spec.stored_case_to_row(stored)

    assert (row["execution"], row["review_result"], row["review_note"]) == (execution, "not_run", "")


def test_a_written_review_result_is_read_back_and_anything_else_is_none():
    stored = {"case_no": "TC-001", "case_status": "FAIL",
              "case_meta": json.dumps({"review_result": "fail", "review_note": "wrong total"})}

    row = spec.stored_case_to_row(stored)

    assert (row["execution"], row["review_result"], row["review_note"]) == ("done", "fail", "wrong total")
    assert spec.case_review_result_of("PASSED") == "not_run"


# ── the self-check never takes a case it cannot place on the source now ──

def _done(case_id, basis_id="B1", required=True, execution="done"):
    return {"case_id": case_id, "required": required, "execution": execution, "review_result": "not_run",
            "result_origin": "recorded", "basis_id": basis_id}


ROWS = [_done("TC-001"), _done("TC-002", execution="skipped"), _done("TC-003", required=False), _done("TC-004", None, execution="not_run")]
UNCONFIRMED = [("TC-001", test_cycle.BASIS_UNCONFIRMED), ("TC-002", test_cycle.BASIS_UNCONFIRMED), ("TC-004", None)]


@pytest.mark.parametrize("meta, judged, raised", [
    pytest.param({}, None, False, id="no basis on the record"),
    pytest.param({"test_basis": {"basis_id": "B1"}}, None, True, id="measurement failed"),
    pytest.param({"test_basis": {"basis_id": "B1"}}, {"state": test_basis.UNVERIFIABLE, "live_basis_id": None}, False,
                 id="unverifiable"),
    pytest.param({"test_basis": {"basis_id": "B1"}}, {"state": test_basis.UNCHECKED, "live_basis_id": None}, False,
                 id="unchecked"),
    pytest.param({"basis_id": "B1"}, {"state": test_basis.STALE, "live_basis_id": None}, False,
                 id="outdated basis, no live source"),
])
def test_a_done_case_whose_source_cannot_be_confirmed_goes_back_not_to_the_review(monkeypatch, meta, judged, raised):
    assert open_cases_of(monkeypatch, ROWS, meta=meta, judged=judged, raised=raised) == UNCONFIRMED


def test_a_done_case_on_the_source_now_goes_to_the_review_and_one_on_another_goes_back(monkeypatch):
    rows = [_done("TC-001", "B2"), _done("TC-002", "B1")]
    valid = {"state": test_basis.STALE, "live_basis_id": "B2"}

    assert open_cases_of(monkeypatch, rows, meta={"test_basis": {"basis_id": "B1"}}, judged=valid) == [("TC-002", None)]
    assert open_cases_of(monkeypatch, [_done("TC-001", "B2")], meta={"basis_id": "B2"},
                       judged={"state": test_basis.VALID, "live_basis_id": "B2"}) == []


# ── the review AI's verdict comes after a result for every case ──

def _reviewed(case_id, result, required=True, note=""):
    return {"case_id": case_id, "required": required, "execution": "done", "review_result": result,
            "review_note": note}


def test_a_verdict_with_a_case_left_without_its_result_is_refused(monkeypatch):
    rows = [_reviewed("TC-001", "pass"), _reviewed("TC-002", "not_run"), _reviewed("TC-003", "not_run", required=False)]

    for verdict in ("pass", "issues"):
        refusal = verdict_refusal_of(monkeypatch, rows, verdict)
        assert refusal["code"] == test_cycle.CASE_REVIEWS_MISSING
        assert [c["case_id"] for c in refusal["cases"]] == ["TC-002", "TC-003"]
    assert verdict_refusal_of(monkeypatch, rows, "hold") is None                     # a person decides: never refused here
    assert verdict_refusal_of(monkeypatch, rows, "pass", own_cycle=False) is None    # a v0.1 TS / an old-path attempt


def test_a_pass_over_a_required_failed_case_is_refused_and_issues_is_taken(monkeypatch):
    rows = [_reviewed("TC-001", "pass"), _reviewed("TC-002", "fail", note="wrong total"),
            _reviewed("TC-003", "fail", required=False, note="slow")]

    assert verdict_refusal_of(monkeypatch, rows, "pass") == {"code": test_cycle.CASE_REVIEW_FAILED,
                                                   "cases": [{"case_id": "TC-002", "review_note": "wrong total"}]}
    assert verdict_refusal_of(monkeypatch, rows, "issues") is None
    assert verdict_refusal_of(monkeypatch, [_reviewed("TC-001", "pass"), rows[2]], "pass") is None


def test_the_review_submission_refuses_the_verdict_before_anything_is_recorded(monkeypatch):
    rows = [_reviewed("TC-001", "pass"), _reviewed("TC-002", "not_run")]
    routes_review = review_submission_route(monkeypatch, rows)

    response = routes_review._handle_review_submission(
        SimpleNamespace(headers={}), "raw", {"project": "p", "doc_id": "ts", "verdict": "pass", "findings": []})

    body = json.loads(response.body)
    assert (response.status_code, body["error"]["code"]) == (409, test_cycle.CASE_REVIEWS_MISSING)
    assert [c["case_id"] for c in body["error"]["details"]["cases"]] == ["TC-002"]
