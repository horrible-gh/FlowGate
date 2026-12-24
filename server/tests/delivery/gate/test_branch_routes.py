"""Project branch catalog: list, create, delete, import, default target and checkout-free reads."""
from pathlib import Path

import pytest

from testkit import git
from testkit.seed import delivery_gate


def push_remote_commit(remote, name="remote.txt", branch="main"):
    """A commit that lands on ``origin`` without passing through the server."""
    if branch != "main":
        remote.git("checkout", "-B", branch)
    (remote.seed / name).write_text("from remote\n", encoding="utf-8")
    remote.git("add", "-A")
    remote.git("commit", "-m", f"remote {name}")
    remote.git("push", "origin", branch)
    return remote.git("rev-parse", "HEAD")


def branch_names(client, project):
    body = client.get(f"/api/v1/projects/{project['project_id']}/git/branches").json()
    return {row["name"]: row for row in body["branches"]}


def test_branches_list_the_base_branch(client, connected):
    response = client.get(f"/api/v1/projects/{connected['project_id']}/git/branches")

    assert response.status_code == 200
    body = response.json()
    assert body["base_branch"] == "main" and body["default_merge_target"] is None
    main = {row["name"]: row for row in body["branches"]}["main"]
    assert main["kind"] == "base" and main["has_remote_counterpart"] is True


def test_branches_named_like_a_credential_are_listed_with_the_ones_after_them(client, connected):
    checkout = delivery_gate.base_checkout(connected)
    tip = git.run(["rev-parse", "main"], checkout)
    local = ["fix/basic", "fix/bearer", "fix/refresh-token", "fix/zebra"]
    remote_only = ["release/basic", "release/bearer", "release/token", "release/zebra"]
    for name in local:
        git.run(["branch", name, "main"], checkout)
    for name in ["fix/refresh-token", "fix/zebra", *remote_only]:
        git.run(["update-ref", f"refs/remotes/origin/{name}", "main"], checkout)

    rows = branch_names(client, connected)

    assert set(rows) == {"main", *local, *remote_only}
    assert {(rows[name]["kind"], rows[name]["oid"]) for name in local} == {("local", tip)}
    assert {rows[name]["kind"] for name in remote_only} == {"remote_only"}
    assert [name for name in local if rows[name]["has_remote_counterpart"]] == ["fix/refresh-token", "fix/zebra"]


