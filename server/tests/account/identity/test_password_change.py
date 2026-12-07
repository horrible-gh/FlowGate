"""Changing the caller's own password, and the password hashing and policy rules behind it."""
import pytest
from passlib.context import CryptContext

from flowgate.account.identity.auth import jwt_service, password

NEW_PASSWORD = "Brand-New-Passw0rd!"
# Password policy table: the password and a fragment of each violation message it must get, in order.
POLICY_CASES = [
    pytest.param("MyP@ssw0rd123!", [], id="all-four-categories"),
    pytest.param("LowerUPPER1234567", [], id="three-categories-are-enough"),
    pytest.param("Short1!", ["12 characters"], id="too-short"),
    pytest.param("onlylowercaseletters", ["3 categories"], id="one-category"),
    pytest.param("abc", ["12 characters", "3 categories"], id="too-short-and-one-category"),
]


def create_with_temporary_password(client, name="Temp Person") -> dict:
    created = client.post("/api/v1/system/users", json={"name": name, "email": "temp.person@example.test", "start": "password"})
    assert created.status_code == 201, created.text
    return {"username": name, "password": created.json()["temp_password"], "user_id": created.json()["user"]["user_id"]}


def assert_nothing_changed(anon_client, other_client, user, attempted=NEW_PASSWORD):
    """The old password still signs in, the attempted one does not, and the other browser keeps its session."""
    old = anon_client.post("/auth/login", json={"username": user["username"], "password": user["password"]})
    new = anon_client.post("/auth/login", json={"username": user["username"], "password": attempted})
    assert old.status_code == 200 and new.status_code == 400
    assert other_client.get("/auth/me").status_code == 200


def test_hash_verifies_only_the_right_password_and_legacy_hashes():
    hashed = password.hash_password("MyP@ssw0rd123!")
    legacy = CryptContext(schemes=["pbkdf2_sha256"]).hash("OldP@ssw0rd123")

    assert hashed != "MyP@ssw0rd123!"
    assert password.verify_password("MyP@ssw0rd123!", hashed) is True
    assert password.verify_password("WrongPass", hashed) is False
    assert password.verify_password("OldP@ssw0rd123", legacy) is True


@pytest.mark.parametrize("plain,fragments", POLICY_CASES)
def test_password_policy_lists_every_violation(plain, fragments):
    violations = password.validate_password(plain)

    assert len(violations) == len(fragments)
    assert all(fragment in violation for fragment, violation in zip(fragments, violations))


def test_change_replaces_the_password(user_client, anon_client, user):
    response = user_client.post("/auth/password/change", json={"current_password": user["password"], "new_password": NEW_PASSWORD})

    assert response.status_code == 200
    assert response.json() == {"message": "Password changed successfully", "first_login_required": False}
    assert anon_client.post("/auth/login", json={"username": user["username"], "password": NEW_PASSWORD}).status_code == 200
    assert anon_client.post("/auth/login", json={"username": user["username"], "password": user["password"]}).status_code == 400


def test_change_ends_the_other_sessions_but_not_the_current_one(user_client, api_client, user):
    other_client = api_client(user)
    current = next(row["session_id"] for row in user_client.get("/auth/sessions").json()["sessions"] if row["is_current"])

    response = user_client.post("/auth/password/change", json={"current_password": user["password"], "new_password": NEW_PASSWORD})

    remaining = [row["session_id"] for row in user_client.get("/auth/sessions").json()["sessions"]]
    assert response.status_code == 200
    assert other_client.get("/auth/me").status_code == 401
    assert user_client.get("/auth/me").status_code == 200
    assert remaining == [current]


def test_change_with_a_token_without_a_session_ends_every_session(user_client, api_client, user):
    token, _jti = jwt_service.create_access_token(user["user_id"], user["username"], [], False)
    older_client = api_client(token=token)

    response = older_client.post("/auth/password/change", json={"current_password": user["password"], "new_password": NEW_PASSWORD})

    assert response.status_code == 200
    assert user_client.get("/auth/me").status_code == 401


def test_a_temporary_password_is_replaced_without_the_current_one(client, anon_client, api_client):
    person = create_with_temporary_password(client)
    signed_in = anon_client.post("/auth/login", json={"username": person["username"], "password": person["password"]})
    assert signed_in.json()["first_login_required"] is True
    anon_client.token = signed_in.json()["access_token"]

    response = anon_client.post("/auth/password/change", json={"new_password": NEW_PASSWORD})

    assert response.status_code == 200
    assert response.json()["first_login_required"] is False
    assert anon_client.get("/auth/me").json()["first_login_required"] is False
    assert api_client().post("/auth/login", json={"username": person["username"], "password": NEW_PASSWORD}).json()["first_login_required"] is False


def test_change_without_the_current_password_is_refused(user_client, anon_client, api_client, user):
    other_client = api_client(user)

    response = user_client.post("/auth/password/change", json={"new_password": NEW_PASSWORD})

    assert response.status_code == 400
    assert response.json() == {"detail": "current_password_required"}
    assert_nothing_changed(anon_client, other_client, user)


def test_change_with_a_wrong_current_password_is_refused(user_client, anon_client, api_client, user):
    other_client = api_client(user)

    response = user_client.post("/auth/password/change", json={"current_password": "Not-The-Passw0rd!", "new_password": NEW_PASSWORD})

    assert response.status_code == 401
    assert response.json() == {"detail": "current_password_incorrect"}
    assert_nothing_changed(anon_client, other_client, user)


def test_change_to_the_same_password_is_refused(user_client, anon_client, api_client, user):
    other_client = api_client(user)

    response = user_client.post("/auth/password/change", json={"current_password": user["password"], "new_password": user["password"]})

    assert response.status_code == 422
    assert response.json() == {"detail": "same_as_current"}
    assert_nothing_changed(anon_client, other_client, user)


@pytest.mark.parametrize("weak", ["short1A!", "alllowercaseletters", "NoDigitsOrSpecials"])
def test_change_to_a_password_the_policy_rejects_lists_the_violations(user_client, anon_client, api_client, user, weak):
    other_client = api_client(user)

    response = user_client.post("/auth/password/change", json={"current_password": user["password"], "new_password": weak})

    detail = response.json()["detail"]
    assert response.status_code == 400
    assert detail["code"] == "invalid_password_policy" and detail["violations"]
    assert_nothing_changed(anon_client, other_client, user, attempted=weak)


def test_the_policy_minimum_length_follows_the_system_setting(client, user_client, user):
    assert client.put("/api/v1/system/security", json={"password_min_length": 8}).status_code == 200

    response = user_client.post("/auth/password/change", json={"current_password": user["password"], "new_password": "Ab1!cdef"})

    assert response.status_code == 200


def test_an_os_account_has_no_password_to_change(client, api_client):
    created = client.post("/api/v1/system/users", json={"name": "Os Person", "auth_source": "os", "username": "osperson"})
    assert created.status_code == 201, created.text
    uid = created.json()["user"]["user_id"]
    token, _jti = jwt_service.create_access_token(uid, "osperson", [], False)

    response = api_client(token=token).post("/auth/password/change", json={"new_password": NEW_PASSWORD})

    assert response.status_code == 409
    assert response.json() == {"detail": "os_user_no_password"}


def test_change_without_a_new_password_is_a_validation_error(user_client):
    response = user_client.post("/auth/password/change", json={"current_password": "x"})

    assert response.status_code == 422


def test_change_without_a_token_is_refused(anon_client):
    response = anon_client.post("/auth/password/change", json={"new_password": NEW_PASSWORD})

    assert response.status_code == 401
