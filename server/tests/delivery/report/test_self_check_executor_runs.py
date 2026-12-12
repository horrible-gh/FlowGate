"""Run state table of a Self-check run driven by the queue worker and by restart recovery.

A request is queued through the route, taken and executed by the queue worker (``queue.dispatch_once``, what a
worker thread does in a loop) and read back through the route. The restart table runs ``selfcheck.recover``.
"""
import pytest

from flowgate.delivery.report.self_check import proof, queue
from flowgate.delivery.report.self_check import service as selfcheck
from flowgate.infra.db.connection import now_iso
from testkit import wait
from testkit.fakes.infra_process import transient_unprovable_tree, unprovable_tree  # noqa: F401
from testkit.seed import delivery_report


@pytest.fixture
def programs(worktree_root):
    """Small programs in the managed worktree: one that succeeds, one that fails with exit 3, one that never ends."""
    (worktree_root / "ok.py").write_text("print('hello from the run')\n", encoding="utf-8")
    (worktree_root / "fail.py").write_text("import sys\nprint('failing')\nsys.exit(3)\n", encoding="utf-8")
    (worktree_root / "slow.py").write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    return worktree_root


def take_next():
    """One step of the queue worker, once the host holds no young process it cannot read.

    The run's process-tree proof skips an unreadable process of the same user only when it is more than two seconds
    older than the run; the scan below answers "nothing is in doubt" for a run that starts now.
    """
    wait.until(lambda: proof.marker_scan("scr_quiet_probe", now_iso())[0] == proof.ABSENT, timeout=30, interval=0.25,
               message="the host keeps starting processes the run proof cannot read")
    return queue.dispatch_once()


def runs_url(tr):
    return f"/api/v1/documents/{tr['doc_id']}/self-check/runs"


def start(client, tr, script, **extra):
    response = client.post(runs_url(tr), json={"program": "python", "args": [script], **extra})
    assert response.status_code == 202, response.json()
    return response.json()["self_check_run_id"]


def read(client, tr, run_id):
    response = client.get(f"{runs_url(tr)}/{run_id}")
    assert response.status_code == 200, response.json()
    return response.json()


def test_a_queued_run_is_taken_and_ends_completed(client, worktree_tr, programs):
    run_id = start(client, worktree_tr, "ok.py", timeout_seconds=60)
    assert read(client, worktree_tr, run_id)["status"] == "queued"

    assert take_next() is True

    done = read(client, worktree_tr, run_id)
    assert done["status"] == "completed" and done["exit_code"] == 0 and done["timed_out"] is False
    assert "hello from the run" in done["stdout_tail"] and done["error_code"] is None
    assert done["started_at"] and done["finished_at"]
    assert take_next() is False


def test_a_run_whose_program_exits_with_an_error_is_completed_with_that_exit_code(client, worktree_tr, programs):
    run_id = start(client, worktree_tr, "fail.py", timeout_seconds=60)

    assert take_next() is True

    done = read(client, worktree_tr, run_id)
    assert done["status"] == "completed" and done["exit_code"] == 3 and done["timed_out"] is False
    assert "failing" in done["stdout_tail"] and done["error_code"] is None


def test_exit_code_survives_a_transiently_unprovable_tree(client, worktree_tr, programs, transient_unprovable_tree):
    run_id = start(client, worktree_tr, "fail.py", timeout_seconds=60)

    assert queue.dispatch_once() is True

    done = read(client, worktree_tr, run_id)
    assert transient_unprovable_tree.asked >= 2
    assert (done["status"], done["exit_code"], done["error_code"]) == ("completed", 3, None)
    assert "failing" in done["stdout_tail"]


def test_persistently_unprovable_tree_stays_protected(client, worktree_tr, programs, unprovable_tree):
    run_id = start(client, worktree_tr, "fail.py", timeout_seconds=60)

    assert queue.dispatch_once() is True

    done = read(client, worktree_tr, run_id)
    assert unprovable_tree.asked >= 2
    assert done["status"] == "running"
    assert done["recovery_state"] == "incomplete"
    assert done["exit_code"] is None


