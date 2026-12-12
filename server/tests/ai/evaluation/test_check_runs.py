"""The judge's checks: after the target, the server writes them under ``checks/`` and runs them with unittest on the
test command line, on the files the target left or gave in its text answer, and hands the result to the judge.
Checks a plain user's own judge wrote never run. The ends a real run cannot reach in a test (the 120-second limit, the
queue's wait limit, a cancel while the check waits) come from ``scripted_command_queue``."""
import sys
from pathlib import Path

import pytest

from flowgate.infra.process import command_limits
from testkit.fakes.ai_evaluation import CHECK_COMMAND, echo_checks, judge_review, judge_task, unittest_checks
from testkit.fakes.ai_providers import endpoint_lookup  # noqa: F401  (fixture)
from testkit.fakes.command_queue import command_controller, scripted_command_queue  # noqa: F401  (fixtures)
from testkit.seed import ai_evaluation as evaluation_seed
from testkit.seed import ai_providers as provider_seed
from testkit.wait import until

EVALUATIONS = "/api/v1/ai-evaluations"
MINE = "/api/v1/me/ai-providers"
STARTING_FILES = [{"path": "a.py", "content": "x = 1\n"}]
ANSWER = """I wrote the program.

### output/app.py
```python
print('hi')
```

`sample-project/a.py`:
````
x = 2
```inner```
````

**checks/planted.py**
```
import os
```
"""
APP_CHECKS = unittest_checks(
    "import pathlib\nimport unittest\n\n\nclass Deliverables(unittest.TestCase):\n"
    "    def test_app(self):\n"
    "        self.assertEqual(pathlib.Path('output/app.py').read_text(), \"print('hi')\\n\")\n\n"
    "    def test_sample(self):\n"
    "        self.assertIn('x = 2', pathlib.Path('sample-project/a.py').read_text())\n")
ONE_FAILING_CHECKS = unittest_checks(
    "import unittest\n\n\nclass Deliverables(unittest.TestCase):\n"
    "    def test_one(self):\n        pass\n\n    def test_two(self):\n        pass\n\n"
    "    def test_three(self):\n        self.fail('wrong sum')\n")
PASSING = echo_checks("Ran 1 test in 0.0s\n\nOK\n")


@pytest.fixture
def api_target(store):
    return provider_seed.register_api_provider(name="Text target")


def evaluate(client, evaluation_run, target, judge, checks, answer="Done."):
    """One evaluation of ``target`` whose judge wrote ``checks``; returns the settled detail."""
    evaluation_run.transport.answers(judge_task(files=STARTING_FILES, checks=checks)).answers(answer).answers(
        judge_review(80))
    started = client.post(EVALUATIONS, json={"target_provider_id": target["id"], "judge_provider_id": judge["id"]})
    assert started.status_code == 202, started.json()
    evaluation_run.join()
    body = client.get(f"{EVALUATIONS}/{started.json()['evaluation_id']}").json()
    assert body["lifecycle"] == "completed", body
    return body


def test_checks_run_after_the_target_on_the_files_of_its_text_answer(client, evaluation_run, judge, api_target,
                                                                    command_controller):  # noqa: F811
    body = evaluate(client, evaluation_run, api_target, judge, APP_CHECKS, ANSWER)

    run = body["check_run"]
    assert (run["status"], run["exit_code"], run["passed"], run["total"], run["command"], run["reason_code"]) == (
        "passed", 0, 2, 2, CHECK_COMMAND, None)
    assert isinstance(run["duration_ms"], int) and body["task"]["checks"] == APP_CHECKS
    assert client.get(EVALUATIONS).json()["items"][0]["check_run"] == run
    origins = {item["path"]: item["origin"] for item in body["artifacts"]}
    assert origins["output/app.py"] == "created" and origins["sample-project/a.py"] == "modified"
    assert not any(path.startswith("checks/") for path in origins)
    prompts = evaluation_run.transport.prompts
    assert "import unittest" not in prompts[1]
    assert "Server check run" in prompts[2] and CHECK_COMMAND in prompts[2]
    queued = evaluation_seed.check_command_run(body["evaluation_id"])
    assert queued["cmd_line"] == command_limits.TEST
    assert queued["argv"] == [sys.executable, "-m", "unittest", "discover", "-s", "checks"]
    assert queued["timeout_seconds"] == 120 and queued["env_ref"].startswith("evalcheck:")
    # The file the target's answer named under checks/ was never written: only the judge's checks are there.
    assert sorted(path.name for path in (Path(queued["cwd"]) / "checks").iterdir()) == ["test_out.py"]


