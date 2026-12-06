"""Administrator resets on one user: second factor and password."""


def credentials(user, **changes) -> dict:
    return {"username": user["username"], "password": user["password"], **changes}


def test_totp_reset_removes_the_second_factor(client, user_client, anon_client, user):
    assert user_client.post("/auth/totp/setup").status_code == 200
    assert client.get(f"/api/v1/system/users/{user['user_id']}").json()["tfa_enabled"] is True

    response = client.post(f"/api/v1/users/{user['user_id']}/totp/reset")

    assert response.status_code == 200
    assert response.json() == {"detail": "TOTP reset"}
    assert client.get(f"/api/v1/system/users/{user['user_id']}").json()["tfa_enabled"] is False
    signed_in = anon_client.post("/auth/login", json=credentials(user))
    assert "access_token" in signed_in.json()


def test_totp_reset_of_a_missing_user_is_not_found(client):
    response = client.post("/api/v1/users/no-such-user/totp/reset")

    assert response.status_code == 404
    assert response.json() == {"detail": "User not found"}


def test_totp_reset_is_refused_for_a_member_without_system_rights(user_client, admin_user):
    response = user_client.post(f"/api/v1/users/{admin_user['user_id']}/totp/reset")

    assert response.status_code == 403


def test_password_reset_generates_a_password_that_must_be_changed(client, anon_client, user):
    response = client.post(f"/api/v1/users/{user['user_id']}/password/reset", json={})

    body = response.json()
    assert response.status_code == 200
    assert body["detail"] == "password reset" and body["new_password"]
    signed_in = anon_client.post("/auth/login", json=credentials(user, password=body["new_password"]))
    assert signed_in.status_code == 200 and signed_in.json()["first_login_required"] is True
    assert anon_client.post("/auth/login", json=credentials(user)).status_code == 400


def test_password_reset_sets_the_password_it_is_given(client, anon_client, user):
    response = client.post(f"/api/v1/users/{user['user_id']}/password/reset", json={"new_password": "Given-Passw0rd!"})

    assert response.status_code == 200 and response.json()["new_password"] == "Given-Passw0rd!"
    assert anon_client.post("/auth/login", json=credentials(user, password="Given-Passw0rd!")).status_code == 200


def test_password_reset_of_a_missing_user_is_not_found(client):
    response = client.post("/api/v1/users/no-such-user/password/reset", json={})

    assert response.status_code == 404
    assert response.json() == {"detail": "User not found"}


def test_password_reset_of_an_os_account_is_refused(client):
    created = client.post("/api/v1/system/users", json={"name": "Os Account", "auth_source": "os", "username": "osaccount"})
    assert created.status_code == 201, created.text

    response = client.post(f"/api/v1/users/{created.json()['user']['user_id']}/password/reset", json={})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "os_user_no_password"}}


def test_password_reset_with_a_non_text_password_is_a_validation_error(client, anon_client, user):
    response = client.post(f"/api/v1/users/{user['user_id']}/password/reset", json={"new_password": 123})

    assert response.status_code == 422
    assert anon_client.post("/auth/login", json=credentials(user)).status_code == 200


def test_password_reset_is_refused_for_a_member_without_system_rights(user_client, anon_client, admin_user):
    response = user_client.post(f"/api/v1/users/{admin_user['user_id']}/password/reset", json={})

    assert response.status_code == 403
    assert anon_client.post("/auth/login", json=credentials(admin_user)).status_code == 200
