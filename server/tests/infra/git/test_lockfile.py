import contextlib
import os
import time
from pathlib import Path

import pytest

from flowgate.infra import db  # noqa: F401  (loaded first: the git modules import each other in a cycle)
from flowgate.infra.git import lockfile

LOCK_ERROR = "fatal: Unable to create '{path}': File exists.\n\nAnother git process seems to be running"


def age(path: Path, seconds: float) -> None:
    moment = time.time() - seconds
    os.utime(path, (moment, moment))


def test_lock_that_could_not_be_created_is_read_from_the_message():
    message = LOCK_ERROR.format(path="/r/.git/index.lock")
    assert lockfile.lockfile_in(message) == Path("/r/.git/index.lock")
    assert lockfile.existing_lockfile_in(message) == Path("/r/.git/index.lock")


def test_lock_that_failed_for_another_reason_is_not_an_existing_lock():
    message = "fatal: Unable to create '/r/.git/index.lock': Permission denied"
    assert lockfile.lockfile_in(message) == Path("/r/.git/index.lock")
    assert lockfile.existing_lockfile_in(message) is None


@pytest.mark.parametrize("message", [None, "", "fatal: not a git repository", "Unable to create '/r/file.txt'"])
def test_message_without_a_lock_names_none(message):
    assert lockfile.lockfile_in(message) is None
    assert lockfile.existing_lockfile_in(message) is None


def test_directory_option_moves_the_working_folder():
    assert lockfile.effective_cwd(["-C", "sub", "status"], "/r") == Path("/r/sub")
    assert lockfile.effective_cwd(["-C", "/abs", "status"], "/r") == Path("/abs")
    assert lockfile.effective_cwd(["-c", "a=b", "status"], "/r") == Path("/r")
    assert lockfile.effective_cwd(["status", "-C", "later"], "/r") == Path("/r")
    assert lockfile.effective_cwd(["status"], None) is None


def test_git_dir_option_names_the_working_place():
    assert lockfile.work_dir(["--git-dir=/g", "status"], "/r") == Path("/g")
    assert lockfile.work_dir(["--git-dir", "g", "log"], "/r") == Path("/r/g")
    assert lockfile.work_dir(["status"], "/r") == Path("/r")


def test_stale_age_is_fifteen_seconds_by_default(monkeypatch):
    monkeypatch.delenv("FLOWGATE_LOCKFILE_STALE_AGE_SEC", raising=False)
    assert lockfile.stale_age_sec() == 15


@pytest.mark.parametrize("value, expected", [("3600", 3600), ("1", 10), ("999999", 86400), ("soon", 15), ("", 15)])
def test_stale_age_is_clamped_in_a_test_run(monkeypatch, value, expected):
    monkeypatch.setenv("FLOWGATE_LOCKFILE_STALE_AGE_SEC", value)
    assert lockfile.stale_age_sec() == expected


def test_git_dirs_of_a_checkout_and_its_subfolder(git_remote):
    seed = git_remote().seed
    (seed / "sub").mkdir()
    expected = ((seed / ".git").resolve(), (seed / ".git").resolve())
    assert lockfile.git_dirs(seed) == expected
    assert lockfile.git_dirs(seed / "sub") == expected


def test_git_dirs_of_a_bare_repository_is_itself(git_remote):
    bare = git_remote().bare
    assert lockfile.git_dirs(bare) == (bare.resolve(), bare.resolve())


def test_git_dirs_of_a_linked_worktree_share_the_common_dir(git_remote, tmp_path):
    remote = git_remote()
    worktree = tmp_path / "linked"
    remote.git("worktree", "add", "-b", "linked-branch", str(worktree))
    gitdir, common = lockfile.git_dirs(worktree)
    assert common == (remote.seed / ".git").resolve()
    assert gitdir == (remote.seed / ".git" / "worktrees" / "linked").resolve()


def test_git_dirs_outside_any_repository_is_none(tmp_path):
    assert lockfile.git_dirs(tmp_path) is None
    assert lockfile.git_dirs(None) is None


def test_checkout_locks_are_index_head_and_the_branch_ref(git_remote):
    seed = git_remote().seed
    gitdir, common = lockfile.git_dirs(seed)
    assert lockfile.checkout_locks(gitdir, common) == [
        gitdir / "index.lock", gitdir / "HEAD.lock", common / "refs" / "heads" / "main.lock"]


def test_detached_checkout_has_no_branch_lock(git_remote):
    remote = git_remote()
    remote.git("checkout", "--detach")
    gitdir, common = lockfile.git_dirs(remote.seed)
    assert lockfile.checkout_locks(gitdir, common) == [gitdir / "index.lock", gitdir / "HEAD.lock"]


def test_missing_lock_is_gone(git_remote):
    seed = git_remote().seed
    verdict = lockfile.judge(seed / ".git" / "index.lock", seed)
    assert (verdict.kind, verdict.reason) == (lockfile.GONE, "gone")


