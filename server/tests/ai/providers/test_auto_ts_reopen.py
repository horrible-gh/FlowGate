"""A failed test run sends its test scenario back to review: what is reopened, what is kept, and when nothing happens."""
import json

import pytest

from flowgate.ai.invoke import service as ai_invoke_service
from flowgate.ai.providers import engine_recipe as recipes
from flowgate.delivery.verify.repository import ts_runs
from flowgate.delivery.verify.runs import service as runs
from flowgate.flow.workflow.decision import rework, service as decision
from flowgate.flow.workflow.repository import workflow_events, workflow_sequences as sequences
from flowgate.workspace.document.core.mutation_policy import system_principal
from flowgate.workspace.document.repository import documents
from testkit import seed, wait
from testkit.seed import ai_providers as provider_seed

RED = [{"kind": "case", "cmd": "false", "output_tail": "AssertionError: expected 2 got 3", "exit_code": 1}]
MODULE_ERROR = "ImportError while loading conftest.\r\nE   ModuleNotFoundError: No module named 'time_weaver'\r\n"


@pytest.fixture
def build(storage_root, admin_user):
    """``build(docs, sequence)``: a Flow with the documents ``(seq, type, review status)`` and a decided sequence."""
    def make(docs, sequence=("T", "TS", "TSR", "TR")):
        return provider_seed.reopen_flow(admin_user, docs, sequence)
    return make


def failed_run(ids, **fields):
    return provider_seed.finished_test_run(ids["TS"], status="failed", failed=1, cases=RED, **fields)


def reopen_actors(ids):
    """Who the stored reopen events of the project name."""
    return [row["actor_user_id"] for row in workflow_events.list_by_project(ids["project_id"])
            if row["event_type"] == "workflow_reopen"]


def reopen(ids, run, instruction=None):
    return rework.auto_reopen_failed_ts(
        ts_doc_id=ids["TS"], target_seq=ids["TS_seq"], actor_user_id=ids["user_id"], reason="test_run_code_failure",
        run_id=run["run_id"], rework_instruction=instruction,
        mutation_context=system_principal(user_id=ids["user_id"], group_id=ids["group_id"], run_id=run["run_id"]))


@pytest.mark.parametrize("with_tsr", [False, True])
def test_a_failed_ts_is_reopened_with_what_follows_it_and_its_run_is_kept(build, with_tsr):
    ids = build(provider_seed.plain_reopen_docs(*([(4, "TSR")] if with_tsr else [])))
    run = failed_run(ids)

    outcome = reopen(ids, run)

    assert outcome["auto_reopened"] is True and outcome["target_doc_id"] == ids["TS"]
    assert [provider_seed.review_status(ids[code]) for code in ("TS", "TR")] == ["pending_review", "pending_review"]
    assert provider_seed.review_status(ids["T"]) == "approved" and provider_seed.review_status(ids["R"]) == "wf_in_progress"
    if with_tsr:
        assert provider_seed.review_status(ids["TSR"]) == "pending_review"
    assert rework.return_point_payload(ids["group_id"])["exists"] is True
    assert ts_runs.get_run(run["run_id"])["status"] == "failed" and len(ts_runs.list_cases(run["run_id"])) == 1


def test_the_rework_instruction_is_written_on_the_reopened_ts_only(build):
    ids = build(provider_seed.plain_reopen_docs())
    run = failed_run(ids)
    instruction = "PRODUCT_DEFECT: change the product source.\n\n- run_id: " + run["run_id"]

    assert reopen(ids, run, instruction)["auto_reopened"] is True

    scenario, report = documents.get_by_id(ids["TS"]), documents.get_by_id(ids["TR"])
    history = json.loads(scenario["rejection_history"])
    assert scenario["rejection_reason"] == instruction
    assert (history[-1]["reason"], history[-1]["rejected_by"], history[-1]["ai_response"]) == (
        instruction, ids["user_id"], None)
    assert report["doc_review_status"] == "pending_review" and not report.get("rejection_reason")
    assert json.loads(report["rejection_history"] or "[]") == []


def test_a_second_completion_of_the_same_run_changes_nothing(build):
    ids = build(provider_seed.plain_reopen_docs())
    run = failed_run(ids)
    assert reopen(ids, run)["auto_reopened"] is True

    duplicate = reopen(ids, run)

    assert duplicate["auto_reopened"] is False and duplicate["auto_reopen_skipped"] == "duplicate_completion"


