"""Attempt workspace cleanup keeps what only the attempt holds and live work, using a real repository and database."""
import json

import pytest

from flowgate.flow.graph.run.execution import workspace
from testkit import git as test_git
from testkit.seed.graph_test_cards import graph_cards, world  # noqa: F401 (fixtures)
from testkit.seed.infra_git import try_git

merge_target = workspace.merge_target


def git(args, cwd):
    return test_git.run(args, cwd)


def ref_exists(repo, ref):
    return try_git(["rev-parse", "--verify", "-q", ref], repo).returncode == 0


def test_an_ended_test_card_attempt_done_with_no_merge_loses_its_worktree_and_ref(world):
    directory, root, ref = world.prepare("att_ts", "ts")

    assert workspace.cleanup_ended("att_ts") is True
    assert not root.exists() and not directory.exists()
    assert not ref_exists(world.repo, ref)
    assert str(root) not in git(["worktree", "list", "--porcelain"], world.repo)
    assert world.events == []


def preserved_refs(repo, attempt_id):
    prefix = workspace.PRESERVED_REF_PREFIX + merge_target.workspace_key(attempt_id)
    return git(["for-each-ref", "--format=%(refname)", prefix], repo).split()


def nested_repository(root):
    """A change a snapshot cannot hold."""
    nested = root / "nested"
    nested.mkdir()
    git(["init", "-q"], nested)
    git(["commit", "-q", "--allow-empty", "-m", "inner"], nested)


def test_an_uncommitted_file_is_snapshotted_before_the_test_card_worktree_goes(world):
    directory, root, ref = world.prepare("att_ts", "ts")
    (root / "scenario.log").write_text("left by the test run\n", encoding="utf-8")

    assert workspace.cleanup_ended("att_ts") is True
    assert not directory.exists() and not ref_exists(world.repo, ref)
    (kept,) = preserved_refs(world.repo, "att_ts")
    assert git(["show", kept + ":scenario.log"], world.repo) == "left by the test run"
    assert world.events == []


def test_a_commit_only_the_test_card_holds_is_kept_before_its_worktree_goes(world):
    directory, root, ref = world.prepare("att_ts", "ts")
    (root / "app.txt").write_text("v2\n", encoding="utf-8")
    git(["commit", "-q", "-am", "made in the test card"], root)
    made = git(["rev-parse", "HEAD"], root)

    assert workspace.cleanup_ended("att_ts") is True
    assert not root.exists() and not ref_exists(world.repo, ref)
    (kept,) = preserved_refs(world.repo, "att_ts")
    assert try_git(["merge-base", "--is-ancestor", made, kept], world.repo).returncode == 0


def test_a_commit_left_on_the_ref_of_a_lost_tree_is_kept(world):
    directory, root, ref = world.prepare("att_ts", "ts")
    (root / "app.txt").write_text("v2\n", encoding="utf-8")
    git(["commit", "-q", "-am", "made before the tree was lost"], root)
    made = git(["rev-parse", "HEAD"], root)
    git(["update-ref", ref, made], world.repo)
    git(["worktree", "remove", "--force", str(root)], world.repo)

    assert workspace.cleanup_ended("att_ts") is True
    assert not directory.exists() and not ref_exists(world.repo, ref)
    (kept,) = preserved_refs(world.repo, "att_ts")
    assert try_git(["merge-base", "--is-ancestor", made, kept], world.repo).returncode == 0


def test_an_invalidated_attempt_is_snapshotted_and_removed(world):
    _directory, root, ref = world.prepare("att_old", "work", status="invalidated")
    (root / "app.txt").write_text("changed\n", encoding="utf-8")

    workspace.cleanup_finished()

    assert not root.exists() and not ref_exists(world.repo, ref)
    (kept,) = preserved_refs(world.repo, "att_old")
    assert git(["show", kept + ":app.txt"], world.repo) == "changed"


def test_a_change_that_cannot_be_snapshotted_keeps_the_worktree_with_one_record(world):
    _directory, root, ref = world.prepare("att_ts", "ts")
    nested_repository(root)

    for _pass in range(3):
        workspace.cleanup_finished()

    assert (root / "nested").is_dir() and ref_exists(world.repo, ref)
    assert world.preserved("att_ts") == ["unverifiable"]


