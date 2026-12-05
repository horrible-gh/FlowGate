"""F116-4: the join card's run (requirement 3.3 / 3.7).

Reuses the F116-3 line harness (the 0061 attempt-workspace harness: SQLite ledger, real linked Git worktrees, real
``workspace.prepare``; the Flow branch is the harness repository's ``group`` branch, line 2 is ``group_02``). The cards
before the join card run through their real approvals and the Flow's real drain (``_engine``). The join card is opened
as the run opens it -- its attempt (``run_store.open_attempt``), then its executor's port (``join.open_join``) and the
drain job it queues -- and goes through the real ``request`` -> ``retry`` -> ``integrate`` -> ``join.integrate`` ->
``git merge --no-ff`` -> ``join.finish`` -> ``lines.close_line``. A conflict opens the session through the stubbed
``conflict.open_tr_conflict_session`` (the real merge left in flight in the group worktree), the person's resolution is
the commit the conflict screen makes, and its close goes through the real ``result_merge.session_closed``. One test
(``screen``) keeps the session in the real session table instead (a migrated SQLite: ``open_tr_conflict_session``,
the screen's lookup, its conflicts / resolve / review / approve routes, ``commit_tr_conflict`` and the close notice
of ``db_git.close_session``). Stubbed as in F116-3: the run events, the run context and the decision's application
(the node made done, its attempt ended).
"""
import json
import sqlite3
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

# the harness first: it imports the execution package in the order the server does
from test_graph_attempt_workspaces_0061 import PROJECT, GROUP, harness, repo, prepare, _commit_in  # noqa: F401
from test_graph_line_branches_f116_3 import flow, _engine, _holds, _parents, _write  # noqa: F401
# imported before any fixture patches ``run_apply``: it binds ``load_context`` by name (the 0061 harness's own caution)
from flowgate.delivery.gate.decisions import engine_access as _gate_engine_access  # noqa: F401,E402
from flowgate.flow.graph.engine.nodes import dispatch as node_dispatch
from flowgate.flow.graph.model import frontier
from flowgate.flow.graph.run.execution import lines, settle, workspace
from flowgate.flow.graph.run.result import join, merge as result_merge
from flowgate.flow.graph.store import run_store
from flowgate.delivery.gate.repository import git_integration as session_table

# the real lookup of the group's open session, read before any fixture stubs it (the F116-3 ``flow`` does)
_REAL_OPEN_SESSION = session_table.get_open_session_by_group


def _definition(edges, joins=("j",), gates=()):
    keys = list(dict.fromkeys(k for edge in edges for k in edge))
    kind = {**{k: "gate" for k in gates}, **{k: "join" for k in joins}}
    return {"nodes": [{"node_key": k, "node_type": kind.get(k, "document"),
                       "doc_type": None if k in kind else "T"} for k in keys],
            "edges": [{"edge_id": f"{s}-{t}", "source": s, "target": t} for s, t in edges]}


# a -> b continues line 1, a -> c is line 2; both lines meet in the join card j (line 1), which goes on to e
EDGES = (("a", "b"), ("a", "c"), ("b", "j"), ("c", "j"), ("j", "e"))


def _join_engine(flow, monkeypatch):
    """``_engine`` (the cards' approvals and the drain) with the join card's end: its decision is the frontier's real
    ``join_merged`` resolution on the node run, applied as ``apply_decision`` does (done, attempt ended)."""
    approve = _engine(flow, monkeypatch)
    from flowgate.flow.graph.engine.run import apply as run_apply
    seen = SimpleNamespace(events=[], notes=[])

    def resolve(_rev, _state, event, _pol):
        seen.events.append(event.kind)
        row = next(r for r in run_store.node_runs("run") if r["node_key"] == event.node)
        to = frontier.local_transition(row["status"], event.kind)
        return SimpleNamespace(ignored=to is None, event=event, to=to)
    monkeypatch.setattr(result_merge, "resolve", resolve)

    def apply_decision(ctx, d, note=None):
        seen.notes.append(note)
        approve.done.append(d.event.node)
        run_store._affected("UPDATE graph_node_runs SET status = 'done' WHERE run_id = ? AND node_key = ?",
                            [ctx.run_id, d.event.node])
        run_store._affected("UPDATE graph_node_attempts SET status = 'ended', active_node_key = NULL "
                            "WHERE run_id = ? AND node_key = ? AND status = 'active'", [ctx.run_id, d.event.node])
    monkeypatch.setattr(run_apply, "apply_decision", apply_decision)
    approve.seen = seen
    return approve


