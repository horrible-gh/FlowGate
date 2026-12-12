"""F172-15: a v0.2 test card's FAIL report is approvable. Approval means "the review is done", not "the test passed".

The v0.2 test gate (``card_completion.gates``) opens on a recorded PASS or FAIL only when every case of that result has
its result written and that result is the run the report was written from (``test_runs.tsr_doc_id``). Built on stored
rows: the card, its scenario (TS) and report (TSR), the TS's result records and their case rows, and — for the run step
and the automatic approvals — a started Graph run with the card in it. Only the live source measurement
(``basis.run_live_state``) is replaced: the test says which Basis the source has now.

- ``ts_execution.finish``: a complete FAIL becomes the card's written report, the node goes to review (no ⊗) and —
  the card has no review — is approved as submitted; a PASS with an optional case NOT_RUN and a report run on another
  source than the result the gate stands on (an A-B-A return) fail the stage with their reason.
- a review AI's pass and an unreviewed approval (``auto_approval.approve``) store the approval of a complete FAIL; a
  PASS with an optional case NOT_RUN and the A-B-A report are refused on both and nothing is stored.
- F172-24: a person's ✓ (``documents.decisions``) approves a test report on its body alone — a complete FAIL, a PASS
  with an optional case NOT_RUN, the A-B-A report, no result or a stale one — and the card's completion
  (``completion.human.evidence``) takes it: the test card is done and the next card opens. On a two-stage card the
  scenario (TS) not approved yet is approved with the report on its body alone as well: no test run is admitted and
  no automated test file is asked for. ✕ after an approval rejects the report as before.
- The v0.1 approval gate keeps asking PASS; a TS keeps the v0.1 specification gate.
"""
import json

import pytest

