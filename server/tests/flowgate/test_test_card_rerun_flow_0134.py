"""F134 (테스트카드+플로우 오류): the rejected report's way on, on the real DB and routes.

The harness of ``test_fg_ai_roles_l2_assignment`` (every AI start is a recorder; nothing calls a real AI). One pass
through what the unit tests of ``test_test_card_rerun_0134`` judge piece by piece: a TEST card's scenario written and
approved, its test run, the report reviewed and rejected, the wait for a person -- then the explicit command (「실행」)
runs the test again as a new attempt that keeps the card's scenario and report, and the new report's review completes
the card. The command never asks the rejected report's review again (that start was refused and turned the wait into
an error).
"""
from __future__ import annotations

import pytest

from test_fg_ai_roles_l2_assignment import (  # noqa: F401 — fixtures used by name
    A, B, FA, STAGE_ASSIGNMENTS, WORK_RUN, X, _executions_ended, _review_status, _run_ended, _sql, ai_writes_result, assignments, command,
    db_path, decided, env, flow, node_run, one, record_starts, roles, start, starts, wired,
)
from test_fg_ai_roles_l2_review import _ai_writes_instruction, _review_end  # noqa: E402

@pytest.fixture(autouse=True)
def document_writes(wired):
    """A scenario's approval runs its own effect inside the generated-document boundary (``own_effects._ts``); the
    harness has no document write ports, so that one boundary is the Flow guard here (what the real one holds)."""
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
    from flowgate.flow.graph.ports import card_document_ports as ports

    def dedicated(action, doc, effect):
        assert action == "generated_boundary", action
        return with_flow_guard(doc["group_id"], effect)

    saved = ports._handler(ports.DEDICATED_DOCUMENT_WRITE)
    ports.register(ports.DEDICATED_DOCUMENT_WRITE, dedicated)
    yield
    if saved is None:
        ports.unregister(ports.DEDICATED_DOCUMENT_WRITE)
    else:
        ports.register(ports.DEDICATED_DOCUMENT_WRITE, saved)


SPEC = ("---\ntest_contract_version: 2\n---\n## Test Specification\n### TC-001: Scenario\n- category: normal\n"
        "- requirement: R-1\n- execution_mode: manual\n- required: true\n- procedure: Inspect\n- expected: Visible\n"
        "- check_points: UI\n")


def _attempts(env, key):
    return _sql(env["db"], "SELECT attempt_id, status, invalidated_reason FROM graph_node_attempts WHERE node_key = ? "
                           "ORDER BY created_at", (key,))


def _idle(env):
    """The run settled as a read settles it (nothing works: it waits), so the next command is taken."""
    from flowgate.flow.card.settings.runtime import run_reads

    _executions_ended()
    run_reads.settle_graph_run(FA)
    env["client"].get(f"/api/v1/flows/{FA}/runs/current", headers={"Authorization": "Bearer user:u_kim"})
    return _sql(env["db"], "SELECT status, idle_reason FROM graph_runs")[0]


def _of(env, key, attempt_id, stage):
    return [a for a in assignments(env, key) if a["attempt_id"] == attempt_id and a["stage"] == stage]


def test_a_rejected_report_is_run_again_by_the_command_and_the_card_completes(env, decided, monkeypatch, starts):
    from flowgate.flow.card.settings.runtime import run_reads
    from flowgate.workspace.document.repository import documents as db_documents

    key = flow(env, "TS", extra_settings=(("review_count", 1), ("case_review_count", 0)))
    roles(key, A, X, B)
    start(env)
    ts = _ai_writes_instruction(env, monkeypatch, provider=A, body=SPEC)
    assert _review_status(ts) == "approved"
    [rjob] = env["jobs"]
    report = ai_writes_result(env, monkeypatch, key, rjob, typ="TSR")
    record_starts(monkeypatch, starts)
    _run_ended(WORK_RUN, provider_id=X)
    rr = one(env, key, "result_review", 1)
    assert (rr["actor"], rr["rework_provider_id"]) == ("ai", None)          # nobody rewrites the server's report

    # the review rejects the report and ends not passed: the card waits for a person
    db_documents.update(report, {"doc_review_status": "rejected"})
    _review_end(env, rr, "awaiting_author_revision")
    rr = one(env, key, "result_review", 1)
    assert rr["stage_state"] == "done" and rr["verdict"] not in ("passed", "auto_approved"), rr["verdict"]
    waiting = node_run(env, key)
    assert (waiting["status"], waiting["result_doc_id"]) == ("review", report)
    [old] = [a["attempt_id"] for a in _attempts(env, key)]

    # 「실행」: the test is run again -- a new attempt at the test run, the card's scenario and report kept
    env["jobs"].clear()
    _idle(env)
    command(env, "full")
    attempts = _attempts(env, key)
    assert [(a["status"], a["invalidated_reason"]) for a in attempts] == [("invalidated", "report_rerun"),
                                                                           ("active", None)]
    new = attempts[1]["attempt_id"]
    row = node_run(env, key)
    assert (row["status"], row["stage"], row["instruction_doc_id"], row["result_doc_id"]) == ("open", "result", ts, None)
    assert row["dispatch_error_code"] is None
    assert _review_status(ts) == "approved"                                  # the scenario is not written again
    reused = [(a["stage_state"], a["reused_doc_id"]) for a in _of(env, key, new, "instruction")]
    assert reused in ([], [("done", ts)]), reused                             # reused as written: no writer asked
    [again] = _of(env, key, new, "result")
    assert (again["actor"], again["provider_id"], again["stage_state"]) == ("ai", X, "active")
    [job] = env["jobs"]
    assert (job["stage"], job["result_doc_type"], job["provider_id"]) == ("result", "TSR", X)
    # the rejected report's review was not asked again: no further review of the old attempt, none failed
    assert [(a["seq"], a["stage_state"]) for a in _of(env, key, old, "result_review")] == [(1, "done")]

    # the new run's report is reviewed by the new attempt and completes the card
    report2 = ai_writes_result(env, monkeypatch, key, job, seq=82, typ="TSR", run_id="air_card_work_2")
    assert node_run(env, key)["result_doc_id"] == report2
    record_starts(monkeypatch, starts)
    _run_ended("air_card_work_2", provider_id=X)
    [rr2] = _of(env, key, new, "result_review")
    assert (rr2["actor"], rr2["provider_id"], rr2["stage_state"]) == ("ai", B, "active")
    monkeypatch.setattr(run_reads, "submission_passed", lambda doc_id: True)
    _review_end(env, rr2, "review_passed", run_id="air_card_review_2")
    assert _review_status(report2) == "approved" and node_run(env, key)["status"] == "done"


def test_a_report_that_is_not_rejected_is_not_run_again(env, decided, monkeypatch, starts):
    """A report still waiting for its review keeps its attempt: the command replaces nothing."""
    key = flow(env, "TS", extra_settings=(("review_count", 1), ("case_review_count", 0)))
    roles(key, A, X, B)
    start(env)
    _ai_writes_instruction(env, monkeypatch, provider=A, body=SPEC)
    [rjob] = env["jobs"]
    report = ai_writes_result(env, monkeypatch, key, rjob, typ="TSR")
    record_starts(monkeypatch, starts)
    _run_ended(WORK_RUN, provider_id=X)
    _idle(env)
    command(env, "full")
    assert [a["status"] for a in _attempts(env, key)] == ["active"]
    row = node_run(env, key)
    assert (row["status"], row["result_doc_id"]) == ("review", report)
