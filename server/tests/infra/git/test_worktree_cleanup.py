import pytest

import config as server_settings  # noqa: F401  (importing it exports FLOWGATE_* values: load it before the env guard looks)
import flowgate  # noqa: F401
from flowgate.infra import db  # noqa: F401  (loaded first: the git modules import each other in a cycle)
from flowgate.delivery.gate.merge import review  # noqa: F401
from flowgate.delivery.gate.merge import cleanup as merge_cleanup
from flowgate.delivery.gate.repository import git_integration
from flowgate.delivery.gate.jobs import store as job_store
from flowgate.infra.git.worktree import cleanup
from testkit.seed import infra_git as seed_git

QUEUED = {"ok": True, "cleaned": False, "reason": "queued"}


def dispose_cleanup(slot) -> dict:
    return merge_cleanup.cleanup_disposed_group(slot.project_id, slot.group_id)


def test_group_that_is_not_disposed_is_not_cleaned_up(provisioned):
    assert cleanup.clean_disposed(provisioned.project_id, provisioned.group_id) is None
    assert cleanup.owns_slot(provisioned.group_id) is False
    seed_git.assert_slot_untouched(provisioned)


def test_disposed_group_without_a_slot_has_nothing_to_clean(integrated):
    seed_git.dispose(integrated)
    assert dispose_cleanup(integrated) == {"ok": True, "cleaned": False, "reason": "no_slot"}
    assert cleanup.clean_disposed(integrated.project_id, integrated.group_id) is None


@pytest.mark.parametrize("leftover", [
    pytest.param(lambda slot: None, id="clean-slot"),
    pytest.param(seed_git.dirty_slot, id="uncommitted-and-unmerged-work"),
    pytest.param(seed_git.git_link_removed, id="git-link-removed"),
    pytest.param(seed_git.directory_deleted, id="directory-deleted-registration-left"),
    pytest.param(seed_git.directory_deleted_and_pruned, id="directory-deleted-and-pruned"),
])
def test_disposed_slot_is_torn_down_whatever_state_it_was_left_in(provisioned, leftover):
    slot = provisioned
    leftover(slot)
    seed_git.dispose(slot)
    assert dispose_cleanup(slot) == {"ok": True, "cleaned": True}
    seed_git.assert_slot_gone(slot)
    assert dispose_cleanup(slot) == {"ok": True, "cleaned": False, "reason": "no_slot"}


def test_locked_worktree_parks_the_cleanup_and_keeps_registration_branch_and_ledger(provisioned):
    slot = provisioned
    slot.base("worktree", "lock", "--reason", "in use", str(slot.path))
    seed_git.dispose(slot)
    result = dispose_cleanup(slot)
    assert {k: v for k, v in result.items() if k != "job_id"} == QUEUED
    job = job_store.get_job(result["job_id"])
    assert (job["status"], job["last_error_code"]) == ("retry_wait", "worktree_unregister_not_applied")
    seed_git.assert_slot_untouched(slot)


def test_cleanup_blocked_by_a_busy_group_lock_finishes_after_the_release(provisioned, group_lock):
    slot = provisioned
    seed_git.dispose(slot)
    group_lock.hold(slot)
    result = dispose_cleanup(slot)
    assert {k: v for k, v in result.items() if k != "job_id"} == QUEUED
    assert job_store.get_job(result["job_id"])["status"] == "blocked"
    assert cleanup.owns_slot(slot.group_id) is True
    seed_git.assert_slot_untouched(slot)
    group_lock.release()
    assert dispose_cleanup(slot) == {"ok": True, "cleaned": True}
    assert cleanup.owns_slot(slot.group_id) is False
    seed_git.assert_slot_gone(slot)


def test_branch_that_moved_while_the_cleanup_waited_is_kept_for_recovery(provisioned, group_lock):
    slot = provisioned
    seed_git.dispose(slot)
    group_lock.hold(slot)
    assert dispose_cleanup(slot)["reason"] == "queued"
    moved = seed_git.commit_file(slot, "late.txt")
    group_lock.release()
    result = dispose_cleanup(slot)
    assert (result["ok"], result["cleaned"], result["reason"]) == (False, False, "cleanup_branch_moved")
    assert job_store.get_job(result["job_id"])["status"] == "recovery_required"
    assert not slot.path.exists() and slot.path.resolve() not in slot.registered()
    assert slot.base("rev-parse", f"refs/heads/{slot.branch}") == moved
    assert slot.ledger()["worktree_registered"]


def test_disposed_group_in_a_conflict_gets_its_merge_aborted_before_the_slot_goes(provisioned):
    slot = provisioned
    merge_id = seed_git.conflict_in_base(slot)
    seed_git.dispose(slot)
    assert dispose_cleanup(slot) == {"ok": True, "cleaned": True}
    assert not (slot.base_root / ".git" / "MERGE_HEAD").exists()
    assert (slot.base_root / "shared.txt").read_text(encoding="utf-8") == "main\n"
    assert git_integration.get_session(merge_id)["status"] == "aborted"
    seed_git.assert_slot_gone(slot)


@pytest.mark.parametrize("kind, branch_deleted", [
    pytest.param("merged-and-contained", True, id="merged-and-contained-in-base"),
    pytest.param("merged-with-unique-commit", False, id="merged-with-a-commit-base-lacks"),
    pytest.param("pushed-without-remote-branch", False, id="pushed-but-no-remote-branch-known"),
    pytest.param("pushed-with-remote-branch", True, id="pushed-and-kept-on-the-remote"),
])
def test_finished_slot_is_removed_and_its_branch_only_when_the_content_is_kept_elsewhere(
        provisioned, kind, branch_deleted):
    slot = provisioned
    seed_git.finish_slot(slot, kind)
    swept = merge_cleanup.cleanup_terminal_slots(slot.project_id)
    assert swept["result"] == {"cleaned": [slot.group_id], "failed": []}
    seed_git.assert_slot_gone(slot, branch_deleted=branch_deleted)


def test_group_still_in_progress_is_left_alone_by_the_sweep(provisioned):
    swept = merge_cleanup.cleanup_terminal_slots(provisioned.project_id)
    assert swept["result"] == {"cleaned": [], "failed": []}
    seed_git.assert_slot_untouched(provisioned)


def test_sweep_skips_a_group_whose_lock_is_busy_and_cleans_it_next_time(provisioned, group_lock):
    slot = provisioned
    seed_git.finish_slot(slot, "merged-and-contained")
    group_lock.hold(slot)
    assert merge_cleanup.cleanup_terminal_slots(slot.project_id)["result"] == {"cleaned": [], "failed": []}
    seed_git.assert_slot_untouched(slot)
    group_lock.release()
    assert merge_cleanup.cleanup_terminal_slots(slot.project_id)["result"] == {"cleaned": [slot.group_id], "failed": []}
    seed_git.assert_slot_gone(slot)