def _lines_done(flow, approve, b_file=("b.txt", "b"), c_file=("c.txt", "c")):
    """a, then b (line 1) and c (line 2) worked and approved; returns their attempts."""
    repo = flow.repo
    a = repo.new("a")
    prepare(a)
    _write(a, "a.txt")
    approve(a)
    c, b = repo.new("c"), repo.new("b")
    prepare(c)
    prepare(b)
    for item, (name, text) in ((b, b_file), (c, c_file)):
        root = workspace.location(workspace.attempt(item.attempt), PROJECT)[1]
        (root / name).write_text(text, encoding="utf-8")
    approve(c, b)
    assert workspace.attempt(c.attempt)["integration_status"] == "integrated"
    return a, b, c


def _open_join(monkeypatch, key="j"):
    """The run opens the join card: its node run and attempt, then its executor (``dispatch_join`` -> the port
    ``join_open``, in the opening's guard) and, after the commit, the drain job it queued."""
    monkeypatch.setattr(node_dispatch.card_completion_ports, "human_dispatch", lambda _ctx, _key: False)
    db = run_store.get_store()
    db._execute("INSERT INTO graph_node_runs(run_id,node_key,status) VALUES('run',?,'open')", [key])
    attempt = run_store.open_attempt("run", key, 1)
    ctx = SimpleNamespace(run_id="run", flow_id=GROUP, jobs=[], node_rows={key: {"node_key": key,
                                                                                  "node_type": "join"}})
    with db.transaction():
        assert node_dispatch.dispatch(ctx, key) is None                 # nothing handed out: no token, no AI
    assert workspace.attempt(attempt)["integration_status"] == "pending"
    assert workspace.attempt(attempt)["integration_reason"] == join.JOIN_REASON
    assert len(ctx.jobs) == 1, "the opening asks the Flow's drain after its commit"
    return attempt, ctx.jobs


def _node(key):
    return next(r for r in run_store.node_runs("run") if r["node_key"] == key)


# -- completion criterion 1: the join card merges _02 into line 1 with --no-ff and closes _02 (integration) -----------

def test_a_join_card_merges_line_two_into_line_one_with_no_ff_and_closes_the_line(flow, monkeypatch):
    repo = flow.repo
    approve = _join_engine(flow, monkeypatch)
    flow.definition = _definition(EDGES)
    line_root = flow.storage / "src" / "proj" / "group_02"
    _a, _b, c = _lines_done(flow, approve)
    c_result = workspace.attempt(c.attempt)["result_commit"]
    line_tip = repo.git("rev-parse", "group_02")
    line_one = repo.git("rev-parse", "group")
    assert not _holds(repo, c_result, "group") and line_root.is_dir()

    attempt, jobs = _open_join(monkeypatch)
    assert join.is_join(workspace.attempt(attempt))
    for job in jobs:
        job()                                      # the real drain: request -> retry -> integrate -> join

    head = repo.git("rev-parse", "group")
    assert approve.done[-1] == "j" and approve.seen.events.count("join_merged") == 1
    # _02's change is on line 1 through a --no-ff merge commit of the line branch
    assert _holds(repo, c_result, "group") and (repo.group / "c.txt").read_text(encoding="utf-8") == "c"
    assert _parents(repo, head) == [line_one, line_tip]
    assert repo.git("log", "-1", "--format=%s", head) == "Merge line branch 'group_02' into group"
    assert "FlowGate-Join-Line: 2" in repo.git("log", "-1", "--format=%b", head)
    # the line is closed: its worktree removed and its branch (held by line 1) deleted
    assert not line_root.exists()
    assert repo.git("branch", "--list", "group_02") == ""
    assert lines.unmerged(PROJECT, GROUP) == []
    row = workspace.attempt(attempt)
    assert (row["integration_status"], row["status"]) == ("integrated", "ended")
    assert row["result_commit"] == row["integrated_commit"] == head
    assert approve.seen.notes[-1]["payload"]["join"]["lines"] == [2]

    # the card after the join starts from the merged lines (one input), never merges them again in its own tree
    e = repo.new("e")
    prepare(e)
    assert workspace.attempt(e.attempt)["input_commit"] == head
    assert workspace.attempt(e.attempt)["input_source"] == "predecessors"


# -- completion criterion 2: a conflict opens the session and stops; its resolution goes on (integration) -------------

@pytest.fixture
def sessions(flow, monkeypatch):
    """The group's session table: ``open_tr_conflict_session`` keeps the real merge in flight as session 41."""
    state = SimpleNamespace(rows={}, opened=[])

    def open_session(cancel, *, kind, group_id, target_sha, subject, body, extra_context, **_kw):
        assert workspace.git._rev_parse(cancel["wt_path"], "MERGE_HEAD") == target_sha   # the merge stays in flight
        session = {"merge_id": 41, "group_id": group_id, "status": "open", "kind": kind,
                   "context": {"subject": subject, "body": body, "branch": "group", **extra_context}}
        state.rows[41] = session
        state.opened.append(session)
        flow.sessions[0] = session                    # the group's one open session
        return session
    monkeypatch.setattr(join.conflict, "open_tr_conflict_session", open_session)
    monkeypatch.setattr(result_merge.db_git, "get_session", lambda merge_id: state.rows.get(merge_id))

    def close(status):
        state.rows[41] = {**state.rows[41], "status": status}
        flow.sessions[0] = None
    state.close = close
    from flowgate.flow.card.merge import auto_resolve
    monkeypatch.setattr(auto_resolve, "start", lambda *_a, **_k: pytest.fail("a join card starts no AI resolution"))
    return state


