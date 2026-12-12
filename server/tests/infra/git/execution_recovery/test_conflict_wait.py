"""A manual Git execution whose update step stopped on a conflict, on real repositories.

State machine (job status, ``execution.latest`` status): update conflict -> running (retry_wait,
``merge_conflict``, the session open) -> still running while the session stays open | running again with
the next step once the session is done | stopped (``merge_aborted``) once it was aborted.
"""
import config as server_settings  # noqa: F401  (importing it exports FLOWGATE_* values: load it before the env guard looks)
import flowgate  # noqa: F401
from flowgate.infra import db  # noqa: F401  (loaded first: the git modules import each other in a cycle)
from flowgate.delivery.gate.merge import conflict, review  # noqa: F401
from flowgate.delivery.gate.jobs import store as job_store
from flowgate.infra.git import execution
from testkit.seed import infra_git as seed


def test_update_that_conflicts_parks_the_run_on_its_conflict_session(provisioned):
    job_id = seed.park_on_update_conflict(provisioned)
    job = job_store.get_job(job_id)
    assert (job["status"], job["last_error_code"]) == ("retry_wait", "merge_conflict")
    parked = execution.latest(provisioned.group_id)
    assert (parked["status"], parked["completed"], parked["error"]) == ("running", ["commit"], "merge_conflict")
    assert parked["mergeId"] and provisioned.work("ls-files", "-u")


def test_run_keeps_waiting_while_its_conflict_session_is_open(provisioned, clock):
    job_id = seed.park_on_update_conflict(provisioned)
    merge_id = execution.latest(provisioned.group_id)["mergeId"]
    job = seed.run_again(job_id, clock)
    assert (job["status"], job["last_error_code"]) == ("retry_wait", "merge_conflict")
    kept = execution.latest(provisioned.group_id)
    assert (kept["completed"], kept["mergeId"]) == (["commit"], merge_id)


def test_run_goes_on_with_the_next_step_once_the_conflict_is_resolved(provisioned, clock):
    job_id = seed.park_on_update_conflict(provisioned)
    seed.resolve_conflict(provisioned, execution.latest(provisioned.group_id)["mergeId"])
    seed.run_again(job_id, clock)
    view = execution.latest(provisioned.group_id)
    assert (view["completed"], view["mergeId"]) == (["commit", "update"], None)
    assert provisioned.work("show", "HEAD:README.md") == "resolved"


def test_run_stops_when_its_conflict_session_was_aborted(provisioned, clock):
    job_id = seed.park_on_update_conflict(provisioned)
    conflict.abort_merge(provisioned.group_id, execution.latest(provisioned.group_id)["mergeId"])
    job = seed.run_again(job_id, clock)
    assert (job["status"], job["last_error_code"]) == ("failed", "merge_aborted")
    stopped = execution.latest(provisioned.group_id)
    assert (stopped["status"], stopped["error"], stopped["completed"]) == ("stopped", "merge_aborted", ["commit"])
    assert seed.try_git(["rev-parse", "-q", "--verify", "MERGE_HEAD"], provisioned.path).returncode != 0

