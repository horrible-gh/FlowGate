"""The end of a test card's review: the review AI only tells that it is over, and the server decides by the cases,
whatever verdict is sent. With broken cases left see ``test_scenario_left_broken``. A work card's review is decided by its reviewer as before."""
import pytest

from flowgate.ai.prompt import invoke_mention
from flowgate.delivery.verify.repository import scenario_store
from flowgate.flow.card.scenario import service
from flowgate.flow.card.settings import repository
from flowgate.flow.card.settings.review import exhaustion
from flowgate.flow.card.settings.wait import question_loop
from flowgate.flow.workflow.pipeline import rejection_history
from flowgate.workspace.document.repository import documents
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import scenario_sources  # noqa: F401 -- fixture
from testkit.fakes.judged_card import (
    a_fail_without_a_run, assert_stopped, card_of, every_case_judged, no_case, one_case_left)
from testkit.fakes.reviewer import Reviewer, code
from testkit.seed import documents as document_seed
from testkit.seed import judged_review
from testkit.seed import scenario_migration as legacy

SENT = [{"verdict": "pass", "findings": []}, {}, {"verdict": "issues", "findings": [{"locus": "TC-002", "note": "wrong"}]}]
SENT_IDS = ["pass", "no value", "issues"]
FIRST, LAST = 3, 1                       # the review count: the review at work is the first of three, or the only one
ROUNDS = pytest.mark.parametrize("rounds", [FIRST, LAST], ids=["first round", "last round"])
ANY_VERDICT = pytest.mark.parametrize("sent", SENT, ids=SENT_IDS)


@pytest.fixture
def card(card_flow, admin_user):  # noqa: F811
    return card_of(card_flow, admin_user)


@pytest.fixture
def reviewing(monkeypatch, api_client):
    """``reviewing(card, rounds)``: the review AI of the card at work in the first review of ``rounds``."""
    def start(card, rounds):
        card.in_review(rounds=rounds)
        return Reviewer(monkeypatch, api_client, card.user, card.doc_id)
    return start


def rework_request(card):
    """What the execution AI is asked when the review sent the card back."""
    return invoke_mention.issue_rework_request(
        doc_id=card.doc_id, issued_to=card.user["user_id"], api_base_url="https://fg.test/flowgate/api/v1",
        locale="ko")["mention"]


def assert_completed(card):
    assert card.doc["doc_review_status"] == "approved" and card.states[0] == "done"
    scenario = scenario_store.get_scenario(card.scenario["scenario_id"])
    assert scenario_store.get_approval(scenario["approved_snapshot_id"])["approval_kind"] == "review_pass"
    assert card.completion["cause"] == "ai_review_passed"


# ── every case digested ──

@ROUNDS
@ANY_VERDICT
def test_a_card_with_every_case_digested_is_done_and_the_next_card_opens(card, reviewing, rounds, sent):
    every_case_judged(card)
    reviewer = reviewing(card, rounds)

    loop = reviewer.ends(**sent)

    assert (loop["current_stage"], loop["stop_reason"]) == ("stopped", "review_passed")
    assert [row["verdict"] for row in reviewer.reviews] == ["pass"]
    card.run_ends()
    assert_completed(card)
    assert card.states[1] == "open"


def test_two_failed_cases_of_sixteen_in_the_last_round_of_the_last_card_stop_it_for_a_person(
        card_flow, admin_user, reviewing):  # noqa: F811
    card = card_of(card_flow, admin_user, followed=False)
    for number, case in enumerate(card.register(*(f"TC-{number:03}" for number in range(1, 17)))):
        card.done(case)
        card.judge(case, "fail" if number in (3, 9) else "pass")
    reviewer = reviewing(card, LAST)

    loop = reviewer.ends(verdict="issues", findings=[{"locus": "TC-004", "note": "the total is off"}])
    card.run_ends()

    assert loop["stop_reason"] == "review_verdict_hold"
    review, = reviewer.reviews
    assert review["verdict"] == "hold" and [row["locus"] for row in review["findings"]] == ["TC-004", "TC-010"]
    assert_stopped(card, 2)


