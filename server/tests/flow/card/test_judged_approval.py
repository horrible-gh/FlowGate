"""A test card whose review AI ended without its verdict: with every case judged the server approves it as a pass would
have and calls no review AI again, whoever wrote the scenario; a case left to judge, a broken case, no case at all, a
verdict of the reviewer, an open question or a person's stop leaves the card as it was. A failed case is a broken one
(``test_scenario_left_broken``)."""
import pytest

from flowgate.ai.invoke.engine import review_loop_checkpoint as checkpoint
from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as loops
from flowgate.flow.card.settings.review import exhaustion, judged
from flowgate.flow.graph.engine.run import service as run_service
from flowgate.flow.graph.run.execution import service as execution
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import scenario_sources  # noqa: F401 -- fixture
from testkit.fakes.judged_card import (
    NOT_JUDGED, a_fail_without_a_run, assert_approved, assert_not_approved, assert_went_on, card_of, every_case_judged,
    one_case_failed, one_case_left)
from testkit.seed import flow_graph, judged_review


@pytest.fixture
def card(card_flow, admin_user):  # noqa: F811
    return card_of(card_flow, admin_user)


@pytest.mark.parametrize("stop, detail", [
    ("retry_exhausted", "review hop produced no expected durable progress"),
    ("retry_exhausted", "remote final failure"), ("restart_orphaned", "worker lease orphaned by server restart"),
    ("total_timeout", "the loop's deadline passed")], ids=["no verdict", "connection lost", "restart", "deadline"])
def test_a_card_with_every_case_judged_is_approved_and_the_next_card_opens(card, stop, detail):
    every_case_judged(card)
    card.in_review()
    judged_review.loop_closed(stop, detail=detail)

    card.run_ends()

    assert_approved(card)
    assert card.shown["review_exhaustion_approval"] is None    # no warning on the card, no notice to the next one
    assert exhaustion.upstream_notice({"run_id": card.run["run_id"], "node_key": card.run["next_key"]}) is None


def test_the_same_end_told_twice_approves_once(card):
    every_case_judged(card)
    card.in_review()
    judged_review.loop_closed("retry_exhausted")

    card.run_ends()
    card.run_ends()

    assert_approved(card)


def test_a_fail_given_without_a_run_is_a_verdict_here(card):
    a_fail_without_a_run(card)
    card.in_review()
    run = judged_review.reviewer_ended(card.review)

    assert checkpoint.recheck_review_hop_before_retry(run)["stop_detail"] == checkpoint.EVERY_CASE_JUDGED_STOP_DETAIL
    card.run_ends()

    assert_went_on(card, 1)                         # judged, so no review AI is called again: the case is broken


@pytest.mark.parametrize("left", NOT_JUDGED)
def test_a_card_with_work_left_is_not_approved(card, left):
    left(card)
    card.in_review()
    judged_review.loop_closed("retry_exhausted")

    card.run_ends()

    assert_not_approved(card)
    assert card.verdict == "not_passed:retry_exhausted"


def test_passes_given_on_another_source_are_approved(card, scenario_sources):  # noqa: F811
    sources = scenario_sources()
    for case in card.register("TC-001", "TC-002"):
        card.done(case)
        card.judge(case)
    card.in_review()
    sources.fingerprints.update(group="f2", attempt="f2")
    judged_review.loop_closed("retry_exhausted")

    card.run_ends()

    assert_approved(card)


def test_a_fail_given_on_another_source_is_not_approved(card, scenario_sources):  # noqa: F811
    sources = scenario_sources()
    one_case_failed(card)
    card.in_review()
    sources.fingerprints.update(group="f2", attempt="f2")
    judged_review.loop_closed("retry_exhausted")

    card.run_ends()

    assert_not_approved(card)


# ── a person's scenario is judged by the same review AI ──

def test_a_persons_scenario_with_every_case_judged_is_approved_by_the_server(card):
    every_case_judged(card)
    card.in_review(author="person")
    run = judged_review.reviewer_ended(card.review)

    assert checkpoint.recheck_review_hop_before_retry(run)["stop_detail"] == checkpoint.EVERY_CASE_JUDGED_STOP_DETAIL
    card.run_ends()

    assert_approved(card)
    assert [kind for kind, _status in judged_review.executions(card.run)] == ["review"]


