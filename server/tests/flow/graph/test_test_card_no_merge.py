"""Test approvals skip source merges; historic waiting attempts drain without losing their approval."""
from types import SimpleNamespace

import pytest

from flowgate.flow.graph.model.frontier import Decision, Transition
from flowgate.flow.graph.run.execution import workspace
from flowgate.flow.graph.run.result import merge as result_merge
from testkit.fakes.graph_test_cards import (  # noqa: F401 (fixtures)
    approval_jobs, finish_effects, forbid_result_commit, inflight_merge, session_boundary,
)
from testkit.seed import flow_graph
from testkit.seed.graph_test_cards import graph_cards  # noqa: F401 (fixture)


def ctx(graph):
    return SimpleNamespace(run_id=graph.run_id, flow_id=graph.flow_id, jobs=[], node_rows=graph.nodes)


def approved(graph, *aliases):
    return Decision(node_transitions=[
        Transition(graph.keys[key], "review", "done", "review_approved", f"doc_{key}", f"doc_{key}")
        for key in aliases])


def run_jobs(context):
    for job in context.jobs:
        job()


def status(attempt):
    return workspace.attempt(attempt)["integration_status"] or "none"


def assert_finished(graph, attempt, alias="ts", integration="none"):
    row = workspace.attempt(attempt)
    assert row["integration_status"] == integration
    assert row["status"] == "ended"
    assert flow_graph.node_states(graph.run_id)[graph.keys[alias]] == "done"


def test_a_test_cards_approval_is_done_at_once_with_no_merge(graph_cards, approval_jobs):
    attempt = graph_cards.attempt("ts")
    context = ctx(graph_cards)
    assert result_merge.needs_integration(workspace.attempt(attempt))
    assert result_merge.defer_done(context, approved(graph_cards, "ts")) is False
    assert status(attempt) == "none"
    run_jobs(context)
    assert approval_jobs.drained == []
    assert approval_jobs.cleaned == [attempt]


@pytest.mark.parametrize("key", ["work", "custom"])
def test_another_cards_approval_still_waits_for_its_merge(graph_cards, approval_jobs, key):
    attempt = graph_cards.attempt(key)
    context = ctx(graph_cards)
    assert result_merge.defer_done(context, approved(graph_cards, key)) is True
    assert status(attempt) == "pending"
    assert workspace.attempt(attempt)["integration_reason"] == "approved"
    run_jobs(context)
    assert approval_jobs.drained == [graph_cards.flow_id]
    assert approval_jobs.cleaned == []


def test_only_the_work_card_of_a_shared_approval_waits_for_a_merge(graph_cards, approval_jobs):
    ts = graph_cards.attempt("ts")
    work = graph_cards.attempt("work")
    context = ctx(graph_cards)
    assert result_merge.defer_done(context, approved(graph_cards, "ts", "work")) is True
    assert (status(ts), status(work)) == ("none", "pending")
    run_jobs(context)
    assert approval_jobs.drained == [graph_cards.flow_id]
    assert approval_jobs.cleaned == [ts]


@pytest.mark.parametrize("state", ["pending", "conflict", "failed"])
def test_a_test_card_still_waiting_from_before_asks_the_drain_to_end_it(graph_cards, approval_jobs, state):
    attempt = graph_cards.attempt("ts", integration=state)
    context = ctx(graph_cards)
    assert result_merge.defer_done(context, approved(graph_cards, "ts")) is True
    assert status(attempt) == state
    run_jobs(context)
    assert approval_jobs.drained == [graph_cards.flow_id]
    assert approval_jobs.cleaned == []


@pytest.mark.parametrize("state,reason", [("pending", "approved"), ("failed", "verification_failed"),
                                          ("conflict", "conflict_deferred")])
def test_a_waiting_test_card_with_no_merge_in_flight_is_done_with_no_merge(
        graph_cards, session_boundary, forbid_result_commit, state, reason):
    attempt = graph_cards.attempt("ts", integration=state, reason=reason, approved=True)
    result_merge.retry(graph_cards.flow_id)
    assert_finished(graph_cards, attempt)
    assert workspace.attempt(attempt)["integration_reason"] == "test_card_no_merge"
    assert session_boundary.aborted == []


def test_a_test_cards_open_merge_session_is_aborted_before_it_is_done(
        graph_cards, session_boundary, forbid_result_commit):
    attempt = graph_cards.attempt("ts", integration="conflict", reason="merge_session:7",
                                  result_commit="r1", approved=True)
    result_merge.retry(graph_cards.flow_id)
    assert session_boundary.stopped == [7] and session_boundary.aborted == [7]
    assert_finished(graph_cards, attempt)


def test_a_session_that_cannot_be_aborted_keeps_the_attempt_waiting(
        graph_cards, session_boundary, forbid_result_commit):
    attempt = graph_cards.attempt("ts", integration="conflict", reason="merge_session:7", approved=True)
    session_boundary.refuse_abort = True
    result_merge.retry(graph_cards.flow_id)
    assert status(attempt) == "conflict" and 7 in session_boundary.open
    assert workspace.attempt(attempt)["status"] == "active"
    assert flow_graph.node_states(graph_cards.run_id)[graph_cards.keys["ts"]] == "review"
    assert session_boundary.aborted == []


