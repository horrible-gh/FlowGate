"""The evaluation worker end to end with scripted judge and target answers: the path to completed, each failure
stage, a cancel while it runs, and that a cancelled or failed evaluation is never overwritten."""
import json

import pytest

from testkit.fakes.ai_evaluation import CRITERION_KEYS, echo_checks, judge_review, judge_task
from testkit.fakes.command_queue import scripted_command_queue  # noqa: F401  (fixture)
from testkit.seed import ai_evaluation as evaluation_seed

SCORES = dict(zip(CRITERION_KEYS, (90, 80, 70, 60, 50, 100)))
# The judge must write checks (F155 0562475f6); their run on the test line ends as one passing test
# (scripted_command_queue), so these tests stay on the worker lifecycle.
PASSING = echo_checks("Ran 1 test in 0.0s\n\nOK\n")


@pytest.fixture
def start(client, evaluation_run, target, judge, scripted_command_queue):  # noqa: F811
    """``start(**fields)`` posts a start request for the pair and returns the 202 body."""
    def post(**fields):
        response = client.post("/api/v1/ai-evaluations", json={
            "target_provider_id": target["id"], "judge_provider_id": judge["id"], **fields})
        assert response.status_code == 202, response.json()
        return response.json()
    return post


def settled(client, evaluation_run, evaluation_id):
    evaluation_run.join()
    return client.get(f"/api/v1/ai-evaluations/{evaluation_id}").json()


def test_run_completes_with_the_mean_of_the_criterion_scores(client, evaluation_run, start):
    evaluation_run.transport.answers(judge_task(checks=PASSING)).answers("I wrote add() into output/add.py.").answers(
        judge_review(SCORES, review="Good and checked."))

    started = start()
    body = settled(client, evaluation_run, started["evaluation_id"])

    assert body["lifecycle"] == "completed"
    assert body["total_score"] == 75 and body["final_score"] == 75
    assert {item["key"]: item["score"] for item in body["scores"]} == SCORES
    assert all(item["rationale"] and item["description"] for item in body["scores"])
    assert body["review_summary"] == "Good and checked."
    assert body["task"]["title"] == "Add two numbers" and body["task"]["instruction"].startswith("Write add(a, b)")
    assert body["target_report"] == "I wrote add() into output/add.py."
    assert body["scratch_ref"].startswith("aiv") and body["started_at"] and body["finished_at"]


def test_run_hands_the_task_to_the_target_and_the_report_to_the_judge(client, evaluation_run, start):
    evaluation_run.transport.answers(judge_task(checks=PASSING)).answers("Report text XYZ.").answers(judge_review(80))

    body = settled(client, evaluation_run, start()["evaluation_id"])

    prompts = evaluation_run.transport.prompts
    assert body["lifecycle"] == "completed" and len(prompts) == 3
    assert "Write add(a, b) into output/add.py." in prompts[1]
    assert "Report text XYZ." in prompts[2]


def test_run_collects_the_task_files_as_unchanged_artifacts(client, evaluation_run, start):
    evaluation_run.transport.answers(judge_task(checks=PASSING)).answers("Done.").answers(judge_review(80))

    body = settled(client, evaluation_run, start()["evaluation_id"])

    origins = {item["path"]: item["origin"] for item in body["artifacts"]}
    assert origins["instruction.md"] == "unchanged"
    assert origins["expected-constraints.json"] == "unchanged"
    assert origins["sample-project/calc.py"] == "unchanged"


def test_run_with_a_set_uses_the_instruction_of_the_set(client, evaluation_run, start):
    saved = evaluation_seed.create_set("Fixed", instruction="Reverse a string.", constraints=["no loops"])
    evaluation_run.transport.answers(judge_task(instruction="The judge's own idea.", checks=PASSING)).answers(
        "Done.").answers(judge_review(80))

    body = settled(client, evaluation_run, start(evaluation_set_id=saved["set_id"])["evaluation_id"])

    assert body["lifecycle"] == "completed"
    # the set's instruction, with the standard library rule the server adds (F155 0562475f6 _with_stdlib_note)
    assert body["task"]["instruction"] == "Reverse a string.\n\nUse only the Python standard library."
    assert body["evaluation_set"] == {"set_id": saved["set_id"], "name": "Fixed", "revision": 1, "stale": False}
    assert "Reverse a string." in evaluation_run.transport.prompts[0] and "no loops" in evaluation_run.transport.prompts[0]


def test_run_ends_failed_when_the_judge_does_not_answer_with_a_task(client, evaluation_run, start):
    evaluation_run.transport.answers("I would rather not write JSON.")

    body = settled(client, evaluation_run, start()["evaluation_id"])

    assert body["lifecycle"] == "failed"
    assert (body["failure_stage"], body["reason_code"]) == ("preparing", "judge_output_invalid")
    assert body["diagnostic_summary"] and body["total_score"] is None
    assert len(evaluation_run.transport.calls) == 1


