"""A TEST card's code Cases are run by FlowGate in one server run, never handed to its AI one by one; the AI is
asked only for the Cases that run leaves, and not at all when it leaves none (``ts_code_first``)."""
import json

import pytest

from flowgate.ai.invoke import spec_execution
from flowgate.delivery.verify.runs import service as test_run_service, spec
from flowgate.flow.card.settings import ts_code_first, ts_execution
from flowgate.flow.card.settings.stages import assignment as sa
from flowgate.workspace.document.repository import documents

from testkit.fakes.card_test_report import (  # noqa: F401
    ai_result_stage, attempt_tree_preparations, code_run_admissions, code_run_starts, source)
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401  (fixtures)
from testkit.fakes.flow_graph import ai_starts  # noqa: F401  (fixture)
from testkit.seed import flow_graph
from testkit.seed.card_test_report import SCENARIO, SCENARIO_AUTOMATED, SOURCE_A, record, start_card

CODE_DONE_MANUAL_LEFT = ("NOT_RUN", ["NOT_RUN", "PASS"])        # TC-001 manual, TC-002 code
ALL_DONE = ("FAIL", ["PASS", "FAIL"])


@pytest.fixture
def automated(client, card_flow, admin_user, source, ai_starts):  # noqa: F811
    """A one-stage test card open in its run whose scenario has a manual (TC-001) and a code (TC-002) Case."""
    return start_card(client, card_flow, admin_user, SCENARIO_AUTOMATED)


def bound(flow, run, user):
    scenario = documents.get_by_id(run["scenario"]["doc_id"])
    return ts_code_first.binding(flow["group_id"], run["run_id"], run["node_key"], run["attempt_id"],
                                 user["user_id"], flow["project_id"], scenario)


def code_run_end(flow, run, user, *, status="passed", error=None):
    """The end of a code run bound to the card, as ``spec_execution`` hands it on."""
    meta = {spec_execution.GRAPH_CODE_RUN: bound(flow, run, user)}
    ts_code_first.after_code_run({"run_id": "run-code", "status": status, "error": error,
                                  "result_meta": json.dumps(meta)})


def test_the_state_tells_whether_the_code_cases_still_have_to_run(card_flow, admin_user, automated):  # noqa: F811
    scenario = automated["scenario"]
    assert ts_code_first.state(scenario, automated["attempt_id"]) == ts_code_first.NEEDED
    record(scenario, CODE_DONE_MANUAL_LEFT, SOURCE_A)
    assert ts_code_first.state(scenario, automated["attempt_id"]) == ts_code_first.DONE
    assert ts_code_first.recorded_case_ids(scenario, automated["attempt_id"]) == {spec.case_id_key("TC-002")}


def test_a_scenario_without_code_cases_has_nothing_to_run(client, card_flow, admin_user, source, ai_starts):  # noqa: F811
    run = start_card(client, card_flow, admin_user, SCENARIO)
    assert ts_code_first.state(run["scenario"], run["attempt_id"]) == ts_code_first.NONE


def test_the_writer_ending_hands_the_code_cases_to_a_server_run_instead_of_failing(
        card_flow, admin_user, automated, code_run_starts, monkeypatch):  # noqa: F811
    started = code_run_starts
    work = ai_result_stage(card_flow, automated, monkeypatch)
    work["issued_to"] = admin_user["user_id"]

    assert ts_execution.finish(work) is True

    assert [(b["node_key"], b["attempt_id"], b["ts_doc_id"]) for b in started] == [
        (automated["node_key"], automated["attempt_id"], automated["scenario"]["doc_id"])]
    node = flow_graph.node_row(automated["run_id"], automated["node_key"])
    assert (node["status"], node["dispatch_error_code"]) == ("open", None), node
    assert sa.store.read(automated["attempt_id"], sa.RESULT, 0)["stage_state"] != sa.FAILED


