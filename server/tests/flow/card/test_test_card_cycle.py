"""A test card's cycle is a work card's: the execution AI writes the scenario and runs its cases, its self-check returns
the work without a review, the review AI's rejection goes to the execution AI's rework, and a spent review count
approves the card. The server never runs a case by itself, and old case records read as 실시 / 결과."""
from __future__ import annotations

import importlib.util
import json
import os
from types import SimpleNamespace

import pytest

from contextlib import nullcontext

from flowgate.ai.invoke.engine import review_loop_gate, review_loop_view
from flowgate.delivery.verify.runs import basis as test_basis
from flowgate.delivery.verify.runs import spec, spec_results
from flowgate.flow.card.settings import fields, test_cycle, ts_execution
from flowgate.flow.card.settings.review import assigned, exhaustion
from flowgate.flow.card.settings.stages import assignment as sa

TEST_NODE = {"node_key": "k", "node_type": "document", "doc_type": "TS"}


def _review_assignment(monkeypatch, plan_result_type, review_count=1):
    """The result review ``start_stage`` assigns after the execution AI (``exec-ai``) wrote the scenario."""
    rows = {("att", sa.RESULT, 0): {"attempt_id": "att", "stage": sa.RESULT, "seq": 0, "actor": sa.AI,
                                    "provider_id": "exec-ai", "plan_instruction_type": None,
                                    "plan_result_type": plan_result_type}}
    monkeypatch.setattr(sa.run_steps, "require_guard", lambda flow_id: None)
    monkeypatch.setattr(sa, "enabled", lambda: True)
    monkeypatch.setattr(sa.store, "read", lambda attempt, stage, seq: rows.get((attempt, stage, seq)))
    monkeypatch.setattr(sa.store, "has_any", lambda attempt: True)
    monkeypatch.setattr(sa.store, "insert_if_absent", lambda row: (row, False))
    monkeypatch.setattr(sa, "_initialize_pending", lambda *args: None)
    monkeypatch.setattr(sa, "_slot_value", lambda *args: (None, None))
    monkeypatch.setattr(sa.flow_access, "repeat_choices", lambda: (-1, 1, 2, 3))
    monkeypatch.setattr(sa.resolve, "read_card_role_inputs",
                        lambda flow_id, node: SimpleNamespace(stored={"review_count": review_count}))
    monkeypatch.setattr(sa.resolve, "resolve_role",
                        lambda *args, **kwargs: SimpleNamespace(outcome="ai", provider_id="review-ai", source="card"))
    monkeypatch.setattr(sa, "assignment_from", lambda stage, r, starter: {
        "actor": sa.AI, "provider_id": "review-ai", "provider_name": "review", "source": "card"})
    return sa.start_stage("flow", {"run_id": "run", "started_by": "u"}, TEST_NODE, "att", sa.RESULT_REVIEW, 0,
                          author=sa.AI, project_id="p")


def _loop_step(loop, **state):
    """The review loop's next stage (``resolve_document_review_loop_gate``) for the card's loop request ``loop``."""
    return review_loop_gate.resolve_document_review_loop_gate({**loop, "review_run_id": "loop-1", **state})


