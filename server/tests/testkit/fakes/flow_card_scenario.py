"""Stand-ins for the test scenario store and its code case engine: a race lost to a concurrent call, the engine's
worktree and command, a refused evidence upload and the database dialect a read is written for."""
from contextlib import contextmanager

import pytest


@pytest.fixture
def scenario_engine(monkeypatch, tmp_path):
    """``scenario_engine(exit_code=0, status="PASS", refusal=None)``: the code case engine without a worktree. The
    prepare step and the command are stand-ins, the rest is real. ``refusal``: the prepare step refuses with it.
    Returns the list of case ids the command ran."""
    from flowgate.ai.invoke import spec_execution
    from flowgate.delivery.verify.runs import basis
    from flowgate.flow.card.scenario import executor

    def install(exit_code=0, status="PASS", refusal=None):
        calls = []

        def prepare(doc, job, cases):
            if refusal:
                raise ValueError(refusal)
            scratch = tmp_path / ("scratch-" + job["run_id"])
            (scratch / "source").mkdir(parents=True)
            run_basis = {"basis_id": "b-" + job["run_id"], "manifest": [],
                         "binding": {"git_revision": "abc1234", "source_dirty": False},
                         "source": {"kind": basis.SOURCE_KIND, "content_fingerprint": "f",
                                    "exclusion_policy_version": "p"}}
            return run_basis, scratch / "source", scratch, {}

        def run_command(case, loc, root, scratch, active, *, submitted_by, source_identity):
            calls.append(case["case_id"])
            return {"case_id": case["case_id"], "status": status, "exit_code": exit_code, "duration_ms": 7,
                    "stderr_tail": "1 passed\n", "output_raw": b"1 passed\n", "actual": f"exit {exit_code}"}

        monkeypatch.setattr(executor, "_prepare", prepare)
        monkeypatch.setattr(spec_execution.ExistingRunnerAdapter, "run_command", staticmethod(run_command))
        return calls

    return install


@pytest.fixture
def refused_evidence_upload(monkeypatch):
    """Every attachment upload fails as storage that is unavailable."""
    from flowgate.workspace.document.attachments import flow

    def refused(*args, **kwargs):
        raise RuntimeError("storage unavailable")

    monkeypatch.setattr(flow, "upload", refused)


@pytest.fixture
def failing_attachment_rows(monkeypatch):
    """``with failing_attachment_rows():`` a new attachment's file is written but its row cannot be stored."""
    from flowgate.workspace.document.attachments import flow

    def refused(**values):
        raise RuntimeError("database unavailable")

    @contextmanager
    def failing():
        with monkeypatch.context() as patch:
            patch.setattr(flow, "registry_insert", refused)
            yield

    return failing


@pytest.fixture
def scenario_unseen(monkeypatch):
    """``with scenario_unseen():`` a card's scenario reads as missing, as for a call that read before a concurrent
    call committed it."""
    from flowgate.delivery.verify.repository import scenario_store

    @contextmanager
    def unseen():
        with monkeypatch.context() as patch:
            patch.setattr(scenario_store, "get_scenario_for_card", lambda flow_id, node_key: None)
            yield

    return unseen


@pytest.fixture
def scenario_race(monkeypatch):
    """``with scenario_race(table, winner):`` another transaction stores ``winner`` and commits between the caller's
    first read and its own INSERT, and plain reads keep replaying the caller's earlier snapshot (MySQL REPEATABLE
    READ): they no longer see the winner's key, only a current read does."""
    from flowgate.delivery.verify.repository import scenario_store as db

    @contextmanager
    def lost(table, winner):
        insert, plain_one = db._insert, db._one
        stale = {
            "test_scenarios": "test_scenarios.flow_id = :flow_id_1 AND test_scenarios.node_key = :node_key_1",
            "test_case_runs": "test_case_runs.case_id = :case_id_1 "
                              "AND test_case_runs.idempotency_key = :idempotency_key_1"}[table]

        def insert_after_the_winner(name, row, savepoint):
            if name == table:
                assert insert(name, winner, savepoint + "_w")
            return insert(name, row, savepoint)

        with monkeypatch.context() as patch:
            patch.setattr(db, "_insert", insert_after_the_winner)
            patch.setattr(db, "_one", lambda statement: None if stale in str(statement) else plain_one(statement))
            yield

    return lost


