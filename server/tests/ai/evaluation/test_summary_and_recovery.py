"""Evaluation service reads used by other screens (summary, latest score per target) and the restart recovery."""
from flowgate.ai.evaluation import service
from flowgate.ai.evaluation.repository import ai_evaluations
from testkit import seed
from testkit.seed import ai_evaluation as evaluation_seed


def test_summary_counts_active_ones_and_reports_the_latest_completed_score(client, clock, target, judge):
    other = seed.providers.register_provider(name="Other AI")
    evaluation_seed.create_evaluation(target, judge, total_score=55)
    clock.advance(seconds=2)
    newest = evaluation_seed.create_evaluation(target, judge, total_score=91)
    clock.advance(seconds=2)
    running = evaluation_seed.create_evaluation(other, judge, stage="running")

    summary = service.summary()

    assert summary["active"] == 1
    assert [item["lifecycle"] for item in summary["recent"]] == ["running", "completed", "completed"]
    assert summary["latest_score"] == 91
    assert summary["latest_at"] == running["created_at"]
    assert summary["recent"][1]["evaluation_id"] == newest["evaluation_id"]
    history = client.get("/api/v1/ai-evaluations")
    assert history.status_code == 200, history.text
    assert history.json()["items"][0]["evaluation_id"] == running["evaluation_id"]


def test_summary_of_an_empty_history_has_no_score(store):
    assert service.summary() == {"active": 0, "recent": [], "latest_score": None, "latest_at": None}


def test_latest_score_of_a_target_is_the_newest_completed_one_and_a_human_score_wins(clock, target, judge):
    evaluation_seed.create_evaluation(target, judge, total_score=40)
    clock.advance(seconds=10)
    newest = evaluation_seed.create_evaluation(target, judge, total_score=70)
    clock.advance(seconds=10)
    evaluation_seed.create_evaluation(target, judge, stage="failed")
    service.human_review(newest["evaluation_id"], 95, "Better than the judge thought.", None)

    latest = service.latest_by_target([target["id"], "prov_unknown"])

    assert list(latest) == [target["id"]]
    assert latest[target["id"]]["evaluation_id"] == newest["evaluation_id"]
    assert latest[target["id"]]["total_score"] == 95


def test_restart_recovery_fails_every_active_evaluation_and_keeps_settled_ones(client, target, judge):
    other = seed.providers.register_provider(name="Other AI")
    third = seed.providers.register_provider(name="Third AI")
    done = evaluation_seed.create_evaluation(third, judge, stage="completed")
    stages = {stage: evaluation_seed.create_evaluation(provider, judge, stage=stage)
              for stage, provider in (("pending", target), ("reviewing", other))}

    recovered = ai_evaluations.recover_orphans()

    assert recovered == 2
    for row in stages.values():
        body = client.get(f"/api/v1/ai-evaluations/{row['evaluation_id']}").json()
        assert body["lifecycle"] == "failed" and body["reason_code"] == "internal_error"
        assert body["diagnostic_summary"] == "Evaluation interrupted by server restart."
    assert client.get(f"/api/v1/ai-evaluations/{done['evaluation_id']}").json()["lifecycle"] == "completed"
    assert ai_evaluations.recover_orphans() == 0
