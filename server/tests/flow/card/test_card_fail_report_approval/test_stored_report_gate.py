"""Test-card report approval behavior."""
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


from testkit.seed.card_test_report import (  # noqa: F401 (shared fixtures and cases)
    SCENARIO,
    SCENARIO_AUTOMATED,
    REPORT,
    SOURCE_A,
    SOURCE_B,
    COMPLETE_FAIL,
    OPTIONAL_NOT_RUN,
    written_lines,
    server_report_file,
    record,
    a_b_a,
    status_of,
    card,
    decide,
    UNFINISHED,
    start_card,
    running,
    in_review,
    completions,
    AUTOMATIC,
    approve_by,
    PERSON_APPROVES,
    assert_card_done_and_next_open,
)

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



def test_a_person_approves_a_complete_fail_report(client, card_flow, card):  # noqa: F811
    record(card["scenario"], COMPLETE_FAIL, SOURCE_A, card["report"])

    approved = decide(client, card_flow, card["card"], "approve", "approve-1")
    assert approved.status_code == 200, approved.text
    assert "report" in approved.json()["changed_slots"]
    assert status_of(card["report"]) == "approved"



@pytest.mark.parametrize("setup", UNFINISHED)
def test_a_person_approves_a_report_whatever_its_result(client, card_flow, card, source, setup):  # noqa: F811
    """F172-24: a person's ✓ on a test report is checked on its body alone; the result's state never refuses it."""
    setup(card["scenario"], card["report"], source)
    assert gates.tsr_refusal(card["report"]) is not None              # the automatic approvals stay closed

    approved = decide(client, card_flow, card["card"], "approve", "approve-1")

    assert approved.status_code == 200, approved.text
    assert "report" in approved.json()["changed_slots"]
    assert status_of(card["report"]) == "approved"



def test_v01_approval_gate_still_refuses_a_fail(fail_tsr_gate):
    with pytest.raises(pipeline_service.TransitionError):
        pipeline_service._require_test_gate_for_approval({"doc_id": "g.0002-TSR", "type_code": "TSR"}, "ko")



def test_a_ts_keeps_the_v01_specification_gate(ts_gate_calls):
    gates.require_test_gate({"doc_id": "g.0001-TS", "type_code": "TS"})
    assert ts_gate_calls == ["g.0001-TS"]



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
