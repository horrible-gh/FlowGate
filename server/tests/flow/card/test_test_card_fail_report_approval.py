"""F172-15: a v0.2 test card's FAIL report is approvable. Approval means "the review is done", not "the test passed".

The v0.2 test gate (``card_completion.gates``) opens on a recorded PASS or FAIL only when every case of that result has
its result written and that result is the run the report was written from (``test_runs.tsr_doc_id``). Built on stored
rows: the card, its scenario (TS) and report (TSR), the TS's result records and their case rows, and — for the run step
and the automatic approvals — a started Graph run with the card in it. Only the live source measurement
(``basis.run_live_state``) is replaced: the test says which Basis the source has now.

- ``ts_execution.finish``: a complete FAIL becomes the card's written report, the node goes to review (no ⊗) and —
  the card has no review — is approved as submitted; a PASS with an optional case NOT_RUN and a report run on another
  source than the result the gate stands on (an A-B-A return) fail the stage with their reason.
- a person's ✓ (``documents.decisions``), a review AI's pass and an unreviewed approval (``auto_approval.approve``)
  store the approval of a complete FAIL; a PASS with an optional case NOT_RUN and the A-B-A report are refused on all
  three and nothing is stored. ✕ after an approval rejects the report as before.
- The v0.1 approval gate keeps asking PASS; a TS keeps the v0.1 specification gate.
"""
import json

import pytest

from flowgate.ai.roles import assignment_store
from flowgate.delivery.verify.repository import ts_runs
from flowgate.delivery.verify.runs import basis as test_basis
from flowgate.delivery.verify.runs import service as test_run_service
from flowgate.delivery.verify.runs.test_gate import _result_recorded
from flowgate.flow.card.completion import completion, gates, run_records
from flowgate.flow.card.completion import repository as completion_records
from flowgate.flow.card.settings import ts_execution
from flowgate.flow.card.settings.runtime import auto_approval, run_reads
from flowgate.flow.card.settings.stages import assignment as sa
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.run.execution import store as ledger
from flowgate.flow.graph.store import run_store
from flowgate.flow.workflow.pipeline import service as pipeline_service
from flowgate.infra.db.connection import get_store
from flowgate.workspace.document.repository import documents
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401  (fixtures)
from testkit.fakes.flow_graph import ai_starts  # noqa: F401  (fixture)
from testkit.seed import documents as seed_documents
from testkit.seed import flow_card, flow_graph

SCENARIO = """---
test_contract_version: 2
---

# Login scenario

## Test Specification

### TC-001: the login page opens
- procedure: open /login
- expected: the login form is shown
- check: manual
- checker: human

### TC-002: a wrong password is refused
- procedure: sign in with a wrong password
- expected: the sign-in is refused
- check: manual
- checker: human
"""
REPORT = "# Login scenario report\n\nTC-001 PASS, TC-002 FAIL.\n"
SOURCE_A, SOURCE_B = "basis-source-a", "basis-source-b"
COMPLETE_FAIL = ("FAIL", ["PASS", "FAIL"])
OPTIONAL_NOT_RUN = ("PASS", ["PASS", "NOT_RUN"])     # the overall is decided by the required case


# ── stored rows ──

@pytest.fixture
def source(monkeypatch):
    """The live source the gate measures: ``source["basis_id"]`` is the Basis it has now (``basis.run_live_state``)."""
    live = {"basis_id": SOURCE_A}
    monkeypatch.setattr(test_basis, "run_live_state", lambda doc, basis, cases=None, *, memo=False: {
        "live": {"basis_id": live["basis_id"]}, "state": None, "reasons": [], "no_worktree": False})
    return live


def written_lines(client, flow, card):
    """The card's scenario (approved, as a run admits it) and its report (TSR) with a body, linked to the scenario."""
    scenario = flow_card.write_line(client, flow, card, "scenario", SCENARIO)
    scenario = documents.update(scenario["doc_id"], {"doc_review_status": "approved"})
    report = flow_card.line_document(flow, card, "report")
    get_store()._execute("UPDATE documents SET target_id = ?, file_path = ? WHERE doc_id = ?",
                         [scenario["doc_id"], server_report_file(flow, report), report["doc_id"]])
    return scenario, documents.get_by_id(report["doc_id"])


