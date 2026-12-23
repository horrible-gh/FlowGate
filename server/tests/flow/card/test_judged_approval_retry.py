"""The server's approval of a test card with every case judged, when it does not go through at once: a refused approval
is tried again on the cases and the source as they are then, a decision that no longer holds is withdrawn, and the card
tells the server's approval from the completion itself, wherever the server stopped after it."""
from types import SimpleNamespace

import pytest

from flowgate.flow.card.scenario import service
from flowgate.flow.card.settings.review import judged
from flowgate.flow.card.settings.runtime import auto_approval, run_steps
from testkit.fakes import card_cycle
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import scenario_sources  # noqa: F401 -- fixture
from testkit.fakes.judged_card import assert_approved, assert_in_review, card_of, every_case_judged
from testkit.seed import judged_review


@pytest.fixture
def card(card_flow, admin_user):  # noqa: F811
    return card_of(card_flow, admin_user)


# ── an approval that failed is tried again on the cases as they are then ──

@pytest.fixture
def refused_once(card, scenario_sources, monkeypatch):  # noqa: F811
    """The decision is made and its first approval refused. ``refused_once(author)`` returns the measured sources."""
    def start(author):
        sources = scenario_sources()
        cases = every_case_judged(card)
        card.in_review(author=author)
        judged_review.loop_closed("retry_exhausted")
        with card_cycle.refused_approvals(monkeypatch):
            card.run_ends()
        assert_in_review(card)
        assert (len(card.records(judged.DECIDED)), card.verdict) == (1, "auto_approved")
        return SimpleNamespace(sources=sources, cases=cases)

    return start


def source_changed(card, start):
    start.sources.fingerprints.update(group="f2", attempt="f2")


def case_broken(card, start):
    card.done(start.cases.second, state="broken", broken_reason="the page did not open")


def case_edited(card, start):
    service.update_case(start.cases.second, {"expected": "two rows", "expected_definition_version": 1}, by="chat")


@pytest.mark.parametrize("author", ["ai", "person"])
def test_a_retry_on_the_same_source_approves(card, refused_once, author):
    refused_once(author)

    card.run_ends()

    assert_approved(card)


@pytest.mark.parametrize("author", ["ai", "person"])
@pytest.mark.parametrize("change", [source_changed, case_broken, case_edited])
def test_a_retry_after_a_change_withdraws_the_decision(card, refused_once, change, author):
    start = refused_once(author)
    change(card, start)

    card.run_ends()
    card.run_ends()

    assert_in_review(card)
    assert (len(card.records(judged.DECIDED)), len(card.records(judged.WITHDRAWN))) == (1, 1)
    assert card.verdict == "not_passed:retry_exhausted"
    assert auto_approval.approval_wait_reason(card.flow["group_id"], card.node_run) == \
        "review_not_passed:retry_exhausted"


def test_a_withdrawn_decision_approves_nothing_later_and_a_command_asks_the_review_again(card, refused_once):
    start = refused_once("ai")
    source_changed(card, start)
    card.run_ends()
    start.sources.fingerprints.update(group="f1", attempt="f1")       # the source is back: the decision is not

    card.run_ends()
    judged_review.execution_ended(card.review)

    assert_in_review(card)
    assert card.review_due_by_command()


# ── the server stops right after the completion is committed ──

@pytest.mark.parametrize("applied", [True, False], ids=["card done", "completion not applied yet"])
def test_the_reason_stays_on_the_card_when_the_server_stops_after_the_completion(card, monkeypatch, applied):
    every_case_judged(card)
    card.in_review()
    judged_review.loop_closed("retry_exhausted")

    with card_cycle.server_stops_at_the_completion(monkeypatch, applied=applied):
        card.run_ends()
    assert card.states[0] == ("done" if applied else "review")
    if not applied:
        run_steps.reconcile_results(card.flow["group_id"])            # as the next run read does

    assert_approved(card)
