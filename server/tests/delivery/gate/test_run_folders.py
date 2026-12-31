"""flowgate.delivery.gate.run_folders: where a Flow's run folders are, how they go, what a stopped server left."""
import os

import pytest

from flowgate.account.settings.repository import system_settings
from flowgate.delivery.gate import run_folders
from testkit import seed
from testkit.fakes.temp_folders import no_default_temp  # noqa: F401 -- fixture
from testkit.seed import delivery_gate

CARD_RUN = "trun_20260101_000001"


def ids(flow):
    return flow["project_id"], flow["group_id"]


def filled(folder):
    folder.mkdir(parents=True)
    (folder / "left.txt").write_text("left", encoding="utf-8")
    return folder


def test_folders_of_a_flow_with_a_branch_are_in_the_work_folder_of_that_branch(worktree_flow):
    work = delivery_gate.work_folder(worktree_flow)

    assert run_folders.branch_work(*ids(worktree_flow)) == run_folders.flow_work(*ids(worktree_flow)) == work
    assert run_folders.test_card_dir(*ids(worktree_flow), CARD_RUN) == work / "test" / "card" / CARD_RUN
    assert run_folders.make(*ids(worktree_flow), "chat", "ccr_1") == work / "runtime" / "chat-ccr_1"


def test_a_flow_without_a_branch_uses_its_module_and_number(project, storage_root):
    flow = seed.flows.create_flow(project, module="none")
    number = flow["group_id"].rsplit(".", 1)[-1]

    assert run_folders.branch_work(*ids(flow)) is None
    assert run_folders.flow_work(*ids(flow)) == (
        storage_root / "src" / project["project_name"] / "flows" / "none" / number / "work")


def test_a_project_that_does_not_exist_has_no_work_folder(store):
    with pytest.raises(run_folders.NoWorkFolder):
        run_folders.make("no-such-project", "no-such-project.none.0001", "chat", "ccr_1")


def test_a_made_folder_is_empty_and_goes_with_everything_in_it(flow, storage_root):
    left = filled(run_folders.tmp_root(*ids(flow)) / "tr2-a1")

    made = run_folders.make(*ids(flow), "tr2", "a1")
    assert made == left and list(made.iterdir()) == []

    (made / "deep").mkdir()
    (made / "deep" / "file.txt").write_text("x", encoding="utf-8")
    assert run_folders.remove(made) is True and not made.exists() and made.parent.is_dir()
    assert run_folders.remove(made) is True


@pytest.mark.parametrize("kind, run_id", [("other", "a1"), ("chat", "../a1"), ("chat", "")])
def test_a_name_outside_the_made_form_is_refused(tmp_path, kind, run_id):
    with pytest.raises(ValueError):
        run_folders.make_in(tmp_path, kind, run_id)

    assert list(tmp_path.iterdir()) == []


def test_a_folder_that_cannot_be_removed_is_answered_not_raised(tmp_path):
    if not hasattr(os, "symlink") or os.name == "nt":
        pytest.skip("symbolic links are not available on this host")
    target = filled(tmp_path / "elsewhere")
    link = tmp_path / "chat-a1"
    link.symlink_to(target, target_is_directory=True)

    assert run_folders.remove(link) is False
    assert (target / "left.txt").is_file()


def test_a_temporary_folder_goes_with_its_block_also_when_it_fails(flow, storage_root):
    with pytest.raises(KeyError):
        with run_folders.temporary(*ids(flow), "merge") as folder:
            (folder / "ours").write_text("x", encoding="utf-8")
            assert folder.parent == run_folders.tmp_root(*ids(flow)) and folder.name.startswith("merge-")
            raise KeyError("stop")

    assert not folder.exists() and folder.parent.is_dir()


def test_a_spool_makes_its_folder_only_when_it_outgrows_the_memory(flow, storage_root, no_default_temp):
    root = run_folders.tmp_root(*ids(flow))
    small, large = (run_folders.Spool(root, "zip", 4) for _ in range(2))

    small.write(b"1234")
    assert not root.exists()
    large.write(b"12345")
    assert [folder.name[:4] for folder in root.iterdir()] == ["zip-"]
    large.seek(0)
    assert large.read() == b"12345"

    for spool in (small, large, large):
        spool.close()
    assert list(root.iterdir()) == []


