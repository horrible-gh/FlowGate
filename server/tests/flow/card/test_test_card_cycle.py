"""A test card's cycle is work -> review: the execution AI writes the scenario and runs its cases, its self-check returns
the work without a review, the review AI's rejection goes to the execution AI's rework and every rework is reviewed
again; a review's issues that spend the review count stop the loop, and the spent count approves the card only when it
stores ``continue`` (a test card stops by default). The server never runs a case by itself, and old case records read
as execution / result."""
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
from flowgate.shared import ai_run_ports
from flowgate.workspace.document.repository import document_review_rounds as review_rounds
from testkit.fakes.card_cycle import (
    TEST_NODE, CardWorld, anchor_scenario, approval_admission, finish_direct, finishing_spec_run, no_stored_card_values,
    open_cases_of, review_assignment, review_end_of, review_submission_route, scenario_on_cards, stored_requests)


def _loop_step(loop, **state):
    """The review loop's next stage (``resolve_document_review_loop_gate``) for the card's loop request ``loop``."""
    return review_loop_gate.resolve_document_review_loop_gate({**loop, "review_run_id": "loop-1", **state})


def _issues(review_id, locus, note, revision_no=1):
    return {"id": review_id, "review_run_id": "loop-1", "revision_no": revision_no, "verdict": "issues",
            "findings": [{"locus": locus, "note": note}]}


def test_review_count_two_reviews_the_rework_and_the_second_issues_spend_it_then_the_card_moves_on(monkeypatch):
    assert sa.stage_plan_of(fields.TEST, TEST_NODE, {}) == {"instruction_type": None, "result_type": "TS"}
    review = review_assignment(monkeypatch, "TS", review_count=2)
    assert (review["review_rounds"], review["provider_id"], review["rework_provider_id"]) == (2, "review-ai", "exec-ai")
    no_stored_card_values(monkeypatch)
    loop = {**assigned.review_loop_request("flow", review), "test_card_cycle": True}
    rev1 = {"doc_id": "ts", "revision_no": 1}

    # review 1: the review AI judges the scenario
    first = _loop_step(loop, reviews=[], doc=rev1)
    assert first["current_stage"] == "review"
    assert review_loop_view.resolve_loop_provider(loop, first["current_stage"]) == "review-ai"
    # rejected with the count left: the execution AI reworks it (never a person's wait)
    rejected = [_issues(1, "TC-002", "wrong total")]
    second = _loop_step(loop, reviews=rejected, doc=rev1, last_hop_kind="review", last_hop_outcome="succeeded")
    assert second["current_stage"] == "rework"
    assert review_loop_view.resolve_loop_provider(loop, second["current_stage"]) == "exec-ai"
    # the rework changed the scenario through its API (no new revision): it is reviewed
    third = _loop_step(loop, reviews=rejected, doc=rev1, last_hop_kind="rework", last_hop_outcome="succeeded",
                       scenario_reworked=True)
    assert third["current_stage"] == "review"
    # review 2 (a round of its own) returns issues as well: the count is spent, the loop stops without another rework
    twice = [_issues(2, "TC-003", "missing case", revision_no=2), *rejected]
    fourth = _loop_step(loop, reviews=twice, doc=rev1, last_hop_kind="review", last_hop_outcome="succeeded")
    assert (fourth["current_stage"], fourth["stop_reason"]) == ("stopped", exhaustion.EXHAUSTED)

    # the stopped loop is consumed on a card that stores "approve and continue": the last reviewed revision is approved
    # automatically, the node moves to the next card
    a = {**review, "basis_doc_id": "ts", "basis_revision_no": 1, "basis_rejection_count": 0}
    world = CardWorld(monkeypatch, a, {"doc_id": "ts", "type_code": "TS", "revision_no": 1, "rejection_count": 2,
                                        "doc_review_status": "rejected"}, stored={"after_review_exhausted": "continue"},
                      change_seq=3)
    jobs = []
    assigned.consume_loop_verdict("flow", a, {**loop, **fourth}, assigned.AUTO, jobs)

    assert world.rows[world.key]["verdict"] == sa.AUTO_APPROVED
    assert world.approved == [("ts", 1, assigned.auto_approval.AUTOMATION, "k")]
    assert world.rounds == [4]                      # the review round is pinned too: revision 1 + scenario change 3
    assert [cause for cause, _ in world.events] == [exhaustion.DECIDED, exhaustion.APPROVED]
    assert world.person == []                       # no review again, no take-over, no person's wait (B-1)


