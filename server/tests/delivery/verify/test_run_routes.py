"""Executable (contract 1) TS runs: start, cancel and the worker-token hand-off route."""
import pytest

from testkit import seed
from testkit.seed import delivery_verify


@pytest.fixture
def running(client, legacy_ts, source_mirror):
    """The run an administrator started on ``legacy_ts``."""
    response = client.post("/api/v1/documents/test-run", json={"doc_id": legacy_ts["doc_id"]})
    assert response.status_code == 202, response.json()
    return response.json()


def test_routes_refuse_an_anonymous_caller(anonymous_client):
    assert anonymous_client.post("/api/v1/documents/test-run", json={"doc_id": "d"}).status_code == 401
    assert anonymous_client.post("/api/v1/documents/test-run-request", json={"doc_id": "d"}).status_code == 401
    assert anonymous_client.post("/api/v1/documents/test-run/r1/cancel").status_code == 401


def test_start_of_an_approved_scenario_queues_a_run(client, legacy_ts, source_mirror):
    response = client.post("/api/v1/documents/test-run", json={"doc_id": legacy_ts["doc_id"]})

    assert response.status_code == 202, response.json()
    body = response.json()
    assert body["ok"] is True and body["doc_id"] == legacy_ts["doc_id"]
    assert body["status"] == "running" and body["case_total"] == 1
    assert body["setup_total"] == 0 and body["teardown_total"] == 0 and body["run_id"]


def test_start_while_a_run_is_in_progress_is_refused(client, legacy_ts, running):
    response = client.post("/api/v1/documents/test-run", json={"doc_id": legacy_ts["doc_id"]})

    assert response.status_code == 409
    assert response.json()["error"] == "run_in_progress" and response.json()["run_id"] == running["run_id"]


def test_start_by_a_user_without_the_run_permission_is_refused(outsider_client, legacy_ts, source_mirror):
    response = outsider_client.post("/api/v1/documents/test-run", json={"doc_id": legacy_ts["doc_id"]})

    assert response.status_code == 403


def test_start_by_a_worker_token_is_refused(api_client, worker_token, legacy_ts):
    response = api_client(token=worker_token(legacy_ts)).post(
        "/api/v1/documents/test-run", json={"doc_id": legacy_ts["doc_id"]})

    assert response.status_code == 403
    assert response.json()["error"] == "user_session_required"


def test_start_without_a_document_id_is_a_validation_error(client):
    assert client.post("/api/v1/documents/test-run", json={}).status_code == 422


def test_start_of_an_unknown_document_is_not_found(client):
    response = client.post("/api/v1/documents/test-run", json={"doc_id": "flowgate.none.0001.0001-TS"})

    assert response.status_code == 404


def test_start_of_a_document_that_is_not_a_scenario_is_refused(client, flow, admin_user, source_mirror):
    note = seed.documents.create_document(flow, admin_user, type_code="N")

    response = client.post("/api/v1/documents/test-run", json={"doc_id": note["doc_id"]})

    assert response.status_code == 422
    assert response.json()["error"] == "no_test_cases"


def test_start_of_an_unapproved_scenario_is_refused(client, flow, admin_user, source_mirror):
    draft = delivery_verify.create_ts(flow, admin_user, approved=False)

    response = client.post("/api/v1/documents/test-run", json={"doc_id": draft["doc_id"]})

    assert response.status_code == 409
    body = response.json()
    assert body["error"] == "doc_not_approved" and body["doc_id"] == draft["doc_id"]


def test_start_of_a_specification_scenario_is_refused(client, spec_ts, source_mirror):
    response = client.post("/api/v1/documents/test-run", json={"doc_id": spec_ts["doc_id"]})

    assert response.status_code == 422
    assert response.json()["error"] == "spec_ts_not_executable"


def test_start_of_a_scenario_with_an_unknown_contract_is_refused(client, flow, admin_user, source_mirror):
    odd = delivery_verify.create_ts(flow, admin_user, "---\ntest_contract_version: x\n---\n\n# Odd\n")

    response = client.post("/api/v1/documents/test-run", json={"doc_id": odd["doc_id"]})

    assert response.status_code == 422
    assert response.json()["error"] == "unsupported_contract"


