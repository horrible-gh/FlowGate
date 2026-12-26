import shutil
from pathlib import Path

import pytest

import config as server_settings  # noqa: F401  (importing it exports FLOWGATE_* values: load it before the env guard looks)
import flowgate  # noqa: F401
from flowgate.infra import db  # noqa: F401  (loaded first: the git modules import each other in a cycle)
from flowgate.delivery.gate.merge import review  # noqa: F401
from flowgate.delivery.gate.repository import git_integration
from flowgate.infra.git.credentials import GitServiceError
from flowgate.infra.git.locks import manager as locks
from flowgate.infra.git.worktree import registry, service
from testkit import git, seed
from testkit.seed import infra_git as seed_git

MODULE = seed_git.MODULE


def ensure(slot) -> str:
    return service.ensure_worktree(slot.project_id, MODULE, slot.group_id)


def sync(slot) -> dict:
    return service.ensure_initial_group_source_sync(slot.project_id, MODULE, slot.group_id)


def commit_file(slot, name: str, text: str = "x\n") -> str:
    (slot.path / name).write_text(text, encoding="utf-8")
    slot.work("add", "-A")
    slot.work("commit", "-q", "-m", f"add {name}")
    return slot.work("rev-parse", "HEAD")


def assert_slot_is_whole(slot, head: str) -> None:
    assert slot.registered().count(slot.path.resolve()) == 1
    assert slot.work("symbolic-ref", "--short", "HEAD") == slot.branch
    assert slot.work("rev-parse", "HEAD") == head
    assert (slot.path / "README.md").read_text(encoding="utf-8") == "hello\n"
    assert slot.work("status", "--porcelain") == ""
    ledger = slot.ledger()
    assert (ledger["worktree_registered"], ledger["branch"]) == (1, slot.branch)


def test_project_without_git_integration_is_skipped(store):
    project = seed.projects.create_project(seed.users.create_admin())
    group = seed.flows.create_flow(project, module=MODULE)
    assert service.ensure_worktree(project["project_id"], MODULE, group["group_id"]) == "skipped"
    assert git_integration.get_state(group["group_id"]) is None


def test_first_request_clones_the_base_and_makes_the_group_slot(integrated):
    slot = integrated
    assert not slot.base_root.exists()
    assert ensure(slot) == "ok"
    assert (slot.base_root / ".git").is_dir()
    assert_slot_is_whole(slot, git.run(["rev-parse", "main"], slot.remote.bare))


def test_repeated_request_leaves_the_slot_as_it_is(provisioned):
    slot = provisioned
    head = slot.work("rev-parse", "HEAD")
    (slot.path / "work.txt").write_text("mine\n", encoding="utf-8")
    assert ensure(slot) == "ok"
    assert slot.registered().count(slot.path.resolve()) == 1
    assert slot.work("rev-parse", "HEAD") == head
    assert (slot.path / "work.txt").read_text(encoding="utf-8") == "mine\n"


def test_directory_squatting_on_the_slot_is_kept_and_the_retry_after_its_removal_succeeds(integrated):
    slot = integrated
    slot.path.mkdir(parents=True)
    (slot.path / "mine.txt").write_text("keep\n", encoding="utf-8")
    assert ensure(slot) == "failed"
    assert service.take_worktree_failure_reason() == "worktree_path_occupied"
    assert (slot.path / "mine.txt").read_text(encoding="utf-8") == "keep\n"
    assert slot.path.resolve() not in slot.registered()
    assert not (slot.ledger() or {}).get("worktree_registered")
    shutil.rmtree(slot.path)
    assert ensure(slot) == "ok"
    assert_slot_is_whole(slot, git.run(["rev-parse", "main"], slot.remote.bare))


def test_empty_directory_on_the_slot_is_replaced_by_the_worktree(integrated):
    integrated.path.mkdir(parents=True)
    assert ensure(integrated) == "ok"
    assert_slot_is_whole(integrated, git.run(["rev-parse", "main"], integrated.remote.bare))


def directory_deleted_and_pruned(slot):
    shutil.rmtree(slot.path)
    slot.base("worktree", "prune")


def directory_deleted_pruned_and_unregistered(slot):
    directory_deleted_and_pruned(slot)
    git_integration.unregister_worktree(slot.group_id)


def registered_without_checkout(slot):
    """An interruption after ``worktree add --no-checkout``: registered, no index, no files."""
    slot.base("worktree", "remove", "--force", str(slot.path))
    slot.base("worktree", "add", "--no-checkout", str(slot.path), slot.branch)
    git_integration.unregister_worktree(slot.group_id)
    assert not (slot.path / "README.md").exists()


