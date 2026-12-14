"""Test approvals skip source merges; historic waiting attempts drain without losing their approval."""
from types import SimpleNamespace

import pytest

from flowgate.flow.graph.engine.run import apply as run_apply, service as run_service
from flowgate.flow.graph.model.frontier import Decision, Transition
from flowgate.flow.graph.run.execution import workspace
from flowgate.flow.graph.run.result import merge as result_merge
from testkit.fakes.graph_test_cards import (  # noqa: F401 (fixtures)
    approval_jobs, forbid_result_commit, inflight_merge, session_boundary,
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
        graph_cards, forbid_result_commit):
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


def test_finish_with_no_merge_waits_on_a_stopping_run(graph_cards, forbid_result_commit):
    attempt = graph_cards.attempt("ts", integration="conflict", reason="conflict_deferred", approved=True)
    graph_cards.run_status("stopping")
    result_merge.retry(graph_cards.flow_id)
    assert status(attempt) == "conflict"
    assert workspace.attempt(attempt)["status"] == "active"
    assert graph_cards.events(result_merge.CAUSE, attempt) == []


def test_finish_of_a_merge_is_unchanged(graph_cards, git_remote, session_boundary, forbid_result_commit):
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


# stub-level tests from the flow branch: a test card's approval is never held for a merge (``result_merge.defer_done``). A test card (TS) runs its
# scenario and writes its test report: it changes no source, so even an attempt that worked in a Git worktree is done at
# once -- its ``integration_status`` stays ``none``, no merge is requested and no merge row shows; its ended worktree is
# removed after the commit (``workspace.cleanup_ended``). A test card attempt approved before and still waiting
# (``pending`` / ``failed`` / ``conflict``) is done by the Flow's drain with no merge (``_drop_test_merge``): an open
# merge session is aborted first, a merge in flight (``integrating``) goes on. A work card's approval is held for its
# merge as before. Pure: the attempt reads, the updates and the Git / session calls are stubbed.


NODES = {
    "ts": {"node_key": "ts", "node_type": "document", "doc_type": "TS"},
    "work": {"node_key": "work", "node_type": "document", "doc_type": "T"},
    "custom": {"node_key": "custom", "node_type": "custom", "doc_type": None},
}


@pytest.fixture
def attempts(monkeypatch):
    """Each node's active attempt worked in a worktree from an input commit (``needs_integration`` true). Returns
    the attempts (their ``integration_status`` editable), the updates ``defer_done`` made, the worktree cleanups and
    the drains asked."""
    rows = {key: {"attempt_id": f"att_{key}", "run_id": "run_1", "node_key": key, "group_id": "flow_1",
                  "status": "active", "integration_status": None, "integration_reason": None,
                  "input_commit": "c0ffee", "result_commit": None} for key in NODES}
    updates, cleaned, drains = [], [], []
    monkeypatch.setattr(result_merge.run_store, "active_attempt_id", lambda run_id, key: rows[key]["attempt_id"])
    monkeypatch.setattr(result_merge.workspace, "attempt",
                        lambda attempt_id: next(r for r in rows.values() if r["attempt_id"] == attempt_id))
    monkeypatch.setattr(result_merge.workspace, "_mode", lambda row: {"mode": "worktree"})
    monkeypatch.setattr(result_merge.workspace, "test_card_attempt", lambda row: row["node_key"] == "ts")
    monkeypatch.setattr(result_merge.workspace, "cleanup_ended", lambda attempt_id: cleaned.append(attempt_id))
    monkeypatch.setattr(result_merge, "request", lambda flow_id, failed=False: drains.append(flow_id))

    def affected(sql, params):
        updates.append(params[0])
        return 1
    monkeypatch.setattr(result_merge.run_store, "_affected", affected)
    return SimpleNamespace(rows=rows, updates=updates, cleaned=cleaned, drains=drains)


def stub_ctx():
    return SimpleNamespace(run_id="run_1", flow_id="flow_1", jobs=[], node_rows=NODES)


def stub_approved(*keys):
    return Decision(node_transitions=[Transition(k, "review", "done", "review_approved", f"doc_{k}", f"doc_{k}")
                                      for k in keys])




# ── a new approval ─────────────────────────────────────────────────────────────