def test_a_pass_given_on_another_source_is_digested_and_a_fail_is_not(card, reviewing, scenario_sources):  # noqa: F811
    sources = scenario_sources()
    first, second = card.register("TC-001", "TC-002")
    for case, verdict in ((first, "pass"), (second, "fail")):
        card.done(case)
        card.judge(case, verdict)
    reviewer = reviewing(card, FIRST)
    sources.fingerprints.update(group="f2", attempt="f2")

    assert reviewer.ends(verdict="pass", findings=[])["current_stage"] == "rework"
    assert [finding["locus"] for finding in reviewer.reviews[0]["findings"]] == ["TC-002"]


# ── a case that ran has no verdict ──

@ROUNDS
def test_the_end_is_refused_while_a_case_that_ran_has_no_verdict(card, reviewing, rounds):
    first, remarked, skipped, _never_run = card.register("TC-001", "TC-002", "TC-003", "TC-004")
    card.done(first)
    card.judge(first)
    card.done(remarked)
    service.add_remark(card.scenario, remarked, {"text": "the expected list is wrong"}, author_kind="ai",
                       author_name="reviewer")
    card.done(skipped, state="skipped", skip_reason="no such page")
    reviewer = reviewing(card, rounds)

    for sent in SENT:
        refused = reviewer.told(**sent)

        assert (refused.status_code, code(refused)) == (409, "case_reviews_missing")
        assert [case["case_id"] for case in refused.json()["error"]["details"]["cases"]] == ["TC-002", "TC-003"]
        assert "TC-002, TC-003" in refused.json()["error_message"] and reviewer.reviews == []
        assert "case_reviews_missing" in reviewer.refused_submission
    assert card.doc["doc_review_status"] == "pending_review"


# ── a case is left to run, or there is none ──

def never_run(card):
    first, _second = card.register("TC-001", "TC-002")
    card.done(first)
    card.judge(first)


def every_kind_left(card):
    """A digested case and one of every kind that is left: never run, broken, and edited after a fail or a pass."""
    digested, _never_run, broken, failed, passed = card.register(*(f"TC-00{number}" for number in range(1, 6)))
    card.done(broken, state="broken", broken_reason="the page did not open")
    for case, verdict in ((digested, "fail"), (failed, "fail"), (passed, "pass")):
        card.done(case)
        card.judge(case, verdict)
    for case in (failed, passed):
        service.update_case(case, {"expected": "two rows", "expected_definition_version": 1}, by="chat")


@pytest.mark.parametrize("left, named", [
    (every_kind_left, ["TC-002", "TC-003", "TC-004", "TC-005"]), (no_case, ["scenario"])], ids=["cases", "no case"])
@ANY_VERDICT
def test_a_case_left_to_run_goes_back_to_the_execution_ai(card, reviewing, left, named, sent):
    left(card)
    reviewer = reviewing(card, FIRST)

    loop = reviewer.ends(**sent)

    assert (loop["current_stage"], loop["stop_reason"]) == ("rework", None)
    review, = reviewer.reviews
    assert review["verdict"] == "issues" and [finding["locus"] for finding in review["findings"]] == named
    assert card.doc["doc_review_status"] == "rejected"
    asked = rework_request(card)
    assert "남은 케이스를 실행하라" in asked and "반려" not in asked
    assert "## Cases left to run" in asked and "## Rejection" not in asked and named[0] in asked


@pytest.mark.parametrize("left, named", [(never_run, ["TC-002"]), (no_case, ["scenario"])], ids=["case", "no case"])
@ANY_VERDICT
def test_a_case_left_in_the_last_round_stops_the_card_by_default(card, reviewing, left, named, sent):
    left(card)
    reviewer = reviewing(card, LAST)

    loop = reviewer.ends(**sent)
    card.run_ends()

    assert (loop["current_stage"], loop["stop_reason"]) == ("stopped", exhaustion.EXHAUSTED)
    assert [finding["locus"] for finding in reviewer.reviews[0]["findings"]] == named
    assert card.doc["doc_review_status"] == "rejected" and card.records(exhaustion.DECIDED) == []


def test_a_spent_count_with_a_case_left_goes_on_when_the_card_is_set_to(card, reviewing):
    never_run(card)
    repository.put(card.flow["group_id"], card.run["node_key"], "after_review_exhausted", "continue", None)
    reviewer = reviewing(card, LAST)

    assert reviewer.ends(verdict="issues", findings=[])["stop_reason"] == exhaustion.EXHAUSTED
    card.run_ends()

    assert card.doc["doc_review_status"] == "approved" and len(card.records(exhaustion.DECIDED)) == 1


