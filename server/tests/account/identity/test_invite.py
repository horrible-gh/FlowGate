"""Invitation links: reading the invitation, accepting it and what ends it."""
from datetime import timedelta

import pytest

NAME = "Invited Person"
EMAIL = "invited.person@example.test"
PASSWORD = "Invited-Passw0rd!"
# Invitation table: the steps taken after an invitation was issued, then whether the first link and the
# latest link are still open. Re-inviting replaces the link, disabling the person cancels it, enabling
# does not bring it back, and an accepted link is spent.
LIFECYCLE = [
    pytest.param([], True, True, id="pending-stays-pending"),
    pytest.param(["resend"], False, True, id="resend-replaces-the-link"),
    pytest.param(["resend", "resend"], False, True, id="resend-again-replaces-it-again"),
    pytest.param(["disable"], False, False, id="disable-cancels-it"),
    pytest.param(["disable", "enable"], False, False, id="enable-does-not-bring-it-back"),
    pytest.param(["disable", "enable", "resend"], False, True, id="recovery-through-a-new-link"),
    pytest.param(["accept"], False, False, id="accepted-is-spent"),
]
# Expiry table: how long after it was issued an invitation link is opened, and whether it still works (it lives 7 days).
EXPIRY = [
    pytest.param(timedelta(days=6, hours=23), True, id="one-hour-before-the-end"),
    pytest.param(timedelta(days=7, seconds=1), False, id="just-after-the-end"),
    pytest.param(timedelta(days=30), False, id="a-month-later"),
]


def invite(client, name=NAME) -> dict:
    created = client.post("/api/v1/system/users", json={"name": name, "email": EMAIL, "start": "invite"})
    assert created.status_code == 201, created.text
    body = created.json()
    return {"token": body["invite_path"].split("invite=", 1)[1], "user_id": body["user"]["user_id"]}


def test_invitation_shows_who_it_is_for(client, anon_client):
    invited = invite(client)

    response = anon_client.get("/auth/invite", params={"token": invited["token"]})

    assert response.status_code == 200
    assert response.json() == {"username": NAME, "email": EMAIL}


@pytest.mark.parametrize("token", ["no-such-invitation", ""], ids=["unknown", "empty"])
def test_unknown_invitation_is_not_found(anon_client, token):
    response = anon_client.get("/auth/invite", params={"token": token})

    assert response.status_code == 404
    assert response.json() == {"detail": "invite_invalid"}


def test_invitation_lookup_without_a_token_is_a_validation_error(anon_client):
    response = anon_client.get("/auth/invite")

    assert response.status_code == 422


def test_accepting_sets_the_password_and_the_invitation_is_spent(client, anon_client):
    invited = invite(client)
    detail = f"/api/v1/system/users/{invited['user_id']}"
    before = client.get(detail).json()["state"]

    accepted = anon_client.post("/auth/invite/accept", json={"token": invited["token"], "password": PASSWORD})
    again = anon_client.post("/auth/invite/accept", json={"token": invited["token"], "password": PASSWORD})
    login = anon_client.post("/auth/login", json={"username": NAME, "password": PASSWORD})

    assert before == "invited"
    assert accepted.status_code == 200
    assert accepted.json() == {"username": NAME, "email": EMAIL}
    assert again.status_code == 404 and again.json() == {"detail": "invite_invalid"}
    assert login.status_code == 200 and login.json()["first_login_required"] is False
    assert client.get(detail).json()["state"] == "active"


def test_the_invited_person_cannot_sign_in_before_accepting(client, anon_client):
    invite(client)

    response = anon_client.post("/auth/login", json={"username": NAME, "password": PASSWORD})

    assert response.status_code == 400
    assert response.json() == {"detail": "invalid_credentials"}


@pytest.mark.parametrize("password", ["short1A!", "alllowercaseletters"])
def test_accepting_with_a_password_the_policy_rejects_lists_the_violations(client, anon_client, password):
    invited = invite(client)

    response = anon_client.post("/auth/invite/accept", json={"token": invited["token"], "password": password})

    detail = response.json()["detail"]
    assert response.status_code == 400
    assert detail["code"] == "invalid_password_policy" and detail["violations"]
    assert anon_client.get("/auth/invite", params={"token": invited["token"]}).status_code == 200
    assert anon_client.post("/auth/login", json={"username": NAME, "password": password}).status_code == 400


