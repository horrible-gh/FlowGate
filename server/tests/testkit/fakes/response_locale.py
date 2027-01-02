"""Stand-ins for the response language tests whose call cannot be reached with stored rows alone."""
from types import SimpleNamespace

import pytest

from flowgate.flow.card.completion import human
from flowgate.flow.card.settings import ts_code_first, ts_execution


@pytest.fixture
def recorded_approval(monkeypatch):
    """Every card document reads as approved by a person, so that the approval is judged against its gates."""
    monkeypatch.setattr(human.decision_repository, "valid_approval",
                        lambda flow_id, key, slot, doc: {"decision_id": "decision-1"})


@pytest.fixture
def spent_self_check(monkeypatch):
    """Self-check is enabled and the stage allows no run; returns the allowances the admission asked for."""
    from flowgate.delivery.report.self_check import quota, service_target

    asked = []
    real = quota.allowance

    def allowance(limits, locale="ko"):
        asked.append((locale, real(limits, locale)))
        return asked[-1][1]

    monkeypatch.setattr(service_target.db_projects, "tr_self_check_enabled", lambda project_id: True)
    monkeypatch.setattr(service_target, "_validate_request", lambda request: ("pytest", [], ".", 60))
    monkeypatch.setattr(quota, "resolve", lambda token, target=None: {
        "stage_key": "spent", "max_runs": 0, "run_timeout_sec": 60})
    monkeypatch.setattr(quota, "allowance", allowance)
    return asked


@pytest.fixture
def ended_scenario_writer(monkeypatch):
    """``ended_scenario_writer(ts, attempt)``: the card rows that ``ts_execution.finish`` reads say the execution AI of the
    test card of ``attempt`` ended with the scenario ``ts``. The test run, the report and its gate stay real.
    Returns the run-end record for ``finish``."""
    from flowgate.flow.card.settings.stages import assignment as stages
    from flowgate.flow.graph.run.execution import store as ledger

    def install(ts, attempt):
        exec_id = ledger.request(attempt["attempt_id"], attempt["run_id"], "write",
                                 {"node_key": attempt["node_key"]}, assignment=(stages.RESULT, 0))
        node = {"node_key": attempt["node_key"], "node_type": "document", "doc_type": "TS"}
        row = {"status": "open", "stage": "result", "instruction_doc_id": ts["doc_id"]}
        reads = ts_execution.run_reads
        monkeypatch.setattr(reads, "attempt_of_ai_run", lambda work: attempt["attempt_id"])
        monkeypatch.setattr(reads, "nodes_of_ai_run", lambda flow_id, ai_run_id: [node])
        monkeypatch.setattr(reads, "active_run", lambda flow_id: {"run_id": attempt["run_id"]})
        monkeypatch.setattr(reads, "node_run", lambda run_id, key: row)
        monkeypatch.setattr(reads, "attempt_owns", lambda *args: True)
        monkeypatch.setattr(reads, "settle_graph_run", lambda flow_id: None)
        monkeypatch.setattr(ts_execution.question_reads, "open_questions_of_ai_run", lambda flow_id, ai_run_id: [])
        monkeypatch.setattr(ts_execution.stages.store, "read",
                            lambda *args: {"actor": stages.AI, "provider_id": "provider-1"})
        monkeypatch.setattr(ts_execution.stages, "stage_plan",
                            lambda attempt_id: {"instruction_type": "TS", "result_type": "TSR"})
        monkeypatch.setattr(ts_execution.stages, "take_written_result", lambda *args, **kwargs: None)
        monkeypatch.setattr(ts_execution.stages, "fail", lambda *args, **kwargs: None)
        monkeypatch.setattr(ts_execution.run_steps, "set_dispatch_error", lambda *args: None)
        monkeypatch.setattr(ts_execution, "load_context", lambda *args: SimpleNamespace(jobs=[]))
        monkeypatch.setattr(ts_code_first, "state", lambda doc, attempt_id: ts_code_first.DONE)
        monkeypatch.setattr(ts_code_first, "hand_off_due", lambda *args: False)
        return {"mode": "single", "document_review_loop": False, "end_reason": "exited",
                "stop_code": "report_server_generated", "group_id": ts["group_id"], "run_id": "ai-run-1",
                "graph_exec_id": exec_id, "issued_to": None}

    return install
