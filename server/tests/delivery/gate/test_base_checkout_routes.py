"""The project's base checkout: commit, revert, remove, file diff, slot cleanup and the group branch reads."""
import pytest

from testkit import git
from testkit.seed import delivery_gate


def base_file(project, name):
    return delivery_gate.base_checkout(project) / name


def test_base_commit_commits_the_dirty_tracked_files(client, connected):
    base_file(connected, "shared.txt").write_text("edited on base\n", encoding="utf-8")

    response = client.post(f"/api/v1/projects/{connected['project_id']}/git/base-commit",
                           json={"message": "fix: shared on base"})

    assert response.status_code == 200, response.json()
    checkout = delivery_gate.base_checkout(connected)
    assert git.run(["log", "-1", "--format=%s"], checkout) == "fix: shared on base"
    assert git.run(["status", "--porcelain"], checkout) == ""


def test_base_commit_takes_a_named_untracked_file(client, connected):
    base_file(connected, "added.txt").write_text("new\n", encoding="utf-8")

    response = client.post(f"/api/v1/projects/{connected['project_id']}/git/base-commit",
                           json={"message": "feat: add file", "paths": ["added.txt"]})

    assert response.status_code == 200, response.json()
    assert git.run(["show", "HEAD:added.txt"], delivery_gate.base_checkout(connected)) == "new"


@pytest.mark.parametrize("body", [
    {"message": "x", "paths": ["../outside.txt"]},
    {"message": "m" * 201},
])
def test_base_commit_request_errors_are_refused(client, connected, body):
    head = git.run(["rev-parse", "HEAD"], delivery_gate.base_checkout(connected))

    response = client.post(f"/api/v1/projects/{connected['project_id']}/git/base-commit", json=body)

    assert response.status_code == 422, response.json()
    assert response.json()["error"]["code"] == "invalid_request"
    assert git.run(["rev-parse", "HEAD"], delivery_gate.base_checkout(connected)) == head


def test_base_commit_body_of_the_wrong_shape_is_refused(client, connected):
    response = client.post(f"/api/v1/projects/{connected['project_id']}/git/base-commit", json={"message": "x", "paths": "a.txt"})

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][-1] == "paths"


def test_base_revert_restores_an_edited_file(client, connected):
    base_file(connected, "shared.txt").write_text("edited on base\n", encoding="utf-8")

    response = client.post(f"/api/v1/projects/{connected['project_id']}/git/base-revert",
                           json={"files": ["shared.txt", "README.md"]})

    assert response.status_code == 200
    results = {row["path"]: row["result"] for row in response.json()["result"]["results"]}
    assert results == {"shared.txt": "reverted", "README.md": "not_dirty"}
    assert base_file(connected, "shared.txt").read_text(encoding="utf-8") == "base\n"


def test_base_remove_deletes_an_untracked_file(client, connected):
    base_file(connected, "leftover.txt").write_text("junk\n", encoding="utf-8")

    response = client.post(f"/api/v1/projects/{connected['project_id']}/git/base-remove",
                           json={"files": ["leftover.txt"]})

    assert response.status_code == 200, response.json()
    assert not base_file(connected, "leftover.txt").exists()


def test_base_revert_and_remove_need_a_file(client, connected):
    revert = client.post(f"/api/v1/projects/{connected['project_id']}/git/base-revert", json={"files": []})
    remove = client.post(f"/api/v1/projects/{connected['project_id']}/git/base-remove", json={"files": []})

    assert revert.status_code == 422 and revert.json()["error"]["code"] == "invalid_request"
    assert remove.status_code == 422 and remove.json()["error"]["code"] == "invalid_request"
    assert client.post(f"/api/v1/projects/{connected['project_id']}/git/base-revert", json={"files": "a"}).status_code == 422


def test_base_file_diff_pairs_head_and_working_content(client, connected):
    base_file(connected, "shared.txt").write_text("edited on base\n", encoding="utf-8")

    response = client.get(f"/api/v1/projects/{connected['project_id']}/git/diff", params={"path": "shared.txt"})

    assert response.status_code == 200, response.json()
    data = response.json()["data"]
    assert data["old"]["content"] == "base\n" and data["new"]["content"] == "edited on base\n"
    assert client.get(f"/api/v1/projects/{connected['project_id']}/git/diff").status_code == 422


