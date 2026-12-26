"""How a review ends on a test card without a broken case, or with a case still left to run or to judge."""
import pytest

from flowgate.flow.card.settings.review import exhaustion
from testkit.fakes.flow_card import card_flow, card_project, chat_runs, chat_session  # noqa: F401 -- fixtures
from testkit.fakes.judged_card import a_fail_without_a_run, broken_case, card_of, every_case_judged
from testkit.fakes.scenario_left_broken import (
    failed_and_left, never_run, in_time, in_the_last_round, count_spent, silently, FOLLOWED, set_to)
from testkit.fakes.scenario_left_broken import told  # noqa: F401 -- fixtures


@pytest.mark.parametrize("end, kind", [
    (in_time, "review_pass"), (in_the_last_round, "review_pass"), (silently, "all_judged")],
    ids=["in time", "in the last round", "silently"])
@FOLLOWED
def test_a_card_with_no_broken_case_is_approved_as_before(card_flow, admin_user, told, end, kind, followed):  # noqa: F811
    card = card_of(card_flow, admin_user, followed=followed)
    every_case_judged(card)

    end(card, told)

    assert card.doc["doc_review_status"] == "approved" and card.approval_kind == kind
    assert card.shown["review_exhaustion_approval"] is None and card.shown["left_broken"] is None


@pytest.mark.parametrize("setting, followed, approved", [
    ("stop", True, False), ("continue", True, True), ("stop", False, False), ("continue", False, False)],
    ids=["stop", "continue", "stop on the last card", "continue on the last card"])
def test_cases_never_run_alone_follow_the_setting_of_a_spent_count(card_flow, admin_user, told, setting,  # noqa: F811
                                                                   followed, approved):
    """No broken case: the spent count is what the card is set to, and the last card of the line stops either way."""
    card = card_of(card_flow, admin_user, followed=followed)
    set_to(card, setting)
    never_run(card)

    count_spent(card, told)

    assert (card.doc["doc_review_status"] == "approved") is approved
    assert card.shown["left_broken"] is None
    assert card.verdict == ("auto_approved" if approved else "not_passed:" + exhaustion.EXHAUSTED)


@pytest.mark.parametrize("cases", [never_run, broken_case, failed_and_left, a_fail_without_a_run])
def test_a_case_left_to_run_goes_back_to_the_execution_ai_until_the_count_is_spent(
        card_flow, admin_user, told, cases):  # noqa: F811
    card = card_of(card_flow, admin_user)
    cases(card)

    assert told(card, 3) is None                                   # no end: its rework is at work
    assert card.doc["doc_review_status"] == "rejected" and card.verdict is None
    assert card.records(exhaustion.DECIDED) == []


@pytest.mark.parametrize("cases", [never_run, broken_case, failed_and_left])
@FOLLOWED
def test_a_silent_end_with_a_case_left_to_judge_waits_for_a_person_as_before(card_flow, admin_user, told,  # noqa: F811
                                                                             followed, cases):
    card = card_of(card_flow, admin_user, followed=followed)
    cases(card)

    silently(card, told)

    assert card.doc["doc_review_status"] == "pending_review" and card.verdict == "not_passed:retry_exhausted"
    assert card.records(exhaustion.DECIDED) == [] and card.completion is None