def _screen_commit(repo, sessions):
    """The conflict screen's commit (``commit_tr_conflict``): the session's subject and body, ending the merge."""
    context = sessions.rows[41]["context"]
    repo.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit",
             "-m", context["subject"], "-m", context["body"])


def test_a_conflict_stops_the_join_in_a_session_and_its_resolution_goes_on(flow, monkeypatch, sessions):
    repo = flow.repo
    approve = _join_engine(flow, monkeypatch)
    flow.definition = _definition(EDGES)
    _a, _b, c = _lines_done(flow, approve, ("value.txt", "line one"), ("value.txt", "line two"))
    line_tip = repo.git("rev-parse", "group_02")
    line_one = repo.git("rev-parse", "group")

    attempt, jobs = _open_join(monkeypatch)
    for job in jobs:
        job()

    # it stops: the session is open on the group worktree, the card stays open, nothing started from HEAD
    assert "j" not in approve.done
    row = workspace.attempt(attempt)
    assert (row["integration_status"], row["integration_reason"]) == ("conflict", "merge_session:41")
    assert row["result_commit"] == line_tip
    context = sessions.opened[0]["context"]
    assert sessions.opened[0]["kind"] == result_merge.SESSION_KIND
    assert (context["attempt_id"], context["node_key"], context["result_commit"]) == (attempt, "j", line_tip)
    assert (context["join_line"], context["join_branch"], context["auto_resolve_requested"]) == (2, "group_02", False)
    assert "line_branch" not in context                                   # line 1: the group worktree
    assert repo.git("rev-parse", "MERGE_HEAD") == line_tip
    assert repo.git("rev-parse", "HEAD") == line_one
    assert _node("j")["status"] == "open"
    rows = run_store.node_runs("run")
    ctx = SimpleNamespace(node_rows={"j": {"node_type": "join"}}, flow_id=GROUP, run_id="run")
    assert not settle._failed(ctx, _node("j")) and not settle._needs_intervention(ctx, _node("j")), rows
    assert result_merge.held("run")                                    # the run waits: merge_conflict, not error

    # the person resolves on the conflict screen: its commit ends the merge and closes the session
    (repo.group / "value.txt").write_text("line one and two", encoding="utf-8")
    repo.git("add", "value.txt")
    _screen_commit(repo, sessions)
    sessions.close("done")
    result_merge.session_closed(GROUP, 41)

    head = repo.git("rev-parse", "group")
    assert approve.done[-1] == "j"
    assert _parents(repo, head) == [line_one, line_tip]
    assert (repo.group / "value.txt").read_text(encoding="utf-8") == "line one and two"
    assert _holds(repo, workspace.attempt(c.attempt)["result_commit"], "group")
    assert repo.git("branch", "--list", "group_02") == ""                  # the merged line is closed
    row = workspace.attempt(attempt)
    assert (row["integration_status"], row["status"], row["result_commit"]) == ("integrated", "ended", head)


def test_an_aborted_join_session_fails_the_join_and_keeps_line_one_as_it_was(flow, monkeypatch, sessions):
    repo = flow.repo
    approve = _join_engine(flow, monkeypatch)
    flow.definition = _definition(EDGES)
    _lines_done(flow, approve, ("value.txt", "line one"), ("value.txt", "line two"))
    line_one = repo.git("rev-parse", "group")
    attempt, jobs = _open_join(monkeypatch)
    for job in jobs:
        job()
    repo.git("merge", "--abort")
    sessions.close("aborted")
    result_merge.session_closed(GROUP, 41)
    row = workspace.attempt(attempt)
    assert (row["integration_status"], row["integration_reason"]) == ("failed", "conflict_aborted")
    assert _node("j")["status"] == "open" and "j" not in approve.done
    assert repo.git("rev-parse", "group") == line_one
    assert repo.git("rev-parse", "group_02")                               # the line stays for the next try