def test_a_code_run_that_leaves_nothing_takes_the_report_and_asks_no_ai(
        card_flow, admin_user, automated, ai_starts, monkeypatch):  # noqa: F811
    ai_result_stage(card_flow, automated, monkeypatch)
    record(automated["scenario"], ALL_DONE, SOURCE_A)
    asked = len(ai_starts.jobs)

    code_run_end(card_flow, automated, admin_user)

    assert len(ai_starts.jobs) == asked                                 # no AI for a card with nothing left
    node = flow_graph.node_row(automated["run_id"], automated["node_key"])
    assert node["result_doc_id"] and node["status"] in ("review", "done"), node
    assert test_run_service.tsr_gate_state(documents.get_by_id(node["result_doc_id"]))["overall"] == "FAIL"


def test_a_code_run_that_leaves_manual_cases_asks_the_ai_for_those_only(
        card_flow, admin_user, automated, ai_starts, monkeypatch):  # noqa: F811
    ai_result_stage(card_flow, automated, monkeypatch)
    record(automated["scenario"], CODE_DONE_MANUAL_LEFT, SOURCE_A)
    asked = len(ai_starts.jobs)

    code_run_end(card_flow, automated, admin_user)

    jobs = ai_starts.jobs[asked:]
    assert [(job["node_key"], job["stage"]) for job in jobs] == [(automated["node_key"], "result")]
    node = flow_graph.node_row(automated["run_id"], automated["node_key"])
    assert (node["status"], node["result_doc_id"]) == ("open", None), node


def test_an_idle_run_goes_running_before_the_ai_is_asked_for_the_cases_left(
        card_flow, admin_user, automated, ai_starts, monkeypatch):  # noqa: F811
    """Nothing worked while the code run ran, so the run went idle: it is woken before the AI is requested."""
    from flowgate.infra.db.connection import get_store
    ai_result_stage(card_flow, automated, monkeypatch)
    get_store()._execute("UPDATE graph_runs SET status = 'idle' WHERE run_id = ?", [automated["run_id"]])
    record(automated["scenario"], CODE_DONE_MANUAL_LEFT, SOURCE_A)
    asked = len(ai_starts.jobs)

    code_run_end(card_flow, automated, admin_user)

    assert [job["node_key"] for job in ai_starts.jobs[asked:]] == [automated["node_key"]]
    assert flow_graph.run_row(automated["run_id"])["status"] == "running"


def test_a_code_run_that_records_no_code_result_stops_the_card_with_its_error(
        card_flow, admin_user, automated, ai_starts, monkeypatch):  # noqa: F811
    ai_result_stage(card_flow, automated, monkeypatch)
    asked = len(ai_starts.jobs)

    code_run_end(card_flow, automated, admin_user, status="failed", error="basis_capture_failed")

    assert len(ai_starts.jobs) == asked                                 # the AI is never handed the code Cases
    node = flow_graph.node_row(automated["run_id"], automated["node_key"])
    assert node["dispatch_error_code"] == "test_code_run_failed:basis_capture_failed", node
    assert sa.store.read(automated["attempt_id"], sa.RESULT, 0)["stage_state"] == sa.FAILED


def test_a_cancelled_code_run_leaves_the_card_to_a_command(
        card_flow, admin_user, automated, ai_starts, monkeypatch):  # noqa: F811
    ai_result_stage(card_flow, automated, monkeypatch)
    asked = len(ai_starts.jobs)

    code_run_end(card_flow, automated, admin_user, status="cancelled")

    assert len(ai_starts.jobs) == asked
    node = flow_graph.node_row(automated["run_id"], automated["node_key"])
    assert (node["status"], node["dispatch_error_code"]) == ("open", None), node


def test_the_code_run_is_admitted_on_the_attempt_source_and_bound_to_the_card(
        card_flow, admin_user, automated, code_run_admissions, monkeypatch):  # noqa: F811
    from flowgate.flow.graph.store import run_store
    admitted = code_run_admissions()
    ai_result_stage(card_flow, automated, monkeypatch)
    card = bound(card_flow, automated, admin_user)

    ts_code_first.start_code_run(card)

    [(doc_id, options)] = admitted
    assert doc_id == automated["scenario"]["doc_id"] and options["case_id"] is None
    assert options["graph_code_run"] == card
    token = options["execution_token"]
    assert (token["action_scope"], token["doc_ref"]) == ("test_run", automated["scenario"]["doc_id"])
    mapped = run_store._one("SELECT attempt_id, stage, map_kind FROM graph_run_token_map WHERE token_id = ?",
                            [token["token_id"]])
    assert mapped == {"attempt_id": automated["attempt_id"], "stage": "result", "map_kind": run_store.MAP_ATTEMPT}


