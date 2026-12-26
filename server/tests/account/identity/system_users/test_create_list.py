"""System > Users: the list, one user's detail and creation (invitation, temporary password or OS account)."""
import pytest

from testkit import seed

NEW = {"name": "New Person", "email": "new.person@example.test"}


def create(client, **changes) -> dict:
    response = client.post("/api/v1/system/users", json={**NEW, **changes})
    assert response.status_code == 201, response.text
    return response.json()


def user_total(client) -> int:
    return client.get("/api/v1/system/users").json()["summary"]["total"]


def test_list_shows_every_user_with_state_and_a_summary(client, user, admin_user):
    response = client.get("/api/v1/system/users")

    body = response.json()
    states = {row["user_id"]: row["state"] for row in body["users"]}
    assert response.status_code == 200
    assert states[user["user_id"]] == "active" and states[admin_user["user_id"]] == "active"
    assert body["summary"]["total"] == len(body["users"]) and body["summary"]["admins"] >= 1
    assert "u-system" not in states


@pytest.mark.parametrize("kind,status", [("member", 403), ("project-admin", 403), ("anonymous", 401), ("garbage-token", 401)])
def test_every_user_route_is_refused_and_changes_nothing(client, api_client, project, kind, status):
    target = seed.users.create_user()
    actor_client = {"member": lambda: api_client(seed.users.create_user()),
             "project-admin": lambda: api_client(seed.users.create_user(
                 project_roles=[{"project_id": project["project_id"], "role_id": "role_admin"}])),
             "anonymous": lambda: api_client(),
             "garbage-token": lambda: api_client(token="not-a-token")}[kind]()
    before = client.get("/api/v1/system/users").json()
    uid = target["user_id"]

    responses = [actor_client.get("/api/v1/system/users"), actor_client.get(f"/api/v1/system/users/{uid}"),
                 actor_client.post("/api/v1/system/users", json=NEW), actor_client.put(f"/api/v1/system/users/{uid}/admin", json={"is_admin": True}),
                 actor_client.post(f"/api/v1/system/users/{uid}/disable"), actor_client.post(f"/api/v1/system/users/{uid}/enable"),
                 actor_client.post(f"/api/v1/system/users/{uid}/invite"), actor_client.post(f"/api/v1/system/users/{uid}/password-reset"),
                 actor_client.post(f"/api/v1/system/users/{uid}/tfa-reset")]

    assert [response.status_code for response in responses] == [status] * 9
    assert client.get("/api/v1/system/users").json() == before


def test_detail_shows_the_user_with_workspaces_and_access(client, user, member):
    response = client.get(f"/api/v1/system/users/{user['user_id']}")

    body = response.json()
    assert response.status_code == 200
    assert body["username"] == user["username"] and body["tfa_enabled"] is False
    assert [row["role"] for row in body["workspaces"]] == ["member"]
    assert "projects" in body


def test_detail_of_an_unknown_user_is_not_found(client):
    response = client.get("/api/v1/system/users/no-such-user")

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "user_not_found"}}


def test_create_with_an_invitation_returns_a_one_time_link(client):
    body = create(client)

    assert body["user"]["state"] == "invited" and body["user"]["username"] == "New Person"
    assert body["invite_path"].startswith("/login?invite=") and body["invite_expires_at"]
    assert body["user"]["workspaces"] == [] and "temp_password" not in body


def test_create_with_a_temporary_password_returns_it(client, anon_client):
    body = create(client, start="password")

    assert body["temp_password"] and "invite_path" not in body
    assert anon_client.post("/auth/login", json={"username": "New Person", "password": body["temp_password"]}).status_code == 200


def test_create_can_add_the_person_to_a_workspace_and_make_them_an_administrator(client, workspace_id):
    body = create(client, workspace_id=workspace_id, is_admin=True)

    assert body["user"]["is_admin"] is True
    assert [row["workspace_id"] for row in body["user"]["workspaces"]] == [workspace_id]


def test_create_of_an_os_account_needs_no_email_or_password(client):
    body = create(client, name="Os Person", auth_source="os", username="osperson", email=None)

    assert body["user"]["auth_source"] == "os" and body["user"]["username"] == "osperson"
    assert "invite_path" not in body and "temp_password" not in body


@pytest.mark.parametrize("changes,code", [
    ({"name": "   "}, "name_required"),
    ({"name": "n" * 101}, "name_too_long"),
    ({"email": "not-an-email"}, "email_invalid"),
    ({"workspace_id": "no-such-workspace"}, "workspace_invalid"),
])
def test_create_with_an_unusable_value_is_refused_and_creates_nobody(client, changes, code):
    before = user_total(client)

    response = client.post("/api/v1/system/users", json={**NEW, **changes})

    assert response.status_code == 422
    assert response.json() == {"detail": {"code": code}}
    assert user_total(client) == before


def test_create_with_an_unusable_os_name_is_refused(client):
    response = client.post("/api/v1/system/users", json={"name": "Os Person", "auth_source": "os", "username": "bad name"})

    assert response.status_code == 422
    assert response.json() == {"detail": {"code": "invalid_os_username"}}


def test_create_with_a_taken_name_or_address_is_a_conflict_and_creates_nobody(client, user):
    before = user_total(client)

    same_name = client.post("/api/v1/system/users", json={**NEW, "name": user["username"]})
    same_email = client.post("/api/v1/system/users", json={**NEW, "email": f"{user['username']}@example.test"})

    assert same_name.status_code == 409 and same_name.json() == {"detail": {"code": "username_already_exists"}}
    assert same_email.status_code == 409 and same_email.json() == {"detail": {"code": "email_already_exists"}}
    assert user_total(client) == before


@pytest.mark.parametrize("taken,code", [
    ({"username": NEW["name"]}, "username_already_exists"),
    ({"email": NEW["email"]}, "email_already_exists"),
])
def test_create_of_a_user_somebody_else_made_meanwhile_is_a_conflict(client, user_made_meanwhile, taken, code):
    user_made_meanwhile(**taken)

    response = client.post("/api/v1/system/users", json=NEW)

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": code}}


@pytest.mark.parametrize("body", [
    {"email": "x@example.test"},
    {**NEW, "start": "magic"},
    {**NEW, "unknown": 1},
    {**NEW, "username": "local-with-username"},
    {"name": "Os Person", "auth_source": "os"},
    {"name": "Os Person", "auth_source": "os", "username": "osperson", "start": "invite"},
], ids=["no-name", "unknown-start", "extra-field", "local-with-username", "os-without-username", "os-with-start"])
def test_create_with_an_invalid_body_is_a_validation_error(client, body):
    response = client.post("/api/v1/system/users", json=body)

    assert response.status_code == 422