class _CardWorld:
    """The stored rows ``consume_loop_verdict`` reads and writes after the loop stopped: the review assignment, the
    node run in review, the scenario (revision 2, the rework's), the run events, the automatic approval (the contact
    that completes the node and starts the next card) and every person path (take-over, B-1, a new review)."""

    def __init__(self, monkeypatch, a, doc):
        self.key = (a["attempt_id"], a["stage"], a["seq"])
        self.rows = {self.key: dict(a, stage_state=sa.ACTIVE, verdict=None)}
        self.docs = {doc["doc_id"]: dict(doc)}
        self.events, self.approved, self.person = [], [], []
        mp = monkeypatch
        mp.setattr(assigned.flow_access, "with_flow_guard", lambda flow_id, body: body())
        mp.setattr(sa.store, "read", lambda attempt, stage, seq: self.rows.get((attempt, stage, seq)))
        mp.setattr(sa.store, "update_state", self._update_state)
        mp.setattr(sa, "current_review_assignment", lambda attempt, stage: self.rows.get(self.key))
        mp.setattr(sa, "issued_to_of", lambda node, run, actor=None: "u")
        mp.setattr(assigned.run_reads, "node_run",
                   lambda run_id, key: {"status": "review", "result_doc_id": doc["doc_id"], "stage": sa.RESULT})
        mp.setattr(assigned.run_reads, "attempt_hold", lambda *args: nullcontext(True))
        mp.setattr(assigned.run_steps, "document_row", lambda doc_id: dict(self.docs[doc_id]) if doc_id in self.docs else None)
        mp.setattr(assigned.run_steps, "rejection_count", lambda d: d.get("rejection_count") or 0)
        mp.setattr(assigned.run_steps, "run_by_id", lambda run_id: {"run_id": run_id, "started_by": "u"})
        mp.setattr(assigned.run_steps, "run_node_row", lambda flow_id, run, key: dict(TEST_NODE))
        mp.setattr(assigned.run_steps, "taken_judged", lambda *args: False)
        mp.setattr(assigned.run_steps, "append_run_event",
                   lambda run_id, cause, reason, extra, ctx=None: self.events.append((cause, dict(extra))))
        mp.setattr(exhaustion, "records", lambda run_id, key, attempt, cause: [
            e for c, e in self.events if c == cause and e.get("node_key") == key and e.get("attempt_id") == attempt])
        mp.setattr(assigned.repository, "values", lambda flow_id, node_key: {})
        mp.setattr(assigned, "approval_wait_reasons_for", lambda *args: [])
        mp.setattr(assigned.auto_approval, "approve", self._approve)
        for name in ("take_over_submission", "record_once", "open_review_stage_locked"):
            mp.setattr(assigned, name, lambda *args, _name=name, **kw: self.person.append(_name))

    def _update_state(self, attempt, stage, seq, state, new_state, verdict=None):
        row = self.rows[(attempt, stage, seq)]
        if row["stage_state"] != state:
            return False
        row.update(stage_state=new_state, verdict=verdict)
        return True

    def _approve(self, flow_id, doc_id, actor, authority=None, *, node_key=None, attempt_id=None, mark=None,
                 expected_revision=None, author=None):
        self.docs[doc_id]["doc_review_status"] = "approved"
        self.approved.append((doc_id, expected_revision, authority, node_key))
        return True


def test_review_count_one_reviews_once_then_the_execution_ai_reworks_then_the_card_moves_on(monkeypatch):
    assert sa.stage_plan_of(fields.TEST, TEST_NODE, {}) == {"instruction_type": None, "result_type": "TS"}
    review = _review_assignment(monkeypatch, "TS", review_count=1)
    assert (review["review_rounds"], review["provider_id"], review["rework_provider_id"]) == (1, "review-ai", "exec-ai")
    monkeypatch.setattr(assigned.repository, "values", lambda flow_id, node_key: {})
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

    # the stopped loop is consumed: the reworked revision is approved automatically, the node moves to the next card
    a = {**review, "basis_doc_id": "ts", "basis_revision_no": 1, "basis_rejection_count": 0}
    world = _CardWorld(monkeypatch, a, {"doc_id": "ts", "type_code": "TS", "revision_no": 2, "rejection_count": 1,
                                        "doc_review_status": "submitted"})
    jobs = []
    assigned.consume_loop_verdict("flow", a, {**loop, **third}, assigned.AUTO, jobs)

    assert world.rows[world.key]["verdict"] == sa.AUTO_APPROVED
    assert world.approved == [("ts", 2, assigned.auto_approval.AUTOMATION, "k")]
    assert [cause for cause, _ in world.events] == [exhaustion.DECIDED, exhaustion.APPROVED]
    assert world.person == []                       # no review again, no take-over, no person's wait (B-1)


def test_an_attempt_opened_before_the_cycle_keeps_its_report_review_without_rework(monkeypatch):
    review = _review_assignment(monkeypatch, "TSR", review_count=1)

    assert (review["review_rounds"], review["rework_provider_id"]) == (1, None)


def _finish(monkeypatch, left, *, may_return=True):
    calls = {}
    monkeypatch.setattr(ts_execution.test_cycle, "open_cases", lambda ts: left)
    monkeypatch.setattr(ts_execution.test_cycle, "may_return", lambda flow_id, key, attempt: may_return)
    monkeypatch.setattr(ts_execution, "load_context", lambda *args: SimpleNamespace(jobs=[]))
    monkeypatch.setattr(ts_execution.stages, "act_result_stage",
                        lambda ctx, node, a, issued_to, doc_id, plan, **kw: calls.setdefault("returned", kw) and None)
    monkeypatch.setattr(ts_execution.stages, "take_written_result",
                        lambda ctx, node, a, issued_to, doc, plan, **kw: calls.setdefault("review", doc["doc_id"]) and None)
    monkeypatch.setattr(ts_execution.stages, "fail", lambda a, cause, *args, **kw: calls.setdefault("failed", cause))
    monkeypatch.setattr(ts_execution.run_steps, "set_dispatch_error", lambda run_id, key, error: None)
    outcome = ts_execution._finish_direct(
        {"run_id": "run"}, TEST_NODE, {"provider_id": "exec-ai"}, "att", {"doc_id": "ts", "project_id": "p"},
        {"instruction_type": None, "result_type": "TS"}, {"group_id": "flow", "issued_to": "u"}, [])
    return outcome, calls


