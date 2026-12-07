"""POST /ai-evaluations: who may start an evaluation, which pairs and sets are refused, and the accepted start."""
import pytest

from testkit.seed import ai_evaluation as evaluation_seed
from testkit.seed import ai_groups as groups_seed


def start_body(target, judge, **extra):
    return {"target_provider_id": target["id"], "judge_provider_id": judge["id"], **extra}


def error_of(response):
    return response.json()["error"]


def test_start_is_accepted_as_pending_while_the_worker_runs(client, evaluation_run, target, judge):
    evaluation_run.transport.holds()

    response = client.post("/api/v1/ai-evaluations", json=start_body(target, judge, locale="ja-JP"))
    evaluation_run.transport.wait_entered()

    assert response.status_code == 202
    body = response.json()
    assert body["lifecycle"] == "pending" and body["evaluation_id"].startswith("aie_")
    assert body["target"]["provider_name"] == "Target AI" and body["judge"]["provider_name"] == "Judge AI"
    assert body["evaluation_set"] is None and body["total_score"] is None
    assert "Japanese" in evaluation_run.transport.prompts[0]
    assert client.get(f"/api/v1/ai-evaluations/{body['evaluation_id']}").json()["lifecycle"] == "preparing"


def test_start_with_a_set_names_the_set(client, evaluation_run, target, judge):
    saved = evaluation_seed.create_set("Fixed task", instruction="Reverse a string.")
    evaluation_run.transport.holds()

    response = client.post("/api/v1/ai-evaluations", json=start_body(target, judge, evaluation_set_id=saved["set_id"]))

    assert response.status_code == 202
    assert response.json()["evaluation_set"] == {"set_id": saved["set_id"], "name": "Fixed task", "revision": 1,
                                                 "stale": False}


def test_start_while_the_pair_is_running_is_refused_and_names_the_running_one(client, evaluation_run, target, judge):
    evaluation_run.transport.holds()
    first = client.post("/api/v1/ai-evaluations", json=start_body(target, judge))
    evaluation_run.transport.wait_entered()

    second = client.post("/api/v1/ai-evaluations", json=start_body(target, judge))

    assert first.status_code == 202
    assert second.status_code == 409
    assert error_of(second)["code"] == "evaluation_already_running"
    assert error_of(second)["evaluation_id"] == first.json()["evaluation_id"]


def test_start_of_a_pair_with_a_pending_evaluation_is_refused(client, target, judge):
    pending = evaluation_seed.create_evaluation(target, judge, stage="pending")

    response = client.post("/api/v1/ai-evaluations", json=start_body(target, judge))

    assert response.status_code == 409
    assert error_of(response)["evaluation_id"] == pending["evaluation_id"]


def test_start_with_the_same_provider_as_target_and_judge_is_refused(client, target):
    response = client.post("/api/v1/ai-evaluations", json=start_body(target, target))

    assert response.status_code == 422 and error_of(response)["code"] == "evaluation_same_provider"


@pytest.mark.parametrize("missing", ["target", "judge"])
def test_start_with_an_unregistered_provider_is_not_found(client, target, judge, missing):
    body = start_body(target, judge)
    body[f"{missing}_provider_id"] = "prov_missing"

    response = client.post("/api/v1/ai-evaluations", json=body)

    assert response.status_code == 404 and error_of(response)["code"] == "provider_not_found"


@pytest.mark.parametrize("switched_off", ["target", "judge"])
def test_start_with_a_disabled_provider_is_refused(client, target, judge, switched_off):
    groups_seed.disable_provider({"target": target, "judge": judge}[switched_off])

    response = client.post("/api/v1/ai-evaluations", json=start_body(target, judge))

    assert response.status_code == 409 and error_of(response)["code"] == "provider_disabled"


def test_start_with_an_unknown_set_is_not_found(client, target, judge):
    response = client.post("/api/v1/ai-evaluations", json=start_body(target, judge, evaluation_set_id="aies_missing"))

    assert response.status_code == 404 and error_of(response)["code"] == "evaluation_set_not_found"


def test_start_of_my_own_ai_without_a_key_is_refused_as_unavailable(client, admin_user, evaluation_run, judge):
    own = groups_seed.create_personal_provider(admin_user)

    response = client.post("/api/v1/ai-evaluations", json=start_body(own, judge))

    assert response.status_code == 409 and error_of(response)["code"] == "provider_unavailable"
    assert evaluation_run.transport.calls == []


def test_start_needs_system_settings_permission(api_client, worker_user, evaluation_run, target, judge):
    refused = api_client(worker_user).post("/api/v1/ai-evaluations", json=start_body(target, judge))
    anonymous = api_client().post("/api/v1/ai-evaluations", json=start_body(target, judge))

    assert refused.status_code == 403 and error_of(refused)["code"] == "forbidden"
    assert anonymous.status_code == 401
    assert evaluation_run.transport.calls == []


@pytest.mark.parametrize("body", [
    {"target_provider_id": "a"},
    {"judge_provider_id": "b"},
    {"target_provider_id": "a", "judge_provider_id": "b", "owner": "me"},
    {"target_provider_id": 1, "judge_provider_id": "b"},
])
def test_start_with_a_malformed_body_is_refused(client, body):
    response = client.post("/api/v1/ai-evaluations", json=body)

    assert response.status_code == 422


def test_start_whose_worker_cannot_be_launched_fails_the_pending_row_and_the_pair_can_start_again(
        client, evaluation_run, target, judge, worker_launch_fails):
    refused = client.post("/api/v1/ai-evaluations", json=start_body(target, judge))

    assert refused.status_code == 500
    assert error_of(refused)["code"] == "internal_error"
    assert "thread" not in refused.text
    history = client.get("/api/v1/ai-evaluations").json()["items"]
    assert [(item["lifecycle"], item["failure_stage"], item["reason_code"]) for item in history] == [
        ("failed", "pending", "internal_error")]
    assert evaluation_run.threads() == [] and evaluation_run.transport.calls == []

    worker_launch_fails()
    evaluation_run.transport.holds()
    again = client.post("/api/v1/ai-evaluations", json=start_body(target, judge))
    evaluation_run.transport.wait_entered()

    assert again.status_code == 202 and again.json()["lifecycle"] == "pending"
    assert again.json()["evaluation_id"] != history[0]["evaluation_id"]
