"""Test card scenario service (F198-4 design 3.0-3.3, 3.7): securing a card's scenario, who writes a code case
result, when a code case passes, judging a case that never ran, and what a re-run adds."""
import pytest

from flowgate.delivery.verify.repository import scenario_store
from flowgate.delivery.verify.repository import ts_runs
from flowgate.delivery.verify.runs import basis
from flowgate.flow.card.scenario import executor, service
from flowgate.workspace.document.repository import documents
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import (  # noqa: F401 -- fixtures
    refused_evidence_upload, scenario_engine, scenario_unseen)
from testkit.seed import flow_card

CODE = {"check_method": "code", "run_command": "pytest -q tests/test_a.py", "expected": "exit 0"}
MANUAL = {"check_method": "manual", "checker": "ai", "procedure": "open the page", "expected": "a list"}


def _case(label, definition, **more):
    return {"case_label": label, "title": label, **definition, **more}


@pytest.fixture
def flow(card_flow):
    return card_flow


@pytest.fixture
def card(flow, admin_user):
    return flow_card.test_card(flow, admin_user)


@pytest.fixture
def scenario(flow, card, admin_user):
    row, made = service.ensure_scenario(flow["group_id"], card["node_key"], by=admin_user["user_id"])
    assert made
    return row


@pytest.fixture
def actor(admin_user):
    return {"kind": "human", "user_id": admin_user["user_id"], "name": "tester", "is_admin": True}


def _ts_documents(store, flow):
    return sorted(row["doc_id"] for row in store._fetch_all(
        "SELECT doc_id FROM documents WHERE group_id = ? AND type_code = 'TS'", [flow["group_id"]]))


def _count(store, sql):
    return store._fetch_one(sql, [])["n"]


def _counts(store):
    return {"case_runs": _count(store, "SELECT COUNT(*) AS n FROM test_case_runs"),
            "jobs": _count(store, "SELECT COUNT(*) AS n FROM test_runs"),
            "run_cases": _count(store, "SELECT COUNT(*) AS n FROM test_run_cases"),
            "records": _count(store, "SELECT COUNT(*) AS n FROM test_runs WHERE contract_version = 2")}


def _run_job(runs):
    job = ts_runs.get_run(runs[0]["engine_job_id"])
    executor.execute(job)
    return ts_runs.get_run(job["run_id"])


# ── 3.0 securing the scenario ──────────────────────────────────────────────────────────────────────────────────────

def test_securing_twice_or_concurrently_keeps_one_scenario_and_one_anchor(store, flow, card, admin_user, scenario,
                                                                         scenario_unseen):
    again, made = service.ensure_scenario(flow["group_id"], card["node_key"], by=admin_user["user_id"])
    assert made is False and again["scenario_id"] == scenario["scenario_id"]
    anchor = documents.get_by_id(scenario["anchor_doc_id"])
    assert anchor["type_code"] == "TS" and flow_card.line_document(flow, card, "scenario")["doc_id"] == anchor["doc_id"]
    before = _ts_documents(store, flow)

    # A concurrent call read "no scenario" before the first one committed: its anchor, line and row roll back.
    with scenario_unseen():
        lost, made = service.ensure_scenario(flow["group_id"], card["node_key"], by=admin_user["user_id"])

    assert made is False and lost["scenario_id"] == scenario["scenario_id"]
    assert _ts_documents(store, flow) == before
    assert flow_card.line_document(flow, card, "scenario")["doc_id"] == scenario["anchor_doc_id"]
    assert _count(store, "SELECT COUNT(*) AS n FROM test_scenarios") == 1


def test_only_a_test_card_gets_a_scenario(flow, admin_user):
    work = flow_card.custom_card(flow, admin_user)
    with pytest.raises(service.HTTPException) as refused:
        service.ensure_scenario(flow["group_id"], work["node_key"], by=admin_user["user_id"])
    assert refused.value.detail["error"] == "test_card_not_found"


# ── 3.2 code case results are the server's ─────────────────────────────────────────────────────────────────────────