@pytest.mark.parametrize("interrupt", [
    pytest.param(directory_deleted_and_pruned, id="directory-deleted-and-pruned"),
    pytest.param(directory_deleted_pruned_and_unregistered, id="directory-deleted-pruned-and-unregistered"),
    pytest.param(registered_without_checkout, id="registered-without-checkout"),
])
def test_slot_left_by_an_interrupted_operation_is_completed(provisioned, interrupt):
    slot = provisioned
    head = slot.work("rev-parse", "HEAD")
    interrupt(slot)
    assert ensure(slot) == "ok"
    assert_slot_is_whole(slot, head)


class StaleRegistrationKept(Exception):
    """Raised when a deleted slot's stale worktree registration blocks provisioning it again."""


def test_slot_directory_deleted_without_pruning_is_provisioned_again(provisioned):
    slot = provisioned
    head = slot.work("rev-parse", "HEAD")
    shutil.rmtree(slot.path)
    outcome = ensure(slot)
    if outcome == "ok":
        assert_slot_is_whole(slot, head)
        return
    reason = service.take_worktree_failure_reason()
    stale = slot.path.resolve() in slot.registered() and not slot.path.exists()
    if outcome == "failed" and stale:
        raise StaleRegistrationKept(reason)
    pytest.fail(f"unexpected outcome {outcome!r} ({reason!r}); stale registration present: {stale}")


def test_work_branch_kept_on_the_remote_is_continued_and_tracks_it(integrated):
    slot, seed_clone = integrated, integrated.remote.seed
    slot.remote.git("checkout", "-q", "-b", "kept", "main")
    (seed_clone / "resume.txt").write_text("before the restart\n", encoding="utf-8")
    slot.remote.git("add", "-A")
    slot.remote.git("commit", "-q", "-m", "work before the restart")
    slot.remote.git("push", "origin", f"kept:refs/heads/{slot.branch}")
    tip = git.run(["rev-parse", "kept"], seed_clone)
    assert ensure(slot) == "ok"
    assert slot.work("rev-parse", "HEAD") == tip
    assert (slot.path / "resume.txt").read_text(encoding="utf-8") == "before the restart\n"
    assert slot.base("config", f"branch.{slot.branch}.remote") == "origin"
    assert slot.base("config", f"branch.{slot.branch}.merge") == f"refs/heads/{slot.branch}"


def test_local_work_branch_ahead_of_the_base_is_attached_unchanged(provisioned):
    slot = provisioned
    tip = commit_file(slot, "extra.txt")
    slot.base("worktree", "remove", "--force", str(slot.path))
    git_integration.unregister_worktree(slot.group_id)
    assert ensure(slot) == "ok"
    assert slot.work("rev-parse", "HEAD") == tip
    assert (slot.path / "extra.txt").exists()


def test_busy_group_lock_fails_the_request_and_the_next_one_succeeds(integrated):
    slot = integrated
    ctx = locks.new_context("req")
    held = locks.acquire("G", slot.project_id, group_id=slot.group_id, holder_kind="branch_meta", ctx=ctx)
    assert held.ok
    try:
        assert ensure(slot) == "failed"
        assert service.take_worktree_failure_reason() == "git_busy"
        assert not slot.path.exists()
    finally:
        locks.release(ctx, held.lock_key)
    assert ensure(slot) == "ok"
    assert_slot_is_whole(slot, git.run(["rev-parse", "main"], slot.remote.bare))


def test_initial_sync_of_a_project_without_git_integration_is_not_performed(store):
    project = seed.projects.create_project(seed.users.create_admin())
    group = seed.flows.create_flow(project, module=MODULE)
    result = service.ensure_initial_group_source_sync(project["project_id"], MODULE, group["group_id"])
    assert result == {"performed": False, "reason": "git_disabled", "sha": None}


def test_initial_sync_before_the_slot_exists_is_not_performed(integrated):
    assert sync(integrated) == {"performed": False, "reason": "worktree_missing", "sha": None}


def test_initial_sync_resets_the_slot_to_the_fork_commit_once(provisioned):
    slot = provisioned
    fork = slot.work("rev-parse", "HEAD")
    commit_file(slot, "early.txt")
    (slot.path / "junk.txt").write_text("debris\n", encoding="utf-8")
    (slot.path / "README.md").write_text("edited\n", encoding="utf-8")
    assert sync(slot) == {"performed": True, "reason": "ok", "sha": fork}
    assert_slot_is_whole(slot, fork)
    assert not (slot.path / "junk.txt").exists() and not (slot.path / "early.txt").exists()
    assert slot.ledger()["initial_source_sync_at"]
    assert sync(slot) == {"performed": False, "reason": "already_synced", "sha": None}


