"""F116-3: a Flow line is a branch and a worktree (requirement 3.2 / 3.6 / 3.7).

Reuses the 0061 attempt-workspace harness (SQLite ledger, real linked Git worktrees, real ``workspace.prepare``). The
run's revision and the F116-2 line facts are given per test; the Flow branch is the harness repository's ``group``
branch, so line 2 is ``group_02`` checked out under ``<storage>/src/proj/group_02``. The merges go through the real
``result.merge._merge`` (``git merge --no-ff``) with its lock, session and gate boundaries stubbed. The integration
test (``_engine``) also runs each card's approval through the real ``defer_done`` and the Flow's real drain
(``request`` -> ``retry`` -> ``integrate`` -> ``_merge`` -> ``_finish``).
"""
import json
from types import SimpleNamespace

import pytest

# the harness first: it imports the execution package in the order the server does
from test_graph_attempt_workspaces_0061 import PROJECT, GROUP, harness, repo, prepare, _commit_in  # noqa: F401
from flowgate.flow.graph.ports import graph_source_hooks as port
from flowgate.flow.graph.run.execution import lines, workspace
from flowgate.flow.graph.run.result import merge as result_merge
from flowgate.flow.graph.store import run_store
from flowgate.infra.git.credentials import GitServiceError


def _definition(*edges):
    keys = list(dict.fromkeys(k for edge in edges for k in edge))
    return {"nodes": [{"node_key": k, "node_type": "document"} for k in keys],
            "edges": [{"edge_id": f"{s}-{t}", "source": s, "target": t} for s, t in edges]}


@pytest.fixture
def flow(repo, monkeypatch):
    """The harness repository as a Flow with lines: ``flow.edges(...)`` sets the run's revision."""
    storage = repo.group.parent / (repo.group.name + "-storage")
    state = SimpleNamespace(definition=None, pins={}, sessions=[None], repo=repo, storage=storage)

    def src_root(name, branch):
        return repo.group if branch == "group" else storage / "src" / name / branch

    def pin(flow_id, number, head):
        if number in state.pins or head in state.pins.values():
            return False
        state.pins[number] = head
        return True
    monkeypatch.setattr(lines.definition_store, "revision", lambda _flow, _rev: state.definition)
    monkeypatch.setattr(lines.line_store, "mainlines", lambda _flow: {})
    monkeypatch.setattr(lines.line_store, "pins", lambda _flow: dict(state.pins))
    monkeypatch.setattr(lines.line_store, "edge_order", lambda _flow: {})
    monkeypatch.setattr(lines.line_store, "available", lambda: True)
    monkeypatch.setattr(lines.line_store, "pin", pin)
    monkeypatch.setattr(workspace.git.db_git, "get_state", lambda _flow: {"branch": "group", "worktree_registered": 1})
    monkeypatch.setattr(workspace.git, "_project_name", lambda _project: "proj")
    monkeypatch.setattr(workspace.git, "src_root", src_root)
    # the merge's lock, session, branch-merge claim and gate snapshot boundaries
    monkeypatch.setattr(result_merge.git_commit, "_acquire_group_lock", lambda *_a, **_k: ("ctx", "G"))
    monkeypatch.setattr(result_merge.git_commit, "_release_group_lock", lambda _lock: None)
    monkeypatch.setattr(result_merge.git.db_git, "get_open_session_by_group", lambda _flow: state.sessions[0])
    monkeypatch.setattr(result_merge.git, "get_branch_merge_group_claim", lambda _flow: None)
    monkeypatch.setattr(result_merge, "_gate_snapshot_reserved", lambda _flow: False)
    monkeypatch.setattr(lines, "_later", {})                 # the run ends a busy lock left, per test

    def edges(*pairs):
        state.definition = _definition(*pairs)
    state.edges = edges
    return state


def _work(root, name):
    (root / name).write_text(name, encoding="utf-8")
    _commit_in(root, "add", name)
    _commit_in(root, "commit", "-qm", "feat: " + name)
    return workspace.git._rev_parse(root, "HEAD")


def _done(item, root, name):
    """The card's result committed in its worktree; its attempt ended with that result."""
    sha = _work(root, name)
    run_store._affected("UPDATE graph_node_attempts SET status = 'ended', active_node_key = NULL, result_commit = ? "
                        "WHERE attempt_id = ?", [sha, item.attempt])
    return sha


def _merge(item):
    status, value = result_merge._merge(workspace.attempt(item.attempt))
    if status == result_merge.INTEGRATED:
        run_store._affected("UPDATE graph_node_attempts SET integration_status = 'integrated', integrated_commit = ? "
                            "WHERE attempt_id = ?", [value, item.attempt])
    return status, value


def _record(item):
    return workspace._mode(workspace.attempt(item.attempt))


def _holds(repo, sha, branch):
    return workspace.git._is_ancestor(repo.group, sha, "refs/heads/" + branch) is True


def _parents(repo, sha):
    return repo.git("rev-list", "--parents", "-n", "1", sha).split()[1:]


# -- 1: a branch (two lines) keeps line 2's results on _02 only (completion criterion 1) -----------------------------