def test_a_code_case_result_is_written_by_the_server_only(scenario, actor):
    code, = service.register_cases(scenario, [_case("TC-001", CODE)], by="ai")
    run, = service.start_runs(scenario, [code["case_id"]], actor)
    assert run["actor_kind"] == "server" and run["engine_job_id"]

    with pytest.raises(service.HTTPException) as refused:
        service.record_result(run, {"state": "done", "outcome": "pass"}, actor)

    assert refused.value.status_code == 409 and refused.value.detail["error"] == service.CODE_CASE_SERVER_ONLY
    assert scenario_store.get_run(run["exec_id"])["state"] == "running"


def test_exit_zero_without_the_runs_own_output_file_is_not_a_pass(store, scenario, actor):
    code, = service.register_cases(scenario, [_case("TC-001", CODE)], by="ai")
    run, = service.start_runs(scenario, [code["case_id"]], actor)

    assert service.judge_code_run(run["exec_id"], exit_code=0) == ("broken", None, service.OUTPUT_EVIDENCE_MISSING)
    scenario_store.insert_evidence(code["case_id"], attachment_id=1, kind="output", created_by_kind="ai",
                                   exec_id=run["exec_id"], content_sha256="0" * 64)
    assert service.judge_code_run(run["exec_id"], exit_code=0)[0] == "broken"      # not the server's output
    assert service.judge_code_run(run["exec_id"], exit_code=1) == ("done", "fail", None)
    scenario_store.insert_evidence(code["case_id"], attachment_id=2, kind="output", created_by_kind="server",
                                   exec_id=run["exec_id"], content_sha256="1" * 64)
    assert service.judge_code_run(run["exec_id"], exit_code=0) == ("done", "pass", None)


def test_an_executed_exit_zero_whose_output_file_was_not_kept_is_broken(scenario, actor, scenario_engine,
                                                                        refused_evidence_upload):
    code, = service.register_cases(scenario, [_case("TC-001", CODE)], by="ai")
    scenario_engine(exit_code=0)
    runs = service.start_runs(scenario, [code["case_id"]], actor)
    _run_job(runs)

    run = scenario_store.get_run(runs[0]["exec_id"])
    assert run["exit_code"] == 0 and run["state"] == "broken" and run["outcome"] is None
    assert run["broken_reason"] == service.OUTPUT_EVIDENCE_MISSING


def test_rerunning_n_code_cases_adds_n_runs_and_one_engine_job(store, scenario, actor, scenario_engine):
    cases = service.register_cases(scenario, [_case("TC-001", CODE), _case("TC-002", CODE)], by="ai")
    ids = [case["case_id"] for case in cases]
    calls = scenario_engine()
    first = service.start_runs(scenario, ids, actor)
    assert _run_job(first)["status"] == "passed"
    before = _counts(store)

    again = service.start_runs(scenario, ids, actor)
    job = _run_job(again)

    after = _counts(store)
    assert after["case_runs"] - before["case_runs"] == 2 and after["jobs"] - before["jobs"] == 1
    assert after["run_cases"] == before["run_cases"] and after["records"] == before["records"]
    assert job["case_total"] == 0 and len(calls) == 4
    for run in again:
        row = scenario_store.get_run(run["exec_id"])
        assert (row["state"], row["outcome"], row["actor_kind"]) == ("done", "pass", "server")
        assert row["engine_job_id"] == job["run_id"] and row["basis_id"]
        assert [e["kind"] for e in scenario_store.list_run_evidence(run["exec_id"])].count("output") == 1
    # the first runs stay as history
    assert all(scenario_store.get_run(run["exec_id"])["outcome"] == "pass" for run in first)


def test_a_second_code_run_waits_for_the_scenarios_engine_job(scenario, actor):
    one, two = service.register_cases(scenario, [_case("TC-001", CODE), _case("TC-002", CODE)], by="ai")
    service.start_runs(scenario, [one["case_id"]], actor)
    with pytest.raises(service.HTTPException) as refused:
        service.start_runs(scenario, [two["case_id"]], actor)
    assert refused.value.detail["error"] == service.RUN_IN_PROGRESS
    assert scenario_store.list_runs(two["case_id"]) == []


