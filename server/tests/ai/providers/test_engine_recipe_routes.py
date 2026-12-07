"""Engine recipe routes: the help list workers read, recipe CRUD with tombstones, and the project view."""
import pytest

from flowgate.ai.providers import engine_recipe
from testkit import seed
from testkit.seed import ai_providers as provider_seed

RECIPE = {"engine": "Deno", "label": "Deno test", "setup": "deno cache main.ts", "run_example": "deno test",
          "notes": "needs deno"}
RECIPE_FIELDS = {"id", "engine", "label", "setup", "run_example", "notes", "origin", "last_success_run_id",
                 "last_success_at", "updated_by", "created_at", "updated_at"}


@pytest.fixture
def worker(document, admin_user, api_client):
    """A client that holds the edit token of an AI worker (its owner may read the project)."""
    return api_client(token=seed.tokens.issue_worker_token(document, admin_user)["raw_token"])


@pytest.fixture
def stranger(document, outsider, api_client):
    """A client with a worker token whose owner has no role in the project."""
    return api_client(token=seed.tokens.issue_worker_token(document, outsider)["raw_token"])


@pytest.fixture
def recipe(client):
    response = client.post("/api/v1/engine-recipes", json=RECIPE)
    assert response.status_code == 201
    return response.json()["recipe"]


def test_help_lists_the_active_recipes_by_engine(client):
    response = client.get("/api/v1/test-commands/help")

    assert response.status_code == 200
    body = response.json()
    engines = [item["engine"] for item in body["recipes"]]
    assert body["ok"] is True and body["total"] == len(engines) and engines == sorted(engines)
    assert {"pytest", "npm"} <= set(engines)
    assert all(set(item) == RECIPE_FIELDS for item in body["recipes"])
    assert next(item for item in body["recipes"] if item["engine"] == "pytest")["origin"] == "seed"


def test_help_of_one_engine_matches_it_exactly_and_an_unknown_engine_is_empty_not_missing(client):
    single = client.get("/api/v1/test-commands/help", params={"engine": "  PyTest "})
    unknown = client.get("/api/v1/test-commands/help", params={"engine": "cobol"})

    assert single.status_code == 200 and [item["engine"] for item in single.json()["recipes"]] == ["pytest"]
    assert unknown.status_code == 200 and unknown.json() == {"ok": True, "recipes": [], "total": 0}


def test_help_is_open_to_a_worker_token(worker):
    response = worker.get("/api/v1/test-commands/help", params={"engine": "npm"})

    assert response.status_code == 200 and response.json()["total"] == 1


@pytest.mark.parametrize("method, path", [
    ("GET", "/api/v1/test-commands/help"), ("POST", "/api/v1/engine-recipes"),
    ("PATCH", "/api/v1/engine-recipes/1"), ("DELETE", "/api/v1/engine-recipes/1")])
def test_every_recipe_route_refuses_a_request_without_credentials(api_client, method, path):
    response = api_client().request(method, path, json={} if method in ("POST", "PATCH") else None)

    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated"}


@pytest.mark.parametrize("method, path", [
    ("GET", "/api/v1/test-commands/help"), ("POST", "/api/v1/engine-recipes"),
    ("PATCH", "/api/v1/engine-recipes/1"), ("DELETE", "/api/v1/engine-recipes/1")])
def test_every_recipe_route_refuses_a_worker_token_whose_owner_cannot_read_the_project(stranger, method, path):
    response = stranger.request(method, path, json={"engine": "x", "setup": "y"} if method != "GET" else None)

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}


def test_help_refuses_a_bearer_that_is_neither_a_token_nor_a_session(api_client):
    response = api_client(token="not-a-token").get("/api/v1/test-commands/help")

    assert response.status_code == 401 and "detail" in response.json()


def test_create_registers_a_recipe_under_its_normalized_engine(client, admin_user):
    response = client.post("/api/v1/engine-recipes", json=RECIPE)

    assert response.status_code == 201
    created = response.json()["recipe"]
    assert response.json()["ok"] is True and set(created) == RECIPE_FIELDS
    assert (created["engine"], created["origin"], created["updated_by"]) == ("deno", "worker", admin_user["user_id"])
    assert (created["setup"], created["run_example"], created["notes"]) == ("deno cache main.ts", "deno test", "needs deno")
    listed = client.get("/api/v1/test-commands/help", params={"engine": "deno"}).json()
    assert listed["recipes"] == [created]


def test_create_by_a_worker_token_records_the_token_as_the_author(api_client, document, admin_user):
    issued = seed.tokens.issue_worker_token(document, admin_user)

    response = api_client(token=issued["raw_token"]).post("/api/v1/engine-recipes", json=RECIPE)

    assert response.status_code == 201
    assert response.json()["recipe"]["updated_by"] == issued["token_id"]


def test_create_of_an_engine_that_is_already_active_is_a_conflict(client, recipe):
    response = client.post("/api/v1/engine-recipes", json={**RECIPE, "engine": "  DENO ", "setup": "other"})

    assert response.status_code == 409
    error = response.json()["error"]
    assert response.json()["ok"] is False and error["code"] == "engine_recipe_conflict" and "deno" in error["message"]


@pytest.mark.parametrize("fields", [
    {"engine": ""}, {"engine": "   "}, {"engine": "x" * 51}, {"setup": ""}, {"setup": "  \n "},
    {"setup": "s" * 1001}, {"engine": None}, {"setup": None}])
def test_create_with_a_missing_or_oversized_field_is_refused(client, fields):
    response = client.post("/api/v1/engine-recipes", json={**RECIPE, **fields})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "engine_recipe_invalid"
    assert client.get("/api/v1/test-commands/help", params={"engine": "deno"}).json()["total"] == 0