def _engine(flow, monkeypatch):
    """The run's approval and drain path with the real merge code: ``approve(*cards)`` is one step's approvals of the
    cards (``review_approved`` -> the real ``result_merge.defer_done``), then the step's jobs (the real
    ``request`` -> ``retry`` -> ``integrate`` -> ``_merge`` -> ``_finish``). Stubbed: the AI work (the card's files are
    written by the test and committed as its result, ``commit_result``), the run events, the done's propagation (the
    node done and its attempt ended, as ``apply_decision`` does) and the gate / Time Machine reads. Returns ``approve``;
    ``approve.done`` lists the cards made done, in order."""
    from flowgate.flow.graph.engine.run import apply as run_apply, service as run_service
    from flowgate.flow.graph.model.frontier import Decision, Transition
    db = flow.repo.db

    def guard(_flow, body):
        assert not flow.repo.held, "Git locks must be released before a Flow transaction"
        with db.transaction():
            return body()
    monkeypatch.setattr(result_merge, "with_flow_guard", guard)
    monkeypatch.setattr(result_merge, "_note", lambda *_a, **_k: None)
    monkeypatch.setattr(result_merge, "_after", lambda *_a: None)
    monkeypatch.setattr(result_merge, "_end_hold", lambda *_a, **_k: None)
    monkeypatch.setattr(result_merge, "reclaim_integrating", lambda *_a, **_k: None)
    monkeypatch.setattr(result_merge, "_time_machine_busy", lambda _flow: False)
    monkeypatch.setattr(run_store, "active_run", lambda _flow: run_store.run_by_id("run"))

    def commit_result(attempt_id, _doc_id):
        row = workspace.attempt(attempt_id)
        root = workspace.location(row, PROJECT)[1]
        _commit_in(root, "add", "-A")
        _commit_in(root, "commit", "-qm", "feat: " + row["node_key"])
        sha = workspace.git._rev_parse(root, "HEAD")
        run_store._affected("UPDATE graph_node_attempts SET result_commit = ? WHERE attempt_id = ?", [sha, attempt_id])
        return {"result_commit": sha}
    monkeypatch.setattr(result_merge.result_commit, "commit_result", commit_result)
    monkeypatch.setattr(result_merge, "_completed", lambda _ctx, _node: True)
    monkeypatch.setattr(run_apply, "load_context", lambda run, *_a, **_k: SimpleNamespace(
        run_id=run["run_id"], run=run, revision=None, jobs=[]))
    monkeypatch.setattr(run_apply, "read_run_state", lambda _ctx: None)
    monkeypatch.setattr(run_apply, "settle_run", lambda _ctx: None)
    monkeypatch.setattr(result_merge, "resolve", lambda _rev, _state, event, _pol: SimpleNamespace(ignored=False,
                                                                                                   event=event))
    monkeypatch.setattr(result_merge, "policies_of", lambda _entries: {})
    monkeypatch.setattr(run_store, "policy_entries", lambda _run: [])
    monkeypatch.setattr(run_service, "run_jobs", lambda _jobs: None)
    monkeypatch.setattr(workspace, "cleanup_ended", lambda _attempt: False)
    done = []

    def apply_decision(ctx, d):
        done.append(d.event.node)
        run_store._affected("UPDATE graph_node_runs SET status = 'done' WHERE run_id = ? AND node_key = ?",
                            [ctx.run_id, d.event.node])
        run_store._affected("UPDATE graph_node_attempts SET status = 'ended', active_node_key = NULL "
                            "WHERE run_id = ? AND node_key = ? AND status = 'active'", [ctx.run_id, d.event.node])
    monkeypatch.setattr(run_apply, "apply_decision", apply_decision)

    def approve(*items):
        ctx = SimpleNamespace(run_id="run", flow_id=GROUP, jobs=[])
        for item in items:
            node = workspace.attempt(item.attempt)["node_key"]
            run_store._affected("UPDATE graph_node_runs SET status = 'review', result_doc_id = ? "
                                "WHERE run_id = 'run' AND node_key = ?", ["doc-" + node, node])
            approval = Transition(node, "review", "done", "review_approved", "doc-" + node, "doc-" + node)
            assert result_merge.defer_done(ctx, Decision(node_transitions=[approval]))     # held for its merge
        assert ctx.jobs, "an approval of a worktree card asks the Flow's drain after its commit"
        for job in ctx.jobs:
            job()
        return done
    approve.done = done
    return approve


def _write(item, name):
    """The card's work: a file in its attempt worktree, left for its result commit."""
    root = workspace.location(workspace.attempt(item.attempt), PROJECT)[1]
    (root / name).write_text(name, encoding="utf-8")


def _integrated(item):
    row = workspace.attempt(item.attempt)
    return row["integration_status"], row["status"]


# -- 0: a branched Flow run through its approvals and the drain (completion criterion 1, integration) ----------------

