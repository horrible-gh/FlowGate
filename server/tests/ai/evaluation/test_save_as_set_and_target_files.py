"""POST /ai-evaluations/{id}/save-as-set, the task package fields of a set, and the starting files the target's
prompt carries (their contents for a target that answers in text, their names for a local CLI)."""
import pytest

from testkit.fakes.ai_evaluation import CRITERION_KEYS, echo_checks, judge_review, judge_task
from testkit.fakes.command_queue import command_controller  # noqa: F401  (fixture)
from testkit.seed import ai_evaluation as evaluation_seed
from testkit.seed import ai_providers as provider_seed

EVALUATIONS = "/api/v1/ai-evaluations"
SETS = "/api/v1/ai-evaluation-sets"
CRITERIA = {key: f"{key} rule" for key in CRITERION_KEYS}
PASSING = echo_checks("Ran 1 test in 0.0s\n\nOK\n")


def completed_run(client, evaluation_run, target, judge, **task):
    """Run one evaluation of ``target`` to completion with the judge's task ``judge_task(**task)``; returns its id.

    The judge writes passing checks (the server refuses a task without them); the test needs ``command_controller``
    to run them."""
    evaluation_run.transport.answers(judge_task(**{"checks": PASSING, **task})).answers("Done.").answers(
        judge_review(80))
    response = client.post(EVALUATIONS, json={"target_provider_id": target["id"], "judge_provider_id": judge["id"]})
    assert response.status_code == 202, response.json()
    evaluation_run.join()
    evaluation_id = response.json()["evaluation_id"]
    assert client.get(f"/api/v1/ai-evaluations/{evaluation_id}").json()["lifecycle"] == "completed"
    return evaluation_id


def save(client, evaluation_id, name="Saved kata"):
    return client.post(f"/api/v1/ai-evaluations/{evaluation_id}/save-as-set", json={"name": name})


def test_completed_evaluation_is_saved_as_a_fixed_set_and_linked_to_it(client, evaluation_run, target, judge,
                                                                       command_controller):  # noqa: F811
    evaluation_id = completed_run(client, evaluation_run, target, judge)

    response = save(client, evaluation_id)

    assert response.status_code == 201
    saved = response.json()
    assert (saved["name"], saved["fixed"], saved["revision"]) == ("Saved kata", True, 1)
    assert saved["instruction"] == "Write add(a, b) into output/add.py."
    assert saved["constraints"] == ["add() returns the sum"]
    assert saved["sample_files"] == [{"path": "calc.py", "content": "VALUE = 1\n"}]
    assert saved["criteria"] == {key: f"{key} standard" for key in CRITERION_KEYS}
    assert client.get(f"/api/v1/ai-evaluations/{evaluation_id}").json()["evaluation_set"] == {
        "set_id": saved["set_id"], "name": "Saved kata", "revision": 1, "stale": False}
    groups = client.get("/api/v1/ai-evaluations/groups").json()["items"]
    assert [(group["kind"], group["set"]["set_id"], [item["evaluation_id"] for item in group["evaluations"]])
            for group in groups] == [("set", saved["set_id"], [evaluation_id])]


def test_evaluation_saved_once_cannot_be_saved_again(client, evaluation_run, target, judge,
                                                     command_controller):  # noqa: F811
    evaluation_id = completed_run(client, evaluation_run, target, judge)
    assert save(client, evaluation_id).status_code == 201

    again = save(client, evaluation_id, "Another name")

    assert again.status_code == 409 and again.json()["error"]["code"] == "evaluation_not_saveable"


@pytest.mark.parametrize("stage", ["completed", "failed", "running"])
def test_evaluation_without_a_task_package_or_not_completed_is_not_saveable(client, target, judge, stage):
    evaluation = evaluation_seed.create_evaluation(target, judge, stage=stage)

    response = save(client, evaluation["evaluation_id"])

    assert response.status_code == 409 and response.json()["error"]["code"] == "evaluation_not_saveable"


def test_save_as_set_with_a_taken_name_is_refused(client, evaluation_run, target, judge,
                                                  command_controller):  # noqa: F811
    evaluation_seed.create_set("Taken")
    evaluation_id = completed_run(client, evaluation_run, target, judge)

    response = save(client, evaluation_id, "taken")

    assert response.status_code == 409 and response.json()["error"]["code"] == "evaluation_set_name_conflict"


def test_save_as_set_needs_system_settings_permission_and_a_known_evaluation(client, api_client, worker_user):
    refused = api_client(worker_user).post("/api/v1/ai-evaluations/aie_missing/save-as-set", json={"name": "x"})
    missing = save(client, "aie_missing")

    assert refused.status_code == 403
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "evaluation_not_found"


def test_set_with_sample_files_and_criteria_is_fixed_and_a_reset_clears_both(client):
    created = client.post(SETS, json={"name": "Package", "instruction": "Do it.",
                                      "sample_files": [{"path": "a.py", "content": "x"}], "criteria": CRITERIA})
    assert created.status_code == 201
    body = created.json()
    assert body["fixed"] is True and body["revision"] == 1
    assert body["sample_files"] == [{"path": "a.py", "content": "x"}] and body["criteria"] == CRITERIA

    reset = client.put(f"{SETS}/{body['set_id']}", json={"name": "Package", "instruction": "Do it.",
                                                        "reset_package": True})

    assert reset.status_code == 200
    assert (reset.json()["fixed"], reset.json()["sample_files"], reset.json()["criteria"]) == (False, None, None)
    assert reset.json()["revision"] == 2


def test_set_without_package_fields_is_not_fixed(client):
    response = client.post(SETS, json={"name": "Plain", "instruction": "Do it."})

    assert response.status_code == 201
    assert (response.json()["sample_files"], response.json()["criteria"], response.json()["fixed"]) == (
        None, None, False)


def test_text_answer_target_receives_the_starting_file_contents_within_the_budget(client, evaluation_run, judge,
                                                                                 command_controller):  # noqa: F811
    api_target = provider_seed.register_api_provider(name="API target")
    code = "print('a')\n```inner```"
    big = [{"path": f"big{number}.txt", "content": "x" * 60_000} for number in range(4)]

    completed_run(client, evaluation_run, api_target, judge, files=[{"path": "src/a.py", "content": code}] + big)

    call = evaluation_run.transport.calls[1]
    assert call["transport"] == "api"
    assert f"/sample-project/src/a.py\n````\n{code}\n````" in call["prompt"]
    assert "/sample-project/big2.txt\n```\n" in call["prompt"]
    assert "/sample-project/big3.txt (60000 characters, content not included: prompt budget exceeded)" in call["prompt"]


def test_local_cli_target_receives_the_starting_file_names_only(client, evaluation_run, target, judge,
                                                               command_controller):  # noqa: F811
    code = "print('a')\n```inner```"

    completed_run(client, evaluation_run, target, judge, files=[{"path": "src/a.py", "content": code}])

    prompt = evaluation_run.transport.prompts[1]
    assert "/sample-project/src/a.py\n" in prompt and "- eval_" in prompt
    assert "```inner```" not in prompt


def test_target_without_starting_files_is_told_there_are_none(client, evaluation_run, judge,
                                                             command_controller):  # noqa: F811
    api_target = provider_seed.register_api_provider(name="API target")

    completed_run(client, evaluation_run, api_target, judge, files=[])

    prompt = evaluation_run.transport.prompts[1]
    assert "Current files in `eval_" in prompt and "`:\n- (none)" in prompt
    assert "- add() returns the sum" in prompt