def test_a_restart_approves_a_persons_scenario_too(card):
    every_case_judged(card)
    card.in_review(author="person")
    judged_review.lease_lost(card.review)

    execution.recover_execution(card.review["exec_id"])

    assert_approved(card)


@pytest.mark.parametrize("left", NOT_JUDGED)
def test_a_persons_scenario_with_work_left_is_not_approved(card, left):
    left(card)
    card.in_review(author="person")
    judged_review.loop_closed("retry_exhausted")

    card.run_ends()

    assert_not_approved(card)


# ── the review AI is called again only for what is left ──

def test_no_review_ai_is_called_again_once_every_case_is_judged(card):
    every_case_judged(card)
    card.in_review()
    run = judged_review.reviewer_ended(card.review)

    loop = checkpoint.recheck_review_hop_before_retry(run)

    assert (loop["current_stage"], loop["stop_reason"]) == ("stopped", "retry_exhausted")
    assert loop["stop_detail"] == checkpoint.EVERY_CASE_JUDGED_STOP_DETAIL
    card.run_ends()
    assert_approved(card)
    assert [kind for kind, _status in judged_review.executions(card.run)] == ["review"]


@pytest.mark.parametrize("left", NOT_JUDGED)
def test_the_review_ai_is_called_again_while_a_case_is_left(card, left):
    left(card)
    card.in_review()
    run = judged_review.reviewer_ended(card.review)

    assert checkpoint.recheck_review_hop_before_retry(run) is None

    assert loops.get(card.review["run_id"])["current_stage"] == "review"
    assert_not_approved(card)


# ── the server restarted while the review AI worked ──

def test_a_restart_approves_the_card_whose_cases_are_all_judged(card):
    every_case_judged(card)
    card.in_review()
    judged_review.lease_lost(card.review)

    execution.recover_execution(card.review["exec_id"])

    assert_approved(card)
    assert judged_review.executions(card.run) == [("review", "lost")]


def test_a_restart_starts_the_card_again_while_a_case_is_left(card):
    one_case_left(card)
    card.in_review()
    judged_review.lease_lost(card.review)

    execution.recover_execution(card.review["exec_id"])

    assert_not_approved(card)
    assert judged_review.executions(card.run) == [("review", "lost")]


# ── what a person or the reviewer decided stands ──

@pytest.mark.parametrize("stop_code", judged.STOPPED_BY_USER)
def test_a_review_ai_a_person_ended_is_not_answered_with_an_approval(card, stop_code):
    every_case_judged(card)
    card.in_review()
    judged_review.run_ended_by_user(stop_code)
    judged_review.loop_closed("retry_exhausted")

    card.run_ends()

    assert_not_approved(card)


@pytest.mark.parametrize("end", ["run_end", "restart"])
def test_a_card_of_a_stopped_run_is_not_approved(card, end):
    every_case_judged(card)
    card.in_review()
    run_service.stop_run(card.flow, card.run["run_id"], None, card.user["user_id"])
    if end == "run_end":
        judged_review.loop_closed("retry_exhausted")
        card.run_ends()
    else:
        judged_review.lease_lost(card.review)
        execution.recover_execution(card.review["exec_id"])

    assert_not_approved(card)


@pytest.mark.parametrize("cases, verdict", [(one_case_left, "issues"), (every_case_judged, "hold")],
                         ids=["issues", "hold"])
def test_a_review_that_ended_stands(card, cases, verdict):
    cases(card)
    card.in_review()
    card.submitted(verdict)
    judged_review.loop_closed("retry_exhausted")

    card.run_ends()

    assert_not_approved(card)


def test_an_open_question_of_the_reviewer_is_answered_first(card):
    every_case_judged(card)
    card.in_review()
    flow_graph.ai_question(card.doc_id, card.user, card.review["run_id"])
    judged_review.loop_closed("retry_exhausted")

    card.run_ends()

    assert_not_approved(card)
    assert card.verdict is None