def test_a_test_cards_approval_is_done_at_once_with_no_merge_stubbed(attempts):
    context = stub_ctx()

    assert result_merge.needs_integration(attempts.rows["ts"])      # it did work in a worktree
    assert result_merge.defer_done(context, stub_approved("ts")) is False
    assert attempts.updates == []                                   # integration_status stays none: no merge row
    run_jobs(context)
    assert attempts.drains == []                                    # no merge requested
    assert attempts.cleaned == ["att_ts"]                           # its worktree goes after the commit


@pytest.mark.parametrize("key", ["work", "custom"])
def test_another_cards_approval_still_waits_for_its_merge_stubbed(attempts, key):
    context = stub_ctx()

    assert result_merge.defer_done(context, stub_approved(key)) is True
    assert attempts.updates == [f"att_{key}"]                        # none -> pending (approved)
    run_jobs(context)
    assert attempts.drains == ["flow_1"] and attempts.cleaned == []  # the Flow's drain is asked, no cleanup


def test_only_the_work_card_of_a_shared_approval_waits_for_a_merge_stubbed(attempts):
    context = stub_ctx()

    assert result_merge.defer_done(context, stub_approved("ts", "work")) is True
    assert attempts.updates == ["att_work"]
    run_jobs(context)
    assert attempts.drains == ["flow_1"] and attempts.cleaned == ["att_ts"]


@pytest.mark.parametrize("status", ["pending", "conflict", "failed"])
def test_a_test_card_still_waiting_from_before_asks_the_drain_to_end_it_stubbed(attempts, status):
    """Approved again while an earlier merge wait stays: held for the drain, which ends it with no merge."""
    attempts.rows["ts"]["integration_status"] = status
    context = stub_ctx()

    assert result_merge.defer_done(context, stub_approved("ts")) is True
    assert attempts.updates == []
    run_jobs(context)
    assert attempts.drains == ["flow_1"] and attempts.cleaned == []


# ── an attempt already waiting: the drain ends it with no merge ────────────────

@pytest.fixture
def drop(attempts, monkeypatch):
    """``_finish``, the session and the Git reads stubbed: what ``_drop_test_merge`` asked."""
    calls = SimpleNamespace(finished=[], aborted=[], stopped=[], open={7})
    monkeypatch.setattr(result_merge, "_join_card", lambda row: False)
    monkeypatch.setattr(result_merge, "_finish", lambda attempt_id, integrated, expect, merge_skipped=False:
                        calls.finished.append((attempt_id, integrated, expect, merge_skipped))
                        or result_merge.MERGE_SKIPPED)
    monkeypatch.setattr(result_merge, "_session_open", lambda merge_id: merge_id in calls.open)
    monkeypatch.setattr(result_merge, "_group_root", lambda row: ("proj", None, None))
    from flowgate.flow.card.merge import auto_resolve
    monkeypatch.setattr(auto_resolve, "stop_by_person", lambda merge_id, **_: calls.stopped.append(merge_id))

    def abort(group_id, merge_id, no_wait=False):
        assert no_wait and merge_id in calls.stopped                 # its automatic resolution stopped first
        calls.aborted.append(merge_id)
        calls.open.discard(merge_id)
    monkeypatch.setattr(result_merge.conflict, "abort_tr_conflict", abort)
    return calls


@pytest.mark.parametrize("status,reason", [("pending", "approved"), ("failed", "verification_failed"),
                                           ("conflict", "conflict_deferred")])
def test_a_waiting_test_card_with_no_merge_in_flight_is_done_with_no_merge_stubbed(attempts, drop, status, reason):
    attempts.rows["ts"].update(integration_status=status, integration_reason=reason)

    assert result_merge._drop_test_merge("att_ts") == result_merge.MERGE_SKIPPED
    assert drop.finished == [("att_ts", None, (status,), True)]
    assert drop.aborted == []


def test_a_test_cards_open_merge_session_is_aborted_before_it_is_done_stubbed(attempts, drop):
    attempts.rows["ts"].update(integration_status="conflict", integration_reason="merge_session:7",
                               result_commit="r1")

    assert result_merge._drop_test_merge("att_ts") == result_merge.MERGE_SKIPPED
    assert drop.stopped == [7] and drop.aborted == [7]
    assert drop.finished == [("att_ts", None, ("conflict",), True)]


