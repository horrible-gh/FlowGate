import os
import shutil
from pathlib import Path

import pytest

import config as server_settings  # noqa: F401  (importing it exports FLOWGATE_* values: load it before the env guard looks)
import flowgate  # noqa: F401
from flowgate.infra import db  # noqa: F401  (loaded first: the git modules import each other in a cycle)
from flowgate.delivery.gate.merge import review  # noqa: F401
from flowgate.delivery.gate.merge import cleanup as merge_cleanup
from flowgate.delivery.gate.repository import git_integration
from flowgate.delivery.gate.jobs import runner as job_runner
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


# -- the Flow's work folder (self-check copies) goes with the slot -------------------------------------------

def work_of(slot) -> Path:
    from flowgate.infra.storage.paths import flow_work_dir
    return flow_work_dir(slot.project["project_name"], slot.branch)


def fill_work(slot) -> Path:
    """The Flow's work folder as self-check leaves it: worktree copies and a run folder."""
    work = work_of(slot)
    (work / "test" / "flow").mkdir(parents=True)
    (work / "test" / "flow" / "copy.txt").write_text("x\n", encoding="utf-8")
    (work / "test" / "run" / "r1").mkdir(parents=True)
    return work


def set_work_dir(value: str) -> None:
    from flowgate.account.settings.repository import system_settings
    system_settings.set_value("flow_work_dir", value)


def test_disposed_slot_takes_the_flows_work_folder_with_it(provisioned):
    slot = provisioned
    work = fill_work(slot)
    seed_git.dispose(slot)
    assert dispose_cleanup(slot) == {"ok": True, "cleaned": True}
    seed_git.assert_slot_gone(slot)
    assert not work.exists()


def test_finished_slot_swept_inline_takes_the_flows_work_folder_with_it(provisioned):
    slot = provisioned
    work = fill_work(slot)
    seed_git.finish_slot(slot, "merged-and-contained")
    swept = merge_cleanup.cleanup_terminal_slots(slot.project_id)
    assert swept["result"] == {"cleaned": [slot.group_id], "failed": []}
    seed_git.assert_slot_gone(slot)
    assert not work.exists()


CLEAN_PATHS = [
    pytest.param("disposed-job", id="disposed-job"),
    pytest.param("finished-inline", id="finished-inline"),
]


def end_the_flow(slot, how: str) -> None:
    """Dispose the Flow and clean it through its job, or finish it and let the inline sweep clean it."""
    if how == "disposed-job":
        seed_git.dispose(slot)
        assert dispose_cleanup(slot) == {"ok": True, "cleaned": True}
    else:
        seed_git.finish_slot(slot, "merged-and-contained")
        swept = merge_cleanup.cleanup_terminal_slots(slot.project_id)
        assert swept["result"] == {"cleaned": [slot.group_id], "failed": []}
    seed_git.assert_slot_gone(slot)


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory permissions")
@pytest.mark.parametrize("how", CLEAN_PATHS)
def test_a_work_folder_with_read_only_directories_goes_with_the_slot(provisioned, how):
    slot = provisioned
    work = fill_work(slot)
    module = work / "test" / "run" / "r1" / "home" / "go" / "pkg" / "mod" / "text@v1"
    (module / "cases").mkdir(parents=True)
    (module / "cases" / "cases.go").write_text("x\n", encoding="utf-8")
    for folder in (module / "cases", module):
        folder.chmod(0o555)
    end_the_flow(slot, how)
    assert not work.exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory permissions")