def test_created_branch_is_local_only_and_deletable(client, connected):
    created = client.post(f"/api/v1/projects/{connected['project_id']}/git/branches", json={"name": "topic/one", "source_branch": "main"})

    assert created.status_code == 200
    assert created.json() == {"ok": True, "branch": "topic/one", "source_branch": "main", "published": False,
                              "workspace_created": True}
    again = client.post(f"/api/v1/projects/{connected['project_id']}/git/branches", json={"name": "topic/one", "source_branch": "main"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "branch_name_exists"
    from flowgate.delivery.gate.merge.finalize import target as merge_target
    base = delivery_gate.base_checkout(connected)
    tree = merge_target.merge_tree_dir(connected["project_id"], "topic/one")
    wdir = merge_target.marker_dir(connected["project_id"], "topic/one")
    # the merge folder is the branch's own source folder, beside the base checkout's
    assert tree == base.parent / "topic" / "one" and tree.is_dir()
    # its marker folder sits in the base repository's git common dir, never under src
    common = git.run(["rev-parse", "--path-format=absolute", "--git-common-dir"], base)
    assert wdir == Path(common) / "flowgate" / "merge_targets" / merge_target.workspace_key("topic/one")
    assert not (wdir / merge_target.OWNER_MARKER).exists()
    row = branch_names(client, connected)["topic/one"]
    assert row["kind"] == "local" and row["can_delete"] is True and row["has_remote_counterpart"] is False
    deleted = client.delete(f"/api/v1/projects/{connected['project_id']}/git/branches/topic/one")
    assert deleted.status_code == 200 and deleted.json()["deleted"] is True
    assert "topic/one" not in branch_names(client, connected)
    assert not tree.exists() and not wdir.exists()


@pytest.mark.parametrize("body, status, code", [
    ({"name": "main", "source_branch": "main"}, 409, "branch_reserved_name"),
    ({"name": "fg/flow.1", "source_branch": "main"}, 409, "branch_name_reserved_namespace"),
    ({"name": "bad..name", "source_branch": "main"}, 422, "branch_ref_format_invalid"),
    ({"name": "fresh", "source_branch": "nowhere"}, 404, "branch_source_not_found"),
])
def test_branch_create_refusals(client, connected, body, status, code):
    response = client.post(f"/api/v1/projects/{connected['project_id']}/git/branches", json=body)

    assert response.status_code == status
    assert response.json()["error"]["code"] == code


def test_fg_namespace_refusal_wins_even_when_the_name_is_the_configured_base(connected):
    from flowgate.delivery.gate.merge.branches.catalog import validate_new_branch_name
    from flowgate.infra.git.credentials import GitServiceError

    with pytest.raises(GitServiceError) as refused:
        validate_new_branch_name(connected["project_id"], delivery_gate.base_checkout(connected), "fg/flow.1",
                                 "fg/flow.1")

    assert (refused.value.status, refused.value.code) == (409, "branch_name_reserved_namespace")


def test_branch_create_with_an_unknown_field_fails_validation(client, connected):
    response = client.post(f"/api/v1/projects/{connected['project_id']}/git/branches",
                           json={"name": "x", "source_branch": "main", "push": True})

    assert response.status_code == 422


def test_branch_with_unmerged_commits_is_not_deleted(client, connected):
    project_id = connected["project_id"]
    assert client.post(f"/api/v1/projects/{project_id}/git/branches",
                       json={"name": "ahead", "source_branch": "main"}).status_code == 200
    from flowgate.delivery.gate.merge.finalize import target as merge_target
    tree = merge_target.merge_tree_dir(project_id, "ahead")
    (tree / "new.txt").write_text("new\n", encoding="utf-8")
    git.run(["add", "-A"], tree)
    git.run(["commit", "-m", "ahead"], tree)

    response = client.delete(f"/api/v1/projects/{project_id}/git/branches/ahead")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "branch_unmerged_commits"
    assert "ahead" in branch_names(client, connected)
    assert (tree / "new.txt").is_file()


def test_branch_is_not_deleted_while_its_dedicated_folder_cannot_be_removed(client, connected):
    project_id = connected["project_id"]
    assert client.post(f"/api/v1/projects/{project_id}/git/branches",
                       json={"name": "stuck", "source_branch": "main"}).status_code == 200
    from flowgate.delivery.gate.merge.finalize import target as merge_target
    wdir = merge_target.marker_dir(project_id, "stuck")
    tree = merge_target.merge_tree_dir(project_id, "stuck")
    # a stray file in the marker folder makes its rmdir fail after the tree is removed
    wdir.mkdir(parents=True)
    (wdir / "stray.txt").write_text("stray\n", encoding="utf-8")

    refused = client.delete(f"/api/v1/projects/{project_id}/git/branches/stuck")

    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "branch_workspace_cleanup_failed"
    assert "stuck" in branch_names(client, connected)
    assert wdir.exists()

    (wdir / "stray.txt").unlink()
    deleted = client.delete(f"/api/v1/projects/{project_id}/git/branches/stuck")

    assert deleted.status_code == 200 and deleted.json()["deleted"] is True
    assert "stuck" not in branch_names(client, connected)
    assert not tree.exists() and not wdir.exists()


def test_branch_named_after_a_deleted_branch_folder_gets_its_worktree(client, connected):
    project_id = connected["project_id"]
    from flowgate.delivery.gate.merge.finalize import target as merge_target
    assert client.post(f"/api/v1/projects/{project_id}/git/branches",
                       json={"name": "topic/one", "source_branch": "main"}).status_code == 200
    assert client.delete(f"/api/v1/projects/{project_id}/git/branches/topic/one").status_code == 200
    tree = merge_target.merge_tree_dir(project_id, "topic")
    # deleting topic/one leaves its empty parent folder, which is exactly where topic's folder goes
    assert tree.is_dir() and not any(tree.iterdir())

    created = client.post(f"/api/v1/projects/{project_id}/git/branches", json={"name": "topic", "source_branch": "main"})

    assert created.status_code == 200 and created.json()["workspace_created"] is True
    assert git.run(["symbolic-ref", "HEAD"], tree) == "refs/heads/topic"


def test_branch_folder_that_is_not_its_worktree_is_kept_on_delete(client, connected):
    project_id = connected["project_id"]
    from flowgate.delivery.gate.merge.finalize import target as merge_target
    git.run(["branch", "loose", "main"], delivery_gate.base_checkout(connected))
    tree = merge_target.merge_tree_dir(project_id, "loose")
    tree.mkdir(parents=True)
    (tree / "keep.txt").write_text("keep\n", encoding="utf-8")

    refused = client.delete(f"/api/v1/projects/{project_id}/git/branches/loose")

    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "branch_workspace_path_conflict"
    assert "loose" in branch_names(client, connected)
    assert (tree / "keep.txt").read_text(encoding="utf-8") == "keep\n"


def test_detached_folder_that_is_a_link_is_refused(connected, tmp_path):
    project_id = connected["project_id"]
    from flowgate.delivery.gate.merge.finalize import target as merge_target
    from flowgate.infra.git.credentials import GitServiceError
    wdir = merge_target.marker_dir(project_id, "main")
    wdir.mkdir(parents=True)
    (tmp_path / "outside.txt").write_text("outside\n", encoding="utf-8")
    (wdir / merge_target.DETACHED_TREE).symlink_to(tmp_path, target_is_directory=True)

    with pytest.raises(GitServiceError) as refused:
        merge_target.merge_tree_dir(project_id, "main", detached=True)

    assert (refused.value.status, refused.value.code) == (422, "invalid_request")
    assert (tmp_path / "outside.txt").is_file()


def test_deleting_the_base_branch_is_refused(client, connected):
    response = client.delete(f"/api/v1/projects/{connected['project_id']}/git/branches/main")

    assert response.status_code == 409 and response.json()["error"]["code"] == "branch_is_base"
    assert "main" in branch_names(client, connected)


def test_remote_branch_is_imported_as_a_local_branch(client, connected, remote):
    push_remote_commit(remote, branch="release")
    assert client.post(f"/api/v1/projects/{connected['project_id']}/git/fetch-refs").status_code == 200
    assert branch_names(client, connected)["release"]["kind"] == "remote_only"

    response = client.post(f"/api/v1/projects/{connected['project_id']}/git/branches/import",
                           json={"name": "release"})

    assert response.status_code == 200
    assert branch_names(client, connected)["release"]["kind"] == "local"


def test_branch_import_refusals(client, connected):
    invalid = client.post(f"/api/v1/projects/{connected['project_id']}/git/branches/import", json={"name": "bad..name"})
    missing = client.post(f"/api/v1/projects/{connected['project_id']}/git/branches/import", json={"name": "never-pushed"})

    assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "branch_ref_format_invalid"
    assert missing.status_code == 409 and missing.json()["error"]["code"] == "branch_import_failed"
    assert client.post(f"/api/v1/projects/{connected['project_id']}/git/branches/import", json={}).status_code == 422


def test_default_target_is_set_and_cleared(client, connected):
    project_id = connected["project_id"]
    assert client.post(f"/api/v1/projects/{project_id}/git/branches",
                       json={"name": "develop", "source_branch": "main"}).status_code == 200

    chosen = client.put(f"/api/v1/projects/{project_id}/git/branches/default-target", json={"branch": "develop"})

    assert chosen.status_code == 200 and chosen.json()["default_merge_target"] == "develop"
    assert client.get(f"/api/v1/projects/{project_id}/git/branches").json()["default_merge_target"] == "develop"
    cleared = client.put(f"/api/v1/projects/{project_id}/git/branches/default-target", json={})
    assert cleared.status_code == 200 and cleared.json()["default_merge_target"] is None


def test_default_target_refusals(client, connected):
    unknown = client.put(f"/api/v1/projects/{connected['project_id']}/git/branches/default-target", json={"branch": "nowhere"})

    assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "merge_target_not_found"
    assert client.put(f"/api/v1/projects/{connected['project_id']}/git/branches/default-target", json={"branch": "x", "extra": 1}).status_code == 422


def test_local_branch_tree_and_blob_are_read_without_checkout(client, connected):
    project_id = connected["project_id"]

    tree = client.get(f"/api/v1/projects/{project_id}/git/branches/tree", params={"branch": "main"})
    blob = client.get(f"/api/v1/projects/{project_id}/git/branches/blob",
                      params={"branch": "main", "path": "shared.txt"})

    assert tree.status_code == 200
    data = tree.json()["data"]
    assert data["read_only"] is True and "README.md" in str(data["nodes"])
    assert blob.status_code == 200
    assert blob.json()["data"]["content"] == "base\n" and blob.json()["data"]["commit"] == data["commit"]


def test_local_branch_reads_refusals(client, connected):
    project_id = connected["project_id"]

    no_branch = client.get(f"/api/v1/projects/{project_id}/git/branches/tree", params={"branch": "nowhere"})
    no_file = client.get(f"/api/v1/projects/{project_id}/git/branches/blob",
                         params={"branch": "main", "path": "absent.txt"})
    bad_ref = client.get(f"/api/v1/projects/{project_id}/git/branches/blob",
                         params={"branch": "main", "path": "shared.txt", "ref": "abc"})

    assert no_branch.status_code == 404 and no_branch.json()["error"]["code"] == "branch_not_found"
    assert no_file.status_code == 404 and no_file.json()["error"]["code"] == "not_found"
    assert bad_ref.status_code == 400 and bad_ref.json()["error"]["code"] == "invalid_ref"
    assert client.get(f"/api/v1/projects/{project_id}/git/branches/tree").status_code == 422


def test_branch_routes_of_an_unconnected_project_are_refused(client, project):
    response = client.get(f"/api/v1/projects/{project['project_id']}/git/branches")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "invalid_state"


def test_branch_routes_refuse_a_user_without_a_project_role(outsider_client, project):
    base = f"/api/v1/projects/{project['project_id']}/git"

    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/branches").status_code == 403
    assert outsider_client.post(f"/api/v1/projects/{project['project_id']}/git/branches", json={"name": "a", "source_branch": "main"}).status_code == 403
    assert outsider_client.delete(f"/api/v1/projects/{project['project_id']}/git/branches/a").status_code == 403
    assert outsider_client.post(f"/api/v1/projects/{project['project_id']}/git/branches/import", json={"name": "a"}).status_code == 403
    assert outsider_client.put(f"/api/v1/projects/{project['project_id']}/git/branches/default-target", json={}).status_code == 403
    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/branches/tree", params={"branch": "main"}).status_code == 403
    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/branches/blob", params={"branch": "main", "path": "a"}).status_code == 403
    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/work-base-options").status_code == 403


def test_work_base_options_offer_the_base_branch(client, connected):
    response = client.get(f"/api/v1/projects/{connected['project_id']}/git/work-base-options")

    assert response.status_code == 200
    assert response.json()["can_import"] is True
    assert "main" in str(response.json())


def test_fetch_fast_forwards_the_base_checkout(client, connected, remote):
    pushed = push_remote_commit(remote)

    response = client.post(f"/api/v1/projects/{connected['project_id']}/git/fetch")

    assert response.status_code == 200
    result = response.json()["result"]
    assert result["advanced"] is True and result["behind_count"] == 0
    assert git.run(["rev-parse", "HEAD"], delivery_gate.base_checkout(connected)) == pushed


def test_fetch_refs_moves_only_the_remote_tracking_refs(client, connected, remote):
    push_remote_commit(remote)
    checkout = delivery_gate.base_checkout(connected)
    before = git.run(["rev-parse", "HEAD"], checkout)

    response = client.post(f"/api/v1/projects/{connected['project_id']}/git/fetch-refs", json={})

    assert response.status_code == 200
    assert response.json()["result"]["behind_count"] == 1
    assert git.run(["rev-parse", "HEAD"], checkout) == before


def test_fetch_routes_refusals(client, outsider_client, project, connected):
    assert outsider_client.post(f"/api/v1/projects/{project['project_id']}/git/fetch").status_code == 403
    assert outsider_client.post(f"/api/v1/projects/{project['project_id']}/git/fetch-refs").status_code == 403
    assert client.post(f"/api/v1/projects/{project['project_id']}/git/fetch-refs", json={"group_id": ["x"]}).status_code == 422
    unknown = client.post(f"/api/v1/projects/{project['project_id']}/git/fetch-refs", json={"group_id": "other.0001"})
    assert unknown.status_code == 404 and unknown.json() == {"detail": "Resource not found"}


def test_fetch_of_an_unconnected_project_is_refused(client, project):
    response = client.post(f"/api/v1/projects/{project['project_id']}/git/fetch")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "invalid_state"


def test_status_reports_the_connected_project(client, connected):
    response = client.get(f"/api/v1/projects/{connected['project_id']}/git/status")

    assert response.status_code == 200
    assert response.json()["ok"] is True


def test_status_and_push_refusals(client, outsider_client, project):
    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/status").status_code == 403
    assert outsider_client.post(f"/api/v1/projects/{project['project_id']}/git/push", json={}).status_code == 403
    assert client.post(f"/api/v1/projects/{project['project_id']}/git/push", json={"branch": ["main"]}).status_code == 422
    unconnected = client.post(f"/api/v1/projects/{project['project_id']}/git/push", json={})
    assert unconnected.status_code == 409 and unconnected.json()["ok"] is False


def base_commit(project, name, text):
    checkout = delivery_gate.base_checkout(project)
    (checkout / name).write_text(text, encoding="utf-8")
    git.run(["add", name], checkout)
    git.run(["commit", "-m", f"base {name}"], checkout)
    return git.run(["rev-parse", "HEAD"], checkout)


def test_push_publishes_the_base_branch_to_the_remote(client, worker, connected, remote):
    local = base_commit(connected, "local.txt", "local\n")

    response = client.post(f"/api/v1/projects/{connected['project_id']}/git/push", json={})

    assert response.status_code == 200, response.json()
    assert git.run(["rev-parse", "refs/heads/main"], remote.bare) == local


def test_push_after_the_remote_went_ahead_is_refused_as_a_conflict_and_changes_nothing(client, worker, connected, remote):
    theirs = delivery_gate.remote_commit(remote, "main", "theirs.txt", "theirs\n")
    base_commit(connected, "local.txt", "local\n")

    response = client.post(f"/api/v1/projects/{connected['project_id']}/git/push", json={})

    assert git.run(["rev-parse", "refs/heads/main"], remote.bare) == theirs
    assert response.status_code == 409, response.json()
    assert response.json()["ok"] is False


def test_push_of_a_branch_that_is_no_base_or_slot_is_refused(client, worker, connected):
    response = client.post(f"/api/v1/projects/{connected['project_id']}/git/push", json={"branch": "elsewhere"})

    assert response.status_code == 422, response.json()
    assert response.json()["error"]["code"] == "invalid_request"