def test_a_session_that_cannot_be_aborted_keeps_the_attempt_waiting_stubbed(attempts, drop, monkeypatch):
    attempts.rows["ts"].update(integration_status="conflict", integration_reason="merge_session:7")

    def busy(group_id, merge_id, no_wait=False):
        raise result_merge.GitServiceError(409, "git_busy", "busy")
    monkeypatch.setattr(result_merge.conflict, "abort_tr_conflict", busy)

    assert result_merge._drop_test_merge("att_ts") == result_merge.SKIPPED
    assert drop.finished == [] and 7 in drop.open                   # the session and its work stay


def test_a_merge_session_a_person_committed_first_ends_as_that_merge_stubbed(attempts, drop, monkeypatch):
    attempts.rows["ts"].update(integration_status="conflict", integration_reason="merge_session:7",
                               result_commit="r1")
    drop.open.clear()                                                # closed by a commit
    monkeypatch.setattr(result_merge, "_group_root", lambda row: ("proj", "root", "fg/flow"))
    monkeypatch.setattr(result_merge.git, "_is_ancestor", lambda root, sha, head: sha == "r1")
    settled = []
    monkeypatch.setattr(result_merge, "_settle_closed",
                        lambda row, expect: settled.append((row["attempt_id"], expect)) or result_merge.INTEGRATED)

    assert result_merge._drop_test_merge("att_ts") == result_merge.INTEGRATED
    assert settled == [("att_ts", ("conflict",))] and drop.finished == []


@pytest.mark.parametrize("key,status", [("ts", "integrating"), ("ts", None), ("work", "pending"),
                                        ("work", "conflict")])
def test_a_merge_in_flight_and_another_cards_merge_are_left_as_they_are_stubbed(attempts, drop, key, status):
    attempts.rows[key].update(integration_status=status, integration_reason="merge_session:7")

    assert result_merge._drop_test_merge(f"att_{key}") == result_merge.SKIPPED
    assert drop.finished == [] and drop.aborted == []


def test_the_drain_ends_waiting_test_merges_at_each_pass_start_stubbed(monkeypatch):
    passes, asked = [], []
    monkeypatch.setattr(result_merge, "reclaim_integrating", lambda flow_id, drain_owner=False: None)
    monkeypatch.setattr(result_merge, "_closed_conflicts", lambda flow_id: set())
    monkeypatch.setattr(result_merge, "_drop_test_merges",
                        lambda flow_id: passes.append(flow_id) or len(passes) == 1)   # one ended in the first pass
    monkeypatch.setattr(result_merge, "_waiting", lambda flow_id, skip, statuses: [])
    monkeypatch.setattr(result_merge, "_unfinished", lambda flow_id: asked.append(flow_id) or [])
    monkeypatch.setattr(result_merge, "_end_hold", lambda flow_id, drained: None)
    monkeypatch.setattr(result_merge, "_dispatch", lambda: None)

    result_merge.retry("flow_1")

    assert passes == ["flow_1", "flow_1"]                            # a pass that ended one repeats
    assert asked == ["flow_1", "flow_1"]


def test_drop_test_merges_reads_the_waiting_attempts_and_goes_on_after_each_end_stubbed(monkeypatch):
    monkeypatch.setattr(result_merge.run_store, "active_run", lambda flow_id: {"run_id": "run_1", "status": "idle"})
    monkeypatch.setattr(result_merge.run_store, "_all",
                        lambda sql, params: [{"attempt_id": "att_a"}, {"attempt_id": "att_b"}])
    outcomes = {"att_a": result_merge.MERGE_SKIPPED, "att_b": result_merge.SKIPPED}
    monkeypatch.setattr(result_merge, "_drop_test_merge", lambda attempt_id: outcomes[attempt_id])
    after = []
    monkeypatch.setattr(result_merge, "_after", lambda attempt_id: after.append(attempt_id))

    assert result_merge._drop_test_merges("flow_1") is True
    assert after == ["att_a"]


def test_drop_test_merges_does_nothing_on_a_stopping_run_stubbed(monkeypatch):
    monkeypatch.setattr(result_merge.run_store, "active_run", lambda flow_id: {"run_id": "run_1",
                                                                                "status": "stopping"})
    monkeypatch.setattr(result_merge, "_drop_test_merge", lambda attempt_id: pytest.fail("asked on a stopping run"))

    assert result_merge._drop_test_merges("flow_1") is False


