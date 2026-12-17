"""While the server runs a TEST card's code Cases its Graph run is worked on (``ts_code_first.working`` through
``settle.working``): a running run does not go idle between the result stage's opening and the code run's admission,
while the run is queued or runs, nor between its end and the card's next step -- and a stopped run is not woken by it."""
import json

import pytest

from flowgate.ai.invoke import spec_execution
from flowgate.flow.card.settings import ts_code_first, ts_execution
from flowgate.workspace.document.repository import documents

from testkit.fakes.card_test_report import (  # noqa: F401
    ai_result_stage, code_run_admissions, code_run_clock, code_run_starts, code_runs_expected, graph_settlements,
    source)
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401  (fixtures)
from testkit.fakes.flow_graph import ai_starts  # noqa: F401  (fixture)
from testkit.seed import flow_graph
from testkit.seed.card_test_report import SCENARIO_AUTOMATED, SOURCE_A, record, start_card

ALL_DONE = ("FAIL", ["PASS", "FAIL"])


@pytest.fixture
def automated(client, card_flow, admin_user, source, ai_starts, code_runs_expected):  # noqa: F811
    """A one-stage test card open in its run whose scenario has a manual (TC-001) and a code (TC-002) Case."""
    return start_card(client, card_flow, admin_user, SCENARIO_AUTOMATED)


class _Ctx:
    def __init__(self, flow, run):
        self.flow_id, self.run_id, self.project_id, self.jobs = flow["group_id"], run["run_id"], flow["project_id"], []


def bound(flow, run, user):
    scenario = documents.get_by_id(run["scenario"]["doc_id"])
    return ts_code_first.binding(flow["group_id"], run["run_id"], run["node_key"], run["attempt_id"],
                                 user["user_id"], flow["project_id"], scenario)


def code_run_end(flow, run, user, *, status="passed"):
    """The end of a code run bound to the card, as ``spec_execution`` hands it on."""
    meta = {spec_execution.GRAPH_CODE_RUN: bound(flow, run, user)}
    ts_code_first.after_code_run({"run_id": "run-code", "status": status, "error": None,
                                  "result_meta": json.dumps(meta)})


def run_working(flow, run_id):
    """``settle.working`` of the Graph run as a settlement reads it."""
    from flowgate.flow.graph.engine.run import apply as run_apply
    from flowgate.flow.graph.run.execution import settle
    from flowgate.flow.graph.store import run_store
    ctx = run_apply.load_context(run_store.run_by_id(run_id), flow["project_id"], None)
    return settle.working(ctx, run_store.node_runs(run_id))


def bound_test_run(flow, run, user):
    """A queued (running) test run of the card's scenario bound to it (``graph_code_run``)."""
    from flowgate.delivery.verify.repository import ts_runs
    scenario = documents.get_by_id(run["scenario"]["doc_id"])
    made = ts_runs.insert_run(doc_id=scenario["doc_id"], revision_no=int(scenario.get("revision_no") or 0),
                              triggered_via="token", runner_id=user["user_id"], cases=[])
    ts_runs.set_run_result_meta(made["run_id"], json.dumps(
        {spec_execution.GRAPH_CODE_RUN: bound(flow, run, user)}, ensure_ascii=False))
    return made["run_id"]


def set_test_run_status(test_run_id, status):
    from flowgate.infra.db.connection import get_store
    get_store()._execute("UPDATE test_runs SET status = ? WHERE run_id = ?", [status, test_run_id])


def test_the_code_run_port_is_registered(store):
    """The start sequence (``store`` makes its registrations) connects the port: run alone, the file passes too."""
    from flowgate.flow.graph.ports import card_settings_ports
    assert card_settings_ports.registered(card_settings_ports.CODE_RUN_WORKING)


def test_a_running_run_stays_working_from_the_opening_until_its_code_run_hands_the_card_on(
        card_flow, admin_user, automated, ai_starts, graph_settlements, monkeypatch):  # noqa: F811
    """The opening that holds for the code run is followed by its settlement in the same guard, before the run is
    admitted: the run does not go idle there (``run_idle`` 0.07 s after the start), nor complete before the card does."""
    ai_result_stage(card_flow, automated, monkeypatch)
    assert not run_working(card_flow, automated["run_id"])               # the writer ended: nothing works

    ctx = _Ctx(card_flow, automated)
    assert ts_code_first.hold(ctx, automated["node"], {"attempt_id": automated["attempt_id"]},
                              admin_user["user_id"], automated["scenario"]["doc_id"])
    assert run_working(card_flow, automated["run_id"])                   # before its job admits the run

    record(automated["scenario"], ALL_DONE, SOURCE_A)
    settled = graph_settlements(automated["run_id"])
    code_run_end(card_flow, automated, admin_user)

    # the report is taken and the run judged again with nothing of the code run left working (a settlement inside
    # the hand-on, if any, still finds it working)
    assert settled and settled[-1] == (card_flow["group_id"], False), settled
    node = flow_graph.node_row(automated["run_id"], automated["node_key"])
    assert node["result_doc_id"] and node["status"] in ("review", "done"), node


