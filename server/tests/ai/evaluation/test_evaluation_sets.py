"""Evaluation sets: list, create, update and delete, who may change them and what is refused."""
import pytest

from testkit.seed import ai_evaluation as evaluation_seed


def error_of(response):
    return response.json()["error"]


def test_set_is_created_trimmed_and_listed(client, worker_user, api_client):
    created = client.post("/api/v1/ai-evaluation-sets", json={
        "name": "  Sum task ", "instruction": " Add two numbers. ", "constraints": [" keep it short ", "  ", "no deps"]})

    assert created.status_code == 201
    body = created.json()
    assert body["name"] == "Sum task" and body["instruction"] == "Add two numbers."
    assert body["constraints"] == ["keep it short", "no deps"]
    listed = api_client(worker_user).get("/api/v1/ai-evaluation-sets")
    assert listed.status_code == 200
    assert [item["set_id"] for item in listed.json()["items"]] == [body["set_id"]]


def test_sets_are_listed_by_name(client):
    for name in ("beta", "Alpha", "gamma"):
        evaluation_seed.create_set(name)

    response = client.get("/api/v1/ai-evaluation-sets")

    assert response.status_code == 200
    assert [item["name"] for item in response.json()["items"]] == ["Alpha", "beta", "gamma"]


def test_set_is_updated_in_place(client):
    created = evaluation_seed.create_set("Old name")

    response = client.put(f"/api/v1/ai-evaluation-sets/{created['set_id']}", json={
        "name": "New name", "instruction": "Changed.", "constraints": ["one"]})

    assert response.status_code == 200
    assert response.json()["set_id"] == created["set_id"]
    assert (response.json()["name"], response.json()["instruction"], response.json()["constraints"]) == (
        "New name", "Changed.", ["one"])


def test_set_keeps_its_name_when_updated_without_renaming(client):
    created = evaluation_seed.create_set("Same name")

    response = client.put(f"/api/v1/ai-evaluation-sets/{created['set_id']}", json={
        "name": "same name", "instruction": "Other text."})

    assert response.status_code == 200 and response.json()["instruction"] == "Other text."


def test_set_is_deleted(client):
    created = evaluation_seed.create_set()

    deleted = client.delete(f"/api/v1/ai-evaluation-sets/{created['set_id']}")

    assert deleted.status_code == 200 and deleted.json() == {"ok": True}
    assert client.get("/api/v1/ai-evaluation-sets").json()["items"] == []


@pytest.mark.parametrize("name", ["Dup", "dup", "  DUP  "])
def test_set_with_a_taken_name_is_refused(client, name):
    evaluation_seed.create_set("Dup")

    response = client.post("/api/v1/ai-evaluation-sets", json={"name": name, "instruction": "Text."})

    assert response.status_code == 409 and error_of(response)["code"] == "evaluation_set_name_conflict"


def test_set_cannot_be_renamed_to_the_name_of_another(client):
    evaluation_seed.create_set("First")
    second = evaluation_seed.create_set("Second")

    response = client.put(f"/api/v1/ai-evaluation-sets/{second['set_id']}", json={
        "name": "FIRST", "instruction": "Text."})

    assert response.status_code == 409 and error_of(response)["code"] == "evaluation_set_name_conflict"


@pytest.mark.parametrize("fields, expected", [
    ({"name": "  ", "instruction": "x"}, [{"field": "name", "reason": "required"}]),
    ({"name": "n", "instruction": ""}, [{"field": "instruction", "reason": "required"}]),
    ({"name": "n" * 201, "instruction": "x"}, [{"field": "name", "reason": "too_long", "max": 200}]),
    ({"name": "n", "instruction": "x" * 4001}, [{"field": "instruction", "reason": "too_long", "max": 4000}]),
    ({"name": "n", "instruction": "x", "constraints": ["c" * 4001]},
     [{"field": "constraints", "index": 0, "reason": "too_long", "max": 4000}]),
    ({"name": "n", "instruction": "x", "constraints": [f"c{i}" for i in range(101)]},
     [{"field": "constraints", "reason": "too_many", "max": 100}]),
    ({"name": " ", "instruction": " "},
     [{"field": "name", "reason": "required"}, {"field": "instruction", "reason": "required"}]),
])
def test_set_with_invalid_fields_reports_every_field(client, fields, expected):
    response = client.post("/api/v1/ai-evaluation-sets", json=fields)

    assert response.status_code == 422
    assert error_of(response)["code"] == "evaluation_set_invalid"
    assert error_of(response)["errors"] == expected


def test_update_with_invalid_fields_is_refused_and_changes_nothing(client):
    created = evaluation_seed.create_set("Keep me", instruction="Original.")

    response = client.put(f"/api/v1/ai-evaluation-sets/{created['set_id']}", json={"name": "x", "instruction": " "})

    assert response.status_code == 422 and error_of(response)["code"] == "evaluation_set_invalid"
    assert client.get("/api/v1/ai-evaluation-sets").json()["items"][0]["instruction"] == "Original."


def test_set_request_with_a_missing_or_unknown_field_is_refused(client):
    missing = client.post("/api/v1/ai-evaluation-sets", json={"name": "only a name"})
    unknown = client.post("/api/v1/ai-evaluation-sets", json={"name": "n", "instruction": "x", "owner": "me"})

    assert missing.status_code == 422
    assert unknown.status_code == 422


def test_unknown_set_is_not_found_on_update_and_delete(client):
    updated = client.put("/api/v1/ai-evaluation-sets/aies_missing", json={"name": "n", "instruction": "x"})
    deleted = client.delete("/api/v1/ai-evaluation-sets/aies_missing")

    assert updated.status_code == 404 and error_of(updated)["code"] == "evaluation_set_not_found"
    assert deleted.status_code == 404 and error_of(deleted)["code"] == "evaluation_set_not_found"


def test_set_changes_need_system_settings_permission(api_client, worker_user):
    created = evaluation_seed.create_set("Guarded")
    member = api_client(worker_user)

    create = member.post("/api/v1/ai-evaluation-sets", json={"name": "x", "instruction": "y"})
    update = member.put(f"/api/v1/ai-evaluation-sets/{created['set_id']}", json={"name": "x", "instruction": "y"})
    delete = member.delete(f"/api/v1/ai-evaluation-sets/{created['set_id']}")

    assert (create.status_code, update.status_code, delete.status_code) == (403, 403, 403)
    assert member.get("/api/v1/ai-evaluation-sets").json()["items"][0]["name"] == "Guarded"


def test_sets_need_a_session(api_client):
    anonymous = api_client()

    listed = anonymous.get("/api/v1/ai-evaluation-sets")
    created = anonymous.post("/api/v1/ai-evaluation-sets", json={"name": "x", "instruction": "y"})

    assert (listed.status_code, created.status_code) == (401, 401)