def test_a_spent_review_count_stops_a_test_card_that_stores_no_choice(monkeypatch):
    review = review_assignment(monkeypatch, "TS", review_count=1)
    no_stored_card_values(monkeypatch)
    loop = {**assigned.review_loop_request("flow", review), "test_card_cycle": True}
    # review count 1: the first review's issues spend it, no rework follows
    stopped = _loop_step(loop, reviews=[_issues(1, "TC-002", "wrong total")], doc={"doc_id": "ts", "revision_no": 1},
                         last_hop_kind="review", last_hop_outcome="succeeded")
    assert (stopped["current_stage"], stopped["stop_reason"]) == ("stopped", exhaustion.EXHAUSTED)
    a = {**review, "basis_doc_id": "ts", "basis_revision_no": 1, "basis_rejection_count": 0}
    world = CardWorld(monkeypatch, a, {"doc_id": "ts", "type_code": "TS", "revision_no": 1, "rejection_count": 1,
                                        "doc_review_status": "rejected"})

    assigned.consume_loop_verdict("flow", a, {**loop, **stopped}, assigned.AUTO, [])

    assert world.rows[world.key]["verdict"] != sa.AUTO_APPROVED
    assert world.approved == []                     # not passed: the card waits for a person's ✓ or a run again
    assert exhaustion.APPROVED not in [cause for cause, _ in world.events]


@pytest.mark.parametrize("test_card_cycle, expected", [
    pytest.param(False, ("stopped", exhaustion.EXHAUSTED), id="work card: the rework that spent the count stops"),
    pytest.param(True, ("review", None), id="test card: the rework is reviewed"),
])
def test_only_a_test_cards_loop_reviews_the_rework_after_its_last_counted_review(test_card_cycle, expected):
    loop = {"review_count": 1, "test_card_cycle": test_card_cycle}

    step = _loop_step(loop, reviews=[_issues(1, "TC-002", "wrong total")], doc={"doc_id": "ts", "revision_no": 2},
                      last_hop_kind="rework", last_hop_outcome="succeeded")

    assert (step["current_stage"], step["stop_reason"]) == expected


def test_the_second_review_of_an_unrevised_scenario_anchor_spends_a_count_of_two(monkeypatch):
    loop = {"review_count": 2, "test_card_cycle": True}
    anchor = {"doc_id": "ts", "type_code": "TS", "revision_no": 1}
    scenario = anchor_scenario(monkeypatch, ["ts"], change_seq=3)
    first = review_rounds.round_revision(anchor)          # the round revision the first review is registered under
    scenario["change_seq"] = 5                             # the rework changed the scenario; the anchor keeps revision 1
    second = review_rounds.round_revision(anchor)
    twice = [_issues(2, "TC-003", "missing case", revision_no=second),
             _issues(1, "TC-002", "wrong total", revision_no=first)]

    step = _loop_step(loop, reviews=twice, doc=anchor, last_hop_kind="review", last_hop_outcome="succeeded")

    assert (first, second) == (4, 6)
    assert (step["current_stage"], step["stop_reason"]) == ("stopped", exhaustion.EXHAUSTED)


@pytest.mark.parametrize("doc", [
    pytest.param({"doc_id": "tr", "type_code": "TR", "revision_no": 3}, id="a report"),
    pytest.param({"doc_id": "ts", "type_code": "T", "revision_no": 3}, id="an instruction"),
    pytest.param({"doc_id": "ts", "revision_no": 3}, id="no type"),
])
def test_any_document_but_a_scenario_anchor_keeps_its_revision_as_its_review_round(monkeypatch, doc):
    anchor_scenario(monkeypatch, None)                    # reading a scenario fails the test

    assert review_rounds.round_revision(doc) == 3