from flowgate.ai.roles import assignment_store
from flowgate.delivery.verify.repository import ts_runs
from flowgate.delivery.verify.runs import basis as test_basis
from flowgate.delivery.verify.runs import service as test_run_service
from flowgate.delivery.verify.runs.test_gate import _result_recorded
from flowgate.flow.card.completion import completion, gates, human, outputs, run_records
from flowgate.flow.card.completion import repository as completion_records
from flowgate.flow.card.settings import repository as card_settings, ts_execution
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
# The same scenario whose TC-002 is an automated case: its test file is not in the source (the asset check refuses it).
SCENARIO_AUTOMATED = """---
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
- procedure: run the login refusal test file
- expected: the sign-in is refused
- check: code
- run_command: pytest -q tests/test_login_refusal.py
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


def written_lines(client, flow, card, body=SCENARIO, *, scenario_approved=True):
    """The card's scenario (approved, as a run admits it; with ``scenario_approved=False`` as written, not approved) and
    its report (TSR) with a body, linked to the scenario."""
    scenario = flow_card.write_line(client, flow, card, "scenario", body)
    if scenario_approved:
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


UNFINISHED = [
    pytest.param(lambda scenario, report, source: record(scenario, OPTIONAL_NOT_RUN, SOURCE_A, report),
                 id="optional-not-run"),
    pytest.param(a_b_a, id="a-b-a"),
    pytest.param(lambda scenario, report, source: None, id="no-result"),
    pytest.param(lambda scenario, report, source: (record(scenario, COMPLETE_FAIL, SOURCE_B, report),
                                                   source.update(basis_id=SOURCE_A)), id="stale"),
]


@pytest.mark.parametrize("setup", UNFINISHED)
def test_a_person_approves_a_report_whatever_its_result(client, card_flow, card, source, setup):  # noqa: F811
    """F172-24: a person's ✓ on a test report is checked on its body alone; the result's state never refuses it."""
    setup(card["scenario"], card["report"], source)
    assert gates.tsr_refusal(card["report"]) is not None              # the automatic approvals stay closed

    approved = decide(client, card_flow, card["card"], "approve", "approve-1")

    assert approved.status_code == 200, approved.text
    assert "report" in approved.json()["changed_slots"]
    assert status_of(card["report"]) == "approved"


# ── a started run: the run step and the automatic approvals ──

def start_card(client, flow, user, body=SCENARIO, *, scenario_approved=True, two_stage=False):
    """A person's test card open in its started run (a person's card after it keeps the run going once the test card
    is done), its scenario and report written: ``{"run_id", "node_key", "node", "attempt_id", "scenario", "report",
    "after"}`` (``after``: the next card's node key). ``two_stage``: the card's ``scenario_pre_approval`` is on (its
    scenario is the card's instruction, ``outputs.instruction_type`` TS)."""
    seed_documents.create_document(flow, user, type_code="R", title="Requirement")
    node = {"alias": "t", "node_type": "document", "doc_type": "TS", "label": "Login test",
            "assignee": flow_graph.human(user)}
    after = flow_graph.card("a", assignee=flow_graph.human(user))
    graph = flow_graph.confirm(flow, user, [flow_graph.root("r"), node, after], [("r", "t"), ("t", "a")])
    card_node = {"node_key": graph["keys"]["t"], "node_type": "document", "doc_type": "TS"}
    if two_stage:
        card_settings.put(flow["group_id"], card_node["node_key"], "scenario_pre_approval", True, user["user_id"])
    scenario, report = written_lines(client, flow, card_node, body, scenario_approved=scenario_approved)
    run_id = flow_graph.start(flow, user)["run_id"]
    key = card_node["node_key"]
    attempt_id = run_store.active_attempt_id(run_id, key)
    assert attempt_id is not None, run_store.node_runs(run_id)
    get_store()._execute("UPDATE graph_node_runs SET instruction_doc_id = ? WHERE run_id = ? AND node_key = ?",
                         [scenario["doc_id"], run_id, key])
    return {"run_id": run_id, "node_key": key, "node": card_node, "attempt_id": attempt_id, "scenario": scenario,
            "report": report, "after": graph["keys"]["a"]}


@pytest.fixture
def running(client, card_flow, admin_user, source, ai_starts):  # noqa: F811
    """``start_card`` with the scenario approved (as a run admits it)."""
    return start_card(client, card_flow, admin_user)


def in_review(run, *, stage=None):
    """The node holds the report as its result in review (what ``finish`` leaves for the review); ``stage="result"``:
    the attempt went through its instruction stage (a two-stage card: the scenario is the card's own instruction)."""
    get_store()._execute("UPDATE graph_node_runs SET status = 'review', result_doc_id = ?, stage = COALESCE(?, stage) "
                         "WHERE run_id = ? AND node_key = ?",
                         [run["report"]["doc_id"], stage, run["run_id"], run["node_key"]])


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


PERSON_APPROVES = [
    pytest.param(lambda scenario, report, source: record(scenario, COMPLETE_FAIL, SOURCE_A, report), id="fail"),
    *UNFINISHED,
]


def assert_card_done_and_next_open(flow, run):
    """The person's ✓ completed the test card with its report and opened the next card."""
    found = human.evidence(flow["group_id"], run["node"])
    assert found is not None and found["doc"]["doc_id"] == run["report"]["doc_id"]
    node = flow_graph.node_row(run["run_id"], run["node_key"])
    assert (node["status"], node["result_doc_id"]) == ("done", run["report"]["doc_id"]), node
    assert [r["cause"] for r in completions(flow, run)] == [completion.HUMAN_APPROVED]
    assert flow_graph.node_row(run["run_id"], run["after"])["status"] == "open", run_store.node_runs(run["run_id"])


@pytest.mark.parametrize("setup", PERSON_APPROVES)
def test_a_report_a_person_approved_completes_the_card_whatever_its_result(client, card_flow, admin_user,  # noqa: F811
                                                                          running, source, setup):
    """F172-24: the card's completion of a person's ✓ asks the report's body alone, as the ✓ did: the test card is
    done and the next card opens whatever the result (FAIL, stale, none, a case result missing, another run)."""
    setup(running["scenario"], running["report"], source)
    in_review(running)

    approve_by("person", client, card_flow, admin_user, running)

    assert status_of(running["report"]) == "approved"
    assert_card_done_and_next_open(card_flow, running)


@pytest.mark.parametrize("setup", PERSON_APPROVES)
def test_a_person_approves_the_report_and_its_scenario_on_the_body_alone_and_the_card_goes_on(
        client, card_flow, admin_user, source, ai_starts, monkeypatch, setup):  # noqa: F811
    """F172-24: on a two-stage card a person's ✓ on the report approves the scenario (TS) not approved yet with it,
    both on their body alone. The scenario's automated case has no test file in the source and the report has no
    finished result: no test run is admitted, the asset check (``ts_automation_assets``) is never asked, the ✓ is
    stored, the test card is done and the next card opens."""
    from flowgate.ai.invoke import spec_execution
    from flowgate.delivery.verify.runs import spec as test_spec

    run = start_card(client, card_flow, admin_user, SCENARIO_AUTOMATED, scenario_approved=False, two_stage=True)
    assert outputs.instruction_type(card_flow["group_id"], run["node"]) == "TS"      # the scenario is the instruction
    assert status_of(run["scenario"]) not in ("approved", "wf_done")
    assert spec_execution.automated_selection(test_spec.parse_spec(SCENARIO_AUTOMATED)["cases"])   # an automated case
    asked = []

    def missing_test_file(doc, selected):
        asked.append(doc["doc_id"])
        raise ValueError("automation_asset_missing: TC-002: tests/test_login_refusal.py")

    monkeypatch.setattr(spec_execution, "check_automation_assets", missing_test_file)
    monkeypatch.setattr(spec_execution, "admit_on_approval",
                        lambda *a, **k: pytest.fail("a person's ✓ on a test report admits no test run"))
    setup(run["scenario"], run["report"], source)
    in_review(run, stage="result")

    response = decide(client, card_flow, run["node"], "approve", "approve-1")

    assert response.status_code == 200, response.text
    assert set(response.json()["changed_slots"]) == {"scenario", "report"}
    assert asked == []
    assert (status_of(run["scenario"]), status_of(run["report"])) == ("approved", "approved")
    assert human.evidence(card_flow["group_id"], run["node"])["instruction"]["doc_id"] == run["scenario"]["doc_id"]
    assert_card_done_and_next_open(card_flow, run)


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
