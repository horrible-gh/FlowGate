"""The group finalize state machine and its merge conflict session on a real repository.

    none --(final approval)--> awaiting_choice --wait--> waiting --merge_only--> merged
    awaiting_choice --merge_only, conflict--> conflict --abort--> awaiting_choice
    conflict --resolve--> resolved_pending_review --approve--> merged
    refused: before the final approval, a second finalize, a finalize while the conflict is open, a bad action
"""
import uuid

import pytest

from testkit import git
from testkit.seed import delivery_gate


@pytest.fixture
def approved(worker, worktree_flow, connected, admin_user):
    """The worktree Flow after its root's final approval."""
    delivery_gate.root_document(worktree_flow, admin_user, review_status="wf_done")
    return {**worktree_flow, "base": delivery_gate.base_checkout(connected)}


def commit(path, name, text):
    (path / name).write_text(text, encoding="utf-8")
    git.run(["add", name], path)
    git.run(["commit", "-m", f"edit {name}"], path)
    return git.run(["rev-parse", "HEAD"], path)


def state(client, flow):
    response = client.get(f"/api/v1/groups/{flow['group_id']}/git/finalize")
    assert response.status_code == 200, response.json()
    return response.json()["state"]


def finalize(client, flow, action="merge_only", **extra):
    return client.post(f"/api/v1/groups/{flow['group_id']}/git/finalize", json={"action": action, **extra})


def opened_conflict(client, flow):
    """A merge_only finalize that conflicts on ``shared.txt``: (merge id, the base head before it)."""
    base_head = commit(flow["base"], "shared.txt", "base side\n")
    commit(flow["path"], "shared.txt", "group side\n")
    response = finalize(client, flow)
    assert response.status_code == 200, response.json()
    result = response.json()["result"]
    assert result["status"] == "conflict" and result["merge_id"], result
    return result["merge_id"], base_head


def test_finalize_before_the_final_approval_is_refused(client, worktree_flow):
    response = finalize(client, worktree_flow)

    assert response.status_code == 409, response.json()
    assert response.json()["error"]["code"] == "invalid_state"
    assert state(client, worktree_flow)["status"] == "none"


def test_finalize_merge_lands_the_group_result_and_a_second_finalize_is_refused(client, approved):
    head = commit(approved["path"], "feature.txt", "feature\n")

    response = finalize(client, approved)

    assert response.status_code == 200, response.json()
    assert response.json()["result"]["status"] == "merged"
    assert git.run(["merge-base", head, "main"], approved["base"]) == head
    again = finalize(client, approved)
    assert again.status_code == 409 and again.json()["error"]["code"] == "invalid_state"


def test_wait_then_merge_goes_through_the_waiting_state(client, approved):
    commit(approved["path"], "feature.txt", "feature\n")

    waiting = finalize(client, approved, "wait")

    assert waiting.status_code == 200, waiting.json()
    assert waiting.json()["result"]["status"] == "waiting"
    merged = finalize(client, approved)
    assert merged.status_code == 200 and merged.json()["result"]["status"] == "merged", merged.json()


@pytest.mark.parametrize("body", [{"action": "rebase"}, {"action": "merge_only", "commit_message": "m" * 201}])
def test_finalize_request_errors_are_refused(client, approved, body):
    response = client.post(f"/api/v1/groups/{approved['group_id']}/git/finalize", json=body)

    assert response.status_code == 422, response.json()
    assert response.json()["error"]["code"] == "invalid_request"


def test_conflicting_finalize_opens_a_session_that_holds_the_finalize_until_aborted(client, approved):
    merge_id, before = opened_conflict(client, approved)

    conflicts = client.get(f"/api/v1/groups/{approved['group_id']}/git/merge/{merge_id}/conflicts")
    held = finalize(client, approved)
    aborted = client.post(f"/api/v1/groups/{approved['group_id']}/git/merge/{merge_id}/abort")

    assert conflicts.status_code == 200 and "shared.txt" in str(conflicts.json())
    assert held.status_code == 409 and held.json()["error"]["code"] == "invalid_state"
    assert aborted.status_code == 200, aborted.json()
    assert git.run(["rev-parse", "main"], approved["base"]) == before
    assert git.run(["status", "--porcelain", "--untracked-files=no"], approved["base"]) == ""
    assert state(client, approved)["status"] != "conflict"


def test_resolved_conflict_is_merged_after_its_review_is_approved(client, approved):
    merge_id, _ = opened_conflict(client, approved)

    resolved = client.post(f"/api/v1/groups/{approved['group_id']}/git/merge/{merge_id}/resolve",
                           json={"files": [{"path": "shared.txt", "content": "both sides\n"}], "complete": True})
    assert resolved.status_code == 200, resolved.json()
    assert resolved.json()["result"]["status"] == "resolved_pending_review", resolved.json()
    review = client.get(f"/api/v1/groups/{approved['group_id']}/git/merge/{merge_id}/review")
    assert review.status_code == 200, review.json()
    shown = review.json()["result"]

    approved_review = client.post(f"/api/v1/groups/{approved['group_id']}/git/merge/{merge_id}/approve",
                                  json={"attempt_id": str(uuid.uuid4()), "review_fingerprint": shown["review_fingerprint"]})

    assert approved_review.status_code == 200, approved_review.json()
    assert git.run(["show", "main:shared.txt"], approved["base"]) == "both sides"


def test_approve_with_a_stale_fingerprint_is_refused(client, approved):
    merge_id, _ = opened_conflict(client, approved)
    client.post(f"/api/v1/groups/{approved['group_id']}/git/merge/{merge_id}/resolve",
                json={"files": [{"path": "shared.txt", "content": "both sides\n"}], "complete": True})
    shown = client.get(f"/api/v1/groups/{approved['group_id']}/git/merge/{merge_id}/review").json()["result"]

    response = client.post(f"/api/v1/groups/{approved['group_id']}/git/merge/{merge_id}/approve",
                           json={"attempt_id": str(uuid.uuid4()), "review_fingerprint": "0" * 64})

    assert response.status_code == 409, response.json()
    assert response.json()["error"]["code"] == "stale_review"
    assert git.run(["show", "main:shared.txt"], approved["base"]) == "base side"