def test_a_ts_that_anchors_no_scenario_keeps_its_revision_as_its_review_round(monkeypatch):
    anchor_scenario(monkeypatch, ["another"], change_seq=7)

    assert review_rounds.round_revision({"doc_id": "ts", "type_code": "TS", "revision_no": 3}) == 3


@pytest.mark.parametrize("changed, expected", [
    pytest.param(0, True, id="the decided round: approved"),
    pytest.param(1, assigned.MOVED, id="the scenario changed since: not approved"),
])
def test_a_spent_count_approves_only_the_review_round_it_was_decided_in(monkeypatch, changed, expected):
    review = review_assignment(monkeypatch, "TS", review_count=2)
    no_stored_card_values(monkeypatch)
    a = {**review, "basis_doc_id": "ts", "basis_revision_no": 1, "basis_rejection_count": 0}
    world = CardWorld(monkeypatch, a, {"doc_id": "ts", "type_code": "TS", "revision_no": 1, "rejection_count": 2,
                                        "doc_review_status": "rejected"}, stored={"after_review_exhausted": "continue"},
                      change_seq=4)
    decided = exhaustion.remember(a["run_id"], a["node_key"], a["attempt_id"], a["stage"], {}, world.docs["ts"], a["seq"])
    world.scenario["change_seq"] += changed                 # the anchor keeps revision 1 either way

    moved = assigned.approve_for("flow", a, world.docs["ts"], assigned.AUTO)

    assert (decided["revision_no"], decided["round_revision_no"]) == (1, 5)
    assert moved == expected
    assert world.approved == ([("ts", 1, assigned.auto_approval.AUTOMATION, "k")] if expected is True else [])
    assert world.rounds == ([5] if expected is True else [])


@pytest.mark.parametrize("test_card_cycle, review_count, expected", [
    pytest.param(True, 2, ("stopped", exhaustion.EXHAUSTED),
                 id="test card, count reached: the last review's issues spend it"),
    pytest.param(True, 3, ("stopped", review_loop_gate.REVIEW_STALLED_STOP_CODE),
                 id="test card, count left: the same findings stall as before"),
    pytest.param(False, 2, ("stopped", review_loop_gate.REVIEW_STALLED_STOP_CODE),
                 id="work card: the same findings stall as before"),
])
def test_the_last_counted_review_repeating_the_findings_spends_a_test_cards_count(test_card_cycle, review_count,
                                                                                 expected):
    loop = {"review_count": review_count, "test_card_cycle": test_card_cycle}
    same = [_issues(2, "TC-002", "wrong total", revision_no=2), _issues(1, "TC-002", "wrong total")]

    step = _loop_step(loop, reviews=same, doc={"doc_id": "ts", "revision_no": 2}, last_hop_kind="review",
                      last_hop_outcome="succeeded")

    assert (step["current_stage"], step["stop_reason"]) == expected


def test_a_test_card_whose_count_is_spent_by_repeated_findings_approves_when_it_stores_continue(monkeypatch):
    review = review_assignment(monkeypatch, "TS", review_count=2)
    no_stored_card_values(monkeypatch)
    loop = {**assigned.review_loop_request("flow", review), "test_card_cycle": True}
    same = [_issues(2, "TC-002", "wrong total", revision_no=2), _issues(1, "TC-002", "wrong total")]
    stopped = _loop_step(loop, reviews=same, doc={"doc_id": "ts", "revision_no": 2}, last_hop_kind="review",
                         last_hop_outcome="succeeded")
    a = {**review, "basis_doc_id": "ts", "basis_revision_no": 2, "basis_rejection_count": 0}
    world = CardWorld(monkeypatch, a, {"doc_id": "ts", "type_code": "TS", "revision_no": 2, "rejection_count": 2,
                                        "doc_review_status": "rejected"}, stored={"after_review_exhausted": "continue"})

    assigned.consume_loop_verdict("flow", a, {**loop, **stopped}, assigned.AUTO, [])

    # the approval request reaches the approval contact (faked here: the real approval is not run)
    assert world.rows[world.key]["verdict"] == sa.AUTO_APPROVED
    assert world.approved == [("ts", 2, assigned.auto_approval.AUTOMATION, "k")]


