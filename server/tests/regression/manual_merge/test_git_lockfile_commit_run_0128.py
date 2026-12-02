"""flowgate.v02test.0128 F128-3: the Git tab's commit run gets through a stale index.lock by itself.

F57's runs stopped at the commit step four times (``git add`` met an ``index.lock`` a killed git had left
in the group worktree, 15:20). Real Git + the real job runner: an old lock with no git working in the
worktree is removed and the run completes; a young one (or one in use) stops the run with its cause.
"""
import json
import os
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

# the DB package first, as the server loads it: importing the lock manager first (through
# manual_merge_0066_support -> group_lock_stub) closes an import cycle back into the manager
from flowgate.infra.db.connection import get_store
from manual_merge_0066_support import work, rev, _git, held_locks, needs_git
from test_fg_gate_intake_0085 import product, env, db_path, FA  # noqa: F401
from test_fg_gate_publish_0085 import git_env, PROJECT  # noqa: F401
from flowgate.infra.db import operation_job as jobs
from flowgate.infra.git import execution as ex, lockfile
from flowgate.delivery.gate.jobs import store as job_store, runner as job_runner


@pytest.fixture
def proj(git_env, monkeypatch):
    r = git_env
    real = lockfile.live_git
    # the real /proc scan; a foreign process this host hides from us is not this worktree's git
    monkeypatch.setattr(lockfile, "live_git", lambda common: lockfile.NONE
                        if real(common) == lockfile.UNKNOWN else real(common))
    return SimpleNamespace(pid=PROJECT, root=r["wt"], wt=lambda gid: r["wt"])


def _index_lock(wt: Path, age: float) -> Path:
    gitdir = Path(_git(["rev-parse", "--absolute-git-dir"], cwd=wt).strip())
    lock = gitdir / "index.lock"
    lock.write_text("", encoding="utf-8")
    stamp = time.time() - age
    os.utime(lock, (stamp, stamp))
    return lock


def _tick(job_id):
    with get_store().transaction():
        get_store()._execute("UPDATE operation_job SET available_at = ? WHERE job_id = ?",
                             ["2000-01-01T00:00:00+00:00", job_id])
    claim = job_runner.try_claim(job_id)
    assert claim is not None
    job_runner.execute(claim)
    return job_store.get_job(job_id)


def _finish(job_id):
    for _ in range(6):
        row = job_store.get_job(job_id)
        if row["status"] in jobs.TERMINAL_STATUSES:
            return row
        _tick(job_id)
    pytest.fail(str(job_store.get_job(job_id)))


def _commit_run(gid):
    return ex.start(gid, scope="commit", all=True, message="fix(test): commit through a stale lock",
                    request_id=str(uuid.uuid4()))


@needs_git
def test_a_commit_run_clears_a_stale_index_lock_and_completes(proj, caplog):
    gid = FA
    work(proj, gid, "file.txt", "before\n")
    (proj.root / "file.txt").write_text("after\n", encoding="utf-8")
    before = rev(proj.root, "HEAD")
    lock = _index_lock(proj.root, age=3600)          # F57: made at 15:20, still there hours later

    row = _finish(_commit_run(gid)["jobId"])

    view = ex.view(row)
    assert view["status"] == "complete", view
    assert view["completed"] == ["commit"]
    assert not lock.exists()
    assert rev(proj.root, "HEAD") != before
    assert _git(["show", "HEAD:file.txt"], cwd=proj.root).strip() == "after"
    assert "git_lockfile_cleared" in caplog.text
    assert held_locks(proj.pid) == []


@needs_git
def test_a_young_index_lock_stops_the_commit_run_with_its_cause(proj):
    gid = FA
    work(proj, gid, "file.txt", "before\n")
    (proj.root / "file.txt").write_text("after\n", encoding="utf-8")
    before = rev(proj.root, "HEAD")
    lock = _index_lock(proj.root, age=0)              # a git may still be working: never removed

    row = _finish(_commit_run(gid)["jobId"])

    view = ex.view(row)
    assert view["status"] == "stopped" and view["error"] == "git_error", view
    assert view["detail"] == "index_lock"
    evidence = json.loads(row["evidence"])
    failure = evidence["git_failure"]
    assert failure["cause"] == "index_lock" and failure["stage"] in ("add", "commit")
    assert str(proj.root) not in failure.get("summary", "") and "index.lock" not in failure.get("summary", "")
    assert lock.exists()
    assert rev(proj.root, "HEAD") == before
    assert held_locks(proj.pid) == []


@needs_git
def test_a_lock_in_use_by_a_flowgate_git_is_not_taken(proj):
    gid = FA
    work(proj, gid, "file.txt", "before\n")
    (proj.root / "file.txt").write_text("after\n", encoding="utf-8")
    lock = _index_lock(proj.root, age=3600)

    with lockfile.running(proj.root):                 # another FlowGate git still runs in this worktree
        row = _finish(_commit_run(gid)["jobId"])

    view = ex.view(row)
    assert view["status"] == "stopped" and view["detail"] == "index_lock", view
    assert lock.exists()
