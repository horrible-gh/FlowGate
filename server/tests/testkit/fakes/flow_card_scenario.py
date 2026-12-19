"""Stand-ins for the test scenario store and its code case engine: a race lost to a concurrent call, the engine's
worktree and command, a refused evidence upload and the database dialect a read is written for."""
from contextlib import contextmanager

import pytest


@pytest.fixture
def scenario_engine(monkeypatch, tmp_path):
    """``scenario_engine(exit_code=0, status="PASS")``: the code case engine without a worktree. The prepare step
    and the command are stand-ins, the rest is real. Returns the list of case ids the command ran."""
    from flowgate.ai.invoke import spec_execution
    from flowgate.delivery.verify.runs import basis
    from flowgate.flow.card.scenario import executor

    def install(exit_code=0, status="PASS"):
        calls = []

        def prepare(doc, job, cases):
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
        stale = {"test_scenarios": "flow_id = ? AND node_key = ?",
                 "test_case_runs": "case_id = ? AND idempotency_key = ?"}[table]

        def insert_after_the_winner(name, row, savepoint):
            if name == table:
                assert insert(name, winner, savepoint + "_w")
            return insert(name, row, savepoint)

        with monkeypatch.context() as patch:
            patch.setattr(db, "_insert", insert_after_the_winner)
            patch.setattr(db, "_one", lambda sql, params: None if stale in sql else plain_one(sql, params))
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
    ``sources.fingerprints`` (``{"group": "f1", "attempt": "f1"}``: what the Group worktree and a card attempt's tree
    hold now; None: that source cannot be measured) and ``sources.bind(token_id, attempt_id)``, which puts a card
    token in a card attempt whose tree is ``fingerprints["attempt"]``."""
    from types import SimpleNamespace

    from flowgate.delivery.verify.runs import basis
    from flowgate.flow.graph.ports import graph_source_hooks

    fingerprints = {"group": "f1", "attempt": "f1"}
    bound: dict = {}
    tree = tmp_path / "attempt-tree"
    tree.mkdir()

    def case_live(doc, cases, *, memo=False, source=None):
        fingerprint = fingerprints["attempt" if source is not None else "group"]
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

    monkeypatch.setattr(basis, "case_live", case_live)
    monkeypatch.setattr(graph_source_hooks, "binding", attempt)
    monkeypatch.setattr(graph_source_hooks, "source_root",
                        lambda token, **kwargs: tree if attempt(token) else None)
    monkeypatch.setattr(graph_source_hooks, "attempt_scope", lambda token, **kwargs: (
        {"attempt_id": attempt(token), "root": tree, "input_commit": "c0", "input_source": None}
        if attempt(token) else None))
    return lambda: SimpleNamespace(fingerprints=fingerprints, bind=bound.__setitem__)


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