def test_a_branched_run_through_its_approvals_and_the_drain_stacks_each_line_on_its_own_branch(flow, monkeypatch):
    repo = flow.repo
    approve = _engine(flow, monkeypatch)
    flow.edges(("a", "b"), ("a", "c"), ("c", "d"))           # a -> b continues line 1; a -> c -> d is line 2
    line_root = flow.storage / "src" / "proj" / "group_02"

    a = repo.new("a")
    prepare(a)
    _write(a, "a.txt")
    assert approve(a) == ["a"]
    a_result = workspace.attempt(a.attempt)["result_commit"]
    assert _integrated(a) == ("integrated", "ended") and _holds(repo, a_result, "group")

    # the branch: c (line 2) and b (line 1) work at once and are approved in one step; one drain merges both
    c, b = repo.new("c"), repo.new("b")
    prepare(c)
    prepare(b)
    assert repo.git("rev-parse", "group_02") == a_result and flow.pins == {2: "c"}
    _write(c, "c.txt")
    _write(b, "b.txt")
    assert sorted(approve(c, b)) == ["a", "b", "c"]
    c_result, b_result = (workspace.attempt(x.attempt)["result_commit"] for x in (c, b))
    assert _integrated(c) == _integrated(b) == ("integrated", "ended")
    assert _holds(repo, c_result, "group_02") and not _holds(repo, c_result, "group")
    assert _holds(repo, b_result, "group") and not _holds(repo, b_result, "group_02")
    assert (line_root / "c.txt").exists() and not (repo.group / "c.txt").exists()
    m_c = workspace.attempt(c.attempt)["integrated_commit"]
    assert _parents(repo, m_c) == [a_result, c_result]

    # the next card of line 2 goes on c's result and is merged on the same branch after it
    d = repo.new("d")
    prepare(d)
    assert workspace.attempt(d.attempt)["input_commit"] == c_result
    _write(d, "d.txt")
    assert approve(d)[-1] == "d"
    d_result = workspace.attempt(d.attempt)["result_commit"]
    m_d = workspace.attempt(d.attempt)["integrated_commit"]
    assert _integrated(d) == ("integrated", "ended") and _parents(repo, m_d) == [m_c, d_result]
    assert repo.git("rev-list", "--first-parent", "-n", "2", "group_02").split() == [m_d, m_c]
    assert not _holds(repo, d_result, "group") and not (repo.group / "d.txt").exists()
    # line 2 never joined: the run read lists it
    assert [x["branch"] for x in lines.unmerged(PROJECT, GROUP)] == ["group_02"]


def test_a_branch_makes_line_two_a_branch_and_worktree_and_its_results_stay_there(flow):
    repo = flow.repo
    flow.edges(("a", "b"), ("a", "c"), ("c", "d"))           # a -> b continues line 1; a -> c starts line 2
    a = repo.new("a")
    a_result = _done(a, prepare(a), "a.txt")
    assert _record(a)["line_no"] == 1 and "line_branch" not in _record(a)

    c = repo.new("c")
    root_c = prepare(c)
    # the line branch is made at the branching card's result commit, in its own worktree, and its number pinned
    line_root = flow.storage / "src" / "proj" / "group_02"
    assert repo.git("rev-parse", "group_02") == a_result == workspace.attempt(c.attempt)["input_commit"]
    assert workspace.git._run_git(["symbolic-ref", "--short", "HEAD"], cwd=line_root).stdout.strip() == "group_02"
    record = _record(c)
    assert (record["line_no"], record["line_branch"], record["line_head"]) == (2, "group_02", "c")
    assert flow.pins == {2: "c"}
    assert root_c != line_root

    b = repo.new("b")
    prepare(b)
    assert _record(b)["line_no"] == 1 and "line_branch" not in _record(b)

    c_result = _done(c, root_c, "c.txt")
    b_result = _done(b, workspace.location(workspace.attempt(b.attempt), PROJECT)[1], "b.txt")
    assert result_merge._group_root(workspace.attempt(c.attempt))[1:] == (line_root, "group_02")
    status, m1 = _merge(c)
    assert status == result_merge.INTEGRATED and _parents(repo, m1) == [a_result, c_result]
    assert _holds(repo, c_result, "group_02") and not _holds(repo, c_result, "group")
    assert (line_root / "c.txt").exists() and not (repo.group / "c.txt").exists()

    status, _m = _merge(b)
    assert status == result_merge.INTEGRATED
    assert _holds(repo, b_result, "group") and not _holds(repo, b_result, "group_02")
    assert (repo.group / "b.txt").exists() and not (line_root / "b.txt").exists()

    # the next card of line 2 starts from c's result and goes on the same branch, after c (one at a time, in order)
    d = repo.new("d")
    root_d = prepare(d)
    assert workspace.attempt(d.attempt)["input_commit"] == c_result
    assert repo.git("rev-parse", "group_02") == m1                # reused, never moved back
    assert _record(d)["line_branch"] == "group_02" and flow.pins == {2: "c"}
    d_result = _done(d, root_d, "d.txt")
    status, m2 = _merge(d)
    assert status == result_merge.INTEGRATED and _parents(repo, m2) == [m1, d_result]
    assert repo.git("rev-list", "--first-parent", "-n", "2", "group_02").split() == [m2, m1]
    assert not _holds(repo, d_result, "group")


def test_line_number_and_branch_stay_once_the_branch_exists_whatever_the_arrows_say(flow):
    repo = flow.repo
    flow.edges(("a", "b"), ("a", "c"))
    a = repo.new("a")
    _done(a, prepare(a), "a.txt")
    c = repo.new("c")
    prepare(c)
    assert flow.pins == {2: "c"}
    # an arrow drawn afterwards to a new card x, listed before a -> c: unpinned, x would take 2 and c 3
    flow.edges(("a", "b"), ("a", "x"), ("a", "c"))
    unpinned = lines.line_model.compute(flow.definition["nodes"], flow.definition["edges"])
    assert (unpinned.line_of["x"], unpinned.line_of["c"]) == (2, 3)
    assert lines.planned(workspace.attempt(c.attempt)) == (2, "c")
    assert lines.of_definition(GROUP, flow.definition).line_of["x"] == 3
    # the merge target is the attempt's record, never the arrows of the moment
    assert result_merge._group_root(workspace.attempt(c.attempt))[2] == "group_02"


