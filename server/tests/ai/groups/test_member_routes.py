"""Members of a group, their roles, the Supervisor and the runtime slots of a continuous run."""
import pytest

from testkit.seed import ai_groups as groups_seed


def code_of(response):
    return response.status_code, response.json()["error"]["code"]


def member_id(body, provider):
    return next(m["member_id"] for m in body["members"] if m["provider_id"] == provider["id"])


def members_url(group):
    return f"/api/v1/ai-groups/{group['ai_group_id']}/members"


def test_member_is_added_with_its_connection_status(client, group, system_ai):
    response = client.post(f"/api/v1/ai-groups/{group['ai_group_id']}/members", json={"provider_id": system_ai["id"]})

    assert response.status_code == 201
    body = response.json()
    assert body["member_count"] == 1 and body["status"] == "ok"
    member = body["members"][0]
    assert member["member_id"].startswith("aigm_")
    assert (member["provider_id"], member["provider_name"], member["status"], member["is_available"]) == (
        system_ai["id"], "System AI", "available", True)
    assert member["role_ids"] == [] and member["latest_evaluation"] is None and member["fit_score"] is None


def test_member_added_twice_is_refused(client, group, system_ai):
    groups_seed.add_member(group, system_ai)

    response = client.post(f"/api/v1/ai-groups/{group['ai_group_id']}/members", json={"provider_id": system_ai["id"]})

    assert code_of(response) == (409, "ai_group_member_exists")


@pytest.mark.parametrize("provider_id", ["", "   ", " padded "])
def test_member_with_a_blank_or_padded_id_is_refused(client, group, provider_id):
    response = client.post(members_url(group), json={"provider_id": provider_id})

    assert code_of(response) == (422, "ai_group_member_invalid")


def test_member_that_is_not_registered_is_refused(client, group):
    response = client.post(members_url(group), json={"provider_id": "prov_missing"})

    assert code_of(response) == (422, "ai_group_provider_not_found")


def test_member_that_is_switched_off_is_refused_as_unavailable(client, group, system_ai):
    groups_seed.disable_provider(system_ai)

    response = client.post(members_url(group), json={"provider_id": system_ai["id"]})

    assert code_of(response) == (422, "ai_group_provider_unavailable")


def test_users_own_ai_cannot_join_an_administrators_group(client, group, alice_ai):
    response = client.post(members_url(group), json={"provider_id": alice_ai["id"]})

    assert code_of(response) == (422, "ai_group_system_ai_only")


def test_group_holds_at_most_fifty_members(client, group, system_ai):
    groups_seed.fill_members(group, 50)

    response = client.post(members_url(group), json={"provider_id": system_ai["id"]})

    assert code_of(response) == (422, "ai_group_member_limit")


def test_member_request_with_a_malformed_body_is_refused(client, group):
    missing = client.post(members_url(group), json={})
    unknown = client.post(members_url(group), json={"provider_id": "x", "role": "lead"})

    assert missing.status_code == 422 and unknown.status_code == 422


def test_member_that_is_switched_off_later_stays_and_shows_as_unavailable(client, group, system_ai):
    groups_seed.add_member(group, system_ai)
    groups_seed.disable_provider(system_ai)

    body = client.get(f"/api/v1/ai-groups/{group['ai_group_id']}").json()

    assert [m["status"] for m in body["members"]] == ["unavailable"]
    assert body["members"][0]["is_available"] is False and body["status"] == "attention"


def test_member_is_removed_with_its_roles_slots_and_supervisor_mark(client, group, system_ai, second_ai):
    first = {"member_id": member_id(groups_seed.add_member(group, system_ai), system_ai)}
    groups_seed.add_member(group, second_ai)
    gid = group["ai_group_id"]
    role = client.post(f"/api/v1/ai-groups/{gid}/roles", json={"name": "Writer"}).json()["roles"][0]["role_id"]
    client.put(f"/api/v1/ai-groups/{gid}/members/{first['member_id']}/roles", json={"role_ids": [role]})
    client.put(f"/api/v1/ai-groups/{gid}", json={"name": "Core team", "supervisor_member_id": first["member_id"]})
    client.put(f"/api/v1/ai-groups/{gid}/runtime-binding", json={"work_executor_provider_id": system_ai["id"]})

    response = client.delete(f"/api/v1/ai-groups/{gid}/members/{first['member_id']}")

    assert response.status_code == 200
    body = response.json()
    assert [m["provider_id"] for m in body["members"]] == [second_ai["id"]]
    assert body["supervisor"] is None and body["runtime_binding"]["work_executor"] is None
    assert body["roles"][0]["member_ids"] == []


