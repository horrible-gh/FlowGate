"""Project Git config, connection test and base provisioning routes."""
import socket

import pytest

from flowgate.infra.storage import temp_root
from testkit.fakes.temp_folders import no_default_temp  # noqa: F401 -- fixture
from testkit.seed import delivery_gate


def config_body(remote, **fields):
    return {"repo_url": delivery_gate.repo_url(remote), "enabled": True, **fields}


def test_config_of_an_unconnected_project_is_empty(client, project):
    response = client.get(f"/api/v1/projects/{project['project_id']}/git/config")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "configured": False, "config": None}


def test_saved_config_is_read_back_with_the_secret_masked(client, project, remote):
    saved = client.put(f"/api/v1/projects/{project['project_id']}/git/config",
                       json=config_body(remote, username="bot", secret="s3cret-token-value"))

    assert saved.status_code == 200
    read = client.get(f"/api/v1/projects/{project['project_id']}/git/config")
    assert read.status_code == 200
    config = read.json()["config"]
    assert config["repo_url"] == delivery_gate.repo_url(remote)
    assert config["has_secret"] is True and "s3cret-token-value" not in str(config)
    assert config["base_branch"] == "main" and config["default_finalize_action"] == "wait"
    assert config["enabled"] is True and config["tr_scope_stage"] == "observe"


def test_omitted_secret_is_kept_and_empty_secret_clears_it(client, project, remote):
    assert client.put(f"/api/v1/projects/{project['project_id']}/git/config", json=config_body(remote, secret="first-secret")).status_code == 200

    kept = client.put(f"/api/v1/projects/{project['project_id']}/git/config", json=config_body(remote, username="other"))
    cleared = client.put(f"/api/v1/projects/{project['project_id']}/git/config", json=config_body(remote, secret=""))

    assert kept.json()["config"]["has_secret"] is True
    assert cleared.json()["config"]["has_secret"] is False


def test_omitted_finalize_action_is_kept(client, project, remote):
    url = f"/api/v1/projects/{project['project_id']}/git/config"
    assert client.put(url, json=config_body(remote, default_finalize_action="merge")).status_code == 200

    kept = client.put(url, json=config_body(remote, username="other"))

    assert kept.status_code == 200
    assert kept.json()["config"]["default_finalize_action"] == "merge"


@pytest.mark.parametrize("fields", [
    {"repo_url": "not a url"},
    {"repo_url": "https://user:pw@example.test/repo.git"},
    {"provider": "svn"},
    {"default_finalize_action": "explode"},
    {"author_name": "Only Name"},
    {"author_name": "Bot", "author_email": "no-at-sign"},
    {"tr_scope_stage": "loud"},
])
def test_invalid_config_is_refused(client, project, remote, fields):
    response = client.put(f"/api/v1/projects/{project['project_id']}/git/config",
                          json=config_body(remote, **fields))

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"
    assert client.get(f"/api/v1/projects/{project['project_id']}/git/config").json()["configured"] is False


def test_config_without_repo_url_fails_validation(client, project):
    response = client.put(f"/api/v1/projects/{project['project_id']}/git/config", json={"enabled": True})

    assert response.status_code == 422


def test_config_of_a_missing_project_is_not_found(client, remote):
    response = client.put("/api/v1/projects/missing-project/git/config", json=config_body(remote))

    assert response.status_code == 404
    assert response.json() == {"detail": "Resource not found"}


def test_deleted_config_leaves_the_project_unconnected(client, project, remote):
    assert client.put(f"/api/v1/projects/{project['project_id']}/git/config", json=config_body(remote)).status_code == 200

    deleted = client.delete(f"/api/v1/projects/{project['project_id']}/git/config")

    assert deleted.status_code == 200 and deleted.json() == {"ok": True, "deleted": True}
    assert client.get(f"/api/v1/projects/{project['project_id']}/git/config").json()["configured"] is False


def test_config_routes_refuse_a_user_without_a_project_role(outsider_client, client, project, remote):
    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/config").status_code == 403
    assert outsider_client.put(f"/api/v1/projects/{project['project_id']}/git/config", json=config_body(remote)).status_code == 403
    assert outsider_client.delete(f"/api/v1/projects/{project['project_id']}/git/config").status_code == 403
    assert client.get(f"/api/v1/projects/{project['project_id']}/git/config").json()["configured"] is False


