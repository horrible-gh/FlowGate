"""Recording results of a specification TS and its overall comment: POST /documents/test-results."""
import pytest

from testkit import seed
from testkit.seed import delivery_verify

MANUAL_PASS = [{"case_id": "TC-001", "status": "PASS"}]


def test_route_refuses_an_anonymous_caller(anonymous_client):
    assert anonymous_client.post("/api/v1/documents/test-results", json={"doc_id": "d"}).status_code == 401


def test_a_manual_pass_is_recorded_and_the_overall_is_computed(client, spec_ts):
    response = client.post("/api/v1/documents/test-results", json={
        "doc_id": spec_ts["doc_id"], "results": MANUAL_PASS, "overall": "FAIL"})

    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["ok"] is True and body["doc_id"] == spec_ts["doc_id"] and body["run_id"]
    assert body["contract_version"] == 2
    assert body["overall"] == "PASS"
    assert body["summary"]["counts"]["pass"] == 1


def test_a_failed_case_is_left_with_the_person_who_entered_it(client, spec_ts):
    response = client.post("/api/v1/documents/test-results", json={
        "doc_id": spec_ts["doc_id"], "results": [{"case_id": "TC-001", "status": "FAIL", "actual": "blank"}]})

    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["overall"] == "FAIL" and body["gate_passed"] is False
    assert body["failure_origin"]["routed"] == "human"


def test_a_result_for_an_unknown_case_is_reported_as_unmapped(client, spec_ts):
    response = client.post("/api/v1/documents/test-results", json={
        "doc_id": spec_ts["doc_id"], "results": [{"case_id": "TC-777", "status": "PASS"}]})

    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["overall"] != "PASS" and body["unmapped"][0]["case_id"] == "TC-777"


def test_overall_comment_is_saved_on_the_newest_record(client, spec_ts):
    client.post("/api/v1/documents/test-results", json={"doc_id": spec_ts["doc_id"], "results": MANUAL_PASS})

    response = client.post("/api/v1/documents/test-results", json={
        "doc_id": spec_ts["doc_id"], "overall_comment": "  checked by hand  "})

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["ok"] is True and body["overall_comment"] == "checked by hand"


def _newest_meta(doc_id):
    from flowgate.delivery.verify.repository import ts_runs
    from flowgate.delivery.verify.runs import service
    return service.test_spec_service.load_result_meta(ts_runs.latest_spec_run(doc_id)["result_meta"])


def test_overall_comment_keeps_its_own_writer_and_time(client, spec_ts, admin_user):
    """F172-16: the report window shows who saved the comment and when, not the newest case result's recorder."""
    from flowgate.delivery.verify.runs import service
    client.post("/api/v1/documents/test-results", json={"doc_id": spec_ts["doc_id"], "results": MANUAL_PASS})

    response = client.post("/api/v1/documents/test-results", json={
        "doc_id": spec_ts["doc_id"], "overall_comment": "checked by hand"})

    assert response.status_code == 200, response.json()
    by = response.json()["overall_comment_by"]
    assert by["kind"] == "human" and by["id"] in (admin_user.get("user_id"), admin_user.get("id")) and by["name"] and by["at"]
    assert _newest_meta(spec_ts["doc_id"])["overall_comment_by"] == by
    report = service.scenario_report(spec_ts["doc_id"], [], None)
    assert report["overall_comment"] == "checked by hand" and report["overall_comment_by"] == by


def test_a_later_result_without_a_comment_keeps_the_comment_writer(client, spec_ts):
    client.post("/api/v1/documents/test-results", json={"doc_id": spec_ts["doc_id"], "results": MANUAL_PASS})
    saved = client.post("/api/v1/documents/test-results", json={
        "doc_id": spec_ts["doc_id"], "overall_comment": "checked by hand"}).json()["overall_comment_by"]

    client.post("/api/v1/documents/test-results", json={"doc_id": spec_ts["doc_id"], "results": MANUAL_PASS})

    meta = _newest_meta(spec_ts["doc_id"])
    assert meta["overall_comment"] == "checked by hand" and meta["overall_comment_by"] == saved


def test_a_comment_sent_with_results_is_written_by_that_submitter(client, spec_ts):
    response = client.post("/api/v1/documents/test-results", json={
        "doc_id": spec_ts["doc_id"], "results": MANUAL_PASS, "overall_comment": "with the result"})

    assert response.status_code == 201, response.json()
    by = _newest_meta(spec_ts["doc_id"])["overall_comment_by"]
    assert by["kind"] == "human" and by["at"]


