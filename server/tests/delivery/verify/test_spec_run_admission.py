"""Server runs of a specification TS with an automated case: admission, the refusals and the run states."""
import pytest

from testkit.seed import delivery_verify

WHOLE = "/api/v1/documents/{}/test-spec/runs"
ONE_CASE = "/api/v1/documents/{}/test-spec/cases/TC-002/run"


def test_the_whole_scenario_is_queued_for_its_automated_cases(client, auto_ts):
    response = client.post(WHOLE.format(auto_ts["doc_id"]))

    assert response.status_code == 202, response.json()
    body = response.json()
    assert body["ok"] is True and body["doc_id"] == auto_ts["doc_id"] and body["run_id"]
    assert body["status"] == "running" and body["phase"] == "queued" and body["basis_id"] is None
    assert body["selected_case_ids"] == ["TC-002"] and body["case_total"] == 1


def test_one_automated_case_is_queued_alone(client, auto_ts):
    response = client.post(ONE_CASE.format(auto_ts["doc_id"]))

    assert response.status_code == 202, response.json()
    body = response.json()
    assert body["doc_id"] == auto_ts["doc_id"] and body["status"] == "running" and body["phase"] == "queued"
    assert body["selected_case_ids"] == ["TC-002"] and body["case_total"] == 1


def test_a_manual_case_is_still_refused_next_to_an_automated_one(client, auto_ts):
    response = client.post(f"/api/v1/documents/{auto_ts['doc_id']}/test-spec/cases/TC-001/run")

    assert response.status_code == 422
    assert response.json()["error"] == "case_not_selectable"


@pytest.mark.parametrize("path", [WHOLE, ONE_CASE])
def test_a_run_in_progress_keeps_the_scenario_busy(client, auto_ts, path):
    first = client.post(WHOLE.format(auto_ts["doc_id"]))

    response = client.post(path.format(auto_ts["doc_id"]))

    assert response.status_code == 409
    assert response.json()["error"] == "run_in_progress" and response.json()["run_id"] == first.json()["run_id"]


@pytest.mark.parametrize("path", [WHOLE, ONE_CASE])
def test_a_failure_waiting_for_its_origin_review_blocks_a_new_run(client, auto_ts, path):
    pending = delivery_verify.make_run(auto_ts, "failure_origin_pending")

    response = client.post(path.format(auto_ts["doc_id"]))

    assert response.status_code == 409
    assert response.json()["error"] == "failure_origin_pending" and response.json()["run_id"] == pending["run_id"]


@pytest.mark.parametrize("path", [WHOLE, ONE_CASE])
def test_a_run_in_a_disposed_group_is_refused(client, auto_ts, worktree_flow, admin_user, path):
    delivery_verify.dispose_group(worktree_flow, admin_user)

    response = client.post(path.format(auto_ts["doc_id"]))

    assert response.status_code == 409
    assert response.json()["error"] == "group_disposed"


def test_a_result_for_a_scenario_of_a_disposed_group_is_refused(client, flow, admin_user, spec_ts):
    delivery_verify.dispose_group(flow, admin_user)

    recorded = client.post("/api/v1/documents/test-results", json={
        "doc_id": spec_ts["doc_id"], "results": [{"case_id": "TC-001", "status": "PASS"}]})
    commented = client.post("/api/v1/documents/test-results", json={
        "doc_id": spec_ts["doc_id"], "overall_comment": "late note"})

    for response in (recorded, commented):
        assert response.status_code == 409
        assert response.json()["error"] == "group_disposed"


def test_an_executable_run_in_a_disposed_group_is_refused(client, flow, admin_user, legacy_ts, source_mirror):
    delivery_verify.dispose_group(flow, admin_user)

    response = client.post("/api/v1/documents/test-run", json={"doc_id": legacy_ts["doc_id"]})

    assert response.status_code == 409
    assert response.json()["error"] == "group_disposed"


def test_an_executable_run_waits_for_the_failure_origin_review(client, legacy_ts, source_mirror):
    pending = delivery_verify.make_run(legacy_ts, "failure_origin_pending")

    response = client.post("/api/v1/documents/test-run", json={"doc_id": legacy_ts["doc_id"]})

    assert response.status_code == 409
    assert response.json()["error"] == "failure_origin_pending" and response.json()["run_id"] == pending["run_id"]


# Run state table: the state a cancel leaves each stored state in (running = queued, not picked by a worker).
@pytest.mark.parametrize("state, after", [
    ("running", "cancelled"),
    ("picked", "cancelling"),
    ("cancelling", "cancelling"),
    ("cancelled", "cancelled"),
    ("passed", "passed"),
    ("failed", "failed"),
    ("failure_origin_pending", "failed"),
])
def test_a_cancel_leaves_each_run_state_in_its_next_state(client, auto_ts, state, after):
    run = delivery_verify.make_run(auto_ts, state)

    response = client.post(f"/api/v1/documents/test-run/{run['run_id']}/cancel")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "run_id": run["run_id"], "status": after}


@pytest.mark.parametrize("state", ["passed", "failed", "cancelled"])
def test_a_scenario_with_an_ended_run_takes_a_new_run(client, auto_ts, state):
    ended = delivery_verify.make_run(auto_ts, state)

    response = client.post(WHOLE.format(auto_ts["doc_id"]))

    assert response.status_code == 202, response.json()
    assert response.json()["run_id"] != ended["run_id"]


@pytest.mark.parametrize("state", ["running", "picked", "cancelling"])
def test_a_scenario_with_a_live_run_refuses_a_new_run(client, auto_ts, state):
    live = delivery_verify.make_run(auto_ts, state)

    response = client.post(WHOLE.format(auto_ts["doc_id"]))

    assert response.status_code == 409
    assert response.json()["error"] == "run_in_progress" and response.json()["run_id"] == live["run_id"]


def test_a_cancelled_queued_run_frees_the_scenario(client, auto_ts):
    first = client.post(WHOLE.format(auto_ts["doc_id"])).json()

    cancelled = client.post(f"/api/v1/documents/test-run/{first['run_id']}/cancel")
    again = client.post(WHOLE.format(auto_ts["doc_id"]))

    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert again.status_code == 202 and again.json()["run_id"] != first["run_id"]
