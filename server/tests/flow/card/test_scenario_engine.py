"""Test card scenario engine (F198-4 design 2.1, 3.2, 3.7): where a target alone runs, the server's output file
of every exit, the engine's phase while a run waits, and the change number of every run the server ends."""
import pytest

from flowgate.delivery.verify.repository import scenario_store
from flowgate.delivery.verify.repository import ts_runs
from flowgate.flow.card.scenario import executor, service
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import (  # noqa: F401 -- fixtures
    scenario_engine, scenario_evidence_limit, scenario_queue)
from testkit.seed import flow_card

CODE = {"check_method": "code", "run_command": "pytest -q tests/test_a.py", "expected": "exit 0"}
MANUAL = {"check_method": "manual", "checker": "ai", "procedure": "open the page", "expected": "a list"}
AUTOMATED = {"check_method": "code", "automation_ref": "server/tests/test_a.py::test_one", "run_cwd": "server",
             "expected": "exit 0"}
PASS = {"state": "done", "outcome": "pass"}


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


def _refused(call, *args, **kwargs):
    with pytest.raises(service.HTTPException) as refused:
        call(*args, **kwargs)
    return refused.value.status_code, refused.value.detail["error"]


def _change_seq(scenario):
    return scenario_store.get_scenario(scenario["scenario_id"])["change_seq"]


def _run_job(runs):
    job = ts_runs.get_run(runs[0]["engine_job_id"])
    executor.execute(job)
    return ts_runs.get_run(job["run_id"])


# ── 3.7 the code case engine ───────────────────────────────────────────────────────────────────────────────────────

def test_a_target_alone_runs_in_its_run_cwd(scenario, actor, scenario_queue):
    seen = scenario_queue(dirs=("server",))
    case, = service.register_cases(scenario, [_case("TC-001", AUTOMATED)], by="ai")
    runs = service.start_runs(scenario, [case["case_id"]], actor)

    _run_job(runs)

    (argv, cwd), = seen
    assert (cwd.name, cwd.parent.name) == ("server", "source") and "tests/test_a.py::test_one" in argv
    run = scenario_store.get_run(runs[0]["exec_id"])
    assert (run["state"], run["outcome"]) == ("done", "pass"), run["broken_reason"]


def test_a_run_cwd_outside_the_run_root_is_refused(scenario, actor, scenario_queue):
    seen = scenario_queue(dirs=("server",))
    case, = service.register_cases(scenario, [_case("TC-001", {**AUTOMATED, "run_cwd": "../x"})], by="ai")
    runs = service.start_runs(scenario, [case["case_id"]], actor)

    _run_job(runs)

    run = scenario_store.get_run(runs[0]["exec_id"])
    assert (run["state"], run["broken_reason"], seen) == ("broken", "command refused: command_invalid_cwd", [])


def _evidence_of(run):
    return [(row["kind"], row["created_by_kind"]) for row in scenario_store.list_run_evidence(run["exec_id"])]


def test_a_failing_exit_keeps_the_servers_output_and_its_log(scenario, actor, scenario_engine):
    scenario_engine(exit_code=1, status="FAIL")
    code, = service.register_cases(scenario, [_case("TC-001", CODE)], by="ai")
    runs = service.start_runs(scenario, [code["case_id"]], actor)

    _run_job(runs)

    run = scenario_store.get_run(runs[0]["exec_id"])
    assert (run["state"], run["outcome"]) == ("done", "fail")
    assert sorted(_evidence_of(run)) == [("log", "server"), ("output", "server")]


def test_the_last_evidence_slot_keeps_the_output_that_passes(scenario, actor, scenario_engine,
                                                             scenario_evidence_limit):
    scenario_engine(exit_code=0)
    scenario_evidence_limit(1)
    code, = service.register_cases(scenario, [_case("TC-001", CODE)], by="ai")
    runs = service.start_runs(scenario, [code["case_id"]], actor)

    _run_job(runs)

    run = scenario_store.get_run(runs[0]["exec_id"])
    assert (run["state"], run["outcome"]) == ("done", "pass"), run["broken_reason"]
    assert _evidence_of(run) == [("output", "server")]