def test_a_comment_saved_before_its_writer_was_kept_has_no_writer(client, spec_ts):
    from flowgate.delivery.verify.runs import service
    client.post("/api/v1/documents/test-results", json={"doc_id": spec_ts["doc_id"], "results": MANUAL_PASS})

    assert service.scenario_report(spec_ts["doc_id"], [], None)["overall_comment_by"] is None


def test_overall_comment_before_any_record_is_refused(client, spec_ts):
    response = client.post("/api/v1/documents/test-results", json={
        "doc_id": spec_ts["doc_id"], "overall_comment": "early note"})

    assert response.status_code == 409
    assert response.json()["error"] == "overall_comment_no_run"


def test_a_blank_overall_comment_without_results_is_refused(client, spec_ts):
    response = client.post("/api/v1/documents/test-results", json={"doc_id": spec_ts["doc_id"], "overall_comment": " "})

    assert response.status_code == 422
    assert response.json()["error"] == "spec_results_required"


def test_overall_comment_of_a_document_that_is_not_a_scenario_is_refused(client, flow, admin_user):
    note = seed.documents.create_document(flow, admin_user, type_code="N")

    response = client.post("/api/v1/documents/test-results", json={"doc_id": note["doc_id"], "overall_comment": "x"})

    assert response.status_code == 422
    assert response.json()["error"] == "no_test_cases"


def test_results_for_an_unknown_document_are_not_found(client):
    response = client.post("/api/v1/documents/test-results", json={
        "doc_id": "flowgate.none.0001.0001-TS", "results": MANUAL_PASS})

    assert response.status_code == 404


def test_results_without_a_document_id_are_a_validation_error(client):
    assert client.post("/api/v1/documents/test-results", json={"results": MANUAL_PASS}).status_code == 422


def test_results_from_a_user_without_the_run_permission_are_refused(outsider_client, spec_ts):
    response = outsider_client.post("/api/v1/documents/test-results", json={
        "doc_id": spec_ts["doc_id"], "results": MANUAL_PASS})

    assert response.status_code == 403


def test_results_from_a_token_without_the_test_run_scope_are_refused(api_client, worker_token, spec_ts):
    response = api_client(token=worker_token(spec_ts, "edit")).post("/api/v1/documents/test-results", json={
        "doc_id": spec_ts["doc_id"], "results": MANUAL_PASS})

    assert response.status_code == 403
    assert response.json()["error"] == "test_run_scope_forbidden"


def test_results_for_an_executable_scenario_are_refused(client, legacy_ts):
    response = client.post("/api/v1/documents/test-results", json={
        "doc_id": legacy_ts["doc_id"], "results": MANUAL_PASS})

    assert response.status_code == 422
    assert response.json()["error"] == "legacy_ts_requires_execution"


def test_results_for_a_scenario_with_an_unknown_contract_are_refused(client, flow, admin_user, storage_root):
    odd = delivery_verify.create_ts(flow, admin_user, "---\ntest_contract_version: 9\n---\n\n# Odd\n")

    response = client.post("/api/v1/documents/test-results", json={"doc_id": odd["doc_id"], "results": MANUAL_PASS})

    assert response.status_code == 422
    assert response.json()["error"] == "unsupported_contract"


def test_results_for_a_specification_with_errors_are_refused(client, flow, admin_user, storage_root):
    broken = delivery_verify.create_ts(flow, admin_user, delivery_verify.SPEC_BODY.replace("- expected: the screen opens\n", ""))

    response = client.post("/api/v1/documents/test-results", json={"doc_id": broken["doc_id"], "results": MANUAL_PASS})

    assert response.status_code == 422
    body = response.json()
    assert body["error"] == "invalid_spec" and body["errors"][0]["code"] == "missing_field"


@pytest.mark.parametrize("results", [
    [{"case_id": "TC-001", "status": "MAYBE"}],
    [{"case_id": "TC-001", "result": "skip"}],
    ["TC-001"],
])
def test_results_that_do_not_validate_are_refused(client, spec_ts, results):
    response = client.post("/api/v1/documents/test-results", json={"doc_id": spec_ts["doc_id"], "results": results})

    assert response.status_code == 422
    assert response.json()["error"] == "invalid_results"