def server_report_file(flow, report):
    """The report body as the server writes it (a person cannot write a TSR line: ``report_server_generated``);
    returns its stored path."""
    from flowgate.infra.storage import paths

    path = paths.document_path(project_id=flow["project_id"], group_code=flow["group_id"],
                               doc_code=report["doc_id"].rsplit(".", 1)[-1], filename="report.md",
                               module=flow.get("module") or "none", branch="main")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(REPORT, encoding="utf-8")
    return paths.to_storage_relative(path, flow["project_id"])


def record(scenario, verdict, basis_id, report=None):
    """A result record of ``scenario`` on the source ``basis_id``: ``verdict`` = (overall, case statuses), submitted by
    the scenario's owner. With ``report`` the run is the one that wrote it (``ts_execution`` / ``finalize_spec_results``
    link it)."""
    overall, statuses = verdict
    rows = [{"case_id": f"TC-{n:03d}", "title": f"case {n}", "expected": "as written", "status": status}
            for n, status in enumerate(statuses, start=1)]
    run = ts_runs.insert_spec_run(
        doc_id=scenario["doc_id"], revision_no=int(scenario.get("revision_no") or 0), triggered_via="ui",
        runner_id=scenario["owner_id"], rows=rows, status="passed" if overall == "PASS" else "failed", overall=overall,
        result_meta=json.dumps({"basis_id": basis_id, "test_basis": {"basis_id": basis_id}}),
        case_passed=statuses.count("PASS"), case_failed=statuses.count("FAIL"), error=None, locale="ko",
        case_meta=["{}"] * len(rows))
    if report is not None:
        ts_runs.set_run_tsr_doc(run["run_id"], report["doc_id"])
    return run


def a_b_a(scenario, report, source):
    """A complete FAIL on source A, then a FAIL report written from a run on source B, then the source back on A."""
    record(scenario, COMPLETE_FAIL, SOURCE_A, report)
    source["basis_id"] = SOURCE_B
    record(scenario, COMPLETE_FAIL, SOURCE_B, report)
    source["basis_id"] = SOURCE_A


def status_of(doc):
    return documents.get_by_id(doc["doc_id"])["doc_review_status"]


# ── the gate on stored records ──

@pytest.fixture
def card(client, card_flow, admin_user, source):  # noqa: F811
    """A test card with no run: ``{"card", "scenario", "report"}``."""
    node = flow_card.test_card(card_flow, admin_user)
    scenario, report = written_lines(client, card_flow, node)
    return {"card": node, "scenario": scenario, "report": report}


def test_a_complete_fail_report_passes_the_v02_gate(card):
    run = record(card["scenario"], COMPLETE_FAIL, SOURCE_A, card["report"])

    assert gates.tsr_refusal(card["report"]) is None
    assert run_records.report_run_id(card["report"]) == run["run_id"]
    gates.require_gates(card["report"])
    auto_approval.completion_gates(card["report"])


def test_a_pass_with_an_optional_case_not_run_is_not_finished(card):
    record(card["scenario"], OPTIONAL_NOT_RUN, SOURCE_A, card["report"])

    assert test_run_service.tsr_gate_state(card["report"])["passed"] is True     # the v0.1 meaning stays
    assert gates.tsr_refusal(card["report"]) == "test_case_results_missing"
    with pytest.raises(gates.GateRefused):
        gates.require_gates(card["report"])


def test_a_report_written_on_another_source_does_not_stand_on_the_result_of_this_one(card, source):
    a_b_a(card["scenario"], card["report"], source)

    gate = test_run_service.tsr_gate_state(card["report"])
    assert (gate["overall"], gate["recorded"]) == ("FAIL", True)      # source A's complete FAIL is the live result
    assert gates.tsr_refusal(card["report"]) == "test_report_run_mismatch"
    with pytest.raises(gates.GateRefused) as refused:
        auto_approval.completion_gates(card["report"])
    assert str(refused.value) == pipeline_service._TEST_GATE_MESSAGES["tsr"]["ko"].format(overall="NOT_RUN")

    record(card["scenario"], COMPLETE_FAIL, SOURCE_A, card["report"])     # the report written again on source A
    assert gates.tsr_refusal(card["report"]) is None