def test_removal_of_an_unknown_member_is_not_found(client, group):
    response = client.delete(f"/api/v1/ai-groups/{group['ai_group_id']}/members/aigm_missing")

    assert code_of(response) == (404, "ai_group_member_not_found")


def test_member_roles_are_replaced_as_a_set(client, group, system_ai):
    gid = group["ai_group_id"]
    member = groups_seed.add_member(group, system_ai)["members"][0]["member_id"]
    writer = client.post(f"/api/v1/ai-groups/{gid}/roles", json={"name": "Writer"}).json()["roles"][0]["role_id"]
    checker = client.post(f"/api/v1/ai-groups/{gid}/roles", json={"name": "Checker"}).json()["roles"][1]["role_id"]

    both = client.put(f"/api/v1/ai-groups/{gid}/members/{member}/roles", json={"role_ids": [writer, checker, writer]})
    one = client.put(f"/api/v1/ai-groups/{gid}/members/{member}/roles", json={"role_ids": [checker]})
    none = client.put(f"/api/v1/ai-groups/{gid}/members/{member}/roles", json={"role_ids": []})

    assert both.status_code == 200 and sorted(both.json()["members"][0]["role_ids"]) == sorted([writer, checker])
    assert both.json()["roles"][0]["member_ids"] == [member]
    assert one.json()["members"][0]["role_ids"] == [checker] and one.json()["roles"][0]["member_ids"] == []
    assert none.json()["members"][0]["role_ids"] == []


def test_member_roles_of_an_unknown_member_or_role_are_not_found(client, group, system_ai):
    gid = group["ai_group_id"]
    member = groups_seed.add_member(group, system_ai)["members"][0]["member_id"]

    no_member = client.put(f"/api/v1/ai-groups/{gid}/members/aigm_missing/roles", json={"role_ids": []})
    no_role = client.put(f"/api/v1/ai-groups/{gid}/members/{member}/roles", json={"role_ids": ["aigr_missing"]})

    assert code_of(no_member) == (404, "ai_group_member_not_found")
    assert code_of(no_role) == (404, "ai_group_role_not_found")


def test_member_roles_with_a_malformed_body_are_refused(client, group, system_ai):
    gid = group["ai_group_id"]
    member = groups_seed.add_member(group, system_ai)["members"][0]["member_id"]

    wrong = client.put(f"/api/v1/ai-groups/{gid}/members/{member}/roles", json={"role_ids": "writer"})
    missing = client.put(f"/api/v1/ai-groups/{gid}/members/{member}/roles", json={})

    assert wrong.status_code == 422 and missing.status_code == 422


def test_supervisor_is_designated_replaced_and_cleared(client, group, system_ai, second_ai):
    gid = group["ai_group_id"]
    first = member_id(groups_seed.add_member(group, system_ai), system_ai)
    second = member_id(groups_seed.add_member(group, second_ai), second_ai)

    designated = client.put(f"/api/v1/ai-groups/{gid}", json={"name": "Core team", "supervisor_member_id": first})
    kept = client.put(f"/api/v1/ai-groups/{gid}", json={"name": "Core team"})
    replaced = client.put(f"/api/v1/ai-groups/{gid}", json={"name": "Core team", "supervisor_member_id": second})
    cleared = client.put(f"/api/v1/ai-groups/{gid}", json={"name": "Core team", "supervisor_member_id": None})

    assert designated.json()["supervisor"]["member_id"] == first
    assert kept.json()["supervisor"]["member_id"] == first
    assert replaced.json()["supervisor"]["provider_id"] == second_ai["id"]
    assert cleared.json()["supervisor"] is None