def test_failing_check_is_counted_and_the_judge_scores_execution_on_it(client, evaluation_run, judge, api_target,
                                                                      command_controller):  # noqa: F811
    body = evaluate(client, evaluation_run, api_target, judge, ONE_FAILING_CHECKS)

    run = body["check_run"]
    assert (run["status"], run["exit_code"], run["passed"], run["total"]) == ("failed", 1, 2, 3)
    assert "FAILED (failures=1)" in run["output_tail"]
    review = evaluation_run.transport.prompts[2]
    assert CHECK_COMMAND in review and "exit code: 1, 2 of 3 tests passed" in review
    assert 'Base the "execution" score on this result.' in review and "do not mark it down" not in review
    assert "the commands the TARGET asked for" in review


def test_review_of_a_local_cli_target_does_not_excuse_missing_files(client, evaluation_run, target, judge,
                                                                   command_controller):  # noqa: F811
    evaluate(client, evaluation_run, target, judge, ONE_FAILING_CHECKS)

    review = evaluation_run.transport.prompts[2]
    assert "Server check run" in review and "do not mark it down" not in review


def test_evaluation_without_checks_carries_no_check_run(client, evaluation_run, target, judge):
    evaluation = evaluation_seed.create_evaluation(target, judge)

    body = client.get(f"{EVALUATIONS}/{evaluation['evaluation_id']}").json()
    listed = client.get(EVALUATIONS).json()["items"][0]

    assert body["check_run"] is None and body["task"]["checks"] is None and listed["check_run"] is None


@pytest.mark.parametrize("output, exit_code, counts", [
    ("Ran 5 tests in 1.2s\n\nOK\n", 0, (5, 5)),
    ("Ran 1 test in 0.1s\n\nFAILED (failures=1, errors=0)\n", 1, (0, 1)),
    ("Ran 4 tests in 0.1s\n\nFAILED (errors=1, skipped=1)\n", 1, (2, 4)),
    ("Ran 4 tests in 0.1s\n", 1, (None, 4)),
    ("Traceback ...", 1, (None, None)),
    # A verdict before the last Ran line belongs to another run.
    ("Ran 2 tests in 0.1s\n\nOK\nRan 3 tests in 0.1s\nTraceback ...\n", 1, (None, 3)),
    ("Ran 2 tests in 0.1s\n\nFAILED (failures=2)\nRan 3 tests in 0.1s\n\nOK\n", 0, (3, 3)),
], ids=["ok", "failed", "errors_and_skipped", "no_verdict", "no_summary", "verdict_of_another_run", "last_run_ok"])
def test_check_run_counts_come_from_the_last_unittest_summary(client, evaluation_run, target, judge,
                                                             command_controller, output, exit_code,  # noqa: F811
                                                             counts):
    body = evaluate(client, evaluation_run, target, judge, echo_checks(output, exit_code))

    assert (body["check_run"]["passed"], body["check_run"]["total"]) == counts
    assert body["check_run"]["status"] == ("passed" if exit_code == 0 else "failed")


def test_checks_run_with_home_and_temp_in_the_scratch_and_without_server_secrets(
        client, evaluation_run, target, judge, command_controller, monkeypatch):  # noqa: F811
    monkeypatch.setenv("FLOWGATE_TOKEN_PEPPER", "secret")
    names = ("HOME", "TMPDIR", "TEMP", "TMP", "PYTHONDONTWRITEBYTECODE")
    source = ("import os\nimport sys\n\n"
              f"for name in {names!r}:\n    sys.stderr.write(name + '=' + os.environ.get(name, '-') + '\\n')\n"
              "sys.stderr.write('pepper=' + str('FLOWGATE_TOKEN_PEPPER' in os.environ) + '\\n')\n"
              "sys.stderr.flush()\nos._exit(0)\n")

    body = evaluate(client, evaluation_run, target, judge, unittest_checks(source))

    runtime = Path(evaluation_seed.check_command_run(body["evaluation_id"])["cwd"]).parent / "tmp" / "eval-check"
    lines = set(body["check_run"]["output_tail"].splitlines())
    assert {f"HOME={runtime / 'home'}", f"TMPDIR={runtime / 'tmp'}", f"TEMP={runtime / 'tmp'}",
            f"TMP={runtime / 'tmp'}", "PYTHONDONTWRITEBYTECODE=1", "pepper=False"} <= lines


