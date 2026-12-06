"""The account AI role routes: ``GET`` and ``PUT /api/v1/me/ai-roles``."""
import pytest

from testkit import seed
from testkit.seed import ai_roles as roles_seed

ROLES = ("instruction", "execution", "review")
UNSET = {"state": "unset", "value": None, "display_name": None, "cause": None}


def errors_of(response):
    return response.json()["detail"]["errors"]


def test_account_without_setup_shows_every_role_unset_and_the_selectable_ais(client, provider):
    response = client.get("/api/v1/me/ai-roles")

    body = response.json()
    assert response.status_code == 200
    assert body["ok"] is True and body["setup_completed"] is False and body["setup_completed_at"] is None
    assert body["roles"] == {role: UNSET for role in ROLES}
    assert provider["id"] in [option["id"] for option in body["options"]]
    assert body["selectable_count"] == len(body["options"])
    assert all(set(option) == {"id", "name", "exec_type", "kind", "owner_scope"} for option in body["options"])


def test_save_stores_assigned_and_not_used_roles_and_returns_the_view(client, provider):
    response = client.put("/api/v1/me/ai-roles", json=roles_seed.roles_body(execution=provider["id"]))

    body = response.json()
    assert response.status_code == 200
    assert body["setup_completed"] is True
    assert body["roles"]["execution"] == {
        "state": "assigned_ok", "value": {"kind": "assigned", "provider_id": provider["id"]},
        "display_name": provider["name"], "cause": None}
    assert body["roles"]["instruction"]["state"] == "not_used"
    assert body["roles"]["instruction"]["value"] == {"kind": "not_used", "provider_id": None}
    assert client.get("/api/v1/me/ai-roles").json()["roles"] == body["roles"]


def test_second_save_replaces_the_values_and_keeps_the_first_completion_time(client, provider, other_provider):
    first = client.put("/api/v1/me/ai-roles", json=roles_seed.roles_body(review=provider["id"])).json()

    second = client.put("/api/v1/me/ai-roles", json=roles_seed.roles_body(review=other_provider["id"]))

    assert second.status_code == 200
    assert second.json()["setup_completed_at"] == first["setup_completed_at"]
    assert second.json()["roles"]["review"]["value"]["provider_id"] == other_provider["id"]


def test_accounts_do_not_see_each_others_roles(client, api_client, provider):
    client.put("/api/v1/me/ai-roles", json=roles_seed.roles_body(execution=provider["id"]))
    other = api_client(seed.users.create_user())

    response = other.get("/api/v1/me/ai-roles")

    assert response.status_code == 200
    assert response.json()["setup_completed"] is False


@pytest.mark.parametrize("method", ["get", "put"])
def test_anonymous_request_is_refused(api_client, method):
    anonymous = api_client()

    response = getattr(anonymous, method)("/api/v1/me/ai-roles", **({"json": {}} if method == "put" else {}))

    assert response.status_code == 401


def test_every_invalid_role_is_reported_at_once_and_nothing_is_saved(client, provider):
    sent = {"roles": {"instruction": {"kind": "assigned", "provider_id": "  "},
                      "execution": {"kind": "not_used", "provider_id": provider["id"]}}}

    response = client.put("/api/v1/me/ai-roles", json=sent)

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "validation_failed"
    assert errors_of(response) == [
        {"field": "roles.instruction", "reason": "malformed", "detail": "provider_id_required"},
        {"field": "roles.execution", "reason": "malformed", "detail": "provider_id_not_allowed"},
        {"field": "roles.review", "reason": "required"}]
    assert client.get("/api/v1/me/ai-roles").json()["setup_completed"] is False


@pytest.mark.parametrize("body", [[], {}, {"roles": None}])
def test_body_without_roles_is_reported_as_required(client, body):
    response = client.put("/api/v1/me/ai-roles", json=body)

    assert response.status_code == 422
    assert errors_of(response) == [{"field": "roles", "reason": "required"}]


def test_unknown_fields_are_reported(client):
    sent = {"extra": 1, "roles": {**roles_seed.roles_body()["roles"], "other": 1}}

    response = client.put("/api/v1/me/ai-roles", json=sent)

    assert response.status_code == 422
    assert errors_of(response) == [{"field": "extra", "reason": "unknown_field"},
                                   {"field": "roles.other", "reason": "unknown_field"}]


