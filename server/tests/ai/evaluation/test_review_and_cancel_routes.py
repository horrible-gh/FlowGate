"""Cancelling an evaluation and adding a human review to a completed one."""
import pytest

from flowgate.ai.evaluation.repository import ai_evaluations
from testkit.fakes import infra_db
from testkit.seed import ai_evaluation as evaluation_seed

ACTIVE_STAGES = ["pending", "preparing", "running", "reviewing"]
SETTLED_STAGES = ["completed", "failed", "cancelled"]


@pytest.mark.parametrize("stage", ACTIVE_STAGES)
def test_active_evaluation_is_cancelled_in_any_stage(client, target, judge, stage):
    row = evaluation_seed.create_evaluation(target, judge, stage=stage)

    response = client.post(f"/api/v1/ai-evaluations/{row['evaluation_id']}/cancel")

    assert response.status_code == 200
    body = response.json()
    assert body["lifecycle"] == "cancelled" and body["reason_code"] == "cancelled_by_user"
    assert body["failure_stage"] == stage and body["finished_at"]


def test_cancel_frees_the_pair_for_a_new_evaluation(client, target, judge):
    row = evaluation_seed.create_evaluation(target, judge, stage="running")

    cancelled = client.post(f"/api/v1/ai-evaluations/{row['evaluation_id']}/cancel")
    again = evaluation_seed.create_evaluation(target, judge, stage="pending")

    assert cancelled.status_code == 200
    assert again["lifecycle"] == "pending"


@pytest.mark.parametrize("stage", SETTLED_STAGES)
def test_settled_evaluation_cannot_be_cancelled(client, target, judge, stage):
    row = evaluation_seed.create_evaluation(target, judge, stage=stage)

    response = client.post(f"/api/v1/ai-evaluations/{row['evaluation_id']}/cancel")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "evaluation_not_cancellable"
    assert client.get(f"/api/v1/ai-evaluations/{row['evaluation_id']}").json()["lifecycle"] == stage


def test_cancel_of_an_unknown_evaluation_is_not_found(client):
    response = client.post("/api/v1/ai-evaluations/aie_missing/cancel")

    assert response.status_code == 404 and response.json()["error"]["code"] == "evaluation_not_found"


def test_cancel_and_review_need_system_settings_permission(api_client, worker_user, target, judge):
    done = evaluation_seed.create_evaluation(target, judge, stage="completed")
    running = evaluation_seed.create_evaluation(target, judge, stage="running")
    member = api_client(worker_user)

    cancel = member.post(f"/api/v1/ai-evaluations/{running['evaluation_id']}/cancel")
    review = member.put(f"/api/v1/ai-evaluations/{done['evaluation_id']}/human-review", json={"score": 90})
    anonymous = api_client().post(f"/api/v1/ai-evaluations/{running['evaluation_id']}/cancel")

    assert (cancel.status_code, review.status_code, anonymous.status_code) == (403, 403, 401)
    assert api_client(worker_user).get(f"/api/v1/ai-evaluations/{running['evaluation_id']}").json()[
        "lifecycle"] == "running"


def test_human_score_becomes_the_final_score(client, admin_user, target, judge):
    row = evaluation_seed.create_evaluation(target, judge, total_score=60)

    response = client.put(f"/api/v1/ai-evaluations/{row['evaluation_id']}/human-review",
                          json={"score": 85, "comment": "  Clear and tested.  "})

    assert response.status_code == 200
    body = response.json()
    assert body["total_score"] == 60 and body["final_score"] == 85
    assert body["human_review"]["score"] == 85 and body["human_review"]["comment"] == "Clear and tested."
    assert body["human_review"]["reviewer_id"] == admin_user["user_id"]
    assert body["human_review"]["reviewed_at"]


def test_the_same_review_saved_twice_is_stored_both_times(store, target, judge):
    done = evaluation_seed.create_evaluation(target, judge, stage="completed")
    failed = evaluation_seed.create_evaluation(target, judge, stage="failed")
    review = {"score": 85, "comment": "Fine.", "reviewer_id": None}

    with infra_db.mysql_rules(store):
        saved = [ai_evaluations.set_human_review(done["evaluation_id"], **review) for _repeat in range(2)]
        refused = ai_evaluations.set_human_review(failed["evaluation_id"], **review)

    assert (saved, refused) == ([True, True], False)


def test_review_without_score_and_comment_clears_the_human_review(client, target, judge):
    row = evaluation_seed.create_evaluation(target, judge, total_score=60)
    url = f"/api/v1/ai-evaluations/{row['evaluation_id']}/human-review"
    assert client.put(url, json={"score": 10, "comment": "weak"}).status_code == 200

    cleared = client.put(url, json={"score": None, "comment": None})

    assert cleared.status_code == 200
    assert cleared.json()["human_review"] is None and cleared.json()["final_score"] == 60


def test_review_may_carry_only_a_comment(client, target, judge):
    row = evaluation_seed.create_evaluation(target, judge, total_score=60)

    response = client.put(f"/api/v1/ai-evaluations/{row['evaluation_id']}/human-review", json={"comment": "Fine."})

    assert response.status_code == 200
    assert response.json()["human_review"]["score"] is None and response.json()["final_score"] == 60


@pytest.mark.parametrize("stage", ACTIVE_STAGES + ["failed", "cancelled"])
def test_review_of_an_evaluation_that_is_not_completed_is_refused(client, target, judge, stage):
    row = evaluation_seed.create_evaluation(target, judge, stage=stage)

    response = client.put(f"/api/v1/ai-evaluations/{row['evaluation_id']}/human-review", json={"score": 50})

    assert response.status_code == 409 and response.json()["error"]["code"] == "evaluation_not_completed"


def test_review_of_an_unknown_evaluation_is_not_found(client):
    response = client.put("/api/v1/ai-evaluations/aie_missing/human-review", json={"score": 50})

    assert response.status_code == 404 and response.json()["error"]["code"] == "evaluation_not_found"


@pytest.mark.parametrize("fields", [{"score": 101}, {"score": -1}, {"comment": "x" * 8001}])
def test_review_with_a_value_out_of_range_is_refused(client, target, judge, fields):
    row = evaluation_seed.create_evaluation(target, judge)

    response = client.put(f"/api/v1/ai-evaluations/{row['evaluation_id']}/human-review", json=fields)

    assert response.status_code == 422 and response.json()["error"]["code"] == "invalid_request"


@pytest.mark.parametrize("fields", [{"score": "high"}, {"score": 50, "extra": 1}])
def test_review_with_a_malformed_body_is_refused(client, target, judge, fields):
    row = evaluation_seed.create_evaluation(target, judge)

    response = client.put(f"/api/v1/ai-evaluations/{row['evaluation_id']}/human-review", json=fields)

    assert response.status_code == 422