def assert_group_lock_is_free(slot) -> None:
    ctx = locks.new_context("req")
    held = locks.acquire("G", slot.project_id, group_id=slot.group_id, holder_kind="branch_meta", ctx=ctx)
    assert held.ok
    locks.release(ctx, held.lock_key)


@pytest.mark.parametrize("stop_at, reset, cleaned", [
    pytest.param(1, False, False, id="before-the-first-command"),
    pytest.param(2, False, False, id="after-the-base-commit-lookup"),
    pytest.param(3, True, False, id="after-the-reset"),
    pytest.param(4, True, True, id="after-the-clean"),
    pytest.param(5, True, True, id="after-the-last-rev-parse"),
])
def test_initial_sync_stopped_at_a_check_runs_no_more_commands_and_the_next_call_syncs(provisioned, stop_at, reset,
                                                                                    cleaned):
    """A stop seen before the first command or right after any one of them (the last ``rev-parse HEAD``
    too) leaves no marker and frees G; the next call syncs from the start."""
    slot = provisioned
    fork = slot.work("rev-parse", "HEAD")
    commit_file(slot, "early.txt")
    (slot.path / "junk.txt").write_text("debris\n", encoding="utf-8")
    asked = []

    def should_stop():
        asked.append(True)
        return len(asked) >= stop_at

    result = service.ensure_initial_group_source_sync(slot.project_id, MODULE, slot.group_id, should_stop=should_stop)

    assert result == {"performed": False, "reason": "cancelled", "sha": None}
    assert len(asked) == stop_at
    assert (slot.path / "early.txt").exists() is not reset
    assert (slot.path / "junk.txt").exists() is not cleaned
    assert not slot.ledger()["initial_source_sync_at"]
    assert_group_lock_is_free(slot)
    assert sync(slot) == {"performed": True, "reason": "ok", "sha": fork}
    assert_slot_is_whole(slot, fork)


@pytest.mark.parametrize("stop, expected", [
    pytest.param(True, "cancelled", id="stopped-while-it-ran"),
    pytest.param(False, "reset_failed", id="not-stopped"),
])
def test_initial_sync_whose_reset_fails_ends_cancelled_only_when_a_stop_came_meanwhile(provisioned, stop, expected):
    """A stop that came while the reset ran wins over the reset's failure; without one the failure stays."""
    slot = provisioned
    fork = slot.work("rev-parse", "HEAD")
    index_lock = Path(slot.work("rev-parse", "--absolute-git-dir")) / "index.lock"
    asked = []

    def should_stop():
        asked.append(True)
        if len(asked) == 2:  # after the base commit lookup: a held index makes the reset fail
            index_lock.write_text("", encoding="utf-8")
            return False
        return stop and len(asked) > 2

    result = service.ensure_initial_group_source_sync(slot.project_id, MODULE, slot.group_id, should_stop=should_stop)

    assert result == {"performed": False, "reason": expected, "sha": None}
    assert not slot.ledger()["initial_source_sync_at"]
    index_lock.unlink()
    assert sync(slot) == {"performed": True, "reason": "ok", "sha": fork}


def test_request_stopped_once_the_base_checkout_is_made_joins_no_provision_job(integrated):
    """The base checkout stays; the stopped request makes no slot and records no failure."""
    slot = integrated
    asked = []

    def should_stop():
        asked.append(True)
        return True

    assert service.ensure_worktree(slot.project_id, MODULE, slot.group_id, should_stop=should_stop) == "cancelled"
    assert len(asked) == 1 and (slot.base_root / ".git").is_dir()
    assert not slot.path.exists() and service.take_worktree_failure_reason() is None
    assert not (slot.ledger() or {}).get("worktree_registered")
    assert ensure(slot) == "ok"
    assert_slot_is_whole(slot, git.run(["rev-parse", "main"], slot.remote.bare))


def test_request_stopped_before_the_provision_job_leaves_the_slot_to_the_next_request(provisioned):
    """With the base checkout in place the check comes right before the job is started or joined."""
    slot = provisioned
    head = slot.work("rev-parse", "HEAD")
    directory_deleted_pruned_and_unregistered(slot)

    assert service.ensure_worktree(slot.project_id, MODULE, slot.group_id, should_stop=lambda: True) == "cancelled"
    assert not slot.path.exists() and service.take_worktree_failure_reason() is None
    assert ensure(slot) == "ok"
    assert_slot_is_whole(slot, head)


