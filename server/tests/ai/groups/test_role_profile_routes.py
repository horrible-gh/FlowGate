"""Role profiles of a role group: the common row, one row per document type, and the AI each role takes."""
import pytest

from testkit.seed import ai_groups as groups_seed

ROLES = ("instruction", "execution", "review")


def code_of(response):
    return response.status_code, response.json()["error"]["code"]


def row_of(body, type_key):
    return next(item for item in body["items"] if item["type_key"] == type_key)


def test_new_role_group_has_only_the_common_row_with_unset_roles(client, role_group):
    response = client.get(f"/api/v1/ai-groups/{role_group['ai_group_id']}/role-profiles")

    assert response.status_code == 200
    body = response.json()
    assert (body["ai_group_id"], body["owner_scope"], body["can_edit"]) == (role_group["ai_group_id"], "system", True)
    assert [item["type_key"] for item in body["items"]] == ["common"]
    assert body["items"][0]["roles"] == {role: {"kind": "unset"} for role in ROLES}
    assert body["review_counts"] == {"common": {"review_count": None, "effective_review_count": 0, "source": "default"}}


def test_options_offer_document_types_system_ai_and_review_count_choices(client, role_group, system_ai, alice_ai):
    response = client.get(f"/api/v1/ai-groups/{role_group['ai_group_id']}/role-profile-options")

    assert response.status_code == 200
    body = response.json()
    types = {item["type_key"]: item["label"] for item in body["types"]}
    assert "D" in types and "common" not in types
    offered = {item["provider_id"] for item in body["providers"]}
    assert system_ai["id"] in offered and alice_ai["id"] not in offered
    assert 0 in body["review_count_choices"] and -1 not in body["review_count_choices"]
    assert body["review_count_default"] == 0


def test_options_label_the_types_in_the_requested_language(client, role_group):
    url = f"/api/v1/ai-groups/{role_group['ai_group_id']}/role-profile-options"

    korean = client.get(url).json()["types"]
    english = client.get(url + "?locale=en").json()["types"]

    assert [item["type_key"] for item in korean] == [item["type_key"] for item in english]
    assert korean != english
    assert client.get(url + "?locale=fr").status_code == 422


def test_document_type_row_is_added_once(client, role_group):
    gid = role_group["ai_group_id"]

    added = client.put(f"/api/v1/ai-groups/{gid}/role-profiles/D")
    again = client.put(f"/api/v1/ai-groups/{gid}/role-profiles/D")

    assert added.status_code == 200 and again.status_code == 200
    assert [item["type_key"] for item in again.json()["items"]] == ["common", "D"]
    assert row_of(again.json(), "D")["roles"] == {role: {"kind": "inherit"} for role in ROLES}
    assert row_of(again.json(), "D")["position"] == 1


@pytest.mark.parametrize("type_key", ["bogus", "COMMON_", "basic design"])
def test_row_for_an_unknown_document_type_is_refused(client, role_group, type_key):
    response = client.put(f"/api/v1/ai-groups/{role_group['ai_group_id']}/role-profiles/{type_key}")

    assert code_of(response) == (422, "ai_role_profile_type_invalid")


def test_common_row_cannot_be_added_again_or_removed(client, role_group):
    gid = role_group["ai_group_id"]

    added = client.put(f"/api/v1/ai-groups/{gid}/role-profiles/common")
    removed = client.delete(f"/api/v1/ai-groups/{gid}/role-profiles/common")

    assert added.status_code == 200 and [item["type_key"] for item in added.json()["items"]] == ["common"]
    assert code_of(removed) == (409, "ai_role_profile_common_required")


def test_document_type_row_is_removed(client, role_group):
    gid = role_group["ai_group_id"]
    client.put(f"/api/v1/ai-groups/{gid}/role-profiles/D")

    removed = client.delete(f"/api/v1/ai-groups/{gid}/role-profiles/D")

    assert removed.status_code == 200
    assert [item["type_key"] for item in removed.json()["items"]] == ["common"]


