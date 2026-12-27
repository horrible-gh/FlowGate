import subprocess

import pytest

from flowgate.infra.git import command
from flowgate.infra.git.credentials import GitServiceError


def failed(stderr, code=128):
    return subprocess.CompletedProcess(["git"], code, "", stderr)


@pytest.mark.parametrize("stderr, cause", [
    ("fatal: Authentication failed for 'https://x/y.git'", "auth"),
    ("git@x: Permission denied (publickey).", "auth"),
    ("fatal: could not read Username for 'https://x'", "auth"),
    ("fatal: unable to access 'https://x/': Could not resolve host: x", "network"),
    ("fatal: Failed to connect to x port 443", "network"),
    ("fatal: the remote end hung up unexpectedly", "network"),
    ("error: RPC failed; curl 56", "network"),
    ("fatal: Unable to create '/r/.git/index.lock': File exists.", "index_lock"),
    ("error: cannot lock ref 'refs/heads/x': is at 1 but expected 2", "ref_lock"),
    ("fatal: Unable to create '/r/.git/refs/heads/x.lock': File exists.", "ref_lock"),
    ("fatal: something odd", "unknown"),
    ("", "unknown"),
])
def test_failure_cause_is_told_from_the_stderr(stderr, cause):
    assert command.git_failure_cause(failed(stderr)) == cause


def test_timeout_marker_is_a_timeout():
    assert command.git_failure_cause(failed("timeout_expired", code=-1)) == "timeout"
    assert command.git_failure_cause(failed("timeout_expired", code=1)) == "unknown"


@pytest.mark.parametrize("args, expected", [
    (["status", "-s"], "status"),
    (["-C", "/repo", "-c", "a=b", "fetch", "origin"], "fetch"),
    (["--no-pager", "log"], "log"),
    (["--version"], None),
    ([], None),
    (None, None),
])
def test_subcommand_skips_the_options(args, expected):
    assert command.git_subcommand(args) == expected


@pytest.mark.parametrize("proc, retryable", [
    (failed("", code=0), False),
    (failed("fatal: Authentication failed"), False),
    (failed("fatal: Could not resolve host: x"), True),
    (failed("timeout_expired", code=-1), True),
    (failed("fatal: Unable to create '/r/.git/index.lock': File exists."), True),
    (failed("error: failed to push\n ! [rejected] main -> main (non-fast-forward)"), False),
    (failed("fatal: repository not found"), False),
    (failed("CONFLICT (content): Merge conflict in a.txt"), False),
    (failed("fatal: unexpected thing"), True),
])
def test_failed_remote_command_is_retried_unless_the_answer_would_repeat(proc, retryable):
    assert command.remote_failure_retryable(proc) is retryable


def test_recorded_verdict_on_the_result_wins_over_the_text():
    proc = failed("fatal: unexpected thing")
    proc.cause = "auth"
    assert command.remote_failure_retryable(proc) is False
    other = failed("! [rejected]")
    other.permanent = False
    assert command.remote_failure_retryable(other) is True


@pytest.mark.parametrize("stderr, expected", [
    ("fatal: cannot open '/home/u/repo/.git/index'", "fatal: cannot open '<path>'"),
    ("error: failed to push some refs to /srv/git/repo.git", "error: failed to push some refs to <path>"),
    ("first line\nfatal: bad object 'abc'", "fatal: bad object '<path>'"),
    ("fatal: plain words only", "fatal: plain words only"),
    ("", ""),
    (None, ""),
])
def test_failure_summary_hides_quoted_text_and_paths(stderr, expected):
    assert command.git_failure_summary(stderr) == expected


def test_failure_summary_is_cut_to_200_characters():
    assert len(command.git_failure_summary("fatal: " + "word " * 100)) == 200


def test_failure_details_name_the_stage_and_the_cause():
    assert command.git_failure_details(failed("fatal: Authentication failed"), "fetch") == \
        {"stage": "fetch", "cause": "auth"}
    proc = failed("fatal: whatever")
    proc.cause = "network"
    assert command.git_failure_details(proc, "push") == {"stage": "push", "cause": "network"}


def test_git_is_found_on_this_host():
    assert command.git_available() is True


@pytest.mark.parametrize("name", ["missing", "file.txt"])
def test_working_folder_that_is_not_there_is_not_a_missing_git(tmp_path, name):
    (tmp_path / "file.txt").write_text("text\n", encoding="utf-8")

    with pytest.raises(GitServiceError) as refused:
        command._run_git(["status"], cwd=tmp_path / name)

    assert (refused.value.status, refused.value.code) == (500, "git_workdir_missing")


@pytest.mark.parametrize("in_folder", [True, False])
def test_missing_git_program_is_git_unavailable(tmp_path, no_git_program, in_folder):
    with pytest.raises(GitServiceError) as refused:
        command._run_git(["status"], cwd=tmp_path if in_folder else None)

    assert (refused.value.status, refused.value.code) == (500, "git_unavailable")


def test_budget_with_time_left_is_not_expired():
    budget = command.GitBudget(600)
    assert 0 < budget.remaining() <= 600
    assert budget.expired is False


def test_spent_budget_is_expired():
    budget = command.GitBudget(0)
    assert budget.remaining() <= 0
    assert budget.expired is True


def test_cancelled_budget_gives_no_more_time():
    budget = command.GitBudget(600)
    budget.cancel()
    assert budget.expired is True and budget.remaining() <= 0


def test_budget_context_hands_out_the_budget():
    with command.git_budget(600) as budget:
        assert isinstance(budget, command.GitBudget)
    existing = command.GitBudget(5)
    with command.bind_git_budget(existing) as bound:
        assert bound is existing