@pytest.mark.parametrize("runner_id", ["system", "u-system"])
def test_a_classified_run_nobody_known_started_reopens_its_ts_in_the_name_of_the_owner(build, runner_id):
    ids = build(provider_seed.plain_reopen_docs())
    run = failed_run(ids, runner_id=runner_id)
    ts_runs.store_failure_origin(run_id=run["run_id"], reviewer_id=ids["user_id"], classification="test_defect",
                                 findings_json="[]", comment=None, reviewed_at="2026-12-25T00:00:00")

    outcome = runs.resume_failure_origin_branch(documents.get_by_id(ids["TS"]), ts_runs.get_run(run["run_id"]))

    assert (outcome["continued"], outcome["auto_reopened"]) == (True, True)
    assert provider_seed.review_status(ids["TS"]) == "pending_review"
    assert reopen_actors(ids) == [ids["user_id"]]
    history = json.loads(documents.get_by_id(ids["TS"])["rejection_history"])
    assert history[-1]["rejected_by"] == ids["user_id"]


def test_a_classified_run_reopens_its_ts_in_the_name_of_the_user_who_started_it(build):
    ids = build(provider_seed.plain_reopen_docs())
    starter = seed.users.create_user()
    run = failed_run(ids, runner_id=starter["user_id"])

    outcome = runs._auto_reopen_failed_scenario(documents.get_by_id(ids["TS"]), run, "test_run_code_failure")

    assert outcome["auto_reopened"] is True and reopen_actors(ids) == [starter["user_id"]]


@pytest.mark.parametrize("actor", [None, "system", "no-such-user"])
def test_a_reopen_by_no_stored_user_is_recorded_under_the_reserved_account_once(build, actor):
    ids = build(provider_seed.plain_reopen_docs())
    run = failed_run(ids)
    request = dict(ts_doc_id=ids["TS"], target_seq=ids["TS_seq"], actor_user_id=actor, reason="test_run_code_failure",
                   run_id=run["run_id"])

    assert rework.auto_reopen_failed_ts(**request)["auto_reopened"] is True

    assert rework.auto_reopen_failed_ts(**request)["auto_reopen_skipped"] == "duplicate_completion"
    assert reopen_actors(ids) == ["u-system"]


def test_the_failure_review_of_a_run_nobody_known_started_is_issued_to_the_owner(build, provider, provider_process):
    ids = build(provider_seed.plain_reopen_docs())
    run = failed_run(ids, runner_id="system")
    ts_runs.set_failure_origin_pending(run["run_id"])
    reviews = []
    provider_process.exits(0, work=lambda started: reviews.append((started["run_id"], started["issued_to"])))

    runs._resume_failure_origin_after_restart()

    wait.until(lambda: reviews, timeout=10, message="the failure review did not start")
    wait.until(lambda: not ai_invoke_service.is_run_live(reviews[0][0]), timeout=15,
               message="the failure review did not end")
    assert [issued_to for _run_id, issued_to in reviews] == [ids["user_id"]]
    assert ts_runs.get_run(run["run_id"])["error"] == "failure_origin_pending"


def test_a_run_of_an_earlier_revision_leaves_the_approval_alone(build):
    ids = build(provider_seed.plain_reopen_docs())
    run = failed_run(ids)
    provider_seed.set_document_revision(ids["TS"], 2)

    stale = reopen(ids, run)

    assert stale["auto_reopened"] is False and stale["auto_reopen_skipped"] == "stale_revision"
    assert provider_seed.review_status(ids["TS"]) == "approved" and provider_seed.review_status(ids["TR"]) == "approved"


def test_a_run_that_is_not_the_latest_one_of_the_ts_does_nothing(build):
    ids = build(provider_seed.plain_reopen_docs())
    older = failed_run(ids)
    failed_run(ids)

    skipped = reopen(ids, older)

    assert skipped["auto_reopened"] is False and skipped["auto_reopen_skipped"] == "not_latest_terminal_run"
    assert provider_seed.review_status(ids["TS"]) == "approved"


def test_a_document_that_fills_no_slot_of_the_sequence_is_not_reopened(build):
    ids = build(provider_seed.plain_reopen_docs((7, "P")))
    run = failed_run(ids)

    assert reopen(ids, run)["auto_reopened"] is True

    assert provider_seed.review_status(ids["TR"]) == "pending_review" and provider_seed.review_status(ids["P"]) == "approved"


def test_a_finished_workflow_is_reopened_and_its_final_approval_is_archived_not_deleted(build):
    ids = build(provider_seed.plain_reopen_docs((4, "TSR"), (6, "AC"), root_status="wf_done"))
    run = failed_run(ids)

    assert reopen(ids, run)["auto_reopened"] is True

    final = documents.get_by_id(ids["AC"])
    assert provider_seed.review_status(ids["R"]) == "wf_in_progress" and provider_seed.review_status(ids["TSR"]) == "pending_review"
    assert final["status"] == "archived" and json.loads(final["meta"])["workflow_invalidated_run_id"] == run["run_id"]


