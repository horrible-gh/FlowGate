"""The caller's own card run time defaults: ``GET``/``PATCH /api/v1/me/card-run-defaults``."""
import pytest

from flowgate.flow.card.settings import run_defaults



def test_new_user_sees_the_system_defaults(client):
    response = client.get("/api/v1/me/card-run-defaults")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["values"] == {name: None for name in run_defaults.NAMES}
    assert body["effective"] == body["system"] == run_defaults.SYSTEM
    assert body["ranges"]["time_limit_sec"] == [1800, 14400]


def test_patch_changes_only_the_given_fields(client):
    response = client.patch("/api/v1/me/card-run-defaults", json={"time_limit_sec": 3600})
    read = client.get("/api/v1/me/card-run-defaults")

    assert response.status_code == 200, response.text
    assert response.json()["clamped"] is False
    assert read.json()["values"]["time_limit_sec"] == 3600
    assert read.json()["values"]["verify_run_sec"] is None
    assert read.json()["effective"] == {**run_defaults.SYSTEM, "time_limit_sec": 3600}


def test_null_clears_a_saved_default(client):
    assert client.patch("/api/v1/me/card-run-defaults", json={"verify_run_sec": 600}).status_code == 200

    response = client.patch("/api/v1/me/card-run-defaults", json={"verify_run_sec": None})

    assert response.status_code == 200, response.text
    assert response.json()["values"]["verify_run_sec"] is None
    assert response.json()["effective"]["verify_run_sec"] == run_defaults.SYSTEM["verify_run_sec"]


@pytest.mark.parametrize("sent, kept", [(10, 60), (999999, 1800)])
def test_out_of_range_value_moves_to_the_edge(client, sent, kept):
    response = client.patch("/api/v1/me/card-run-defaults", json={"verify_run_sec": sent})

    assert response.status_code == 200, response.text
    assert response.json()["clamped"] is True
    assert response.json()["values"]["verify_run_sec"] == kept


def test_defaults_are_per_user(client, api_client, store):
    from testkit import seed

    other = api_client(seed.users.create_user())
    assert client.patch("/api/v1/me/card-run-defaults", json={"time_limit_sec": 7200}).status_code == 200

    response = other.get("/api/v1/me/card-run-defaults")

    assert response.status_code == 200
    assert response.json()["values"]["time_limit_sec"] is None


@pytest.mark.parametrize("body, expected", [
    ({"time_limit_sec": "1h"}, {"field": "time_limit_sec", "reason": "not_an_integer"}),
    ({"time_limit_sec": True}, {"field": "time_limit_sec", "reason": "not_an_integer"}),
    ({"timeout": 5}, {"field": "timeout", "reason": "unknown_field"}),
    ([1], {"field": "body", "reason": "not_an_object"}),
])
def test_patch_with_a_bad_body_is_refused(client, body, expected):
    response = client.patch("/api/v1/me/card-run-defaults", json=body)

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "invalid_request"
    assert expected in response.json()["errors"]
    assert client.get("/api/v1/me/card-run-defaults").json()["values"]["time_limit_sec"] is None


def test_run_defaults_need_a_signed_in_user(api_client):
    anonymous = api_client()

    assert anonymous.get("/api/v1/me/card-run-defaults").status_code == 401
    assert anonymous.patch("/api/v1/me/card-run-defaults", json={"time_limit_sec": 3600}).status_code == 401
