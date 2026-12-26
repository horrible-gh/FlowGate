"""The test card cycle on its scenario (F198-4 design 3.0-3.4, 3.6): the result stage secures the scenario, the
self-check and the verdict read its cases, the approval leaves a snapshot, the anchor's body is never written and the
rework is told by the scenario's change number."""
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from flowgate.ai.invoke.engine import oracle, review_loop_view
from flowgate.delivery.verify.repository import scenario_store
from flowgate.delivery.verify.runs import direct_mention
from flowgate.flow.card.completion import own_effects
from flowgate.flow.card.document_edit.errors import GraphApiError
from flowgate.flow.card.document_edit.rules import type_rules
from flowgate.flow.card.scenario import service
from flowgate.flow.card.settings import test_cycle, ts_execution
from flowgate.flow.card.settings.review import exhaustion, judged
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.card.settings.runtime import auto_approval, run_reads
from flowgate.flow.workflow.pipeline import service as pipeline_service
from flowgate.infra.db.connection import now_iso
from flowgate.shared import ai_run_ports
from flowgate.workspace.document.repository import document_review_rounds as review_rounds
from flowgate.workspace.document.repository import document_reviews, documents
from testkit.fakes import card_cycle
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.seed import ai_prompt, flow_card

MANUAL = {"check_method": "manual", "checker": "ai", "procedure": "open the page", "expected": "a list"}


@pytest.fixture
def flow(card_flow):
    return card_flow


@pytest.fixture
def card(flow, admin_user):
    return flow_card.test_card(flow, admin_user)


@pytest.fixture
def actor(admin_user):
    return {"kind": "human", "user_id": admin_user["user_id"], "name": "tester", "is_admin": True}


def _secure(flow, card, admin_user):
    node = service.card_node(flow["group_id"], card["node_key"])
    ctx = SimpleNamespace(flow_id=flow["group_id"])
    return with_flow_guard(flow["group_id"], lambda: test_cycle.secure_scenario(ctx, node, admin_user["user_id"]))


@pytest.fixture
def scenario(flow, card, admin_user):
    _secure(flow, card, admin_user)
    return scenario_store.get_scenario_for_card(flow["group_id"], card["node_key"])


@pytest.fixture
def anchor(scenario):
    return documents.get_by_id(scenario["anchor_doc_id"])


def _cases(scenario):
    return service.register_cases(scenario, [
        {"case_label": "TC-001", "title": "first", **MANUAL},
        {"case_label": "TC-002", "title": "second", **MANUAL}], by="ai")


def _done(scenario, case, actor):
    run, = service.start_runs(scenario, [case["case_id"]], actor)
    service.record_result(run, {"state": "done", "outcome": "pass"}, actor)
    return run


def _review(scenario, case, verdict, exec_id=None):
    service.record_reviews(scenario, [{"case_id": case["case_id"], "exec_id": exec_id, "verdict": verdict}],
                           reviewer_kind="ai", reviewer_name="reviewer")


def _end(anchor):
    """What the end of a review outside a loop comes to: ``(verdict or code, the cases it names)``."""
    end = test_cycle.review_end(anchor, None)
    if "code" in end:
        return end["code"], [case["case_id"] for case in end["cases"]]
    return end["verdict"], [finding["locus"] for finding in end["findings"] or []]


COMPLETE = ("pass", [])


def test_the_result_stage_secures_one_scenario_whose_anchor_is_the_cards_scenario_line(store, flow, card, admin_user):
    first = _secure(flow, card, admin_user)
    again = _secure(flow, card, admin_user)

    scenario = scenario_store.get_scenario_by_anchor(first)
    assert again == first and scenario["created_via"] == "card_cycle"
    assert flow_card.line_document(flow, card, "scenario")["doc_id"] == first
    assert store._fetch_one("SELECT COUNT(*) AS n FROM test_scenarios", [])["n"] == 1
    assert service.GUIDE.count("\n") == 1 and scenario["scenario_id"] in service.GUIDE.format(
        scenario_id=scenario["scenario_id"])