def test_a_line_merged_by_its_session_leaves_the_next_line_to_the_drain(flow, monkeypatch, sessions):
    """Three lines into one join card: line 2 conflicts and is resolved; line 3 is merged by the drain right after."""
    repo = flow.repo
    approve = _join_engine(flow, monkeypatch)
    flow.definition = _definition((("a", "b"), ("a", "c"), ("a", "d"), ("b", "j"), ("c", "j"), ("d", "j")))
    a = repo.new("a")
    prepare(a)
    _write(a, "a.txt")
    approve(a)
    c, d, b = repo.new("c"), repo.new("d"), repo.new("b")
    for item, name, text in ((c, "value.txt", "two"), (d, "d.txt", "d"), (b, "value.txt", "one")):
        prepare(item)
        (workspace.location(workspace.attempt(item.attempt), PROJECT)[1] / name).write_text(text, encoding="utf-8")
    approve(c, d, b)
    assert repo.git("rev-parse", "group_03")
    attempt, jobs = _open_join(monkeypatch)
    for job in jobs:
        job()
    assert sessions.opened[0]["context"]["join_line"] == 2 and "j" not in approve.done
    (repo.group / "value.txt").write_text("one two", encoding="utf-8")
    repo.git("add", "value.txt")
    _screen_commit(repo, sessions)
    sessions.close("done")
    result_merge.session_closed(GROUP, 41)
    assert approve.done[-1] == "j"
    assert (repo.group / "d.txt").exists() and repo.git("branch", "--list", "group_0*") == ""
    merges = repo.git("log", "--merges", "--format=%s", "-2", "group").splitlines()
    assert merges == ["Merge line branch 'group_03' into group", "Merge line branch 'group_02' into group"]
    assert workspace.attempt(attempt)["integration_status"] == "integrated"


def test_a_join_card_on_a_line_with_no_branch_yet_makes_it_at_the_line_start_and_merges_the_other_line(flow,
                                                                                                         monkeypatch):
    """The join card goes on with line 2, whose only card so far is a confirm card (no worktree, so no branch yet);
    line 3 has its result branch. The join card's line branch is made at the line's start (the branching card's
    result, what line 2's first worktree card would have started from), pinned with the line's first card, and line 3
    is merged into it with --no-ff; the card after the join goes on from it on line 2."""
    repo = flow.repo
    approve = _join_engine(flow, monkeypatch)
    flow.definition = _definition((("a", "b"), ("a", "c"), ("a", "d"), ("c", "j"), ("d", "j"), ("j", "e")),
                                  gates=("c",))
    line_two = flow.storage / "src" / "proj" / "group_02"
    a = repo.new("a")
    prepare(a)
    _write(a, "a.txt")
    approve(a)
    a_result = workspace.attempt(a.attempt)["result_commit"]
    d = repo.new("d")
    prepare(d)
    _write(d, "d.txt")
    approve(d)
    run_store.get_store()._execute("INSERT INTO graph_node_runs(run_id,node_key,status) VALUES('run','c','done')")
    line_three = repo.git("rev-parse", "group_03")
    assert repo.git("branch", "--list", "group_02") == "" and not line_two.exists()

    attempt, jobs = _open_join(monkeypatch)
    for job in jobs:
        job()

    row = workspace.attempt(attempt)
    assert (row["integration_status"], row["status"]) == ("integrated", "ended"), row
    assert approve.done[-1] == "j"
    head = repo.git("rev-parse", "group_02")
    # line 2's branch made at the line's start, line 3 merged into it with --no-ff, in line 2's own worktree
    assert _parents(repo, head) == [a_result, line_three]
    assert repo.git("log", "-1", "--format=%s", head) == "Merge line branch 'group_03' into group_02"
    assert (line_two / "d.txt").read_text(encoding="utf-8") == "d.txt"
    assert flow.pins[2] == "c"                                   # pinned with the line's first card
    assert repo.git("branch", "--list", "group_03") == ""        # line 3 closed: held by line 2
    assert row["result_commit"] == row["integrated_commit"] == head
    assert approve.seen.notes[-1]["payload"]["join"]["lines"] == [3]
    assert not _holds(repo, head, "group")                       # line 1 untouched: line 2 is merged later
    # the card after the join starts from the merged line 2
    e = repo.new("e")
    prepare(e)
    assert workspace.attempt(e.attempt)["input_commit"] == head
    assert workspace._mode(workspace.attempt(e.attempt))["line_branch"] == "group_02"


class _SessionStore:
    """The migrated SQLite of the session table (the 0332 suites' minimal store contract)."""

    def __init__(self, path):
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")

    def _execute(self, sql, params=None):
        self._conn.execute(sql, params or [])
        self._conn.commit()

    def _execute_affected(self, sql, params=None):
        cur = self._conn.execute(sql, params or [])
        self._conn.commit()
        return cur.rowcount

    def _fetch_one(self, sql, params=None):
        row = self._conn.execute(sql, params or []).fetchone()
        return dict(row) if row else None

    def _fetch_all(self, sql, params=None):
        return [dict(r) for r in self._conn.execute(sql, params or []).fetchall()]

    @contextmanager
    def transaction(self):
        yield self


