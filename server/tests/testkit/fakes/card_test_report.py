"""Fakes for live test-report source measurement and completed AI execution."""
import time

import pytest

from flowgate.ai.roles import assignment_store
from flowgate.delivery.verify.runs import basis as test_basis
from flowgate.delivery.verify.runs import service as test_run_service
from flowgate.flow.card.completion import run_records
from flowgate.flow.card.settings.runtime import run_reads
from flowgate.flow.card.settings.stages import assignment as sa
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.run.execution import store as ledger
from flowgate.infra.db.connection import get_store

SOURCE_A = "basis-source-a"


@pytest.fixture
def source(monkeypatch):
    """The live source the gate measures: ``source["basis_id"]`` is the Basis it has now (``basis.run_live_state``)."""
    live = {"basis_id": SOURCE_A}
    monkeypatch.setattr(test_basis, "run_live_state", lambda doc, basis, cases=None, *, memo=False: {
        "live": {"basis_id": live["basis_id"]}, "state": None, "reasons": [], "no_worktree": False})
    return live


@pytest.fixture
def drop_memo(monkeypatch):
    """Call it to lose the measurement memo (a restart, an evicted cache): from then on the display path measures
    nothing (``basis.run_live_state``)."""
    def drop():
        monkeypatch.setattr(test_basis, "run_live_state", lambda doc, basis, cases=None, *, memo=False: {
            "live": None, "state": test_basis.UNCHECKED, "reasons": [], "no_worktree": False})
    return drop


AI_RUN = "aiv_test_execution_1"


def ai_result_stage(flow, run, monkeypatch):
    """The node open in its result stage with an AI writer whose run (``AI_RUN``) ended while the run works: the
    attempt's write execution for that stage, acquired by the AI run and ended; returns the run-end record ``finish``
    reads."""
    store = get_store()
    store._execute("UPDATE graph_node_runs SET status = 'open', stage = 'result' WHERE run_id = ? AND node_key = ?",
                   [run["run_id"], run["node_key"]])
    row = {"attempt_id": run["attempt_id"], "stage": sa.RESULT, "seq": 0, "run_id": run["run_id"],
           "group_id": flow["group_id"], "node_key": run["node_key"], "role": "execution", "actor": sa.AI,
           "provider_id": "prov_exec", "provider_name": "Execution AI", "source": "account_default",
           "decided_at": "2026-12-12T00:00:00.000+00:00", "stage_state": sa.ACTIVE}
    with_flow_guard(flow["group_id"], lambda: assignment_store.insert_if_absent(row))
    store._execute("UPDATE graph_stage_assignments SET actor = ?, stage_state = ?, provider_id = ? "
                   "WHERE attempt_id = ? AND stage = ? AND seq = 0",
                   [sa.AI, sa.ACTIVE, "prov_exec", run["attempt_id"], sa.RESULT])
    store._execute("UPDATE graph_runs SET status = 'running' WHERE run_id = ?", [run["run_id"]])     # the AI works
    for open_exec in store._fetch_all("SELECT exec_id FROM graph_attempt_runs WHERE attempt_id = ? "
                                      "AND status IN ('requested', 'running')", [run["attempt_id"]]) or []:
        store._execute("UPDATE graph_attempt_runs SET status = 'ended' WHERE exec_id = ?", [open_exec["exec_id"]])
    exec_id = ledger.request(run["attempt_id"], run["run_id"], "write", {"node_key": run["node_key"]},
                             assignment=(sa.RESULT, 0))
    ledger.end(exec_id, ledger.acquire(exec_id, AI_RUN))
    # the AI run's tokens map it to the card (``run_store.nodes_of_ai_runs``): the card's node definition
    node = run_reads.node_of_key(flow["group_id"], run["node_key"])
    monkeypatch.setattr(run_reads, "nodes_of_ai_run",
                        lambda flow_id, ai_run_id: [node] if ai_run_id == AI_RUN else [])
    return {"mode": "single", "document_review_loop": False, "end_reason": "exited",
            "stop_code": "report_server_generated", "group_id": flow["group_id"], "run_id": AI_RUN,
            "graph_exec_id": exec_id, "issued_to": None}


@pytest.fixture
def fail_tsr_gate(monkeypatch):
    monkeypatch.setattr(test_run_service, "tsr_gate_state", lambda doc: {
        "applies": True, "passed": False, "recorded": True, "overall": "FAIL", "run_id": "run-1"})


@pytest.fixture
def ts_gate_calls(monkeypatch):
    asked = []
    monkeypatch.setattr(run_records, "require_test_gate", lambda doc, locale="ko": asked.append(doc["doc_id"]))
    monkeypatch.setattr(run_records, "tsr_gate_state", lambda doc: pytest.fail("a TS has no TSR gate"))
    return asked


@pytest.fixture
def report_approval_asset_probe(monkeypatch):
    """Record asset checks and reject any test run admission during report approval."""
    from flowgate.ai.invoke import spec_execution

    def install():
        asked = []

        def missing_test_file(doc, selected):
            asked.append(doc["doc_id"])
            raise ValueError("automation_asset_missing: TC-002: tests/test_login_refusal.py")

        monkeypatch.setattr(spec_execution, "check_automation_assets", missing_test_file)
        monkeypatch.setattr(spec_execution, "admit_on_approval",
                            lambda *a, **k: pytest.fail("a person's ✓ on a test report admits no test run"))
        return asked

    return install