def test_an_output_the_evidence_limit_refused_is_named_in_the_broken_reason(scenario, actor, scenario_engine,
                                                                            scenario_evidence_limit):
    scenario_engine(exit_code=0)
    code, = service.register_cases(scenario, [_case("TC-001", CODE)], by="ai")
    runs = service.start_runs(scenario, [code["case_id"]], actor)
    service.upload_evidence(runs[0], filename="note.txt", data=b"note\n", kind="file", actor=actor)
    scenario_evidence_limit(1)

    _run_job(runs)

    run = scenario_store.get_run(runs[0]["exec_id"])
    assert (run["state"], run["broken_reason"]) == ("broken", service.OUTPUT_EVIDENCE_MISSING + ": evidence_limit")


def test_the_same_bytes_as_another_authors_file_are_the_servers_own_output(scenario, actor, scenario_engine):
    scenario_engine(exit_code=0)
    code, = service.register_cases(scenario, [_case("TC-001", CODE)], by="ai")
    runs = service.start_runs(scenario, [code["case_id"]], actor)
    service.upload_evidence(runs[0], filename="note.txt", data=b"1 passed\n", kind="file", actor=actor)

    _run_job(runs)

    run = scenario_store.get_run(runs[0]["exec_id"])
    assert (run["state"], run["outcome"]) == ("done", "pass"), run["broken_reason"]
    assert {("file", "human"), ("output", "server")} <= set(_evidence_of(run))


def test_a_running_code_case_shows_its_engine_phase_and_a_lost_job_counts_as_a_change(scenario, actor):
    code, = service.register_cases(scenario, [_case("TC-001", CODE)], by="ai")
    run, = service.start_runs(scenario, [code["case_id"]], actor)

    state = service.case_states(scenario, [code])[code["case_id"]]
    assert state["engine"]["engine_job_id"] == run["engine_job_id"]
    assert state["engine"]["phase"] == executor.PHASE_QUEUED and state["engine"]["status"] == "running"

    ts_runs.mark_orphaned_running()                 # a restart failed the engine job
    seq = _change_seq(scenario)
    state = service.case_states(scenario, [code])[code["case_id"]]
    lost = scenario_store.get_run(run["exec_id"])
    assert (lost["state"], lost["broken_reason"]) == ("broken", service.ENGINE_JOB_LOST)
    assert state["engine"] is None and _change_seq(scenario) == seq + 1


def test_a_run_the_engine_could_not_prepare_keeps_the_cause(scenario, actor, scenario_engine):
    ran = scenario_engine(refusal="basis_capture_failed:build_timeout")
    code, = service.register_cases(scenario, [_case("TC-001", CODE)], by="ai")
    runs = service.start_runs(scenario, [code["case_id"]], actor)

    job = _run_job(runs)

    run = scenario_store.get_run(runs[0]["exec_id"])
    assert (run["state"], run["broken_reason"]) == ("broken", "basis_capture_failed: build_timeout")
    assert (job["error"], ran) == ("basis_capture_failed", [])


def test_a_result_after_a_definition_change_ends_the_run_and_counts_as_a_change(scenario, actor):
    manual, = service.register_cases(scenario, [_case("TC-001", MANUAL)], by="ai")
    run, = service.start_runs(scenario, [manual["case_id"]], actor)
    service.update_case(manual, {"expected": "two lists", "expected_definition_version": 1}, by="ai")
    seq = _change_seq(scenario)

    assert _refused(service.record_result, run, PASS, actor) == (409, service.DEFINITION_CHANGED)

    ended = scenario_store.get_run(run["exec_id"])
    assert (ended["state"], ended["broken_reason"]) == ("broken", service.DEFINITION_CHANGED)
    assert _change_seq(scenario) == seq + 1