def test_young_lock_waits_and_is_kept(git_remote):
    seed = git_remote().seed
    lock = seed / ".git" / "index.lock"
    lock.write_text("")
    assert lockfile.judge(lock, seed).kind == lockfile.WAIT
    verdict = lockfile.clear(lock, seed)
    assert verdict.kind == lockfile.WAIT and lock.exists()


def test_old_file_that_is_not_a_checkout_lock_is_never_removed(git_remote):
    seed = git_remote().seed
    other = seed / ".git" / "other.lock"
    other.write_text("")
    age(other, 3600)
    verdict = lockfile.clear(other, seed)
    assert (verdict.kind, verdict.reason) == (lockfile.UNCONFIRMED, "not_a_checkout_lock")
    assert other.exists()


def test_old_lock_of_an_unknown_checkout_is_not_removed(git_remote, tmp_path):
    lock = tmp_path / "index.lock"
    lock.write_text("")
    age(lock, 3600)
    assert lockfile.clear(lock, tmp_path).kind == lockfile.UNCONFIRMED
    assert lock.exists()


def test_stale_clearing_needs_a_lock_in_the_failure_message(git_remote):
    seed = git_remote().seed
    assert lockfile.clear_stale("fatal: something else", seed) is False
    assert lockfile.clear_stale(LOCK_ERROR.format(path=seed / ".git" / "index.lock"), None) is False


def test_young_lock_in_a_failure_message_is_kept(git_remote):
    seed = git_remote().seed
    lock = seed / ".git" / "index.lock"
    lock.write_text("")
    assert lockfile.clear_stale(LOCK_ERROR.format(path=lock), seed) is False
    assert lock.exists()


def make_lock(path: Path, seconds: float = 3600) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("")
    age(path, seconds)
    return path


STALE, WAIT, UNCONFIRMED = lockfile.STALE, lockfile.WAIT, lockfile.UNCONFIRMED

# (what the process table shows, verdict, reason, lock still there)
PROCESS_TABLES = [
    pytest.param(lambda t, here, other: None, STALE, "stale", False, id="no-process"),
    pytest.param(lambda t, here, other: t.add_git(here, "status"),
                 WAIT, "git_process_running", True, id="git-working-in-the-repository"),
    pytest.param(lambda t, here, other: t.add_git(other, "-C", str(here), "status"),
                 WAIT, "git_process_running", True, id="git-pointed-at-the-repository-by--C"),
    pytest.param(lambda t, here, other: t.add_git(other, "status", environ={"GIT_DIR": str(here / ".git")}),
                 WAIT, "git_process_running", True, id="git-pointed-at-the-repository-by-GIT_DIR"),
    pytest.param(lambda t, here, other: t.add_git(other, "status"), STALE, "stale", False, id="git-in-another-repository"),
    pytest.param(lambda t, here, other: t.add_other(here), STALE, "stale", False, id="other-program-in-the-repository"),
    pytest.param(lambda t, here, other: t.add_git_without_environment(here, "status"),
                 STALE, "stale", False, id="git-that-ended-while-looked-at"),
    pytest.param(lambda t, here, other: t.mount("rw,nosuid,hidepid=0"), STALE, "stale", False, id="hidepid-off"),
    pytest.param(lambda t, here, other: t.mount("rw,nosuid,hidepid=2"),
                 UNCONFIRMED, "process_check_unavailable", True, id="hidepid-on"),
    pytest.param(lambda t, here, other: t.unmount(),
                 UNCONFIRMED, "process_check_unavailable", True, id="no-mount-table"),
    pytest.param(lambda t, here, other: t.add_unreadable_process(),
                 UNCONFIRMED, "process_check_unavailable", True, id="command-line-unreadable"),
    pytest.param(lambda t, here, other: t.add_unreadable_git(here, "status"),
                 UNCONFIRMED, "process_check_unavailable", True, id="environment-unreadable"),
]


@pytest.mark.parametrize("show, kind, reason, kept", PROCESS_TABLES)
def test_old_index_lock_verdict_follows_the_process_table(git_remote, process_table, show, kind, reason, kept):
    seed, other = git_remote().seed, git_remote().seed
    lock = make_lock(seed / ".git" / "index.lock")
    show(process_table, seed, other)
    verdict = lockfile.clear(lock, seed)
    assert (verdict.kind, verdict.reason) == (kind, reason)
    assert lock.exists() is kept


@pytest.mark.parametrize("name", ["index.lock", "HEAD.lock", "refs/heads/main.lock"])
def test_old_lock_of_the_checkout_is_removed_when_no_git_works_there(git_remote, process_table, name):
    seed = git_remote().seed
    lock = make_lock(seed / ".git" / name)
    verdict = lockfile.clear(lock, seed)
    assert (verdict.kind, verdict.reason) == (STALE, "stale")
    assert not lock.exists()


