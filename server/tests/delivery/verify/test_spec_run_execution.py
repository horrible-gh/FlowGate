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


def test_a_run_whose_automated_test_file_is_missing_ends_failed_without_running_a_case(client, auto_ts):
    run_id = queue_run(client, auto_ts)

    work_next()

    ended = ts_runs.get_run(run_id)
    assert ended["status"] == "failed" and ended["error"] in (
        "automation_asset_missing", "test_asset_not_captured", "product_source_or_invalid_test_asset")
    assert ended["case_passed"] == 0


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
