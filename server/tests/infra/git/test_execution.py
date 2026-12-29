import pytest

import config as server_settings  # noqa: F401  (importing it exports FLOWGATE_* values: load it before the env guard looks)
import flowgate  # noqa: F401
from flowgate.infra import db  # noqa: F401  (loaded first: the git modules import each other in a cycle)
from flowgate.delivery.gate.merge import review  # noqa: F401
from flowgate.delivery.gate.jobs import runner, store as job_store
from flowgate.infra.git import execution
from flowgate.infra.git.credentials import GitServiceError
from testkit.seed import commit_styles


@pytest.fixture
def dirty(provisioned):
    """A slot with one edited tracked file and one new file."""
    (provisioned.path / "README.md").write_text("edited\n", encoding="utf-8")
    (provisioned.path / "notes.txt").write_text("notes\n", encoding="utf-8")
    return provisioned


def start(slot, request_id="r1", **options) -> dict:
    options = {"scope": "commit", "all": True, "message": "add notes", **options}
    return execution.start(slot.group_id, request_id=request_id, **options)


def run_job(job_id: str) -> dict:
    """One attempt at the job the way the Runner takes it."""
    claim = runner.try_claim(job_id)
    assert claim is not None
    runner.execute(claim)
    return job_store.get_job(job_id)


def refusal(call) -> GitServiceError:
    with pytest.raises(GitServiceError) as refused:
        call()
    return refused.value


@pytest.mark.parametrize("options, status, code", [
    pytest.param({"scope": "squash"}, 422, "invalid_request", id="unknown-scope"),
    pytest.param({"all": False}, 422, "invalid_request", id="no-selection"),
    pytest.param({"all": False, "paths": []}, 422, "invalid_request", id="empty-path-list"),
    pytest.param({"paths": ["notes.txt"]}, 422, "invalid_request", id="paths-together-with-all"),
    pytest.param({"resume_from": "no-such-job"}, 409, "invalid_execution", id="resume-of-an-unknown-run"),
])
def test_start_refuses_an_invalid_request(dirty, options, status, code):
    error = refusal(lambda: start(dirty, **options))
    assert (error.status, error.code) == (status, code)
    assert execution.latest(dirty.group_id) is None


def test_start_in_a_group_without_a_slot_is_refused(integrated):
    error = refusal(lambda: start(integrated))
    assert (error.status, error.code) == (409, "git_unavailable")


def test_commit_run_waits_then_commits_the_selection_and_completes(dirty):
    before = dirty.work("rev-parse", "HEAD")
    view = start(dirty)
    assert (view["scope"], view["steps"], view["completed"], view["status"]) == ("commit", ["commit"], [], "running")
    assert dirty.work("rev-parse", "HEAD") == before
    job = run_job(view["jobId"])
    assert job["status"] == "succeeded"
    finished = execution.latest(dirty.group_id)
    assert (finished["status"], finished["completed"], finished["error"]) == ("complete", ["commit"], None)
    assert dirty.work("rev-parse", "HEAD^") == before
    assert dirty.work("log", "-1", "--format=%s") == "add notes"
    assert dirty.work("status", "--porcelain") == ""


@pytest.mark.parametrize("styled, expected", [
    (True, commit_styles.MESSAGE), (False, " ".join(commit_styles.MESSAGE.split()))], ids=["styled", "typed"])
def test_message_keeps_its_lines_only_when_it_was_written_in_a_style(dirty, styled, expected):
    view = start(dirty, message=commit_styles.MESSAGE, styled=styled)
    assert run_job(view["jobId"])["status"] == "succeeded"
    assert dirty.work("log", "-1", "--format=%B").strip() == expected


def test_styled_message_with_a_control_character_at_its_end_stops_the_run(dirty):
    before = dirty.work("rev-parse", "HEAD")
    view = start(dirty, message="subject\n\nbody\v", styled=True)
    job = run_job(view["jobId"])
    assert (job["status"], job["last_error_code"]) == ("failed", "invalid_request")
    assert dirty.work("rev-parse", "HEAD") == before


def test_same_request_returns_the_same_run_and_changed_inputs_conflict(dirty):
    first = start(dirty, request_id="same")
    assert start(dirty, request_id="same")["jobId"] == first["jobId"]
    error = refusal(lambda: start(dirty, request_id="same", message="another message"))
    assert (error.status, error.code) == (409, "request_key_conflict")


def test_other_request_attaches_to_the_run_that_is_still_active(dirty):
    first = start(dirty, request_id="first-click")
    assert start(dirty, request_id="second-click")["jobId"] == first["jobId"]
    run_job(first["jobId"])
    assert start(dirty, request_id="third-click")["jobId"] != first["jobId"]


def test_worktree_edited_after_the_start_stops_the_run_without_committing(dirty):
    before = dirty.work("rev-parse", "HEAD")
    view = start(dirty)
    (dirty.path / "README.md").write_text("edited again\n", encoding="utf-8")
    job = run_job(view["jobId"])
    assert (job["status"], job["last_error_code"]) == ("failed", "worktree_changed")
    stopped = execution.latest(dirty.group_id)
    assert (stopped["status"], stopped["error"]) == ("stopped", "worktree_changed")
    assert dirty.work("rev-parse", "HEAD") == before
    assert dirty.work("diff", "--cached", "--name-only") == ""


def test_stopped_run_resumed_from_the_new_worktree_commits_it(dirty):
    stopped = start(dirty, request_id="first")
    (dirty.path / "README.md").write_text("edited again\n", encoding="utf-8")
    assert run_job(stopped["jobId"])["status"] == "failed"
    resumed = start(dirty, request_id="second", resume_from=stopped["jobId"])
    assert resumed["jobId"] != stopped["jobId"]
    assert run_job(resumed["jobId"])["status"] == "succeeded"
    assert execution.latest(dirty.group_id)["status"] == "complete"
    assert dirty.work("show", "HEAD:README.md") == "edited again"
    assert dirty.work("status", "--porcelain") == ""


def test_run_with_nothing_to_commit_completes_without_a_new_commit(provisioned):
    before = provisioned.work("rev-parse", "HEAD")
    view = start(provisioned)
    assert run_job(view["jobId"])["status"] == "succeeded"
    assert execution.latest(provisioned.group_id)["status"] == "complete"
    assert provisioned.work("rev-parse", "HEAD") == before