_SCREEN_SEED = f"""
INSERT OR IGNORE INTO projects(project_id, project_name, is_active, created_at, updated_at)
    VALUES('{PROJECT}', 'P', 1, datetime('now'), datetime('now'));
INSERT OR IGNORE INTO groups(group_id, project_id, module, title, status, created_at, updated_at)
    VALUES('{GROUP}', '{PROJECT}', 'default', 'join card', 'OPEN', datetime('now'), datetime('now'));
INSERT OR IGNORE INTO group_git_state(group_id, project_id, branch, worktree_registered, status, created_at, updated_at)
    VALUES('{GROUP}', '{PROJECT}', 'group', 1, 'waiting', datetime('now'), datetime('now'));
"""


@pytest.fixture
def screen(flow, monkeypatch, migrated_sqlite_db):
    """The real session table (every migration applied) under the real session code and the conflict screen's routes:
    the session row written by ``open_tr_conflict_session``, read by the screen, resolved, approved and closed by
    ``commit_tr_conflict``, whose close notice (``db_git.on_session_closed``) reaches ``result_merge``. Stubbed: the
    route's permission check, G and the session's workspace lock (the lock manager is stubbed in this harness). The
    harness's document write gate is a no-op context; the screen's resolved file goes through its ``paths`` write, so
    the gate runs that write here as the product gate does (as the plain-card regression test below)."""
    from contextlib import nullcontext
    from flowgate.flow.graph.ports import card_document_ports as ports
    from flowgate.infra.db import connection as db_connection
    from flowgate.delivery.gate import git_routes
    from flowgate.delivery.gate.merge import conflict as conflict_code
    from flowgate.delivery.gate.publish import branch_merge
    from flowgate.flow.card.merge import auto_resolve
    store = _SessionStore(migrated_sqlite_db("graph_join_card_f116_4.db", seed_sql=_SCREEN_SEED))
    monkeypatch.setattr(db_connection, "STORE", store)
    monkeypatch.setattr(session_table, "get_open_session_by_group", _REAL_OPEN_SESSION)
    monkeypatch.setattr(session_table, "_close_listeners", [result_merge.on_session_closed])
    monkeypatch.setattr(conflict_code, "_acquire_group_lock", lambda *_a, **_k: ("ctx", "G"))
    monkeypatch.setattr(conflict_code, "_release_group_lock", lambda _lock: None)
    monkeypatch.setattr(branch_merge, "session_lock", lambda *_a, **_k: (None, []))
    monkeypatch.setattr(branch_merge, "session_unlock", lambda *_a, **_k: None)
    monkeypatch.setattr(git_routes, "_check_group_permission", lambda *_a, **_k: None)
    monkeypatch.setattr(auto_resolve, "start", lambda *_a, **_k: pytest.fail("a join card starts no AI resolution"))
    monkeypatch.setitem(ports._handlers, ports.DOCUMENT_WRITE_GATE,
                        lambda operation, *args, **_kw: args[1]() if operation == "paths" else nullcontext())
    yield git_routes
    store._conn.close()


def _answer(response):
    assert isinstance(response, dict), getattr(response, "body", response)
    return response


def test_a_join_conflict_shown_resolved_and_approved_on_the_screen_goes_on_to_the_next_card(flow, monkeypatch,
                                                                                         screen):
    from flowgate.delivery.report.commit import commit as tr_commit_service
    repo = flow.repo
    approve = _join_engine(flow, monkeypatch)
    flow.definition = _definition(EDGES)
    _lines_done(flow, approve, ("value.txt", "line one"), ("value.txt", "line two"))
    line_tip = repo.git("rev-parse", "group_02")
    line_one = repo.git("rev-parse", "group")
    attempt, jobs = _open_join(monkeypatch)
    for job in jobs:
        job()

    # the session row is stored and the screen finds it as the group's conflict
    parked = tr_commit_service.conflict_session(GROUP)
    assert parked and parked["kind"] == result_merge.SESSION_KIND and parked["files"] == ["value.txt"]
    merge_id = parked["merge_id"]
    stored = session_table.session_context(session_table.get_session(merge_id))
    assert (stored["attempt_id"], stored["join_line"], stored["join_branch"]) == (attempt, 2, "group_02")
    row = workspace.attempt(attempt)
    assert (row["integration_status"], row["integration_reason"]) == ("conflict", f"merge_session:{merge_id}")
    assert "j" not in approve.done and repo.git("rev-parse", "MERGE_HEAD") == line_tip
    user = {"user_id": "u-person"}
    listed = _answer(screen.get_merge_conflicts(GROUP, merge_id, user=user))
    assert "value.txt" in json.dumps(listed, default=str)

    # the person's choice on the screen (both sides kept), then the review and its approval
    body = screen.ResolveBodyHuman(files=[screen.ResolveFile(path="value.txt", content="line one\nline two\n")],
                                   complete=True)
    _answer(screen.post_merge_resolve(GROUP, merge_id, body, user=user))
    assert session_table.get_session(merge_id)["status"] == "open" and "j" not in approve.done   # not committed yet
    review = _answer(screen.get_merge_review(GROUP, merge_id, user=user))["result"]
    assert review["can_approve"] and review["review_fingerprint"]
    approved = _answer(screen.post_merge_review_approve(
        GROUP, merge_id, screen.ApproveBody(attempt_id=str(uuid.uuid4()),
                                            review_fingerprint=review["review_fingerprint"]), user=user))
    assert approved["result"]["status"] == "committed", approved

    # the close notice of the session table goes on with the join: done, the line closed, the next card from it
    assert session_table.get_session(merge_id)["status"] == "done"
    head = repo.git("rev-parse", "group")
    assert approve.done[-1] == "j"
    assert _parents(repo, head) == [line_one, line_tip]
    assert repo.git("log", "-1", "--format=%s", head) == "Merge line branch 'group_02' into group"
    committed = repo.git("show", f"{head}:value.txt")            # the screen's resolution is what was committed
    assert "line one" in committed and "line two" in committed and "<<<<<<<" not in committed, committed
    assert repo.git("status", "--porcelain") == "", (repo.git("status", "--porcelain"),
                                                     (repo.group / "value.txt").read_text(encoding="utf-8"))
    assert repo.git("branch", "--list", "group_02") == ""
    row = workspace.attempt(attempt)
    assert (row["integration_status"], row["status"], row["result_commit"]) == ("integrated", "ended", head)
    e = repo.new("e")
    prepare(e)
    assert workspace.attempt(e.attempt)["input_commit"] == head


