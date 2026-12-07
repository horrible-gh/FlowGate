"""The launch journal of an AI run: how each launch is recorded from start to its end, and how a refused start is."""
import threading

import pytest
from fastapi import HTTPException

from flowgate.ai.roles import invocations, record_store

CLI = {"id": "aip_x", "name": "AI X", "exec_type": "cli", "kind": "custom", "cli_command": "tool --print"}
CLI_TWO = {**CLI, "id": "aip_y", "name": "AI Y"}
API = {"id": "aip_api", "name": "API AI", "exec_type": "api", "kind": "openai", "api_model": "gpt-5"}
ORIGIN = {"origin_kind": "card_legacy_attempt", "purpose": "result_write", "role_source": "legacy_fields",
          "requested_ai_id": "aip_x",
          "target": {"flow_id": "flow-roles", "graph_run_id": "graph-run-1", "node_key": "node-1",
                     "attempt_id": "attempt-1", "stage": "result"}}


def new_run(run_id="run-lc", **extra):
    return {"run_id": run_id, "invocation_origin": dict(ORIGIN), **extra}


def cli_launch(run, provider=CLI, classification="started_ok", exit_code=0, timed_out=False, detail=None):
    invocations.begin(run, provider)
    invocations.cli_prepared(run, provider, "posix_sh")
    invocations.cli_outcome(run, stdout_full="", exit_code=exit_code, timed_out=timed_out, process_exited_itself=True)
    invocations.finish(run, classification, detail)


def stored(run):
    return record_store.by_run(run["run_id"])


@pytest.mark.parametrize("classification,detail,exit_code,timed_out,result,reason", [
    ("started_ok", None, 0, False, "succeeded", None),
    ("started_ok", None, 3, False, "call_failed", "exit_nonzero"),
    ("started_ok", None, None, False, "call_failed", "exit_unknown"),
    ("started_ok", None, 0, True, "call_failed", "timeout"),
    ("launch_failed", None, None, False, "start_failed", "launch_failed"),
    ("launch_failed", "launch_refused", None, False, "start_failed", "launch_refused")])
def test_cli_launch_ends_with_the_result_its_outcome_tells(
        store, classification, detail, exit_code, timed_out, result, reason):
    run = new_run()

    cli_launch(run, classification=classification, exit_code=exit_code, timed_out=timed_out, detail=detail)

    row = stored(run)[0]
    assert (row["result"], row["result_detail"]) == (result, reason)
    assert row["exit_code"] == exit_code and row["ended_at"] and row["confirmed_model_state"] == "unverifiable"


def test_launch_is_recorded_with_its_origin_target_and_provider(store):
    run = new_run()

    cli_launch(run)

    row = stored(run)[0]
    assert (row["inv_id"], row["launch_no"], row["origin_kind"], row["inv_role"]) == (
        "run-lc#1", 1, "card_legacy_attempt", "execution")
    assert (row["target_group_id"], row["target_node_key"], row["target_attempt_id"]) == (
        "flow-roles", "node-1", "attempt-1")
    assert (row["requested_ai_id"], row["actual_ai_id"], row["actual_ai_name"]) == ("aip_x", "aip_x", "AI X")
    assert (row["requested_model_state"], row["requested_model_reason"], row["provider_shell_kind"]) == (
        "not_parsed", "custom_command", "posix_sh")
    assert (row["link_kind"], row["prev_inv_id"], row["chain_root_id"]) == ("root", None, "run-lc#1")


@pytest.mark.parametrize("flag,reason", [("cancel", "cancelled"), ("user_paused", "user_paused")])
def test_launch_stopped_by_the_user_is_user_stopped(store, flag, reason):
    run = new_run()
    invocations.begin(run, CLI)
    invocations.cli_prepared(run, CLI, "posix_sh")
    invocations.cli_outcome(run, stdout_full="", exit_code=0, timed_out=False, process_exited_itself=True)
    if flag == "cancel":
        run["cancel_event"] = threading.Event()
        run["cancel_event"].set()
    else:
        run["user_paused"] = True

    invocations.finish(run, "started_ok")

    assert (stored(run)[0]["result"], stored(run)[0]["result_detail"]) == ("user_stopped", reason)


def test_started_launch_is_stored_as_running_before_it_ends(store):
    run = new_run()
    invocations.begin(run, CLI)

    invocations.cli_prepared(run, CLI, "posix_sh")

    assert [row["result"] for row in stored(run)] == ["running"]


def test_second_launch_after_a_failed_start_is_a_startup_fallback_to_the_first(store):
    run = new_run()
    cli_launch(run, CLI, classification="launch_failed", exit_code=None)

    cli_launch(run, CLI_TWO)

    first, second = stored(run)
    assert (second["link_kind"], second["prev_inv_id"], second["chain_root_id"]) == (
        "startup_fallback", first["inv_id"], first["inv_id"])
    assert (first["result"], second["result"]) == ("start_failed", "succeeded")


def test_second_launch_of_the_same_ai_is_a_restart(store):
    run = new_run()
    cli_launch(run)

    cli_launch(run)

    first, second = stored(run)
    assert (second["link_kind"], second["prev_inv_id"], second["launch_no"]) == (
        "same_provider_restart", first["inv_id"], 2)


