"""Custom roles of a group: create, update, delete and what each refuses."""
import pytest

from testkit.seed import ai_groups as groups_seed


def code_of(response):
    return response.status_code, response.json()["error"]["code"]


def test_role_is_created_with_trimmed_fields_and_ordered_criteria(client, group):
    response = client.post(f"/api/v1/ai-groups/{group['ai_group_id']}/roles", json={
        "name": " Reviewer ", "description": " Checks work. ", "criteria": ["verification", "reasoning", "reasoning"]})

    assert response.status_code == 201
    body = response.json()
    assert body["role_count"] == 1
    role = body["roles"][0]
    assert role["role_id"].startswith("aigr_")
    assert (role["name"], role["description"], role["position"]) == ("Reviewer", "Checks work.", 1)
    assert role["criteria"] == ["reasoning", "verification"] and role["member_ids"] == []


def test_role_without_criteria_relies_on_all_of_them(client, group):
    response = client.post(f"/api/v1/ai-groups/{group['ai_group_id']}/roles", json={"name": "Generalist"})

    assert response.status_code == 201 and response.json()["roles"][0]["criteria"] == []


def test_roles_keep_their_creation_order(client, group):
    gid = group["ai_group_id"]
    for name in ("First", "Second", "Third"):
        assert client.post(f"/api/v1/ai-groups/{gid}/roles", json={"name": name}).status_code == 201

    roles = client.get(f"/api/v1/ai-groups/{gid}").json()["roles"]

    assert [(role["name"], role["position"]) for role in roles] == [("First", 1), ("Second", 2), ("Third", 3)]


def test_role_is_updated_in_place(client, group):
    gid = group["ai_group_id"]
    role = client.post(f"/api/v1/ai-groups/{gid}/roles", json={"name": "Writer"}).json()["roles"][0]

    response = client.put(f"/api/v1/ai-groups/{gid}/roles/{role['role_id']}", json={
        "name": "Author", "description": "Writes.", "criteria": ["execution"]})

    assert response.status_code == 200
    updated = response.json()["roles"][0]
    assert (updated["role_id"], updated["name"], updated["description"], updated["criteria"]) == (
        role["role_id"], "Author", "Writes.", ["execution"])


def test_role_keeps_its_name_when_updated_with_a_different_case(client, group):
    gid = group["ai_group_id"]
    role = client.post(f"/api/v1/ai-groups/{gid}/roles", json={"name": "Writer"}).json()["roles"][0]

    response = client.put(f"/api/v1/ai-groups/{gid}/roles/{role['role_id']}", json={"name": "WRITER"})

    assert response.status_code == 200 and response.json()["roles"][0]["name"] == "WRITER"


def test_role_is_deleted_and_leaves_its_members(client, group, system_ai):
    gid = group["ai_group_id"]
    member = groups_seed.add_member(group, system_ai)["members"][0]["member_id"]
    role = client.post(f"/api/v1/ai-groups/{gid}/roles", json={"name": "Writer"}).json()["roles"][0]["role_id"]
    client.put(f"/api/v1/ai-groups/{gid}/members/{member}/roles", json={"role_ids": [role]})

    response = client.delete(f"/api/v1/ai-groups/{gid}/roles/{role}")

    assert response.status_code == 200
    assert response.json()["roles"] == [] and response.json()["members"][0]["role_ids"] == []


@pytest.mark.parametrize("name", ["Writer", "writer", " WRITER "])
def test_role_with_a_taken_name_is_refused(client, group, name):
    gid = group["ai_group_id"]
    client.post(f"/api/v1/ai-groups/{gid}/roles", json={"name": "Writer"})

    response = client.post(f"/api/v1/ai-groups/{gid}/roles", json={"name": name})

    assert code_of(response) == (409, "ai_group_role_name_conflict")


def test_role_cannot_be_renamed_to_the_name_of_another(client, group):
    gid = group["ai_group_id"]
    client.post(f"/api/v1/ai-groups/{gid}/roles", json={"name": "Writer"})
    other = client.post(f"/api/v1/ai-groups/{gid}/roles", json={"name": "Checker"}).json()["roles"][1]

    response = client.put(f"/api/v1/ai-groups/{gid}/roles/{other['role_id']}", json={"name": "writer"})

    assert code_of(response) == (409, "ai_group_role_name_conflict")


def test_role_name_is_free_again_in_another_group(client, group):
    other = groups_seed.create_group(name="Other team")
    client.post(f"/api/v1/ai-groups/{group['ai_group_id']}/roles", json={"name": "Writer"})

    response = client.post(f"/api/v1/ai-groups/{other['ai_group_id']}/roles", json={"name": "Writer"})

    assert response.status_code == 201


@pytest.mark.parametrize("fields, code", [
    ({"name": "  "}, "ai_group_role_name_required"),
    ({"name": "n" * 101}, "ai_group_role_invalid"),
    ({"name": "ok", "description": "d" * 2001}, "ai_group_role_invalid"),
    ({"name": "ok", "criteria": ["telepathy"]}, "ai_group_role_invalid"),
])
def test_role_with_invalid_fields_is_refused(client, group, fields, code):
    response = client.post(f"/api/v1/ai-groups/{group['ai_group_id']}/roles", json=fields)

    assert code_of(response) == (422, code)
    assert client.get(f"/api/v1/ai-groups/{group['ai_group_id']}").json()["roles"] == []


def test_update_with_invalid_fields_changes_nothing(client, group):
    gid = group["ai_group_id"]
    role = client.post(f"/api/v1/ai-groups/{gid}/roles", json={"name": "Writer"}).json()["roles"][0]

    response = client.put(f"/api/v1/ai-groups/{gid}/roles/{role['role_id']}", json={"name": "Writer", "criteria": ["x"]})

    assert code_of(response) == (422, "ai_group_role_invalid")
    assert client.get(f"/api/v1/ai-groups/{gid}").json()["roles"][0]["criteria"] == []


def test_group_holds_at_most_fifty_roles(client, group):
    groups_seed.fill_roles(group, 50)

    response = client.post(f"/api/v1/ai-groups/{group['ai_group_id']}/roles", json={"name": "One too many"})

    assert code_of(response) == (422, "ai_group_role_limit")


@pytest.mark.parametrize("body", [{}, {"name": "x", "criteria": "reasoning"}, {"name": "x", "color": "red"}])
def test_role_with_a_malformed_body_is_refused(client, group, body):
    response = client.post(f"/api/v1/ai-groups/{group['ai_group_id']}/roles", json=body)

    assert response.status_code == 422


def test_unknown_role_is_not_found_on_update_and_delete(client, group):
    gid = group["ai_group_id"]

    updated = client.put(f"/api/v1/ai-groups/{gid}/roles/aigr_missing", json={"name": "x"})
    deleted = client.delete(f"/api/v1/ai-groups/{gid}/roles/aigr_missing")

    assert code_of(updated) == (404, "ai_group_role_not_found")
    assert code_of(deleted) == (404, "ai_group_role_not_found")


def test_role_of_another_group_is_not_found_here(client, group):
    other = groups_seed.create_group(name="Other team")
    role = client.post(f"/api/v1/ai-groups/{other['ai_group_id']}/roles", json={"name": "Writer"}).json()["roles"][0]

    response = client.delete(f"/api/v1/ai-groups/{group['ai_group_id']}/roles/{role['role_id']}")

    assert code_of(response) == (404, "ai_group_role_not_found")
