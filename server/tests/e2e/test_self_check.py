"""Scenario: a Self-check command is queued through the route, run by the server's own queue worker (the ``fake_check`` double) and read back as passed or failed."""
DRAFT_RUNS = "/api/v1/self-check/draft/runs"
PASSED = {"code": 0, "stdout": "self-check passed\n"}
FAILED = {"code": 3, "stdout": "self-check failed\n", "stderr": "1 check failed\n"}


def report_runs(world: dict) -> str:
    return f"/api/v1/documents/{world['tr']['doc_id']}/self-check/runs"


def ran_once(fake_check, extra: str) -> bool:
    """The double was started exactly once by the server, with ``extra`` as its argument."""
    return [call["extra"] for call in fake_check.invocations()] == [[extra]]


def test_report_command_that_passes_ends_completed_with_exit_zero(self_check_session, fake_check, ended_run, e2e_server):
    client, world = self_check_session
    runs = report_runs(world)
    fake_check.steps([PASSED])

    queued = client.post(runs, json_body=fake_check.request("report"))
    assert queued.status_code == 202, queued.text
    run_id = queued.json()["self_check_run_id"]
    run = ended_run(client, runs, run_id)

    assert queued.json()["status"] == "queued"
    assert (run["status"], run["exit_code"], run["timed_out"], run["error_code"]) == ("completed", 0, False, None), (run, fake_check.invocations(), e2e_server.log_tail()[-4000:])
    assert "self-check passed" in run["stdout_tail"]
    assert [row["self_check_run_id"] for row in client.get(runs).json()["runs"]] == [run_id]
    assert ran_once(fake_check, "report"), fake_check.invocations()


def test_report_command_that_fails_ends_completed_with_its_exit_code(self_check_session, fake_check, ended_run, e2e_server):
    client, world = self_check_session
    runs = report_runs(world)
    fake_check.steps([FAILED])

    queued = client.post(runs, json_body=fake_check.request("report"))
    assert queued.status_code == 202, queued.text
    run = ended_run(client, runs, queued.json()["self_check_run_id"])

    assert (run["status"], run["exit_code"], run["timed_out"], run["error_code"]) == ("completed", 3, False, None), (run, fake_check.invocations(), e2e_server.log_tail()[-4000:])
    assert "self-check failed" in run["stdout_tail"]
    assert "1 check failed" in run["stderr_tail"]
    assert ran_once(fake_check, "report"), fake_check.invocations()


def test_draft_command_that_passes_ends_completed_and_is_read_by_its_owner(self_check_session, fake_check, ended_run, e2e_server):
    client, world = self_check_session
    owner = world["draft_token"]
    fake_check.steps([PASSED])

    queued = client.post(DRAFT_RUNS, json_body=fake_check.request("draft"), token=owner)
    assert queued.status_code == 202, queued.text
    run_id = queued.json()["self_check_run_id"]
    run = ended_run(client, DRAFT_RUNS, run_id, token=owner)

    assert (run["status"], run["exit_code"], run["error_code"]) == ("completed", 0, None), (run, fake_check.invocations(), e2e_server.log_tail()[-4000:])
    assert "self-check passed" in run["stdout_tail"]
    listed = client.get(DRAFT_RUNS, token=owner).json()["runs"]
    assert [row["self_check_run_id"] for row in listed] == [run_id]
    assert ran_once(fake_check, "draft"), fake_check.invocations()


def test_draft_command_that_fails_ends_completed_with_its_exit_code(self_check_session, fake_check, ended_run, e2e_server):
    client, world = self_check_session
    owner = world["draft_token"]
    fake_check.steps([FAILED])

    queued = client.post(DRAFT_RUNS, json_body=fake_check.request("draft"), token=owner)
    assert queued.status_code == 202, queued.text
    run = ended_run(client, DRAFT_RUNS, queued.json()["self_check_run_id"], token=owner)

    assert (run["status"], run["exit_code"], run["error_code"]) == ("completed", 3, None), (run, fake_check.invocations(), e2e_server.log_tail()[-4000:])
    assert "self-check failed" in run["stdout_tail"]
    assert "1 check failed" in run["stderr_tail"]
    assert ran_once(fake_check, "draft"), fake_check.invocations()
