"""Reading, saving and applying the caller's own card run defaults."""
import pytest

from flowgate.flow.card.settings import run_defaults
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 (fixtures)
from testkit.seed import flow_graph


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


@pytest.mark.parametrize("seconds", [10, 999999])
def test_out_of_range_time_rejects_the_whole_patch(client, seconds):
    assert client.patch("/api/v1/me/card-run-defaults", json={"verify_run_sec": 600}).status_code == 200
    before = client.get("/api/v1/me/card-run-defaults").json()["values"]

    response = client.patch("/api/v1/me/card-run-defaults", json={"verify_run_sec": seconds, "time_limit_sec": 3600})

    assert response.status_code == 422, response.text
    assert response.json() == {"code": "invalid_request", "errors": [{"field": "verify_run_sec", "reason": "not_a_choice"}]}
    assert client.get("/api/v1/me/card-run-defaults").json()["values"] == before


@pytest.mark.parametrize("seconds", [60, 1800])
def test_verification_time_accepts_both_endpoints(client, seconds):
    response = client.patch("/api/v1/me/card-run-defaults", json={"verify_run_sec": seconds})

    assert response.status_code == 200, response.text
    assert response.json()["clamped"] is False
    assert response.json()["values"]["verify_run_sec"] == seconds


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
    assert anonymous.post("/api/v1/me/card-run-defaults/apply", json={}).status_code == 401


def test_apply_requires_a_preview_and_a_request_id(client):
    response = client.post("/api/v1/me/card-run-defaults/apply", json={"dry_run": False})

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "invalid_request"
    assert response.json()["errors"] == [
        {"field": "expected", "reason": "not_preview_versions"},
        {"field": "request_id", "reason": "required"},
    ]


def test_preview_leaves_the_card_alone_and_replaying_an_apply_keeps_its_version(client, card_flow, admin_user):
    flow_id = card_flow["group_id"]
    field = "time_limit_sec"
    assert client.patch("/api/v1/me/card-run-defaults", json={field: 3600}).status_code == 200
    key = flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("work")])["keys"]["work"]
    path = f"/api/v1/flows/{flow_id}/nodes/{key}/settings"
    before = client.get(path).json()
    assert before["fields"][field]["value"] == 3600
    assert before["fields"][field]["source"] == "default"
    assert client.patch("/api/v1/me/card-run-defaults", json={field: 7200}).status_code == 200

    selection = {"flow_id": flow_id, "fields": [field]}
    preview = client.post("/api/v1/me/card-run-defaults/apply", json=selection)

    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["dry_run"] is True and body["summary"]["values_changed"] == 1
    (flow,) = body["flows"]
    assert flow["flow_id"] == flow_id and flow["applied"] is False
    (card,) = flow["cards"]
    assert (card["node_key"], card["settings_version"]) == (key, before["settings_version"])
    (change,) = card["fields"]
    assert (change["field"], change["current"], change["new"], change["status"]) == (field, 3600, 7200, "change")
    unchanged = client.get(path).json()
    assert unchanged["fields"][field]["value"] == 3600
    assert unchanged["settings_version"] == before["settings_version"]

    expected = {"flow_id": flow_id, "node_key": key, "settings_version": card["settings_version"]}
    payload = {**selection, "dry_run": False, "request_id": "apply-once", "expected": [expected]}
    applied = client.post("/api/v1/me/card-run-defaults/apply", json=payload)
    assert applied.status_code == 200, applied.text
    assert applied.json()["dry_run"] is False and applied.json()["flows"][0]["applied"] is True
    assert applied.json()["summary"]["cards_changed"] == 1
    replay = client.post("/api/v1/me/card-run-defaults/apply", json=payload)
    assert replay.status_code == 200 and replay.json() == applied.json()
    after = client.get(path).json()
    assert after["fields"][field]["value"] == 7200
    assert after["fields"][field]["source"] == "default"
    assert after["settings_version"] == before["settings_version"] + 1


def test_apply_skips_a_card_edited_after_preview(client, card_flow, admin_user):
    flow_id = card_flow["group_id"]
    key = flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("work")])["keys"]["work"]
    path = f"/api/v1/flows/{flow_id}/nodes/{key}/settings"
    assert client.patch("/api/v1/me/card-run-defaults", json={"time_limit_sec": 3600}).status_code == 200
    selection = {"flow_id": flow_id, "fields": ["time_limit_sec"]}
    preview = client.post("/api/v1/me/card-run-defaults/apply", json=selection)
    assert preview.status_code == 200 and preview.json()["summary"]["cards_changed"] == 1
    card = preview.json()["flows"][0]["cards"][0]
    edit = client.patch(path, json={"field": "time_limit_sec", "value": 5400})
    assert edit.status_code == 200, edit.text

    expected = {"flow_id": flow_id, "node_key": key, "settings_version": card["settings_version"]}
    response = client.post("/api/v1/me/card-run-defaults/apply", json={
        **selection, "dry_run": False, "request_id": "stale-preview", "expected": [expected],
    })

    assert response.status_code == 200, response.text
    assert response.json()["summary"]["skipped"]["changed_since_preview"] == 1
    assert response.json()["summary"]["values_changed"] == 0
    read = client.get(path).json()
    assert read["fields"]["time_limit_sec"]["value"] == 5400
    assert read["fields"]["time_limit_sec"]["source"] == "card"
    assert read["settings_version"] == edit.json()["settings_version"]


@pytest.mark.parametrize("field, original, changed", [("time_limit_sec", 3600, 7200), ("verify_max_runs", 5, 3)])
def test_explicit_value_equal_to_the_default_is_kept_until_reset(client, card_flow, admin_user, field, original, changed):
    assert client.patch("/api/v1/me/card-run-defaults", json={field: original}).status_code == 200
    key = flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("work")])["keys"]["work"]
    path = f"/api/v1/flows/{card_flow['group_id']}/nodes/{key}/settings"
    copied = client.get(path).json()["fields"][field]
    assert (copied["value"], copied["source"], copied["stored"]) == (original, "default", True)

    own = client.patch(path, json={"field": field, "value": original})
    assert own.status_code == 200, own.text
    assert own.json()["fields"][field]["source"] == "card"
    assert client.patch("/api/v1/me/card-run-defaults", json={field: changed}).status_code == 200
    before = client.get(path).json()["fields"][field]
    assert (before["value"], before["default"], before["source"]) == (original, changed, "card")

    reset = client.patch(path, json={"field": field, "value": None})

    assert reset.status_code == 200, reset.text
    after = client.get(path).json()["fields"][field]
    assert (after["value"], after["source"], after["stored"]) == (changed, "default", True)