def test_the_self_check_and_the_end_of_the_review_read_the_scenarios_cases(scenario, anchor, actor):
    first, second = _cases(scenario)

    assert [c["case_id"] for c in test_cycle.open_cases(anchor)] == ["TC-001", "TC-002"]
    assert _end(anchor) == ("issues", ["TC-001", "TC-002"])        # nothing ran: the execution AI's work

    run = _done(scenario, first, actor)
    assert [c["case_id"] for c in test_cycle.open_cases(anchor)] == ["TC-002"]
    missing = test_cycle.review_end(anchor, None)
    assert _end(anchor) == (test_cycle.CASE_REVIEWS_MISSING, ["TC-001"])
    assert missing["reviews"].endswith(f"/test-scenarios/{scenario['scenario_id']}/reviews")
    _review(scenario, first, "fail", run["exec_id"])
    _review(scenario, second, "fail")                             # a case never run: its verdict digests nothing
    assert _end(anchor) == ("issues", ["TC-002"])

    _review(scenario, second, "pass", _done(scenario, second, actor)["exec_id"])
    assert _end(anchor) == ("hold", ["TC-001"])                    # nothing left to run: the failed case is broken

    _review(scenario, first, "pass", run["exec_id"])
    assert _end(anchor) == COMPLETE


def test_no_case_can_be_registered_or_changed_to_be_left_out_of_the_self_check(scenario, anchor, actor):
    case, = service.register_cases(scenario, [
        {"case_label": "TC-001", "title": "first", "required": False, **MANUAL}], by="ai")

    assert case["required"] == 1
    with pytest.raises(HTTPException) as refused:
        service.update_case(case, {"required": False}, by="ai")
    assert (refused.value.status_code, refused.value.detail["fields"]) == (422, ["required"])
    assert [c["case_id"] for c in test_cycle.open_cases(anchor)] == ["TC-001"]


def test_an_older_case_stored_as_optional_goes_back_until_it_is_run_or_skipped(monkeypatch, scenario, anchor, actor):
    first, second = _cases(scenario)
    scenario_store.update_case_display(second["case_id"], required=False)
    _done(scenario, first, actor)

    outcome, calls = card_cycle.finish_direct(monkeypatch, ts=anchor)
    assert outcome == ts_execution.RETURNED and calls == {"returned": {"self_check": ["TC-002"]}}
    run, = service.start_runs(scenario, None, actor, open_cases_only=True)
    assert run["case_id"] == second["case_id"]
    service.record_result(run, {"state": "skipped", "skip_reason": "no such page any more"}, actor)
    assert test_cycle.open_cases(anchor) == []


def test_a_wrong_case_is_judged_a_fail_and_a_remark_alone_is_no_verdict(scenario, anchor, actor):
    first, second = _cases(scenario)
    run = _done(scenario, first, actor)
    _review(scenario, first, "pass", run["exec_id"])
    ran = _done(scenario, second, actor)
    remark = service.add_remark(scenario, second, {"text": "the expected list is wrong"}, author_kind="ai",
                                author_name="reviewer")

    assert _end(anchor) == (test_cycle.CASE_REVIEWS_MISSING, ["TC-002"])
    _review(scenario, second, "fail", ran["exec_id"])              # judged: its open remark is the fail's reason
    assert _end(anchor) == ("hold", ["TC-002"])

    service.update_remark(remark["remark_id"], {"state": "resolved"})
    assert _end(anchor) == ("hold", ["TC-002"])
    service.add_remark(scenario, second, {"text": "still wrong"}, author_kind="ai", author_name="reviewer")
    service.remove_case(second, by="chat")                         # a removed case is no case of the scenario
    assert _end(anchor) == COMPLETE


@pytest.mark.parametrize("cause, decided, kind", [
    ("ai_review_passed", None, "review_pass"), ("no_review_submitted", None, "no_review"),
    ("no_review_submitted", exhaustion.DECIDED, "review_exhausted_continue"),
    ("no_review_submitted", judged.DECIDED, "all_judged"), ("human_approved", None, "human"),
    ("human_approved", judged.DECIDED, "human")])
def test_the_cards_approval_leaves_the_scenarios_snapshot(monkeypatch, scenario, anchor, actor, cause, decided, kind):
    first, _ = _cases(scenario)
    run = _done(scenario, first, actor)
    revision = int(anchor.get("revision_no") or 0)
    decisions = [{"doc_id": anchor["doc_id"], "revision_no": revision}] if decided else []
    card_cycle.exhaustion_decisions(monkeypatch, decisions, decided)

    snapshot = test_cycle.record_approval(anchor["doc_id"], cause, "approver", run_id="run-1",
                                          node_key=scenario["node_key"], attempt_id="att-1", revision_no=revision)

    assert snapshot["approval_kind"] == kind and snapshot["approved_by"] == "approver"
    assert scenario_store.get_scenario(scenario["scenario_id"])["approved_snapshot_id"] == snapshot["snapshot_id"]
    assert {c["case_id"]: c["exec_id"] for c in snapshot["cases"]}[first["case_id"]] == run["exec_id"]


