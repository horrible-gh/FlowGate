"""A test card left with broken cases: the ways its review ends and the card stopped on them."""
import pytest

from flowgate.flow.card.settings import repository
from flowgate.flow.card.settings.review import exhaustion
from testkit.fakes.flow_card import card_flow, chat_session  # noqa: F401 -- fixtures
from testkit.fakes.judged_card import a_fail_without_a_run, broken_case, card_of, one_case_failed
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


def two_failed(card):
    for case in card.register("TC-001", "TC-002"):
        card.done(case)
        card.judge(case, "fail")


# ── what the next card's AI is told ──

def notice_of(card, locale="ko"):
    return exhaustion.upstream_notice({"run_id": card.run["run_id"], "node_key": card.run["next_key"],
                                       "locale": locale})