@pytest.mark.parametrize("how", CLEAN_PATHS)
@pytest.mark.parametrize("locked", [
    pytest.param(("test/run/r1/home",), id="one-directory-inside"),
    pytest.param(("test/run/r1/home", "test/run/r1", "test/run", "test", "."), id="up-to-the-work-folder"),
])
def test_a_work_folder_with_directories_without_owner_access_goes_with_the_slot(provisioned, how, locked):
    slot = provisioned
    work = fill_work(slot)
    (work / "test" / "run" / "r1" / "home" / "go").mkdir(parents=True)
    for name in locked:
        (work / name).chmod(0o200)
    end_the_flow(slot, how)
    assert not work.exists()


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="POSIX directory permissions, which root ignores")
def test_a_tree_that_cannot_be_deleted_keeps_its_owner_access_and_what_it_links_to(tmp_path):
    from flowgate.infra.git.worktree import service
    outside = tmp_path / "outside.txt"
    outside.write_text("x", encoding="utf-8")
    outside.chmod(0o644)
    tree = tmp_path / "holder" / "tree"
    (tree / "sub").mkdir(parents=True)
    (tree / "sub" / "link").symlink_to(outside)
    (tree / "sub").chmod(0o555)
    tree.parent.chmod(0o555)
    try:
        assert service._force_rmtree(tree) is False
        assert tree.stat().st_mode & 0o700 == 0o700
    finally:
        tree.parent.chmod(0o755)
    assert service._force_rmtree(tree) is True
    assert outside.stat().st_mode & 0o777 == 0o644


def flow_ids(slot) -> tuple:
    """The project name, module and number the flow_work_dir variables are filled from."""
    from flowgate.infra.storage.paths import flow_of_branch
    return (slot.project["project_name"], *flow_of_branch(slot.branch))


def work_of_flow(value: str, project_name: str, module: str, number: str) -> Path:
    from flowgate.infra.storage.paths import expand_flow_work_dir
    return expand_flow_work_dir(value, project_name, module, number)


PER_FLOW = "/${FLOWGATE_FLOWS_BASE}/${FLOWGATE_GROUP}/${FLOWGATE_FLOW_NUMBER}"


@pytest.mark.parametrize("how", CLEAN_PATHS)
def test_a_moved_work_folder_is_deleted_where_the_setting_puts_it_and_other_flows_keep_theirs(
        provisioned, tmp_path, how):
    slot = provisioned
    value = str(tmp_path / "moved") + PER_FLOW + "/work"
    set_work_dir(value)
    work = fill_work(slot)
    assert tmp_path / "moved" in work.parents
    default = slot.path.parent / "work"
    (default / "test").mkdir(parents=True)
    project_name, module, number = flow_ids(slot)
    others = [work_of_flow(value, *ids) for ids in ((project_name + "x", module, number),
                                                    (project_name, module + "x", number),
                                                    (project_name, module, number + "1"))]
    for other in others:
        (other / "test" / "run").mkdir(parents=True)
    end_the_flow(slot, how)
    assert not work.exists()
    assert (default / "test").is_dir()
    assert all((other / "test" / "run").is_dir() for other in others)


@pytest.mark.parametrize("how", CLEAN_PATHS)
@pytest.mark.parametrize("value, other_flow", [
    pytest.param("/shared/work", lambda p, m, n: (p, m, n + "1"), id="no-flow-variable"),
    pytest.param("/shared/${FLOWGATE_FLOW_NUMBER}/work", lambda p, m, n: (p, m + "x", n),
                 id="number-only-another-module"),
    pytest.param("/shared/${FLOWGATE_GROUP}/${FLOWGATE_FLOW_NUMBER}/work", lambda p, m, n: (p + "x", m, n),
                 id="module-and-number-another-project"),
])
def test_a_work_folder_other_flows_also_get_is_left_for_them(provisioned, tmp_path, value, other_flow, how):
    from flowgate.infra.git.worktree import service
    slot = provisioned
    value = str(tmp_path) + value
    set_work_dir(value)
    ids = flow_ids(slot)
    work = fill_work(slot)
    assert work_of_flow(value, *other_flow(*ids)) == work  # another Flow runs its self-checks in the same folder
    assert service.flow_work_target(ids[0], slot.branch, slot.base_root) is None
    end_the_flow(slot, how)
    assert (work / "test" / "flow" / "copy.txt").is_file()
    assert (work / "test" / "run" / "r1").is_dir()