@pytest.fixture
def dialect_reads(monkeypatch, store):
    """``with dialect_reads(engine) as seen:`` the store speaks ``engine`` and records the SQL of each single-row
    read instead of running it."""
    from flowgate.infra.db import connection

    @contextmanager
    def reads(engine):
        seen = []
        with monkeypatch.context() as patch:
            patch.setattr(connection.FlowGateStore, "dialect", property(lambda self: engine))
            patch.setattr(store, "_fetch_one", lambda sql, params=None: seen.append(sql))
            yield seen

    return reads


@pytest.fixture
def scenario_sources(monkeypatch, tmp_path):
    """The sources a scenario case is measured on, without git: ``sources = scenario_sources()`` gives
    ``sources.fingerprints`` (``{"group": "f1", "attempt": "f1", "commit": "f1"}``: what the Group worktree, a card
    attempt's tree and the commit an ended card attempt left hold now; None: that source cannot be measured),
    ``sources.bind(token_id, attempt_id)``, which puts a card token in a card attempt whose tree is
    ``fingerprints["attempt"]``, and ``sources.end(attempt_id)``: the attempt ended, so its tree is refused
    (``attempt_not_active``) and it is judged on the commit it left (``fingerprints["commit"]``). The attempt's record
    says so too (``graph_source_hooks.attempt_status``: ``active`` once bound, ``ended`` once ended), and
    ``sources.card["status"]`` is the scenario card's (``graph_source_hooks.card_status``; None: never opened).
    ``sources.repository["found"] = False``: the Group repository an ended attempt's commit is read in cannot be
    found, so ``judged_source`` of an ended attempt raises (``repository_missing``).
    ``sources.stop(attempt_id, heir=None)``: the attempt is invalidated, so its tree is refused; ``heir`` is the
    attempt that carries the card on (``graph_source_hooks.succeeding_attempt``), prepared once it is bound.
    The records and the handlers that resolve a tree are stand-ins; which attempt a run is judged on
    (``graph_source_hooks.judged_source`` / ``attempt_status``) is real."""
    from types import SimpleNamespace

    from flowgate.ai.source import source_fingerprint
    from flowgate.delivery.verify.runs import basis
    from flowgate.flow.graph.ports import graph_source_hooks

    fingerprints = {"group": "f1", "attempt": "f1", "commit": "f1"}
    bound: dict = {}
    ended: set = set()
    stopped: dict = {}
    card: dict = {"status": None}
    repository: dict = {"found": True}
    tree = tmp_path / "attempt-tree"
    tree.mkdir()
    group = tmp_path / "group-tree"

    def case_live(doc, cases, *, memo=False, source=None):
        fingerprint = fingerprints["group" if source is None or source == group else (
            "commit" if isinstance(source, source_fingerprint.CommitTree) else "attempt")]
        if fingerprint is None:
            raise basis.BasisUnverifiable("revision_unavailable")
        out = {}
        for case in cases:
            identity = {"basis_version": basis.BASIS_VERSION, "case_definition": case["definition"],
                        "source": {"kind": basis.SOURCE_KIND, "content_fingerprint": fingerprint,
                                   "exclusion_policy_version": "p"}, "test_assets": {}, "execution_profile": None}
            out[case["definition"]["case_id"]] = {
                "basis_id": basis.canonical_hash(identity), **identity, "manifest": [],
                "probe": {"source_revision": "rev-" + fingerprint, "source_dirty": False}}
        return out

    def attempt(token):
        return bound.get((token or {}).get("token_id"))

    def source_root(token, **kwargs):
        found = attempt(token)
        if found in ended or found in stopped:
            raise graph_source_hooks.GraphSourceError("graph_worktree_unavailable", attempt_id=found,
                                                      reason="attempt_not_active")
        return tree if found else None

    def recorded_status(attempt_id):
        if attempt_id in stopped:
            return "invalidated"
        return "ended" if attempt_id in ended else "active" if attempt_id in bound.values() else None

    def succeeding_attempt(attempt_id):
        heir = stopped.get(attempt_id)
        return heir and {"attempt_id": heir, "status": "ended" if heir in ended else "active",
                         "prepared": heir in bound.values()}

    def stop(attempt_id, heir=None):
        stopped[attempt_id] = heir

    def judged_handler(found, *, ended_only=False, **kwargs):
        if found in stopped:
            raise graph_source_hooks.GraphSourceError("graph_worktree_unavailable", attempt_id=found,
                                                      reason="attempt_not_active")
        if found in ended:
            if not repository["found"]:
                raise graph_source_hooks.GraphSourceError("graph_worktree_unavailable", attempt_id=found,
                                                          reason="repository_missing")
            return source_fingerprint.CommitTree(repo=tree, commit="c-" + found, tmp_root=tree.parent / "flow-tmp")
        return tree if found and not ended_only else None

    monkeypatch.setattr(basis, "case_live", case_live)
    monkeypatch.setattr(graph_source_hooks, "binding", attempt)
    monkeypatch.setattr(graph_source_hooks, "source_root", source_root)
    monkeypatch.setattr(graph_source_hooks, "_judged_handler", judged_handler)
    monkeypatch.setattr(graph_source_hooks, "_stopped_handler", lambda attempt_id, **kwargs: group)
    monkeypatch.setattr(graph_source_hooks, "attempt_scope", lambda token, **kwargs: (
        {"attempt_id": attempt(token), "root": tree, "input_commit": "c0", "input_source": None}
        if attempt(token) else None))
    monkeypatch.setattr(graph_source_hooks, "_recorded_status", recorded_status)
    monkeypatch.setattr(graph_source_hooks, "succeeding_attempt", succeeding_attempt)
    monkeypatch.setattr(graph_source_hooks, "card_status", lambda flow_id, node_key: card["status"])
    return lambda: SimpleNamespace(fingerprints=fingerprints, bind=bound.__setitem__, end=ended.add, stop=stop,
                                   card=card, repository=repository)