def test_a_self_check_return_goes_back_to_the_execution_ai_and_spends_no_review(monkeypatch):
    outcome, calls = _finish(monkeypatch, [{"case_id": "TC-002", "execution": "not_run", "stale": False}])

    assert outcome == ts_execution.RETURNED
    assert calls == {"returned": {"self_check": ["TC-002"]}}          # no review opened, no review count spent


def test_every_required_case_run_takes_the_scenario_to_its_review(monkeypatch):
    outcome, calls = _finish(monkeypatch, [])

    assert (outcome, calls) == (ts_execution.TAKEN, {"review": "ts"})


def test_returns_past_the_cards_restart_fail_the_stage(monkeypatch):
    outcome, calls = _finish(monkeypatch, [{"case_id": "TC-001"}], may_return=False)

    assert (outcome, calls) == (ts_execution.FAILED, {"failed": test_cycle.SELF_CHECK_FAILED})


def test_the_returns_are_counted_from_the_attempts_returned_requests(monkeypatch):
    rows = [{"request_json": json.dumps({"job": {"self_check": ["TC-001"]}})},
            {"request_json": json.dumps({"job": {}})}, {"request_json": "not json"}]
    store = SimpleNamespace(_fetch_all=lambda sql, params: rows)
    monkeypatch.setattr("flowgate.infra.db.connection.get_store", lambda: store)

    assert test_cycle.returns_used("att") == 1
    assert test_cycle.self_check_case_ids({"self_check": ["TC-001"]}) == ["TC-001"]


def test_the_server_never_runs_a_case_again_by_itself(monkeypatch):
    assert importlib.util.find_spec("flowgate.flow.card.settings.review.report_rerun") is None
    assert not hasattr(assigned, "report_rerun")

    def refused(*args, **kwargs):
        raise AssertionError("no report, failure review or chain on the card's own cycle")

    run = {"run_id": "r1", "overall": "FAIL", "result_meta": json.dumps(
        {"live_verdict": {"state": "valid", "reasons": [], "live_basis_id": "b1"}})}
    monkeypatch.setattr(spec_results, "scenario_only", lambda doc: True)
    monkeypatch.setattr(spec_results.db_test_runs, "get_run", lambda run_id: run)
    monkeypatch.setattr(spec_results, "_emit_finished", lambda *args: None)
    for name in ("assemble_tsr", "_handle_spec_failure", "continue_chain_after_test_gate"):
        monkeypatch.setattr(spec_results, name, refused)

    outcome = spec_results.finalize_spec_results({"doc_id": "ts", "group_id": "flow"}, run)

    assert (outcome["tsr_doc_id"], outcome["failure_origin"], outcome["continuation"]) == (None, None, None)


