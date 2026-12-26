"""User creation through POST /api/v1/users."""
import pytest

from testkit import seed

PASSWORD = "Created-Passw0rd!"


def new_user(**changes) -> dict:
    return {"username": "created.person", "email": "created.person@example.test", "password": PASSWORD, **changes}


def user_total(client) -> int:
    return client.get("/api/v1/users", params={"per_page": 1}).json()["total"]


def test_create_returns_the_user_and_the_person_can_sign_in(client, anon_client):
    response = client.post("/api/v1/users", json=new_user())

    body = response.json()
    assert response.status_code == 201
    assert body["username"] == "created.person" and body["is_active"] == 1 and body["is_admin"] == 0
    assert "password" not in body
    assert anon_client.post("/auth/login", json={"username": "created.person", "password": PASSWORD}).status_code == 200


def test_create_strips_the_username(client, anon_client):
    response = client.post("/api/v1/users", json=new_user(username="  padded.person  "))

    assert response.status_code == 201
    assert response.json()["username"] == "padded.person"
    assert anon_client.post("/auth/login", json={"username": "padded.person", "password": PASSWORD}).status_code == 200


@pytest.mark.parametrize("role_id,is_admin", [("role_admin", 1), ("role_manager", 0), ("role_worker", 0), ("role_viewer", 0)])
def test_create_stores_the_system_role_and_the_project_role(client, project, role_id, is_admin):
    username = f"made.{role_id}"
    body = new_user(username=username, email=f"{username}@example.test", role_id=role_id,
                    project_roles=[{"project_id": project["project_id"], "role_id": "role_worker"}])

    response = client.post("/api/v1/users", json=body)

    assert response.status_code == 201
    assert response.json()["is_admin"] == is_admin
    stored = client.get(f"/rbac/users/{response.json()['user_id']}/roles").json()
    # a project role is stored as its fixed role: the old worker name reads as developer
    assert {(row["project_id"], row["role_id"]) for row in stored} == {("__SYSTEM__", role_id), (project["project_id"], "role_developer")}
    listed = client.get("/api/v1/users", params={"search": username}).json()["items"]
    assert [(row["roles"], row["projects"]) for row in listed] == [([role_id.removeprefix("role_")], [project["project_name"]])]


def test_create_with_an_unusable_project_role_creates_nobody(client, project):
    before = user_total(client)
    body = new_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_nobody"}])

    response = client.post("/api/v1/users", json=body)

    assert response.status_code == 422
    assert response.json() == {"detail": {"code": "role_invalid"}}
    assert user_total(client) == before
    assert client.get("/api/v1/users", params={"search": "created.person"}).json()["items"] == []


@pytest.mark.parametrize("changes,code", [({"username": "   "}, "username_invalid"),
                                          ({"email": "not-an-email"}, "email_invalid")])
def test_create_with_an_invalid_name_or_address_is_refused_and_creates_nobody(client, changes, code):
    before = user_total(client)

    response = client.post("/api/v1/users", json=new_user(**changes))

    assert response.status_code == 422
    assert response.json() == {"detail": {"code": code}}
    assert user_total(client) == before


def test_create_with_a_weak_password_lists_the_violations_and_creates_nobody(client):
    before = user_total(client)

    response = client.post("/api/v1/users", json=new_user(password="weak"))

    detail = response.json()["detail"]
    assert response.status_code == 400
    assert detail["code"] == "invalid_password_policy" and detail["violations"]
    assert user_total(client) == before


def test_create_with_a_taken_username_is_a_conflict_without_database_text(client, user):
    before = user_total(client)

    response = client.post("/api/v1/users", json=new_user(username=user["username"]))

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "username_already_exists"}}
    assert not any(text in response.text for text in ("duplicate key value", "UNIQUE constraint", "DETAIL:"))
    assert user_total(client) == before


@pytest.mark.parametrize("taken,code", [(("email",), "email_already_exists"),
                                        (("username", "email"), "username_already_exists")], ids=["address", "both"])
def test_create_with_a_taken_address_is_a_conflict_and_a_taken_username_is_named_first(client, user, taken, code):
    before = user_total(client)

    response = client.post("/api/v1/users", json=new_user(**{field: user[field] for field in taken}))

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": code}}
    assert user_total(client) == before


@pytest.mark.parametrize("field,refusal", [("username", "UsernameAlreadyExists"), ("email", "EmailAlreadyExists")])
@pytest.mark.parametrize("write", ["create", "change"])
def test_a_refused_name_or_address_leaves_the_callers_transaction_usable(store, user, write, field, refusal):
    from flowgate.account.identity.repository import users

    other = seed.users.create_user()
    row = {"user_id": "usr_refused", "username": "refused.person", "email": "refused@example.test", "password": "!"}

    with store.transaction():
        with pytest.raises(getattr(users, refusal)):
            if write == "create":
                users.create({**row, field: user[field]})
            else:
                users.update(other["user_id"], {field: user[field]})
        users.update(user["user_id"], {"display_name": "Written afterwards"})

    assert users.get_by_id(user["user_id"])["display_name"] == "Written afterwards"
    assert users.get_by_id("usr_refused") is None
    assert users.get_by_id(other["user_id"])[field] == other[field]


@pytest.mark.parametrize("changes", [{"role_id": "role_owner"}, {"unknown_field": 1}], ids=["unknown-role", "extra-field"])
def test_create_with_an_invalid_body_is_a_validation_error(client, changes):
    response = client.post("/api/v1/users", json=new_user(**changes))

    assert response.status_code == 422


def test_create_is_refused_for_a_member_without_system_rights(user_client):
    response = user_client.post("/api/v1/users", json=new_user())

    assert response.status_code == 403