# -- completion criterion 3: without git the join card hands each line's result documents on ---------------------------

def test_without_git_the_join_card_ends_once_its_lines_did_and_hands_their_documents_on(flow, monkeypatch):
    approve = _join_engine(flow, monkeypatch)
    flow.repo.enabled = False                                   # document-only: no worktree, no branch
    flow.definition = _definition(EDGES + (("g", "e"),), joins=("j",))
    db = run_store.get_store()
    db._execute("ALTER TABLE graph_runs ADD COLUMN revision_no INTEGER DEFAULT 1")
    for key, doc in (("a", "doc-a"), ("b", "doc-b"), ("c", "doc-c"), ("g", "doc-g")):
        db._execute("INSERT INTO graph_node_runs(run_id,node_key,status,result_doc_id) VALUES('run',?,'done',?)",
                    [key, doc])
    attempt, jobs = _open_join(monkeypatch)
    for job in jobs:
        job()
    assert approve.done == ["j"]
    row = workspace.attempt(attempt)
    assert (row["integration_status"], row["result_commit"]) == ("integrated", None)
    assert approve.seen.notes[-1]["payload"]["join"]["documents"] == ["doc-b", "doc-c"]
    assert flow.repo.git("branch", "--list", "group_0*") == ""
    # the next card is handed both lines' reports (and nothing for a card after no join card)
    assert join.handed_documents("run", "e") == ["doc-b", "doc-c"]
    assert join.handed_documents("run", "b") == []


def test_a_join_after_a_confirm_card_or_a_join_hands_the_documents_before_them():
    preds = {"j": ["g", "x"], "g": ["b"], "x": ["c", "d"]}
    assert join._collect(preds, {"b": "doc-b", "c": "doc-c", "d": "doc-d"}, "j") == ["doc-b", "doc-c", "doc-d"]


