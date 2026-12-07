import os
import sys
from pathlib import Path

import pytest

from flowgate.infra.process import command_limits, command_queue, command_requests


def test_env_reference_carries_a_sorted_json_argument():
    assert command_requests.env_ref("child") == "child"
    assert command_requests.env_ref("scrubbed", worktree="/w", runtime="/r") == \
        'scrubbed:{"runtime": "/r", "worktree": "/w"}'
    assert command_requests.env_ref("x", label="한글") == 'x:{"label": "한글"}'


@pytest.mark.skipif(os.name == "nt", reason="POSIX shell")
def test_shell_command_is_run_by_the_posix_shell():
    assert command_requests.shell_argv("echo hi") == ["/bin/sh", "-c", "echo hi"]
    assert command_requests.indirect_shell_argv() == ["/bin/sh", "-c", 'eval "$FLOWGATE_RUN_COMMAND"']


@pytest.mark.skipif(os.name == "nt", reason="POSIX shell")
def test_shell_request_has_the_root_as_its_folder(tmp_path):
    assert command_requests.shell_request("ls", tmp_path) == (["/bin/sh", "-c", "ls"], str(tmp_path))


def test_stdout_copy_command_starts_the_copy_script_isolated(tmp_path):
    argv = command_requests.stdout_copy_argv(tmp_path / "out.txt", ["echo", "hi"])
    assert argv[:2] == [sys.executable, "-I"]
    assert Path(argv[2]).name == "stdout_copy.py" and Path(argv[2]).is_file()
    assert argv[3:] == [str(tmp_path / "out.txt"), "echo", "hi"]


@pytest.mark.parametrize("code, reason", [
    (command_queue.DISABLED, command_limits.DISABLED),
    (command_queue.OVER_BUDGET, command_limits.OVER_BUDGET),
    (command_queue.WAIT_EXPIRED, command_limits.WAIT_EXPIRED),
])
def test_refused_request_names_its_reason(code, reason):
    assert command_requests.refusal({"error_code": code}) == reason
    assert command_requests.refusal_text(reason) == command_limits.REFUSAL_TEXT[reason]


@pytest.mark.parametrize("row", [None, {}, {"error_code": command_queue.SPAWN_FAILED}, {"error_code": "other"}])
def test_other_failures_are_no_refusal(row):
    assert command_requests.refusal(row) is None


def test_unknown_refusal_text_is_the_reason_itself():
    assert command_requests.refusal_text("something_new") == "something_new"


def test_finished_request_is_read_as_an_outcome():
    done = command_requests.outcome({"status": command_queue.db.COMPLETED, "exit_code": 0, "stdout_tail": "ok"})
    assert done.exit_code == 0 and done.stdout_tail == "ok" and done.stderr_tail == ""
    assert done.unfinished is False and done.cancelled is False and done.timed_out is False


def test_cancelled_request_is_an_outcome_that_was_cancelled():
    outcome = command_requests.outcome({"status": command_queue.db.CANCELLED})
    assert outcome.cancelled is True and outcome.unfinished is False


def test_timed_out_failure_is_finished():
    outcome = command_requests.outcome({"status": command_queue.db.FAILED, "timed_out": 1})
    assert outcome.timed_out is True and outcome.unfinished is False


def test_failure_without_a_verdict_counts_as_unfinished():
    outcome = command_requests.outcome({"status": command_queue.db.FAILED, "exit_code": None})
    assert outcome.unfinished is True


def test_spawn_failure_is_marked():
    outcome = command_requests.outcome({"status": command_queue.db.FAILED, "error_code": command_queue.SPAWN_FAILED})
    assert outcome.spawn_failed is True


def test_missing_row_is_unfinished():
    assert command_requests.outcome(None).unfinished is True
    assert command_requests.outcome({"status": "running"}).unfinished is True
