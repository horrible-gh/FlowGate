"""A queued specification run taken by the run worker: what the stored run, the scenario and the cancel say afterwards.

``work_next`` is one step of the run worker loop (take the oldest queued run, execute it); the routes queue and
cancel, the run repository holds the state.
"""
from flowgate.delivery.verify.repository import ts_runs
from flowgate.delivery.verify.runs import service as runs
from testkit.seed import delivery_verify

WHOLE = "/api/v1/documents/{}/test-spec/runs"


def work_next():
    """Take the oldest queued run and execute it; None when nothing waited."""
    run = ts_runs.pick_next_running()
    if run is not None:
        runs.execute_run(run)
    return run


def queue_run(client, ts):
    response = client.post(WHOLE.format(ts["doc_id"]))
    assert response.status_code == 202, response.json()
    return response.json()["run_id"]


def test_a_queued_run_is_taken_by_the_worker_and_the_scenario_stays_busy_until_it_ends(client, auto_ts):
    run_id = queue_run(client, auto_ts)

    assert ts_runs.get_run(run_id)["status"] == "running"
    refused = client.post(WHOLE.format(auto_ts["doc_id"]))
    assert refused.status_code == 409 and refused.json()["error"] == "run_in_progress"


def test_a_scenario_saved_again_while_its_run_waits_ends_that_run_failed(client, auto_ts):
    run_id = queue_run(client, auto_ts)
    delivery_verify.save_again(auto_ts)

    taken = work_next()

    assert taken["run_id"] == run_id
    ended = ts_runs.get_run(run_id)
    assert ended["status"] == "failed" and ended["error"] == "ts_changed_before_execution"
    assert client.post(f"/api/v1/documents/test-run/{run_id}/cancel").json()["status"] == "failed"
    assert client.post(WHOLE.format(auto_ts["doc_id"])).status_code == 202


def newest_cases(ts):
    """``{case id: stored case row}`` of the scenario's newest record."""
    return {row["case_no"]: row for row in ts_runs.list_cases(ts_runs.latest_by_doc(ts["doc_id"])["run_id"])}


def test_a_case_whose_test_file_is_missing_is_blocked_and_the_run_still_records_its_result(client, auto_ts):
    run_id = queue_run(client, auto_ts)

    work_next()

    ended = ts_runs.get_run(run_id)
    assert ended["status"] == "passed" and not ended.get("error")
    blocked = newest_cases(auto_ts)["TC-002"]
    assert blocked["case_status"] == "BLOCKED"
    assert "automation_asset_missing: tests/test_sample.py" in (blocked["actual"] or "")


MISSING_AND_PRESENT = """---
test_contract_version: 2
---

# Two code cases, one test file missing

## Test Specification

### TC-001: its test file is missing
- procedure: run the missing test file
- expected: the test passes
- check: code
- run_command: pytest -q tests/test_missing.py

### TC-002: its test file is there
- procedure: run the test file
- expected: the test passes
- check: code
- run_command: pytest -q tests/test_sample.py
"""


def test_a_missing_test_file_blocks_only_its_case_and_the_next_case_runs(
        client, worktree_flow, admin_user, auto_root, command_controller):
    ts = delivery_verify.create_ts(worktree_flow, admin_user, MISSING_AND_PRESENT)
    (auto_root / "tests").mkdir(exist_ok=True)
    (auto_root / "tests" / "test_sample.py").write_text("def test_it():\n    assert True\n", encoding="utf-8")
    run_id = queue_run(client, ts)

    work_next()

    assert ts_runs.get_run(run_id)["status"] == "passed"
    cases = newest_cases(ts)
    assert cases["TC-001"]["case_status"] == "BLOCKED"
    assert "tests/test_missing.py" in (cases["TC-001"]["actual"] or "")
    assert cases["TC-002"]["case_status"] == "PASS"


def test_a_run_bound_to_a_test_card_hands_the_card_on_when_it_ends(auto_ts, admin_user, monkeypatch):
    """A TEST card's code run (``graph_code_run``) goes on with its card at its end, whatever its outcome."""
    from flowgate.ai.invoke import run_end_hooks, spec_execution

    ended = []
    monkeypatch.setitem(run_end_hooks._handlers, run_end_hooks.ON_TEST_CODE_RUN_ENDED, ended.append)
    card = {"flow_id": auto_ts["group_id"], "node_key": "t", "attempt_id": "att-1"}
    run_id = spec_execution.admit(auto_ts["doc_id"], case_id=None, runner_id=admin_user["user_id"], locale="ko",
                                  graph_code_run=card)["run_id"]

    work_next()

    assert [run["run_id"] for run in ended] == [run_id]
    assert ended[0]["status"] == "passed"


def test_a_cancelled_queued_run_is_never_taken(client, auto_ts):
    run_id = queue_run(client, auto_ts)
    assert client.post(f"/api/v1/documents/test-run/{run_id}/cancel").json()["status"] == "cancelled"

    assert work_next() is None

    assert ts_runs.get_run(run_id)["status"] == "cancelled"


def test_a_run_with_a_passing_test_file_ends_passed_and_frees_the_scenario(
        client, auto_ts, auto_root, command_controller):
    (auto_root / "tests").mkdir(exist_ok=True)
    (auto_root / "tests" / "test_sample.py").write_text("def test_it():\n    assert True\n", encoding="utf-8")
    run_id = queue_run(client, auto_ts)

    taken = work_next()

    assert taken["run_id"] == run_id
    ended = ts_runs.get_run(run_id)
    assert ended["status"] == "passed" and ended["case_passed"] == 1 and ended["case_failed"] == 0
    assert client.post(WHOLE.format(auto_ts["doc_id"])).status_code == 202