# -- regression: no branch, no git ------------------------------------------------------------------------------------

def test_a_flow_without_a_branch_makes_no_line_branch_and_merges_into_the_flow_branch(flow):
    repo = flow.repo
    flow.edges(("a", "b"))
    a = repo.new("a")
    _done(a, prepare(a), "a.txt")
    b = repo.new("b")
    root_b = prepare(b)
    assert repo.git("for-each-ref", "refs/heads/group_*") == ""
    assert _record(b)["line_no"] == 1 and "line" not in workspace.merge_target.read_owner_marker(
        workspace.location(workspace.attempt(b.attempt), PROJECT)[0])
    b_result = _done(b, root_b, "b.txt")
    assert result_merge._group_root(workspace.attempt(b.attempt))[2] == "group"
    assert _merge(b)[0] == result_merge.INTEGRATED and _holds(repo, b_result, "group")


def test_a_document_only_run_has_no_line_branch(flow):
    flow.repo.enabled = False
    flow.edges(("a", "b"), ("a", "c"))
    c = flow.repo.new("c")
    assert prepare(c) is None
    assert _record(c)["mode"] == "document_only" and "line_no" not in _record(c)
    assert flow.repo.git("for-each-ref", "refs/heads/group_*") == "" and flow.pins == {}


def test_a_record_made_before_lines_merges_into_the_flow_branch_and_waits_in_its_own_queue():
    assert lines.recorded({"mode": "worktree"}) == (1, None)
    assert lines.merge_branch({"mode": "worktree"}, "group") is None
    assert lines.queue_key("att", {"mode": "worktree"}) == ("attempt", "att")
    assert lines.queue_key("att", {"mode": "worktree", "line_no": 1}) == ("attempt", "att")   # the Flow branch
    assert lines.queue_key("att", {"line_no": 3, "line_branch": "group_03"}) == ("line", 3)
    with pytest.raises(port.GraphSourceError) as refused:
        lines.merge_branch({"line_no": 2, "line_branch": "other_02"}, "group")
    assert refused.value.details["reason"] == "line_branch_mismatch"
    assert [lines.line_no_of("group", n) for n in ("group_02", "group_10", "group_2", "group_002", "group", "x_02")] \
        == [2, 10, None, None, None, None]


def test_a_fg_flow_branch_names_its_lines_under_fg_line():
    flow_branch = "fg/flow/v02test/0147"
    assert lines.branch_of(flow_branch, 1) == flow_branch
    assert lines.branch_of(flow_branch, 2) == "fg/line/v02test/0147/02"
    names = ("fg/line/v02test/0147/02", "fg/line/v02test/0147/10", "fg/line/v02test/0147/2",
             "fg/line/v02test/0147/002", "fg/line/v02test/0147/01", "fg/flow/v02test/0147_02",
             "fg/line/v02test/01470/02", flow_branch)
    assert [lines.line_no_of(flow_branch, n) for n in names] == [2, 10, None, None, None, None, None, None]
    assert lines.merge_branch({"line_no": 2, "line_branch": "fg/line/v02test/0147/02"}, flow_branch) \
        == "fg/line/v02test/0147/02"
    with pytest.raises(port.GraphSourceError):
        lines.merge_branch({"line_no": 2, "line_branch": "fg/flow/v02test/0147_02"}, flow_branch)


# -- an existing line branch: reused, moved forward, or refused --------------------------------------------------------

def test_an_existing_line_branch_moves_forward_but_is_never_moved_off_work_it_holds(flow):
    repo = flow.repo
    flow.edges(("a", "b"), ("a", "c"))
    base = repo.git("rev-parse", "HEAD")
    c = repo.new("c")
    row = workspace.attempt(c.attempt)
    assert lines.reserve(row) and flow.pins == {2: "c"}       # the preparation's pin, before any branch
    # a branch the input holds (a new run went on from the line's last end): moved forward to the input
    repo.git("branch", "group_02", base)
    later = _work(repo.group, "later.txt")
    line = lines.prepare(row, PROJECT, repo.group, later)
    assert line["line_branch"] == "group_02" and "line_created" not in line
    assert repo.git("rev-parse", "group_02") == later
    # a branch holding work the input does not have (an unmerged line of an earlier run): refused, untouched
    line_root = flow.storage / "src" / "proj" / "group_02"
    side = _work(line_root, "side.txt")
    with pytest.raises(port.GraphSourceError) as refused:
        lines.prepare(row, PROJECT, repo.group, _work(repo.group, "other.txt"))
    assert refused.value.details["reason"] == "line_branch_diverged"
    assert repo.git("rev-parse", "group_02") == side


# -- the line number is pinned before its branch exists ----------------------------------------------------------------

class _ProcessEnd(BaseException):
    """The server process ending in the middle of a preparation: nothing after it runs (no failure handling)."""