def test_only_a_server_decision_of_this_result_names_its_approval(monkeypatch, scenario, anchor):
    revision = int(anchor.get("revision_no") or 0)
    kind = dict(run_id="run-1", node_key=scenario["node_key"], attempt_id="att-1", doc_id=anchor["doc_id"],
                revision_no=revision)
    asked = card_cycle.exhaustion_decisions(monkeypatch, [{"doc_id": "the-brief", "revision_no": revision},
                                                          {"doc_id": anchor["doc_id"], "revision_no": revision + 1}])

    assert test_cycle.approval_kind("no_review_submitted", **kind) == "no_review"
    assert asked == [("run-1", scenario["node_key"], "att-1", cause) for cause in (exhaustion.DECIDED, judged.DECIDED)]
    assert test_cycle.approval_kind("no_review_submitted", **{**kind, "run_id": None}) == "no_review"


def test_a_scenario_with_no_case_is_never_a_result_nor_a_pass(scenario, anchor):
    assert [c["case_id"] for c in test_cycle.open_cases(anchor)] == [test_cycle.NO_CASES]
    assert _end(anchor) == ("issues", ["scenario"])                   # back to the execution AI, which registers cases
    with pytest.raises(pipeline_service.TransitionError, match="scenario_no_cases"):
        pipeline_service._require_test_gate_for_approval(anchor)

    for case in _cases(scenario):
        service.remove_case(case, by="ai")
    assert [c["case_id"] for c in test_cycle.open_cases(anchor)] == [test_cycle.NO_CASES]
    assert _end(anchor) == ("issues", ["scenario"])


def test_the_execution_ais_end_over_no_case_returns_the_work_and_never_takes_the_result(monkeypatch, anchor):
    outcome, calls = card_cycle.finish_direct(monkeypatch, ts=anchor)
    assert outcome == ts_execution.RETURNED and calls == {"returned": {"self_check": [test_cycle.NO_CASES]}}

    outcome, calls = card_cycle.finish_direct(monkeypatch, ts=anchor, may_return=False)
    assert outcome == ts_execution.FAILED and calls == {"failed": test_cycle.SELF_CHECK_FAILED}
def test_the_anchor_is_written_through_the_api_only(flow, card, scenario, anchor, admin_user):
    with pytest.raises(GraphApiError) as refused:
        type_rules.rule_for(anchor)
    assert refused.value.status == 409 and refused.value.code == test_cycle.SCENARIO_API_ONLY

    token = {"token_id": "tok_none", "group_id": flow["group_id"], "doc_ref": anchor["doc_id"]}
    refusal = test_cycle.new_scenario_refusal(token)
    assert (refusal["scenario_id"], refusal["node_key"]) == (scenario["scenario_id"], card["node_key"])
    assert refusal["cases"].endswith(f"/test-scenarios/{scenario['scenario_id']}/cases")
    assert test_cycle.new_scenario_refusal({**token, "doc_ref": None}) is None
    assert test_cycle.record_approval("no-such-document", "human_approved", "u") is None


def test_the_anchor_takes_no_ts_test_gate_and_admits_no_run(scenario, anchor):
    _cases(scenario)
    pipeline_service._require_test_gate_for_approval(anchor)
    assert own_effects.has_effect(anchor) is False
    assert own_effects.has_effect({"doc_id": "not-an-anchor", "type_code": "TS"}) is True


def test_a_rework_is_told_by_the_scenarios_change_number(store, scenario, anchor, admin_user):
    documents.update(anchor["doc_id"], {"doc_review_status": "pending_review"})
    pipeline_service.transition_document_review(doc_id=anchor["doc_id"], action="reject",
                                                actor_user_id=admin_user["user_id"],
                                                user_permissions={"document.reject"}, comment="TC-001 wrong")
    rejected = documents.get_by_id(anchor["doc_id"])
    mark = json.loads(rejected["rejection_history"])[-1]["scenario_change_seq"]

    assert mark == scenario_store.get_scenario(scenario["scenario_id"])["change_seq"]
    assert review_loop_view.scenario_reworked(rejected) is False
    probed = oracle._probe_doc_revision(anchor["doc_id"])     # the rework hop's judge: no revision is ever made
    _cases(scenario)
    assert review_loop_view.scenario_reworked(rejected) is True
    assert oracle._probe_doc_revision(anchor["doc_id"]) > probed
    assert review_loop_view.scenario_reworked({"doc_id": "other", "type_code": "TS"}) is None


