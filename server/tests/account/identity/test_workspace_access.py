"""Workspace project access (defaults and per-person exceptions) and the AI policy."""
import pytest

from testkit import seed


def access_of(detail) -> dict:
    return detail["access"]


def test_defaults_are_changed_with_the_previewed_revision(client, workspace_id, revision_of):
    body = {"member": "review"}
    revision = revision_of(client, "PUT", f"/api/v1/workspaces/{workspace_id}/access/defaults", body)

    response = client.put(f"/api/v1/workspaces/{workspace_id}/access/defaults", params={"revision": revision}, json=body)

    assert response.status_code == 200
    assert response.json()["revision"] == revision + 1
    assert access_of(client.get(f"/api/v1/workspaces/{workspace_id}").json())["defaults"]["member"] == "review"


@pytest.mark.parametrize("role", ["owner", "admin", "member"])
@pytest.mark.parametrize("level", ["admin", "dev", "review", "none"])
def test_every_role_and_level_is_stored_as_the_default_and_leaves_the_other_roles_alone(client, workspace_id, change, role, level):
    before = client.get(f"/api/v1/workspaces/{workspace_id}").json()["access"]["defaults"]

    change(client, "PUT", f"/api/v1/workspaces/{workspace_id}/access/defaults", {role: level})

    after = client.get(f"/api/v1/workspaces/{workspace_id}").json()["access"]["defaults"]
    assert after == {**before, role: level}


def test_a_default_that_opens_projects_gives_members_a_role_there(client, api_client, project, member, workspace_id, change):
    change(client, "PUT", f"/api/v1/workspaces/{workspace_id}/access/defaults", {"member": "dev"})

    response = api_client(member).get(f"/rbac/projects/{project['project_id']}/my-permissions")

    assert "project.document.read" in response.json()["permissions"]


def test_defaults_without_a_revision_are_a_conflict(client, workspace_id):
    response = client.put(f"/api/v1/workspaces/{workspace_id}/access/defaults", json={"member": "dev"})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "revision_conflict"}}


@pytest.mark.parametrize("body", [{"member": "superuser"}, {"guest": "dev"}], ids=["unknown-level", "unknown-role"])
def test_defaults_with_an_invalid_body_are_a_validation_error(client, workspace_id, body):
    response = client.put(f"/api/v1/workspaces/{workspace_id}/access/defaults", json=body)

    assert response.status_code == 422


def test_defaults_of_an_unknown_workspace_are_not_found(client):
    response = client.put("/api/v1/workspaces/no-such-workspace/access/defaults", params={"preview": "true"}, json={"member": "dev"})

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "workspace_not_found"}}


def test_defaults_are_refused_to_a_plain_member(api_client, user, member, workspace_id):
    response = api_client(user).put(f"/api/v1/workspaces/{workspace_id}/access/defaults", params={"preview": "true"}, json={"member": "admin"})

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "forbidden"}}


def test_an_exception_opens_one_project_for_one_member_and_default_clears_it(client, api_client, project, member, workspace_id, revision_of):
    body = {"project_id": project["project_id"], "user_id": member["user_id"], "access": "dev"}
    revision = revision_of(client, "PUT", f"/api/v1/workspaces/{workspace_id}/access/exceptions", body)

    response = client.put(f"/api/v1/workspaces/{workspace_id}/access/exceptions", params={"revision": revision}, json=body)
    opened = api_client(member).get(f"/rbac/projects/{project['project_id']}/my-permissions").json()["permissions"]
    cleared = client.put(f"/api/v1/workspaces/{workspace_id}/access/exceptions", params={"preview": "true"}, json={**body, "access": "default"})

    assert response.status_code == 200 and response.json()["revision"] == revision + 1
    assert "project.document.read" in opened
    assert cleared.status_code == 200


@pytest.mark.parametrize("level", ["admin", "dev", "review", "none"])
def test_an_exception_is_stored_per_project_and_person_then_cleared_by_default(client, project, member, workspace_id, change, level):
    path = f"/api/v1/workspaces/{workspace_id}/access/exceptions"
    entry = {"project_id": project["project_id"], "user_id": member["user_id"], "access": level}

    change(client, "PUT", path, entry)
    stored = client.get(f"/api/v1/workspaces/{workspace_id}").json()["access"]["exceptions"]
    change(client, "PUT", path, {**entry, "access": "default"})
    cleared = client.get(f"/api/v1/workspaces/{workspace_id}").json()["access"]["exceptions"]

    assert stored == [entry]
    assert cleared == []


def test_a_second_exception_for_the_same_person_and_project_replaces_the_first(client, project, member, workspace_id, change):
    path = f"/api/v1/workspaces/{workspace_id}/access/exceptions"
    entry = {"project_id": project["project_id"], "user_id": member["user_id"]}
    change(client, "PUT", path, {**entry, "access": "dev"})

    change(client, "PUT", path, {**entry, "access": "review"})

    assert client.get(f"/api/v1/workspaces/{workspace_id}").json()["access"]["exceptions"] == [{**entry, "access": "review"}]


def test_taking_a_member_out_drops_the_exceptions_they_had(client, project, member, workspace_id, change):
    entry = {"project_id": project["project_id"], "user_id": member["user_id"], "access": "dev"}
    change(client, "PUT", f"/api/v1/workspaces/{workspace_id}/access/exceptions", entry)

    change(client, "DELETE", f"/api/v1/workspaces/{workspace_id}/members/{member['user_id']}")

    assert client.get(f"/api/v1/workspaces/{workspace_id}").json()["access"]["exceptions"] == []