def test_a_code_run_that_cannot_be_admitted_stops_the_card_with_the_refusal(
        card_flow, admin_user, automated, ai_starts, code_run_admissions, monkeypatch):  # noqa: F811
    from fastapi import HTTPException

    code_run_admissions(HTTPException(status_code=409, detail={"error": "git_integration_disabled"}))
    ai_result_stage(card_flow, automated, monkeypatch)
    asked = len(ai_starts.jobs)

    ts_code_first.start_code_run(bound(card_flow, automated, admin_user))

    assert len(ai_starts.jobs) == asked
    node = flow_graph.node_row(automated["run_id"], automated["node_key"])
    assert node["dispatch_error_code"] == "test_code_run_refused:git_integration_disabled", node


class _Ctx:
    def __init__(self, flow, run):
        self.flow_id, self.run_id, self.project_id, self.jobs = flow["group_id"], run["run_id"], flow["project_id"], []


def test_a_two_stage_result_stage_waits_for_its_code_run_before_any_ai(card_flow, admin_user, automated):  # noqa: F811
    ctx = _Ctx(card_flow, automated)
    a = {"attempt_id": automated["attempt_id"]}

    assert ts_code_first.hold(ctx, automated["node"], a, admin_user["user_id"], automated["scenario"]["doc_id"])
    assert len(ctx.jobs) == 1                                           # the code run is admitted after the commit

    record(automated["scenario"], CODE_DONE_MANUAL_LEFT, SOURCE_A)
    later = _Ctx(card_flow, automated)
    assert not ts_code_first.hold(later, automated["node"], a, admin_user["user_id"], automated["scenario"]["doc_id"])
    assert later.jobs == []                                             # code Cases run: the AI goes on


ONE_STAGE = {"instruction_type": None, "result_type": "TSR"}


@pytest.fixture
def writer_requests(monkeypatch):
    """The result stage's AI write requests (their jobs), recorded instead of starting an AI; the report line counts as
    not written so the stage asks its writer."""
    asked = []
    monkeypatch.setattr(sa, "written_result", lambda *args, **kwargs: None)
    monkeypatch.setattr(sa, "_write_job", lambda *args, **kwargs: {"node_key": args[1]["node_key"]})
    monkeypatch.setattr(sa, "_request", lambda a, job: asked.append(job))
    return asked


def _one_stage_writer(flow, run):
    ctx = _Ctx(flow, run)
    a = {"attempt_id": run["attempt_id"], "actor": sa.AI, "stage_state": sa.ACTIVE}
    return ctx, a


def test_a_one_stage_scenario_written_beforehand_runs_its_code_cases_before_any_ai(
        card_flow, admin_user, automated, code_run_starts, writer_requests):  # noqa: F811
    """The scenario was written before the run (a person or a chat) and never run: no AI is asked to write or
    confirm it -- the code run is admitted at once, as a two-stage card's is."""
    ctx, a = _one_stage_writer(card_flow, automated)

    error = sa.act_result_stage(ctx, automated["node"], a, admin_user["user_id"], automated["scenario"]["doc_id"],
                                ONE_STAGE)

    assert error is None and writer_requests == []                       # no scenario request
    for job in ctx.jobs:
        job()
    assert [(b["node_key"], b["attempt_id"], b["ts_doc_id"]) for b in code_run_starts] == [
        (automated["node_key"], automated["attempt_id"], automated["scenario"]["doc_id"])]


