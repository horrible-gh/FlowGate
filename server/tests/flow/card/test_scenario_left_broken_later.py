"""A card stopped on broken cases and approved since, and what the next card is told of them."""
import pytest

from flowgate.flow.card.scenario import service
from testkit.fakes.flow_card import card_flow, card_project, chat_runs, chat_session  # noqa: F401 -- fixtures
from testkit.fakes.judged_card import (
    assert_approved, assert_stopped, assert_went_on, before_the_evidence, card_of, every_case_judged, one_case_failed)
from testkit.fakes.scenario_left_broken import (
    failed_and_left, in_time, count_spent, silently, passes, self_check_approved, two_failed, notice_of)
from testkit.fakes.scenario_left_broken import chat_client, told, stopped  # noqa: F401 -- fixtures


@pytest.mark.parametrize("by", ["person", "chat"])
def test_a_stopped_card_is_approved_once_every_case_passed(chat_client, stopped, api_client, admin_user, by):
    card, person = stopped(), api_client(admin_user)
    if by == "chat":                                               # it fixed the case, ran it again and was let judge it
        card.done(card.cases[1])
        self_check_approved(chat_client, person, card, card.cases[1])

    passes(chat_client if by == "chat" else person, card, "TC-002")

    assert card.doc["doc_review_status"] == "approved" and card.states[0] == "done"
    assert card.approval_kind == "all_judged" and card.shown["left_broken"] is None
    assert card.shown["review_exhaustion_approval"] is None


def test_a_stopped_card_sent_back_before_is_approved_too_and_a_skipped_case_counts(stopped, api_client, admin_user):
    card = stopped(count_spent, failed_and_left)
    card.done(card.cases[1], state="skipped", skip_reason="no such page")

    passes(api_client(admin_user), card, "TC-001")
    assert card.doc["doc_review_status"] == "rejected"             # the skipped case has no verdict yet

    passes(api_client(admin_user), card, "TC-002")
    assert card.doc["doc_review_status"] == "approved" and card.approval_kind == "all_judged"


def test_a_stopped_card_with_a_broken_case_left_is_not_approved(stopped, api_client, admin_user):
    card = stopped(cases=two_failed)

    passes(api_client(admin_user), card, "TC-001")

    assert_stopped(card, 1)


def test_a_stopped_card_with_a_case_never_run_is_not_approved(stopped, api_client, admin_user):
    card = stopped(count_spent, failed_and_left)

    passes(api_client(admin_user), card, "TC-001")

    assert_stopped(card, 0)


def test_a_verdict_while_an_ai_works_on_the_card_approves_nothing(card_flow, admin_user, told, api_client):  # noqa: F811
    card = card_of(card_flow, admin_user, followed=False)
    one_case_failed(card)
    in_time(card, told)                                            # its execution is still at work in the ledger

    passes(api_client(admin_user), card, "TC-002")

    assert card.doc["doc_review_status"] == "pending_review" and card.completion is None


def test_a_card_that_went_on_stays_as_it_was_approved(card_flow, admin_user, told, api_client):  # noqa: F811
    card = card_of(card_flow, admin_user)
    one_case_failed(card)
    in_time(card, told)

    service.record_reviews(card.scenario, [
        {"case_id": case["case_id"], "exec_id": card.runs[case["case_id"]]["exec_id"], "verdict": "pass"}
        for case in card.cases], reviewer_kind="human", reviewer_name="tester")

    assert_went_on(card, 1)


@pytest.mark.parametrize("locale, told_as", [
    ("ko", "불량 케이스 1개가 남은 채 승인됨(미검수 승인)"), ("en", "approved with 1 broken case(s) left"),
    ("ja", "不良ケース1件が残ったまま承認")])
def test_the_next_card_is_told_the_broken_cases_left(card_flow, admin_user, told, locale, told_as):  # noqa: F811
    card = card_of(card_flow, admin_user)
    cases = one_case_failed(card)
    in_time(card, told)

    notice = notice_of(card, locale)

    assert told_as in notice and "  - TC-002 TC-002" in notice and "TC-001" not in notice
    card.judge(cases.second)                                       # fixed since: nothing is left to tell
    assert notice_of(card, locale) is None


@pytest.mark.parametrize("end, cases", [(in_time, one_case_failed), (count_spent, failed_and_left)],
                         ids=["in time", "count spent"])
def test_the_next_card_is_told_from_its_first_prompt_on(monkeypatch, card_flow, admin_user, told, end,  # noqa: F811
                                                        cases):
    """The approval opens the next card and starts its AI before the evidence of the approval is stored."""
    card = card_of(card_flow, admin_user)
    cases(card)
    first = before_the_evidence(monkeypatch, lambda: (card.states[1], notice_of(card)))

    end(card, told)

    assert first == [("open", notice_of(card))] and "불량 케이스 1개" in first[0][1]


def test_a_card_with_no_broken_case_tells_the_next_card_nothing(card_flow, admin_user, told):  # noqa: F811
    card = card_of(card_flow, admin_user)
    every_case_judged(card)

    silently(card, told)

    assert_approved(card)
    assert notice_of(card) is None
