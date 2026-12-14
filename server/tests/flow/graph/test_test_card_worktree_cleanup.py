"""F172-27: an ended test card attempt done with no merge (integration ``none``) has its worktree and dedicated ref
removed as an integrated one's are -- after its approval (``workspace.cleanup_ended``) and at the server start
(``cleanup_finished``) -- through the same D-1a-0 check: an uncommitted file, a commit only the attempt holds or a
live execution keep the tree (``cleanup_preserved``), the owner marker must match. A work card's ended attempt that
did not merge and an active attempt are kept as before. A real repository and real linked worktrees; only the DB rows,
the Git locks and the run events are stubbed. Its result commit is never a next card's input (``_inputs``)."""
import contextlib
import json
import subprocess

import pytest

from flowgate.flow.graph.run.execution import workspace

merge_target = workspace.merge_target       # imported through workspace: its import order, no import cycle

NODES = [{"node_key": "work", "node_type": "document", "doc_type": "T"},
         {"node_key": "ts", "node_type": "document", "doc_type": "TS"},
         {"node_key": "next", "node_type": "document", "doc_type": "T"}]
EDGES = [{"edge_id": "e1", "source": "work", "target": "ts"}, {"edge_id": "e2", "source": "ts", "target": "next"}]


def git(args, cwd):
    proc = subprocess.run(["git", "-c", "user.name=FlowGate Test", "-c", "user.email=test@localhost", *args],
                          cwd=cwd, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def ref_exists(repo, ref):
    return subprocess.run(["git", "rev-parse", "--verify", "-q", ref], cwd=repo, capture_output=True).returncode == 0


@pytest.fixture
def world(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(["init", "-q", "-b", "main"], repo)
    (repo / "app.txt").write_text("v1\n", encoding="utf-8")
    git(["add", "app.txt"], repo)
    git(["commit", "-q", "-m", "base"], repo)
    base = git(["rev-parse", "HEAD"], repo)
    storage = tmp_path / "storage"
    rows, events, executing = {}, [], set()
    monkeypatch.setattr(workspace.git, "get_storage_root", lambda: storage)
    monkeypatch.setattr(workspace, "attempt", lambda attempt_id: rows.get(attempt_id))
    monkeypatch.setattr(workspace, "_project", lambda row, *a, **k: "proj")
    monkeypatch.setattr(workspace, "_git_locks", lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(workspace, "_mode", lambda row: {"mode": "worktree"})
    monkeypatch.setattr(workspace.definition_store, "revision", lambda group_id, no: {"nodes": NODES, "edges": EDGES})
    monkeypatch.setattr(workspace, "with_flow_guard", lambda group_id, body: body())
    monkeypatch.setattr(workspace, "_event", lambda row, mode, **extra: events.append((row["attempt_id"], mode, extra)))
    monkeypatch.setattr(workspace.run_store, "_one",
                        lambda sql, params: {"exec_id": "exe_1"} if params[0] in executing else None)

    def prepare(attempt_id, node_key, *, status="ended", integration_status=None):
        """An attempt prepared as ``prepare`` makes it: owner marker, dedicated ref, tree detached at it."""
        row = {"attempt_id": attempt_id, "run_id": "run_1", "node_key": node_key, "group_id": "flow_1",
               "revision_no": 1, "status": status, "integration_status": integration_status,
               "invalidated_reason": None}
        rows[attempt_id] = row
        directory, root, name = workspace.location(row, "proj")
        directory.mkdir(parents=True)
        ref = workspace.ATTEMPT_REF_PREFIX + merge_target.workspace_key(attempt_id)
        marker = {**workspace._owner(row, "proj", name, workspace.REF_LAYOUT), "input_commit": base,
                  "repository": str(repo), "common_dir": str(workspace._common_dir(repo))}
        (directory / merge_target.OWNER_MARKER).write_text(json.dumps(marker), encoding="utf-8")
        git(["update-ref", ref, base], repo)
        git(["worktree", "add", "-q", "--detach", str(root), ref], repo)
        return directory, root, ref

    return type("World", (), dict(repo=repo, rows=rows, events=events, executing=executing, prepare=staticmethod(prepare)))


def preserved(world, attempt_id):
    return [extra["reason"] for a, mode, extra in world.events if a == attempt_id and mode == workspace.PRESERVED]


def test_an_ended_test_card_attempt_done_with_no_merge_loses_its_worktree_and_ref(world):
    directory, root, ref = world.prepare("att_ts", "ts")

    assert workspace.cleanup_ended("att_ts") is True
    assert not root.exists() and not directory.exists()
    assert not ref_exists(world.repo, ref)
    assert str(root) not in git(["worktree", "list", "--porcelain"], world.repo)
    assert world.events == []


def test_an_uncommitted_file_keeps_the_test_card_worktree(world):
    directory, root, ref = world.prepare("att_ts", "ts")
    (root / "scenario.log").write_text("left by the test run\n", encoding="utf-8")

    assert workspace.cleanup_ended("att_ts") is False
    assert (root / "scenario.log").read_text(encoding="utf-8") == "left by the test run\n"
    assert ref_exists(world.repo, ref)
    assert preserved(world, "att_ts") == ["dirty"]


def test_a_commit_only_the_test_card_holds_keeps_its_worktree(world):
    directory, root, ref = world.prepare("att_ts", "ts")
    (root / "app.txt").write_text("v2\n", encoding="utf-8")
    git(["commit", "-q", "-am", "made in the test card"], root)

    assert workspace.cleanup_ended("att_ts") is False
    assert root.exists() and ref_exists(world.repo, ref)
    assert preserved(world, "att_ts") == ["unpreserved_commits"]


def test_a_live_execution_keeps_the_test_card_worktree(world):
    directory, root, ref = world.prepare("att_ts", "ts")
    world.executing.add("att_ts")

    assert workspace.cleanup_ended("att_ts") is False
    assert root.exists() and ref_exists(world.repo, ref)
    assert preserved(world, "att_ts") == ["executing"]


def test_another_owners_marker_keeps_the_worktree(world):
    directory, root, ref = world.prepare("att_ts", "ts")
    marker = json.loads((directory / merge_target.OWNER_MARKER).read_text(encoding="utf-8"))
    (directory / merge_target.OWNER_MARKER).write_text(json.dumps({**marker, "attempt_id": "att_other"}),
                                                       encoding="utf-8")

    assert workspace.cleanup_ended("att_ts") is False
    assert root.exists() and ref_exists(world.repo, ref)
    assert preserved(world, "att_ts") == ["unverifiable"]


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


def test_a_test_card_done_with_no_merge_hands_on_its_predecessors_result(monkeypatch):
    priors = {"work": {"attempt_id": "att_work", "result_commit": "r_work", "integration_status": "integrated"},
              "ts": {"attempt_id": "att_ts", "result_commit": "r_ts", "integration_status": "none"}}
    monkeypatch.setattr(workspace.definition_store, "revision", lambda group_id, no: {"nodes": NODES, "edges": EDGES})
    monkeypatch.setattr(workspace, "_prior", lambda run_id, key: priors.get(key))
    row = {"attempt_id": "att_next", "run_id": "run_1", "node_key": "next", "group_id": "flow_1", "revision_no": 1}

    assert workspace._inputs(row) == [("work", "att_work", "r_work")]
    priors["ts"]["integration_status"] = "integrated"                # merged before F172-27: its result as before
    assert workspace._inputs(row) == [("ts", "att_ts", "r_ts")]
