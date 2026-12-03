"""flowgate.v02test.0128 F128-3: a git lock a dead git left behind is cleared by FlowGate itself.

F57 lost every commit to an ``index.lock`` that a ``git add`` killed at its timeout had left in the
group worktree; only a person deleting the file on the server would have ended it. These tests run
the real git binary on a real repository with linked worktrees (the group worktree layout).
"""
import os
import subprocess
import time
from pathlib import Path

import pytest

from flowgate.infra.git import command, lockfile

pytestmark = pytest.mark.skipif(not command.git_available(), reason="git binary not available")

OLD = 3600          # seconds: far beyond lockfile.stale_age_sec()
IDENT = ["-c", "user.name=FlowGate Test", "-c", "user.email=t@example.invalid"]


def _git(*args, cwd):
    return subprocess.run(["git", *IDENT, *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout


@pytest.fixture
def repo(tmp_path):
    """A repository (``main``) with two linked worktrees: ``wt`` (the group's) and ``other``."""
    main = tmp_path / "main"
    _git("init", "-q", "-b", "main", str(main), cwd=tmp_path)
    (main / "a.txt").write_text("a\n", encoding="utf-8")
    _git("add", "a.txt", cwd=main)
    _git("commit", "-q", "-m", "one", cwd=main)
    wt, other = tmp_path / "wt", tmp_path / "other"
    _git("worktree", "add", "-q", "-b", "group", str(wt), cwd=main)
    _git("worktree", "add", "-q", "-b", "other", str(other), cwd=main)
    return main, wt, other


@pytest.fixture
def os_view(monkeypatch):
    """The real ``/proc`` scan; a foreign process this host does not let us look into is not ours
    (the test host may run anything) -- the 'cannot look' rule itself is tested on its own below."""
    real = lockfile.live_git
    monkeypatch.setattr(lockfile, "live_git", lambda common: lockfile.NONE
                        if real(common) == lockfile.UNKNOWN else real(common))
    return real


@pytest.fixture
def tries(monkeypatch):
    calls = []
    real = command._run_git_once
    monkeypatch.setattr(command, "_run_git_once", lambda *a, **k: calls.append(a[0]) or real(*a, **k))
    return calls


def _gitdir(checkout: Path) -> Path:
    return Path(_git("rev-parse", "--absolute-git-dir", cwd=checkout).strip())


def _lock(path: Path, age: float = OLD) -> Path:
    path.write_text("", encoding="utf-8")
    stamp = time.time() - age
    os.utime(path, (stamp, stamp))
    return path


def _staged(wt: Path, name="b.txt") -> None:
    (wt / name).write_text("b\n", encoding="utf-8")
    _git("add", name, cwd=wt)


def _commit(wt: Path, message="work"):
    return command._run_git([*IDENT, "commit", "-q", "-m", message], cwd=wt)


def _head(checkout: Path) -> str:
    return _git("rev-parse", "HEAD", cwd=checkout).strip()


# ── rule 2: an old lock nobody uses is removed and the command runs once more ─────────────────────

def test_a_stale_index_lock_is_cleared_and_the_commit_goes_through(repo, os_view, tries, caplog):
    _main, wt, _other = repo
    _staged(wt)
    before = _head(wt)
    lock = _lock(_gitdir(wt) / "index.lock")

    proc = _commit(wt)

    assert proc.returncode == 0, proc.stderr
    assert not lock.exists()
    assert _head(wt) != before
    assert len(tries) == 2                                  # the failed commit, then one re-run
    assert "git_lockfile_cleared" in caplog.text


@pytest.mark.parametrize("name", ["HEAD.lock", "branch"])
def test_a_stale_head_or_branch_lock_is_cleared_too(repo, os_view, name):
    main, wt, _other = repo
    _staged(wt)
    common = lockfile.git_dirs(wt)[1]
    path = _gitdir(wt) / "HEAD.lock" if name == "HEAD.lock" else common / "refs" / "heads" / "group.lock"
    lock = _lock(path)

    proc = _commit(wt)

    assert proc.returncode == 0, proc.stderr
    assert not lock.exists()


def test_a_young_lock_is_kept_and_the_failure_names_its_cause(repo, os_view, tries):
    _main, wt, _other = repo
    _staged(wt)
    lock = _lock(_gitdir(wt) / "index.lock", age=0)

    proc = _commit(wt)

    assert proc.returncode != 0
    assert proc.cause == "index_lock"
    assert lock.exists()
    assert len(tries) == 1
    assert command.git_failure_details(proc, "commit") == {"stage": "commit", "cause": "index_lock"}


def test_a_lock_is_kept_while_a_flowgate_git_runs_in_the_repository(repo, os_view, tries):
    main, wt, other = repo
    _staged(wt)
    lock = _lock(_gitdir(wt) / "index.lock")

    with lockfile.running(other):                           # another worktree of the same repository
        proc = _commit(wt)

    assert proc.returncode != 0 and proc.cause == "index_lock"
    assert lock.exists() and len(tries) == 1
    assert lockfile.judge(lock, wt) == lockfile.Verdict(lockfile.STALE, "stale")   # once it ended


@pytest.mark.skipif(not Path("/proc").is_dir() or os.name == "nt", reason="needs Linux /proc")
def test_a_lock_is_kept_while_a_live_git_works_in_the_checkout(repo, tries):
    _main, wt, _other = repo
    _staged(wt)
    lock = _lock(_gitdir(wt) / "index.lock")
    common = lockfile.git_dirs(wt)[1]
    live = subprocess.Popen(["git", "cat-file", "--batch"], cwd=wt, stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.time() + 5
        while lockfile.live_git(common) != lockfile.LIVE and time.time() < deadline:
            time.sleep(0.05)
        assert lockfile.live_git(common) == lockfile.LIVE
        proc = _commit(wt)
        assert proc.returncode != 0 and proc.cause == "index_lock"
        assert lock.exists() and len(tries) == 1
        assert lockfile.judge(lock, wt).reason == "git_process_running"
    finally:
        live.kill()
        live.wait()


def test_without_a_process_list_the_lock_is_unconfirmed_and_kept(repo, tries, monkeypatch, tmp_path, caplog):
    _main, wt, _other = repo
    _staged(wt)
    lock = _lock(_gitdir(wt) / "index.lock")
    monkeypatch.setattr(lockfile, "_PROC", tmp_path / "no-proc")      # Windows / no procfs

    proc = _commit(wt)

    assert proc.returncode != 0 and proc.cause == "index_lock"
    assert lock.exists() and len(tries) == 1
    assert lockfile.judge(lock, wt) == lockfile.Verdict(lockfile.UNCONFIRMED, "process_check_unavailable")
    assert "git_lockfile_owner_unconfirmed" in caplog.text


def test_locks_of_another_checkout_or_outside_the_git_dir_are_never_removed(repo, os_view, tmp_path):
    main, wt, other = repo
    others = _lock(_gitdir(other) / "index.lock")
    base = _lock(_gitdir(main) / "index.lock")
    loose = _lock(wt / "notes.lock")
    elsewhere = _lock(tmp_path / "index.lock")
    for path in (others, base, loose, elsewhere):
        stderr = f"fatal: Unable to create '{path}': File exists.\n"
        assert lockfile.clear_stale(stderr, wt, command="commit") is False
        assert path.exists()
        assert lockfile.judge(path, wt) == lockfile.Verdict(lockfile.UNCONFIRMED, "not_a_checkout_lock")
    # the group worktree's own commit is not hindered by the other checkouts' locks
    _staged(wt)
    assert _commit(wt).returncode == 0
    assert all(p.exists() for p in (others, base, loose, elsewhere))


def test_the_command_is_run_again_only_once(repo, os_view, monkeypatch):
    _main, wt, _other = repo
    lock = _gitdir(wt) / "index.lock"
    calls = []

    def always_locked(args, **kwargs):
        calls.append(args)
        _lock(lock)                                         # a lock "comes back" on every try
        return command._git_result(["git", *args], 128, "",
                                   f"fatal: Unable to create '{lock}': File exists.\n")
    monkeypatch.setattr(command, "_run_git_once", always_locked)

    proc = command._run_git(["add", "a.txt"], cwd=wt)

    assert proc.returncode == 128 and proc.cause == "index_lock"
    assert len(calls) == 2


def test_a_remote_command_keeps_its_own_retry_and_never_clears(repo, os_view, monkeypatch):
    _main, wt, _other = repo
    lock = _lock(_gitdir(wt) / "index.lock")
    cleared = []
    monkeypatch.setattr(lockfile, "clear_stale", lambda *a, **k: cleared.append(a) or True)
    monkeypatch.setattr(command, "REMOTE_RETRY_DELAYS", ())
    proc = command._run_git(["fetch", str(wt / "missing-remote")], cwd=wt)
    assert proc.returncode != 0 and cleared == [] and lock.exists()


# ── rule 1: a git FlowGate killed at its timeout leaves no lock ───────────────────────────────────

@pytest.mark.skipif(os.name == "nt", reason="the editor stand-in needs a POSIX shell")
def test_a_write_killed_at_its_timeout_leaves_no_index_lock(repo, os_view, caplog):
    _main, wt, _other = repo
    (wt / "a.txt").write_text("changed\n", encoding="utf-8")
    lock = _gitdir(wt) / "index.lock"
    # `git commit -a` without -m holds index.lock while its editor runs: the editor never returns here,
    # so the 1 s limit kills git with the lock taken -- what the overloaded `git add` of F57 went through.
    proc = command._run_git([*IDENT, "commit", "-a", "-q"], cwd=wt, timeout=1,
                            extra_env={"GIT_EDITOR": "sleep 5;:"})

    assert proc.returncode == -1 and proc.cause == "timeout"
    assert not lock.exists()
    assert "git_lockfile_cleared" in caplog.text
    _staged(wt, "c.txt")
    assert _commit(wt).returncode == 0                      # the next command is not blocked


def _killed_run(checkout, *, make=(), index_file=None, during=None):
    """One run as ``_run_git_once`` makes it: registered, watched right before 'git' starts, the locks
    in ``make`` created while it runs (``during`` runs inside too), then 'killed' (the run ends)."""
    with lockfile.running(checkout) as run:
        seen = lockfile.watch(checkout, index_file=index_file)
        for path in make:
            _lock(path, age=0)
        if during is not None:
            during()
    return seen, run


def test_a_lock_made_during_the_killed_git_is_removed(repo, monkeypatch):
    _main, wt, _other = repo
    monkeypatch.setattr(lockfile, "live_git", lambda common: lockfile.NONE)
    lock = _gitdir(wt) / "index.lock"
    seen, run = _killed_run(wt, make=[lock])
    assert lockfile.clear_after_kill(seen, run, command="add") == [lock]
    assert not lock.exists()


@pytest.mark.parametrize("age", [0, 0.5, 60])
def test_a_lock_there_before_the_killed_git_started_is_not_its_own(repo, monkeypatch, caplog, age):
    """Even made a moment (0 / 0.5 s) before the start -- the old 1 s slack would have taken it."""
    _main, wt, _other = repo
    monkeypatch.setattr(lockfile, "live_git", lambda common: lockfile.NONE)
    lock = _lock(_gitdir(wt) / "index.lock", age=age)
    seen, run = _killed_run(wt)
    assert lockfile.clear_after_kill(seen, run, command="add") == []
    assert lock.exists()
    assert "reason=existed_before_the_run" in caplog.text


def test_a_lock_older_than_the_start_is_not_the_killed_gits_even_if_new(repo, monkeypatch, caplog):
    _main, wt, _other = repo
    monkeypatch.setattr(lockfile, "live_git", lambda common: lockfile.NONE)
    lock = _gitdir(wt) / "index.lock"
    seen, run = _killed_run(wt, during=lambda: _lock(lock, age=5))   # an mtime from before the start
    assert lockfile.clear_after_kill(seen, run, command="add") == []
    assert lock.exists() and "reason=older_than_the_run" in caplog.text


@pytest.mark.parametrize("answer,reason", [(lockfile.UNKNOWN, "process_check_unavailable"),
                                           (lockfile.LIVE, "git_process_running")])
def test_a_killed_gits_lock_stays_unless_the_os_shows_no_git(repo, monkeypatch, caplog, answer, reason):
    _main, wt, _other = repo
    monkeypatch.setattr(lockfile, "live_git", lambda common: answer)
    lock = _gitdir(wt) / "index.lock"
    seen, run = _killed_run(wt, make=[lock])
    assert lockfile.clear_after_kill(seen, run, command="add") == []
    assert lock.exists() and f"reason={reason}" in caplog.text


def test_a_killed_git_does_not_take_a_lock_another_flowgate_git_holds(repo, monkeypatch):
    _main, wt, other = repo
    monkeypatch.setattr(lockfile, "live_git", lambda common: lockfile.NONE)
    lock = _gitdir(wt) / "index.lock"
    seen, run = _killed_run(wt, make=[lock])
    with lockfile.running(other):                           # still running in the same repository
        assert lockfile.clear_after_kill(seen, run, command="add") == []
    assert lock.exists()


def test_a_flowgate_git_that_overlapped_the_killed_one_keeps_its_lock(repo, monkeypatch, caplog):
    main, wt, other = repo
    monkeypatch.setattr(lockfile, "live_git", lambda common: lockfile.NONE)
    lock = _gitdir(wt) / "index.lock"

    def another_git_came_and_went():
        with lockfile.running(other):
            pass
    seen, run = _killed_run(wt, make=[lock], during=another_git_came_and_went)
    assert lockfile.clear_after_kill(seen, run, command="add") == []
    assert lock.exists() and "reason=flowgate_git_overlapped" in caplog.text
    # one already running in the repository when the killed git started counts the same
    lock.unlink()
    with lockfile.running(main):
        seen, run = _killed_run(wt, make=[lock])
    assert lockfile.clear_after_kill(seen, run, command="add") == []
    assert lock.exists()


def test_a_flowgate_git_in_another_repository_does_not_matter(repo, monkeypatch, tmp_path):
    _main, wt, _other = repo
    monkeypatch.setattr(lockfile, "live_git", lambda common: lockfile.NONE)
    elsewhere = tmp_path / "elsewhere"
    _git("init", "-q", str(elsewhere), cwd=tmp_path)
    lock = _gitdir(wt) / "index.lock"

    def unrelated():
        with lockfile.running(elsewhere):
            pass
    seen, run = _killed_run(wt, make=[lock], during=unrelated)
    assert lockfile.clear_after_kill(seen, run, command="add") == [lock]


def test_a_scratch_index_lock_is_cleared_only_inside_the_checkouts_git_dir(repo, monkeypatch, tmp_path):
    _main, wt, _other = repo
    monkeypatch.setattr(lockfile, "live_git", lambda common: lockfile.NONE)
    outside = tmp_path / "scratch" / "index"
    outside.parent.mkdir()
    inside = _gitdir(wt) / "flowgate-scratch-index"
    out_lock, in_lock = Path(f"{outside}.lock"), Path(f"{inside}.lock")
    sneaky = str(_gitdir(wt) / ".." / ".." / ".." / ".." / "scratch" / "index")     # '..' out of the git dir

    seen, run = _killed_run(wt, make=[out_lock], index_file=str(outside))
    assert lockfile.clear_after_kill(seen, run, command="read-tree") == [] and out_lock.exists()
    out_lock.unlink()
    seen, run = _killed_run(wt, make=[out_lock], index_file=sneaky)
    assert lockfile.clear_after_kill(seen, run, command="read-tree") == [] and out_lock.exists()
    seen, run = _killed_run(wt, make=[in_lock], index_file=str(inside))
    assert lockfile.clear_after_kill(seen, run, command="read-tree") == [in_lock] and not in_lock.exists()


def test_a_remote_command_killed_at_its_timeout_never_clears(repo, monkeypatch):
    _main, wt, _other = repo
    watched, cleared = [], []
    monkeypatch.setattr(lockfile, "watch", lambda *a, **k: watched.append(a) or None)
    monkeypatch.setattr(lockfile, "clear_after_kill", lambda *a, **k: cleared.append(a) or [])

    def timeout(args, **kwargs):
        raise subprocess.TimeoutExpired(args, kwargs.get("timeout"))
    monkeypatch.setattr(command.subprocess, "run", timeout)

    for sub in sorted(command.REMOTE_GIT_COMMANDS):
        proc = command._run_git_once([sub, "origin"], cwd=wt, timeout=1)
        assert proc.returncode == -1 and proc.cause == "timeout"
    assert watched == [] and cleared == []
    proc = command._run_git_once(["add", "a.txt"], cwd=wt, timeout=1)             # a local one does
    assert proc.returncode == -1 and len(watched) == 1 and len(cleared) == 1


# ── the owner check: what cannot be read is "cannot confirm", never "no git" ─────────────────────

def _fake_proc(root: Path, *, argv, cwd: Path, environ=b"", mounts="proc /proc proc rw,nosuid,nodev 0 0\n"):
    """A ``/proc`` with one process. ``argv`` / ``environ`` None: that file cannot be read (a directory
    stands in, so it fails for root as well); environ "gone": the process ended meanwhile."""
    (root / "self").mkdir(parents=True, exist_ok=True)
    (root / "self" / "mounts").write_text(mounts, encoding="utf-8")
    pid = root / "987654321"
    pid.mkdir()
    if argv is None:
        (pid / "cmdline").mkdir()
    else:
        (pid / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
    (pid / "cwd").symlink_to(cwd)
    if environ is None:
        (pid / "environ").mkdir()
    elif environ != "gone":
        (pid / "environ").write_bytes(environ)
    return root


posix_only = pytest.mark.skipif(os.name == "nt", reason="the /proc stand-in needs symlinks")


@posix_only
def test_a_git_pointed_at_the_repository_by_git_dir_is_live(repo, monkeypatch, tmp_path):
    main, wt, _other = repo
    away = tmp_path / "away"
    away.mkdir()
    common = lockfile.git_dirs(wt)[1]
    env = b"PATH=/usr/bin\0GIT_DIR=" + str(main / ".git").encode() + b"\0"
    monkeypatch.setattr(lockfile, "_PROC", _fake_proc(tmp_path / "proc", argv=["git", "add", "x"],
                                                      cwd=away, environ=env))
    assert lockfile.live_git(common) == lockfile.LIVE


@posix_only
@pytest.mark.parametrize("argv,environ", [(["git", "add", "x"], None),        # environ unreadable
                                          (None, b"PATH=/usr/bin\0")])        # cmdline unreadable
def test_a_process_that_cannot_be_read_leaves_the_owner_unconfirmed(repo, monkeypatch, tmp_path, caplog,
                                                                    argv, environ):
    """A git started outside the checkout with GIT_DIR=<this repository>: with its environment unreadable
    it would look unrelated -- it must make the check UNKNOWN, and rule 2 keep the lock."""
    _main, wt, _other = repo
    away = tmp_path / "away"
    away.mkdir()
    common = lockfile.git_dirs(wt)[1]
    monkeypatch.setattr(lockfile, "_PROC", _fake_proc(tmp_path / "proc", argv=argv, cwd=away,
                                                      environ=environ))
    assert lockfile.live_git(common) == lockfile.UNKNOWN
    lock = _lock(_gitdir(wt) / "index.lock")
    assert lockfile.judge(lock, wt) == lockfile.Verdict(lockfile.UNCONFIRMED, "process_check_unavailable")
    stderr = f"fatal: Unable to create '{lock}': File exists.\n"
    assert lockfile.clear_stale(stderr, wt, command="add") is False
    assert lock.exists() and "git_lockfile_owner_unconfirmed" in caplog.text


@posix_only
@pytest.mark.parametrize("mounts,answer", [
    ("proc /proc proc rw,nosuid,nodev 0 0\n", lockfile.NONE),
    ("proc /proc proc rw,nosuid,hidepid=0 0 0\n", lockfile.NONE),
    ("proc /proc proc rw,nosuid,hidepid=2 0 0\n", lockfile.UNKNOWN),
    ("proc /proc proc rw,hidepid=invisible,gid=10 0 0\n", lockfile.UNKNOWN),
])
def test_an_unrelated_git_is_none_unless_proc_hides_processes(repo, monkeypatch, tmp_path, mounts, answer):
    _main, wt, _other = repo
    away = tmp_path / "away"
    away.mkdir()
    common = lockfile.git_dirs(wt)[1]
    monkeypatch.setattr(lockfile, "_PROC", _fake_proc(tmp_path / "proc", argv=["git", "status"], cwd=away,
                                                      environ=b"PATH=/usr/bin\0", mounts=mounts))
    assert lockfile.live_git(common) == answer


@posix_only
def test_a_git_that_ended_while_looked_at_is_not_counted(repo, monkeypatch, tmp_path):
    _main, wt, _other = repo
    common = lockfile.git_dirs(wt)[1]
    monkeypatch.setattr(lockfile, "_PROC", _fake_proc(tmp_path / "proc", argv=["git", "add", "x"], cwd=wt,
                                                      environ="gone"))
    assert lockfile.live_git(common) == lockfile.NONE


# ── the pieces ────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("stderr,cause", [
    ("fatal: Unable to create '/srv/x/.git/worktrees/g/index.lock': File exists.", "index_lock"),
    ("fatal: Unable to create '/srv/x/.git/HEAD.lock': File exists.", "ref_lock"),
    ("fatal: cannot lock ref 'refs/heads/main': is at abc but expected def", "ref_lock"),
])
def test_an_index_lock_is_its_own_cause(stderr, cause):
    proc = subprocess.CompletedProcess(["git", "commit"], 128, "", stderr)
    assert command.git_failure_cause(proc) == cause
    assert command.remote_failure_retryable(proc) is True


def test_the_failure_summary_names_no_path():
    stderr = ("fatal: Unable to create '/home/flowgate/storage/x/.git/worktrees/g/index.lock': File exists.\n\n"
              "Another git process seems to be running in this repository, e.g.\n"
              "remove the file manually to continue.\n")
    assert command.git_failure_summary(stderr) == "remove the file manually to continue."
    line = command.git_failure_summary("fatal: Unable to create '/home/u/r/.git/index.lock': File exists.")
    assert "/home" not in line and "index.lock" not in line and "File exists" in line
    assert "C:" not in command.git_failure_summary(r"error: open C:\work\repo\a.txt failed")


def test_git_dirs_of_a_linked_worktree_and_a_main_checkout(repo):
    main, wt, _other = repo
    gitdir, common = lockfile.git_dirs(wt / ".")
    assert gitdir == _gitdir(wt).resolve() and common == (main / ".git").resolve()
    assert lockfile.git_dirs(main) == ((main / ".git").resolve(), (main / ".git").resolve())
    assert lockfile.checkout_locks(gitdir, common)[-1] == common / "refs" / "heads" / "group.lock"
    assert lockfile.work_dir(["-C", str(wt), "status"], None) == wt
    assert lockfile.work_dir([f"--git-dir={main / '.git'}", "ls-tree", "HEAD"], wt) == main / ".git"


def test_one_stale_age_for_every_rule():
    from flowgate.delivery.gate.publish import approval_freeze
    assert approval_freeze.lockfile_stale_age_sec() == lockfile.stale_age_sec()
    assert lockfile.stale_age_sec() == lockfile.STALE_AGE_SEC == 15


def test_a_lock_older_than_15_seconds_is_stale_a_younger_one_waits(repo, os_view):
    _main, wt, _other = repo
    lock = _lock(_gitdir(wt) / "index.lock", age=lockfile.STALE_AGE_SEC + 5)
    assert lockfile.judge(lock, wt) == lockfile.Verdict(lockfile.STALE, "stale")
    _lock(lock, age=lockfile.STALE_AGE_SEC - 5)
    assert lockfile.judge(lock, wt) == lockfile.Verdict(lockfile.WAIT, "young")


# ── the approval freeze uses the same rule (it never cleared before) ─────────────────────────────

def test_the_approval_freeze_clears_a_stale_group_lock(repo, os_view):
    from flowgate.delivery.gate.publish import approval_freeze as af
    _main, wt, _other = repo
    lock = _lock(_gitdir(wt) / "index.lock")
    assert af.handle_lockfile(lock, wt) == af.GONE
    assert not lock.exists()
    assert af.handle_lockfile(lock, wt) == af.GONE


def test_the_approval_freeze_waits_for_a_young_lock_and_parks_an_unconfirmed_one(repo, monkeypatch, tmp_path):
    from flowgate.delivery.gate.publish import approval_freeze as af
    _main, wt, _other = repo
    young = _lock(_gitdir(wt) / "index.lock", age=0)
    assert af.handle_lockfile(young, wt) == af.WAIT and young.exists()
    young.unlink()
    old = _lock(_gitdir(wt) / "HEAD.lock")
    monkeypatch.setattr(lockfile, "_PROC", tmp_path / "no-proc")
    assert af.handle_lockfile(old, wt) == af.UNCONFIRMED and old.exists()
    pin = _lock(Path(lockfile.git_dirs(wt)[1]) / "refs" / "heads" / "pin.lock")
    assert af.handle_lockfile(pin, wt) == af.UNCONFIRMED and pin.exists()      # not a checkout lock


# ── the manual commit path: index writes get the write limit ─────────────────────────────────────

@pytest.mark.parametrize("args,timeout", [
    (["add", "x"], command.GIT_LOCAL_TIMEOUT_SEC),
    (["--literal-pathspecs", "add", "--pathspec-from-file=p"], command.GIT_LOCAL_TIMEOUT_SEC),
    (["read-tree", "--reset", "HEAD"], command.GIT_LOCAL_TIMEOUT_SEC),
    (["write-tree"], command.GIT_LOCAL_TIMEOUT_SEC),
    (["reset", "-q", "HEAD"], command.GIT_LOCAL_TIMEOUT_SEC),
    (["checkout", "HEAD"], command.GIT_LOCAL_TIMEOUT_SEC),
    (["status", "--porcelain=v2"], 15),
    (["rev-parse", "--verify", "HEAD"], 15),
    (["ls-files", "--stage", "-z"], 15),
])
def test_manual_index_writes_get_the_write_limit(args, timeout):
    from flowgate.infra.git.worktree import manual
    assert manual._git_timeout(args) == timeout


def test_a_manual_git_error_carries_its_step_and_cause_without_a_path(repo, os_view):
    from flowgate.infra.git.worktree import manual
    from flowgate.infra.git.credentials import GitServiceError
    _main, wt, _other = repo
    (wt / "b.txt").write_text("b\n", encoding="utf-8")
    _lock(_gitdir(wt) / "index.lock", age=0)
    with pytest.raises(GitServiceError) as caught:
        manual._git(wt, ["add", "b.txt"])
    err = caught.value
    assert err.code == "git_error"
    assert err.details["stage"] == "add" and err.details["cause"] == "index_lock"
    assert str(wt) not in err.details["summary"] and "index.lock" not in err.details["summary"]
