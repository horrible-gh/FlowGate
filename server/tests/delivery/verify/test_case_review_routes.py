"""The review AI's result of the cases of a scenario: GET and POST /documents/{ts_id}/test-spec/case-reviews."""
import pytest

from testkit import seed
from testkit.seed import delivery_verify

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


@pytest.mark.parametrize("item", [
    {"case_id": "TC-001", "result": "fail"},
    {"case_id": "TC-001", "result": "fail", "note": "wrong title"},
])
def test_a_fail_keeps_no_note(client, recorded, item):
    path = f"/api/v1/documents/{recorded['doc_id']}/test-spec/case-reviews"

    response = client.post(path, json={"results": [item]})

    assert response.status_code == 200, response.json()
    case = client.get(path).json()["cases"][0]
    assert case["review_result"] == "fail" and case["review_note"] == ""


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


def _review(api_client, doc, owner):
    """The review AI of ``doc``: a ``review`` card token bound to it."""
    return api_client(token=seed.tokens.issue_worker_token(doc, owner, action_scope="review")["raw_token"])


@pytest.mark.parametrize("item", [
    {"case_id": "TC-001", "result": "fail"},
    {"case_id": "TC-001", "result": "fail", "note": "???? ??? ????"},
    {"case_id": "TC-001", "result": "fail", "note": {"why": ["not", "text"]}},
])
def test_the_review_ai_fails_a_case_and_leaves_its_reason_as_a_remark(api_client, admin_user, client, recorded, item):
    """A result keeps no note: one still sent (broken text, or not text at all) is dropped unread, never refused. The
    reason of the fail is a remark the same review token writes on the case (a remark of the test run)."""
    review = _review(api_client, recorded, admin_user)
    path = f"/api/v1/documents/{recorded['doc_id']}/test-spec"

    judged = review.post(f"{path}/case-reviews", json={"results": [item]})
    remark = review.post(f"{path}/cases/TC-001/remarks", json={"text": "the screen stays blank"})
    listed = review.get(f"{path}/remarks")

    assert judged.status_code == 200, judged.json()
    case = client.get(f"{path}/case-reviews").json()["cases"][0]
    assert case["review_result"] == "fail" and case["review_note"] == ""
    assert remark.status_code == 201, remark.json()
    assert remark.json()["remark"]["author"]["kind"] == "ai" and remark.json()["remark"]["phase"] == "test_run"
    assert listed.status_code == 200, listed.json()
    assert [(row["case_id"], row["text"], row["state"]) for row in listed.json()["remarks"]] == [
        ("TC-001", "the screen stays blank", "open")]


def test_the_rest_of_a_review_ais_result_is_still_encoding_checked(api_client, admin_user, recorded, error_of):
    response = _review(api_client, recorded, admin_user).post(
        f"/api/v1/documents/{recorded['doc_id']}/test-spec/case-reviews",
        json={"results": [{"case_id": "???? ??? ????", "result": "fail"}]})

    assert response.status_code == 422, response.json()
    assert error_of(response) == "encoding_corrupted"


def test_a_review_token_writes_remarks_on_its_own_scenario_only(api_client, admin_user, client, flow, recorded):
    other = delivery_verify.create_ts(flow, admin_user, delivery_verify.SPEC_BODY, title="Other")
    stranger = _review(api_client, other, admin_user)
    path = f"/api/v1/documents/{recorded['doc_id']}/test-spec"
    remark = client.post(f"{path}/cases/TC-001/remarks", json={"text": "the title is unclear"}).json()["remark"]

    responses = [stranger.post(f"{path}/cases/TC-001/remarks", json={"text": "a"}), stranger.get(f"{path}/remarks"),
                 # resolving stays with the execution / rework AI and people: the review AI only writes and reads
                 _review(api_client, recorded, admin_user).patch(f"{path}/remarks/{remark['remark_id']}",
                                                                  json={"state": "resolved"})]

    assert [(response.status_code, response.json()["error"]) for response in responses] == [
        (403, "remark_scope_forbidden")] * 3
    assert [row["remark_id"] for row in client.get(f"{path}/remarks").json()["remarks"]] == [remark["remark_id"]]
