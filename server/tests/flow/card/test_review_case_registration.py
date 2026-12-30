"""The cases a test card's review AI registers: before the last review of the card's review count only, the first end of
such a review answered once with the question whether a case is missing. The execution AI runs what was registered."""
import pytest

from flowgate.ai.invoke.engine import review
from flowgate.delivery.report.repository import review_count_exclusions
from flowgate.delivery.verify.repository import scenario_store
from flowgate.flow.card.scenario import service
from flowgate.flow.workflow.decision import decision_requests
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.judged_card import MANUAL, card_of, every_case_judged, one_case_left
from testkit.fakes.reviewer import ASKED, Reviewer, code
from testkit.seed import help as help_seed
from testkit.seed import judged_review, tokens

ASK = "진짜 더 없지? 빠진 케이스가 있으면 지금 모두 등록해라. 없으면 다시 끝을 알려라."
LAST_CHANCE = "케이스 등록은 이번이 마지막이다"
UNLIMITED = -1


@pytest.fixture
def card(card_flow, admin_user):  # noqa: F811
    return card_of(card_flow, admin_user)


@pytest.fixture
def reviewing(card, monkeypatch, api_client):
    """``reviewing(rounds)``: the review AI of the card at work in the first review of ``rounds``."""
    def start(rounds):
        card.in_review(rounds=rounds)
        return Reviewer(monkeypatch, api_client, card.user, card.doc_id)
    return start


def _register(client, card, label):
    return client.post(f"/api/v1/test-scenarios/{card.scenario['scenario_id']}/cases",
                       json={"cases": [{"case_label": label, "title": label, "retest_of": "none", **MANUAL}]})


def _labels(card):
    return [case["case_label"] for case in scenario_store.list_cases(card.scenario["scenario_id"])]


def _asked(answer):
    """``(asked, whether it says that this is the last chance)``."""
    if answer.status_code != 409 or code(answer) != ASKED:
        return False, False
    told = answer.json()["error_message"]
    assert ASK in told
    return True, LAST_CHANCE in told


def _next_round(card, reviewer):
    """The execution AI ran the cases left and the review AI judged them: the next review is at work."""
    for case in service.open_cases(card.scenario):
        card.done(scenario_store.get_case(case["case_id"]))
    assert reviewer.hop_ended()["current_stage"] == "review"
    for case in scenario_store.list_cases(card.scenario["scenario_id"]):
        if service.case_states(card.scenario, [case])[case["case_id"]]["review_result"] == "waiting":
            card.judge(case)


# ── every round of a review count ──

OPEN, CHANCE, CLOSED = "open", "last chance", "closed"


@pytest.mark.parametrize("rounds, expected", [
    (1, [CLOSED]), (2, [CHANCE, CLOSED]), (3, [OPEN, CHANCE, CLOSED]), (UNLIMITED, [OPEN, OPEN, OPEN, OPEN])])
def test_cases_are_registered_before_the_last_review_only(card, reviewing, rounds, expected):
    every_case_judged(card)
    reviewer = reviewing(rounds)
    for number, state in enumerate(expected, start=1):
        label = f"TC-{number:02}0"
        if state == CLOSED:
            refused = _register(reviewer.client, card, label)
            assert (refused.status_code, refused.json()["error"]) == (409, "case_registration_closed")
            assert label not in _labels(card)
            assert reviewer.told().status_code == 201                      # not asked: the end is taken at once
            assert reviewer.hop_ended()["stop_reason"] == "review_passed"
            continue
        assert _asked(reviewer.told()) == (True, state == CHANCE)
        added = _register(reviewer.client, card, label)
        assert added.status_code == 201, added.text
        stored = reviewer.told()                                           # asked once: the end is taken now
        assert stored.status_code == 201, stored.text
        assert reviewer.hop_ended()["current_stage"] == "rework"           # what it registered is run first
        assert [finding["locus"] for finding in reviewer.reviews[-1]["findings"]] == [label]
        _next_round(card, reviewer)