def test_role_takes_a_system_ai_or_is_marked_not_used(client, role_group, system_ai):
    gid = role_group["ai_group_id"]
    client.put(f"/api/v1/ai-groups/{gid}/role-profiles/D")

    common = client.put(f"/api/v1/ai-groups/{gid}/role-profiles/common/roles/execution",
                        json={"kind": "assigned", "provider_id": system_ai["id"]})
    typed = client.put(f"/api/v1/ai-groups/{gid}/role-profiles/D/roles/review", json={"kind": "not_used"})

    assert common.status_code == 200
    execution = row_of(common.json(), "common")["roles"]["execution"]
    assert (execution["kind"], execution["provider_id"], execution["provider_name"], execution["status"]) == (
        "assigned", system_ai["id"], "System AI", "available")
    assert typed.status_code == 200
    assert row_of(typed.json(), "D")["roles"]["review"] == {"kind": "not_used"}
    assert row_of(typed.json(), "common")["roles"]["instruction"] == {"kind": "unset"}


def test_role_cell_can_go_back_to_unset_or_inherit(client, role_group, system_ai):
    gid = role_group["ai_group_id"]
    client.put(f"/api/v1/ai-groups/{gid}/role-profiles/D")
    client.put(f"/api/v1/ai-groups/{gid}/role-profiles/common/roles/review", json={"kind": "not_used"})
    client.put(f"/api/v1/ai-groups/{gid}/role-profiles/D/roles/review",
               json={"kind": "assigned", "provider_id": system_ai["id"]})

    common = client.put(f"/api/v1/ai-groups/{gid}/role-profiles/common/roles/review", json={"kind": "unset"})
    typed = client.put(f"/api/v1/ai-groups/{gid}/role-profiles/D/roles/review", json={"kind": "inherit"})

    assert row_of(common.json(), "common")["roles"]["review"] == {"kind": "unset"}
    assert row_of(typed.json(), "D")["roles"]["review"] == {"kind": "inherit"}


@pytest.mark.parametrize("type_key, value", [
    ("common", {"kind": "inherit"}),
    ("D", {"kind": "unset"}),
    ("common", {"kind": "assigned"}),
    ("common", {"kind": "assigned", "provider_id": "  "}),
    ("common", {"kind": "assigned", "provider_id": " padded "}),
    ("common", {"kind": "not_used", "provider_id": "prov_any"}),
])
def test_role_cell_with_a_value_the_row_does_not_allow_is_refused(client, role_group, type_key, value):
    gid = role_group["ai_group_id"]
    client.put(f"/api/v1/ai-groups/{gid}/role-profiles/D")

    response = client.put(f"/api/v1/ai-groups/{gid}/role-profiles/{type_key}/roles/execution", json=value)

    assert code_of(response) == (422, "ai_role_profile_value_invalid")


def test_role_cell_of_an_unknown_role_is_refused(client, role_group):
    response = client.put(f"/api/v1/ai-groups/{role_group['ai_group_id']}/role-profiles/common/roles/approval",
                          json={"kind": "not_used"})

    assert code_of(response) == (422, "ai_role_profile_role_invalid")


def test_role_cell_with_a_malformed_body_is_refused(client, role_group):
    url = f"/api/v1/ai-groups/{role_group['ai_group_id']}/role-profiles/common/roles/review"

    unknown_kind = client.put(url, json={"kind": "maybe"})
    extra = client.put(url, json={"kind": "not_used", "note": "x"})
    empty = client.put(url, json={})

    assert unknown_kind.status_code == 422 and extra.status_code == 422 and empty.status_code == 422


def test_role_cell_of_a_row_that_was_not_added_is_not_found(client, role_group):
    response = client.put(f"/api/v1/ai-groups/{role_group['ai_group_id']}/role-profiles/protocol/roles/review",
                          json={"kind": "not_used"})

    assert code_of(response) == (404, "ai_role_profile_not_found")


def test_role_cell_refuses_an_ai_that_is_unknown_switched_off_or_personal(client, role_group, system_ai, second_ai, alice_ai):
    gid = role_group["ai_group_id"]
    groups_seed.disable_provider(second_ai)
    url = f"/api/v1/ai-groups/{gid}/role-profiles/common/roles/review"

    unknown = client.put(url, json={"kind": "assigned", "provider_id": "prov_missing"})
    off = client.put(url, json={"kind": "assigned", "provider_id": second_ai["id"]})
    personal = client.put(url, json={"kind": "assigned", "provider_id": alice_ai["id"]})

    assert code_of(unknown) == (422, "ai_group_provider_unavailable")
    assert code_of(off) == (422, "ai_group_provider_unavailable")
    assert code_of(personal) == (422, "ai_group_system_ai_only")