def test_a_spool_used_as_a_block_removes_its_folder(flow, storage_root):
    root = run_folders.tmp_root(*ids(flow))

    with run_folders.Spool(root, "upload", 1) as spool:
        spool.write(b"12")
        assert len(list(root.iterdir())) == 1

    assert spool.closed and list(root.iterdir()) == []


def test_only_folders_of_the_made_form_are_listed_and_removed(worktree_flow):
    work = delivery_gate.work_folder(worktree_flow)
    left = [filled(work / "test" / "card" / CARD_RUN),
            *(filled(work / "runtime" / name) for name in ("card-cmdrun_1", "changes-0c", "chat-ccr_1", "commit-0a", "merge-0d",
                                                       "stopped-0e", "tr2-0b", "upload-0f", "voice-1a", "zip-1b"))]
    kept = [filled(work / "test" / name / CARD_RUN) for name in ("flow", "line", "req", "run", "state")]
    kept += [filled(work / "test" / "card" / "notes"), filled(work / "runtime" / "notes"),
             filled(work / "runtime" / "other-1"), filled(work / CARD_RUN)]
    a_file = work / "runtime" / "chat-file"
    a_file.write_text("x", encoding="utf-8")

    listed = run_folders.left_folders([ids(worktree_flow)])
    later = run_folders.make(*ids(worktree_flow), "chat", "ccr_2")

    assert sorted(listed) == sorted(left)
    assert run_folders.remove_left(listed) == len(left)
    assert not any(folder.exists() for folder in left)
    assert all((folder / "left.txt").is_file() for folder in kept) and a_file.is_file() and later.is_dir()


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="POSIX directory permissions, which root ignores")
@pytest.mark.parametrize("mode", [0o000, 0o200], ids=oct)
def test_folders_a_failed_flow_cleanup_left_without_access_are_listed_and_removed(worktree_flow, caplog, mode):
    work = delivery_gate.work_folder(worktree_flow)
    left = [filled(work / "test" / "card" / CARD_RUN), filled(work / "runtime" / "chat-ccr_1")]
    above = work.parent.stat().st_mode
    for folder in (*left, work / "test" / "card", work / "test", work / "runtime", work):
        folder.chmod(mode)

    listed = run_folders.left_folders([ids(worktree_flow)])

    assert listed == left and "could not be listed" not in caplog.text
    assert run_folders.remove_left(listed) == 2 and not any(folder.exists() for folder in left)
    assert work.parent.stat().st_mode == above


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="POSIX directory permissions, which root ignores")
def test_a_locked_work_folder_without_run_folders_lists_nothing(worktree_flow, caplog):
    work = delivery_gate.work_folder(worktree_flow)
    work.mkdir(parents=True, exist_ok=True)
    work.chmod(0o200)

    assert run_folders.left_folders([ids(worktree_flow)]) == [] and "could not be listed" not in caplog.text


def test_run_folders_in_the_earlier_tmp_folder_are_still_removed_and_only_an_empty_tmp_goes(worktree_flow):
    work = delivery_gate.work_folder(worktree_flow)
    left = filled(work / "tmp" / "chat-ccr_1")

    listed = run_folders.left_folders([ids(worktree_flow)])
    assert listed == [left] and run_folders.remove_left(listed) == 1
    assert not (work / "tmp").exists()

    (work / "tmp").mkdir()
    assert run_folders.left_folders([ids(worktree_flow)]) == [] and not (work / "tmp").exists()
    notes = filled(work / "tmp" / "notes")
    assert run_folders.left_folders([ids(worktree_flow)]) == [] and notes.is_dir()


def test_flows_that_share_a_work_folder_list_it_once(project, tmp_path):
    system_settings.set_value("flow_work_dir", str(tmp_path / "shared"))
    flows = [seed.flows.create_flow(project) for _ in range(2)]
    left = [run_folders.make(*ids(flow), "chat", f"ccr_{number}") for number, flow in enumerate(flows)]

    assert run_folders.left_folders([ids(flow) for flow in flows]) == left


def test_a_project_that_cannot_be_read_does_not_hide_the_others(flow, storage_root):
    left = run_folders.make(*ids(flow), "card", "cmdrun_1")

    assert run_folders.left_folders([("no-such-project", "no-such-project.none.0001"), ids(flow)]) == [left]
