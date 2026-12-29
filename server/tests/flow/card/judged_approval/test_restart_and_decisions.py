"""A test card whose review AI ended without its verdict: a server restart decides by the cases as well, and a verdict of
the reviewer, an open question or a person's stop leaves the card as it was."""
import pytest

from flowgate.flow.card.settings.review import judged
from flowgate.flow.graph.engine.run import service as run_service
from flowgate.flow.graph.run.execution import service as execution
from testkit.fakes.judged_card import assert_approved, assert_not_approved, every_case_judged, one_case_left
from testkit.seed import flow_graph, judged_review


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