def test_a_removal_that_keeps_failing_adds_no_snapshot_and_no_record(world):
    _directory, root, _ref = world.prepare("att_ts", "ts")
    (root / "scenario.log").write_text("left\n", encoding="utf-8")
    git(["worktree", "lock", str(root)], world.repo)

    assert workspace.cleanup_ended("att_ts") is False
    first = preserved_refs(world.repo, "att_ts")
    assert workspace.cleanup_ended("att_ts") is False

    assert root.is_dir() and len(first) == 1 and preserved_refs(world.repo, "att_ts") == first
    assert [entry["mode"] for entry in world.events] == ["cleanup_failed"]


def test_a_live_execution_keeps_the_test_card_worktree(world):
    directory, root, ref = world.prepare("att_ts", "ts")
    world.start_execution("att_ts")

    assert workspace.cleanup_ended("att_ts") is False
    assert root.exists() and ref_exists(world.repo, ref)
    assert world.preserved("att_ts") == ["executing"]


def test_another_owners_marker_keeps_the_worktree(world):
    directory, root, ref = world.prepare("att_ts", "ts")
    marker = json.loads((directory / merge_target.OWNER_MARKER).read_text(encoding="utf-8"))
    (directory / merge_target.OWNER_MARKER).write_text(json.dumps({**marker, "attempt_id": "att_other"}),
                                                       encoding="utf-8")

    assert workspace.cleanup_ended("att_ts") is False
    assert root.exists() and ref_exists(world.repo, ref)
    assert world.preserved("att_ts") == ["unverifiable"]


@pytest.mark.parametrize("node_key,status,integration_status", [
    ("work", "ended", None),          # a work card that did not merge: kept as before
    ("ts", "active", None),           # an active attempt's tree is never removed
    ("ts", "ended", "pending"),       # still waiting for its merge: the drain ends it first
])
def test_other_attempts_keep_their_worktree(world, node_key, status, integration_status):
    directory, root, ref = world.prepare("att_x", node_key, status=status, integration_status=integration_status)

    assert workspace.cleanup_ended("att_x") is False
    assert root.exists() and ref_exists(world.repo, ref)
    assert world.events == []


def test_the_server_start_removes_a_test_card_worktree_left_behind(world):
    _d, ts_root, ts_ref = world.prepare("att_ts", "ts")
    _d, work_root, work_ref = world.prepare("att_work", "work")
    _d, merged_root, merged_ref = world.prepare("att_merged", "work", integration_status="integrated")

    workspace.cleanup_finished()

    assert not ts_root.exists() and not ref_exists(world.repo, ts_ref)
    assert not merged_root.exists() and not ref_exists(world.repo, merged_ref)          # as before
    assert work_root.exists() and ref_exists(world.repo, work_ref)                      # as before


def test_a_test_card_done_with_no_merge_hands_on_its_predecessors_result(graph_cards, git_remote):
    from flowgate.infra.git import config
    from flowgate.infra.git.worktree import service
    from flowgate.flow.graph.run.execution import store as ledger
    from testkit.seed.infra_git import Slot

    remote = git_remote()
    config.save_config(graph_cards.project_id, {"repo_url": remote.bare.as_uri(),
                       "provider": "generic", "base_branch": "main", "enabled": True})
    from flowgate.workspace.project.repository import projects

    slot = Slot(remote, projects.get_by_id(graph_cards.project_id), graph_cards.flow)
    assert service.ensure_worktree(slot.project_id, "none", slot.group_id) == "ok"
    base = slot.work("rev-parse", "HEAD")
    slot.work("commit", "--allow-empty", "-m", "Work result")
    work_result = slot.work("rev-parse", "HEAD")
    # A result an earlier merge wait made: it is in no branch.
    test_result = slot.work("commit-tree", "HEAD^{tree}", "-p", work_result, "-m", "Test result")
    slot.work("commit", "--allow-empty", "-m", "Chat fix")
    flow_head = slot.work("rev-parse", "HEAD")
    work = graph_cards.attempt("work", status="ended", integration="integrated",
                               input_commit=base, result_commit=work_result)
    test = graph_cards.attempt("ts", status="ended", integration="none",
                               input_commit=work_result, result_commit=test_result)

    for status, expected, predecessor in [("none", flow_head, work), ("integrated", test_result, test)]:
        graph_cards.set_result(test, status, result_commit=test_result)
        next_attempt = graph_cards.attempt("next", input_commit=None, prepared=False)
        graph_cards.run_status("running")
        execution = ledger.request(next_attempt, graph_cards.run_id, "write", {})
        root = workspace.prepare(execution, graph_cards.project_id, graph_cards.flow_id)
        assert root is not None
        row = workspace.attempt(next_attempt)
        assert row["input_commit"] == expected
        assert json.loads(row["input_attempt_ids"]) == [predecessor]
