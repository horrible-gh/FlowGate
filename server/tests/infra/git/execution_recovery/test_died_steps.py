"""A manual Git execution whose step died after its work: ``decide`` judges what happened from the repository.

State machine (job phase after the Sweeper took the lapsed job): ``commit_apply`` / ``update_apply`` ->
``next`` when the step was done (not repeated) | the step's own phase when it was not done (it runs again) |
``conflict`` when the update opened a conflict session (back to waiting on it) |
``recovery_required`` (``execution_evidence_changed``) when the worktree moved on, left to a person.
"""
import config as server_settings  # noqa: F401  (importing it exports FLOWGATE_* values: load it before the env guard looks)
import flowgate  # noqa: F401
from flowgate.infra import db  # noqa: F401  (loaded first: the git modules import each other in a cycle)
from flowgate.delivery.gate.merge import conflict, review  # noqa: F401
from flowgate.delivery.gate.jobs import store as job_store
from flowgate.infra.git import execution
from testkit.seed import infra_git as seed



def head_of(slot) -> str:
    return slot.work("rev-parse", "HEAD")


def merges_in(slot) -> str:
    return slot.work("rev-list", "--merges", "--count", "HEAD")


def test_commit_that_died_after_git_made_it_is_not_made_twice(provisioned, clock, execution_crash):
    seed.edit(provisioned, "README.md", "edited\n")
    before = head_of(provisioned)
    execution_crash.commit()
    job_id = seed.start_run(provisioned, scope="commit")["jobId"]
    assert seed.run_job(job_id)["phase"] == "commit_apply"
    committed = head_of(provisioned)
    assert provisioned.work("rev-parse", "HEAD^") == before
    assert seed.recover_expired(clock) == 1
    assert job_store.get_job(job_id)["phase"] == "next"
    seed.run_job(job_id)
    assert head_of(provisioned) == committed
    finished = execution.latest(provisioned.group_id)
    assert (finished["status"], finished["completed"]) == ("complete", ["commit"])


def test_update_that_died_before_its_merge_runs_again_and_merges_once(provisioned, clock, execution_crash):
    seed.upstream_change(provisioned, "upstream.txt", "new\n")
    execution_crash.update("before_merge")
    job_id = seed.start_run(provisioned)["jobId"]
    assert seed.run_job(job_id)["phase"] == "update_apply"
    assert not (provisioned.path / "upstream.txt").exists()
    assert seed.recover_expired(clock) == 1
    assert job_store.get_job(job_id)["phase"] == "update"
    seed.run_job(job_id)
    assert execution.latest(provisioned.group_id)["completed"] == ["commit", "update", "merge"]
    assert (provisioned.path / "upstream.txt").exists() and merges_in(provisioned) == "1"


def test_update_that_died_after_its_merge_goes_on_without_merging_again(provisioned, clock, execution_crash):
    seed.upstream_change(provisioned, "upstream.txt", "new\n")
    execution_crash.update("after")
    job_id = seed.start_run(provisioned)["jobId"]
    assert seed.run_job(job_id)["phase"] == "update_apply"
    merged = head_of(provisioned)
    assert seed.recover_expired(clock) == 1
    assert job_store.get_job(job_id)["phase"] == "next"
    seed.run_job(job_id)
    assert head_of(provisioned) == merged and merges_in(provisioned) == "1"
    assert execution.latest(provisioned.group_id)["completed"] == ["commit", "update", "merge"]


def test_update_that_died_after_opening_a_conflict_returns_to_waiting_on_that_session(
        provisioned, clock, execution_crash):
    seed.conflicting_edits(provisioned)
    execution_crash.update("after")
    job_id = seed.start_run(provisioned)["jobId"]
    assert seed.run_job(job_id)["phase"] == "update_apply"
    assert seed.recover_expired(clock) == 1
    assert job_store.get_job(job_id)["phase"] == "conflict"
    job = seed.run_job(job_id)
    assert (job["status"], job["last_error_code"], job["phase"]) == ("retry_wait", "merge_conflict", "conflict")
    parked = execution.latest(provisioned.group_id)
    assert parked["mergeId"] and parked["completed"] == ["commit"]


def test_update_whose_worktree_changed_after_the_death_is_left_to_a_person(provisioned, clock, execution_crash):
    seed.upstream_change(provisioned, "upstream.txt", "new\n")
    execution_crash.update("before_merge")
    job_id = seed.start_run(provisioned)["jobId"]
    assert seed.run_job(job_id)["phase"] == "update_apply"
    seed.commit_file(provisioned, "late.txt")
    assert seed.recover_expired(clock) == 1
    job = job_store.get_job(job_id)
    assert (job["status"], job["last_error_code"]) == ("recovery_required", "execution_evidence_changed")
    stopped = execution.latest(provisioned.group_id)
    assert (stopped["status"], stopped["error"]) == ("stopped", "execution_evidence_changed")
    assert not (provisioned.path / "upstream.txt").exists()

