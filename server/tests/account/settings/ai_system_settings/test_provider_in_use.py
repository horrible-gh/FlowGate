"""PUT /api/v1/system/ai-settings: a system AI that a live run uses cannot be removed from the list."""
import pytest

from flowgate.ai.invoke.engine import runtime
from testkit import seed, wait


def cli_row(name, **extra):
    return {"name": name, "exec_type": "cli", "kind": "custom", "cli_command": "echo review", **extra}


@pytest.fixture
def busy_ai(client, admin_user, storage_root, ai_executor):
    """A system AI whose run stays live until the executor is released; ``run_id`` is added to the AI row."""
    provider = seed.providers.register_provider(name="Busy AI")
    flow = seed.flows.create_flow(seed.projects.create_project(admin_user))
    document = seed.documents.create_document(flow, admin_user, type_code="T", title="Billing instruction")
    added = client.post(f"/api/v1/q/{document['doc_id']}/questions", json={"questions": [{"body": "Round to cents?"}]})
    assert added.status_code == 200
    item_id = added.json()["added_item_ids"][0]
    ai_executor.hold()
    started = client.post(f"/api/v1/q/{document['doc_id']}/items/{item_id}/answers/ai-request",
                          json={"provider_id": provider["id"]})
    assert started.status_code == 200, started.json()
    run_id = started.json()["run_id"]
    wait.until(lambda: ai_executor.calls, timeout=10)
    yield {**provider, "run_id": run_id}
    ai_executor.release()
    wait.until(lambda: not runtime.is_run_live(run_id), timeout=10)


def listed(client):
    return client.get("/api/v1/system/ai-settings").json()


def test_removing_an_ai_with_a_live_run_is_a_conflict_and_the_whole_save_is_rolled_back(client, busy_ai):
    current = listed(client)["providers"]
    both = client.put("/api/v1/system/ai-settings", json={"providers": [*current, cli_row("Other")]}).json()
    before = listed(client)
    renamed = {**both["providers"][1], "name": "Should roll back"}

    response = client.put("/api/v1/system/ai-settings", json={"providers": [renamed]})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "provider_in_use", "reason": "active_run"}}
    after = listed(client)
    assert [row["name"] for row in after["providers"]] == ["Busy AI", "Other"]
    assert (after["providers"], after["default_provider_id"]) == (before["providers"], before["default_provider_id"])


def test_an_ai_that_no_live_run_uses_can_still_be_removed(client, busy_ai):
    current = listed(client)["providers"]
    client.put("/api/v1/system/ai-settings", json={"providers": [*current, cli_row("Other")]})

    response = client.put("/api/v1/system/ai-settings", json={"providers": current})

    assert response.status_code == 200 and [row["id"] for row in response.json()["providers"]] == [busy_ai["id"]]


def test_the_ai_can_be_removed_once_its_run_has_ended(client, busy_ai, ai_executor):
    ai_executor.release()
    wait.until(lambda: not runtime.is_run_live(busy_ai["run_id"]), timeout=10)

    response = client.put("/api/v1/system/ai-settings", json={"providers": []})

    assert response.status_code == 200 and response.json()["providers"] == []
    assert listed(client)["providers"] == []


def test_the_own_ai_of_a_user_is_not_held_by_a_run_of_a_system_ai(user_client, busy_ai):
    user_client.put("/api/v1/me/ai-providers", json={"providers": [cli_row("Mine")]})

    response = user_client.put("/api/v1/me/ai-providers", json={"providers": []})

    assert response.status_code == 200 and response.json()["providers"] == []