def test_the_writer_ending_on_code_cases_keeps_the_run_working_until_they_ran(
        card_flow, admin_user, automated, code_run_starts, monkeypatch):  # noqa: F811
    work = ai_result_stage(card_flow, automated, monkeypatch)
    work["issued_to"] = admin_user["user_id"]

    assert ts_execution.finish(work) is True

    assert code_run_starts and run_working(card_flow, automated["run_id"])
    assert flow_graph.run_row(automated["run_id"])["status"] == "running"


def test_a_queued_or_running_bound_test_run_keeps_the_run_working(
        card_flow, admin_user, automated, monkeypatch):  # noqa: F811
    """A run longer than the opening's expectation (or one a restart left) is read from the test run itself."""
    ai_result_stage(card_flow, automated, monkeypatch)
    test_run = bound_test_run(card_flow, automated, admin_user)

    assert run_working(card_flow, automated["run_id"])
    set_test_run_status(test_run, "cancelling")
    assert run_working(card_flow, automated["run_id"])
    set_test_run_status(test_run, "passed")
    assert not run_working(card_flow, automated["run_id"])


def test_a_test_run_bound_to_another_graph_run_keeps_this_one_idle(
        card_flow, admin_user, automated, monkeypatch):  # noqa: F811
    ai_result_stage(card_flow, automated, monkeypatch)
    bound_test_run(card_flow, {**automated, "run_id": "grun_other"}, admin_user)

    assert not run_working(card_flow, automated["run_id"])


def test_an_expectation_whose_job_never_ran_ends_with_its_ttl(
        card_flow, admin_user, automated, code_run_clock, monkeypatch):  # noqa: F811
    ai_result_stage(card_flow, automated, monkeypatch)
    ts_code_first.expect(bound(card_flow, automated, admin_user))
    assert ts_code_first.working(automated["run_id"])

    code_run_clock(ts_code_first.EXPECT_TTL_SEC + 1)
    assert not ts_code_first.working(automated["run_id"])


def test_a_stopped_run_is_not_woken_by_its_code_run(card_flow, admin_user, automated, monkeypatch):  # noqa: F811
    """A Stop while the code Cases run leaves the run idle (stopped): its code run does not make it running again."""
    from flowgate.flow.graph.engine.run import apply as run_apply
    from flowgate.flow.graph.run.execution import settle
    from flowgate.flow.graph.store import run_store
    from flowgate.infra.db.connection import get_store
    ai_result_stage(card_flow, automated, monkeypatch)
    ts_code_first.expect(bound(card_flow, automated, admin_user))
    bound_test_run(card_flow, automated, admin_user)
    get_store()._execute("UPDATE graph_runs SET status = 'idle', idle_reason = 'stopped' WHERE run_id = ?",
                         [automated["run_id"]])

    assert not run_working(card_flow, automated["run_id"])
    ctx = run_apply.load_context(run_store.run_by_id(automated["run_id"]), card_flow["project_id"], None)
    assert settle.settle_plan(ctx) is None                               # stopped until the next command


def test_a_code_run_refused_judges_the_run_with_nothing_left_working(
        card_flow, admin_user, automated, code_run_admissions, graph_settlements, monkeypatch):  # noqa: F811
    from fastapi import HTTPException
    code_run_admissions(HTTPException(status_code=409, detail={"error": "git_integration_disabled"}))
    ai_result_stage(card_flow, automated, monkeypatch)
    card = bound(card_flow, automated, admin_user)
    ts_code_first.expect(card)
    settled = graph_settlements(automated["run_id"])

    ts_code_first.start_code_run(card)

    assert settled and settled[-1] == (card_flow["group_id"], False), settled   # the card's error, not left running


def test_a_cancelled_code_run_judges_the_run_again(
        card_flow, admin_user, automated, ai_starts, graph_settlements, monkeypatch):  # noqa: F811
    """A person cancelled the code run: the card waits for a command and the run, no longer worked on, is judged again
    (idle) instead of staying running with nothing going on."""
    ai_result_stage(card_flow, automated, monkeypatch)
    ts_code_first.expect(bound(card_flow, automated, admin_user))
    settled = graph_settlements(automated["run_id"])

    code_run_end(card_flow, automated, admin_user, status="cancelled")

    assert settled == [(card_flow["group_id"], False)]
    node = flow_graph.node_row(automated["run_id"], automated["node_key"])
    assert (node["status"], node["dispatch_error_code"]) == ("open", None), node