@pytest.fixture
def code_run_starts(monkeypatch):
    """The card bindings handed to ``ts_code_first.start_code_run``, recorded instead of admitting a server run."""
    from flowgate.flow.card.settings import ts_code_first

    started = []
    monkeypatch.setattr(ts_code_first, "start_code_run", started.append)
    return started


@pytest.fixture
def code_run_admissions(monkeypatch):
    """Stand in for ``spec_execution.admit``: ``install()`` records each admission as (doc_id, options);
    ``install(refusal)`` makes every admission raise ``refusal``."""
    from flowgate.ai.invoke import spec_execution

    def install(refusal=None):
        admitted = []

        def admit(doc_id, **options):
            if refusal is not None:
                raise refusal
            admitted.append((doc_id, options))

        monkeypatch.setattr(spec_execution, "admit", admit)
        return admitted

    return install

@pytest.fixture
def attempt_tree_preparations(monkeypatch):
    """Stand in for ``graph_source_hooks.prepare`` (a code run's attempt tree made before its admission):
    ``install()`` records each call as (token_id, options); ``install(refusal)`` makes every call raise ``refusal``.
    The project counts as Git-integrated (``spec_execution._git_enabled``), so a refusal reaches the token's answer."""
    from flowgate.ai.invoke import spec_execution
    from flowgate.flow.graph.ports import graph_source_hooks

    def install(refusal=None):
        prepared = []

        def prepare(token, **options):
            if refusal is not None:
                raise refusal
            prepared.append((token["token_id"], options))

        monkeypatch.setattr(graph_source_hooks, "prepare", prepare)
        monkeypatch.setattr(spec_execution, "_git_enabled", lambda project_id: True)
        return prepared

    return install


@pytest.fixture
def writer_requests(monkeypatch):
    """The result stage's AI write requests (their jobs), recorded instead of starting an AI; the report line counts as
    not written so the stage asks its writer."""
    asked = []
    monkeypatch.setattr(sa, "written_result", lambda *args, **kwargs: None)
    monkeypatch.setattr(sa, "_write_job", lambda *args, **kwargs: {"node_key": args[1]["node_key"]})
    monkeypatch.setattr(sa, "_request", lambda a, job: asked.append(job))
    return asked


@pytest.fixture
def code_runs_expected():
    """The code runs a card's opening expects (``ts_code_first.expect``) are in-process: a test starts and ends with
    none, so none is carried from one test to the next."""
    from flowgate.flow.card.settings import ts_code_first

    ts_code_first._expected.clear()
    yield
    ts_code_first._expected.clear()


@pytest.fixture
def unreadable_code_runs(monkeypatch):
    """The test runs bound to a card cannot be read (``ts_code_first.bound_running``)."""
    from flowgate.flow.card.settings import ts_code_first

    def broken(_key):
        raise RuntimeError("store down")

    monkeypatch.setattr(ts_code_first.test_runs, "list_active_with_meta", broken)


@pytest.fixture
def overdue_marks():
    """``leave(flow_id, run_id, node_key)`` leaves one in-process mark of each kind past its time (an expected code run,
    the run's hand-off, the card's hand-off) and returns a call that answers the marks there are now."""
    from flowgate.flow.card.settings import ts_code_first
    from flowgate.flow.card.settings.review import stage_base

    kinds = (ts_code_first._expected, ledger._handoffs, stage_base._handoffs)
    before = [dict(marks) for marks in kinds]

    def leave(flow_id, run_id, node_key):
        past = time.monotonic() - 1
        ts_code_first._expected[(run_id, node_key, "att_overdue")] = past
        ledger._handoffs["gx_overdue"] = (run_id, past)
        stage_base._handoffs[(flow_id, node_key)] = ("aiv_overdue", past)
        return lambda: [dict(marks) for marks in kinds]

    yield leave
    for marks, rows in zip(kinds, before):
        marks.clear()
        marks.update(rows)


@pytest.fixture
def graph_settlements(monkeypatch):
    """The card side's judgements of the Graph run again (``run_reads.settle_graph_run``), recorded instead of made:
    ``install(run_id)`` records each as (flow_id, whether a code run still keeps ``run_id`` working at that moment)."""
    from flowgate.flow.card.settings import ts_code_first

    def install(run_id):
        settled = []
        monkeypatch.setattr(run_reads, "settle_graph_run",
                            lambda flow_id: settled.append((flow_id, ts_code_first.working(run_id))))
        return settled

    return install


@pytest.fixture
def code_run_clock(monkeypatch):
    """``skip(seconds)``: the monotonic clock the code-run expectations are timed by moves on by ``seconds``."""
    from flowgate.flow.card.settings import ts_code_first

    def skip(seconds):
        later = ts_code_first._clock() + seconds
        monkeypatch.setattr(ts_code_first, "_clock", lambda: later)

    return skip