def test_only_a_scenario_anchors_loop_runs_the_test_card_cycle(scenario, anchor):
    assert review_loop_view.scenario_anchor(anchor) is True
    assert review_loop_view.scenario_anchor({"doc_id": "other", "type_code": "TS"}) is False
    assert review_loop_view.scenario_anchor({**anchor, "type_code": "TR"}) is False
    assert review_loop_view.scenario_anchor(None) is False


def test_an_anchors_review_round_moves_with_its_scenario_and_not_with_a_second_verdict(scenario, anchor):
    revision = int(anchor["revision_no"] or 0)
    first = review_rounds.round_revision(anchor)
    review_rounds.claim("loop-1", anchor["doc_id"], first)

    assert first == revision + scenario_store.get_scenario(scenario["scenario_id"])["change_seq"]
    assert first == oracle._probe_doc_revision(anchor["doc_id"])
    assert review_rounds.is_registered("loop-1", anchor["doc_id"], review_rounds.round_revision(anchor))
    _cases(scenario)                                    # the rework: the scenario changes, the anchor does not
    reworked = documents.get_by_id(anchor["doc_id"])
    assert int(reworked["revision_no"] or 0) == revision
    assert review_rounds.round_revision(reworked) > first
    assert not review_rounds.is_registered("loop-1", anchor["doc_id"], review_rounds.round_revision(reworked))
    # any other document keeps its plain revision as its round
    assert review_rounds.round_revision({**reworked, "type_code": "TR"}) == revision
    assert review_rounds.round_revision({"doc_id": "other", "type_code": "TS", "revision_no": 2}) == 2


def test_a_pass_answers_the_review_round_it_was_registered_in(scenario, anchor, admin_user):
    document_reviews.insert_review(anchor["doc_id"], review_rounds.round_revision(anchor), admin_user["user_id"], "pass",
                                   "[]", None, now_iso(), review_run_id="loop-1")

    assert run_reads.submission_passed(anchor["doc_id"]) is True
    assert run_reads.submission_judged(anchor["doc_id"]) is True
    _cases(scenario)                                    # changed after the pass: a round no review answered
    assert run_reads.submission_passed(anchor["doc_id"]) is False
    assert run_reads.submission_judged(anchor["doc_id"]) is False


def test_the_approval_pin_holds_the_anchors_review_round(scenario, anchor):
    revision, reviewed = int(anchor["revision_no"] or 0), review_rounds.round_revision(anchor)

    assert auto_approval.pinned(anchor["doc_id"], revision, lambda: "written", reviewed) == "written"
    _cases(scenario)                                    # the scenario changes, the anchor keeps its revision
    with pytest.raises(auto_approval.RevisionMoved):
        auto_approval.pinned(anchor["doc_id"], revision, lambda: "written", reviewed)
    assert auto_approval.pinned(anchor["doc_id"], revision, lambda: "written") == "written"     # the revision alone



def test_failed_cases_end_the_review_without_a_pass_once_every_case_is_judged(scenario, anchor, actor):
    first, second = _cases(scenario)
    for case, reason in ((first, "the total is off by one"), (second, "the expected list is wrong")):
        run = _done(scenario, case, actor)
        assert _end(anchor)[0] != "pass"
        _review(scenario, case, "fail", run["exec_id"])
        service.add_remark(scenario, case, {"text": reason}, author_kind="ai", author_name="reviewer")

    assert _end(anchor) == ("hold", ["TC-001", "TC-002"])