def test_cleanup_without_finished_slots_removes_nothing(client, connected):
    response = client.post(f"/api/v1/projects/{connected['project_id']}/git/cleanup")

    assert response.status_code == 200, response.json()
    assert response.json()["ok"] is True


def test_base_routes_of_an_unconnected_project_are_refused(client, project):
    base = f"/api/v1/projects/{project['project_id']}/git"

    commit = client.post(f"/api/v1/projects/{project['project_id']}/git/base-commit", json={"message": "x"})
    revert = client.post(f"/api/v1/projects/{project['project_id']}/git/base-revert", json={"files": ["a.txt"]})

    assert commit.status_code == 409, commit.json()
    assert commit.json()["ok"] is False
    assert revert.status_code == 409, revert.json()
    assert revert.json()["ok"] is False


def test_base_routes_refuse_a_user_without_a_project_role(outsider_client, project, flow):
    base = f"/api/v1/projects/{project['project_id']}/git"

    assert outsider_client.post(f"/api/v1/projects/{project['project_id']}/git/cleanup").status_code == 403
    assert outsider_client.post(f"/api/v1/projects/{project['project_id']}/git/base-commit", json={}).status_code == 403
    assert outsider_client.post(f"/api/v1/projects/{project['project_id']}/git/base-revert", json={"files": ["a"]}).status_code == 403
    assert outsider_client.post(f"/api/v1/projects/{project['project_id']}/git/base-remove", json={"files": ["a"]}).status_code == 403
    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/diff", params={"path": "a"}).status_code == 403
    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/groups/{flow['group_id']}/tree").status_code == 403
    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/groups/{flow['group_id']}/changes").status_code == 403
    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/groups/{flow['group_id']}/diff", params={"path": "a"}).status_code == 403
    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/groups/{flow['group_id']}/blob", params={"path": "a"}).status_code == 403
    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/groups/{flow['group_id']}/review-package").status_code == 403


def test_group_branch_reads_show_the_worktree(client, worktree_flow):
    (worktree_flow["path"] / "shared.txt").write_text("group edit\n", encoding="utf-8")
    git.run(["commit", "-am", "group edit"], worktree_flow["path"])

    tree = client.get(f"/api/v1/projects/{worktree_flow['project_id']}/git/groups/{worktree_flow['group_id']}/tree")
    changes = client.get(f"/api/v1/projects/{worktree_flow['project_id']}/git/groups/{worktree_flow['group_id']}/changes")
    diff = client.get(f"/api/v1/projects/{worktree_flow['project_id']}/git/groups/{worktree_flow['group_id']}/diff", params={"path": "shared.txt"})
    blob = client.get(f"/api/v1/projects/{worktree_flow['project_id']}/git/groups/{worktree_flow['group_id']}/blob", params={"path": "shared.txt"})

    assert tree.status_code == 200 and "README.md" in str(tree.json()["data"])
    assert changes.status_code == 200 and "shared.txt" in str(changes.json())
    assert diff.status_code == 200 and "group edit" in str(diff.json())
    assert blob.status_code == 200 and blob.json()["data"]["content"] == "group edit\n"


def test_group_branch_read_refusals(client, worktree_flow):
    missing = client.get(f"/api/v1/projects/{worktree_flow['project_id']}/git/groups/{worktree_flow['group_id']}/blob", params={"path": "absent.txt"})
    bad_ref = client.get(f"/api/v1/projects/{worktree_flow['project_id']}/git/groups/{worktree_flow['group_id']}/blob", params={"path": "shared.txt", "ref": "abc"})

    assert missing.status_code == 404 and missing.json().get("ok") is not True
    assert bad_ref.status_code == 400 and bad_ref.json().get("ok") is not True
    assert client.get(f"/api/v1/projects/{worktree_flow['project_id']}/git/groups/{worktree_flow['group_id']}/diff").status_code == 422


def test_review_package_is_a_zip_of_the_group_delta(client, worktree_flow):
    (worktree_flow["path"] / "shared.txt").write_text("group edit\n", encoding="utf-8")

    response = client.get(f"/api/v1/projects/{worktree_flow['project_id']}/git/groups/{worktree_flow['group_id']}/review-package")

    assert response.status_code == 200, response.text[:300]
    assert response.headers["content-type"] == "application/zip" and response.content[:2] == b"PK"
