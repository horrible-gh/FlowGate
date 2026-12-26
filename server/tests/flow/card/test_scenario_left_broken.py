"""A test card whose review ended with broken cases left: approved unpassed when a card comes after it, whatever it is
set to, and stopped for a person when none does, however the review ended. A stopped card is approved by the server
once every case passed. Without a broken case the review ends as before."""
import pytest

from flowgate.flow.card.scenario import service
from flowgate.flow.card.settings import repository
from flowgate.flow.card.settings.review import exhaustion
from flowgate.flow.graph.run import discard
from testkit.fakes.flow_card import card_flow, card_project, chat_runs, chat_session  # noqa: F401 -- fixtures
from testkit.fakes.judged_card import (
    a_fail_without_a_run, assert_approved, assert_stopped, assert_went_on, before_the_evidence, broken_case, card_of,
    every_case_judged, one_case_failed)
from testkit.fakes.reviewer import Reviewer
from testkit.seed import judged_review


@pytest.fixture
def chat_client(chat_session, api_client):  # noqa: F811
    """The live AI of an execute chat of the Flow; asked for before a card, whose run would make a chat opened later
    read-only."""
    return api_client(token=chat_session("execute", chat_command_capability=True)["raw"])


def failed_and_left(card):
    """One case failed and another one was never run: a spent review count ends on such a card."""
    failed, _never_run = card.register("TC-001", "TC-002")
    card.done(failed)
    card.judge(failed, "fail")


def one_case_skipped_and_failed(card):
    """Nothing is left to run: one case passed, the other was skipped and the skip was judged a fail."""
    passed, skipped = card.register("TC-001", "TC-002")
    card.done(passed)
    card.judge(passed)
    card.done(skipped, state="skipped", skip_reason="no such page")
    card.judge(skipped, "fail")


def never_run(card):
    passed, _never_run = card.register("TC-001", "TC-002")
    card.done(passed)
    card.judge(passed)


# ── the three ways a review ends ──
#
# Which cases an end can meet is the server's own: a review told to be over with a case left to run is no end while the
# count lasts (the work goes back) and spends the count in its last round; with nothing left to run it ends on its
# cases in every round, so a spent count always has a case left to run. A silent end is one only when every case is
# judged. ``ENDS_BROKEN`` and the tests of the other pairs below hold each side of that.

DECIDED_BY_CASES = ("review_passed", "review_verdict_hold")


@pytest.fixture
def told(monkeypatch, api_client):
    """``told(card, rounds)``: the review AI tells the end of the first review of ``rounds``, and the card hears it."""
    def end(card, rounds):
        card.in_review(rounds=rounds)
        loop = Reviewer(monkeypatch, api_client, card.user, card.doc_id).ends(verdict="pass", findings=[])
        card.run_ends()
        return loop["stop_reason"]
    return end


def in_time(card, told):
    assert told(card, 3) in DECIDED_BY_CASES


def in_the_last_round(card, told):
    """The last review the count allows, nothing left to run: it ends on its cases, the count is not what ends it."""
    assert told(card, 1) in DECIDED_BY_CASES


def count_spent(card, told):
    assert told(card, 1) == exhaustion.EXHAUSTED


def silently(card, _told):
    card.in_review()
    judged_review.loop_closed("retry_exhausted")
    card.run_ends()


ENDS_BROKEN = [
    (in_time, one_case_failed), (in_time, one_case_skipped_and_failed), (in_the_last_round, one_case_failed),
    (count_spent, failed_and_left), (count_spent, broken_case), (count_spent, a_fail_without_a_run),
    (silently, one_case_failed), (silently, a_fail_without_a_run)]
WITH_BROKEN = pytest.mark.parametrize("end, cases", ENDS_BROKEN,
                                      ids=[f"{end.__name__}-{cases.__name__}" for end, cases in ENDS_BROKEN])
FOLLOWED = pytest.mark.parametrize("followed", [True, False], ids=["a card after it", "the last card"])


def set_to(card, value):
    repository.put(card.flow["group_id"], card.run["node_key"], "after_review_exhausted", value, card.user["user_id"])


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


@WITH_BROKEN
def test_the_last_card_stops_for_a_person_although_it_is_set_to_go_on(card_flow, admin_user, told, end,  # noqa: F811
                                                                     cases):
    card = card_of(card_flow, admin_user, followed=False)
    set_to(card, "continue")
    cases(card)

    end(card, told)

    assert_stopped(card, 1)


@WITH_BROKEN
def test_a_card_with_a_card_after_it_goes_on_unpassed_although_it_is_set_to_stop(card_flow, admin_user,  # noqa: F811
                                                                                told, end, cases):
    card = card_of(card_flow, admin_user)
    set_to(card, "stop")
    cases(card)

    end(card, told)

    assert_went_on(card, 1)


def test_a_discarded_card_is_no_card_after_it(card_flow, admin_user, told):  # noqa: F811
    card = card_of(card_flow, admin_user)
    repository.put(card_flow["group_id"], card.run["next_key"], discard.FIELD, True, admin_user["user_id"])
    one_case_failed(card)

    in_time(card, told)

    assert_stopped(card, 1)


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


# ── a stopped card whose cases all passed since ──

@pytest.fixture
def stopped(card_flow, admin_user, told):  # noqa: F811
    """``stopped(end, cases)``: the last card of the line, stopped on its broken cases, no AI at work on it."""
    def make(end=in_time, cases=one_case_failed):
        card = card_of(card_flow, admin_user, followed=False)
        cases(card)
        end(card, told)
        judged_review.execution_ended(card.review)
        return card
    return make


def passes(client, card, *labels):
    """The verdict pass on the last run of each case, sent as the scenario window and a chat send it."""
    answer = client.post(f"/api/v1/test-scenarios/{card.scenario['scenario_id']}/reviews", json={"results": [
        {"case_id": case["case_id"], "exec_id": card.runs[case["case_id"]]["exec_id"], "verdict": "pass"}
        for case in card.cases if case["case_label"] in labels]})
    assert answer.status_code == 200, answer.text


def self_check_approved(chat, person, card, case):
    """The chat asked to judge ``case`` itself and the person who called it approved."""
    asked = chat.post("/api/v1/case-self-checks", json={
        "scenario_id": card.scenario["scenario_id"], "case_ids": [case["case_id"]], "wait_seconds": 0})
    assert asked.status_code == 200, asked.text
    decided = person.post(f"/api/v1/case-self-checks/{asked.json()['request']['request_id']}/decision",
                          json={"decision": "approve"})
    assert decided.status_code == 200, decided.text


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


def two_failed(card):
    for case in card.register("TC-001", "TC-002"):
        card.done(case)
        card.judge(case, "fail")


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


# ── what the next card's AI is told ──

def notice_of(card, locale="ko"):
    return exhaustion.upstream_notice({"run_id": card.run["run_id"], "node_key": card.run["next_key"],
                                       "locale": locale})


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