def alias_of_base_checkout(slot, tmp_path) -> Path:
    """A per-Flow work setting whose Flow-number folder is a symlink to the base checkout's parent and whose last
    name is the base checkout's: spelled outside every kept path, it lands on the base checkout itself."""
    project_name, module, number = flow_ids(slot)
    value = str(tmp_path / "alias") + PER_FLOW + "/" + slot.base_root.name
    set_work_dir(value)
    work = work_of_flow(value, project_name, module, number)
    work.parent.parent.mkdir(parents=True)
    return work


def base_checkout_files(slot) -> list:
    return sorted(entry.name for entry in slot.base_root.iterdir())


@pytest.mark.parametrize("how", CLEAN_PATHS)
def test_a_work_setting_that_reaches_the_base_checkout_through_a_symlink_is_left_alone(provisioned, tmp_path, how):
    from flowgate.infra.git.worktree import service
    slot = provisioned
    work = alias_of_base_checkout(slot, tmp_path)
    os.symlink(slot.base_root.parent, work.parent, target_is_directory=True)
    assert work.resolve() == slot.base_root.resolve()
    files = base_checkout_files(slot)
    assert service.flow_work_target(slot.project["project_name"], slot.branch, slot.base_root) is None
    end_the_flow(slot, how)
    assert base_checkout_files(slot) == files
    assert (slot.base_root / ".git").exists()


def test_a_recorded_work_folder_that_became_a_symlink_to_the_base_checkout_is_left_alone(
        provisioned, tmp_path, group_lock):
    slot = provisioned
    work = alias_of_base_checkout(slot, tmp_path)
    fill_work(slot)
    seed_git.dispose(slot)
    group_lock.hold(slot)
    result = dispose_cleanup(slot)
    assert result["reason"] == "queued"
    assert cleanup._payload(job_store.get_job(result["job_id"]))["work_path"] == str(work)
    files = base_checkout_files(slot)
    shutil.rmtree(work.parent)
    os.symlink(slot.base_root.parent, work.parent, target_is_directory=True)
    group_lock.release()
    assert dispose_cleanup(slot) == {"ok": True, "cleaned": True}
    seed_git.assert_slot_gone(slot)
    assert base_checkout_files(slot) == files
    assert (slot.base_root / ".git").exists()


def test_a_work_folder_back_after_the_slot_was_unregistered_sends_the_recovery_back_to_emptying(provisioned):
    """Stopped in files_emptied after the worktree registration went but before the phase was written, and the
    work folder made again meanwhile: recovery must empty it first, not move on to unregistered."""
    slot = provisioned
    seed_git.dispose(slot)
    job = cleanup.register_for_dispose(slot.project_id, slot.group_id)
    assert (job.get("phase") or "start") == "start"
    slot.base("worktree", "remove", "--force", str(slot.path))
    work = fill_work(slot)
    cleanup.install()
    decided = job_runner.decide(dict(job, phase="files_emptied"))
    assert (decided.verdict, decided.resume_phase) == (job_runner.NOT_APPLIED, "start")
    assert job_runner.decide(dict(job, phase="start")).verdict == job_runner.NOT_APPLIED
    assert dispose_cleanup(slot) == {"ok": True, "cleaned": True}
    seed_git.assert_slot_gone(slot)
    assert not work.exists()


@pytest.mark.parametrize("value", [
    "${FLOWGATE_STORAGE_ROOT}",
    "${FLOWGATE_STORAGE_ROOT}/${FLOWGATE_FLOWS_BASE}",
    "relative/${FLOWGATE_FLOW_NUMBER}/work",
])
def test_a_work_setting_that_would_take_more_than_the_flow_is_left_alone(provisioned, value):
    from flowgate.infra.git.worktree import service
    slot = provisioned
    set_work_dir(value)
    assert service.flow_work_target(slot.project["project_name"], slot.branch, slot.base_root) is None
    seed_git.dispose(slot)
    assert dispose_cleanup(slot) == {"ok": True, "cleaned": True}
    seed_git.assert_slot_gone(slot)
    assert (slot.base_root / ".git").exists()


def test_a_branch_that_is_not_a_flow_has_no_work_folder_to_delete(provisioned):
    from flowgate.infra.git.worktree import service
    assert service.flow_work_target(provisioned.project["project_name"], "main", provisioned.base_root) is None