def test_a_report_no_run_wrote_is_refused(card):
    record(card["scenario"], COMPLETE_FAIL, SOURCE_A)

    assert gates.tsr_refusal(card["report"]) == "test_report_run_mismatch"


@pytest.mark.parametrize("setup, reason", [
    (lambda scenario, report, source: None, "test_gate_not_run"),
    (lambda scenario, report, source: record(scenario, ("BLOCKED", ["PASS", "BLOCKED"]), SOURCE_A, report),
     "test_gate_blocked"),
    (lambda scenario, report, source: record(scenario, ("NOT_RUN", ["NOT_RUN", "NOT_RUN"]), SOURCE_A, report),
     "test_gate_not_run"),
    (lambda scenario, report, source: (record(scenario, COMPLETE_FAIL, SOURCE_B, report),
                                       source.update(basis_id=SOURCE_A)), "test_gate_stale:"),
])
def test_unfinished_results_stay_closed(card, source, setup, reason):
    setup(card["scenario"], card["report"], source)

    assert str(gates.tsr_refusal(card["report"])).startswith(reason)
    with pytest.raises(gates.GateRefused):
        gates.require_gates(card["report"])


# ── a person's ✓ and ✕ (``documents.decisions``) ──

def decide(client, flow, node, action, key):
    request = flow_card.decision_request(client, flow, node, "report", action=action, key=key)
    return client.post(f"/api/v1/flows/{flow['group_id']}/nodes/{node['node_key']}/documents/report/decision",
                       json=request)


def test_a_person_approves_a_complete_fail_report(client, card_flow, card):  # noqa: F811
    record(card["scenario"], COMPLETE_FAIL, SOURCE_A, card["report"])

    approved = decide(client, card_flow, card["card"], "approve", "approve-1")
    assert approved.status_code == 200, approved.text
    assert "report" in approved.json()["changed_slots"]
    assert status_of(card["report"]) == "approved"


@pytest.mark.parametrize("setup", [
    pytest.param(lambda scenario, report, source: record(scenario, OPTIONAL_NOT_RUN, SOURCE_A, report),
                 id="optional-not-run"),
    pytest.param(a_b_a, id="a-b-a"),
])
def test_a_person_cannot_approve_a_report_without_its_finished_result(client, card_flow, card, source,  # noqa: F811
                                                                      setup):
    setup(card["scenario"], card["report"], source)
    before = status_of(card["report"])

    response = decide(client, card_flow, card["card"], "approve", "approve-1")

    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "document_decision_gate_refused"
    assert status_of(card["report"]) == before


# ── a started run: the run step and the automatic approvals ──

@pytest.fixture
def running(client, card_flow, admin_user, source, ai_starts):  # noqa: F811
    """A person's test card open in its started run (a person's card after it keeps the run going once the test card
    is done), its scenario and report written: ``{"run_id", "node_key", "node", "attempt_id", "scenario", "report"}``."""
    seed_documents.create_document(card_flow, admin_user, type_code="R", title="Requirement")
    node = {"alias": "t", "node_type": "document", "doc_type": "TS", "label": "Login test",
            "assignee": flow_graph.human(admin_user)}
    after = flow_graph.card("a", assignee=flow_graph.human(admin_user))
    graph = flow_graph.confirm(card_flow, admin_user, [flow_graph.root("r"), node, after], [("r", "t"), ("t", "a")])
    card_node = {"node_key": graph["keys"]["t"], "node_type": "document", "doc_type": "TS"}
    scenario, report = written_lines(client, card_flow, card_node)
    run_id = flow_graph.start(card_flow, admin_user)["run_id"]
    key = card_node["node_key"]
    attempt_id = run_store.active_attempt_id(run_id, key)
    assert attempt_id is not None, run_store.node_runs(run_id)
    get_store()._execute("UPDATE graph_node_runs SET instruction_doc_id = ? WHERE run_id = ? AND node_key = ?",
                         [scenario["doc_id"], run_id, key])
    return {"run_id": run_id, "node_key": key, "node": card_node, "attempt_id": attempt_id, "scenario": scenario,
            "report": report}


