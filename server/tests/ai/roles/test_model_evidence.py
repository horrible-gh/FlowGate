"""Model evidence of an AI launch: the requested model (from the connection), the confirmed model (from the output)
and their comparison. Pure functions; no command is retained."""
import json

import pytest

from flowgate.ai.roles import model_evidence as evidence

POSIX, WINDOWS = "posix_sh", "windows_cmd"


@pytest.mark.parametrize("value,ok", [
    ("claude-sonnet-4", True), ("gpt-5:latest", True), ("org/model@v1", True), ("a" * 200, True),
    ("a" * 201, False), ("", False), ("-leading-dash", False), ("has space", False), ("semi;colon", False),
    (None, False), (5, False)])
def test_model_name_must_be_a_plain_token(value, ok):
    assert evidence.valid(value) is ok


@pytest.mark.parametrize("command,shell,words", [
    ("claude -p", POSIX, ["claude", "-p"]),
    ('claude --model "two words"', POSIX, ["claude", "--model", "two words"]),
    ("  claude   -p ", POSIX, ["claude", "-p"]),
    ("claude $HOME", POSIX, None),
    ("claude `x`", POSIX, None),
    ('claude "unclosed', POSIX, None),
    ('claude "a""b"', POSIX, None),
    (r"C:\tools\claude.exe -p", WINDOWS, [r"C:\tools\claude.exe", "-p"]),
    (r"C:\tools\claude.exe -p", POSIX, None),
    ("claude -p", "fish", None),
    ("claude -p", None, None)])
def test_command_is_split_only_when_it_has_no_shell_syntax(command, shell, words):
    assert evidence.shell_words(command, shell) == words


def requested(command, kind="claude", shell=POSIX):
    return evidence.requested({"exec_type": "cli", "kind": kind, "cli_command": command}, shell_kind=shell)


@pytest.mark.parametrize("model,state,value,reason", [
    ("gpt-5", "value", "gpt-5", None), ("  gpt-5 ", "value", "gpt-5", None),
    ("", "none", None, "api_model_empty"), (None, "none", None, "api_model_empty"),
    ("bad model!", "unreadable", None, "invalid_value")])
def test_api_connection_requests_its_model_name(model, state, value, reason):
    result = evidence.requested({"exec_type": "api", "kind": "openai", "api_model": model})

    assert result == {"state": state, "value": value, "reason": reason}


@pytest.mark.parametrize("kind,command,shell,state,value,reason", [
    ("claude", "claude -p --model sonnet", POSIX, "value", "sonnet", None),
    ("claude", "claude --model=opus -p", POSIX, "value", "opus", None),
    ("codex", "codex -m gpt-5", POSIX, "value", "gpt-5", None),
    ("codex", "codex -mgpt-5", POSIX, "value", "gpt-5", None),
    ("codex", "codex -c model=o3", POSIX, "value", "o3", None),
    ("codex", "codex --config=model=o3", POSIX, "value", "o3", None),
    ("claude", r"C:\tools\claude.exe --model x", WINDOWS, "value", "x", None),
    ("claude", "claude -p", POSIX, "none", None, "cli_no_model_arg"),
    ("claude", "claude --model --print", POSIX, "unreadable", None, "missing_value"),
    ("claude", "claude --model a --model b", POSIX, "unreadable", None, "ambiguous_model_args"),
    ("claude", "claude --model a --model a", POSIX, "value", "a", None),
    ("claude", "claude --foo --model x", POSIX, "unreadable", None, "uncertain_position"),
    ("claude", 'claude --model "bad model"', POSIX, "unreadable", None, "invalid_value"),
    ("claude", "claude --model $M", POSIX, "not_parsed", None, "shell_syntax"),
    ("claude", "claude --model x", None, "not_parsed", None, "shell_syntax"),
    ("claude", "npx claude --model x", POSIX, "not_parsed", None, "wrapped_command"),
    ("custom", "my-tool --model x", POSIX, "not_parsed", None, "custom_command")])
def test_cli_connection_requests_the_model_its_command_names(kind, command, shell, state, value, reason):
    assert requested(command, kind, shell) == {"state": state, "value": value, "reason": reason}


@pytest.mark.parametrize("provider,state,capability", [
    ({"exec_type": "api"}, "none", "api_reported"),
    ({"exec_type": "cli", "kind": "copilot"}, "none", "cli_reported"),
    ({"exec_type": "cli", "kind": "claude"}, "value", "cli_request_only"),
    ({"exec_type": "cli", "kind": "claude"}, "none", "cli_none"),
    ({"exec_type": "cli", "kind": "custom"}, "value", "cli_none")])
def test_capability_follows_what_the_connection_can_report(provider, state, capability):
    assert evidence.capability(provider, {"state": state}) == capability


