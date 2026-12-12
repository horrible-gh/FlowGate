"""The project views of the system AI: /ai-settings, /ai-settings/effective and /ai-doctype-providers of a project."""
import pytest


def cli_row(name="Review CLI", **extra):
    return {"name": name, "exec_type": "cli", "kind": "custom", "cli_command": "echo review", **extra}


def reasons(response):
    detail = response.json()["detail"]
    assert detail["code"] == "validation_failed"
    return {(error.get("index"), error["field"], error["reason"]) for error in detail["errors"]}


@pytest.fixture
def shared(client):
    """Two system AI, the first one is the default."""
    return client.put("/api/v1/system/ai-settings", json={"providers": [cli_row("Shared"), cli_row("Second")]}).json()["providers"]


def test_a_project_has_no_ai_of_its_own_and_reads_the_system_list(client, project, shared):
    response = client.get(f"/api/v1/projects/{project['project_id']}/ai-settings")

    body = response.json()
    assert response.status_code == 200
    assert body["mode"] == "inherit" and [row["name"] for row in body["providers"]] == ["Shared", "Second"]
    assert body["effective"]["source"] == "system" and len(body["effective"]["providers"]) == 2
    assert "catalog" in body


def test_a_project_accepts_only_inherit_and_changes_nothing(client, project, shared):
    response = client.put(f"/api/v1/projects/{project['project_id']}/ai-settings", json={"mode": "inherit"})

    assert response.status_code == 200 and response.json()["mode"] == "inherit"
    assert [row["id"] for row in response.json()["providers"]] == [row["id"] for row in shared]


@pytest.mark.parametrize("mode", ["custom", "disabled"])
def test_a_retired_project_mode_is_a_conflict_and_the_project_keeps_inheriting(client, project, shared, mode):
    response = client.put(f"/api/v1/projects/{project['project_id']}/ai-settings", json={"mode": mode, "providers": [cli_row()]})

    assert response.status_code == 409 and response.json()["detail"] == {"code": "project_ai_policy_retired"}
    after = client.get(f"/api/v1/projects/{project['project_id']}/ai-settings").json()
    assert after["mode"] == "inherit" and [row["id"] for row in after["providers"]] == [row["id"] for row in shared]


def test_an_unknown_project_mode_is_refused(client, project):
    response = client.put(f"/api/v1/projects/{project['project_id']}/ai-settings", json={"mode": "sometimes"})

    assert response.status_code == 422 and reasons(response) == {(None, "mode", "unknown_mode")}


def test_a_save_without_a_mode_is_refused(client, project):
    response = client.put(f"/api/v1/projects/{project['project_id']}/ai-settings", json={})

    assert response.status_code == 422 and isinstance(response.json()["detail"], list)


def test_the_effective_chain_without_any_system_ai_is_empty(client, project):
    response = client.get(f"/api/v1/projects/{project['project_id']}/ai-settings/effective")

    body = response.json()
    assert response.status_code == 200 and body["source"] == "system"
    assert body["providers"] == [] and body["default_provider_id"] is None and body["registered_count"] == 0


def test_the_effective_chain_leaves_out_a_disabled_ai_and_moves_the_default_on(client, project, shared):
    first, second = shared
    rows = [{**cli_row("Shared"), "id": first["id"], "enabled": False}, {**cli_row("Second"), "id": second["id"]}]
    client.put("/api/v1/system/ai-settings", json={"providers": rows, "default_provider_id": first["id"]})

    body = client.get(f"/api/v1/projects/{project['project_id']}/ai-settings/effective").json()

    assert [row["id"] for row in body["providers"]] == [second["id"]]
    assert body["default_provider_id"] == second["id"] and body["registered_count"] == 2


def test_the_project_ai_of_an_unknown_project_is_not_found(client):
    assert client.get("/api/v1/projects/no-such-project/ai-settings").status_code == 404
    assert client.put("/api/v1/projects/no-such-project/ai-settings", json={"mode": "inherit"}).status_code == 404
    assert client.get("/api/v1/projects/no-such-project/ai-settings/effective").status_code == 404
    assert client.get("/api/v1/projects/no-such-project/ai-doctype-providers").status_code == 404
    assert client.put("/api/v1/projects/no-such-project/ai-doctype-providers", json={"assignments": []}).status_code == 404


def test_a_project_stranger_cannot_read_or_change_the_project_ai(user_client, project):
    assert user_client.get(f"/api/v1/projects/{project['project_id']}/ai-settings").status_code == 403
    assert user_client.put(f"/api/v1/projects/{project['project_id']}/ai-settings", json={"mode": "inherit"}).status_code == 403
    assert user_client.get(f"/api/v1/projects/{project['project_id']}/ai-settings/effective").status_code == 403
    assert user_client.get(f"/api/v1/projects/{project['project_id']}/ai-doctype-providers").status_code == 403
    assert user_client.put(f"/api/v1/projects/{project['project_id']}/ai-doctype-providers", json={"assignments": []}).status_code == 403


