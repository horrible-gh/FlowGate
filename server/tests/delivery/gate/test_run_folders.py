"""flowgate.delivery.gate.run_folders: where a Flow's run folders are, how they go, what a stopped server left."""
import os

import pytest

from flowgate.account.settings.repository import system_settings
from flowgate.delivery.gate import run_folders
from testkit import seed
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
    assert run_folders.make(*ids(worktree_flow), "chat", "ccr_1") == work / "tmp" / "chat-ccr_1"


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


def test_only_folders_of_the_made_form_are_listed_and_removed(worktree_flow):
    work = delivery_gate.work_folder(worktree_flow)
    left = [filled(work / "test" / "card" / CARD_RUN),
            *(filled(work / "tmp" / name) for name in ("card-cmdrun_1", "chat-ccr_1", "commit-0a", "tr2-0b"))]
    kept = [filled(work / "test" / name / CARD_RUN) for name in ("flow", "line", "req", "run", "state")]
    kept += [filled(work / "test" / "card" / "notes"), filled(work / "tmp" / "notes"),
             filled(work / "tmp" / "other-1"), filled(work / CARD_RUN)]
    a_file = work / "tmp" / "chat-file"
    a_file.write_text("x", encoding="utf-8")

    listed = run_folders.left_folders([ids(worktree_flow)])
    later = run_folders.make(*ids(worktree_flow), "chat", "ccr_2")

    assert sorted(listed) == sorted(left)
    assert run_folders.remove_left(listed) == len(left)
    assert not any(folder.exists() for folder in left)
    assert all((folder / "left.txt").is_file() for folder in kept) and a_file.is_file() and later.is_dir()


def test_flows_that_share_a_work_folder_list_it_once(project, tmp_path):
    system_settings.set_value("flow_work_dir", str(tmp_path / "shared"))
    flows = [seed.flows.create_flow(project) for _ in range(2)]
    left = [run_folders.make(*ids(flow), "chat", f"ccr_{number}") for number, flow in enumerate(flows)]

    assert run_folders.left_folders([ids(flow) for flow in flows]) == left


def test_a_project_that_cannot_be_read_does_not_hide_the_others(flow, storage_root):
    left = run_folders.make(*ids(flow), "card", "cmdrun_1")

    assert run_folders.left_folders([("no-such-project", "no-such-project.none.0001"), ids(flow)]) == [left]
