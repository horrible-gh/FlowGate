"""F132: a TR written by an attempt the user stopped is committed at its approval.

A Stop invalidates the attempt (``user_stop``) and keeps its source as a snapshot under
``refs/flowgate/preserved``; no result merge is left to commit it. The Graph card panel approval
(``decisions.write`` -> ``on_graph_report_approved``) brings that snapshot into the group worktree and commits
it. Every other Graph TR stays deferred to its attempt's result merge. Real Git for the apply step.
"""
import subprocess
from unittest.mock import Mock

import pytest

from tests.regression.graph_workflow.test_graph_attempt_runs_0061 import db  # noqa: F401
from tests.regression.graph_attempt.test_graph_attempt_results_0061 import RESULT, outcome, result_db  # noqa: F401
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.delivery.report.commit import commit as tr_commit_service
from flowgate.delivery.report.reflection import record as reflection
from flowgate.delivery.report.repository import tr_commit_ledger
from flowgate.flow.graph.run.execution import workspace

IDENT = ["-c", "user.name=T", "-c", "user.email=t@example.invalid"]


def _stop(result_db, reason="user_stop"):
    result_db._execute("UPDATE graph_node_attempts SET status='invalidated', active_node_key=NULL, "
                       "invalidated_reason=? WHERE attempt_id=?", [reason, result_db.attempt])


def test_stopped_attempt_report_is_committed_at_the_approval(result_db, monkeypatch):
    _stop(result_db)
    group_commit = Mock(return_value=outcome())
    recorded = Mock()
    monkeypatch.setattr(git_service, "create_tr_commit", group_commit)
    monkeypatch.setattr(reflection, "record_commit", recorded)
    monkeypatch.setattr(reflection, "node_of_document", lambda group_id, doc_id: "node")
    payload = tr_commit_service.on_graph_report_approved("flow", "doc")
    assert payload["committed"] and payload["commit"] == RESULT[:7] and payload["skipped_reason"] is None
    (group_id, subject), kwargs = group_commit.call_args
    assert (group_id, subject) == ("flow", "feat(graph): commit attempt")
    assert callable(kwargs["before_commit"])
    row = tr_commit_ledger._latest_for_doc("doc")
    assert row["state"] == "live" and row["commit_sha"] == RESULT
    assert recorded.call_args.kwargs["commit_sha"] == RESULT
    assert recorded.call_args.kwargs["node_key"] == "node" and recorded.call_args.kwargs["commit_kind"] == "work"


def test_a_failed_apply_is_told_and_the_approval_stands(result_db, monkeypatch):
    _stop(result_db)
    monkeypatch.setattr(git_service, "create_tr_commit",
                        Mock(return_value=outcome(changed=False, reason="stopped_attempt_conflict")))
    payload = tr_commit_service.on_graph_report_approved("flow", "doc")
    assert not payload["committed"] and payload["skipped_reason"] == "stopped_attempt_conflict"
    assert not payload["quiet"]
    row = tr_commit_ledger._latest_for_doc("doc")
    # the ledger column is a closed set (086d CHECK): the row is kept as commit_failed, the payload says why
    assert row["state"] == "no_commit" and row["skip_reason"] == "commit_failed"


@pytest.mark.parametrize("status, reason", [("active", None), ("ended", None), ("invalidated", "card_recovery"),
                                            ("invalidated", None)])
def test_every_other_graph_report_stays_deferred(result_db, monkeypatch, status, reason):
    result_db._execute("UPDATE graph_node_attempts SET status=?, invalidated_reason=? WHERE attempt_id=?",
                       [status, reason, result_db.attempt])
    group_commit = Mock(side_effect=AssertionError("group worktree must not be used"))
    monkeypatch.setattr(git_service, "create_tr_commit", group_commit)
    assert tr_commit_service.on_graph_report_approved("flow", "doc") is None
    assert tr_commit_service.on_document_approved("doc")["skipped_reason"] == "graph_attempt_deferred"
    group_commit.assert_not_called()