def _git_in(root):
    """``git(*args)`` run in ``root``: its output, stripped; a failure raises."""
    import subprocess

    def git(*args):
        return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()

    return git


def _module_limits(monkeypatch):
    """The source limits are the module's own: no saved System setting is read."""
    from flowgate.ai.source import source_fingerprint

    monkeypatch.setattr(source_fingerprint, "measure_seconds", lambda: 60)
    monkeypatch.setattr(source_fingerprint, "max_files", lambda: source_fingerprint.MAX_FILES)
    monkeypatch.setattr(source_fingerprint, "max_total_bytes", lambda: source_fingerprint.MAX_TOTAL_BYTES)


def _checkout(tmp_path):
    """``(root, git)``: a clone -- a real checkout, its files written by Git under the process umask -- of a repository
    with one commit: ``server/app/main.py``, ``tests/test_a.py`` and ``run.sh``, which Git records executable
    (100755). Nothing on disk is given a mode by hand."""
    seed = tmp_path / "seed"
    (seed / "server" / "app").mkdir(parents=True)
    (seed / "server" / "app" / "main.py").write_text("print('a')\n", encoding="utf-8")
    (seed / "tests").mkdir()
    (seed / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n", encoding="utf-8")
    (seed / "run.sh").write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    root = (tmp_path / "repo").resolve()
    for where, args in ((seed, ("init", "-q")), (seed, ("add", "-A")), (seed, ("update-index", "--chmod=+x", "run.sh")),
                        (seed, ("-c", "user.email=test@example.invalid", "-c", "user.name=test", "commit", "-q",
                                "-m", "one")),
                        (tmp_path, ("clone", "-q", str(seed), str(root)))):
        _git_in(where)(*args)
    git = _git_in(root)
    for key, value in (("user.email", "test@example.invalid"), ("user.name", "test"), ("core.autocrlf", "false")):
        git("config", key, value)
    return root, git


@pytest.fixture
def checkout_umask():
    """The umask ``commit_sources`` checks its repository out under and its test measures under: None keeps the
    process's. A test parametrizes it (``0o077``) to check a restrictive one."""
    return None


@pytest.fixture
def commit_sources(monkeypatch, tmp_path, checkout_umask):
    """The commit an ended card attempt left, on a real repository: ``root, git = commit_sources`` -- a clean checkout
    (``_checkout``, under ``checkout_umask``, which stays set for the test) and ``git(*args)`` run in it. The source
    limits are the module's own and every card token is the one a run of TS ``ts-1`` in Group ``g-1`` was made with
    (``tokens.get_by_id``)."""
    import os

    from flowgate.account.identity.repository import tokens
    from flowgate.ai.source import source_fingerprint

    _module_limits(monkeypatch)
    monkeypatch.setattr(tokens, "get_by_id", lambda token_id: {"token_id": token_id, "doc_ref": "ts-1",
                                                               "group_id": "g-1"})
    source_fingerprint.forget()
    previous = None if checkout_umask is None else os.umask(checkout_umask)
    try:
        yield _checkout(tmp_path)
    finally:
        if previous is not None:
            os.umask(previous)
        source_fingerprint.forget()


@pytest.fixture
def measure_limit(monkeypatch, commit_sources):
    """``measure_limit(seconds)``: a measurement of ``commit_sources`` may take that long from then on."""
    from flowgate.ai.source import source_fingerprint

    return lambda seconds: monkeypatch.setattr(source_fingerprint, "measure_seconds", lambda: seconds)


@pytest.fixture
def git_timeouts(monkeypatch):
    """The seconds each git command of a source measurement was given, in order; the commands run as they are."""
    from flowgate.ai.source import source_fingerprint

    seen = []
    run_git = source_fingerprint.git_service._run_git

    def recorded(args, **kwargs):
        seen.append(kwargs["timeout"])
        return run_git(args, **kwargs)

    monkeypatch.setattr(source_fingerprint.git_service, "_run_git", recorded)
    return seen


@pytest.fixture
def attempt_hooks(monkeypatch, commit_sources):
    """``hooks = attempt_hooks``: ``commit_sources``'s checkout is the Group worktree of every TS (``basis.worktree``)
    and ``hooks.judged`` stands in for ``graph_source_hooks.judged_source``, also installed there: a card token's
    attempt source is ``hooks.source`` -- a ``Path`` while the attempt is active, a ``CommitTree`` once it ended (None:
    an unmapped token). Asked ``ended_only``, an attempt that did not end is None. ``hooks.asked`` lists each call's
    ``ended_only``."""
    from types import SimpleNamespace

    from flowgate.ai.source import source_fingerprint
    from flowgate.delivery.verify.runs import basis
    from flowgate.flow.graph.ports import graph_source_hooks

    root, _git = commit_sources
    hooks = SimpleNamespace(source=None, asked=[])

    def judged(token, *, ended_only=False, **kwargs):
        hooks.asked.append(ended_only)
        if ended_only and not isinstance(hooks.source, source_fingerprint.CommitTree):
            return None
        return hooks.source

    hooks.judged = judged
    monkeypatch.setattr(basis, "worktree", lambda doc: root)
    monkeypatch.setattr(graph_source_hooks, "judged_source", judged)
    return hooks


@pytest.fixture
def scenario_repo_sources(monkeypatch, tmp_path):
    """The sources of a scenario case on real repositories, nothing measured or remembered beforehand:
    ``sources = scenario_repo_sources()`` -- ``sources.group`` (a clean checkout, ``_checkout``) is the Group worktree
    (``basis.worktree``); ``sources.attempt(attempt_id)`` checks a card attempt's own tree out of it (``git worktree
    add``, as a card attempt's is) and returns it, ``sources.bind(token_id, attempt_id)`` puts a card token in it and
    ``sources.end(attempt_id, commit)`` ends the attempt on the commit it left: its tree is refused from then on
    (``attempt_not_active``), it is judged on that commit (``CommitTree`` in the Group's repository) and its record
    says it ended (``graph_source_hooks.attempt_status``).
    ``sources.card``: the scenario card's record (``status``: ``graph_source_hooks.card_status``; ``ended_at``: when it
    ended, None while it did not; ``lines``: the line branch of each card that has one, by its node key).
    ``sources.git(path, *args)`` runs git in a checkout. The attempt hooks are stand-ins; scanning, hashing, the memos
    and the verdicts are real."""
    from types import SimpleNamespace

    from flowgate.ai.source import source_fingerprint
    from flowgate.delivery.verify.runs import basis
    from flowgate.flow.graph.ports import graph_source_hooks

    _module_limits(monkeypatch)
    source_fingerprint.forget()
    group, _git = _checkout(tmp_path)
    trees: dict = {}
    bound: dict = {}
    ended: dict = {}
    card: dict = {"status": None, "ended_at": None, "lines": {}}

    def git(path, *args):
        return _git_in(path)(*args)

    def attempt(attempt_id):
        trees[attempt_id] = tree = (tmp_path / ("attempt-" + attempt_id)).resolve()
        git(group, "worktree", "add", "-q", "--detach", str(tree), "HEAD")
        return tree

    def attempt_of(token):
        return bound.get((token or {}).get("token_id"))

    def source_root(token, **kwargs):
        found = attempt_of(token)
        if found in ended:
            raise graph_source_hooks.GraphSourceError("graph_worktree_unavailable", attempt_id=found,
                                                      reason="attempt_not_active")
        return trees[found] if found else None

    def judged_source(token, *, ended_only=False, **kwargs):
        found = attempt_of(token)
        if found in ended:
            return source_fingerprint.CommitTree(repo=group, commit=ended[found], tmp_root=group.parent / "flow-tmp")
        return trees[found] if found and not ended_only else None

    monkeypatch.setattr(basis, "worktree", lambda doc: group)
    monkeypatch.setattr(graph_source_hooks, "binding", attempt_of)
    monkeypatch.setattr(graph_source_hooks, "source_root", source_root)
    monkeypatch.setattr(graph_source_hooks, "judged_source", judged_source)
    monkeypatch.setattr(graph_source_hooks, "attempt_scope", lambda token, **kwargs: (
        {"attempt_id": attempt_of(token), "root": source_root(token), "input_commit": git(group, "rev-parse", "HEAD"),
         "input_source": None} if attempt_of(token) else None))
    monkeypatch.setattr(graph_source_hooks, "attempt_status", lambda attempt_id: (
        "ended" if attempt_id in ended else "active" if attempt_id in trees else None))
    monkeypatch.setattr(graph_source_hooks, "card_status", lambda flow_id, node_key: card["status"])
    monkeypatch.setattr(graph_source_hooks, "card_ended_at", lambda flow_id, node_key, at: (
        card["ended_at"] is not None and at > card["ended_at"]))
    monkeypatch.setattr(graph_source_hooks, "card_line", lambda flow_id, node_key: card["lines"].get(node_key))
    yield lambda: SimpleNamespace(group=group, git=git, attempt=attempt, bind=bound.__setitem__,
                                  end=ended.__setitem__, card=card)
    source_fingerprint.forget()


@pytest.fixture
def scenario_queue(monkeypatch, tmp_path):
    """``queue = scenario_queue(dirs=("server",), exit_code=0)``: the code case engine with a real run root holding
    ``dirs`` and the command queue as a stand-in that records each command (``queue`` lists ``(argv, cwd)``); the
    pytest call, the folder checks and the results are real."""
    from types import SimpleNamespace

    from flowgate.ai.invoke import spec_execution
    from flowgate.delivery.verify.runs import basis
    from flowgate.flow.card.scenario import executor

    def install(dirs=("server",), exit_code=0, output="1 passed\n"):
        seen = []

        def prepare(doc, job, cases):
            scratch = tmp_path / ("scratch-" + job["run_id"])
            for folder in dirs:
                (scratch / "source" / folder).mkdir(parents=True, exist_ok=True)
            (scratch / "source").mkdir(parents=True, exist_ok=True)
            run_basis = {"basis_id": "b-" + job["run_id"], "manifest": [],
                         "binding": {"git_revision": "abc1234", "source_dirty": False},
                         "source": {"kind": basis.SOURCE_KIND, "content_fingerprint": "f",
                                    "exclusion_policy_version": "p"}}
            return run_basis, scratch / "source", scratch, {}

        def queued(argv, cwd, env_ref, timeout, active):
            seen.append((list(argv), cwd))
            return SimpleNamespace(refusal=None, spawn_failed=False, unfinished=False, timed_out=False,
                                   cancelled=False, error_code=None, stdout_tail=output, stderr_tail="",
                                   exit_code=exit_code, duration_ms=5)

        monkeypatch.setattr(executor, "_prepare", prepare)
        monkeypatch.setattr(spec_execution, "_queued_case", queued)
        return seen

    return install


@pytest.fixture
def scenario_evidence_limit(monkeypatch):
    """``scenario_evidence_limit(n)``: the card's evidence limit (``max_test_evidence_per_card``) is ``n``."""
    from flowgate.workspace.document.attachments import flow

    def install(limit):
        effective = flow.request_settings.effective
        monkeypatch.setattr(flow.request_settings, "effective",
                            lambda project_id: {**effective(project_id), flow.EVIDENCE_LIMIT_KEY: limit})

    return install


@pytest.fixture
def scenario_concurrent(monkeypatch):
    """``with scenario_concurrent(call) as other:`` while the caller's request stores its first run, ``call()`` runs
    as a second request in another thread (it is given time to reach the point where it waits); ``other`` holds what
    it returned (``result``) or raised (``error``) once the block ends."""
    import threading
    import time

    from flowgate.delivery.verify.repository import scenario_store

    @contextmanager
    def concurrent(call):
        other: dict = {}
        insert = scenario_store.insert_run
        started: list = []

        def run_other():
            try:
                other["result"] = call()
            except Exception as exc:  # noqa: BLE001 -- the test reads the refusal
                other["error"] = exc

        def insert_while_another_comes(*args, **kwargs):
            if not started:
                thread = threading.Thread(target=run_other, daemon=True)
                started.append(thread)
                thread.start()
                time.sleep(0.3)
            return insert(*args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(scenario_store, "insert_run", insert_while_another_comes)
            yield other
        for thread in started:
            thread.join(10)

    return concurrent
