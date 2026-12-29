"""A test card whose review AI ended without its verdict: the server decides by the cases whoever wrote the scenario, and
calls the review AI again only for what is left."""
import pytest

from flowgate.ai.invoke.engine import review_loop_checkpoint as checkpoint
from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as loops
from flowgate.flow.graph.run.execution import service as execution
from testkit.fakes.judged_card import NOT_JUDGED, assert_approved, assert_not_approved, every_case_judged
from testkit.seed import judged_review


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
