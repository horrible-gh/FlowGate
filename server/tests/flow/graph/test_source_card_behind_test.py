"""A test card that has all its results and waits for its approval only counts as done for a card of source changes: its
results are of the source before the pull. The card after the pull still waits for the approval."""
import pytest

from flowgate.flow.graph.ports import card_settings_ports
from testkit.fakes.judged_card import (
    broken_case, card_of, case_added_after_the_verdicts, case_changed_after_its_verdict, every_case_judged, no_case,
    one_case_failed, one_case_left)
from testkit.seed import (
    delivery_gate, flow_graph_release as states, flow_graph_rewind as rewinds, flow_graph_work, judged_review,
    source_cards)


@pytest.mark.parametrize("cases, results_in", [
    (every_case_judged, True), (one_case_left, True), (case_added_after_the_verdicts, False),
    (case_changed_after_its_verdict, False), (one_case_failed, False), (broken_case, False), (no_case, False)])
def test_only_the_approval_is_left_when_every_case_ran_and_none_failed(client, flow, admin_user, cases, results_in):
    card = card_of(flow, admin_user)
    cases(card)

    assert card_settings_ports.test_results_in(flow["group_id"], card.run["node_key"]) is results_in


@pytest.fixture
def pulled(client, project, flow, admin_user, git_remote):
    """``pulled(cases)``: the test card with these cases, then a pull; the card and the order of the line."""
    def go(cases):
        remote = git_remote("main")
        rewinds.connected(project, flow, remote)
        card = card_of(flow, admin_user)
        cases(card)
        delivery_gate.remote_commit(remote, "main", "one.txt", "one\n")
        answer = client.post(f"/api/v1/groups/{flow['group_id']}/git/worktree/update-from-base")
        assert answer.json()["result"]["status"] == "updated"
        names = {card.run["node_key"]: "test", card.run["next_key"]: "next"}
        return card, [names.get(c["key"], c["kind"]) for c in source_cards.line(flow)][1:]

    return go


def test_a_pull_goes_behind_the_test_and_the_next_card_opens_at_its_approval(pulled, flow, admin_user):
    card, order = pulled(every_case_judged)

    assert order == ["test", "base_pull", "next"] and card.states == ("open", "pending")

    flow_graph_work.Work(flow, admin_user, {}, card.run["run_id"]).start()
    assert card.states == ("open", "pending")

    states.held(card.run["run_id"], "running")              # as while the review AI works
    card.in_review()
    judged_review.loop_closed("retry_exhausted")
    card.run_ends()
    assert card.states == ("done", "open")


@pytest.mark.parametrize("cases", [case_added_after_the_verdicts, case_changed_after_its_verdict, one_case_failed,
                                   broken_case, no_case])
def test_a_pull_goes_in_front_of_a_test_with_work_left(pulled, cases):
    card, order = pulled(cases)

    assert order == ["base_pull", "test", "next"] and card.states == ("open", "pending")