@pytest.mark.parametrize("body,expected", [
    (None, ("unreadable", None)), ([], ("unreadable", None)), ({}, ("absent", None)),
    ({"model": " gpt-5 "}, ("reported", "gpt-5")), ({"model": 5}, ("unreadable", None))])
def test_model_call_evidence_reads_the_model_of_a_response_body(body, expected):
    assert evidence.evidence(body) == expected


def copilot_line(model):
    return json.dumps({"type": "assistant.message", "data": {"model": model}})


@pytest.mark.parametrize("kind,output,reason", [
    ("claude", "", "no_result"), ("claude", "  \n", "no_result"), ("claude", "text", "kind_reports_no_model"),
    ("custom", "text", "custom_command"), ("copilot", "plain text only", "report_unreadable"),
    ("copilot", '{"type": "other"}', "report_missing"), ("copilot", '{"type": "other"}\n{broken', "report_unreadable")])
def test_cli_output_without_a_model_report_is_unverifiable(kind, output, reason):
    result = evidence.confirmed("cli", kind, {"stdout_full": output, "process_exited_itself": True})

    assert result["state"] == "unverifiable" and result["reason"] == reason and result["values"] == []


@pytest.mark.parametrize("exited,extra,coverage,bad_lines", [
    (True, "", "full", 0), (False, "", "partial", 0), (True, "{broken\n", "partial", 1)])
def test_copilot_output_confirms_the_reported_model(exited, extra, coverage, bad_lines):
    output = extra + copilot_line("gpt-5") + "\n" + copilot_line("gpt-5")

    result = evidence.confirmed("cli", "copilot", {"stdout_full": output, "process_exited_itself": exited})

    assert (result["state"], result["values"], result["coverage"], result["bad_lines"]) == (
        "confirmed", ["gpt-5"], coverage, bad_lines)
    assert result["calls"] == {"total": 2, "reported": 2, "absent": 0, "unreadable": 0, "failed": 0}


def test_api_calls_confirm_the_models_and_count_each_kind_of_call():
    calls = [("reported", "m1"), ("reported", "m1"), ("absent", None), ("reported", "bad model")]

    result = evidence.confirmed("api", "openai", {"model_calls": calls})

    assert (result["state"], result["values"], result["coverage"]) == ("confirmed", ["m1"], "partial")
    assert result["calls"] == {"total": 4, "reported": 2, "absent": 1, "unreadable": 1, "failed": 0}


def test_api_calls_that_all_reported_the_same_model_are_fully_covered():
    result = evidence.confirmed("api", "openai", {"model_calls": [("reported", "m1"), ("reported", "m1")]})

    assert (result["values"], result["coverage"], result["truncated"]) == (["m1"], "full", False)


def test_more_than_eight_models_are_truncated_and_partial():
    calls = [("reported", f"model-{number}") for number in range(9)]

    result = evidence.confirmed("api", "openai", {"model_calls": calls})

    assert len(result["values"]) == 8 and result["truncated"] is True and result["coverage"] == "partial"


@pytest.mark.parametrize("calls,reason", [
    ([("failed", None), ("failed", None)], "no_result"), ([("absent", None)], "report_missing"),
    ([("unreadable", None)], "report_unreadable"), ([], "no_result")])
def test_api_calls_without_a_reported_model_are_unverifiable(calls, reason):
    result = evidence.confirmed("api", "openai", {"model_calls": calls})

    assert result["state"] == "unverifiable" and result["reason"] == reason


VALUE = {"state": "value", "value": "m1", "reason": None}
NO_VALUE = {"state": "none", "value": None, "reason": "cli_no_model_arg"}


def confirmed_values(*values, coverage="full"):
    return {"state": "confirmed", "values": list(values), "coverage": coverage}


@pytest.mark.parametrize("req,conf,actual,status,mismatch,reconciled", [
    (VALUE, confirmed_values("m1"), False, "not_called", False, False),
    (VALUE, confirmed_values("m1"), True, "same", False, True),
    (VALUE, confirmed_values("m2"), True, "different", True, True),
    (VALUE, confirmed_values("m1", "m2"), True, "different", True, True),
    (NO_VALUE, confirmed_values("m1"), True, "confirmed_only", False, True),
    (VALUE, confirmed_values("m1", coverage="partial"), True, "partial", False, False),
    (VALUE, {"state": "unverifiable"}, True, "requested_only", False, False),
    (NO_VALUE, {"state": "unverifiable"}, True, "unidentifiable", False, False)])
def test_requested_and_confirmed_models_are_compared(req, conf, actual, status, mismatch, reconciled):
    assert evidence.compare(req, conf, actual) == {
        "status": status, "mismatch_found": mismatch, "reconciled": reconciled}