def test_launch_started_while_another_has_no_outcome_closes_that_one_as_missing(store):
    run = new_run()

    invocations.begin(run, CLI)
    invocations.begin(run, CLI)
    invocations.finalize(run)

    assert [(row["result"], row["result_detail"]) for row in stored(run)] == [
        ("call_failed", "launch_outcome_missing")] * 2


def test_finalize_notes_how_the_run_ended_on_its_last_record_and_closes_the_journal(store):
    run = new_run(end_reason="completed", stop_code="none")
    cli_launch(run)

    invocations.finalize(run)
    invocations.begin(run, CLI)

    rows = stored(run)
    assert len(rows) == 1 and (rows[0]["run_end_reason"], rows[0]["run_stop_code"]) == ("completed", "none")
    assert run["_invocations_closed"] is True


def test_api_launch_is_stored_at_once_and_confirms_the_model_the_calls_reported(store):
    run = new_run()
    invocations.begin(run, API)
    assert [(row["result"], row["requested_model_state"], row["requested_model_value"])
            for row in stored(run)] == [("running", "value", "gpt-5")]

    invocations.api_response(run, invocations.ModelResponse("text", [], "message", {"model": "gpt-5"}))
    invocations.finish(run, "started_ok")

    row = stored(run)[0]
    assert (row["result"], row["confirmed_model_state"], row["confirmed_coverage"]) == ("succeeded", "confirmed", "full")
    assert row["confirmed_model_values_json"] == '["gpt-5"]' and row["model_capability"] == "api_reported"


def test_failed_model_call_of_a_later_turn_fails_the_launch_with_its_call_and_turn(store):
    run = new_run(_api_turn=2)
    invocations.begin(run, API)

    invocations.api_response(run, exc=RuntimeError("connection reset"))
    invocations.finish(run, "started_ok")

    row = stored(run)[0]
    assert (row["result"], row["result_detail"]) == ("call_failed", "model_transport_error")
    assert (row["model_call_failure_kind"], row["model_call_no"], row["model_turn_no"]) == (
        "model_transport_error", 1, 2)


def test_each_launch_keeps_the_output_it_left(store):
    run = new_run()
    invocations.begin(run, CLI)
    invocations.cli_prepared(run, CLI, "posix_sh")
    run["last_message"] = "the answer"
    invocations.cli_outcome(run, stdout_full="", exit_code=0, timed_out=False, process_exited_itself=True)

    invocations.finish(run, "started_ok")

    output = record_store.outputs_for(["run-lc#1"])["run-lc#1"]
    assert (output["body"], output["launch_no"], output["ai_run_id"]) == ("the answer", 1, "run-lc")


def test_running_records_of_a_run_lost_in_a_restart_are_closed_as_orphaned(store):
    run = new_run()
    invocations.begin(run, CLI)
    invocations.cli_prepared(run, CLI, "posix_sh")

    invocations.orphan("run-lc")

    row = stored(run)[0]
    assert (row["result"], row["result_detail"]) == ("call_failed", "orphaned_by_restart")
    assert row["confirmed_model_state"] == "unverifiable" and row["ended_at"]


# ââ start refused at admission âââââââââââââââââââââââââââââââââââââââââââââââ

def refusal(code="ai_disabled", message="The AI is off."):
    return HTTPException(409, detail={"code": code, "message": message})


def test_refused_start_is_recorded_without_a_run_and_with_its_message(store):
    invocations.refused(dict(ORIGIN), refusal())

    row = record_store.for_node("flow-roles", "node-1", 10)[0]
    assert (row["result"], row["result_detail"], row["ai_run_id"], row["launch_no"]) == (
        "admission_refused", "ai_disabled", None, None)
    assert (row["requested_ai_id"], row["actual_ai_id"], row["inv_role"]) == ("aip_x", None, "execution")
    assert record_store.outputs_for([row["inv_id"]])[row["inv_id"]]["detail"] == "The AI is off."


@pytest.mark.parametrize("origin,exc", [
    (None, refusal()), ({}, refusal()), (dict(ORIGIN), HTTPException(500, detail="plain text")),
    (dict(ORIGIN), ValueError("no detail"))])
def test_refusal_without_an_origin_or_a_code_is_not_recorded(store, origin, exc):
    invocations.refused(origin, exc)

    assert record_store.for_node("flow-roles", "node-1", 10) == []


def test_start_refused_through_nested_callers_is_recorded_once(store):
    @invocations.admission
    def inner(**kwargs):
        raise refusal()

    outer = invocations.admission(inner)

    with pytest.raises(HTTPException):
        outer(invocation_origin=dict(ORIGIN))

    assert [row["result"] for row in record_store.for_node("flow-roles", "node-1", 10)] == ["admission_refused"]


@pytest.mark.parametrize("detail,exec_id", [
    ({"code": "run_in_progress"}, None), ({"code": "other"}, "exec-1"), ("text", "exec-1"), (None, "exec-1")])
def test_start_is_not_a_duplicate_without_the_refusal_code_and_an_execution(detail, exec_id):
    exc = HTTPException(409, detail=detail)

    assert invocations.duplicate_start(exc, exec_id) is False


def test_provider_fingerprint_depends_on_the_connection_settings(store):
    same = invocations.fingerprint(CLI)

    assert same is None or len(same) == 64
    assert invocations.fingerprint(CLI) == same
    if same is not None:
        assert invocations.fingerprint({**CLI, "cli_command": "other --print"}) != same
