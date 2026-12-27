"""Explicit card retry (``run.recovery.service.retry``, shared by the chat and card controllers): the request is
checked first, then the caller's expected context and the new attempt's input basis; a refused retry leaves the run,
its cards and its events as they were."""
import pytest

from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.run.execution import workspace
from flowgate.flow.graph.run.recovery import basis, service as recovery
from testkit.seed import flow_graph, flow_graph_release as states
from testkit.seed.graph_test_cards import git_slot, graph_cards  # noqa: F401  (graph_cards: fixture)


@pytest.fixture
def line(flow, admin_user, held_ai):
    return flow_graph.working_line(flow, admin_user, 2)


@pytest.fixture
def run(flow, admin_user, line):
    return flow_graph.start(flow, admin_user)


def retry(flow, user, node_key, body):
    return recovery.retry(flow, user["user_id"], node_key, body, lambda: None)


def snapshot(run):
    return flow_graph.run_row(run["run_id"])["status"], flow_graph.node_states(run["run_id"]), len(
        flow_graph.run_events(run["run_id"]))


@pytest.mark.parametrize("body", [
    ["retry"],
    {"request_id": "r1", "expected_context": {}, "force": True},
    {"request_id": "", "expected_context": {}},
    {"request_id": "has space", "expected_context": {}},
    {"request_id": "r1"},
])
def test_retry_with_an_invalid_request_is_refused(flow, run, admin_user, line, body):
    before = snapshot(run)

    with pytest.raises(GraphApiError) as refused:
        retry(flow, admin_user, line["keys"]["a"], body)

    assert (refused.value.status, refused.value.code) == (422, "invalid_request")
    assert snapshot(run) == before


def test_retry_on_a_context_that_changed_since_it_was_read_is_refused(flow, run, admin_user, line):
    card = line["keys"]["a"]
    stale = {**basis.view(flow, card)["context"], "run_status": "paused"}
    before = snapshot(run)

    with pytest.raises(GraphApiError) as refused:
        retry(flow, admin_user, card, {"request_id": "r1", "expected_context": stale})

    assert (refused.value.status, refused.value.code) == (409, "recovery_context_changed")
    assert refused.value.params["current"]["context"]["run_status"] == "running"
    assert snapshot(run) == before


def test_retry_without_an_input_basis_for_the_new_attempt_is_refused(flow, run, admin_user, line):
    card = line["keys"]["a"]
    current = basis.view(flow, card)
    before = snapshot(run)

    with pytest.raises(GraphApiError) as refused:
        retry(flow, admin_user, card, {"request_id": "r1", "expected_context": current["context"]})

    assert (refused.value.status, refused.value.code) == (409, "recovery_basis_unavailable")
    assert refused.value.params["reason"] == current["new_attempt"]["reason"]
    assert snapshot(run) == before


def test_a_retried_work_card_starts_from_the_latest_flow_branch_commit(graph_cards, git_remote):
    slot = git_slot(graph_cards, git_remote)
    base = slot.work("rev-parse", "HEAD")
    slot.work("commit", "--allow-empty", "-m", "Work result")
    result = slot.work("rev-parse", "HEAD")
    graph_cards.attempt("work", status="ended", integration="integrated", input_commit=base, result_commit=result)
    card = graph_cards.keys["next"]
    old = states.started(graph_cards.run_id, card, "open")
    graph_cards.attempt("next", input_commit=result, attempt_id=old)
    slot.work("commit", "--allow-empty", "-m", "Chat fix")
    head = slot.work("rev-parse", "HEAD")

    current = basis.view(graph_cards.flow, card)
    assert (current["existing_attempt"]["commit"], current["new_attempt"]["commit"]) == (result, head)
    answer = retry(graph_cards.flow, graph_cards.user, card, {"request_id": "r1", "expected_context": current["context"]})

    assert states.attempt(old) == ("invalidated", "explicit_retry")
    assert answer["new_attempt_id"] != old and answer["selected_basis"]["commit"] == head
    workspace.prepare_attempt(answer["new_attempt_id"], project_id=graph_cards.project_id,
                              group_id=graph_cards.flow_id)
    assert workspace.attempt(answer["new_attempt_id"])["input_commit"] == head
