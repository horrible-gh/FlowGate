"""Reading, saving and applying the caller's own card run defaults."""
import pytest

from flowgate.flow.card.settings import run_defaults
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 (fixtures)
from testkit.seed import ai_groups, flow_graph


def test_new_user_sees_the_system_defaults(client):
    response = client.get("/api/v1/me/card-run-defaults")

    assert response.status_code == 200, response.text
    body = response.json()
    expected = {"time_limit_sec": 14400, "verify_run_sec": 300, "ai_judge_run_sec": 600,
                "code_case_timeout_sec": 120, "verify_max_runs": 10, "restart": 3, "review_count": 0,
                "review_count_test": 2,
                "after_review_exhausted_run": "continue", "after_review_exhausted_test": "stop"}
    assert body["values"] == {name: None for name in expected}
    assert body["effective"] == body["system"] == expected
    assert body["choices"]["review_count"] == body["choices"]["review_count_test"] == body["choices"]["restart"]
    assert body["choices"]["after_review_exhausted_run"] == body["choices"]["after_review_exhausted_test"] == [
        "continue", "stop"]
    assert "review_count" not in body
    assert body["ranges"]["time_limit_sec"] == [1800, 14400]


def test_patch_changes_only_the_given_fields(client):
    response = client.patch("/api/v1/me/card-run-defaults", json={"time_limit_sec": 3600})
    read = client.get("/api/v1/me/card-run-defaults")

    assert response.status_code == 200, response.text
    assert response.json()["clamped"] is False
    assert read.json()["values"]["time_limit_sec"] == 3600
    assert read.json()["values"]["verify_run_sec"] is None
    assert read.json()["effective"] == {**run_defaults.SYSTEM, **run_defaults.EXHAUSTED_SYSTEM, "review_count": 0,
                                        "review_count_test": 2, "time_limit_sec": 3600}


@pytest.mark.parametrize("count", [-1, 0, 2])
def test_personal_review_count_is_saved_and_cleared_independently_of_restart(client, count):
    path = "/api/v1/me/card-run-defaults"
    saved = client.patch(path, json={"review_count": count, "restart": 1})

    assert saved.status_code == 200, saved.text
    reread = client.get(path).json()
    assert reread["values"]["review_count"] == reread["effective"]["review_count"] == count
    assert reread["system"]["review_count"] == 0

    cleared = client.patch(path, json={"review_count": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["values"]["review_count"] is None
    assert cleared.json()["effective"]["review_count"] == 0
    assert cleared.json()["values"]["restart"] == 1


def test_review_count_is_copied_at_creation_and_excluded_from_bulk_apply(client, card_flow, admin_user):
    defaults = "/api/v1/me/card-run-defaults"
    assert client.patch(defaults, json={"review_count": 2}).status_code == 200
    key = flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("work")])["keys"]["work"]
    path = f"/api/v1/flows/{card_flow['group_id']}/nodes/{key}/settings"
    assert client.get(path).json()["fields"]["review_count"]["value"] == 2

    assert client.patch(defaults, json={"review_count": 1}).status_code == 200
    preview = client.post(f"{defaults}/apply", json={"fields": ["review_count"]})

    assert preview.status_code == 422, preview.text
    assert preview.json()["errors"] == [
        {"field": "fields", "reason": "not_default_names", "names": list(run_defaults.NAMES)},
    ]
    assert client.get(path).json()["fields"]["review_count"]["value"] == 2


def test_test_review_count_is_saved_and_cleared_on_its_own(client):
    path = "/api/v1/me/card-run-defaults"
    saved = client.patch(path, json={"review_count_test": 1, "review_count": 0})

    assert saved.status_code == 200, saved.text
    reread = client.get(path).json()
    assert reread["values"]["review_count_test"] == reread["effective"]["review_count_test"] == 1
    assert reread["system"]["review_count_test"] == 2
    cleared = client.patch(path, json={"review_count_test": None}).json()
    assert cleared["values"]["review_count_test"] is None
    assert cleared["effective"]["review_count_test"] == 2
    assert cleared["values"]["review_count"] == 0


def _test_card(alias: str) -> dict:
    return {"alias": alias, "node_type": "document", "doc_type": "TS", "label": f"Test {alias}"}


