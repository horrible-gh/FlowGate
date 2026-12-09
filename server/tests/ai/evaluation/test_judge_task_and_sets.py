"""What the judge must write and what an evaluation set fixes: python unittest checks only, the Python standard
library rule in the instruction, and the checks a set keeps with its files and standard."""
import sys
from pathlib import Path

import pytest

from testkit.fakes.ai_evaluation import CHECK_COMMAND, CRITERION_KEYS, echo_checks, judge_review, judge_task
from testkit.fakes.command_queue import command_controller  # noqa: F401  (fixture)
from testkit.seed import ai_evaluation as evaluation_seed

EVALUATIONS = "/api/v1/ai-evaluations"
SETS = "/api/v1/ai-evaluation-sets"
STDLIB_NOTE = "Use only the Python standard library."
PASSING = echo_checks("Ran 1 test in 0.0s\n\nOK\n")
CRITERIA = {key: f"{key} rule" for key in CRITERION_KEYS}
SAMPLE_FILES = [{"path": "a.py", "content": "x"}]


def start(client, target, judge, **fields):
    response = client.post(EVALUATIONS, json={"target_provider_id": target["id"], "judge_provider_id": judge["id"],
                                              **fields})
    assert response.status_code == 202, response.json()
    return response.json()["evaluation_id"]


def settled(client, evaluation_run, evaluation_id):
    evaluation_run.join()
    return client.get(f"{EVALUATIONS}/{evaluation_id}").json()


def test_prepare_prompt_asks_for_standard_library_unittest_checks(client, evaluation_run, target, judge,
                                                                  command_controller):  # noqa: F811
    checks = {**PASSING, "command": "python3 -m unittest checks.test_out"}
    evaluation_run.transport.answers(judge_task(checks=checks)).answers("Done.").answers(judge_review(80))

    body = settled(client, evaluation_run, start(client, target, judge))

    assert body["lifecycle"] == "completed" and body["task"]["checks"]["command"] == checks["command"]
    assert evaluation_seed.check_command_run(body["evaluation_id"])["argv"] == [
        sys.executable, "-m", "unittest", "checks.test_out"]
    prompt = evaluation_run.transport.prompts[0]
    assert "Python standard library only" in prompt and "/checks/" in prompt and '"checks"' in prompt
    assert f'State "{STDLIB_NOTE}" in the instruction.' in prompt


@pytest.mark.parametrize("checks", [
    None,
    {"files": [], "command": CHECK_COMMAND},
    {**PASSING, "command": "pytest checks"},
    {**PASSING, "command": "python -c 'x'"},
    {**PASSING, "command": "python -m pytest"},
    {**PASSING, "command": "python -m 'unittest"},
    {**PASSING, "command": "python -m unittest " + "x" * 500},
    {"files": [{"path": "../t.py", "content": ""}], "command": CHECK_COMMAND},
], ids=["missing", "no_files", "pytest", "python_c", "python_m_pytest", "unparsable", "too_long", "path_escape"])
def test_judge_checks_that_are_not_python_unittest_fail_the_preparation(client, evaluation_run, target, judge,
                                                                        checks):
    evaluation_run.transport.answers(judge_task(checks=checks))

    body = settled(client, evaluation_run, start(client, target, judge))

    assert (body["lifecycle"], body["failure_stage"], body["reason_code"]) == (
        "failed", "preparing", "judge_output_invalid")


@pytest.mark.parametrize("instruction, expected", [
    ("Do X", f"Do X\n\n{STDLIB_NOTE}"),
    ("Use only the python standard library.", "Use only the python standard library."),
])
def test_run_on_a_set_keeps_its_task_adds_the_standard_library_rule_and_fixes_the_checks(
        client, evaluation_run, target, judge, command_controller, instruction, expected):  # noqa: F811
    kata = evaluation_seed.create_set("Kata", instruction=instruction)
    evaluation_run.transport.answers(judge_task(checks=PASSING)).answers("Done.").answers(judge_review(80))

    body = settled(client, evaluation_run, start(client, target, judge, evaluation_set_id=kata["set_id"]))

    assert body["lifecycle"] == "completed" and body["task"]["instruction"] == expected
    prompt = evaluation_run.transport.prompts[0]
    assert "FIXED by an evaluation set" in prompt and "Python standard library only" in prompt
    assert f'The server adds "{STDLIB_NOTE}" to the instruction' in prompt
    workspace = Path(evaluation_seed.check_command_run(body["evaluation_id"])["cwd"])
    assert (workspace / "instruction.md").read_text(encoding="utf-8").endswith(expected + "\n")
    fixed = client.get(SETS).json()["items"][0]
    assert (fixed["fixed"], fixed["checks"]) == (True, PASSING)


def test_set_keeps_its_checks_with_its_files_and_standard_and_a_reset_clears_them(client):
    created = client.post(SETS, json={"name": "Package", "instruction": "Do it.", "sample_files": SAMPLE_FILES,
                                      "criteria": CRITERIA, "checks": PASSING})
    assert created.status_code == 201
    assert (created.json()["fixed"], created.json()["checks"]) == (True, PASSING)

    reset = client.put(f"{SETS}/{created.json()['set_id']}", json={"name": "Package", "instruction": "Do it.",
                                                                    "reset_package": True})

    assert (reset.json()["fixed"], reset.json()["sample_files"], reset.json()["criteria"], reset.json()["checks"]) == (
        False, None, None, None)


@pytest.mark.parametrize("fields, errors", [
    ({"checks": PASSING},
     [{"field": "sample_files", "reason": "required"}, {"field": "criteria", "reason": "required"}]),
    ({"sample_files": SAMPLE_FILES, "criteria": CRITERIA, "checks": {**PASSING, "command": "sh -c x"}},
     [{"field": "checks", "key": "command", "reason": "invalid"}]),
], ids=["checks_alone", "not_unittest"])
def test_set_checks_without_files_and_standard_or_not_unittest_are_refused(client, fields, errors):
    response = client.post(SETS, json={"name": "Package", "instruction": "Do it.", **fields})

    assert response.status_code == 422 and response.json()["error"]["code"] == "evaluation_set_invalid"
    assert sorted(response.json()["error"]["errors"], key=str) == sorted(errors, key=str)


def test_set_checks_with_an_unknown_key_are_refused(client):
    response = client.post(SETS, json={"name": "Package", "instruction": "Do it.",
                                       "checks": {"files": [], "command": "x", "more": 1}})

    assert response.status_code == 422


def test_set_fixed_before_checks_existed_runs_without_them(client, evaluation_run, target, judge):
    created = client.post(SETS, json={"name": "Old package", "instruction": "Do it.", "sample_files": SAMPLE_FILES,
                                      "criteria": CRITERIA}).json()
    assert (created["fixed"], created["checks"]) == (True, None)
    evaluation_run.transport.answers("Done.").answers(judge_review(80))

    body = settled(client, evaluation_run, start(client, target, judge, evaluation_set_id=created["set_id"]))

    assert (body["lifecycle"], body["check_run"], body["task"]["checks"]) == ("completed", None, None)
    assert len(evaluation_run.transport.calls) == 2   # no judge preparation: the set brings the task