def test_assigned_ai_that_is_switched_off_later_is_kept_and_can_be_confirmed_again(client, role_group, system_ai):
    gid = role_group["ai_group_id"]
    url = f"/api/v1/ai-groups/{gid}/role-profiles/common/roles/review"
    client.put(url, json={"kind": "assigned", "provider_id": system_ai["id"]})
    groups_seed.disable_provider(system_ai)

    shown = client.get(f"/api/v1/ai-groups/{gid}/role-profiles").json()
    again = client.put(url, json={"kind": "assigned", "provider_id": system_ai["id"]})

    review = row_of(shown, "common")["roles"]["review"]
    assert (review["status"], review["provider_name"]) == ("unavailable", "System AI")
    assert again.status_code == 200
    assert row_of(again.json(), "common")["roles"]["review"]["provider_id"] == system_ai["id"]


def test_general_group_has_no_role_profiles(client, group):
    gid = group["ai_group_id"]
    results = [
        client.get(f"/api/v1/ai-groups/{gid}/role-profiles"),
        client.get(f"/api/v1/ai-groups/{gid}/role-profile-options"),
        client.put(f"/api/v1/ai-groups/{gid}/role-profiles/D"),
        client.put(f"/api/v1/ai-groups/{gid}/role-profiles/common/roles/review", json={"kind": "not_used"}),
        client.delete(f"/api/v1/ai-groups/{gid}/role-profiles/D"),
    ]

    assert [code_of(response) for response in results] == [(409, "ai_role_group_required")] * 5


def test_role_profiles_of_an_unknown_group_are_not_found(client):
    response = client.get("/api/v1/ai-groups/aig_missing/role-profiles")

    assert code_of(response) == (404, "ai_group_not_found")


def test_user_reads_an_administrators_role_profiles_but_cannot_change_them(api_client, alice, role_group):
    own = api_client(alice)
    gid = role_group["ai_group_id"]

    read = own.get(f"/api/v1/ai-groups/{gid}/role-profiles")
    results = [own.put(f"/api/v1/ai-groups/{gid}/role-profiles/D"),
               own.put(f"/api/v1/ai-groups/{gid}/role-profiles/common/roles/review", json={"kind": "not_used"}),
               own.put(f"/api/v1/ai-groups/{gid}/role-profiles/common/review-count", json={"review_count": 0}),
               own.delete(f"/api/v1/ai-groups/{gid}/role-profiles/D")]

    assert read.status_code == 200 and read.json()["can_edit"] is False
    assert [code_of(response) for response in results] == [(403, "ai_group_edit_forbidden")] * 4


def test_user_builds_the_profiles_of_their_own_role_group_with_their_own_ai(api_client, alice, system_ai, alice_ai):
    own = api_client(alice)
    gid = groups_seed.create_group(alice, name="Alice roles", group_type="role")["ai_group_id"]

    options = own.get(f"/api/v1/ai-groups/{gid}/role-profile-options")
    cell = own.put(f"/api/v1/ai-groups/{gid}/role-profiles/common/roles/execution",
                   json={"kind": "assigned", "provider_id": alice_ai["id"]})

    assert {system_ai["id"], alice_ai["id"]} <= {item["provider_id"] for item in options.json()["providers"]}
    assert cell.status_code == 200
    assert (cell.json()["owner_scope"], cell.json()["can_edit"]) == ("user", True)


def test_role_profiles_need_a_session(api_client, role_group):
    anonymous = api_client()
    gid = role_group["ai_group_id"]

    results = [anonymous.get(f"/api/v1/ai-groups/{gid}/role-profiles"),
               anonymous.get(f"/api/v1/ai-groups/{gid}/role-profile-options"),
               anonymous.put(f"/api/v1/ai-groups/{gid}/role-profiles/D"),
               anonymous.put(f"/api/v1/ai-groups/{gid}/role-profiles/common/roles/review", json={"kind": "not_used"}),
               anonymous.put(f"/api/v1/ai-groups/{gid}/role-profiles/common/review-count", json={"review_count": 0}),
               anonymous.delete(f"/api/v1/ai-groups/{gid}/role-profiles/D")]

    assert [response.status_code for response in results] == [401] * 6