def in_review(run):
    """The node holds the report as its result in review (what ``finish`` leaves for the review)."""
    get_store()._execute("UPDATE graph_node_runs SET status = 'review', result_doc_id = ? WHERE run_id = ? "
                         "AND node_key = ?", [run["report"]["doc_id"], run["run_id"], run["node_key"]])


def completions(flow, run):
    return [r for r in completion_records.of_document(flow["group_id"], run["report"]["doc_id"])
            if r["status"] in completion_records.LIVE]


AUTOMATIC = [pytest.param({"cause": completion.AI_REVIEW_PASSED}, completion.AI_REVIEW_PASSED, id="review-ai-pass"),
             pytest.param({"author": "ai"}, completion.NO_REVIEW_SUBMITTED, id="unreviewed")]


@pytest.mark.parametrize("how, cause", AUTOMATIC)
def test_a_complete_fail_report_is_approved_automatically(card_flow, admin_user, running, how, cause):  # noqa: F811
    record(running["scenario"], COMPLETE_FAIL, SOURCE_A, running["report"])
    in_review(running)

    done = auto_approval.approve(card_flow["group_id"], running["report"]["doc_id"], admin_user["user_id"],
                                 auto_approval.AUTOMATION, node_key=running["node_key"],
                                 attempt_id=running["attempt_id"], **how)

    assert done is True
    assert status_of(running["report"]) == "approved"
    assert [r["cause"] for r in completions(card_flow, running)] == [cause]


def approve_by(approval, client, flow, user, run):
    if approval == "person":
        response = decide(client, flow, run["node"], "approve", "approve-1")
        assert response.status_code == 200, response.text
        return
    how = {"cause": completion.AI_REVIEW_PASSED} if approval == "review-ai-pass" else {"author": "ai"}
    assert auto_approval.approve(flow["group_id"], run["report"]["doc_id"], user["user_id"], auto_approval.AUTOMATION,
                                 node_key=run["node_key"], attempt_id=run["attempt_id"], **how) is True


@pytest.mark.parametrize("approval", ["person", "review-ai-pass", "unreviewed"])
def test_an_approved_fail_report_is_rejected_by_a_person_afterwards(client, card_flow, admin_user, running,  # noqa: F811
                                                                   approval):
    record(running["scenario"], COMPLETE_FAIL, SOURCE_A, running["report"])
    in_review(running)
    approve_by(approval, client, card_flow, admin_user, running)
    assert status_of(running["report"]) == "approved"

    rejected = decide(client, card_flow, running["node"], "reject", "reject-1")

    assert rejected.status_code == 200, rejected.text
    assert status_of(running["report"]) == "rejected"


@pytest.mark.parametrize("how, cause", AUTOMATIC)
@pytest.mark.parametrize("setup", [
    pytest.param(lambda scenario, report, source: record(scenario, OPTIONAL_NOT_RUN, SOURCE_A, report),
                 id="optional-not-run"),
    pytest.param(a_b_a, id="a-b-a"),
])
def test_an_automatic_approval_without_the_finished_result_stores_nothing(card_flow, admin_user, running,  # noqa: F811
                                                                         source, setup, how, cause):
    setup(running["scenario"], running["report"], source)
    in_review(running)
    before = status_of(running["report"])

    done = auto_approval.approve(card_flow["group_id"], running["report"]["doc_id"], admin_user["user_id"],
                                 auto_approval.AUTOMATION, node_key=running["node_key"],
                                 attempt_id=running["attempt_id"], **how)

    assert done is False
    assert status_of(running["report"]) == before
    assert completions(card_flow, running) == []
    assert auto_approval.APPROVAL_REFUSED in auto_approval.approval_waits(
        running["run_id"], running["node_key"], running["report"]["doc_id"])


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