def test_config_routes_refuse_an_anonymous_caller(anonymous_client, project, remote):
    assert anonymous_client.get(f"/api/v1/projects/{project['project_id']}/git/config").status_code == 401
    assert anonymous_client.put(f"/api/v1/projects/{project['project_id']}/git/config", json=config_body(remote)).status_code == 401
    assert anonymous_client.delete(f"/api/v1/projects/{project['project_id']}/git/config").status_code == 401


def test_connection_test_reaches_the_repository(client, project, remote, storage_root, no_default_temp):
    # The storage sits in a broken checkout: git must not climb out of the temp folders and find it.
    (storage_root / ".git").write_text("gitdir: /no/such/folder\n")

    response = client.post(f"/api/v1/projects/{project['project_id']}/git/test-connection",
                           json={"repo_url": delivery_gate.repo_url(remote), "base_branch": "main"})

    assert response.status_code == 200
    result = response.json()["result"]
    assert result["reachable"] is True and result["base_branch_exists"] is True
    assert result["remote_default_branch"] == "main"
    assert list(temp_root.run_root().iterdir()) == []


def test_connection_test_without_a_temp_folder_is_a_failed_connection(client, project, remote, storage_root,
                                                                      no_default_temp):
    (storage_root / "runtime").write_text("a file in the way")

    response = client.post(f"/api/v1/projects/{project['project_id']}/git/test-connection",
                           json={"repo_url": delivery_gate.repo_url(remote), "base_branch": "main"})

    assert response.status_code == 200
    result = response.json()["result"]
    assert result["reachable"] is False and result["failure"]["code"] == "temp_folder_failed", result


def test_connection_test_of_a_closed_port_is_unreachable_whatever_the_address_holds(client, project, storage_root):
    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))  # bound but not listening: the port refuses every connection
        response = client.post(f"/api/v1/projects/{project['project_id']}/git/test-connection",
                               json={"repo_url": f"http://127.0.0.1:{closed.getsockname()[1]}/team403/repo.git"})

    assert response.status_code == 200
    result = response.json()["result"]
    assert result["failure"]["code"] == "unreachable", result
    assert result["reachable"] is False and result["authenticated"] is None


def test_connection_test_refusals(client, outsider_client, project, storage_root):
    assert outsider_client.post(f"/api/v1/projects/{project['project_id']}/git/test-connection", json={}).status_code == 403
    assert client.post(f"/api/v1/projects/{project['project_id']}/git/test-connection", json={"repo_url": ["not", "text"]}).status_code == 422
    not_configured = client.post(f"/api/v1/projects/{project['project_id']}/git/test-connection", json={})
    assert not_configured.status_code == 409
    assert not_configured.json()["error"]["code"] == "not_configured"


def test_provision_view_of_an_unconnected_project(client, project):
    response = client.get(f"/api/v1/projects/{project['project_id']}/git/provision")

    assert response.status_code == 200
    provision = response.json()["provision"]
    assert provision["configured"] is False and provision["base_checkout_exists"] is False


def test_manual_provision_clones_the_base_checkout(client, project, remote, storage_root):
    delivery_gate.connect_git(project, remote, provision=False)

    response = client.post(f"/api/v1/projects/{project['project_id']}/git/provision")

    assert response.status_code == 200
    result = response.json()["result"]
    assert result["provision"]["base_checkout_exists"] is True
    assert (delivery_gate.base_checkout(project) / "README.md").read_text(encoding="utf-8") == "hello\n"
    view = client.get(f"/api/v1/projects/{project['project_id']}/git/provision").json()["provision"]
    assert view["base_path_state"] == "checkout" and view["last_attempt"]["trigger"] == "manual"


def test_manual_provision_without_an_enabled_config_is_refused(client, project, storage_root):
    response = client.post(f"/api/v1/projects/{project['project_id']}/git/provision")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "not_enabled"


def test_provision_routes_refusals(client, outsider_client, anonymous_client, project):
    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/provision").status_code == 403
    assert outsider_client.post(f"/api/v1/projects/{project['project_id']}/git/provision").status_code == 403
    assert anonymous_client.post(f"/api/v1/projects/{project['project_id']}/git/provision").status_code == 401
    missing = client.get("/api/v1/projects/missing-project/git/provision")
    assert missing.status_code == 404 and missing.json() == {"detail": "Resource not found"}