def test_the_head_of_an_unfinished_workflow_moves_from_the_empty_report_slot_back_to_the_ts(build):
    ids = build(provider_seed.plain_reopen_docs())
    before = sequences.get_effective_head(ids["sequence_id"])
    assert (before["type"], before["result_doc_id"], provider_seed.slot_of(ids, "TS")["status"]) == ("TSR", None, "done")

    assert reopen(ids, failed_run(ids))["auto_reopened"] is True

    after = sequences.get_effective_head(ids["sequence_id"])
    assert (after["type"], after["result_doc_id"], provider_seed.slot_of(ids, "TS")["status"]) == ("TS", ids["TS"], "in_progress")


def test_a_finished_group_with_a_root_of_type_b_and_a_file_less_final_approval_goes_back_to_its_ts(build):
    docs = [(1, "B", "wf_done"), (2, "N", "approved"), (3, "NR", "approved"), (4, "T", "approved"),
            (5, "TR", "approved"), (6, "TS", "approved"), (7, "TSR", "approved"), (8, "AC", "approved")]
    ids = build(docs, sequence=("N", "NR", "T", "TR", "TS", "TSR"))
    assert sequences.get_effective_head(ids["sequence_id"]) is None
    run = failed_run(ids)

    assert reopen(ids, run)["auto_reopened"] is True

    head = sequences.get_effective_head(ids["sequence_id"])
    assert (head["type"], head["result_doc_id"], provider_seed.slot_of(ids, "TS")["status"]) == ("TS", ids["TS"], "in_progress")
    assert [provider_seed.review_status(ids[code]) for code in ("TS", "TSR", "B")] == [
        "pending_review", "pending_review", "wf_in_progress"]
    assert provider_seed.review_status(ids["N"]) == "approved" and documents.get_by_id(ids["AC"])["status"] == "archived"
    assert rework.return_point_payload(ids["group_id"])["exists"] is True


def test_a_sequence_change_after_final_approval_reopens_the_root_and_archives_the_approval(build):
    ids = build(provider_seed.plain_reopen_docs((6, "AC"), root_status="wf_done"))

    result = decision.edit_workflow_pending(ids["R"], [{"type": "M", "label": "Follow-up"}])

    old = documents.get_by_id(ids["AC"])
    assert result["pending_count"] == 1 and provider_seed.review_status(ids["R"]) == "wf_in_progress"
    assert old["status"] == "archived" and json.loads(old["meta"])["workflow_invalidated_reason"] == (
        "workflow_sequence_changed")


def test_dropping_the_last_pending_row_is_a_change_that_archives_the_approval(build):
    ids = build(provider_seed.plain_reopen_docs((6, "AC"), root_status="wf_done"))
    provider_seed.append_pending_slot(ids, "M", "Tail", 9)
    pending = [item["type"] for item in sequences.get_sequence_items(ids["sequence_id"]) if item["result_doc_id"] is None]
    assert pending == ["TSR", "M"]

    result = decision.edit_workflow_pending(ids["R"], [])

    left = [item["type"] for item in sequences.get_sequence_items(ids["sequence_id"]) if item["result_doc_id"] is None]
    assert result["pending_count"] == 0 and left == ["TSR"] and provider_seed.review_status(ids["R"]) == "wf_in_progress"
    assert documents.get_by_id(ids["AC"])["status"] == "archived"


def test_saving_the_same_sequence_again_keeps_the_final_approval(build):
    ids = build(provider_seed.plain_reopen_docs((4, "TSR"), (6, "AC"), root_status="wf_done"))

    result = decision.edit_workflow_pending(ids["R"], [])

    assert result["workflow_changed"] is False and provider_seed.review_status(ids["R"]) == "wf_done"
    assert documents.get_by_id(ids["AC"])["status"] != "archived"




@pytest.mark.parametrize("run, items, expected", [
    ({"error": None, "case_passed": 0, "case_failed": 3},
     [{"kind": "case", "exit_code": 1, "output_tail": MODULE_ERROR}] * 3, recipes.CODE),
    ({"error": None, "case_passed": 1, "case_failed": 1},
     [{"kind": "setup", "exit_code": 1, "output_tail": MODULE_ERROR},
      {"kind": "case", "exit_code": 1, "output_tail": "AssertionError"}], recipes.INFRA)])
def test_a_missing_module_in_a_case_log_is_a_code_failure_and_in_a_setup_log_an_infrastructure_one(run, items,
                                                                                                    expected):
    assert recipes.classify_failure(run, items) == expected
