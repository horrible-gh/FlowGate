"""Manual Git on a Flow's worktree: status, stage, unstage, commit, revert, remove and the execution record."""
import uuid

import pytest

from testkit import git


def edit(worktree_flow, name, text):
    (worktree_flow["path"] / name).write_text(text, encoding="utf-8")


def status(client, flow):
    response = client.get(f"/api/v1/groups/{flow['group_id']}/git/worktree/status")
    assert response.status_code == 200, response.json()
    return response.json()["result"]


def test_fresh_worktree_status_has_no_changes(client, worktree_flow):
    response = client.get(f"/api/v1/groups/{worktree_flow['group_id']}/git/worktree/status")

    assert response.status_code == 200
    result = response.json()["result"]
    assert result["worktree_available"] is True and result["branch"] == worktree_flow["branch"]
    assert result["files"] == [] and result["counts"]["changed"] == 0
    assert result["head"] == git.run(["rev-parse", "HEAD"], worktree_flow["path"])


def test_status_of_a_flow_without_git_reports_the_blocker(client, flow):
    response = client.get(f"/api/v1/groups/{flow['group_id']}/git/worktree/status")

    assert response.status_code == 200
    result = response.json()["result"]
    assert result["worktree_available"] is False
    assert [blocker["code"] for blocker in result["blockers"]] == ["git_inactive"]


def test_staged_edit_is_committed_on_the_flow_branch(client, worktree_flow):
    group_id = worktree_flow["group_id"]
    edit(worktree_flow, "shared.txt", "changed\n")
    assert [row["path"] for row in status(client, worktree_flow)["files"]] == ["shared.txt"]

    staged = client.post(f"/api/v1/groups/{group_id}/git/worktree/stage", json={"paths": ["shared.txt"]})
    committed = client.post(f"/api/v1/groups/{group_id}/git/worktree/commit", json={"message": "fix: shared"})

    assert staged.status_code == 200 and staged.json()["result"]["applied"] == ["shared.txt"]
    assert committed.status_code == 200
    result = committed.json()["result"]
    assert result["committed_paths"] == ["shared.txt"] and result["subject"] == "fix: shared"
    assert git.run(["log", "-1", "--format=%s", worktree_flow["branch"]], worktree_flow["path"]) == "fix: shared"
    assert status(client, worktree_flow)["files"] == []


def test_unstage_returns_a_staged_edit_to_the_working_tree(client, worktree_flow):
    group_id = worktree_flow["group_id"]
    edit(worktree_flow, "shared.txt", "changed\n")
    assert client.post(f"/api/v1/groups/{group_id}/git/worktree/stage", json={"all": True}).status_code == 200

    response = client.post(f"/api/v1/groups/{group_id}/git/worktree/unstage", json={"paths": ["shared.txt"]})

    assert response.status_code == 200
    row = status(client, worktree_flow)["files"][0]
    assert row["path"] == "shared.txt" and not row["staged"] and row["unstaged"]


def test_revert_restores_an_edited_file(client, worktree_flow):
    edit(worktree_flow, "shared.txt", "changed\n")

    response = client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/worktree/revert",
                           json={"paths": ["shared.txt"]})

    assert response.status_code == 200
    assert (worktree_flow["path"] / "shared.txt").read_text(encoding="utf-8") == "base\n"


def test_remove_deletes_a_new_file(client, worktree_flow):
    edit(worktree_flow, "scratch.txt", "temporary\n")

    response = client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/worktree/remove",
                           json={"paths": ["scratch.txt"]})

    assert response.status_code == 200
    assert not (worktree_flow["path"] / "scratch.txt").exists()


@pytest.mark.parametrize("route, paths, code", [
    ("revert", ["scratch.txt"], "new_path_use_remove"),
    ("remove", ["shared.txt"], "existing_path_use_revert"),
])
def test_revert_and_remove_refuse_the_other_kind_of_path(client, worktree_flow, route, paths, code):
    edit(worktree_flow, "scratch.txt", "temporary\n")
    edit(worktree_flow, "shared.txt", "changed\n")

    response = client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/worktree/{route}", json={"paths": paths})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == code


def test_commit_refusals(client, worktree_flow):
    nothing = client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/worktree/commit", json={"message": "fix: nothing"})
    blank = client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/worktree/commit", json={"message": "   "})

    assert nothing.status_code == 422 and nothing.json()["error"]["code"] == "nothing_staged"
    assert blank.status_code == 422 and blank.json()["error"]["code"] == "commit_message_required"
    assert client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/worktree/commit", json={}).status_code == 422


def test_stale_worktree_token_is_refused(client, worktree_flow):
    token = status(client, worktree_flow)["worktree_token"]
    edit(worktree_flow, "shared.txt", "changed\n")

    response = client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/worktree/stage",
                           json={"paths": ["shared.txt"], "worktree_token": token})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "worktree_changed"