@pytest.mark.parametrize("name, kind, reason, kept", [
    pytest.param("worktrees/linked/index.lock", STALE, "stale", False, id="own-index-lock"),
    pytest.param("refs/heads/linked-branch.lock", STALE, "stale", False, id="own-branch-lock"),
    pytest.param("index.lock", UNCONFIRMED, "not_a_checkout_lock", True, id="index-lock-of-the-main-checkout"),
])
def test_old_lock_seen_from_a_linked_worktree_is_removed_only_when_it_is_its_own(
        git_remote, process_table, tmp_path, name, kind, reason, kept):
    remote = git_remote()
    worktree = tmp_path / "linked"
    remote.git("worktree", "add", "-b", "linked-branch", str(worktree))
    lock = make_lock(remote.seed / ".git" / name)
    verdict = lockfile.clear(lock, worktree)
    assert (verdict.kind, verdict.reason) == (kind, reason)
    assert lock.exists() is kept


@pytest.mark.parametrize("seconds, limit, kind, reason, kept", [
    pytest.param(3, None, WAIT, "young", True, id="younger-than-the-default-limit"),
    pytest.param(60, None, STALE, "stale", False, id="older-than-the-default-limit"),
    pytest.param(1800, "3600", WAIT, "young", True, id="younger-than-a-longer-limit"),
    pytest.param(7200, "3600", STALE, "stale", False, id="older-than-a-longer-limit"),
])
def test_lock_is_removed_only_after_the_stale_age(git_remote, process_table, monkeypatch, seconds, limit, kind,
                                                  reason, kept):
    if limit is None:
        monkeypatch.delenv("FLOWGATE_LOCKFILE_STALE_AGE_SEC", raising=False)
    else:
        monkeypatch.setenv("FLOWGATE_LOCKFILE_STALE_AGE_SEC", limit)
    seed = git_remote().seed
    lock = make_lock(seed / ".git" / "index.lock", seconds)
    verdict = lockfile.clear(lock, seed)
    assert (verdict.kind, verdict.reason) == (kind, reason)
    assert lock.exists() is kept


def test_stale_lock_in_a_failure_message_is_removed_once(git_remote, process_table):
    seed = git_remote().seed
    lock = make_lock(seed / ".git" / "index.lock")
    message = LOCK_ERROR.format(path=lock)
    assert lockfile.clear_stale(message, seed) is True
    assert not lock.exists()
    assert lockfile.clear_stale(message, seed) is False


def test_command_stopped_before_its_stale_lock_rerun_starts_no_second_git(git_remote, process_table):
    """F175-10: inside ``git_stop_check`` a stop seen after the failure keeps the stale lock and returns that failure;
    the same command without a stop clears the lock and runs again."""
    from flowgate.infra.git import command

    seed = git_remote().seed
    lock = make_lock(seed / ".git" / "index.lock")
    asked = []

    def stopped():
        asked.append(True)
        return True

    with command.git_stop_check(stopped):
        first = command._run_git(["reset", "--hard", "HEAD"], cwd=seed)
    assert first.returncode != 0 and lock.exists() and asked == [True]
    again = command._run_git(["reset", "--hard", "HEAD"], cwd=seed)
    assert again.returncode == 0 and not lock.exists() and asked == [True]


def test_old_lock_in_a_failure_message_is_kept_while_git_works_in_the_repository(git_remote, process_table):
    seed = git_remote().seed
    lock = make_lock(seed / ".git" / "index.lock")
    process_table.add_git(seed, "commit")
    assert lockfile.clear_stale(LOCK_ERROR.format(path=lock), seed) is False
    assert lock.exists()


def kill_run(seed: Path, *, before: bool = False, offset_ns: int = 10**9, nested: bool = False) -> tuple[Path, list]:
    """One killed git: the lock appears while it runs (``before``: it was there already)."""
    lock = seed / ".git" / "index.lock"
    if before:
        lock.write_text("")
    peer = lockfile.running(seed) if nested else contextlib.nullcontext()
    with peer, lockfile.running(seed) as run:
        seen = lockfile.watch(seed)
        if not before:
            lock.write_text("")
        stamp = seen.started_ns + offset_ns
        os.utime(lock, ns=(stamp, stamp))
    return lock, lockfile.clear_after_kill(seen, run)


@pytest.mark.parametrize("options, show, removed", [
    pytest.param({}, lambda t, seed: None, True, id="made-by-the-killed-git"),
    pytest.param({"offset_ns": -10**9}, lambda t, seed: None, False, id="older-than-the-run"),
    pytest.param({"before": True}, lambda t, seed: None, False, id="there-before-the-run"),
    pytest.param({"nested": True}, lambda t, seed: None, False, id="another-flowgate-git-in-the-repository"),
    pytest.param({}, lambda t, seed: t.add_git(seed, "gc"), False, id="git-process-still-working"),
    pytest.param({}, lambda t, seed: t.unmount(), False, id="process-table-unavailable"),
])
def test_lock_of_a_killed_git_is_removed_only_when_that_run_made_it(git_remote, process_table, options, show, removed):
    seed = git_remote().seed
    show(process_table, seed)
    lock, cleared = kill_run(seed, **options)
    assert cleared == ([lock] if removed else [])
    assert lock.exists() is not removed
