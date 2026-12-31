"""The merge steps of a Flow keep their input files and private index in the Flow's work folder."""
import pytest

from flowgate.delivery.gate import run_folders
from flowgate.delivery.gate.merge import conflict
from flowgate.delivery.gate.merge.conflict_tr_session import separate_eol_conflicts
from flowgate.delivery.gate.merge.finalize import recovery
from flowgate.delivery.report.commit import commit
from flowgate.flow.graph.run.execution import workspace
from flowgate.infra.storage import temp_root
from testkit import git
from testkit.fakes.temp_folders import made_run_folders, no_default_temp  # noqa: F401 -- fixtures


def assert_used_and_gone(made, flow, *kinds):
    root = run_folders.tmp_root(flow["project_id"], flow["group_id"])
    assert [(folder.parent, folder.name.split("-")[0]) for folder in made] == [(root, kind) for kind in kinds]
    assert list(root.iterdir()) == []


@pytest.fixture
def conflicted(worktree_flow):
    """The Flow's worktree in a merge whose one conflict is only a line-ending difference."""
    root, name = worktree_flow["path"], "notes.txt"

    def commit_text(text, message):
        (root / name).write_bytes(text)
        git.run(["add", "-A"], root)
        git.run(["commit", "-m", message], root)

    git.run(["config", "core.autocrlf", "false"], root)
    commit_text(b"one\ntwo\n", "base")
    base = git.run(["rev-parse", "HEAD"], root)
    git.run(["checkout", "-b", "theirs"], root)
    commit_text(b"one\r\ntwo\r\n", "theirs")
    git.run(["checkout", worktree_flow["branch"]], root)
    commit_text(b"one\ntwo\nthree\n", "ours")
    assert git.run(["merge-base", "HEAD", "theirs"], root) == base
    with pytest.raises(AssertionError):
        git.run(["merge", "theirs"], root)
    return root, name


def test_a_line_ending_conflict_of_a_flow_is_merged_in_its_work_folder(worktree_flow, conflicted, no_default_temp,
                                                                       made_run_folders):
    root, name = conflicted

    outcome = separate_eol_conflicts(root, [name], {"merge_id": 1, "group_id": worktree_flow["group_id"]})

    assert outcome == {"eol_only": [name], "renormalized": []}
    assert (root / name).read_bytes() == b"one\ntwo\nthree\n"
    assert_used_and_gone(made_run_folders, worktree_flow, "merge")


def test_the_conflict_window_of_a_time_machine_conflict_uses_the_work_folder(worktree_flow, conflicted, no_default_temp,
                                                                             made_run_folders):
    root, name = conflicted
    session = {"merge_id": 1, "group_id": worktree_flow["group_id"], "context": '{"graph_time_machine": {}}'}

    text = conflict._conflict_text(root, name, session)

    assert "<<<<<<< current" in text and ">>>>>>> before" in text
    assert_used_and_gone(made_run_folders, worktree_flow, "merge")


def test_a_merge_of_no_flow_keeps_its_files_in_the_temp_folders_of_the_storage(worktree_flow, conflicted, storage_root,
                                                                              no_default_temp, made_run_folders):
    root, name = conflicted

    outcome = separate_eol_conflicts(root, [name], {"merge_id": 1, "group_id": None})

    owner = temp_root.run_root()
    assert outcome["eol_only"] == [name] and made_run_folders == []
    assert owner.parent == storage_root / "runtime" / "server" and list(owner.iterdir()) == []


def test_the_working_tree_saved_before_an_abort_uses_the_work_folder(worktree_flow, no_default_temp, made_run_folders):
    root = worktree_flow["path"]
    (root / "README.md").write_text("edited\n", encoding="utf-8")

    tree = recovery.pending_tree({"merge_id": 1, "group_id": worktree_flow["group_id"]}, root)

    assert git.run(["show", f"{tree}:README.md"], root) == "edited"
    assert git.run(["diff", "--cached", "--name-only"], root) == ""
    assert_used_and_gone(made_run_folders, worktree_flow, "merge")


def test_a_stopped_attempt_is_saved_and_brought_back_through_the_work_folder(worktree_flow, no_default_temp,
                                                                             made_run_folders):
    root = worktree_flow["path"]
    row = {"attempt_id": "attempt-one", "group_id": worktree_flow["group_id"]}
    head = git.run(["rev-parse", "HEAD"], root)
    (root / "new.txt").write_text("stopped\n", encoding="utf-8")

    ref = workspace._snapshot_stopped(row, root, root, [head])
    (root / "new.txt").unlink()
    skipped = commit._apply_stopped_attempt(row, root)

    assert git.run(["show", f"{ref}:new.txt"], root) == "stopped"
    assert skipped is None and (root / "new.txt").read_text(encoding="utf-8") == "stopped\n"
    assert_used_and_gone(made_run_folders, worktree_flow, "stopped", "stopped")