def test_a_work_cards_loop_reworks_the_issues_of_its_last_counted_review():
    step = _loop_step({"review_count": 1}, reviews=[_issues(1, "TC-002", "wrong total")],
                      doc={"doc_id": "ts", "revision_no": 1}, last_hop_kind="review", last_hop_outcome="succeeded")

    assert step["current_stage"] == "rework"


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
UNCONFIRMED = [("TC-001", test_cycle.BASIS_UNCONFIRMED), ("TC-002", test_cycle.BASIS_UNCONFIRMED),
               ("TC-003", test_cycle.BASIS_UNCONFIRMED), ("TC-004", None)]     # the stored flag leaves no case out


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


# ── a review of a scenario its document keeps ends by its cases ──

def _reviewed(case_id, result, required=True, note="", execution="done", basis_id="B1"):
    return {**_done(case_id, basis_id, required, execution), "review_result": result, "review_note": note}


def test_the_end_with_a_run_case_left_without_its_result_is_refused(monkeypatch):
    rows = [_reviewed("TC-001", "pass"), _reviewed("TC-002", "not_run"), _reviewed("TC-003", "not_run", required=False)]

    refusal = review_end_of(monkeypatch, rows)
    assert refusal["code"] == test_cycle.CASE_REVIEWS_MISSING
    assert [c["case_id"] for c in refusal["cases"]] == ["TC-002", "TC-003"]
    assert review_end_of(monkeypatch, rows, own_cycle=False) is None    # a v0.1 TS / an old-path attempt


def test_every_case_judged_with_failed_cases_ends_without_a_pass(monkeypatch):
    # nothing is left to run, so the work does not go back: the card's approval is decided by what comes after it
    rows = [_reviewed("TC-001", "pass"), _reviewed("TC-002", "fail", note="wrong total"),
            _reviewed("TC-003", "fail", required=False, note="slow")]

    end = review_end_of(monkeypatch, rows)
    assert end["verdict"] == "hold"
    assert [(item["locus"], item["cause"]) for item in end["findings"]] == [
        ("TC-002", ai_run_ports.CASES_BROKEN), ("TC-003", ai_run_ports.CASES_BROKEN)]
    assert review_end_of(monkeypatch, rows[:1]) == {"verdict": "pass", "findings": None}


def test_a_case_left_to_run_returns_the_work_to_the_execution_ai(monkeypatch):
    rows = [_reviewed("TC-001", "pass", basis_id="B0"), _reviewed("TC-002", "not_run", execution="not_run"),
            _reviewed("TC-003", "fail", execution="broken"), _reviewed("TC-004", "fail", basis_id="B0")]

    end = review_end_of(monkeypatch, rows)

    assert end["verdict"] == "issues"                                   # a pass on another source stands, a fail not
    assert [item["locus"] for item in end["findings"]] == ["TC-002", "TC-003", "TC-004"]
    assert [item["locus"] for item in review_end_of(monkeypatch, [])["findings"]] == ["scenario"]    # no case at all


@pytest.mark.parametrize("verdict", ["pass", "issues", None])
def test_the_review_submission_is_refused_before_anything_is_recorded(monkeypatch, verdict):
    rows = [_reviewed("TC-001", "pass"), _reviewed("TC-002", "not_run")]
    routes_review = review_submission_route(monkeypatch, rows)

    response = routes_review._handle_review_submission(
        SimpleNamespace(headers={}), "raw", {"project": "p", "doc_id": "ts", "verdict": verdict, "findings": []})

    body = json.loads(response.body)
    assert (response.status_code, body["error"]["code"]) == (409, test_cycle.CASE_REVIEWS_MISSING)
    assert [c["case_id"] for c in body["error"]["details"]["cases"]] == ["TC-002"]