def test_after_a_join_the_test_execution_start_hands_the_lines_documents_in_its_mention(flow, monkeypatch):
    """The real AI start (``start_ai_invoke``) of a card's test execution stage (TS / TSR) right after a git-less join
    card: the join hook (``join_documents``) is asked through the real port and the lines' result documents are in
    the test-run mention's reference section. Stubbed around it: the token, its mapping, the document reads, the
    card's material sections and the AI run (``start_run`` calls the start's own ``issue_builder``)."""
    from flowgate.delivery.verify.runs import service as test_run_service
    from flowgate.flow.card.documents import lines as card_lines
    from flowgate.flow.graph.engine.nodes import ai_node_starter as starter
    from flowgate.flow.graph.ports import card_settings_ports
    flow.repo.enabled = False
    flow.definition = _definition(EDGES)
    db = run_store.get_store()
    db._execute("ALTER TABLE graph_runs ADD COLUMN revision_no INTEGER DEFAULT 1")
    for key, doc in (("a", "doc-a"), ("b", "doc-b"), ("c", "doc-c"), ("j", None)):
        db._execute("INSERT INTO graph_node_runs(run_id,node_key,status,result_doc_id) VALUES('run',?,'done',?)",
                    [key, doc])
    ts = {"doc_id": "doc-ts", "type_code": "TS", "project_id": PROJECT, "group_id": GROUP, "title": "TS"}
    monkeypatch.setattr(starter.db_documents, "get_by_id", lambda doc_id: {"doc_id": doc_id} if doc_id else None)
    monkeypatch.setattr(card_lines, "line_document", lambda *_a, **_k: {"document": ts})
    monkeypatch.setattr(card_lines, "brief_text", lambda *_a, **_k: "")
    monkeypatch.setattr(test_run_service, "_read_doc_content_or_empty", lambda _doc: "")
    monkeypatch.setattr(test_run_service.test_spec_service, "parse_spec", lambda _text: {"cases": []})
    monkeypatch.setattr(starter, "api_base_url", lambda _user=None: "https://fg.test/api/v1")
    monkeypatch.setattr(starter.token_service, "issue",
                        lambda **_k: {"token_id": "tok", "raw_token": "raw", "scratch_dir": "scratch"})
    monkeypatch.setattr(starter, "_map_if_open", lambda *_a: False)
    monkeypatch.setattr(starter.ai_start_precheck, "node_mention", lambda text, *_a, **_k: text)
    monkeypatch.setattr(starter.card_memo_hooks, "prepend_memo_section", lambda text, *_a, **_k: text)
    monkeypatch.setattr(card_settings_ports, "upstream_notice", lambda _job: "")
    monkeypatch.setattr(starter.ai_invoke_service, "start_run", lambda **kw: kw["issue_builder"]("air-1"))

    def start(node):
        return starter.start_ai_invoke({
            "flow_id": GROUP, "run_id": "run", "node_key": node, "project_id": PROJECT, "doc_ref": "doc-root",
            "doc_type": "TS", "result_doc_type": "TSR", "stage": "result", "issued_to": "u-person", "locale": "en",
            "node": {"node_key": node, "node_type": "document", "doc_type": "TS"}})["mention"]

    base = "https://fg.test/api/v1/document/"
    assert (f"## Reference documents\n---\nGET {base}doc-ts\nGET {base}doc-b\nGET {base}doc-c\n\n"
            in start("e"))                                       # after the join card: the TS, then both lines' reports
    plain = start("b")                                           # after no join card: as before
    assert f"## Reference document\n---\nGET {base}doc-ts\n\n" in plain and "doc-c" not in plain


# -- completion criterion 4: a Flow drawn before the rule runs as before (regression) --------------------------------

def test_a_plain_card_taking_two_lines_still_merges_its_inputs_and_records_a_conflict(flow, monkeypatch):
    # the owner marker's rewrite after a conflicting input merge (``workspace._write_marker``) goes through the
    # document write gate; the harness gate is a no-op context, so it runs the write here as the product gate does
    from contextlib import nullcontext
    from flowgate.flow.graph.ports import card_document_ports as ports
    monkeypatch.setitem(ports._handlers, ports.DOCUMENT_WRITE_GATE,
                        lambda operation, *args, **_kw: args[1]() if operation == "paths" else nullcontext())
    repo = flow.repo
    approve = _join_engine(flow, monkeypatch)
    flow.definition = _definition((("a", "b"), ("a", "c"), ("b", "p"), ("c", "p")), joins=())
    _lines_done(flow, approve, ("value.txt", "line one"), ("value.txt", "line two"))
    line_one = repo.git("rev-parse", "group")
    p = repo.new("p")
    assert not join.is_join(workspace.attempt(p.attempt))
    prepare(p)
    # as before: its inputs conflict, it starts from its own line (the Flow branch) and the conflict is recorded
    assert workspace.attempt(p.attempt)["input_commit"] == line_one
    events = [json.loads(e["payload_json"]) for e in run_store.get_store()._fetch_all(
        "SELECT payload_json FROM graph_run_events WHERE run_id = 'run' AND reason = 'join_input_conflict'")]
    assert [e["node_key"] for e in events] == ["p"]
    assert workspace.attempt(p.attempt)["integration_status"] in (None, "none")


# -- the parts ---------------------------------------------------------------------------------------------------------

def test_the_join_merged_event_makes_an_open_join_card_done_as_an_approval():
    assert "join_merged" in frontier.NODE_EVENTS
    assert frontier.local_transition("open", "join_merged") == "done"
    assert frontier.local_transition("review", "join_merged") is None
    assert frontier._OUTCOME["join_merged"] == "approved"
    state = frontier.RunState("running", {"j": frontier.NodeRun("j", "open")})
    assert frontier.transition_doc(state, state.node("j"), frontier.RunEvent("join_merged", "j")) is None


def test_the_join_executor_hands_nothing_out_and_asks_the_port(monkeypatch):
    calls = []
    monkeypatch.setattr(node_dispatch.graph_execution_hooks, "call", lambda action, *a, **k: calls.append(action))
    monkeypatch.setattr(node_dispatch.card_completion_ports, "human_dispatch", lambda _ctx, _key: False)
    ctx = SimpleNamespace(node_rows={"j": {"node_key": "j", "node_type": "join"}})
    assert node_dispatch.dispatch(ctx, "j") is None
    assert calls == ["join_open"]