def test_finish_takes_a_complete_fail_as_the_written_report_that_goes_to_review_and_is_approved(
        card_flow, admin_user, running, monkeypatch):  # noqa: F811
    work = ai_result_stage(card_flow, running, monkeypatch)
    work["issued_to"] = admin_user["user_id"]
    run = record(running["scenario"], COMPLETE_FAIL, SOURCE_A)

    assert ts_execution.finish(work) is True

    report_id = ts_runs.get_run(run["run_id"])["tsr_doc_id"]             # the report was assembled from this run
    assert report_id
    assert sa.store.read(running["attempt_id"], sa.RESULT, 0)["stage_state"] != sa.FAILED     # no ⊗
    moves = [new for key, _old, new, _cause in flow_graph.run_events(running["run_id"]) if key == running["node_key"]]
    assert "review" in moves, moves                                     # the report waited for its review
    # the card has no review: its result is approved as submitted (an unreviewed approval), the FAIL kept
    node = flow_graph.node_row(running["run_id"], running["node_key"])
    assert (node["status"], node["result_doc_id"], node["dispatch_error_code"]) == ("done", report_id, None), node
    assert documents.get_by_id(report_id)["doc_review_status"] == "approved"
    assert [r["cause"] for r in completion_records.of_document(card_flow["group_id"], report_id)
            if r["status"] in completion_records.LIVE] == [completion.NO_REVIEW_SUBMITTED]
    assert test_run_service.tsr_gate_state(documents.get_by_id(report_id))["overall"] == "FAIL"


@pytest.mark.parametrize("setup, reason", [
    pytest.param(lambda scenario, source: record(scenario, OPTIONAL_NOT_RUN, SOURCE_A), "test_case_results_missing",
                 id="optional-not-run"),
    pytest.param(lambda scenario, source: (record(scenario, COMPLETE_FAIL, SOURCE_A),
                                           source.update(basis_id=SOURCE_B),
                                           record(scenario, COMPLETE_FAIL, SOURCE_B),
                                           source.update(basis_id=SOURCE_A)),
                 "test_report_run_mismatch", id="a-b-a"),
])
def test_finish_fails_the_stage_on_a_report_without_its_finished_result(card_flow, admin_user, running, source,  # noqa: F811
                                                                        monkeypatch, setup, reason):
    work = ai_result_stage(card_flow, running, monkeypatch)
    work["issued_to"] = admin_user["user_id"]
    setup(running["scenario"], source)

    assert ts_execution.finish(work) is True

    node = flow_graph.node_row(running["run_id"], running["node_key"])
    assert node["status"] == "open"
    assert sa.store.read(running["attempt_id"], sa.RESULT, 0)["stage_state"] == sa.FAILED
    assert node["dispatch_error_code"] == reason, node


# ── the v0.1 rules that stay ──

def test_v01_approval_gate_still_refuses_a_fail(monkeypatch):
    monkeypatch.setattr(test_run_service, "tsr_gate_state", lambda doc: {
        "applies": True, "passed": False, "recorded": True, "overall": "FAIL", "run_id": "run-1"})

    with pytest.raises(pipeline_service.TransitionError):
        pipeline_service._require_test_gate_for_approval({"doc_id": "g.0002-TSR", "type_code": "TSR"}, "ko")


def test_a_ts_keeps_the_v01_specification_gate(monkeypatch):
    asked = []
    monkeypatch.setattr(run_records, "require_test_gate", lambda doc, locale="ko": asked.append(doc["doc_id"]))
    monkeypatch.setattr(run_records, "tsr_gate_state", lambda doc: pytest.fail("a TS has no TSR gate"))

    gates.require_test_gate({"doc_id": "g.0001-TS", "type_code": "TS"})
    assert asked == ["g.0001-TS"]


@pytest.mark.parametrize("run, recorded", [
    ({"overall": "FAIL", "status": "failed", "error": None}, True),
    ({"overall": "FAIL", "status": "failed", "error": "failure_origin_pending"}, True),
    ({"overall": "PASS", "status": "passed", "error": None}, True),
    ({"overall": "FAIL", "status": "failed", "error": "report_assembly_failed"}, False),
    ({"overall": "BLOCKED", "status": "failed", "error": "spec_blocked"}, False),
    ({"overall": "NOT_RUN", "status": "failed", "error": "spec_required_not_run"}, False),
    ({"overall": "FAIL", "status": "running", "error": None}, False),
    (None, False),
])
def test_result_recorded_is_a_pass_or_fail_record(run, recorded):
    assert _result_recorded(run) is recorded