@pytest.mark.parametrize("value,detail", [
    (1, "not_an_object"), ({}, "kind_missing"), ({"kind": "bad"}, "unknown_kind"),
    ({"kind": "assigned", "provider_id": False}, "provider_id_required"),
    ({"kind": "assigned", "provider_id": " padded"}, "provider_id_required"),
    ({"kind": "not_used", "provider_id": "x"}, "provider_id_not_allowed")])
def test_role_value_grammar_is_checked(client, value, detail):
    sent = roles_seed.roles_body()
    sent["roles"]["execution"] = value

    response = client.put("/api/v1/me/ai-roles", json=sent)

    assert response.status_code == 422
    assert errors_of(response) == [{"field": "roles.execution", "reason": "malformed", "detail": detail}]


def test_unknown_ai_cannot_be_chosen(client):
    response = client.put("/api/v1/me/ai-roles", json=roles_seed.roles_body(execution="aip_gone"))

    assert response.status_code == 422
    assert errors_of(response) == [{"field": "roles.execution", "reason": "ai_not_selectable", "cause": "deleted"}]


def test_disabled_ai_cannot_be_chosen(client, provider):
    roles_seed.set_enabled(provider["id"], False)

    response = client.put("/api/v1/me/ai-roles", json=roles_seed.roles_body(review=provider["id"]))

    assert response.status_code == 422
    assert errors_of(response) == [{"field": "roles.review", "reason": "ai_not_selectable", "cause": "inactive"}]


def test_personal_ai_of_another_account_cannot_be_chosen(client, api_client):
    other = seed.users.create_user()
    foreign = roles_seed.personal_ai(other)

    response = client.put("/api/v1/me/ai-roles", json=roles_seed.roles_body(execution=foreign))

    assert response.status_code == 422
    assert errors_of(response) == [
        {"field": "roles.execution", "reason": "ai_not_selectable", "cause": "not_selectable"}]
    assert foreign not in [option["id"] for option in client.get("/api/v1/me/ai-roles").json()["options"]]


def test_own_personal_ai_can_be_chosen(api_client):
    owner = seed.users.create_user()
    own = roles_seed.personal_ai(owner)
    owner_client = api_client(owner)

    response = owner_client.put("/api/v1/me/ai-roles", json=roles_seed.roles_body(execution=own))

    assert response.status_code == 200
    assert response.json()["roles"]["execution"]["state"] == "assigned_ok"
    assert own in [option["id"] for option in response.json()["options"]]


def test_saved_ai_that_is_later_switched_off_is_shown_unavailable_and_kept(client, provider):
    client.put("/api/v1/me/ai-roles", json=roles_seed.roles_body(execution=provider["id"]))
    roles_seed.set_enabled(provider["id"], False)

    view = client.get("/api/v1/me/ai-roles").json()

    assert view["roles"]["execution"]["state"] == "assigned_unavailable"
    assert view["roles"]["execution"]["cause"] == "inactive"
    assert view["roles"]["execution"]["value"]["provider_id"] == provider["id"]
    assert provider["id"] not in [option["id"] for option in view["options"]]


def test_both_routes_are_refused_while_the_role_tables_are_missing(client, roles_off):
    shown = client.get("/api/v1/me/ai-roles")
    saved = client.put("/api/v1/me/ai-roles", json=roles_seed.roles_body())

    assert (shown.status_code, saved.status_code) == (409, 409)
    assert shown.json()["detail"] == saved.json()["detail"] == {"code": "ai_roles_unavailable"}


def test_unreadable_store_is_503_without_its_private_text(client, roles_unreadable):
    shown = client.get("/api/v1/me/ai-roles")
    saved = client.put("/api/v1/me/ai-roles", json=roles_seed.roles_body())

    assert (shown.status_code, saved.status_code) == (503, 503)
    assert shown.json()["detail"] == saved.json()["detail"] == {"code": "ai_roles_unreadable"}
    assert "private store detail" not in shown.text + saved.text


def test_failed_save_is_503_and_leaves_the_account_unset(client, provider, account_save_fails):
    saved = client.put("/api/v1/me/ai-roles", json=roles_seed.roles_body(execution=provider["id"]))

    assert saved.status_code == 503
    assert saved.json()["detail"] == {"code": "ai_roles_unreadable"}
    assert "private store detail" not in saved.text
    assert client.get("/api/v1/me/ai-roles").json()["setup_completed"] is False
