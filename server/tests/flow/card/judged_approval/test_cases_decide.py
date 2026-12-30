"""A test card whose review AI ended without its verdict: with every case judged the server approves it as a pass would
have, and a case left to judge, a broken case or no case at all leaves the card as it was. A failed case is a broken one
(``test_scenario_left_broken``)."""
import pytest

from flowgate.ai.invoke.engine import review_loop_checkpoint as checkpoint
from flowgate.flow.card.settings.review import exhaustion
from testkit.fakes.judged_card import (
    NOT_JUDGED, a_fail_without_a_run, assert_approved, assert_not_approved, assert_went_on, every_case_judged, one_case_failed)
from testkit.seed import judged_review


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


def test_passes_given_on_another_source_are_approved(card, scenario_sources):
    sources = scenario_sources()
    for case in card.register("TC-001", "TC-002"):
        card.done(case)
        card.judge(case)
    card.in_review()
    sources.fingerprints.update(group="f2", attempt="f2")
    judged_review.loop_closed("retry_exhausted")

    card.run_ends()

    assert_approved(card)


def test_a_fail_given_on_another_source_is_not_approved(card, scenario_sources):
    sources = scenario_sources()
    one_case_failed(card)
    card.in_review()
    sources.fingerprints.update(group="f2", attempt="f2")
    judged_review.loop_closed("retry_exhausted")

    card.run_ends()

    assert_not_approved(card)
