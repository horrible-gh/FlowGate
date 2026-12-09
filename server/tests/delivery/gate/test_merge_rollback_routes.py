"""Merge result rollback: GET previews the commits only the local target branch holds, POST puts it back on origin's tip."""
from testkit import git
from testkit.seed import delivery_gate


def commit_on_base(project, name):
    """A commit made on the base checkout's ``main`` that origin does not have; returns its sha."""
    base = delivery_gate.base_checkout(project)
    (base / name).write_text("local only\n", encoding="utf-8")
    git.run(["add", name], base)
    git.run(["commit", "-m", f"local {name}"], base)
    return git.run(["rev-parse", "HEAD"], base)


def test_rollback_routes_refuse_a_user_without_a_project_role(outsider_client, flow):
    preview = outsider_client.get(f"/api/v1/groups/{flow['group_id']}/git/merge-result/rollback")
    rollback = outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/merge-result/rollback",
                                    json={"expected_local_tip": "a" * 40})

    assert (preview.status_code, rollback.status_code) == (403, 403)


def test_rollback_routes_refuse_an_anonymous_caller(anonymous_client, flow):
    preview = anonymous_client.get(f"/api/v1/groups/{flow['group_id']}/git/merge-result/rollback")
    rollback = anonymous_client.post(f"/api/v1/groups/{flow['group_id']}/git/merge-result/rollback", json={})

    assert (preview.status_code, rollback.status_code) == (401, 401)


def test_rollback_of_a_flow_without_git_is_refused(client, flow):
    preview = client.get(f"/api/v1/groups/{flow['group_id']}/git/merge-result/rollback")
    rollback = client.post(f"/api/v1/groups/{flow['group_id']}/git/merge-result/rollback",
                           json={"expected_local_tip": "a" * 40})

    assert preview.status_code == 409
    assert preview.json()["error"]["code"] == "invalid_state"
    assert rollback.status_code == 409
    assert rollback.json()["error"]["code"] == "invalid_state"


def test_rollback_body_needs_the_full_tip_and_no_other_field(client, flow):
    missing = client.post(f"/api/v1/groups/{flow['group_id']}/git/merge-result/rollback", json={})
    short = client.post(f"/api/v1/groups/{flow['group_id']}/git/merge-result/rollback",
                        json={"expected_local_tip": "abc1234"})
    extra = client.post(f"/api/v1/groups/{flow['group_id']}/git/merge-result/rollback",
                        json={"expected_local_tip": "a" * 40, "force": True})

    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "invalid_request"
    assert short.status_code == 422
    assert short.json()["error"]["code"] == "invalid_request"
    assert extra.status_code == 422


def test_preview_of_a_target_that_is_not_ahead_has_nothing_to_roll_back(client, worktree_flow):
    response = client.get(f"/api/v1/groups/{worktree_flow['group_id']}/git/merge-result/rollback")

    assert response.status_code == 200, response.json()
    result = response.json()["result"]
    assert result["target_branch"] == "main" and result["is_project_base"] is True
    assert result["available"] is False and result["reason"] == "not_ahead"
    assert result["local_ahead_count"] == 0 and result["commits"] == []
    assert result["local_tip"] == result["remote_tip"]


def test_rollback_of_a_target_that_is_not_ahead_is_refused(client, worktree_flow):
    response = client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/merge-result/rollback",
                           json={"expected_local_tip": "a" * 40})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "rollback_unavailable"
    assert error["details"]["reason"] == "not_ahead"


def test_preview_lists_the_commit_only_the_local_target_holds(client, connected, worktree_flow):
    tip = commit_on_base(connected, "local.txt")

    response = client.get(f"/api/v1/groups/{worktree_flow['group_id']}/git/merge-result/rollback")

    assert response.status_code == 200, response.json()
    result = response.json()["result"]
    assert result["available"] is True and result["reason"] is None
    assert result["local_tip"] == tip and result["local_ahead_count"] == 1
    assert [(commit["sha"], commit["merge"]) for commit in result["commits"]] == [(tip, False)]
    assert result["flows"] == [] and result["absorbed_flows"] == []


def test_rollback_puts_the_local_target_back_on_origins_tip_and_keeps_the_old_tip(client, connected, worktree_flow):
    base = delivery_gate.base_checkout(connected)
    origin_tip = git.run(["rev-parse", "HEAD"], base)
    tip = commit_on_base(connected, "local.txt")

    response = client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/merge-result/rollback",
                           json={"expected_local_tip": tip})

    assert response.status_code == 200, response.json()
    result = response.json()["result"]
    assert result["local_tip"] == origin_tip and result["previous_local_tip"] == tip
    assert result["removed_count"] == 1 and result["rolled_back_merges"] == []
    assert result["backup_ref"].startswith("refs/flowgate/backup/")
    assert git.run(["rev-parse", "refs/heads/main"], base) == origin_tip
    assert git.run(["rev-parse", result["backup_ref"]], base) == tip
    assert not (base / "local.txt").exists()


def test_rollback_with_a_tip_that_moved_since_the_preview_is_refused(client, connected, worktree_flow):
    base = delivery_gate.base_checkout(connected)
    tip = commit_on_base(connected, "local.txt")

    response = client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/merge-result/rollback",
                           json={"expected_local_tip": "0" * 40})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "stale_target"
    assert error["details"]["local_tip"] == tip
    assert git.run(["rev-parse", "refs/heads/main"], base) == tip