def test_a_document_no_attempt_wrote_is_left_to_its_own_path(result_db, monkeypatch):
    group_commit = Mock(side_effect=AssertionError("group worktree must not be used"))
    monkeypatch.setattr(git_service, "create_tr_commit", group_commit)
    assert tr_commit_service.on_graph_report_approved("flow", "legacy") is None
    assert tr_commit_service.on_graph_report_approved("flow", "missing") is None
    group_commit.assert_not_called()


# ── the apply step, real Git ─────────────────────────────────────────────

class _Repo:
    def __init__(self, root):
        self.root = root
        root.mkdir()
        self.git("init", "-q", "-b", "group")
        (root / "value.txt").write_text("base\n", encoding="utf-8")
        (root / "gone.txt").write_text("to delete\n", encoding="utf-8")
        self.git("add", "-A")
        self.git(*IDENT, "commit", "-q", "-m", "base")

    def git(self, *args):
        proc = subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        return proc.stdout.strip()

    def snapshot(self, attempt_id):
        """As ``workspace._snapshot_stopped`` keeps a stopped tree: snapshot -> index commit -> HEAD; the group
        worktree is then back at its HEAD."""
        (self.root / "value.txt").write_text("stopped work\n", encoding="utf-8")
        (self.root / "added.bin").write_bytes(b"\x00\x01\xff")
        (self.root / "gone.txt").unlink()
        self.git("add", "-A")
        tree = self.git("write-tree")
        index = self.git(*IDENT, "commit-tree", tree, "-p", "HEAD", "-m", "index")
        snap = self.git(*IDENT, "commit-tree", tree, "-p", index, "-m", "snapshot")
        self.git("update-ref", workspace.PRESERVED_REF_PREFIX + merge_target.workspace_key(attempt_id) + "/s1", snap)
        self.git("reset", "-q", "--hard", "HEAD")
        return snap


@pytest.fixture
def group(tmp_path):
    return _Repo(tmp_path / "group")


def test_the_snapshot_is_applied_once_to_the_group_worktree(group):
    group.snapshot("att_stop")
    assert group.git("status", "--porcelain") == ""
    assert tr_commit_service._apply_stopped_attempt({"attempt_id": "att_stop"}, group.root) is None
    assert (group.root / "value.txt").read_text(encoding="utf-8") == "stopped work\n"
    assert (group.root / "added.bin").read_bytes() == b"\x00\x01\xff"
    assert not (group.root / "gone.txt").exists()
    # a re-approval: already there, nothing to do and no failure
    assert tr_commit_service._apply_stopped_attempt({"attempt_id": "att_stop"}, group.root) is None
    group.git("add", "-A")
    group.git(*IDENT, "commit", "-q", "-m", "tr commit")
    assert tr_commit_service._apply_stopped_attempt({"attempt_id": "att_stop"}, group.root) is None
    assert group.git("status", "--porcelain") == ""


def test_a_conflicting_group_worktree_is_left_untouched(group):
    group.snapshot("att_stop")
    (group.root / "value.txt").write_text("someone else\n", encoding="utf-8")
    group.git("add", "-A")
    group.git(*IDENT, "commit", "-q", "-m", "other work")
    assert tr_commit_service._apply_stopped_attempt({"attempt_id": "att_stop"}, group.root) == "stopped_attempt_conflict"
    assert (group.root / "value.txt").read_text(encoding="utf-8") == "someone else\n"
    assert (group.root / "gone.txt").exists() and not (group.root / "added.bin").exists()
    assert group.git("status", "--porcelain") == ""


def test_no_snapshot_and_no_kept_tree_is_told(group, monkeypatch):
    def gone(*_args, **_kwargs):
        raise RuntimeError("no workspace")
    monkeypatch.setattr(workspace, "_project", gone)
    assert tr_commit_service._apply_stopped_attempt({"attempt_id": "att_none"}, group.root) \
        == "stopped_attempt_source_missing"
    assert group.git("status", "--porcelain") == ""