def test_run_ends_failed_when_the_task_has_an_unsafe_file_path(client, evaluation_run, start):
    evaluation_run.transport.answers(judge_task(files=[{"path": "../escape.py", "content": "x"}], checks=PASSING))

    body = settled(client, evaluation_run, start()["evaluation_id"])

    assert (body["lifecycle"], body["failure_stage"], body["reason_code"]) == (
        "failed", "preparing", "judge_output_invalid")


@pytest.mark.parametrize("failure, reason", [
    ("auth_failed", "auth_failed"), ("timeout", "timeout"), ("provider_launch_failed", "provider_launch_failed")])
def test_run_ends_failed_in_the_running_stage_when_the_target_fails(client, evaluation_run, start, failure, reason):
    evaluation_run.transport.answers(judge_task(checks=PASSING)).fails(failure)

    body = settled(client, evaluation_run, start()["evaluation_id"])

    assert body["lifecycle"] == "failed"
    assert (body["failure_stage"], body["reason_code"]) == ("running", reason)
    assert len(evaluation_run.transport.calls) == 2


def test_run_ends_failed_when_the_target_answers_with_nothing(client, evaluation_run, start):
    evaluation_run.transport.answers(judge_task(checks=PASSING)).answers("   ")

    body = settled(client, evaluation_run, start()["evaluation_id"])

    assert (body["lifecycle"], body["failure_stage"], body["reason_code"]) == ("failed", "running", "empty_response")


@pytest.mark.parametrize("reason", ["output_limit_reached", "reasoning_only"])
def test_run_names_why_the_target_answer_had_no_text(client, evaluation_run, start, reason):
    evaluation_run.transport.answers(judge_task(checks=PASSING)).answers_without_text(
        reason, "finish_reason=length completion_tokens=4096 reasoning_chars=9000")

    body = settled(client, evaluation_run, start()["evaluation_id"])

    assert (body["lifecycle"], body["failure_stage"], body["reason_code"]) == ("failed", "running", reason)
    # counts only: the screen words the cause in its own language
    assert body["diagnostic_summary"] == "finish_reason=length completion_tokens=4096 reasoning_chars=9000"


def test_run_ends_failed_when_the_target_answer_was_cut_at_the_output_limit(client, evaluation_run, start):
    evaluation_run.transport.answers(judge_task(checks=PASSING)).answers_cut_off(
        "I started writing output/add.py but", "finish_reason=length prompt_tokens=4177 completion_tokens=4015")

    body = settled(client, evaluation_run, start()["evaluation_id"])

    assert (body["lifecycle"], body["failure_stage"], body["reason_code"]) == ("failed", "running", "output_truncated")
    assert body["diagnostic_summary"] == "finish_reason=length prompt_tokens=4177 completion_tokens=4015"
    assert body["total_score"] is None and len(evaluation_run.transport.calls) == 2


@pytest.mark.parametrize("review", [
    "no json at all",
    json.dumps({"scores": {"reasoning": 50}, "review": "partial"}),
    judge_review(101),
    judge_review(80, review="  "),
])
def test_run_ends_failed_in_the_reviewing_stage_when_the_review_is_unusable(client, evaluation_run, start, review):
    evaluation_run.transport.answers(judge_task(checks=PASSING)).answers("Done.").answers(review)

    body = settled(client, evaluation_run, start()["evaluation_id"])

    assert (body["lifecycle"], body["failure_stage"], body["reason_code"]) == (
        "failed", "reviewing", "judge_output_invalid")
    assert body["scores"] and all(item["score"] is None for item in body["scores"])


def test_failed_evaluation_frees_the_pair_for_a_new_start(client, evaluation_run, start):
    evaluation_run.transport.answers("not a task")
    first = start()
    assert settled(client, evaluation_run, first["evaluation_id"])["lifecycle"] == "failed"

    evaluation_run.transport.answers(judge_task(checks=PASSING)).answers("Done.").answers(judge_review(80))
    second = start()

    assert second["evaluation_id"] != first["evaluation_id"]
    assert settled(client, evaluation_run, second["evaluation_id"])["lifecycle"] == "completed"


def test_cancel_while_the_judge_works_ends_the_worker_and_stays_cancelled(client, evaluation_run, start):
    evaluation_run.transport.holds()
    started = start()
    evaluation_run.transport.wait_entered()

    cancelled = client.post(f"/api/v1/ai-evaluations/{started['evaluation_id']}/cancel")
    body = settled(client, evaluation_run, started["evaluation_id"])

    assert cancelled.status_code == 200 and cancelled.json()["lifecycle"] == "cancelled"
    assert body["lifecycle"] == "cancelled" and body["reason_code"] == "cancelled_by_user"
    assert body["failure_stage"] == "preparing"
    assert len(evaluation_run.transport.calls) == 1


def test_cancel_stays_when_the_worker_fails_afterwards(client, evaluation_run, start):
    evaluation_run.transport.holds(ignore_cancel=True)
    started = start()
    evaluation_run.transport.wait_entered()

    cancelled = client.post(f"/api/v1/ai-evaluations/{started['evaluation_id']}/cancel")
    body = settled(client, evaluation_run, started["evaluation_id"])

    assert cancelled.status_code == 200
    assert body["lifecycle"] == "cancelled" and body["total_score"] is None