# ── 3.3 judging a case that never ran ──────────────────────────────────────────────────────────────────────────────

def test_a_case_never_run_is_judged_without_a_run(store, scenario, actor):
    manual, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    runs_before = _count(store, "SELECT COUNT(*) AS n FROM test_case_runs")
    with pytest.raises(service.HTTPException) as refused:
        service.record_reviews(scenario, [{"case_id": manual["case_id"], "verdict": "pass"}],
                               reviewer_kind="ai", reviewer_name="reviewer")
    assert refused.value.detail["error"] == "no_run_verdict_fail_only"

    review, = service.record_reviews(scenario, [{"case_id": manual["case_id"], "verdict": "fail",
                                                 "note": "not run"}], reviewer_kind="ai", reviewer_name="reviewer")

    assert review["exec_id"] is None and review["definition_version"] == 1
    assert review["note"] is None                                   # a verdict keeps no note: the reason is a remark
    assert _count(store, "SELECT COUNT(*) AS n FROM test_case_runs") == runs_before
    state = service.case_states(scenario, [manual])[manual["case_id"]]
    assert (state["run_state"], state["review_result"]) == (service.NOT_RUN, service.REVIEW_FAIL_NO_RUN)

    run, = service.start_runs(scenario, [manual["case_id"]], actor)
    service.record_result(run, {"state": "done", "outcome": "pass"}, actor)
    with pytest.raises(service.HTTPException) as refused:
        service.record_reviews(scenario, [{"case_id": manual["case_id"], "verdict": "fail"}],
                               reviewer_kind="ai", reviewer_name="reviewer")
    assert refused.value.detail["error"] == service.EXEC_REQUIRED
    assert service.case_states(scenario, [manual])[manual["case_id"]]["review_result"] == service.REVIEW_WAITING


def test_a_definition_change_needs_a_new_run_and_a_new_review(scenario, actor):
    manual, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    run, = service.start_runs(scenario, [manual["case_id"]], actor)
    service.record_result(run, {"state": "done", "outcome": "pass"}, actor)
    service.record_reviews(scenario, [{"case_id": manual["case_id"], "exec_id": run["exec_id"], "verdict": "pass"}],
                           reviewer_kind="ai", reviewer_name="reviewer")

    changed = service.update_case(manual, {"expected": "two lists", "expected_definition_version": 1}, by="ai")

    assert changed["definition_version"] == 2
    state = service.case_states(scenario, [changed])[manual["case_id"]]
    assert (state["run_state"], state["rerun_reason"]) == (service.RERUN, service.RERUN_DEFINITION)
    assert state["previous_run"]["exec_id"] == run["exec_id"] and state["review"] is None
    assert (state["previous_review"]["exec_id"], state["previous_review"]["verdict"]) == (run["exec_id"], "pass")
    with pytest.raises(service.HTTPException) as refused:
        service.record_reviews(scenario, [{"case_id": manual["case_id"], "exec_id": run["exec_id"],
                                           "verdict": "pass"}], reviewer_kind="ai", reviewer_name="reviewer")
    assert refused.value.detail["error"] == service.STALE_RUN
    assert len(scenario_store.list_reviews(manual["case_id"])) == 1

    service.record_reviews(scenario, [{"case_id": manual["case_id"], "verdict": "fail"}],
                           reviewer_kind="ai", reviewer_name="reviewer")
    state = service.case_states(scenario, [changed])[manual["case_id"]]
    assert state["review_result"] == service.REVIEW_FAIL_NO_RUN and state["previous_review"] is None


def test_a_stale_reason_of_a_case_basis_is_its_definition_version():
    stored = {"case_definition": {"case_id": "tc_1", "definition_version": 1}, "source": {}, "test_assets": {}}
    live = {"case_definition": {"case_id": "tc_1", "definition_version": 2}, "source": {}, "test_assets": {}}
    assert basis._stale_reasons(stored, live) == [basis.REASON_DEFINITION]
    assert basis._stale_reasons({"ts_revision_no": 1}, {"ts_revision_no": 2})[0] == basis.REASON_TS_REVISION