def test_create_with_a_field_of_the_wrong_type_is_refused_by_validation(client):
    response = client.post("/api/v1/engine-recipes", json={"engine": 5, "setup": "x"})

    assert response.status_code == 422 and response.json()["detail"][0]["loc"] == ["body", "engine"]


def test_create_truncates_long_labels_and_notes(client):
    response = client.post("/api/v1/engine-recipes", json={**RECIPE, "label": "l" * 150, "notes": "n" * 600,
                                                           "run_example": "r" * 600})

    created = response.json()["recipe"]
    assert (len(created["label"]), len(created["notes"]), len(created["run_example"])) == (100, 500, 500)


def test_patch_changes_the_editable_fields_and_stamps_the_editor(client, admin_user, recipe):
    response = client.patch(f"/api/v1/engine-recipes/{recipe['id']}",
                            json={"notes": "needs deno on PATH", "setup": "  deno   cache  x.ts "})

    assert response.status_code == 200
    patched = response.json()["recipe"]
    assert (patched["notes"], patched["setup"], patched["label"]) == ("needs deno on PATH", "deno cache x.ts", "Deno test")
    assert patched["updated_by"] == admin_user["user_id"] and patched["engine"] == "deno"


def test_patch_that_repeats_the_engine_under_other_spelling_is_accepted(client, recipe):
    response = client.patch(f"/api/v1/engine-recipes/{recipe['id']}", json={"engine": " DENO", "label": "again"})

    assert response.status_code == 200 and response.json()["recipe"]["label"] == "again"


@pytest.mark.parametrize("fields", [{"engine": "denoland"}, {"setup": "  "}, {"setup": "s" * 1001}])
def test_patch_that_renames_the_engine_or_blanks_the_setup_is_refused(client, recipe, fields):
    response = client.patch(f"/api/v1/engine-recipes/{recipe['id']}", json=fields)

    assert response.status_code == 422 and response.json()["error"]["code"] == "engine_recipe_invalid"
    assert client.get("/api/v1/test-commands/help", params={"engine": "deno"}).json()["recipes"] == [recipe]


def test_patch_of_a_missing_recipe_is_not_found(client):
    response = client.patch("/api/v1/engine-recipes/999999", json={"notes": "x"})

    assert response.status_code == 404
    assert response.json()["error"] == {"code": "engine_recipe_not_found", "message": "no active recipe: 999999"}


def test_patch_with_an_id_that_is_not_a_number_is_refused_by_validation(client):
    response = client.patch("/api/v1/engine-recipes/abc", json={"notes": "x"})

    assert response.status_code == 422 and response.json()["detail"][0]["loc"] == ["path", "recipe_id"]


def test_delete_suppresses_the_recipe_and_a_second_delete_finds_nothing(client, recipe):
    response = client.delete(f"/api/v1/engine-recipes/{recipe['id']}")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "suppressed": True, "id": recipe["id"]}
    assert client.get("/api/v1/test-commands/help", params={"engine": "deno"}).json()["total"] == 0
    again = client.delete(f"/api/v1/engine-recipes/{recipe['id']}")
    assert again.status_code == 404 and again.json()["error"]["code"] == "engine_recipe_not_found"
    assert client.patch(f"/api/v1/engine-recipes/{recipe['id']}", json={"notes": "x"}).status_code == 404


def test_delete_with_an_id_that_is_not_a_number_is_refused_by_validation(client):
    response = client.delete("/api/v1/engine-recipes/abc")

    assert response.status_code == 422 and response.json()["detail"][0]["loc"] == ["path", "recipe_id"]


def test_create_of_a_suppressed_engine_revives_the_same_recipe(client, recipe):
    client.delete(f"/api/v1/engine-recipes/{recipe['id']}")

    response = client.post("/api/v1/engine-recipes", json={**RECIPE, "label": "Deno again"})

    assert response.status_code == 201
    revived = response.json()["recipe"]
    assert revived["id"] == recipe["id"] and revived["label"] == "Deno again"


def test_project_view_flags_the_recipes_a_run_of_the_project_learned_from(client, project, other_project, document):
    run = provider_seed.finished_test_run(document["doc_id"], status="passed", passed=1)
    engine_recipe.reflect_from_passed_run(
        {"doc_id": document["doc_id"], "content": "engine: gotest-new"}, run,
        [{"kind": "setup", "cmd": "go mod download"}, {"kind": "case", "cmd": "go test ./..."}])

    mine = client.get(f"/api/v1/projects/{project['project_id']}/engine-recipes")
    theirs = client.get(f"/api/v1/projects/{other_project['project_id']}/engine-recipes")

    assert mine.status_code == 200 and mine.json()["ok"] is True
    used = {item["engine"]: item["used_by_project"] for item in mine.json()["recipes"]}
    assert used["gotest-new"] is True and used["pytest"] is False and mine.json()["total"] == len(used)
    assert theirs.json()["recipes"] and not any(item["used_by_project"] for item in theirs.json()["recipes"])


def test_project_view_is_open_to_a_viewer_and_closed_to_others(api_client, project, viewer, outsider):
    path = f"/api/v1/projects/{project['project_id']}/engine-recipes"

    allowed = api_client(viewer).get(path)
    refused = api_client(outsider).get(path)
    anonymous = api_client().get(path)

    assert allowed.status_code == 200 and allowed.json()["total"] >= 2
    assert refused.status_code == 403 and refused.json() == {"detail": "Forbidden"}
    assert anonymous.status_code == 401