def test_an_exception_for_a_project_of_another_workspace_is_refused(client, member, workspace_id, admin_user):
    other = client.post("/api/v1/workspaces", json={"name": "Other Space"}).json()
    foreign = seed.projects.create_project(admin_user, workspace_id=other["workspace_id"])

    response = client.put(f"/api/v1/workspaces/{workspace_id}/access/exceptions", params={"preview": "true"},
                          json={"project_id": foreign["project_id"], "user_id": member["user_id"], "access": "dev"})

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "project_outside_workspace"}}


def test_an_exception_for_someone_outside_the_workspace_is_refused(client, project, user, workspace_id):
    response = client.put(f"/api/v1/workspaces/{workspace_id}/access/exceptions", params={"preview": "true"},
                          json={"project_id": project["project_id"], "user_id": user["user_id"], "access": "dev"})

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "member_not_found"}}


@pytest.mark.parametrize("changes", [{"access": "root"}, {"user_id": None}], ids=["unknown-level", "missing-user"])
def test_an_exception_with_an_invalid_body_is_a_validation_error(client, project, member, workspace_id, changes):
    body = {"project_id": project["project_id"], "user_id": member["user_id"], "access": "dev", **changes}

    response = client.put(f"/api/v1/workspaces/{workspace_id}/access/exceptions", json=body)

    assert response.status_code == 422


def test_an_exception_is_refused_to_a_plain_member(api_client, user, member, project, workspace_id):
    response = api_client(user).put(f"/api/v1/workspaces/{workspace_id}/access/exceptions", params={"preview": "true"},
                                    json={"project_id": project["project_id"], "user_id": user["user_id"], "access": "admin"})

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}


def test_the_policy_is_saved_and_shown_in_the_detail(client, workspace_id):
    response = client.put(f"/api/v1/workspaces/{workspace_id}/policy", json={"ai_mode": "allow", "project_create": "owner"})

    policy = response.json()["policy"]
    assert response.status_code == 200
    assert policy["ai_mode"] == "allow" and policy["project_create"] == "owner"


def test_a_policy_without_fields_changes_nothing(client, workspace_id):
    before = client.get(f"/api/v1/workspaces/{workspace_id}").json()["policy"]

    response = client.put(f"/api/v1/workspaces/{workspace_id}/policy", json={})

    assert response.status_code == 200
    assert response.json()["policy"] == before


@pytest.mark.parametrize("body", [{"ai_mode": "some"}, {"project_create": "nobody"}, {"other": 1}],
                         ids=["unknown-mode", "unknown-creator", "extra-field"])
def test_a_policy_with_an_invalid_body_is_a_validation_error(client, workspace_id, body):
    response = client.put(f"/api/v1/workspaces/{workspace_id}/policy", json=body)

    assert response.status_code == 422


def test_a_policy_of_an_unknown_workspace_is_not_found(client):
    response = client.put("/api/v1/workspaces/no-such-workspace/policy", json={"ai_mode": "all"})

    assert response.status_code == 404


def test_a_policy_is_refused_to_a_plain_member(api_client, user, member, workspace_id):
    response = api_client(user).put(f"/api/v1/workspaces/{workspace_id}/policy", json={"ai_mode": "allow"})

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "forbidden"}}


def test_policy_resources_list_the_registered_providers(client, workspace_id):
    provider = seed.providers.register_provider(name="Policy Provider")

    response = client.get(f"/api/v1/workspaces/{workspace_id}/policy/resources")

    body = response.json()
    assert response.status_code == 200
    assert provider["id"] in [row["resource_id"] for row in body["providers"]]
    assert body["agents"] == [] or all(row["resource_type"] == "agent" for row in body["agents"])


def test_policy_resources_are_refused_to_a_plain_member(api_client, user, member, workspace_id):
    response = api_client(user).get(f"/api/v1/workspaces/{workspace_id}/policy/resources")

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "forbidden"}}


def test_a_provider_is_allowed_and_revoked(client, workspace_id):
    provider = seed.providers.register_provider(name="Allowed Provider")

    allowed = client.post(f"/api/v1/workspaces/{workspace_id}/policy/allowlist", json={"resource_type": "provider", "resource_id": provider["id"]})
    revoked = client.delete(f"/api/v1/workspaces/{workspace_id}/policy/allowlist/provider/{provider['id']}")

    entries = allowed.json()["policy"]["allowlist"]
    assert allowed.status_code == 200
    assert [(row["resource_id"], row["name"], row["available"]) for row in entries] == [(provider["id"], "Allowed Provider", True)]
    assert revoked.status_code == 200 and revoked.json()["policy"]["allowlist"] == []


def test_allowing_an_unknown_resource_is_not_found(client, workspace_id):
    response = client.post(f"/api/v1/workspaces/{workspace_id}/policy/allowlist", json={"resource_type": "provider", "resource_id": "no-such-provider"})

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "resource_not_found"}}


@pytest.mark.parametrize("body", [{"resource_type": "model", "resource_id": "x"}, {"resource_type": "provider"}],
                         ids=["unknown-type", "missing-id"])
def test_allowing_with_an_invalid_body_is_a_validation_error(client, workspace_id, body):
    response = client.post(f"/api/v1/workspaces/{workspace_id}/policy/allowlist", json=body)

    assert response.status_code == 422


def test_revoking_something_that_was_never_allowed_is_not_found(client, workspace_id):
    response = client.delete(f"/api/v1/workspaces/{workspace_id}/policy/allowlist/provider/never-allowed")

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "resource_not_found"}}


def test_allowlist_changes_are_refused_to_a_plain_member(api_client, user, member, workspace_id):
    allow = api_client(user).post(f"/api/v1/workspaces/{workspace_id}/policy/allowlist", json={"resource_type": "provider", "resource_id": "x"})
    revoke = api_client(user).delete(f"/api/v1/workspaces/{workspace_id}/policy/allowlist/provider/x")

    assert (allow.status_code, revoke.status_code) == (403, 403)
