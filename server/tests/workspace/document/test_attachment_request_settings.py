"""Limits of AI attachment requests: system defaults, project overrides and the effective view."""
import pytest

from testkit import seed


@pytest.fixture
def outsider_client(api_client, outsider):
    return api_client(outsider)


def test_system_settings_show_the_defaults_and_bounds(client):
    response = client.get("/api/v1/settings/attachment-requests")

    assert response.status_code == 200
    body = response.json()
    assert body["stored"] == {} and body["values"] == body["defaults"]
    assert body["values"]["max_pending_per_target"] == 10
    assert body["bounds"]["max_pending_per_target"] == {"default": 10, "min": 1, "max": 50}


def test_the_file_size_ceiling_and_default_follow_the_upload_limit_setting(client):
    from flowgate.account.settings.repository import system_settings

    mib = 1048576
    system_settings.set_value("attach_upload_max_mb", "50", "integer")
    assert client.put("/api/v1/settings/attachment-requests",
                      json={"values": {"max_file_bytes": 40 * mib}}).status_code == 200
    system_settings.set_value("attach_upload_max_mb", "5", "integer")

    body = client.get("/api/v1/settings/attachment-requests").json()

    assert body["defaults"]["max_file_bytes"] == 5 * mib
    assert body["bounds"]["max_file_bytes"] == {"default": 5 * mib, "min": 1, "max": 5 * mib}
    assert body["stored"]["max_file_bytes"] == 5 * mib and body["values"]["max_file_bytes"] == 5 * mib
    refused = client.put("/api/v1/settings/attachment-requests", json={"values": {"max_file_bytes": 6 * mib}})
    assert refused.status_code == 422


def test_system_settings_are_for_administrators_only(outsider_client):
    response = outsider_client.get("/api/v1/settings/attachment-requests")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "attachment_request_forbidden"


def test_system_settings_need_a_signed_in_user(api_client):
    assert api_client().get("/api/v1/settings/attachment-requests").status_code == 401


def test_saving_system_settings_keeps_only_the_given_keys(client):
    response = client.put("/api/v1/settings/attachment-requests",
                          json={"values": {"max_pending_per_target": 3, "blocked_extensions": [".EXE", "bat"]}})

    assert response.status_code == 200
    body = response.json()
    assert body["stored"] == {"blocked_extensions": ["exe", "bat"], "max_pending_per_target": 3}
    assert body["values"]["max_requests_per_run"] == 20
    assert client.get("/api/v1/settings/attachment-requests").json()["stored"]["max_pending_per_target"] == 3


def test_saving_system_settings_is_for_administrators_only(outsider_client):
    response = outsider_client.put("/api/v1/settings/attachment-requests", json={"values": {}})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "attachment_request_forbidden"


@pytest.mark.parametrize("values, field", [
    ({"max_pending_per_target": 51}, "max_pending_per_target"),
    ({"max_pending_per_target": "3"}, "max_pending_per_target"),
    ({"no_such_key": 1}, "no_such_key"),
    ({"blocked_extensions": ["a/b"]}, "blocked_extensions"),
    (None, "values"),
])
def test_saving_an_unusable_system_setting_is_refused(client, values, field):
    response = client.put("/api/v1/settings/attachment-requests", json={"values": values})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "attachment_request_settings_invalid" and error["details"] == {"field": field}


def test_project_settings_inherit_the_system_values(client, flow):
    client.put("/api/v1/settings/attachment-requests", json={"values": {"request_retention_days": 3}})

    response = client.get(f"/api/v1/projects/{flow['project_id']}/attachment-request-settings")

    assert response.status_code == 200
    body = response.json()
    assert body["project_id"] == flow["project_id"] and body["overrides"] == {}
    assert body["inherited"]["request_retention_days"] == 3 and body["effective"]["request_retention_days"] == 3
    assert body["sources"]["request_retention_days"] == "system"


def test_project_settings_are_for_administrators_only(outsider_client, flow):
    response = outsider_client.get(f"/api/v1/projects/{flow['project_id']}/attachment-request-settings")

    assert response.status_code == 403


def test_project_settings_of_an_unknown_project_are_not_found(client):
    response = client.get("/api/v1/projects/no-such-project/attachment-request-settings")

    assert response.status_code == 404, response.json()


def test_a_project_override_wins_and_a_null_returns_to_inheritance(client, flow):
    path = f"/api/v1/projects/{flow['project_id']}/attachment-request-settings"

    saved = client.put(path, json={"overrides": {"max_file_bytes": 1024, "backup_retention_days": 2}})
    cleared = client.put(path, json={"overrides": {"max_file_bytes": 1024, "backup_retention_days": None}})

    assert saved.status_code == 200 and saved.json()["overrides"] == {"backup_retention_days": 2, "max_file_bytes": 1024}
    assert cleared.status_code == 200
    body = cleared.json()
    assert body["overrides"] == {"max_file_bytes": 1024}
    assert body["sources"]["max_file_bytes"] == "project" and body["sources"]["backup_retention_days"] == "default"


def test_saving_project_settings_is_for_administrators_only(outsider_client, flow):
    response = outsider_client.put(f"/api/v1/projects/{flow['project_id']}/attachment-request-settings",
                                   json={"overrides": {}})

    assert response.status_code == 403


def test_saving_an_unusable_project_override_is_refused(client, flow):
    response = client.put(f"/api/v1/projects/{flow['project_id']}/attachment-request-settings",
                          json={"overrides": {"request_retention_days": 0}})

    assert response.status_code == 422
    assert response.json()["error"]["details"] == {"field": "request_retention_days"}


def test_saving_settings_of_an_unknown_project_is_not_found(client):
    response = client.put("/api/v1/projects/no-such-project/attachment-request-settings", json={"overrides": {}})

    assert response.status_code == 404, response.json()


def test_limits_resolve_each_key_with_its_source(client, flow):
    client.put("/api/v1/settings/attachment-requests", json={"values": {"max_requests_per_run": 5}})
    client.put(f"/api/v1/projects/{flow['project_id']}/attachment-request-settings",
               json={"overrides": {"max_pending_per_target": 2}})

    response = client.get("/api/v1/attachment-requests/limits", params={"project_id": flow["project_id"]})

    assert response.status_code == 200
    body = response.json()
    assert body["project_id"] == flow["project_id"]
    assert body["values"]["max_requests_per_run"] == 5 and body["sources"]["max_requests_per_run"] == "system"
    assert body["values"]["max_pending_per_target"] == 2 and body["sources"]["max_pending_per_target"] == "project"
    assert body["sources"]["request_retention_days"] == "default"


def test_limits_need_read_access_to_the_project(api_client, flow):
    member = seed.users.create_user(project_roles=[{"project_id": flow["project_id"], "role_id": "role_viewer"}])
    path = "/api/v1/attachment-requests/limits"

    assert api_client(member).get(path, params={"project_id": flow["project_id"]}).status_code == 200
    denied = api_client(seed.users.create_user()).get(path, params={"project_id": flow["project_id"]})
    assert denied.status_code == 403, denied.json()


def test_limits_without_a_project_are_an_input_error(client):
    assert client.get("/api/v1/attachment-requests/limits").status_code == 422