# ── _finish with no merge ──────────────────────────────────────────────────────

@pytest.fixture
def finish(monkeypatch):
    row = {"attempt_id": "att_ts", "run_id": "run_1", "node_key": "ts", "group_id": "flow_1", "status": "active",
           "integration_status": "pending", "integration_reason": "approved"}
    run = {"run_id": "run_1", "group_id": "flow_1", "status": "running"}
    seen = SimpleNamespace(row=row, run=run, updates=[], notes=[], applied=[], cleaned=[])
    monkeypatch.setattr(result_merge.workspace, "attempt", lambda attempt_id: dict(row))
    monkeypatch.setattr(result_merge.workspace, "_project", lambda row: "proj")
    monkeypatch.setattr(result_merge.workspace, "cleanup_ended", lambda attempt_id: seen.cleaned.append(attempt_id))
    monkeypatch.setattr(result_merge, "_join_card", lambda row: False)
    monkeypatch.setattr(result_merge, "with_flow_guard", lambda flow_id, body: body())
    monkeypatch.setattr(result_merge.run_store, "run_by_id", lambda run_id: dict(run))
    monkeypatch.setattr(result_merge.run_store, "_affected",
                        lambda sql, params: seen.updates.append(params) or 1)
    monkeypatch.setattr(result_merge, "_note", lambda current, status, reason, **extra:
                        seen.notes.append((status, reason, extra)))
    monkeypatch.setattr(result_merge, "_node", lambda current: {"node_key": "ts", "status": "review",
                                                                "result_doc_id": "doc_ts"})
    monkeypatch.setattr(result_merge, "_completed", lambda context, node: True)
    monkeypatch.setattr(result_merge, "resolve", lambda *a: SimpleNamespace(ignored=False))
    monkeypatch.setattr(result_merge, "policies_of", lambda entries: None)
    monkeypatch.setattr(result_merge.run_store, "policy_entries", lambda run_id: [])
    monkeypatch.setattr(run_apply, "load_context", lambda *a, **k: SimpleNamespace(revision=None, run_id="run_1"))
    monkeypatch.setattr(run_apply, "read_run_state", lambda context: None)
    monkeypatch.setattr(run_apply, "settle_run", lambda context: None)
    monkeypatch.setattr(run_apply, "apply_decision", lambda context, d: seen.applied.append(d))
    monkeypatch.setattr(run_service, "run_jobs", lambda jobs: None)
    from flowgate.delivery.report.reflection import record as reflection
    monkeypatch.setattr(reflection, "record_merge_commit", lambda **k: pytest.fail("no merge commit to record"))
    return seen


def test_finish_with_no_merge_puts_the_integration_back_to_none_and_applies_the_approval_stubbed(finish):
    assert result_merge._finish("att_ts", None, ("pending",), merge_skipped=True) == result_merge.MERGE_SKIPPED
    assert finish.updates == [["none", "test_card_no_merge", None, "att_ts", "pending"]]
    assert finish.notes == [("none", "test_card_no_merge", {})]      # the run event the merge row reads: none
    assert len(finish.applied) == 1                                 # the held approval: the node done
    assert finish.cleaned == ["att_ts"]


def test_finish_with_no_merge_waits_on_a_stopping_run_stubbed(finish):
    finish.run["status"] = "stopping"
    finish.row["integration_status"] = "conflict"

    assert result_merge._finish("att_ts", None, ("conflict",), merge_skipped=True) == result_merge.SKIPPED
    assert finish.updates == [] and finish.applied == [] and finish.cleaned == []


def test_finish_of_a_merge_is_unchanged_stubbed(finish, monkeypatch):
    from flowgate.delivery.report.reflection import record as reflection
    monkeypatch.setattr(reflection, "record_merge_commit", lambda **k: None)

    assert result_merge._finish("att_ts", "m1", ("pending",)) == result_merge.INTEGRATED
    assert finish.updates == [["integrated", None, "m1", "att_ts", "pending"]]
    assert finish.notes == [("integrated", None, {"integrated_commit": "m1"})]
    assert finish.cleaned == ["att_ts"]