def test_the_cases_left_are_run_and_the_next_review_completes_the_card(card, reviewing):
    never_run(card)
    reviewer = reviewing(card, FIRST)
    assert reviewer.ends()["current_stage"] == "rework"
    left = scenario_store.list_cases(card.scenario["scenario_id"])[1]
    card.done(left)
    assert reviewer.hop_ended()["current_stage"] == "review"
    card.judge(left)

    assert reviewer.ends(verdict="issues", findings=[])["stop_reason"] == "review_passed"
    card.run_ends()
    assert_completed(card)


@pytest.mark.parametrize("left", [never_run, a_fail_without_a_run])
def test_the_cases_left_are_told_with_the_reviewers_question_and_the_round_counts(card, reviewing, left):
    left(card)
    reviewer = reviewing(card, FIRST)
    question = {"locus": "Q1", "note": "which list is meant?", "cause": "question"}

    assert reviewer.ends(verdict="issues", findings=[question])["current_stage"] == "rework"

    review, = reviewer.reviews
    assert [finding["locus"] for finding in review["findings"]] == ["TC-002", "Q1"]
    assert question_loop.question_only_verdict(review, [{"id": 1, "seq": 1}]) is None      # the cases are a reason too
    asked = rework_request(card)
    assert "남은 케이스를 실행하라" in asked and "반려" not in asked
    assert "- TC-002: not run yet: run it" in asked and "- Q1: which list is meant?" in asked


# ── a scenario its document still keeps ──

WRITTEN = """---
test_contract_version: 2
---

# Card scenario

## Test Specification

### TC-001: list page
- procedure: open the page
- expected: a list
- check: manual
- checker: ai
"""


@pytest.mark.parametrize("cell, answer", [
    ({"status": "PASS", "review_result": "pass"}, ("pass", None)), ({}, ("issues", None)),
    ({"status": "PASS"}, (None, "case_reviews_missing"))], ids=["digested", "left to run", "no verdict"])
def test_a_scenario_its_document_keeps_ends_the_same_whatever_is_sent(
        monkeypatch, api_client, card_flow, admin_user, cell, answer):  # noqa: F811
    run = judged_review.card_run(card_flow, admin_user)
    written = legacy.card_ts(card_flow, run, admin_user, [WRITTEN])
    legacy.record(written, 1, [legacy.cell("TC-001", **cell)])
    judged_review.loop_of(card_flow, written["doc_id"], rounds=FIRST)
    reviewer = Reviewer(monkeypatch, api_client, admin_user, written["doc_id"])

    for sent in SENT:
        told = reviewer.checked(**sent).json()

        assert (told.get("would_register", {}).get("verdict"), (told.get("error") or {}).get("code")) == answer, told
    assert scenario_store.get_scenario_by_anchor(written["doc_id"]) is None


# ── what stays as it was ──

def test_a_hold_is_left_to_a_person(card, reviewing):
    one_case_left(card)
    reviewer = reviewing(card, FIRST)

    reviewer.ends(verdict="hold", findings=[])

    assert [row["verdict"] for row in reviewer.reviews] == ["hold"]
    assert card.doc["doc_review_status"] == "pending_review"


def test_the_issues_of_a_work_card_still_reject_its_report(monkeypatch, api_client, card_flow, admin_user):  # noqa: F811
    report = document_seed.create_document(card_flow, admin_user, type_code="TR", title="Report")
    documents.update(report["doc_id"], {"doc_review_status": "pending_review"})
    judged_review.loop_of(card_flow, report["doc_id"], rounds=FIRST)
    reviewer = Reviewer(monkeypatch, api_client, admin_user, report["doc_id"])

    assert reviewer.told().status_code == 400                       # its verdict is the reviewer's to give
    loop = reviewer.ends(verdict="issues", findings=[{"locus": "line 3", "note": "no test"}])

    assert loop["current_stage"] == "rework" and reviewer.doc["doc_review_status"] == "rejected"
    review, = reviewer.reviews
    assert review["verdict"] == "issues" and [finding["note"] for finding in review["findings"]] == ["no test"]
    rejection, = rejection_history.parse_rejection_history(reviewer.doc["rejection_history"])
    assert rejection_history.rejection_reason(rejection) == "- line 3: no test"
    assert not rejection_history.returned_cases_left(rejection)