def test_a_rejected_password_leaves_the_invitation_open_for_a_second_try(client, anon_client):
    invited = invite(client)
    rejected = anon_client.post("/auth/invite/accept", json={"token": invited["token"], "password": "short1A!"})

    retried = anon_client.post("/auth/invite/accept", json={"token": invited["token"], "password": PASSWORD})

    assert rejected.status_code == 400
    assert retried.status_code == 200
    assert anon_client.post("/auth/login", json={"username": NAME, "password": PASSWORD}).status_code == 200


def test_accepting_an_unknown_invitation_is_not_found(anon_client):
    response = anon_client.post("/auth/invite/accept", json={"token": "no-such-invitation", "password": PASSWORD})

    assert response.status_code == 404
    assert response.json() == {"detail": "invite_invalid"}


def test_accepting_without_a_password_is_a_validation_error(anon_client):
    response = anon_client.post("/auth/invite/accept", json={"token": "x"})

    assert response.status_code == 422


@pytest.mark.parametrize("steps,first_link_open,latest_link_open", LIFECYCLE)
def test_invitation_follows_the_lifecycle_table(client, anon_client, steps, first_link_open, latest_link_open):
    invited = invite(client)
    base = f"/api/v1/system/users/{invited['user_id']}"
    latest = invited["token"]

    for step in steps:
        if step == "resend":
            resent = client.post(f"{base}/invite")
            assert resent.status_code == 200, resent.text
            latest = resent.json()["invite_path"].split("invite=", 1)[1]
        elif step in ("disable", "enable"):
            assert client.post(f"{base}/{step}").status_code == 200
        else:
            assert anon_client.post("/auth/invite/accept", json={"token": latest, "password": PASSWORD}).status_code == 200
    first_link = anon_client.get("/auth/invite", params={"token": invited["token"]})
    latest_link = anon_client.get("/auth/invite", params={"token": latest})
    first_accept = anon_client.post("/auth/invite/accept", json={"token": invited["token"], "password": PASSWORD})

    assert (first_link.status_code == 200) is first_link_open
    assert (latest_link.status_code == 200) is latest_link_open
    assert first_accept.status_code == (200 if first_link_open else 404)


@pytest.mark.parametrize("age,link_open", EXPIRY)
def test_an_invitation_lives_for_seven_days(client, anon_client, wall_clock, age, link_open):
    invited = invite(client)
    wall_clock.advance(age.total_seconds())

    shown = anon_client.get("/auth/invite", params={"token": invited["token"]})
    accepted = anon_client.post("/auth/invite/accept", json={"token": invited["token"], "password": PASSWORD})
    login = anon_client.post("/auth/login", json={"username": NAME, "password": PASSWORD})

    assert (shown.status_code, accepted.status_code, login.status_code) == ((200, 200, 200) if link_open else (404, 404, 400))
    if not link_open:
        assert shown.json() == {"detail": "invite_invalid"} and accepted.json() == {"detail": "invite_invalid"}


def test_an_expired_invitation_is_replaced_by_a_new_link(client, anon_client, wall_clock):
    invited = invite(client)
    wall_clock.advance(days=8)

    resent = client.post(f"/api/v1/system/users/{invited['user_id']}/invite")
    latest = resent.json()["invite_path"].split("invite=", 1)[1]

    assert resent.status_code == 200
    assert anon_client.get("/auth/invite", params={"token": invited["token"]}).status_code == 404
    assert anon_client.get("/auth/invite", params={"token": latest}).status_code == 200
    accepted = anon_client.post("/auth/invite/accept", json={"token": latest, "password": PASSWORD})
    assert accepted.status_code == 200
    assert anon_client.post("/auth/login", json={"username": NAME, "password": PASSWORD}).status_code == 200