def merged_result(graph, git_remote):
    from testkit.seed.graph_test_cards import git_slot

    slot = git_slot(graph, git_remote)
    base = slot.work("rev-parse", "HEAD")
    slot.work("commit", "--allow-empty", "-m", "Result already committed")
    return base, slot.work("rev-parse", "HEAD")


def test_a_merge_session_a_person_committed_first_ends_as_that_merge(
        graph_cards, git_remote, session_boundary, forbid_result_commit):
    base, result = merged_result(graph_cards, git_remote)
    attempt = graph_cards.attempt("ts", integration="conflict", reason="merge_session:7",
                                  input_commit=base, result_commit=result, approved=True)
    session_boundary.open.clear()
    result_merge.retry(graph_cards.flow_id)
    assert_finished(graph_cards, attempt, integration="integrated")
    assert workspace.attempt(attempt)["integrated_commit"] == result
    assert session_boundary.aborted == []


@pytest.mark.parametrize("key,state", [("ts", "integrating"), ("ts", None), ("work", "pending"),
                                       ("work", "conflict")])
def test_a_merge_in_flight_and_another_cards_merge_are_left_as_they_are(
        graph_cards, session_boundary, inflight_merge, forbid_result_commit, key, state):
    attempt = graph_cards.attempt(key, integration=state, reason="merge_session:7")
    if state == "integrating":
        inflight_merge(attempt)
    result_merge.retry(graph_cards.flow_id, skip=(attempt,))
    assert status(attempt) == (state or "none")
    assert workspace.attempt(attempt)["status"] == "active"
    assert session_boundary.aborted == []


def test_the_drain_ends_waiting_test_merges_at_each_pass_start(
        graph_cards, session_boundary, forbid_result_commit):
    first = graph_cards.attempt("ts", integration="pending", approved=True)
    second = graph_cards.attempt("ts_other", integration="conflict", reason="merge_session:7", approved=True)
    session_boundary.refuse_abort = True
    result_merge.retry(graph_cards.flow_id)
    assert_finished(graph_cards, first)
    # The unresolved conflict is retried on the pass opened by the first completion.
    assert session_boundary.stopped == [7, 7]
    assert status(second) == "conflict"


def test_drop_test_merges_reads_the_waiting_attempts_and_goes_on_after_each_end(
        graph_cards, session_boundary, forbid_result_commit):
    first = graph_cards.attempt("ts", integration="pending", approved=True)
    second = graph_cards.attempt("work", integration="conflict", reason="merge_session:7")
    result_merge.retry(graph_cards.flow_id, skip=(second,))
    assert_finished(graph_cards, first)
    assert status(second) == "conflict"
    assert workspace.attempt(second)["status"] == "active"


def test_drop_test_merges_does_nothing_on_a_stopping_run(graph_cards, forbid_result_commit):
    attempt = graph_cards.attempt("ts", integration="pending", approved=True)
    graph_cards.run_status("stopping")
    result_merge.retry(graph_cards.flow_id)
    assert status(attempt) == "pending"
    assert workspace.attempt(attempt)["status"] == "active"


def test_finish_with_no_merge_puts_the_integration_back_to_none_and_applies_the_approval(
        graph_cards, forbid_result_commit, finish_effects):
    attempt = graph_cards.attempt("ts", integration="pending", approved=True)
    result_merge.retry(graph_cards.flow_id)
    assert_finished(graph_cards, attempt)
    row = workspace.attempt(attempt)
    assert (row["integration_reason"], row["integrated_commit"]) == ("test_card_no_merge", None)
    events = graph_cards.events(result_merge.CAUSE, attempt)
    assert [(e["integration_status"], e["integration_reason"]) for e in events] == [
        ("none", "test_card_no_merge")]
    assert len([e for e in flow_graph.run_events(graph_cards.run_id)
                if e[0] == graph_cards.keys["ts"] and e[2] == "done"]) == 1
    assert attempt in finish_effects["cleaned"]
    assert finish_effects["reflected"] == []


def test_finish_with_no_merge_waits_on_a_stopping_run(graph_cards, forbid_result_commit, finish_effects):
    attempt = graph_cards.attempt("ts", integration="conflict", reason="conflict_deferred", approved=True)
    graph_cards.run_status("stopping")
    result_merge.retry(graph_cards.flow_id)
    assert status(attempt) == "conflict"
    assert workspace.attempt(attempt)["status"] == "active"
    assert graph_cards.events(result_merge.CAUSE, attempt) == []
    assert finish_effects["cleaned"] == [] and finish_effects["reflected"] == []


def test_finish_of_a_merge_is_unchanged(graph_cards, git_remote, session_boundary, forbid_result_commit, finish_effects):
    base, result = merged_result(graph_cards, git_remote)
    attempt = graph_cards.attempt("work", integration="conflict", reason="merge_session:7",
                                  input_commit=base, result_commit=result, approved=True)
    session_boundary.open.clear()
    result_merge.retry(graph_cards.flow_id)
    assert_finished(graph_cards, attempt, alias="work", integration="integrated")
    row = workspace.attempt(attempt)
    assert (row["integration_reason"], row["integrated_commit"]) == (None, result)
    events = graph_cards.events(result_merge.CAUSE, attempt)
    assert [(e["integration_status"], e["integration_reason"], e["integrated_commit"]) for e in events] == [
        ("integrated", None, result)]
    assert attempt in finish_effects["cleaned"]
    assert [call["merge_sha"] for call in finish_effects["reflected"]] == [result]