def own_providers(user_client, *names):
    """Save ``names`` as the signed-in user's own local API connections; returns their views by name."""
    rows = [{"name": name, "exec_type": "api", "exec_location": "local", "kind": "custom", "api_model": "m",
             "api_base_url": "https://api.example.test/v1", "api_key": "k-own-0001"} for name in names]
    response = user_client.put(MINE, json={"providers": rows})
    assert response.status_code == 200, response.json()
    return {row["name"]: row for row in response.json()["providers"]}


@pytest.fixture
def owner_client(api_client, worker_user, endpoint_lookup):  # noqa: F811
    endpoint_lookup.resolves("api.example.test", "93.184.216.34")
    return api_client(worker_user)


def test_checks_of_a_plain_users_own_judge_never_run(owner_client, evaluation_run, command_controller):  # noqa: F811
    own = own_providers(owner_client, "My target", "My judge")

    body = evaluate(owner_client, evaluation_run, own["My target"], own["My judge"], APP_CHECKS, ANSWER)

    assert body["check_run"] == {
        "status": "error", "exit_code": None, "passed": None, "total": None, "duration_ms": None,
        "command": CHECK_COMMAND, "output_tail": "", "reason_code": "checks_untrusted_judge"}
    assert body["task"]["checks"] is None and evaluation_seed.check_command_run(body["evaluation_id"]) is None
    assert "Server check run" not in evaluation_run.transport.prompts[2]
    assert {item["path"]: item["origin"] for item in body["artifacts"]}["output/app.py"] == "created"


@pytest.mark.parametrize("starter", ["plain user with a system judge", "manager with an own judge"])
def test_checks_run_for_a_system_judge_or_a_manager(client, owner_client, evaluation_run, judge,
                                                   command_controller, starter):  # noqa: F811
    if starter == "manager with an own judge":
        pair = (provider_seed.register_api_provider(name="System target"), own_providers(client, "Admin judge")[
            "Admin judge"])
        body = evaluate(client, evaluation_run, *pair, PASSING)
    else:
        body = evaluate(owner_client, evaluation_run, own_providers(owner_client, "My target")["My target"], judge,
                        PASSING)

    assert (body["check_run"]["status"], body["check_run"]["reason_code"]) == ("passed", None)


def test_check_run_out_of_time_is_timed_out_without_counts(client, evaluation_run, target, judge,
                                                           scripted_command_queue):  # noqa: F811
    scripted_command_queue.ends(status="failed", exit_code=None, timed_out=1, error_code="command_timed_out",
                                stderr_tail="")

    run = evaluate(client, evaluation_run, target, judge, PASSING)["check_run"]

    assert (run["status"], run["passed"], run["total"]) == ("timed_out", None, None)
    assert scripted_command_queue.calls[0]["timeout_seconds"] == 120


def test_check_run_the_queue_never_started_is_an_error_with_its_refusal(client, evaluation_run, target, judge,
                                                                        scripted_command_queue):  # noqa: F811
    scripted_command_queue.ends(status="failed", exit_code=None, error_code="command_wait_expired",
                                started_at=None, stderr_tail="")

    run = evaluate(client, evaluation_run, target, judge, PASSING)["check_run"]

    assert (run["status"], run["reason_code"]) == ("error", "command_wait_expired")
    assert run["output_tail"] and run["duration_ms"] is None


def test_cancel_while_the_checks_run_stops_them_and_the_judge_never_reviews(client, evaluation_run, target, judge,
                                                                            scripted_command_queue):  # noqa: F811
    scripted_command_queue.holds_until_cancelled()
    evaluation_run.transport.answers(judge_task(checks=PASSING)).answers("Done.").answers(judge_review(80))
    started = client.post(EVALUATIONS, json={"target_provider_id": target["id"], "judge_provider_id": judge["id"]})
    assert started.status_code == 202, started.json()
    evaluation_id = started.json()["evaluation_id"]
    until(scripted_command_queue.waiting.is_set, timeout=15, message="the checks never started")

    cancelled = client.post(f"{EVALUATIONS}/{evaluation_id}/cancel")
    evaluation_run.join()

    assert cancelled.status_code == 200 and cancelled.json()["lifecycle"] == "cancelled"
    assert scripted_command_queue.cancel_seen.is_set()
    body = client.get(f"{EVALUATIONS}/{evaluation_id}").json()
    assert (body["lifecycle"], body["check_run"]) == ("cancelled", None)
    assert len(evaluation_run.transport.prompts) == 2
