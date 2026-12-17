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



@pytest.mark.parametrize("setup", PERSON_APPROVES)
def test_a_report_a_person_approved_completes_the_card_whatever_its_result(client, card_flow, admin_user,  # noqa: F811
                                                                          running, source, setup):
    """The card's completion of a person's ✓ asks the report's body alone, as the ✓ did: the test card is
    done and the next card opens whatever the result (FAIL, stale, none, a case result missing, another run)."""
    setup(running["scenario"], running["report"], source)
    in_review(running)

    approve_by("person", client, card_flow, admin_user, running)

    assert status_of(running["report"]) == "approved"
    assert_card_done_and_next_open(card_flow, running)



@pytest.mark.parametrize("setup", PERSON_APPROVES)
def test_a_person_approves_the_report_and_its_scenario_on_the_body_alone_and_the_card_goes_on(
        client, card_flow, admin_user, source, ai_starts, report_approval_asset_probe, setup):  # noqa: F811
    """On a two-stage card a person's ✓ on the report approves the scenario (TS) not approved yet with it,
    both on their body alone. The scenario's automated case has no test file in the source and the report has no
    finished result: no test run is admitted, the asset check (``ts_automation_assets``) is never asked, the ✓ is
    stored, the test card is done and the next card opens."""
    from flowgate.ai.invoke import spec_execution
    from flowgate.delivery.verify.runs import spec as test_spec

    run = start_card(client, card_flow, admin_user, SCENARIO_AUTOMATED, scenario_approved=False, two_stage=True)
    assert outputs.instruction_type(card_flow["group_id"], run["node"]) == "TS"      # the scenario is the instruction
    assert status_of(run["scenario"]) not in ("approved", "wf_done")
    assert spec_execution.automated_selection(test_spec.parse_spec(SCENARIO_AUTOMATED)["cases"])   # an automated case
    asked = report_approval_asset_probe()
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
    # the request for the Cases left ended (a one-stage writer's scenario request is handed on, ``ts_code_first``)
    get_store()._execute("UPDATE graph_attempt_runs SET request_json = ? WHERE exec_id = ?",
                         [json.dumps({"type": "write", "job": {"cases_left": True}}), work["graph_exec_id"]])
    setup(running["scenario"], source)

    assert ts_execution.finish(work) is True

    node = flow_graph.node_row(running["run_id"], running["node_key"])
    assert node["status"] == "open"
    assert sa.store.read(running["attempt_id"], sa.RESULT, 0)["stage_state"] == sa.FAILED
    assert node["dispatch_error_code"] == reason, node
