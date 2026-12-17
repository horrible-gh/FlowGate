"""Shared stored-report builders and fixtures for test-card approval scenarios."""
import json

import pytest

from flowgate.delivery.verify.repository import ts_runs

from flowgate.delivery.verify.runs import service as test_run_service

from flowgate.delivery.verify.runs.test_gate import _result_recorded

from flowgate.flow.card.completion import completion, gates, human, outputs, run_records

from flowgate.flow.card.completion import repository as completion_records

from flowgate.flow.card.settings import repository as card_settings, ts_execution

from flowgate.flow.card.settings.runtime import auto_approval

from flowgate.flow.card.settings.stages import assignment as sa

from flowgate.flow.graph.store import run_store

from flowgate.flow.workflow.pipeline import service as pipeline_service

from flowgate.infra.db.connection import get_store

from flowgate.workspace.document.repository import documents

from testkit.fakes.card_test_report import source, ai_result_stage, fail_tsr_gate, ts_gate_calls, report_approval_asset_probe  # noqa: F401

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



@pytest.fixture
def card(client, card_flow, admin_user, source):  # noqa: F811
    """A test card with no run: ``{"card", "scenario", "report"}``."""
    node = flow_card.test_card(card_flow, admin_user)
    scenario, report = written_lines(client, card_flow, node)
    return {"card": node, "scenario": scenario, "report": report}



def decide(client, flow, node, action, key):
    request = flow_card.decision_request(client, flow, node, "report", action=action, key=key)
    return client.post(f"/api/v1/flows/{flow['group_id']}/nodes/{node['node_key']}/documents/report/decision",
                       json=request)



UNFINISHED = [
    pytest.param(lambda scenario, report, source: record(scenario, OPTIONAL_NOT_RUN, SOURCE_A, report),
                 id="optional-not-run"),
    pytest.param(a_b_a, id="a-b-a"),
    pytest.param(lambda scenario, report, source: None, id="no-result"),
    pytest.param(lambda scenario, report, source: (record(scenario, COMPLETE_FAIL, SOURCE_B, report),
                                                   source.update(basis_id=SOURCE_A)), id="stale"),
]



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



def approve_by(approval, client, flow, user, run):
    if approval == "person":
        response = decide(client, flow, run["node"], "approve", "approve-1")
        assert response.status_code == 200, response.text
        return
    how = {"cause": completion.AI_REVIEW_PASSED} if approval == "review-ai-pass" else {"author": "ai"}
    assert auto_approval.approve(flow["group_id"], run["report"]["doc_id"], user["user_id"], auto_approval.AUTOMATION,
                                 node_key=run["node_key"], attempt_id=run["attempt_id"], **how) is True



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
