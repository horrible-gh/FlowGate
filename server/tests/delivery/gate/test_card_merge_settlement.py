"""A card's conflicted merge that was committed outside the conflict screen closes its session at once."""
import pytest

from flowgate.delivery.gate.merge import review
from flowgate.delivery.gate.merge.conflict import settle_committed_graph_merge
from testkit import git
from testkit.seed import delivery_gate


@pytest.fixture
def conflicted(worktree_flow):
    return delivery_gate.card_merge_conflict(worktree_flow)


def commit_as(worktree_flow, conflicted, text: str) -> None:
    root = worktree_flow["path"]
    (root / conflicted["name"]).write_text(text, encoding="utf-8")
    git.run(["add", "-A"], root)
    git.run(["commit", "-m", "resolve"], root)


def flow_status(worktree_flow) -> str:
    return review.db_git.get_state(worktree_flow["group_id"])["status"]


def test_a_committed_resolution_closes_the_session_as_done(worktree_flow, conflicted):
    assert flow_status(worktree_flow) == "conflict"
    commit_as(worktree_flow, conflicted, "card and flow\n")

    assert settle_committed_graph_merge(worktree_flow["group_id"]) == conflicted["merge_id"]

    assert delivery_gate.merge_session_status(conflicted["merge_id"]) == "done"
    assert flow_status(worktree_flow) != "conflict"
    assert settle_committed_graph_merge(worktree_flow["group_id"]) is None


def test_a_merge_still_in_flight_keeps_its_session(worktree_flow, conflicted):
    assert settle_committed_graph_merge(worktree_flow["group_id"]) is None

    assert delivery_gate.merge_session_status(conflicted["merge_id"]) == "open"
    assert git.run(["rev-parse", "MERGE_HEAD"], worktree_flow["path"]) == conflicted["result"]


def test_a_merge_given_up_outside_keeps_its_session(worktree_flow, conflicted):
    git.run(["merge", "--abort"], worktree_flow["path"])

    assert settle_committed_graph_merge(worktree_flow["group_id"]) is None

    assert delivery_gate.merge_session_status(conflicted["merge_id"]) == "open"


def test_a_commit_that_kept_conflict_markers_keeps_its_session(worktree_flow, conflicted):
    text = (worktree_flow["path"] / conflicted["name"]).read_text(encoding="utf-8")
    assert "<<<<<<<" in text
    commit_as(worktree_flow, conflicted, text)

    assert settle_committed_graph_merge(worktree_flow["group_id"]) is None

    assert delivery_gate.merge_session_status(conflicted["merge_id"]) == "open"