@pytest.mark.parametrize("project_id, module, group_id, expected", [
    ("proj1", "none", "proj1.none.0007", "fg/flow/none/0007"),
    ("Proj A", "Core/UI", "ProjA.Core.0012", "fg/flow/core-ui/0012"),
    ("a", "b--c", "a.b.0003", "fg/flow/b-c/0003"),
    ("-x", "m", "x.m.0001", "fg/flow/m/0001"),
    ("flowgate", "My Mod", "flowgate.My Mod.0115", "fg/flow/my-mod/0115"),
])
def test_work_branch_name_is_made_of_module_and_group_number(project_id, module, group_id, expected):
    assert service.worktree_branch_name(project_id, module, group_id) == expected


@pytest.mark.parametrize("project_id, module, group_id, expected", [
    ("proj1", "none", "proj1.none.0007", "proj1_none_0007"),
    ("Proj A", "Core/UI", "ProjA.Core.0012", "proj-a_core-ui_0012"),
    ("a", "b--c", "a.b.0003", "a_b-c_0003"),
    ("-x", "m", "x.m.0001", "x_m_0001"),
    ("flowgate", "default", "flowgate.default.0115", "flowgate_default_0115"),
])
def test_legacy_branch_name_is_made_of_project_module_and_group_number(project_id, module, group_id, expected):
    assert service.legacy_worktree_branch_name(project_id, module, group_id) == expected


@pytest.mark.parametrize("raw", ["", "---", "a..b"])
def test_text_that_cannot_make_a_branch_name_is_refused(raw):
    with pytest.raises(GitServiceError) as refused:
        service.sanitize_branch(raw)
    assert (refused.value.status, refused.value.code) == (422, "invalid_branch_name")


def test_registered_worktrees_are_read_whole_whatever_their_branches_are_called(provisioned, tmp_path):
    slot = provisioned
    head = slot.base("rev-parse", "main")
    names = ["fix/refresh-token", "test/basic", "test/bearer", "zebra"]
    for name in names:
        slot.base("worktree", "add", "-q", "-b", name, str(tmp_path / name), "main")
    slot.base("worktree", "add", "-q", "--detach", str(tmp_path / "loose"), "main")
    shutil.rmtree(tmp_path / "zebra")

    proc, entries = registry.read_worktrees(slot.base_root)

    assert proc.returncode == 0
    found = {Path(entry.path).resolve(): (entry.head, entry.branch, entry.prunable) for entry in entries}
    assert found == {
        slot.base_root.resolve(): (head, "refs/heads/main", False),
        slot.path.resolve(): (head, f"refs/heads/{slot.branch}", False),
        **{(tmp_path / name).resolve(): (head, f"refs/heads/{name}", name == "zebra") for name in names},
        (tmp_path / "loose").resolve(): (head, None, False),
    }


def test_worktrees_after_a_branch_named_like_a_secret_keep_their_own_folder_and_branch(provisioned, tmp_path):
    slot = provisioned
    head = slot.base("rev-parse", "main")
    folders = {
        "a": "fix/token=abc", "b-refresh-token": "next/basic", "c": "password=abc", "d": "fix/refresh-token",
        "e": "same/name", "f": "x-api-token=abc", "g": "zebra", "h": "last",
    }
    masked = {"a", "c", "f"}
    for folder, name in folders.items():
        slot.base("worktree", "add", "-q", "-b", name, str(tmp_path / folder), "main")
    slot.base("worktree", "add", "-q", "--detach", str(tmp_path / "loose"), "main")
    slot.base("tag", "same/name", "main")
    shutil.rmtree(tmp_path / "g")

    proc, entries = registry.read_worktrees(slot.base_root)

    assert proc.returncode == 0
    found = {Path(entry.path).resolve(): entry for entry in entries}
    assert len(entries) == len(found) == len(folders) + 3
    assert {path: (entry.head, entry.prunable) for path, entry in found.items()} == {
        **{path: (head, False) for path in (slot.base_root.resolve(), slot.path.resolve())},
        **{(tmp_path / folder).resolve(): (head, folder == "g") for folder in [*folders, "loose"]},
    }
    assert {path: entry.branch for path, entry in found.items() if "***" not in (entry.branch or "")} == {
        slot.base_root.resolve(): "refs/heads/main",
        slot.path.resolve(): f"refs/heads/{slot.branch}",
        **{(tmp_path / folder).resolve(): f"refs/heads/{name}"
           for folder, name in folders.items() if folder not in masked},
        (tmp_path / "loose").resolve(): None,
    }


def test_worktrees_of_a_folder_that_is_no_repository_are_a_failure_without_entries(tmp_path):
    proc, entries = registry.read_worktrees(tmp_path)

    assert proc.returncode != 0 and entries == []