@pytest.mark.parametrize("status, skip_reason, execution", [
    ("PASS", "", "done"),
    ("FAIL", "", "done"),              # ran to the end but failed: 실시; the review AI writes 불합격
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


def _self_check(monkeypatch, rows, *, meta, judged=None, raised=False):
    record = {"run_id": "r1", "result_meta": json.dumps(meta)}
    monkeypatch.setattr(spec_results, "current_case_rows", lambda doc, parsed=None: (record, rows))

    def verdict(doc, basis, cases=None, **kw):
        if raised:
            raise RuntimeError("worktree gone")
        return judged

    monkeypatch.setattr(test_basis, "verdict", verdict)
    return [(c["case_id"], c.get("reason")) for c in test_cycle.open_cases({"doc_id": "ts"})]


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
    assert _self_check(monkeypatch, ROWS, meta=meta, judged=judged, raised=raised) == UNCONFIRMED


def test_a_done_case_on_the_source_now_goes_to_the_review_and_one_on_another_goes_back(monkeypatch):
    rows = [_done("TC-001", "B2"), _done("TC-002", "B1")]
    valid = {"state": test_basis.STALE, "live_basis_id": "B2"}

    assert _self_check(monkeypatch, rows, meta={"test_basis": {"basis_id": "B1"}}, judged=valid) == [("TC-002", None)]
    assert _self_check(monkeypatch, [_done("TC-001", "B2")], meta={"basis_id": "B2"},
                       judged={"state": test_basis.VALID, "live_basis_id": "B2"}) == []


# ── the review AI's verdict comes after a result for every case ──

def _reviewed(case_id, result, required=True, note=""):
    return {"case_id": case_id, "required": required, "execution": "done", "review_result": result,
            "review_note": note}


def _verdict(monkeypatch, rows, verdict, *, own_cycle=True):
    monkeypatch.setattr(test_cycle, "scenario_only", lambda doc: own_cycle)
    monkeypatch.setattr(spec_results, "current_case_rows", lambda doc, parsed=None: ({"run_id": "r1"}, rows))
    return test_cycle.verdict_refusal({"doc_id": "ts", "type_code": "TS", "group_id": "flow"}, verdict)


def test_a_verdict_with_a_case_left_without_its_result_is_refused(monkeypatch):
    rows = [_reviewed("TC-001", "pass"), _reviewed("TC-002", "not_run"), _reviewed("TC-003", "not_run", required=False)]

    for verdict in ("pass", "issues"):
        refusal = _verdict(monkeypatch, rows, verdict)
        assert refusal["code"] == test_cycle.CASE_REVIEWS_MISSING
        assert [c["case_id"] for c in refusal["cases"]] == ["TC-002", "TC-003"]
    assert _verdict(monkeypatch, rows, "hold") is None                     # a person decides: never refused here
    assert _verdict(monkeypatch, rows, "pass", own_cycle=False) is None    # a v0.1 TS / an old-path attempt


def test_a_pass_over_a_required_failed_case_is_refused_and_issues_is_taken(monkeypatch):
    rows = [_reviewed("TC-001", "pass"), _reviewed("TC-002", "fail", note="wrong total"),
            _reviewed("TC-003", "fail", required=False, note="slow")]

    assert _verdict(monkeypatch, rows, "pass") == {"code": test_cycle.CASE_REVIEW_FAILED,
                                                   "cases": [{"case_id": "TC-002", "review_note": "wrong total"}]}
    assert _verdict(monkeypatch, rows, "issues") is None
    assert _verdict(monkeypatch, [_reviewed("TC-001", "pass"), rows[2]], "pass") is None


def test_the_review_submission_refuses_the_verdict_before_anything_is_recorded(monkeypatch):
    key = "FLOWGATE_AGENT_PEPPER_ID"        # the route's imports may mirror it into the environment: put back after
    monkeypatch.setenv(key, os.environ.get(key, ""))
    if not os.environ[key]:
        monkeypatch.delenv(key)
    from flowgate.flow.card.identity import document_mentions
    from flowgate.workspace.document.inbox import routes_review

    doc = {"doc_id": "ts", "type_code": "TS", "group_id": "flow", "project_id": "p", "revision_no": 2}
    monkeypatch.setattr(routes_review.token_service, "verify",
                        lambda raw: {"issued_to": "u", "project": "p", "token_id": "t", "group_id": "flow"})
    monkeypatch.setattr(routes_review, "_check_context_binding", lambda **kw: None)
    monkeypatch.setattr(routes_review, "has_permission", lambda *args: True)
    monkeypatch.setattr(routes_review.db_docs, "get_by_id", lambda doc_id: dict(doc))
    monkeypatch.setattr(routes_review, "_disposed_group_fail", lambda *args: None)
    monkeypatch.setattr(routes_review, "_encoding_guard", lambda **kw: None)
    monkeypatch.setattr(document_mentions, "find", lambda *args: [])

    def recorded(*args, **kwargs):
        raise AssertionError("a refused verdict records nothing")

    monkeypatch.setattr(routes_review, "_review_provenance", recorded)
    rows = [_reviewed("TC-001", "pass"), _reviewed("TC-002", "not_run")]
    monkeypatch.setattr(test_cycle, "scenario_only", lambda d: True)
    monkeypatch.setattr(spec_results, "current_case_rows", lambda d, parsed=None: ({"run_id": "r1"}, rows))

    response = routes_review._handle_review_submission(
        SimpleNamespace(headers={}), "raw", {"project": "p", "doc_id": "ts", "verdict": "pass", "findings": []})

    body = json.loads(response.body)
    assert (response.status_code, body["error"]["code"]) == (409, test_cycle.CASE_REVIEWS_MISSING)
    assert [c["case_id"] for c in body["error"]["details"]["cases"]] == ["TC-002"]