def test_a_line_number_is_pinned_before_its_branch_so_a_failure_between_them_never_frees_it(flow, monkeypatch):
    repo = flow.repo
    flow.edges(("a", "b"), ("a", "c"))
    a = repo.new("a")
    a_result = _done(a, prepare(a), "a.txt")
    c = repo.new("c")
    attach = lines.attach

    def end(*_a, **_k):
        raise _ProcessEnd()
    monkeypatch.setattr(lines, "attach", end)                # right after the line branch ref is made
    with pytest.raises(_ProcessEnd):
        prepare(c)
    assert repo.git("rev-parse", "group_02") == a_result     # the branch exists ...
    assert flow.pins == {2: "c"}                             # ... and its number was pinned before it was made
    assert workspace._mode(workspace.attempt(c.attempt)) is None   # no workspace record was written
    monkeypatch.setattr(lines, "attach", attach)

    # the arrows change: a new card x drawn before c would take 2 unpinned; it takes 3 and never c's branch
    flow.edges(("a", "b"), ("a", "x"), ("a", "c"))
    x = repo.new("x")
    prepare(x)
    assert (_record(x)["line_no"], _record(x)["line_branch"]) == (3, "group_03")
    assert flow.pins == {2: "c", 3: "x"} and repo.git("rev-parse", "group_02") == a_result
    # the interrupted preparation of c goes on with its marker, on its own line branch
    prepare(c)
    assert (_record(c)["line_no"], _record(c)["line_branch"]) == (2, "group_02")


def test_no_line_branch_is_made_or_taken_while_its_number_is_not_pinned_to_its_card(flow):
    repo = flow.repo
    flow.edges(("a", "b"), ("a", "c"))
    c = repo.new("c")
    row = workspace.attempt(c.attempt)
    line = lines.plan(row)
    head = repo.git("rev-parse", "HEAD")
    with pytest.raises(port.GraphSourceError) as refused:     # no pin (its pin was refused or never written)
        lines.ensure(row, PROJECT, repo.group, line, head)
    assert refused.value.details["reason"] == "line_pin_missing"
    flow.pins[2] = "other"                                   # the number is another card's
    with pytest.raises(port.GraphSourceError) as refused:
        lines.ensure(row, PROJECT, repo.group, line, head)
    assert refused.value.details["reason"] == "line_pin_conflict"
    assert repo.git("for-each-ref", "refs/heads/group_*") == ""   # nothing made
    assert not (flow.storage / "src" / "proj" / "group_02").exists()


# -- the merge queue is the line (completion criterion: lines never hold each other) ----------------------------------

def _queued(flow, monkeypatch, specs, waits=()):
    """Approved attempts in attempt order (``specs``: ``(node, line number or None for a record before lines)``),
    pending, with a stub ``integrate`` that merges at once except the nodes in ``waits`` (they stay pending). Returns
    ``(attempt by node, the nodes asked in order)``."""
    repo = flow.repo
    items, nodes = {}, {}
    for at, (node, number) in enumerate(specs):
        item = repo.new(node)
        row = workspace.attempt(item.attempt)
        fields = {} if number is None else {"line_no": number}
        if number and number > 1:
            fields["line_branch"] = "group_%02d" % number
        workspace._event(row, "worktree", **fields)
        run_store._affected("UPDATE graph_node_attempts SET integration_status = 'pending', created_at = ? "
                            "WHERE attempt_id = ?", [f"2026-01-01T00:00:0{at}.000Z", item.attempt])
        items[item.attempt], nodes[node] = node, item.attempt
    monkeypatch.setattr(run_store, "active_run", lambda _flow: run_store.run_by_id("run"))
    monkeypatch.setattr(result_merge, "reclaim_integrating", lambda *_a, **_k: None)
    monkeypatch.setattr(result_merge, "_closed_conflicts", lambda _flow: set())
    monkeypatch.setattr(result_merge, "_end_hold", lambda *_a, **_k: None)

    def guard(_flow, body):                                  # a failed one asked again goes pending first (``_set``)
        with flow.repo.db.transaction():
            return body()
    monkeypatch.setattr(result_merge, "with_flow_guard", guard)
    monkeypatch.setattr(result_merge, "_note", lambda *_a, **_k: None)
    seen = []

    def integrate(attempt_id):
        seen.append(items[attempt_id])
        if items[attempt_id] in waits:
            return result_merge.PENDING                          # this merge still waits (G busy, ...)
        run_store._affected("UPDATE graph_node_attempts SET integration_status = 'integrated', "
                            "integration_reason = NULL WHERE attempt_id = ?", [attempt_id])
        return result_merge.INTEGRATED
    monkeypatch.setattr(result_merge, "integrate", integrate)
    return nodes, seen


def _integration(attempt_id):
    row = workspace.attempt(attempt_id)
    return row["integration_status"], row["integration_reason"]


def test_the_drain_holds_a_line_behind_its_waiting_merge_and_never_another_line(flow, monkeypatch):
    _nodes, seen = _queued(flow, monkeypatch, (("l2a", 2), ("l2b", 2), ("l1", 1), ("legacy", None)), waits={"l2a"})
    result_merge.retry(GROUP)
    # pass 1: l2b waits behind l2a; line 1 and the legacy attempt go on. pass 2: only l2a is asked again.
    assert seen == ["l2a", "l1", "legacy", "l2a"]