def test_a_new_test_card_copies_the_test_review_count_and_a_work_card_its_own(client, card_flow, admin_user):
    defaults = "/api/v1/me/card-run-defaults"
    path = f"/api/v1/flows/{card_flow['group_id']}/nodes"
    first = flow_graph.save_draft(card_flow, admin_user, [_test_card("first")])["keys"]["first"]
    copied = client.get(f"{path}/{first}/settings").json()["fields"]["review_count"]
    assert (copied["value"], copied["stored"]) == (2, True)                  # none saved: the system's 2

    assert client.patch(defaults, json={"review_count_test": 1, "review_count": 0}).status_code == 200
    keys = flow_graph.save_draft(card_flow, admin_user, [flow_graph.kept(_test_card("first"), first),
                                                         _test_card("second"), flow_graph.card("work")])["keys"]

    assert client.get(f"{path}/{keys['second']}/settings").json()["fields"]["review_count"]["value"] == 1
    assert client.get(f"{path}/{keys['work']}/settings").json()["fields"]["review_count"]["value"] == 0
    assert client.get(f"{path}/{first}/settings").json()["fields"]["review_count"]["value"] == 2   # kept


def test_explicit_zero_overrides_the_role_group_until_cleared(client, card_flow, admin_user):
    group_id = ai_groups.create_group(group_type="role")["ai_group_id"]
    common = f"/api/v1/ai-groups/{group_id}/role-profiles/common/review-count"
    assert client.put(common, json={"review_count": 2}).status_code == 200
    defaults = "/api/v1/me/card-run-defaults"
    assert client.get(defaults).json()["system"]["review_count"] == 2
    assert client.patch(defaults, json={"review_count": 0}).status_code == 200
    first = flow_graph.card("first")
    key = flow_graph.save_draft(card_flow, admin_user, [first])["keys"]["first"]

    restored = client.patch(defaults, json={"review_count": None})
    assert restored.status_code == 200, restored.text
    assert restored.json()["effective"]["review_count"] == 2
    nodes = [flow_graph.kept(first, key), flow_graph.card("second")]
    second = flow_graph.save_draft(card_flow, admin_user, nodes)["keys"]["second"]
    path = f"/api/v1/flows/{card_flow['group_id']}/nodes"
    assert client.get(f"{path}/{key}/settings").json()["fields"]["review_count"]["value"] == 0
    assert client.get(f"{path}/{second}/settings").json()["fields"]["review_count"]["value"] == 2


def test_lowering_my_repeat_limit_keeps_the_saved_count_for_when_the_limit_rises_again(client):
    prefs = "/api/v1/me/ai-preferences"
    defaults = "/api/v1/me/card-run-defaults"
    assert client.patch(prefs, json={"repeat_count_max": 7}).status_code == 200
    saved = client.patch(defaults, json={"review_count": 6, "restart": 5})
    assert saved.status_code == 200, saved.text

    for limit, review, restart in [(7, 6, 5), (1, 1, 1), (7, 6, 5)]:
        assert client.patch(prefs, json={"repeat_count_max": limit}).status_code == 200
        data = client.get(defaults).json()
        assert data["choices"]["review_count"] == data["choices"]["restart"] == list(range(-1, limit + 1))
        assert (data["values"]["review_count"], data["values"]["restart"]) == (6, 5)
        assert (data["effective"]["review_count"], data["effective"]["restart"]) == (review, restart)


_SYSTEM_LIMIT_ON_COPY = pytest.mark.xfail(
    strict=True, raises=AssertionError,
    reason="server bug: new cards clamp personal review counts to the system ceiling instead of the creator's limit",
)


@pytest.mark.parametrize("saved, limit, expected", [
    (-1, 1, -1),
    (0, 1, 0),
    (2, 7, 2),
    pytest.param(6, 7, 6, marks=_SYSTEM_LIMIT_ON_COPY),
    pytest.param(6, 1, 1, marks=_SYSTEM_LIMIT_ON_COPY),
])
def test_created_card_copies_the_creators_effective_counts(client, card_flow, admin_user, saved, limit, expected):
    prefs = "/api/v1/me/ai-preferences"
    defaults = "/api/v1/me/card-run-defaults"
    assert client.patch(prefs, json={"repeat_count_max": 7}).status_code == 200
    assert client.patch(defaults, json={"review_count": saved, "restart": saved}).status_code == 200
    if limit != 7:
        assert client.patch(prefs, json={"repeat_count_max": limit}).status_code == 200

    data = client.get(defaults).json()
    assert data["values"]["review_count"] == data["values"]["restart"] == saved
    assert data["effective"]["review_count"] == data["effective"]["restart"] == expected
    key = flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("work")])["keys"]["work"]
    settings = client.get(f"/api/v1/flows/{card_flow['group_id']}/nodes/{key}/settings")
    assert settings.status_code == 200, settings.text
    fields = settings.json()["fields"]
    assert fields["restart"]["value"] == expected
    assert fields["review_count"]["stored"] is True
    assert fields["review_count"]["value"] == expected


