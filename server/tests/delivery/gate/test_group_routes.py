"""Flow-level Git routes: finalize, work base, update from base, untracked recovery, manual merge and results."""
import threading

import pytest

from flowgate.ai.invoke.repository import group_ai_leases
from flowgate.delivery.gate.repository import git_concurrency
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.infra.db import connection
from flowgate.infra.git.locks import manager
from testkit import git, wait
from testkit.seed import ai_invoke


def test_flow_routes_refuse_a_user_without_a_project_role(outsider_client, flow):
    base = f"/api/v1/groups/{flow['group_id']}/git"

    assert outsider_client.get(f"/api/v1/groups/{flow['group_id']}/git/finalize").status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/finalize", json={}).status_code == 403
    assert outsider_client.get(f"/api/v1/groups/{flow['group_id']}/git/finalize-target").status_code == 403
    assert outsider_client.get(f"/api/v1/groups/{flow['group_id']}/git/work-base").status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/work-base/confirm", json={"work_base_sha": "a" * 40}).status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/update-from-base").status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/worktree/update-from-base").status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/worktree/reconstruct").status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/untracked-commit", json={}).status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/untracked-revert", json={}).status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/untracked-remove", json={}).status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/unmerge", json={"merge_commit": "a" * 40}).status_code == 403
    assert outsider_client.get(f"/api/v1/groups/{flow['group_id']}/git/manual-merge").status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/manual-merge", json={}).status_code == 403
    assert outsider_client.get(f"/api/v1/groups/{flow['group_id']}/git/merge-result").status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/merge-result/push", json={}).status_code == 403
    assert outsider_client.get(f"/api/v1/groups/{flow['group_id']}/git/worktree/status").status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/worktree/stage", json={"all": True}).status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/worktree/unstage", json={"all": True}).status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/worktree/commit", json={"message": "m"}).status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/worktree/revert", json={"paths": ["a"]}).status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/worktree/remove", json={"paths": ["a"]}).status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/worktree/commit-message/suggest", json={}).status_code == 403
    assert outsider_client.get(f"/api/v1/groups/{flow['group_id']}/git/execution").status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/execution", json={"scope": "commit", "request_id": "r"}).status_code == 403


def test_flow_routes_refuse_an_anonymous_caller(anonymous_client, flow):
    base = f"/api/v1/groups/{flow['group_id']}/git"

    assert anonymous_client.get(f"/api/v1/groups/{flow['group_id']}/git/finalize").status_code == 401
    assert anonymous_client.post(f"/api/v1/groups/{flow['group_id']}/git/update-from-base").status_code == 401
    assert anonymous_client.get(f"/api/v1/groups/{flow['group_id']}/git/worktree/status").status_code == 401


def test_finalize_state_of_a_flow_without_git_is_none(client, flow):
    response = client.get(f"/api/v1/groups/{flow['group_id']}/git/finalize")

    assert response.status_code == 200
    state = response.json()["state"]
    assert state["group_id"] == flow["group_id"] and state["status"] == "none"


def test_finalize_state_of_a_fresh_worktree(client, worktree_flow):
    response = client.get(f"/api/v1/groups/{worktree_flow['group_id']}/git/finalize")

    assert response.status_code == 200
    assert response.json()["state"]["approval_in_flight"] is False


def test_finalize_of_a_flow_without_git_is_refused(client, flow):
    response = client.post(f"/api/v1/groups/{flow['group_id']}/git/finalize", json={"action": "merge"})

    assert response.status_code in (404, 409)
    assert response.json()["ok"] is False


def test_finalize_target_preview_defaults_to_the_base_branch(client, worktree_flow):
    response = client.get(f"/api/v1/groups/{worktree_flow['group_id']}/git/finalize-target")

    assert response.status_code == 200
    assert response.json()["preview"]["target_branch"] == "main"


def test_work_base_of_a_fresh_worktree_is_the_base_branch(client, worktree_flow):
    response = client.get(f"/api/v1/groups/{worktree_flow['group_id']}/git/work-base")

    assert response.status_code == 200
    body = response.json()
    assert body["group_id"] == worktree_flow["group_id"] and body["work_base_ref"] == "main"


def test_work_base_confirm_refusals(client, flow):
    assert client.post(f"/api/v1/groups/{flow['group_id']}/git/work-base/confirm", json={}).status_code == 422
    unknown = client.post(f"/api/v1/groups/{flow['group_id']}/git/work-base/confirm", json={"work_base_sha": "0" * 40})
    assert unknown.status_code in (404, 409, 422) and unknown.json()["ok"] is False


def test_work_base_backfill_is_for_administrators(client, outsider_client, project):
    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/work-base-backfill").status_code == 403
    assert outsider_client.post(f"/api/v1/projects/{project['project_id']}/git/work-base-backfill").status_code == 403
    preview = client.get(f"/api/v1/projects/{project['project_id']}/git/work-base-backfill")
    assert preview.status_code == 200 and preview.json()["ok"] is True
    applied = client.post(f"/api/v1/projects/{project['project_id']}/git/work-base-backfill")
    assert applied.status_code == 200 and applied.json()["ok"] is True


def test_update_from_base_brings_a_new_base_commit_into_the_worktree(client, worktree_flow, remote):
    (remote.seed / "upstream.txt").write_text("upstream\n", encoding="utf-8")
    remote.git("add", "-A")
    remote.git("commit", "-m", "upstream")
    remote.git("push", "origin", "main")
    assert client.post(f"/api/v1/projects/{worktree_flow['project_id']}/git/fetch").status_code == 200

    response = client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/worktree/update-from-base")

    assert response.status_code == 200, response.json()
    assert (worktree_flow["path"] / "upstream.txt").read_text(encoding="utf-8") == "upstream\n"