@pytest.mark.parametrize("locale", ["ko", "ja", "en"])
def test_the_review_request_asks_for_case_verdicts_and_the_end_only(anchor, locale):
    token = {"project": anchor["project_id"], "group_id": anchor["group_id"], "scratch_dir": "/srv/flowgate/work/tok"}

    text = ai_prompt.review_mention(token, anchor, "tok", locale=locale)

    assert "## Verdict guide" not in text and "- issues :" not in text and "case_remarks_open" not in text
    assert "You neither pass nor reject the scenario" in ai_prompt.section(text, "Review instructions")
    assert "verdict and findings may be left out" in ai_prompt.section(text, "Review submission")
    end = ai_prompt.section(text, "End of the review")
    assert "case_reviews_missing" in end and "case_review_confirm" in end and "- hold" in end
    # any other document keeps its reviewer's verdict
    report = ai_prompt.target_of(f"{anchor['group_id']}.0009-TR")
    other = ai_prompt.review_mention(token, report, "tok", locale=locale)
    assert "- issues :" in ai_prompt.section(other, "Verdict guide") and "## End of the review" not in other


def test_the_ais_are_told_the_scenario_api(scenario, anchor):
    _cases(scenario)
    api, sid = "https://fg.test/flowgate/api/v1", scenario["scenario_id"]

    run = direct_mention.build_direct_run_mention(doc=anchor, api_base_url=api, raw_token="tok", locale="ko",
                                                  self_check_case_ids=["TC-001"])
    assert f"{api}/test-scenarios/{sid}/cases" in run and "TC-001" in run and "scenario_is_api_only" in run
    empty = direct_mention.build_direct_run_mention(doc=anchor, api_base_url=api, raw_token="tok", locale="en",
                                                    self_check_case_ids=[test_cycle.NO_CASES])
    assert "The scenario has no case" in empty and "These cases are not done" not in empty
    assert "required" not in run.split("## Records")[1] and "\"required\"" not in run + empty
    rework = direct_mention.scenario_rework_mention(anchor, api, "tok", "TC-001 wrong", "en")
    assert "TC-001 wrong" in rework and "Submit no document edit" in rework
    review = direct_mention.case_review_body(api, anchor["doc_id"])
    assert f"{api}/test-scenarios/{sid}/reviews" in review and f"{api}/test-cases/<case_id>/remarks" in review
    assert "case_remarks_open" not in review and "verdict fail too" in review      # a wrong case is judged as well
    assert "\"note\"" not in review and "why it fails" in review
    # the missing cases first, a valid verdict kept, every other case that ran judged, the end last
    steps = [review.index(step) for step in (f"{api}/test-scenarios/{sid}/cases", "already has a valid verdict",
                                             "Judge every other case", "Tell the end of the review")]
    assert steps == sorted(steps)
    # a pass kept on a changed source and the anchor's one-line body are no reason to send the scenario back
    assert "A pass stands when the source changed after its run" in review and "submit issues, and for no other reason" in review
    assert "never report what it lacks" in review
    # cases are registered before the last review only, and the last chance is told
    more, chance, last = (direct_mention.case_review_body(api, anchor["doc_id"], {"last": ends, "next_last": near})
                          for ends, near in ((False, False), (False, True), (True, False)))
    assert more == review and "the last review in which cases can be registered" in chance
    assert f"{api}/test-scenarios/{sid}/cases" not in last and "case_registration_closed" in last
    assert f"{api}/test-case-remarks/<remark_id>" in rework and "change_note" in rework
    # the review registers a case the scenario lacks; no AI is told to remove a case
    assert f"{api}/test-scenarios/{sid}/cases" in review and f"{api}/test-cases/<case_id>/remove" not in review
    assert f"{api}/test-cases/<case_id>/remove" not in run
    # ai and human cases are both the execution AI's to check; only an external case waits for a person
    assert "manual 케이스(ai · human): 실행을 연 뒤 직접 확인" in run and "external 케이스는 사람이 기록한다" in run
    assert "human·external" not in run
    assert "A manual case (ai or human)" in empty and "A person records external cases" in empty
    for locale in ("ko", "en"):
        rework = direct_mention.scenario_rework_mention(anchor, api, "tok", "TC-001 wrong", locale)
        assert f"{api}/test-cases/<case_id>/remarks" in rework and "skip_reason" in rework
        assert f"{api}/test-cases/<case_id>/remove" not in rework
        assert f"{api}/test-cases/<case_id>/reviews" not in rework
        for told, reason in (("## Rejection", "TC-001 wrong"),
                             (ai_run_ports.CASES_LEFT_HEADING, f"{ai_run_ports.CASES_LEFT_HEADING}\n- TC-001: run it")):
            text = direct_mention.scenario_rework_mention(anchor, api, "tok", reason, locale)
            assert told in text and text.index(told) < text.index("open-cases")
    assert "leave that case unchanged and that remark unresolved" in rework