def test_a_one_stage_scenario_written_beforehand_without_code_cases_asks_the_ai_for_its_cases_only(
        client, card_flow, admin_user, source, ai_starts, writer_requests):  # noqa: F811
    run = start_card(client, card_flow, admin_user, SCENARIO)
    ctx, a = _one_stage_writer(card_flow, run)

    assert sa.act_result_stage(ctx, run["node"], a, admin_user["user_id"], run["scenario"]["doc_id"],
                               ONE_STAGE) is None

    assert [job.get(ts_code_first.CASES_LEFT) for job in writer_requests] == [True]   # the result-entry request


def test_a_one_stage_scenario_that_has_run_goes_to_its_writer_first(
        card_flow, admin_user, automated, code_run_starts, writer_requests):  # noqa: F811
    """A scenario with a test run (a later attempt, a rerun after its review) is no scenario written beforehand: the
    writer may correct it first, as before."""
    record(automated["scenario"], ("FAIL", ["NOT_RUN", "FAIL"]), SOURCE_A)
    assert not ts_code_first.prewritten(documents.get_by_id(automated["scenario"]["doc_id"]))
    ctx, a = _one_stage_writer(card_flow, automated)

    assert sa.act_result_stage(ctx, automated["node"], a, admin_user["user_id"], automated["scenario"]["doc_id"],
                               ONE_STAGE) is None

    assert [job.get(ts_code_first.CASES_LEFT) for job in writer_requests] == [None]   # the scenario request
    assert code_run_starts == []


def test_written_beforehand_is_a_scenario_with_cases_and_no_run(card_flow, automated):  # noqa: F811
    assert ts_code_first.prewritten(documents.get_by_id(automated["scenario"]["doc_id"]))
    assert not ts_code_first.prewritten(None)
    assert not sa._prewritten_scenario(None)


def test_a_code_run_refused_with_a_reason_names_it_on_the_card(
        card_flow, admin_user, automated, ai_starts, code_run_admissions, monkeypatch):  # noqa: F811
    from fastapi import HTTPException

    code_run_admissions(HTTPException(status_code=409, detail={
        "error": spec_execution.ATTEMPT_WORKTREE_PREPARE_FAILED, "reason": "group_input_missing"}))
    ai_result_stage(card_flow, automated, monkeypatch)

    ts_code_first.start_code_run(bound(card_flow, automated, admin_user))

    node = flow_graph.node_row(automated["run_id"], automated["node_key"])
    assert node["dispatch_error_code"] == \
        "test_code_run_refused:attempt_worktree_prepare_failed:group_input_missing", node


def test_a_code_run_on_an_attempt_no_ai_prepared_has_its_tree_made_first(automated, attempt_tree_preparations):  # noqa: F811
    """A two-stage card whose scenario a person wrote: no AI of the attempt started, so no attempt tree exists when the
    code run comes first. The admission makes it (as an AI execution would) before it reads the availability."""
    prepared = attempt_tree_preparations()
    scenario = documents.get_by_id(automated["scenario"]["doc_id"])

    spec_execution.run_availability(scenario, {"token_id": "tok-code"})
    assert prepared == []                                               # a person's run / [run again]: as before
    spec_execution.run_availability(scenario, {"token_id": "tok-code"}, prepare=True)
    assert prepared == [("tok-code", {"project_id": scenario["project_id"], "group_id": scenario["group_id"]})]


def test_a_code_run_whose_attempt_tree_cannot_be_made_is_refused_with_the_cause(
        card_flow, admin_user, automated, attempt_tree_preparations):  # noqa: F811
    from fastapi import HTTPException
    from flowgate.flow.graph.ports import graph_source_hooks

    attempt_tree_preparations(graph_source_hooks.GraphSourceError("graph_worktree_unavailable",
                                                                  reason="group_input_missing"))

    with pytest.raises(HTTPException) as refused:
        spec_execution.admit(automated["scenario"]["doc_id"], case_id=None, runner_id=admin_user["user_id"],
                             locale="ko", triggered_via="token", execution_token={"token_id": "tok-code"},
                             graph_code_run=bound(card_flow, automated, admin_user))

    assert refused.value.status_code == 409
    assert (refused.value.detail["error"], refused.value.detail["reason"]) == (
        spec_execution.ATTEMPT_WORKTREE_PREPARE_FAILED, "group_input_missing")