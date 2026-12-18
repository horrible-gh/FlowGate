"""The review AI's result of the cases of a scenario: GET and POST /documents/{ts_id}/test-spec/case-reviews."""
import pytest

MANUAL_PASS = [{"case_id": "TC-001", "status": "PASS"}]


@pytest.fixture
def recorded(client, spec_ts):
    """``spec_ts`` with TC-001 carried out (a result record exists)."""
    response = client.post("/api/v1/documents/test-results", json={
        "doc_id": spec_ts["doc_id"], "results": MANUAL_PASS})
    assert response.status_code == 201, response.json()
    return spec_ts


def test_routes_refuse_an_anonymous_caller(anonymous_client):
    assert anonymous_client.get("/api/v1/documents/ts/test-spec/case-reviews").status_code == 401
    assert anonymous_client.post("/api/v1/documents/ts/test-spec/case-reviews", json={"results": []}).status_code == 401


def test_a_case_that_was_never_run_is_listed_without_a_run(client, spec_ts):
    response = client.get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/case-reviews")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["doc_id"] == spec_ts["doc_id"] and body["run_id"] is None
    assert [case["case_id"] for case in body["cases"]] == ["TC-001"]
    assert body["cases"][0]["review_result"] in (None, "", "not_run")


def test_a_carried_out_case_is_listed_with_its_run(client, recorded):
    response = client.get(f"/api/v1/documents/{recorded['doc_id']}/test-spec/case-reviews")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["run_id"] and body["cases"][0]["execution"] == "done"


def test_cases_of_an_unknown_document_are_not_found(client):
    response = client.get("/api/v1/documents/no-such-doc/test-spec/case-reviews")

    assert response.status_code == 404


def test_cases_are_refused_to_a_user_without_the_read_permission(outsider_client, spec_ts):
    response = outsider_client.get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/case-reviews")

    assert response.status_code in (403, 404)


def test_a_pass_is_kept_on_the_case_with_its_reviewer(client, recorded):
    path = f"/api/v1/documents/{recorded['doc_id']}/test-spec/case-reviews"

    response = client.post(path, json={"results": [{"case_id": "TC-001", "result": "pass"}]})

    assert response.status_code == 200, response.json()
    assert response.json()["ok"] is True
    case = client.get(path).json()["cases"][0]
    assert case["review_result"] == "pass" and case["reviewed_by"] and case["reviewed_at"]


def test_a_fail_keeps_its_finding(client, recorded):
    path = f"/api/v1/documents/{recorded['doc_id']}/test-spec/case-reviews"

    response = client.post(path, json={"results": [{"case_id": "TC-001", "result": "fail", "note": "wrong title"}]})

    assert response.status_code == 200, response.json()
    case = client.get(path).json()["cases"][0]
    assert case["review_result"] == "fail" and case["review_note"] == "wrong title"


@pytest.mark.parametrize("results, error", [
    (None, "case_review_results_required"),
    ([], "case_review_results_required"),
])
def test_results_are_required(client, recorded, results, error):
    response = client.post(f"/api/v1/documents/{recorded['doc_id']}/test-spec/case-reviews", json={"results": results})

    assert response.status_code == 422
    assert response.json()["error"] == error


@pytest.mark.parametrize("item, code", [
    ({"case_id": "TC-777", "result": "pass"}, "unknown_case_id"),
    ({"case_id": "TC-001", "result": "maybe"}, "invalid_review_result"),
    ({"case_id": "TC-001", "result": "fail"}, "review_note_required"),
])
def test_a_result_that_does_not_validate_is_refused(client, recorded, item, code):
    response = client.post(f"/api/v1/documents/{recorded['doc_id']}/test-spec/case-reviews", json={"results": [item]})

    assert response.status_code == 422
    assert response.json()["error"] == "invalid_case_reviews"
    assert [error["code"] for error in response.json()["errors"]] == [code]


def test_a_case_given_twice_is_refused(client, recorded):
    item = {"case_id": "TC-001", "result": "pass"}

    response = client.post(f"/api/v1/documents/{recorded['doc_id']}/test-spec/case-reviews", json={"results": [item, item]})

    assert response.status_code == 422
    assert [error["code"] for error in response.json()["errors"]] == ["duplicate_case_id"]


def test_a_review_before_any_case_was_run_is_refused(client, spec_ts):
    response = client.post(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/case-reviews",
                           json={"results": [{"case_id": "TC-001", "result": "pass"}]})

    assert response.status_code == 409
    assert response.json()["error"] == "case_results_missing"


def test_a_review_of_an_unknown_document_is_not_found(client):
    response = client.post("/api/v1/documents/no-such-doc/test-spec/case-reviews", json={"results": []})

    assert response.status_code == 404


def test_a_review_from_a_user_without_the_update_permission_is_refused(outsider_client, recorded):
    response = outsider_client.post(f"/api/v1/documents/{recorded['doc_id']}/test-spec/case-reviews",
                                    json={"results": [{"case_id": "TC-001", "result": "pass"}]})

    assert response.status_code in (403, 404)