@pytest.mark.parametrize("earlier, failed", [
    (("conflict", result_merge.CONFLICT_DEFERRED), True),    # a conflict kept with no session: never asked again
    (("conflict", "merge_session:7"), True),                  # a conflict kept as the group's session
    (("failed", "verification_failed"), False),               # a failed one a pending-only drain (an approval) leaves
    (("integrating", None), True),                            # one another integration holds
])
def test_a_line_keeps_its_order_behind_an_earlier_merge_the_pass_does_not_ask(flow, monkeypatch, earlier, failed):
    nodes, seen = _queued(flow, monkeypatch, (("l2a", 2), ("l2b", 2), ("l1", 1), ("l3", 3)), waits={"l2a"})
    run_store._affected("UPDATE graph_node_attempts SET integration_status = ?, integration_reason = ? "
                        "WHERE attempt_id = ?", [*earlier, nodes["l2a"]])
    result_merge.retry(GROUP, failed=failed)
    # the first pass does not ask l2a and it is not done: l2b of its line waits; line 1 and line 3 go on. (The pass
    # that follows a merge asks failed ones too: a failed l2a is asked then and still waits.)
    assert seen[:2] == ["l1", "l3"] and "l2b" not in seen
    assert seen[2:] == (["l2a"] if earlier[0] == "failed" else [])
    assert _integration(nodes["l2b"]) == ("pending", None)
    assert _integration(nodes["l2a"]) == (("pending", "retry") if earlier[0] == "failed" else earlier)
    # once l2a is done (merged, its conflict resolved), the line goes on in order
    seen.clear()
    run_store._affected("UPDATE graph_node_attempts SET integration_status = 'integrated', integration_reason = NULL "
                        "WHERE attempt_id = ?", [nodes["l2a"]])
    result_merge.retry(GROUP, failed=False)
    assert seen == ["l2b"] and _integration(nodes["l2b"])[0] == "integrated"


def test_a_failed_merge_asked_again_goes_first_and_its_line_follows_in_the_same_drain(flow, monkeypatch):
    nodes, seen = _queued(flow, monkeypatch, (("l2a", 2), ("l2b", 2), ("l1", 1)))
    run_store._affected("UPDATE graph_node_attempts SET integration_status = 'failed', "
                        "integration_reason = 'git_error' WHERE attempt_id = ?", [nodes["l2a"]])
    result_merge.retry(GROUP, failed=True)      # a command's drain asks the failed ones again
    assert seen == ["l2a", "l2b", "l1"]


def test_a_session_of_one_line_never_holds_a_clean_merge_into_another():
    line2 = {"kind": result_merge.SESSION_KIND, "context": json.dumps({"branch": "group", "line_branch": "group_02"})}
    line1 = {"kind": result_merge.SESSION_KIND, "context": json.dumps({"branch": "group"})}
    unknown = {"kind": result_merge.SESSION_KIND, "context": "{}"}
    other_kind = {"kind": "merge", "context": json.dumps({"branch": "group"})}
    assert not result_merge._session_blocks(None, "group")
    assert not result_merge._session_blocks(line2, "group") and result_merge._session_blocks(line2, "group_02")
    assert result_merge._session_blocks(line1, "group") and not result_merge._session_blocks(line1, "group_02")
    assert result_merge._session_blocks(unknown, "group_02") and result_merge._session_blocks(other_kind, "group_02")
    assert result_merge._session_blocks(line2, None)


def test_a_merge_into_line_one_goes_on_while_line_two_has_a_session_and_line_two_waits(flow):
    repo = flow.repo
    flow.edges(("a", "b"), ("a", "c"))
    a = repo.new("a")
    _done(a, prepare(a), "a.txt")
    c, b = repo.new("c"), repo.new("b")
    root_c, root_b = prepare(c), prepare(b)
    _done(c, root_c, "c.txt")
    b_result = _done(b, root_b, "b.txt")
    flow.sessions[0] = {"kind": result_merge.SESSION_KIND,
                        "context": json.dumps({"branch": "group", "line_branch": "group_02", "node_key": "x"})}
    assert _merge(c) == (result_merge.PENDING, "session_busy")
    status, _m = _merge(b)
    assert status == result_merge.INTEGRATED and _holds(repo, b_result, "group")


# -- the conflict screen works in the line's worktree ----------------------------------------------------------------

def test_a_line_session_resolves_in_the_line_worktree_and_a_foreign_branch_is_refused(monkeypatch, tmp_path):
    from flowgate.delivery.gate.merge import conflict
    from flowgate.delivery.gate.merge import review as gs
    monkeypatch.setattr(gs, "_project_name", lambda _project: "proj")
    monkeypatch.setattr(gs, "src_root", lambda name, branch: tmp_path / name / branch)
    state = {"branch": "flowgate_v02test_0116"}

    def session(context):
        return {"kind": "graph_attempt_merge", "context": json.dumps(context)}
    assert conflict._line_session_root(session({"branch": state["branch"]}), state, "p") is None
    assert conflict._line_session_root(session({"line_branch": "flowgate_v02test_0116_02"}), state, "p") == \
        tmp_path / "proj" / "flowgate_v02test_0116_02"
    for foreign in ("flowgate_v02test_0115_02", "flowgate_v02test_0116_2", "flowgate_v02test_0116_01",
                    "flowgate_v02test_0116/../x"):
        with pytest.raises(GitServiceError):
            conflict._line_session_root(session({"line_branch": foreign}), state, "p")