def test_supervisor_must_be_a_member_of_the_group(client, group):
    response = client.put(f"/api/v1/ai-groups/{group['ai_group_id']}",
                          json={"name": "Core team", "supervisor_member_id": "aigm_missing"})

    assert code_of(response) == (422, "ai_group_supervisor_not_member")


def test_runtime_slots_are_bound_to_members_and_cleared(client, group, system_ai, second_ai):
    groups_seed.add_member(group, system_ai)
    groups_seed.add_member(group, second_ai)
    gid = group["ai_group_id"]

    bound = client.put(f"/api/v1/ai-groups/{gid}/runtime-binding",
                       json={"work_executor_provider_id": system_ai["id"], "reviewer_provider_id": second_ai["id"]})
    cleared = client.put(f"/api/v1/ai-groups/{gid}/runtime-binding", json={})

    assert bound.status_code == 200
    binding = bound.json()["runtime_binding"]
    assert binding["work_executor"]["provider_id"] == system_ai["id"] and binding["work_executor"]["status"] == "available"
    assert binding["reviewer"]["provider_id"] == second_ai["id"] and binding["reworker"] is None
    assert cleared.json()["runtime_binding"] == {"work_executor": None, "reviewer": None, "reworker": None}


def test_runtime_slot_refuses_what_is_not_a_member_or_not_usable(client, group, system_ai, second_ai, alice_ai):
    groups_seed.add_member(group, system_ai)
    url = f"/api/v1/ai-groups/{group['ai_group_id']}/runtime-binding"

    outsider = client.put(url, json={"work_executor_provider_id": second_ai["id"]})
    padded = client.put(url, json={"work_executor_provider_id": f" {system_ai['id']}"})
    personal = client.put(url, json={"work_executor_provider_id": alice_ai["id"]})
    only_reviewer = client.put(url, json={"reviewer_provider_id": system_ai["id"]})

    assert code_of(outsider) == (422, "ai_group_binding_not_member")
    assert code_of(padded) == (422, "ai_group_invalid_binding")
    assert code_of(personal) == (422, "ai_group_system_ai_only")
    assert code_of(only_reviewer) == (422, "ai_group_work_executor_required")


def test_runtime_slot_refuses_a_member_that_is_switched_off(client, group, system_ai):
    groups_seed.add_member(group, system_ai)
    groups_seed.disable_provider(system_ai)

    response = client.put(f"/api/v1/ai-groups/{group['ai_group_id']}/runtime-binding",
                          json={"work_executor_provider_id": system_ai["id"]})

    assert code_of(response) == (422, "ai_group_provider_unavailable")


def test_runtime_binding_with_an_unknown_field_is_refused(client, group):
    response = client.put(f"/api/v1/ai-groups/{group['ai_group_id']}/runtime-binding", json={"executor": "x"})

    assert response.status_code == 422


def test_member_whose_connection_is_no_longer_registered_shows_as_broken(client, group):
    groups_seed.fill_members(group, 1)

    body = client.get(f"/api/v1/ai-groups/{group['ai_group_id']}").json()

    member = body["members"][0]
    assert (member["status"], member["is_available"], member["provider_name"]) == ("broken", False, None)
    assert body["status"] == "attention"


def test_a_new_binding_replaces_the_old_one_as_a_whole(client, group, system_ai, second_ai):
    groups_seed.add_member(group, system_ai)
    groups_seed.add_member(group, second_ai)
    url = f"/api/v1/ai-groups/{group['ai_group_id']}/runtime-binding"
    client.put(url, json={"work_executor_provider_id": system_ai["id"], "reviewer_provider_id": second_ai["id"]})

    rebound = client.put(url, json={"work_executor_provider_id": system_ai["id"],
                                    "reworker_provider_id": second_ai["id"]})

    binding = rebound.json()["runtime_binding"]
    assert binding["reviewer"] is None
    assert (binding["work_executor"]["provider_id"], binding["reworker"]["provider_id"]) == (
        system_ai["id"], second_ai["id"])
