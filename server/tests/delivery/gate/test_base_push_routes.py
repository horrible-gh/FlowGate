"""Status and push of a connected project's base branch."""
from testkit import git
from testkit.seed import delivery_gate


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