def test_the_project_ai_requires_signing_in(anon_client, project):
    assert anon_client.get(f"/api/v1/projects/{project['project_id']}/ai-settings").status_code == 401
    assert anon_client.put(f"/api/v1/projects/{project['project_id']}/ai-settings", json={"mode": "inherit"}).status_code == 401
    assert anon_client.get(f"/api/v1/projects/{project['project_id']}/ai-settings/effective").status_code == 401
    assert anon_client.get(f"/api/v1/projects/{project['project_id']}/ai-doctype-providers").status_code == 401
    assert anon_client.put(f"/api/v1/projects/{project['project_id']}/ai-doctype-providers", json={"assignments": []}).status_code == 401


def test_doctype_assignments_start_empty_and_list_the_ai_a_hop_may_use(client, project, shared):
    response = client.get(f"/api/v1/projects/{project['project_id']}/ai-doctype-providers")

    body = response.json()
    assert response.status_code == 200 and body["assignments"] == [] and body["project"] == project["project_id"]
    assert [row["id"] for row in body["providers"]] == [row["id"] for row in shared]
    assert body["default_provider_id"] == shared[0]["id"]


def test_doctype_assignments_are_replaced_as_a_whole_and_the_type_is_upper_cased(client, project, shared):
    client.put(f"/api/v1/projects/{project['project_id']}/ai-doctype-providers", json={"assignments": [{"doc_type": "t", "provider_id": shared[0]["id"]}]})

    saved = client.put(f"/api/v1/projects/{project['project_id']}/ai-doctype-providers", json={"assignments": [
        {"doc_type": "n", "provider_id": shared[1]["id"]}]})

    assert saved.status_code == 200 and saved.json()["assignments"] == [{"doc_type": "N", "provider_id": shared[1]["id"]}]
    assert client.get(f"/api/v1/projects/{project['project_id']}/ai-doctype-providers").json()["assignments"] == [{"doc_type": "N", "provider_id": shared[1]["id"]}]


@pytest.mark.parametrize("body", [{"assignments": []}, {}])
def test_an_empty_or_missing_list_clears_the_assignments(client, project, shared, body):
    client.put(f"/api/v1/projects/{project['project_id']}/ai-doctype-providers", json={"assignments": [{"doc_type": "T", "provider_id": shared[0]["id"]}]})

    cleared = client.put(f"/api/v1/projects/{project['project_id']}/ai-doctype-providers", json=body)

    assert cleared.status_code == 200 and cleared.json()["assignments"] == []
    assert client.get(f"/api/v1/projects/{project['project_id']}/ai-doctype-providers").json()["assignments"] == []


def test_deleting_an_ai_removes_the_assignments_that_name_it(client, project, shared):
    client.put(f"/api/v1/projects/{project['project_id']}/ai-doctype-providers", json={"assignments": [{"doc_type": "T", "provider_id": shared[1]["id"]}]})

    client.put("/api/v1/system/ai-settings", json={"providers": [{**cli_row("Shared"), "id": shared[0]["id"]}]})

    assert client.get(f"/api/v1/projects/{project['project_id']}/ai-doctype-providers").json()["assignments"] == []


@pytest.mark.parametrize("assignments, expected", [
    ([{"doc_type": "", "provider_id": "x"}], {(0, "doc_type", "required"), (0, "provider_id", "unknown_provider")}),
    ([{"doc_type": "T", "provider_id": ""}], {(0, "provider_id", "required")}),
    ([{"doc_type": "T", "provider_id": "no-such-ai"}], {(0, "provider_id", "unknown_provider")}),
    ([{"doc_type": "A" * 41, "provider_id": "FIRST"}], {(0, "doc_type", "too_long")}),
    ([{"doc_type": "T", "provider_id": "FIRST"}, {"doc_type": "t", "provider_id": "FIRST"}], {(1, "doc_type", "duplicate_doc_type")}),
])
def test_an_invalid_doctype_assignment_is_refused_and_the_saved_ones_stay(client, project, shared, assignments, expected):
    kept = [{"doc_type": "T", "provider_id": shared[1]["id"]}]
    client.put(f"/api/v1/projects/{project['project_id']}/ai-doctype-providers", json={"assignments": kept})
    body = [{**row, "provider_id": shared[0]["id"] if row["provider_id"] == "FIRST" else row["provider_id"]} for row in assignments]

    response = client.put(f"/api/v1/projects/{project['project_id']}/ai-doctype-providers", json={"assignments": body})

    assert response.status_code == 422 and reasons(response) == expected
    assert client.get(f"/api/v1/projects/{project['project_id']}/ai-doctype-providers").json()["assignments"] == kept


def test_a_disabled_ai_cannot_be_assigned_and_neither_can_fifty_one_types(client, project, shared):
    rows = [{**cli_row("Shared"), "id": shared[0]["id"], "enabled": False}, {**cli_row("Second"), "id": shared[1]["id"]}]
    client.put("/api/v1/system/ai-settings", json={"providers": rows})

    disabled = client.put(f"/api/v1/projects/{project['project_id']}/ai-doctype-providers", json={"assignments": [
        {"doc_type": "T", "provider_id": shared[0]["id"]}]})
    many = client.put(f"/api/v1/projects/{project['project_id']}/ai-doctype-providers", json={"assignments": [
        {"doc_type": f"D{number}", "provider_id": shared[1]["id"]} for number in range(51)]})

    assert disabled.status_code == 422 and reasons(disabled) == {(0, "provider_id", "unknown_provider")}
    assert many.status_code == 422 and reasons(many) == {(None, "assignments", "too_many")}