def test_an_open_join_card_is_no_failed_dispatch_and_no_persons_wait():
    ctx = SimpleNamespace(node_rows={"j": {"node_type": "join"}, "g": {"node_type": "gate"}}, flow_id=GROUP)
    row = {"node_key": "j", "status": "open", "dispatch_token_issued": None, "dispatch_error_code": None}
    assert settle._join_card(ctx, "j") and not settle._join_card(ctx, "g")
    assert settle._intervention_kind(ctx, row) is None
    assert not settle._failed(ctx, row) and not settle._needs_intervention(ctx, row)


def test_opening_a_join_card_twice_requests_its_merge_once(harness):
    attempt = run_store.open_attempt("run", "j", 1)
    ctx = SimpleNamespace(run_id="run", flow_id=GROUP, jobs=[])
    join.open_join(ctx, {"node_key": "j"})
    join.open_join(ctx, {"node_key": "j"})
    assert len(ctx.jobs) == 1
    assert workspace.attempt(attempt)["integration_status"] == "pending"


# -- v02test.0150: a join card is never done while a predecessor's result is outside its branch ----------------------

def _unmerged_result(repo, item, tmp_path, name="late.txt"):
    """The card's result left on no branch (its merge never reached its line): a commit on the card's input that only
    its attempt records as its result, with no integration."""
    row = workspace.attempt(item.attempt)
    side = tmp_path / "side"
    repo.git("worktree", "add", "--detach", str(side), row["input_commit"])
    (side / name).write_text(name, encoding="utf-8")
    _commit_in(side, "add", "-A")
    _commit_in(side, "commit", "-qm", "feat: unmerged " + row["node_key"])
    sha = workspace.git._rev_parse(side, "HEAD")
    repo.git("worktree", "remove", "--force", str(side))
    run_store._affected("UPDATE graph_node_attempts SET result_commit = ?, integrated_commit = NULL, "
                        "integration_status = NULL WHERE attempt_id = ?", [sha, item.attempt])
    assert not _holds(repo, sha, "group") and not _holds(repo, sha, "group_02")
    return sha


def test_a_join_card_merges_a_result_no_line_branch_holds_by_its_commit(flow, monkeypatch, tmp_path):
    repo = flow.repo
    approve = _join_engine(flow, monkeypatch)
    flow.definition = _definition(EDGES)
    _a, b, c = _lines_done(flow, approve)
    c_result = workspace.attempt(c.attempt)["result_commit"]
    stray = _unmerged_result(repo, b, tmp_path)

    attempt, jobs = _open_join(monkeypatch)
    assert [(number, name) for number, name, _tip in join.remaining(join.target(workspace.attempt(attempt)),
                                                                    workspace.attempt(attempt))] \
        == [(2, "group_02"), (join.RESULT_LINE, "b")]
    for job in jobs:
        job()

    head = repo.git("rev-parse", "group")
    row = workspace.attempt(attempt)
    assert (row["integration_status"], row["status"]) == ("integrated", "ended"), row
    assert approve.done[-1] == "j" and row["result_commit"] == head
    # line 2 first, then the result no branch held, by its commit: both are on the join card's branch
    assert _holds(repo, c_result, "group") and _holds(repo, stray, "group")
    assert (repo.group / "late.txt").read_text(encoding="utf-8") == "late.txt"
    assert _parents(repo, head)[1] == stray
    assert repo.git("log", "-1", "--format=%s", head) == "Merge result of card 'b' into group"
    assert "FlowGate-Join-Node: b" in repo.git("log", "-1", "--format=%b", head)
    assert join.missing(row, join.target(row)) == []


def test_a_join_card_whose_branch_misses_a_result_at_its_end_fails_and_is_not_done(flow, monkeypatch, tmp_path):
    repo = flow.repo
    approve = _join_engine(flow, monkeypatch)
    flow.definition = _definition(EDGES)
    _a, b, _c = _lines_done(flow, approve)
    stray = _unmerged_result(repo, b, tmp_path)
    line_one = repo.git("rev-parse", "group")
    # the merge list comes back empty (as it did when only line branches were looked at): the end still checks
    monkeypatch.setattr(join, "remaining", lambda _found, _row=None: [])

    attempt, jobs = _open_join(monkeypatch)
    for job in jobs:
        job()

    row = workspace.attempt(attempt)
    assert (row["integration_status"], row["integration_reason"]) == ("failed", join.INPUT_MISSING), row
    assert row["status"] == "active" and _node("j")["status"] == "open" and "j" not in approve.done
    assert "join_merged" not in approve.seen.events
    assert stray in [sha for _key, _attempt, sha in join.missing(row, join.target(row))]
    assert repo.git("rev-parse", "group") == line_one