def test_a_run_that_outlives_its_time_is_completed_as_timed_out(client, worktree_tr, programs):
    run_id = start(client, worktree_tr, "slow.py", timeout_seconds=2)

    assert take_next() is True

    done = read(client, worktree_tr, run_id)
    assert done["status"] == "completed" and done["timed_out"] is True and done["finished_at"]


def test_a_cancel_of_an_ended_run_changes_nothing(client, worktree_tr, programs):
    run_id = start(client, worktree_tr, "ok.py")
    take_next()

    response = client.post(f"{runs_url(worktree_tr)}/{run_id}/cancel")

    assert response.status_code == 200
    assert response.json()["cancel"]["state"] == "not_active" and response.json()["status"] == "completed"
    assert read(client, worktree_tr, run_id)["status"] == "completed"


def test_a_cancelled_request_is_never_taken(client, worktree_tr, programs):
    run_id = start(client, worktree_tr, "ok.py")
    assert client.post(f"{runs_url(worktree_tr)}/{run_id}/cancel").json()["status"] == "cancelled"

    assert take_next() is False

    assert read(client, worktree_tr, run_id)["status"] == "cancelled"


def test_only_the_newest_of_two_waiting_requests_is_taken(client, worktree_tr, programs):
    first = start(client, worktree_tr, "ok.py")
    second = start(client, worktree_tr, "fail.py")

    assert take_next() is True
    assert take_next() is False

    assert read(client, worktree_tr, first)["status"] == "cancelled"
    taken = read(client, worktree_tr, second)
    assert taken["status"] == "completed" and taken["exit_code"] == 3


def test_a_request_after_an_ended_run_is_queued_taken_and_listed_next_to_it(client, worktree_tr, programs):
    first = start(client, worktree_tr, "ok.py")
    take_next()

    second = start(client, worktree_tr, "fail.py")
    assert read(client, worktree_tr, second)["status"] == "queued"
    take_next()

    listed = client.get(runs_url(worktree_tr)).json()["runs"]
    assert {run["self_check_run_id"]: run["status"] for run in listed} == {first: "completed", second: "completed"}


@pytest.mark.parametrize("owner, status, recovery_state", [
    ("dead", "failed", "recovered"),
    ("live", "running", "none"),
    (None, "running", "incomplete"),
])
def test_a_restart_judges_an_interrupted_run_by_the_proof_of_its_owner(client, flow, tr, owner, status, recovery_state):
    run = delivery_report.tr_run(flow, tr, "running", owner=owner)

    selfcheck.recover()

    after = client.get(f"{runs_url(tr)}/{run['self_check_run_id']}").json()
    assert after["status"] == status and after["recovery_state"] == recovery_state
    assert after["error_code"] == ("interrupted_by_restart" if status == "failed" else None)


def test_a_run_interrupted_by_a_restart_is_ended_and_a_new_request_runs_normally(client, flow, worktree_tr, programs):
    interrupted = delivery_report.tr_run(flow, worktree_tr, "running", owner="dead")
    selfcheck.recover()

    retry = start(client, worktree_tr, "ok.py")
    take_next()

    listed = client.get(runs_url(worktree_tr)).json()["runs"]
    statuses = {run["self_check_run_id"]: run["status"] for run in listed}
    assert statuses == {interrupted["self_check_run_id"]: "failed", retry: "completed"}


def test_a_restart_leaves_a_waiting_request_waiting(client, worktree_tr, programs):
    waiting = start(client, worktree_tr, "ok.py")

    selfcheck.recover()

    assert read(client, worktree_tr, waiting)["status"] == "queued"
    assert take_next() is True
    assert read(client, worktree_tr, waiting)["status"] == "completed"
