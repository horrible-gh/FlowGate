"""The end of a test card's review while a case is left to run, or there is none: the card goes back to the execution AI, or
stops in the last round."""
import pytest

from flowgate.ai.prompt import invoke_mention
from flowgate.delivery.verify.repository import scenario_store
from flowgate.flow.card.scenario import service
from flowgate.flow.card.settings import repository
from flowgate.flow.card.settings.review import exhaustion
from flowgate.flow.card.settings.wait import question_loop
from testkit.fakes.judged_card import a_fail_without_a_run, assert_completed, no_case

SENT = [{"verdict": "pass", "findings": []}, {}, {"verdict": "issues", "findings": [{"locus": "TC-002", "note": "wrong"}]}]
SENT_IDS = ["pass", "no value", "issues"]
FIRST, LAST = 3, 1                       # the review count: the review at work is the first of three, or the only one
ANY_VERDICT = pytest.mark.parametrize("sent", SENT, ids=SENT_IDS)


def rework_request(card):
    """What the execution AI is asked when the review sent the card back."""
    return invoke_mention.issue_rework_request(
        doc_id=card.doc_id, issued_to=card.user["user_id"], api_base_url="https://fg.test/flowgate/api/v1",
        locale="ko")["mention"]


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