def test_start_without_a_source_folder_is_refused(client, legacy_ts):
    response = client.post("/api/v1/documents/test-run", json={"doc_id": legacy_ts["doc_id"]})

    assert response.status_code == 422
    assert response.json()["error"] == "src_root_missing"


@pytest.mark.parametrize("body, code", [
    ("# Scenario\n\nno cases here\n", "no_test_cases"),
    ("## Test Cases\n\n### TC-1: no command\n- expect: something\n", "invalid_case_block"),
    ("## Test Cases\n\n### TC-1: no expectation\n- cmd: `echo ok`\n", "invalid_case_block"),
    ("## Test Cases\n\n### first: bad heading\n- cmd: `echo ok`\n- expect: ok\n", "invalid_case_block"),
    ("## Test Cases\n\n### TC-1: bad assert\n- cmd: `echo ok`\n- expect: ok\n- assert: nope:1\n", "invalid_case_block"),
])
def test_start_of_a_scenario_that_does_not_parse_is_refused(client, flow, admin_user, source_mirror, body, code):
    broken = delivery_verify.create_ts(flow, admin_user, body)

    response = client.post("/api/v1/documents/test-run", json={"doc_id": broken["doc_id"]})

    assert response.status_code == 422
    assert response.json()["error"] == code


def test_cancel_of_a_run_nobody_picked_up_ends_it_at_once(client, running):
    response = client.post(f"/api/v1/documents/test-run/{running['run_id']}/cancel")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "run_id": running["run_id"], "status": "cancelled"}


def test_cancel_of_a_finished_run_repeats_its_state(client, running):
    client.post(f"/api/v1/documents/test-run/{running['run_id']}/cancel")

    again = client.post(f"/api/v1/documents/test-run/{running['run_id']}/cancel")

    assert again.status_code == 200 and again.json()["status"] == "cancelled"


def test_a_new_run_can_start_after_the_cancel(client, legacy_ts, running):
    client.post(f"/api/v1/documents/test-run/{running['run_id']}/cancel")

    response = client.post("/api/v1/documents/test-run", json={"doc_id": legacy_ts["doc_id"]})

    assert response.status_code == 202 and response.json()["run_id"] != running["run_id"]


def test_cancel_of_an_unknown_run_is_not_found(client):
    response = client.post("/api/v1/documents/test-run/run-unknown/cancel")

    assert response.status_code == 404


def test_cancel_by_a_user_without_the_run_permission_is_refused(outsider_client, running):
    response = outsider_client.post(f"/api/v1/documents/test-run/{running['run_id']}/cancel")

    assert response.status_code == 403


def test_cancel_by_a_worker_token_is_refused(api_client, worker_token, spec_ts, running):
    response = api_client(token=worker_token(spec_ts)).post(f"/api/v1/documents/test-run/{running['run_id']}/cancel")

    assert response.status_code == 403
    assert response.json()["error"] == "user_session_required"


def test_run_request_issues_a_test_run_token_for_the_scenario(client, spec_ts, flow):
    response = client.post("/api/v1/documents/test-run-request", json={"doc_id": spec_ts["doc_id"]})

    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["doc_ref"] == spec_ts["doc_id"] and body["action_scope"] == "test_run"
    assert body["group_id"] == flow["group_id"]
    assert body["token"] and body["token_id"] and body["mention"]


def test_run_request_of_an_unknown_document_is_not_found(client):
    response = client.post("/api/v1/documents/test-run-request", json={"doc_id": "flowgate.none.0001.0001-TS"})

    assert response.status_code == 404


def test_run_request_by_a_user_without_the_run_permission_is_refused(outsider_client, spec_ts):
    response = outsider_client.post("/api/v1/documents/test-run-request", json={"doc_id": spec_ts["doc_id"]})

    assert response.status_code == 403


def test_run_request_by_a_worker_token_is_refused(api_client, worker_token, spec_ts):
    response = api_client(token=worker_token(spec_ts)).post(
        "/api/v1/documents/test-run-request", json={"doc_id": spec_ts["doc_id"]})

    assert response.status_code == 403
    assert response.json()["error"] == "user_session_required"


def test_run_request_without_a_document_id_is_a_validation_error(client):
    assert client.post("/api/v1/documents/test-run-request", json={}).status_code == 422