def test_stage_of_an_unchanged_path_is_refused(client, worktree_flow):
    response = client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/worktree/stage",
                           json={"paths": ["README.md"]})

    assert response.status_code == 409
    assert response.json()["error"]["details"]["paths"] == [{"path": "README.md", "reason": "not_changed"}]


def test_mutations_without_a_worktree_are_refused(client, flow):
    group_id = flow["group_id"]

    staged = client.post(f"/api/v1/groups/{group_id}/git/worktree/stage", json={"all": True})
    unstaged = client.post(f"/api/v1/groups/{group_id}/git/worktree/unstage", json={"all": True})
    reverted = client.post(f"/api/v1/groups/{group_id}/git/worktree/revert", json={"paths": ["a.txt"]})

    assert staged.status_code == 409
    assert staged.json()["error"]["code"] == "invalid_state"
    assert unstaged.status_code == 409
    assert unstaged.json()["error"]["code"] == "invalid_state"
    assert reverted.status_code == 409
    assert reverted.json()["error"]["code"] == "invalid_state"


def test_mutation_bodies_are_strict(client, worktree_flow):
    group_id = worktree_flow["group_id"]

    assert client.post(f"/api/v1/groups/{group_id}/git/worktree/stage", json={"paths": "a"}).status_code == 422
    assert client.post(f"/api/v1/groups/{group_id}/git/worktree/unstage", json={"x": 1}).status_code == 422
    assert client.post(f"/api/v1/groups/{group_id}/git/worktree/remove", json={}).status_code == 422
    assert client.post(f"/api/v1/groups/{group_id}/git/worktree/commit-message/suggest",
                       json={"provider_id": 5}).status_code == 422


def test_execution_record_starts_empty(client, worktree_flow):
    response = client.get(f"/api/v1/groups/{worktree_flow['group_id']}/git/execution")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "result": {"execution": None}}


def test_execution_request_refusals(client, worktree_flow):
    not_uuid = client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/execution", json={"scope": "commit", "request_id": "abc"})
    bad_scope = client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/execution", json={"scope": "rebase", "request_id": str(uuid.uuid4())})

    assert not_uuid.status_code == 422 and not_uuid.json()["error"]["code"] == "invalid_request_id"
    assert bad_scope.status_code == 422


@pytest.mark.parametrize("action", ["stage", "unstage", "commit", "revert", "remove"])
def test_mutation_body_over_one_mebibyte_is_refused_before_anything_runs(client, worktree_flow, action):
    edit(worktree_flow, "shared.txt", "changed\n")
    oversized = {"paths": ["shared.txt"], "worktree_token": "t" * (1024 * 1024)}

    response = client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/worktree/{action}", json=oversized)

    assert response.status_code == 413
    assert response.json() == {"ok": False, "error": {"code": "request_too_large",
                                                      "message": "Worktree request exceeds 1 MiB"}}
    files = status(client, worktree_flow)["files"]
    assert [row["path"] for row in files] == ["shared.txt"] and not files[0]["staged"]
    assert (worktree_flow["path"] / "shared.txt").read_text(encoding="utf-8") == "changed\n"


def test_commit_waits_out_another_git_operation_holding_the_flow_lock(client, worker, worktree_flow):
    from flowgate.infra.git.locks import manager

    group_id = worktree_flow["group_id"]
    head = git.run(["rev-parse", "HEAD"], worktree_flow["path"])
    edit(worktree_flow, "shared.txt", "changed\n")
    assert client.post(f"/api/v1/groups/{group_id}/git/worktree/stage", json={"paths": ["shared.txt"]}).status_code == 200
    holder = manager.new_context("req")
    held = manager.acquire("G", worktree_flow["project_id"], group_id=group_id, holder_kind="source_mutation", ctx=holder)
    assert held.ok, held
    try:
        busy = client.post(f"/api/v1/groups/{group_id}/git/worktree/commit", json={"message": "fix: shared"})
    finally:
        manager.release(holder, held.lock_key)

    assert busy.status_code == 409, busy.json()
    error = busy.json()["error"]
    assert error["code"] == "git_busy" and error["details"]["reason_code"] == "lock_busy"
    assert error["details"]["blocker"]["holder_ctx_id"] == holder.ctx_id
    assert git.run(["rev-parse", "HEAD"], worktree_flow["path"]) == head
    done = client.post(f"/api/v1/groups/{group_id}/git/worktree/commit", json={"message": "fix: shared"})
    assert done.status_code == 200, done.json()
    assert git.run(["log", "-1", "--format=%s"], worktree_flow["path"]) == "fix: shared"