# -- unmerged lines at the run's end (completion criterion: the server tells it) and closing ---------------------------

def test_an_unmerged_line_is_told_at_the_end_keeps_its_branch_and_closes_once_merged(flow):
    repo = flow.repo
    flow.edges(("a", "b"), ("a", "c"))
    a = repo.new("a")
    _done(a, prepare(a), "a.txt")
    c = repo.new("c")
    c_result = _done(c, prepare(c), "c.txt")
    assert _merge(c)[0] == result_merge.INTEGRATED
    line_root = flow.storage / "src" / "proj" / "group_02"
    tip = repo.git("rev-parse", "group_02")
    found = lines.unmerged(PROJECT, GROUP)
    assert found == [{"line_no": 2, "suffix": "_02", "branch": "group_02", "head": tip, "worktree": True}]
    # still running: listed, not yet "left unmerged"
    assert lines.wire("run", GROUP) == {"unmerged_lines": found, "has_unmerged_lines": False}
    run_store._affected("UPDATE graph_runs SET status = 'completed' WHERE run_id = 'run'", [])
    assert lines.wire("run", GROUP)["has_unmerged_lines"] is True

    # the run's end: the line keeps its branch (the branch merge can take it) and loses its worktree
    assert lines.end_of_run(PROJECT, GROUP) == {"closed": [], "released": [2], "kept": []}
    assert not line_root.exists() and repo.git("rev-parse", "group_02") == tip
    assert lines.unmerged(PROJECT, GROUP)[0]["worktree"] is False

    # merged into the Flow branch later (as the branch merge does): nothing is told any more, and the line closes
    _commit_in(repo.group, "merge", "--no-ff", "-qm", "Merge line 2", "group_02")
    assert _holds(repo, c_result, "group") and lines.unmerged(PROJECT, GROUP) == []
    assert lines.wire("run", GROUP)["has_unmerged_lines"] is False
    assert lines.end_of_run(PROJECT, GROUP) == {"closed": [2], "released": [], "kept": []}
    assert repo.git("for-each-ref", "refs/heads/group_02") == ""


def test_a_run_end_that_found_the_group_busy_settles_the_line_once_the_lock_is_released(flow, monkeypatch):
    """The run's end finds G held elsewhere: the line keeps its worktree, and the branch merge refuses it
    (``external_worktree``). The next release of the Flow's G -- no later run, no command -- settles it, and the branch
    merge then takes the completed line as an ordinary branch."""
    from flowgate.delivery.gate.merge import review as gs
    from flowgate.delivery.gate.merge.branches import catalog
    from flowgate.infra.git.credentials import GitServiceError as Refused
    repo = flow.repo
    flow.edges(("a", "b"), ("a", "c"))
    a = repo.new("a")
    _done(a, prepare(a), "a.txt")
    c = repo.new("c")
    _done(c, prepare(c), "c.txt")
    assert _merge(c)[0] == result_merge.INTEGRATED
    line_root = flow.storage / "src" / "proj" / "group_02"
    tip = repo.git("rev-parse", "group_02")
    run_store._affected("UPDATE graph_runs SET status = 'idle' WHERE run_id = 'run'", [])
    monkeypatch.setattr(run_store, "current_run", lambda _flow: {"run_id": "run", "status": "idle",
                                                                  "idle_reason": "completed"})
    monkeypatch.setattr(gs.db_git, "list_states_of_project", lambda _p: [{"group_id": GROUP, "branch": "group"}])
    busy = {"G"}
    acquire = lines.locks.acquire

    def acquire_unless_busy(domain, project, **kw):
        if domain in busy:
            return SimpleNamespace(ok=False, lock_key=None)
        return acquire(domain, project, **kw)
    monkeypatch.setattr(lines.locks, "acquire", acquire_unless_busy)

    def branch_merge_source():
        catalog._validate_merge_branch(PROJECT, repo.group, "group_02", "source")

    assert lines.end_of_run(PROJECT, GROUP) == {"closed": [], "released": [], "kept": [2], "busy": True}
    assert line_root.is_dir() and lines._later == {GROUP: PROJECT}
    with pytest.raises(Refused) as refused:
        branch_merge_source()
    assert refused.value.code == "branch_merge_source_external_worktree"

    # a release of an M of another project, or of another Flow's G, leaves it
    result_merge.on_lock_released(SimpleNamespace(domain="M", project_id="other", group_id=None))
    result_merge.on_lock_released(SimpleNamespace(domain="G", project_id=PROJECT, group_id="p.default.2"))
    assert line_root.is_dir() and lines._later == {GROUP: PROJECT}
    # the holder lets G go: its release settles the line (no later run, no command)
    busy.clear()
    result_merge.on_lock_released(SimpleNamespace(domain="G", project_id=PROJECT, group_id=GROUP))
    assert not line_root.exists() and repo.git("rev-parse", "group_02") == tip and lines._later == {}
    branch_merge_source()                                    # an ordinary local branch now: the branch merge takes it
    assert lines.unmerged(PROJECT, GROUP)[0]["worktree"] is False


