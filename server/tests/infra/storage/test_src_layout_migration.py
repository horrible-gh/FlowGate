"""The old ``src/<project>/<branch>`` folders move to the ``src_root`` layout (temp storage, real git)."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import flowgate  # noqa: F401
from flowgate.infra import db  # noqa: F401  (loaded first: the git modules import each other in a cycle)
from flowgate.infra.storage import paths
from flowgate.infra.storage import src_layout_migration as migration
from testkit.git import run as git

# the layout the user wrote down, keyed by the branch each folder holds
EXPECTED = {
    "branches/main": "main",
    "branches/feature/v0.2.0": "feature/v0.2.0",
    "flows/v02test/0168/flow": "fg/flow/v02test/0168",
    "flows/v02test/0168/line/02": "fg/line/v02test/0168/02",
}
WORKTREE_BRANCHES = ("feature/v0.2.0", "fg/flow/v02test/0168", "fg/line/v02test/0168/02")
MERGE_TREE = Path(migration.MERGE_TARGETS_DIR, "flowgate", "release-0123456789abcdef", "tree")
LEGACY_LINE = re.compile(r"(.+)_([0-9]{4,})_([0-9]{2})")
LEGACY_FLOW = re.compile(r"(.+)_([0-9]{4,})")


def _new_rule(project_name: str, branch: str = "main") -> Path:
    """Stand-in for the new ``src_root`` (the folder-rule card owns the real one)."""
    parts = branch.split("/")
    line, flow = LEGACY_LINE.fullmatch(branch), LEGACY_FLOW.fullmatch(branch)
    if parts[:2] == ["fg", "flow"] and len(parts) == 4:
        rel = ["flows", parts[2], parts[3], "flow"]
    elif parts[:2] == ["fg", "line"] and len(parts) == 5:
        rel = ["flows", parts[2], parts[3], "line", parts[4]]
    elif "/" not in branch and line:
        rel = ["flows", line.group(1), line.group(2), "line", line.group(3)]
    elif "/" not in branch and flow:
        rel = ["flows", flow.group(1), flow.group(2), "flow"]
    else:
        rel = ["branches", *parts]
    return paths.get_storage_root() / "src" / project_name / Path(*rel)


def _old_rule(project_name: str, branch: str = "main") -> Path:
    """The rule as it is before the folder-rule card: nothing to move."""
    return paths.get_storage_root() / "src" / project_name / branch


@pytest.fixture
def storage(storage_root):
    """The old layout: a base clone, three worktrees, an old merge folder, a detached worktree,
    an unregistered folder and a project without Git (a base folder and an old-style Flow folder)."""
    root = Path(storage_root)
    project = root / "src" / "FlowGate"
    base = project / "main"
    base.mkdir(parents=True)
    git(["init", "-b", "main", str(base)], root)
    (base / "README.md").write_text("hello\n", encoding="utf-8")
    git(["add", "-A"], base)
    git(["commit", "-m", "init"], base)
    for branch in (*WORKTREE_BRANCHES, "release"):
        git(["branch", branch], base)
    for branch in WORKTREE_BRANCHES:
        git(["worktree", "add", str(project / branch), branch], base)
    git(["worktree", "add", str(root / MERGE_TREE), "release"], base)
    git(["worktree", "add", "--detach", str(project / "detached"), "main"], base)
    (project / "stray").mkdir()
    (project / "stray" / "note.txt").write_text("x\n", encoding="utf-8")
    for folder in ("main", "flowgate_v02test_0149"):
        plain = root / "src" / "Plain" / folder
        plain.mkdir(parents=True)
        (plain / "app.py").write_text("print(1)\n", encoding="utf-8")
    return root


def _key(path: Path) -> str:
    return os.path.normcase(str(Path(path).resolve()))


def _listed(base: Path) -> dict:
    """``git worktree list`` of ``base`` as {resolved path: branch or None}."""
    out, current = {}, None
    for line in git(["worktree", "list", "--porcelain"], base).splitlines():
        if line.startswith("worktree "):
            current = _key(Path(line[len("worktree "):]))
            out[current] = None
        elif line.startswith("branch refs/heads/") and current:
            out[current] = line[len("branch refs/heads/"):]
    return out


def _tree(root: Path) -> list:
    """Every folder and file under ``root`` outside ``.git`` internals."""
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        rel = Path(dirpath).relative_to(root).as_posix()
        found += [f"{rel}/{d}/" for d in dirnames] + [f"{rel}/{f}" for f in filenames if f != ".git"]
    return sorted(found)


def _assert_new_layout(root: Path, merge_removed: bool = True) -> None:
    project = root / "src" / "FlowGate"
    listed = _listed(project / "branches" / "main")
    for rel, branch in EXPECTED.items():
        folder = project / rel
        assert (folder / ".git").exists(), rel
        assert listed.get(_key(folder)) == branch, (rel, listed)
        assert git(["rev-parse", "--abbrev-ref", "HEAD"], folder) == branch
    # the detached worktree and the unregistered folder stay, still usable
    assert _key(project / "detached") in listed
    git(["status", "--short"], project / "detached")
    assert (project / "stray" / "note.txt").is_file()
    for old in ("main", "feature", "fg"):
        assert not (project / old).exists(), old
    if merge_removed:       # the old merge folder is detached and its root removed
        assert "release" not in listed.values()
        assert not (root / migration.MERGE_TARGETS_DIR).exists()
    else:                   # kept, and repaired with the moved clone
        assert listed.get(_key(root / MERGE_TREE)) == "release"
        git(["status", "--short"], root / MERGE_TREE)
    # the project without Git: each folder right under src/<project> is a branch folder
    plain = root / "src" / "Plain"
    assert (plain / "branches" / "main" / "app.py").is_file()
    assert (plain / "flows" / "flowgate_v02test" / "0149" / "flow" / "app.py").is_file()
    assert sorted(p.name for p in plain.iterdir()) == ["branches", "flows"]


def test_old_layout_moves_to_the_new_layout_and_a_second_run_changes_nothing(storage):
    first = migration.migrate_storage_root(storage, remove_merge=True, rule=_new_rule)
    assert {r.project: r.status for r in first} == {"FlowGate": "moved", "Plain": "moved"}, \
        [(r.project, r.error) for r in first]
    _assert_new_layout(storage)
    before = _tree(storage)

    second = migration.migrate_storage_root(storage, remove_merge=True, rule=_new_rule)
    assert {r.project: r.status for r in second} == {"FlowGate": "unchanged", "Plain": "unchanged"}, \
        [(r.project, r.error) for r in second]
    assert _tree(storage) == before
    _assert_new_layout(storage)


def test_a_run_stopped_after_the_base_clone_moved_finishes_the_rest(storage):
    project = storage / "src" / "FlowGate"
    (project / "branches").mkdir()
    os.rename(project / "main", project / "branches" / "main")        # stopped right after step 2

    results = migration.migrate_storage_root(storage, remove_merge=True, rule=_new_rule)
    assert {r.project: r.status for r in results} == {"FlowGate": "moved", "Plain": "moved"}, \
        [(r.project, r.error) for r in results]
    _assert_new_layout(storage)


def test_merge_folders_stay_while_the_merge_rule_still_uses_them(storage):
    results = migration.migrate_storage_root(storage, remove_merge=False, rule=_new_rule)
    assert {r.project: r.status for r in results} == {"FlowGate": "moved", "Plain": "moved"}
    _assert_new_layout(storage, merge_removed=False)


def test_a_project_that_stops_keeps_the_old_merge_folders(storage):
    project = storage / "src" / "FlowGate"
    taken = project / "branches" / "feature" / "v0.2.0"                # the new place is taken
    taken.mkdir(parents=True)
    (taken / "keep.txt").write_text("x\n", encoding="utf-8")

    results = {r.project: r for r in migration.migrate_storage_root(storage, remove_merge=True, rule=_new_rule)}
    assert results["FlowGate"].status == "failed" and "both" in results["FlowGate"].error
    assert results["Plain"].status == "moved"
    assert (project / "main" / ".git").is_dir() and not (project / "branches" / "main").exists()
    assert _listed(project / "main").get(_key(storage / MERGE_TREE)) == "release"
    git(["status", "--short"], storage / MERGE_TREE)
    assert (taken / "keep.txt").is_file()


def test_unchanged_rule_moves_nothing(storage):
    before = _tree(storage)
    results = migration.migrate_storage_root(storage, remove_merge=False, rule=_old_rule)
    assert {r.project: r.status for r in results} == {"FlowGate": "unchanged", "Plain": "unchanged"}, \
        [(r.project, r.error) for r in results]
    assert _tree(storage) == before


def test_merge_folder_rule_is_read_from_the_merge_module(storage_root):
    from flowgate.delivery.gate.merge.finalize import target

    still_old = getattr(target, "WORKSPACES_DIR", None) == migration.MERGE_TARGETS_DIR
    assert migration.merge_folders_moved() is (not still_old)
    # the two interfaces the merge module has had: workspace_dir (git_merge_targets), then
    # merge_tree_dir and marker_dir (merge folders under src_root, workspace_dir gone)
    before = SimpleNamespace(workspace_dir=lambda project_id, branch: Path(storage_root)
                             / migration.MERGE_TARGETS_DIR / project_id / branch)
    after = SimpleNamespace(merge_tree_dir=lambda project_id, branch, detached=False: Path(storage_root),
                            marker_dir=lambda project_id, branch: Path(storage_root))
    assert migration.merge_folders_moved(before) is False
    assert migration.merge_folders_moved(after) is True
    assert migration.merge_folders_moved(SimpleNamespace()) is False


def test_server_start_after_a_stop_moves_the_rest_and_rewrites_the_stored_paths(storage, store):
    from flowgate.infra.process import command_queue, command_runs

    project = storage / "src" / "FlowGate"
    queued = command_queue.enqueue("card", ["python", "ok.py"], project / "main" / "server")
    assert queued["status"] == "queued"
    manifest = storage / migration.TR2_BACKUPS_DIR / "flowgate" / "v02test" / "0168" / "manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"source_root": str(project / "fg" / "flow" / "v02test" / "0168")}),
                        encoding="utf-8")
    # stopped right after the base clone moved: its pair is journaled, no stored path is rewritten yet
    migration.Journal(storage).add([(project / "main", project / "branches" / "main")])
    (project / "branches").mkdir()
    os.rename(project / "main", project / "branches" / "main")

    summary = migration.run(rule=_new_rule)                            # the start path, merge rule asked
    assert (summary["moved"], summary["failed"], summary["pending"]) == (2, 0, 0), summary
    _assert_new_layout(storage, merge_removed=migration.merge_folders_moved())
    assert command_runs.get(queued["run_id"])["cwd"] == str(project / "branches" / "main" / "server")
    assert json.loads(manifest.read_text(encoding="utf-8"))["source_root"] == \
        str(project / "flows" / "v02test" / "0168" / "flow")
    assert not (storage / migration.JOURNAL_FILE).exists()

    again = migration.run(rule=_new_rule)
    assert (again["moved"], again["failed"], again["db_rows"], again["manifests"]) == (0, 0, 0, 0), again


@pytest.mark.skipif(os.name == "nt", reason="POSIX directory permissions")
@pytest.mark.parametrize("mode", [0o555, 0o200], ids=oct)
def test_an_old_merge_folder_whose_directories_deny_their_owner_is_removed(storage_root, mode):
    root = storage_root / migration.MERGE_TARGETS_DIR
    module = root / "demo" / "main" / "mod"
    module.mkdir(parents=True)
    (module / "cases.go").write_text("x", encoding="utf-8")
    for folder in (module, module.parent):
        folder.chmod(mode)
    migration._remove_merge_root(storage_root)
    assert not root.exists()
