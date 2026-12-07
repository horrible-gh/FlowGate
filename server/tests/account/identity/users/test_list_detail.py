"""User administration routes under /api/v1/users: the list and one user's detail."""
import pytest

from testkit import seed


def test_administrator_lists_every_user_without_secrets(client, user):
    response = client.get("/api/v1/users")

    body = response.json()
    assert response.status_code == 200
    assert body["total"] >= 2 and body["page"] == 1
    listed = {item["user_id"]: item for item in body["items"]}
    assert user["user_id"] in listed
    assert "password" not in listed[user["user_id"]] and "totp_secret" not in listed[user["user_id"]]


def test_list_filters_by_search_role_and_activity(client, user):
    by_name = client.get("/api/v1/users", params={"search": user["username"]}).json()
    admins = client.get("/api/v1/users", params={"role": "role_admin"}).json()
    client.patch(f"/api/v1/users/{user['user_id']}", json={"is_active": 0})
    inactive = client.get("/api/v1/users", params={"is_active": 0}).json()

    assert [item["user_id"] for item in by_name["items"]] == [user["user_id"]]
    assert admins["items"] and all(item["is_admin"] for item in admins["items"])
    assert user["user_id"] in [item["user_id"] for item in inactive["items"]]
    assert {item["is_active"] for item in inactive["items"]} == {0}


def test_list_is_paged(client, user):
    first = client.get("/api/v1/users", params={"per_page": 1, "page": 1}).json()
    second = client.get("/api/v1/users", params={"per_page": 1, "page": 2}).json()

    assert len(first["items"]) == len(second["items"]) == 1
    assert first["items"][0]["user_id"] != second["items"][0]["user_id"]
    assert first["total"] == second["total"] >= 2


@pytest.mark.parametrize("params", [{"page": 0}, {"per_page": 0}, {"per_page": 101}])
def test_list_with_an_invalid_page_is_a_validation_error(client, params):
    response = client.get("/api/v1/users", params=params)

    assert response.status_code == 422


def test_a_member_without_system_rights_sees_only_people_of_their_projects(user_client, api_client, project):
    colleague = seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_developer"}])
    teammate = seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_developer"}])
    outsider = seed.users.create_user()

    own = user_client.get("/api/v1/users").json()
    shared = api_client(colleague).get("/api/v1/users").json()

    assert own["total"] == 0 and own["items"] == []
    assert {item["user_id"] for item in shared["items"]} == {colleague["user_id"], teammate["user_id"]}
    assert outsider["user_id"] not in {item["user_id"] for item in shared["items"]}


def test_list_without_a_session_is_refused(anon_client):
    response = anon_client.get("/api/v1/users")

    assert response.status_code == 401


def test_detail_returns_the_user_without_secrets(client, user):
    response = client.get(f"/api/v1/users/{user['user_id']}")

    body = response.json()
    assert response.status_code == 200
    assert body["username"] == user["username"]
    assert "password" not in body and "totp_secret" not in body


def test_detail_of_a_missing_user_is_not_found(client):
    response = client.get("/api/v1/users/no-such-user")

    assert response.status_code == 404
    assert response.json() == {"detail": "User not found"}


def test_detail_is_refused_for_a_member_without_system_rights(user_client, admin_user):
    response = user_client.get(f"/api/v1/users/{admin_user['user_id']}")

    assert response.status_code == 403