def test_the_server_start_settles_the_lines_of_every_completed_run(flow, monkeypatch):
    db = flow.repo.db
    db.db.execute("ALTER TABLE graph_runs ADD COLUMN active_group_id TEXT")     # idle_reason is there (151)
    db._execute("UPDATE graph_runs SET status = 'idle', idle_reason = 'completed', active_group_id = group_id")
    db._execute("INSERT INTO graph_runs(run_id, group_id, status, active_group_id) VALUES('run2', 'p.default.2', "
                "'running', 'p.default.2')")
    called = []
    monkeypatch.setattr(lines, "end_of_run", lambda project_id, flow_id: called.append((project_id, flow_id)))
    assert lines.recover() == [GROUP] and called == [(PROJECT, GROUP)]


def test_closing_a_line_keeps_a_branch_the_target_does_not_hold(flow):
    repo = flow.repo
    flow.edges(("a", "b"), ("a", "c"))
    c = repo.new("c")
    assert lines.reserve(workspace.attempt(c.attempt))
    lines.prepare(workspace.attempt(c.attempt), PROJECT, repo.group, repo.git("rev-parse", "HEAD"))
    line_root = flow.storage / "src" / "proj" / "group_02"
    _work(line_root, "side.txt")
    out = lines.close_line(PROJECT, GROUP, 2)
    assert out == {"closed": True, "worktree_removed": True, "branch_deleted": False, "reason": "not_contained"}
    assert repo.git("for-each-ref", "--format=%(refname:short)", "refs/heads/group_02") == "group_02"
    # a merged line worktree comes back for a later merge (reattach), on the same branch
    assert lines.reattach(PROJECT, GROUP, "group_02") == line_root and line_root.is_dir()


def test_the_group_slot_cleanup_takes_the_line_worktrees_and_only_merged_line_branches(flow, monkeypatch):
    from flowgate.infra.git.worktree import service as worktree_service
    repo = flow.repo
    base = repo.git("rev-parse", "HEAD")
    roots = {}
    for name in ("group_02", "group_03"):
        repo.git("branch", name, base)
        roots[name] = lines.attach(repo.group, flow.storage / "src" / "proj" / name, name)
        _work(roots[name], name + ".txt")
    _commit_in(repo.group, "merge", "--no-ff", "-qm", "Merge line 2", "group_02")
    worktree_service._cleanup_line_slots(repo.group, "proj", "group", force=False)
    assert not roots["group_02"].exists() and not roots["group_03"].exists()
    assert repo.git("for-each-ref", "--format=%(refname:short)", "refs/heads/group_*") == "group_03"
    worktree_service._cleanup_line_slots(repo.group, "proj", "group", force=True)   # a disposed group
    assert repo.git("for-each-ref", "refs/heads/group_*") == ""


def test_the_group_slot_cleanup_takes_the_fg_line_worktrees_beside_the_flow_worktree(flow):
    from flowgate.infra.git.worktree import service as worktree_service
    repo = flow.repo
    base = repo.git("rev-parse", "HEAD")
    flow_branch = "fg/flow/m/0001"
    repo.git("branch", flow_branch, base)
    flow_root = lines.attach(repo.group, flow.storage / "src" / "proj" / flow_branch, flow_branch)
    roots = {}
    for number in ("02", "03"):
        name = "fg/line/m/0001/" + number
        repo.git("branch", name, base)
        roots[name] = lines.attach(repo.group, flow.storage / "src" / "proj" / name, name)
        assert flow_root not in roots[name].parents
        _work(roots[name], number + ".txt")
    _commit_in(repo.group, "merge", "--no-ff", "-qm", "Merge line 2", "fg/line/m/0001/02")
    worktree_service._cleanup_line_slots(repo.group, "proj", flow_branch, force=False)
    assert not any(root.exists() for root in roots.values()) and flow_root.is_dir()
    assert repo.git("for-each-ref", "--format=%(refname:short)", "refs/heads/fg/line") == "fg/line/m/0001/03"
    worktree_service._cleanup_line_slots(repo.group, "proj", flow_branch, force=True)
    assert repo.git("for-each-ref", "refs/heads/fg/line") == ""


# -- wiring: the run read and the run's end ---------------------------------------------------------------------------

def test_the_run_read_carries_the_line_fields_and_a_node_read_does_not(monkeypatch):
    from flowgate.flow.graph.run.execution import scheduling, service as execution
    monkeypatch.setattr(scheduling, "wire", lambda run_id, flow_id, attempt_id=None: {"execution_limit": 4})
    told = {"unmerged_lines": [{"line_no": 2}], "has_unmerged_lines": True}
    monkeypatch.setattr(lines, "wire", lambda run_id, flow_id: told)
    assert execution._ACTIONS["execution_wire"]("run", GROUP) == {"execution_limit": 4, **told}
    assert execution._ACTIONS["execution_wire"]("run", GROUP, "") == {"execution_limit": 4}


def test_a_completed_run_queues_the_line_cleanup_after_its_commit(monkeypatch):
    from flowgate.flow.graph.run.execution import settle
    called = []
    monkeypatch.setattr(lines, "end_of_run", lambda project_id, flow_id: called.append((project_id, flow_id)))
    ctx = SimpleNamespace(flow_id=GROUP, project_id=PROJECT, jobs=[])
    settle._line_cleanup(ctx)
    assert len(ctx.jobs) == 1 and called == []          # nothing before the commit
    ctx.jobs[0]()
    assert called == [(PROJECT, GROUP)]
    settle._line_cleanup(SimpleNamespace(flow_id=GROUP))  # a context with no jobs queues nothing and never raises