@pytest.mark.parametrize("stored", [True, False], ids=["a stored loop", "a loop about to be stored"])
@pytest.mark.parametrize("rounds, expected", [(1, CLOSED), (2, CHANCE), (3, OPEN), (UNLIMITED, OPEN)])
def test_the_review_request_tells_what_the_server_does(card, rounds, expected, stored):
    every_case_judged(card)
    run_id, start = judged_review.AI_RUN, None
    if stored:
        card.in_review(rounds=rounds)
    else:                                                        # the first request is written before the loop's row
        run_id, start = "aiv_starting", review.loop_start("aiv_starting", {"review_count": rounds,
                                                                           "review_baseline_id": 0})

    told = decision_requests.request_review(card.doc_id, card.user["user_id"], "https://fg.test/flowgate/api/v1",
                                            locale="en", ai_run_id=run_id, loop_start=start)["mention"]

    assert ("case_registration_closed" in told) == (expected == CLOSED)
    assert ("register all of them now" in told) == ("case_review_confirm" in told) == (expected != CLOSED)
    assert ("This is the last review in which cases can be registered" in told) == (expected == CHANCE)


def test_a_round_caused_by_questions_is_not_counted(card, reviewing):
    every_case_judged(card)
    reviewer = reviewing(2)
    assert _asked(reviewer.told()) == (True, True)
    assert _register(reviewer.client, card, "TC-010").status_code == 201
    assert reviewer.ends()["current_stage"] == "rework"
    review_count_exclusions.insert(review_id=reviewer.reviews[0]["id"], doc_ref=card.doc_id, wait_id="wait-1",
                                   basis=review_count_exclusions.BASES[0], question_item_ids=[1])
    _next_round(card, reviewer)

    assert _register(reviewer.client, card, "TC-020").status_code == 201     # the count's first review once more


# ── the question ──

def test_the_question_is_asked_once_in_a_round_whatever_happens_since(card, reviewing):
    every_case_judged(card)
    reviewer = reviewing(3)
    assert _asked(reviewer.told(verdict="pass", findings=[])) == (True, False)
    assert reviewer.refused_submission is None and reviewer.reviews == []    # a question, no failed submission

    reviewer.start()                                                         # the review AI started again
    assert _register(reviewer.client, card, "TC-010").status_code == 201
    scenario_store.bump_change_seq(card.scenario["scenario_id"])
    judged_review.reviewer_ended(card.review)                                # a retry of the same review
    reviewer.start()

    assert reviewer.told(verdict="pass", findings=[]).status_code == 201
    assert [row["verdict"] for row in reviewer.reviews] == ["issues"]


def test_a_missing_verdict_is_told_before_the_question(card, reviewing):
    one_case_left(card)
    reviewer = reviewing(2)

    assert code(reviewer.told()) == "case_reviews_missing"
    assert code(reviewer.told()) == "case_reviews_missing"
    card.judge(scenario_store.list_cases(card.scenario["scenario_id"])[1])
    assert _asked(reviewer.told()) == (True, True)
    assert reviewer.ends()["stop_reason"] == "review_passed"


# ── the limit is the review AI's alone ──

@pytest.fixture
def chat_client(card_flow, admin_user, api_client):  # noqa: F811
    """An execute chat mention copied before the card starts and takes it back to reading."""
    return api_client(token=help_seed.chat_token(card_flow, admin_user, mode="execute"))


def test_non_reviewer_writes_still_need_permission_in_the_last_review(chat_client, card, reviewing, api_client, admin_user):
    every_case_judged(card)
    reviewer = reviewing(1)
    worker = tokens.issue_worker_token(card.doc, admin_user, action_scope="test_run")["raw_token"]

    refused = _register(reviewer.client, card, "TC-010")
    assert (refused.status_code, refused.json()["error"]) == (409, "case_registration_closed")
    chat_refused = _register(chat_client, card, "TC-012")
    assert (chat_refused.status_code, chat_refused.json()["error"], chat_refused.json()["chat_mode"]) == (
        403, "chat_read_mode_forbidden", "read_only")
    for label, client in (("TC-011", api_client(token=worker)), ("TC-013", api_client(admin_user))):
        added = _register(client, card, label)
        assert added.status_code == 201, (label, added.text)
    assert _labels(card) == ["TC-001", "TC-002", "TC-011", "TC-013"]
