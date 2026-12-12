"""Evaluation history and detail: what a signed-in user reads, filters and pages through."""
import pytest

from testkit import seed
from testkit.seed import ai_evaluation as evaluation_seed


def test_detail_of_a_completed_evaluation_carries_scores_and_report(client, target, judge):
    row = evaluation_seed.create_evaluation(target, judge, total_score=72, criterion_score=72)

    response = client.get(f"/api/v1/ai-evaluations/{row['evaluation_id']}")

    assert response.status_code == 200
    body = response.json()
    assert body["lifecycle"] == "completed" and body["total_score"] == 72 and body["final_score"] == 72
    assert body["target"] == {"provider_id": target["id"], "provider_name": "Target AI"}
    assert body["judge"] == {"provider_id": judge["id"], "provider_name": "Judge AI"}
    assert [item["key"] for item in body["scores"]] == [
        "instruction_understanding", "task_decomposition", "reasoning", "execution", "verification", "reporting"]
    assert {item["score"] for item in body["scores"]} == {72}
    assert body["review_summary"] == "Solid work." and body["human_review"] is None
    assert body["task"]["instruction"] == "Do the task." and body["target_report"] == "Done."
    assert body["artifacts"] == []


def test_detail_is_readable_by_a_user_without_system_settings_permission(api_client, worker_user, target, judge):
    row = evaluation_seed.create_evaluation(target, judge, stage="running")

    response = api_client(worker_user).get(f"/api/v1/ai-evaluations/{row['evaluation_id']}")

    assert response.status_code == 200 and response.json()["lifecycle"] == "running"


def test_detail_of_a_failed_evaluation_names_the_stage_and_reason(client, target, judge):
    row = evaluation_seed.create_evaluation(target, judge, stage="failed")

    body = client.get(f"/api/v1/ai-evaluations/{row['evaluation_id']}").json()

    assert body["lifecycle"] == "failed"
    assert (body["failure_stage"], body["reason_code"]) == ("running", "execution_failed")
    assert body["total_score"] is None and body["finished_at"]


def test_unknown_evaluation_is_not_found(client):
    response = client.get("/api/v1/ai-evaluations/aie_missing")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "evaluation_not_found"


def test_detail_and_history_need_a_session(api_client, target, judge):
    row = evaluation_seed.create_evaluation(target, judge)
    anonymous = api_client()

    detail = anonymous.get(f"/api/v1/ai-evaluations/{row['evaluation_id']}")
    history = anonymous.get("/api/v1/ai-evaluations")

    assert (detail.status_code, history.status_code) == (401, 401)


def test_history_lists_newest_first_without_the_heavy_fields(client, clock, target, judge):
    first = evaluation_seed.create_evaluation(target, judge, stage="failed")
    clock.advance(seconds=5)
    second = evaluation_seed.create_evaluation(target, judge)

    response = client.get("/api/v1/ai-evaluations")

    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["evaluation_id"] for item in items] == [second["evaluation_id"], first["evaluation_id"]]
    assert "target_report" not in items[0] and items[0]["artifact_count"] == 0
    assert response.json()["next_cursor"] is None


def test_history_filters_by_target_provider(client, clock, target, judge):
    other = seed.providers.register_provider(name="Other AI")
    mine = evaluation_seed.create_evaluation(target, judge)
    clock.advance(seconds=1)
    evaluation_seed.create_evaluation(other, judge)

    response = client.get(f"/api/v1/ai-evaluations?target_provider_id={target['id']}")

    assert response.status_code == 200
    assert [item["evaluation_id"] for item in response.json()["items"]] == [mine["evaluation_id"]]


def test_history_pages_through_a_cursor(client, clock, target, judge):
    made = []
    for _ in range(3):
        made.append(evaluation_seed.create_evaluation(target, judge)["evaluation_id"])
        clock.advance(seconds=1)

    first = client.get("/api/v1/ai-evaluations?limit=2").json()
    second = client.get(f"/api/v1/ai-evaluations?limit=2&cursor={first['next_cursor']}").json()

    assert [item["evaluation_id"] for item in first["items"]] == [made[2], made[1]]
    assert first["next_cursor"]
    assert [item["evaluation_id"] for item in second["items"]] == [made[0]]
    assert second["next_cursor"] is None


@pytest.mark.parametrize("query", ["limit=0", "limit=101", "limit=abc", "cursor=nonsense", "cursor=2026-01-01|wrong"])
def test_history_with_an_invalid_query_is_refused(client, query):
    response = client.get(f"/api/v1/ai-evaluations?{query}")

    assert response.status_code == 422
    if query.startswith("cursor"):
        assert response.json()["error"]["code"] == "invalid_request"
