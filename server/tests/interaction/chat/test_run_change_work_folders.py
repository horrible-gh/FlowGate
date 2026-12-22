"""The change comparison of a chat run keeps its private index and merge files in the Flow's work folder."""
import pytest

from flowgate.ai.invoke import run_source_ledger
from flowgate.delivery.gate import run_folders
from flowgate.interaction.chat.runtime import run_changes as runtime_changes
from flowgate.interaction.chat.session import run_changes as session_changes
from testkit import git
from testkit.fakes.temp_folders import made_run_folders, no_default_temp  # noqa: F401 -- fixtures

RUN = "run-one"


@pytest.fixture
def ids(worktree_flow):
    return worktree_flow["project_id"], worktree_flow["group_id"]


@pytest.fixture
def ledger():
    yield run_source_ledger
    run_source_ledger.discard_run(RUN)


def assert_used_and_gone(made, ids, count):
    root = run_folders.tmp_root(*ids)
    assert [(folder.parent, folder.name.split("-")[0]) for folder in made] == [(root, "changes")] * count
    assert list(root.iterdir()) == []


def test_both_tree_snapshots_use_the_work_folder(worktree_flow, ids, no_default_temp, made_run_folders):
    root = worktree_flow["path"]
    (root / "new.txt").write_text("new\n", encoding="utf-8")

    trees = {module.capture_tree(root, *ids) for module in (runtime_changes, session_changes)}

    [tree] = trees
    assert git.run(["show", f"{tree}:new.txt"], root) == "new"
    assert_used_and_gone(made_run_folders, ids, 2)


def test_a_snapshot_without_a_work_folder_is_only_missing(worktree_flow):
    assert runtime_changes.capture_tree(worktree_flow["path"], "no-such-project", "no-such-project.none.0001") is None


def test_a_command_and_a_merge_with_a_persons_edit_use_the_work_folder(worktree_flow, ids, ledger, no_default_temp,
                                                                       made_run_folders):
    root = worktree_flow["path"]
    token = {"ai_run_id": RUN}
    readme = root / "README.md"
    ledger.open_run(RUN, root, *ids)

    window = ledger.begin_command(RUN)
    (root / "made.txt").write_text("made\n", encoding="utf-8")
    ledger.end_command(window)
    assert len(made_run_folders) == 2
    with ledger.recording(token, root, ["README.md"]):
        readme.write_bytes(b"hello\nrun\n")
    readme.write_bytes(b"person\nhello\nrun\n")
    with ledger.recording(token, root, ["README.md"]):
        readme.write_bytes(b"person\nhello\nrun\nagain\n")
    start, end = ledger.close_run(RUN)

    assert git.run(["show", f"{end}:README.md"], root) == "hello\nrun\nagain"
    assert git.run(["diff", "--name-status", start, end], root).split() == ["M", "README.md", "A", "made.txt"]
    assert_used_and_gone(made_run_folders, ids, 4)