def test_review_exhaustion_defaults_are_saved_per_card_kind_and_cleared(client):
    path = "/api/v1/me/card-run-defaults"
    saved = client.patch(path, json={"after_review_exhausted_run": "stop", "after_review_exhausted_test": "continue"})

    assert saved.status_code == 200, saved.text
    body = client.get(path).json()
    assert (body["values"]["after_review_exhausted_run"], body["values"]["after_review_exhausted_test"]) == (
        "stop", "continue")
    assert (body["effective"]["after_review_exhausted_run"], body["effective"]["after_review_exhausted_test"]) == (
        "stop", "continue")
    assert (body["system"]["after_review_exhausted_run"], body["system"]["after_review_exhausted_test"]) == (
        "continue", "stop")

    cleared = client.patch(path, json={"after_review_exhausted_test": None}).json()
    assert cleared["values"]["after_review_exhausted_test"] is None
    assert cleared["effective"]["after_review_exhausted_test"] == "stop"
    assert cleared["values"]["after_review_exhausted_run"] == "stop"


@pytest.mark.parametrize("body, expected", [
    ({"after_review_exhausted_run": "pause"}, {"field": "after_review_exhausted_run", "reason": "not_a_choice"}),
    ({"after_review_exhausted_test": 1}, {"field": "after_review_exhausted_test", "reason": "not_a_string"}),
    ({"after_review_exhausted": "stop"}, {"field": "after_review_exhausted", "reason": "unknown_field"}),
])
def test_a_bad_review_exhaustion_default_is_refused(client, body, expected):
    response = client.patch("/api/v1/me/card-run-defaults", json=body)

    assert response.status_code == 422, response.text
    assert expected in response.json()["errors"]
    values = client.get("/api/v1/me/card-run-defaults").json()["values"]
    assert values["after_review_exhausted_run"] is None and values["after_review_exhausted_test"] is None


def test_a_new_card_takes_its_creators_review_exhaustion_default_and_a_test_card_stops_without_one(
        client, card_flow, admin_user):
    defaults = "/api/v1/me/card-run-defaults"
    work = flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("plain")])["keys"]["plain"]
    plain = client.get(f"/api/v1/flows/{card_flow['group_id']}/nodes/{work}/settings").json()["fields"]
    # no own default: nothing is stored and the kind's own default stands
    assert (plain["after_review_exhausted"]["value"], plain["after_review_exhausted"]["stored"]) == ("continue", False)

    assert client.patch(defaults, json={"after_review_exhausted_run": "stop"}).status_code == 200
    key = flow_graph.save_draft(card_flow, admin_user, [flow_graph.kept(flow_graph.card("plain"), work),
                                                        flow_graph.card("mine")])["keys"]["mine"]
    mine = client.get(f"/api/v1/flows/{card_flow['group_id']}/nodes/{key}/settings").json()["fields"]
    assert (mine["after_review_exhausted"]["value"], mine["after_review_exhausted"]["stored"]) == ("stop", True)
    assert mine["after_review_exhausted"]["default"] == "continue"
    again = client.get(f"/api/v1/flows/{card_flow['group_id']}/nodes/{work}/settings").json()["fields"]
    assert again["after_review_exhausted"]["value"] == "continue"            # an existing card keeps its own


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
    ({"review_count": 999}, {"field": "review_count", "reason": "not_a_choice"}),
    ({"review_count_test": 999}, {"field": "review_count_test", "reason": "not_a_choice"}),
    ({"review_count_test": "2"}, {"field": "review_count_test", "reason": "not_an_integer"}),
    ({"ai_judge_runs": 5}, {"field": "ai_judge_runs", "reason": "unknown_field"}),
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