def updated_beside_a_held_guard(client, flow, meanwhile):
    """The answers to an update from base asked for while another thread holds the Flow guard: ``meanwhile(answers)``
    runs once the update has the group's Git lock, and the guard is let go after it."""
    flow_id, held, release, answers = flow["group_id"], threading.Event(), threading.Event(), []
    git_lock = manager.lock_key("G", flow["project_id"], flow_id)

    def hold():                                 # past its commit the guard still holds the Flow, and no database lock
        connection.after_commit(lambda: (held.set(), release.wait(20)))

    def update():
        answers.append(client.post(f"/api/v1/groups/{flow_id}/git/worktree/update-from-base"))

    holder = threading.Thread(target=with_flow_guard, args=(flow_id, hold))
    updater = threading.Thread(target=update)
    holder.start()
    try:
        assert held.wait(5)
        updater.start()
        wait.until(lambda: git_concurrency.get_resource_lock(git_lock), timeout=10,
                   message="the update never took the group's Git lock")
        meanwhile(answers)
    finally:
        release.set()
        holder.join(10)
    updater.join(20)
    return answers


def test_update_from_base_waits_for_the_flow_guard_before_it_takes_the_lease(client, worktree_flow):
    flow_id = worktree_flow["group_id"]

    answers = updated_beside_a_held_guard(
        client, worktree_flow, lambda told: wait.never(lambda: told or group_ai_leases.get_active(flow_id)))

    assert [answer.status_code for answer in answers] == [200], [answer.json() for answer in answers]
    assert group_ai_leases.get_active(flow_id) is None


def test_update_from_base_goes_on_waiting_for_a_guard_not_given_in_time(client, worktree_flow, short_flow_guard_wait):
    flow_id = worktree_flow["group_id"]

    answers = updated_beside_a_held_guard(
        client, worktree_flow,
        lambda told: wait.never(lambda: told or group_ai_leases.get_active(flow_id), duration=0.5))

    assert [answer.status_code for answer in answers] == [200], [answer.json() for answer in answers]
    assert group_ai_leases.get_active(flow_id) is None


def test_update_from_base_waiting_for_the_guard_is_refused_by_a_lease_taken_meanwhile(
        client, worktree_flow, admin_user, short_flow_guard_wait):
    def another_takes_the_lease(answers):
        wait.never(lambda: answers)             # the guard alone refuses nothing
        ai_invoke.hold_lease(worktree_flow, admin_user)
        wait.until(lambda: answers, timeout=10, message="the update did not see the lease")

    answers = updated_beside_a_held_guard(client, worktree_flow, another_takes_the_lease)

    assert [(answer.status_code, answer.json()["error"]["code"]) for answer in answers] == [(409, "group_lease_active")]


def test_update_from_base_of_a_flow_without_git_is_refused(client, flow):
    plain = client.post(f"/api/v1/groups/{flow['group_id']}/git/update-from-base")
    clean = client.post(f"/api/v1/groups/{flow['group_id']}/git/worktree/update-from-base")
    rebuilt = client.post(f"/api/v1/groups/{flow['group_id']}/git/worktree/reconstruct")

    assert plain.status_code == 409, plain.json()
    assert plain.json()["ok"] is False
    assert clean.status_code == 409, clean.json()
    assert clean.json()["ok"] is False
    assert rebuilt.status_code == 409, rebuilt.json()
    assert rebuilt.json()["ok"] is False


@pytest.mark.parametrize("action", ["commit", "revert", "remove"])
def test_untracked_recovery_without_files_is_refused(client, worktree_flow, action):
    response = client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/untracked-{action}", json={"files": []})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_untracked_recovery_body_is_validated(client, flow):
    assert client.post(f"/api/v1/groups/{flow['group_id']}/git/untracked-commit", json={"files": "a"}).status_code == 422
    assert client.post(f"/api/v1/groups/{flow['group_id']}/git/untracked-revert", json={"files": 1}).status_code == 422
    assert client.post(f"/api/v1/groups/{flow['group_id']}/git/untracked-remove", json={"files": {}}).status_code == 422


def test_unmerge_refusals(client, worktree_flow):
    path = f"/api/v1/groups/{worktree_flow['group_id']}/git/unmerge"

    assert client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/unmerge", json={}).status_code == 422
    head = git.run(["rev-parse", "HEAD"], worktree_flow["path"])
    not_a_merge = client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/unmerge", json={"merge_commit": head})
    assert not_a_merge.status_code == 409 and not_a_merge.json()["error"]["code"] == "invalid_state"


def test_manual_merge_preview_and_refusals(client, worktree_flow):
    preview = client.get(f"/api/v1/groups/{worktree_flow['group_id']}/git/manual-merge")

    assert preview.status_code == 200 and preview.json()["ok"] is True
    assert client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/manual-merge", json={"push": "yes"}).status_code == 422
    assert client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/manual-merge", json={"target_branch": "main", "other": 1}).status_code == 422


def test_merge_result_of_a_fresh_worktree(client, worktree_flow):
    response = client.get(f"/api/v1/groups/{worktree_flow['group_id']}/git/merge-result")

    assert response.status_code == 200 and response.json()["ok"] is True
    assert client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/merge-result/push", json={"merge_id": "1"}).status_code == 422
    nothing = client.post(f"/api/v1/groups/{worktree_flow['group_id']}/git/merge-result/push", json={})
    assert nothing.status_code == 422 and nothing.json()["error"]["code"] == "invalid_request"
