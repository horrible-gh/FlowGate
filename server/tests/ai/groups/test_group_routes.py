"""AI group routes: list, read, create, update and delete a group, and what each refuses."""
import pytest

from testkit.seed import ai_groups as groups_seed


def error_of(response):
    return response.json()["error"]


def code_of(response):
    return response.status_code, error_of(response)["code"]


def test_group_is_created_empty_with_trimmed_fields(client):
    response = client.post("/api/v1/ai-groups", json={"name": "  Delivery team ", "description": " Ships work. "})

    assert response.status_code == 201
    body = response.json()
    assert body["ai_group_id"].startswith("aig_")
    assert (body["name"], body["description"], body["group_type"]) == ("Delivery team", "Ships work.", "general")
    assert (body["owner_scope"], body["can_edit"], body["enabled"], body["is_default"]) == ("system", True, True, False)
    assert (body["members"], body["roles"], body["supervisor"], body["status"]) == ([], [], None, "empty")
    assert body["runtime_binding"] == {"work_executor": None, "reviewer": None, "reworker": None}
    assert body["member_count"] == 0 and body["role_count"] == 0


def test_group_is_listed_and_read_by_id(client, group):
    listed = client.get("/api/v1/ai-groups")
    read = client.get(f"/api/v1/ai-groups/{group['ai_group_id']}")

    assert listed.status_code == 200
    assert [item["ai_group_id"] for item in listed.json()["items"]] == [group["ai_group_id"]]
    assert read.status_code == 200 and read.json()["name"] == "Core team"


def test_group_is_updated_in_place(client, group):
    response = client.put(f"/api/v1/ai-groups/{group['ai_group_id']}", json={"name": "Renamed", "description": "New text"})

    assert response.status_code == 200
    assert (response.json()["name"], response.json()["description"]) == ("Renamed", "New text")
    assert response.json()["ai_group_id"] == group["ai_group_id"]


def test_update_keeps_an_omitted_description_and_clears_a_null_one(client):
    created = groups_seed.create_group(name="Described", description="Something")
    url = f"/api/v1/ai-groups/{created['ai_group_id']}"

    kept = client.put(url, json={"name": "Described"})
    cleared = client.put(url, json={"name": "Described", "description": None})

    assert kept.status_code == 200 and kept.json()["description"] == "Something"
    assert cleared.status_code == 200 and cleared.json()["description"] is None


def test_group_is_deleted_with_everything_in_it(client, group, system_ai):
    groups_seed.add_member(group, system_ai)

    deleted = client.delete(f"/api/v1/ai-groups/{group['ai_group_id']}")

    assert deleted.status_code == 204 and deleted.content == b""
    assert code_of(client.get(f"/api/v1/ai-groups/{group['ai_group_id']}")) == (404, "ai_group_not_found")
    assert client.get("/api/v1/ai-groups").json()["items"] == []


@pytest.mark.parametrize("name", ["Core team", "core TEAM", "  Core Team  ", "\uff23ore team"])
def test_group_with_a_taken_name_is_refused(client, group, name):
    response = client.post("/api/v1/ai-groups", json={"name": name})

    assert code_of(response) == (409, "ai_group_name_conflict")


def test_group_cannot_be_renamed_to_the_name_of_another(client, group):
    other = groups_seed.create_group(name="Other team")

    response = client.put(f"/api/v1/ai-groups/{other['ai_group_id']}", json={"name": "CORE TEAM"})

    assert code_of(response) == (409, "ai_group_name_conflict")


def test_group_keeps_its_name_when_updated_with_a_different_case(client, group):
    response = client.put(f"/api/v1/ai-groups/{group['ai_group_id']}", json={"name": "core team"})

    assert response.status_code == 200 and response.json()["name"] == "core team"


@pytest.mark.parametrize("fields, code", [
    ({"name": "   "}, "ai_group_name_required"),
    ({"name": "n" * 201}, "ai_group_validation_failed"),
    ({"name": "ok", "description": "d" * 2001}, "ai_group_validation_failed"),
])
def test_group_with_an_invalid_name_or_description_is_refused(client, fields, code):
    created = client.post("/api/v1/ai-groups", json=fields)

    assert code_of(created) == (422, code)


@pytest.mark.parametrize("fields", [{}, {"name": "x", "group_type": "other"}, {"name": "x", "owner_scope": "all"},
                                    {"name": "x", "enabled": True}, {"name": 5}])
def test_group_request_with_a_malformed_body_is_refused(client, fields):
    response = client.post("/api/v1/ai-groups", json=fields)

    assert response.status_code == 422


def test_update_with_a_malformed_body_is_refused(client, group):
    missing = client.put(f"/api/v1/ai-groups/{group['ai_group_id']}", json={"description": "no name"})
    unknown = client.put(f"/api/v1/ai-groups/{group['ai_group_id']}", json={"name": "x", "enabled": False})

    assert missing.status_code == 422 and unknown.status_code == 422


def test_update_cannot_change_the_group_type(client, group):
    response = client.put(f"/api/v1/ai-groups/{group['ai_group_id']}", json={"name": "Core team", "group_type": "role"})

    assert code_of(response) == (409, "ai_group_type_immutable")


def test_update_may_repeat_the_group_type(client, group):
    response = client.put(f"/api/v1/ai-groups/{group['ai_group_id']}", json={"name": "Core 2", "group_type": "general"})

    assert response.status_code == 200 and response.json()["name"] == "Core 2"


def test_second_role_group_of_the_same_owner_is_refused(client, role_group):
    response = client.post("/api/v1/ai-groups", json={"name": "Another role group", "group_type": "role"})

    assert code_of(response) == (409, "ai_role_group_exists")


def test_role_group_is_created_with_its_type(client):
    response = client.post("/api/v1/ai-groups", json={"name": "Roles", "group_type": "role"})

    assert response.status_code == 201 and response.json()["group_type"] == "role"


def test_unknown_group_is_not_found_on_every_route(client):
    results = [
        client.get("/api/v1/ai-groups/aig_missing"),
        client.put("/api/v1/ai-groups/aig_missing", json={"name": "x"}),
        client.put("/api/v1/ai-groups/aig_missing/state", json={"enabled": False}),
        client.delete("/api/v1/ai-groups/aig_missing"),
    ]

    assert [code_of(response) for response in results] == [(404, "ai_group_not_found")] * 4


def test_groups_need_a_session(api_client, group):
    anonymous = api_client()
    gid = group["ai_group_id"]

    results = [anonymous.get("/api/v1/ai-groups"), anonymous.get(f"/api/v1/ai-groups/{gid}"),
               anonymous.post("/api/v1/ai-groups", json={"name": "x"}),
               anonymous.put(f"/api/v1/ai-groups/{gid}", json={"name": "x"}),
               anonymous.delete(f"/api/v1/ai-groups/{gid}")]

    assert [response.status_code for response in results] == [401] * 5


def test_group_name_whose_hash_is_held_by_a_different_name_is_a_server_error_not_a_conflict(client):
    groups_seed.create_group_with_hash_collision("Hash twin")

    created = client.post("/api/v1/ai-groups", json={"name": "Hash twin"})
    other = groups_seed.create_group(name="Other team")
    renamed = client.put(f"/api/v1/ai-groups/{other['ai_group_id']}", json={"name": "HASH TWIN"})

    assert code_of(created) == (500, "ai_group_hash_collision")
    assert code_of(renamed) == (500, "ai_group_hash_collision")
    assert [item["name"] for item in client.get("/api/v1/ai-groups").json()["items"]
            if item["name"] in ("Hash twin", "HASH TWIN")] == []
