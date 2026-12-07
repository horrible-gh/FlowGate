"""A manual Git execution whose push the remote rejected: it stops, and resuming it syncs first.

State machine: push step -> stopped (``push_rejected``) -> resumed run (``retry_sync``) syncs with the remote
-> pushes -> complete; a sync that died after its merge goes on to the push without syncing again.
"""
import config as server_settings  # noqa: F401  (importing it exports FLOWGATE_* values: load it before the env guard looks)
import flowgate  # noqa: F401
from flowgate.infra import db  # noqa: F401  (loaded first: the git modules import each other in a cycle)
from flowgate.delivery.gate.merge import review  # noqa: F401
from flowgate.delivery.gate.jobs import store as job_store
from flowgate.infra.git import execution
from testkit import git
from testkit.seed import infra_git as seed


def rejected_push(slot, clock) -> str:
    """A ``push`` run that merged and then met a remote that moved on; returns the stopped run's job id."""
    seed.edit(slot, "feature.txt", "feature\n")
    job_id = seed.start_run(slot, scope="push")["jobId"]
    seed.run_job(job_id)
    seed.run_job(execution.latest(slot.group_id)["childJobId"])
    seed.run_again(job_id, clock)
    seed.upstream_change(slot, "other.txt", "other\n")
    seed.run_job(execution.latest(slot.group_id)["childJobId"])
    seed.run_again(job_id, clock)
    return job_id


def test_push_the_remote_rejects_stops_the_run(provisioned, clock):
    job_id = rejected_push(provisioned, clock)
    job = job_store.get_job(job_id)
    assert (job["status"], job["last_error_code"]) == ("failed", "push_rejected")
    stopped = execution.latest(provisioned.group_id)
    assert (stopped["status"], stopped["completed"]) == ("stopped", ["commit", "update", "merge"])


def test_resumed_run_syncs_with_the_remote_and_pushes(provisioned, clock):
    stopped_id = rejected_push(provisioned, clock)
    resumed = seed.start_run(provisioned, request_id="again", scope="push", resume_from=stopped_id)
    assert resumed["jobId"] != stopped_id and resumed["completed"] == ["commit", "update", "merge"]
    seed.run_job(resumed["jobId"])
    seed.run_job(execution.latest(provisioned.group_id)["childJobId"])
    seed.run_again(resumed["jobId"], clock)
    final = execution.latest(provisioned.group_id)
    on_remote = git.run(["ls-tree", "-r", "--name-only", "main"], provisioned.remote.bare).split()
    assert {"feature.txt", "other.txt"} <= set(on_remote), (final, on_remote)
    # The Flow's branch still lacks the upstream commit it synced the base with, so the run reports it as remaining.
    assert (final["status"], final["completed"]) == ("remaining", ["commit", "update", "merge", "push"])


def test_sync_that_died_after_its_merge_goes_on_to_the_push_without_syncing_again(
        provisioned, clock, execution_crash):
    stopped_id = rejected_push(provisioned, clock)
    execution_crash.sync()
    resumed = seed.start_run(provisioned, request_id="again", scope="push", resume_from=stopped_id)
    assert seed.run_job(resumed["jobId"])["phase"] == "sync_apply"
    synced = provisioned.base("rev-parse", "main")
    assert seed.recover_expired(clock) == 1
    assert job_store.get_job(resumed["jobId"])["phase"] == "push"
    seed.run_job(resumed["jobId"])
    assert provisioned.base("rev-parse", "main") == synced
    waiting = execution.latest(provisioned.group_id)
    assert (waiting["status"], waiting["childJobId"] is not None) == ("running", True)
