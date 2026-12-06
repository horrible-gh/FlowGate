"""The TS editors on a document: the brief (introductory prose), the structured view and the case save."""
import pytest

from testkit.seed import delivery_verify

BRIEF_BODY = """---
test_contract_version: 2
---

# Specification scenario

Check the screen after a deploy.

## Test Specification

### TC-001: manual check
- procedure: open the screen
- expected: the screen opens
- check: manual
- checker: human
"""

CASE = {"case_id": "TC-001", "title": "manual check", "procedure": "open the screen",
        "expected": "the screen opens", "check": "manual", "checker": "human"}


@pytest.fixture
def draft_ts(flow, admin_user):
    """A draft specification TS (still editable) whose brief reads ``Check the screen after a deploy.``."""
    return delivery_verify.create_ts(flow, admin_user, BRIEF_BODY, approved=False)


@pytest.fixture
def outsider_client(api_client, outsider):
    return api_client(outsider)


def error_of(response):
    detail = response.json().get("detail")
    return detail.get("error") if isinstance(detail, dict) else detail


def test_brief_is_the_prose_between_the_title_and_the_first_section(client, draft_ts):
    response = client.get(f"/api/v1/documents/{draft_ts['doc_id']}/test-brief")

    assert response.status_code == 200
    assert response.json() == {"text": "Check the screen after a deploy.", "content": BRIEF_BODY}


def test_brief_of_a_document_that_is_not_a_ts_is_refused(client, document):
    response = client.get(f"/api/v1/documents/{document['doc_id']}/test-brief")

    assert response.status_code == 422 and error_of(response) == "not_ts"


def test_brief_of_an_unknown_document_is_not_found(client):
    assert client.get("/api/v1/documents/nope.none.0001.0001-TS/test-brief").status_code == 404


def test_brief_needs_read_access_to_the_project(outsider_client, draft_ts):
    response = outsider_client.get(f"/api/v1/documents/{draft_ts['doc_id']}/test-brief")

    assert response.status_code == 403


def test_saving_the_brief_keeps_the_cases(client, draft_ts):
    response = client.put(f"/api/v1/documents/{draft_ts['doc_id']}/test-brief",
                          json={"text": "Check the screen and the log.", "expected_content": BRIEF_BODY})

    assert response.status_code == 200, response.json()
    assert response.json()["text"] == "Check the screen and the log."
    saved = client.get(f"/api/v1/documents/{draft_ts['doc_id']}/test-brief").json()["content"]
    assert "Check the screen and the log." in saved and "### TC-001: manual check" in saved
    assert "after a deploy" not in saved


def test_saving_the_brief_over_a_changed_body_is_a_conflict(client, draft_ts):
    response = client.put(f"/api/v1/documents/{draft_ts['doc_id']}/test-brief",
                          json={"text": "New brief.", "expected_content": "an older body"})

    assert response.status_code == 409 and error_of(response) == "content_conflict"


def test_saving_the_brief_without_the_body_seen_is_an_input_error(client, draft_ts):
    response = client.put(f"/api/v1/documents/{draft_ts['doc_id']}/test-brief", json={"text": "New brief."})

    assert response.status_code == 422


def test_saving_a_brief_over_the_length_limit_is_an_input_error(client, draft_ts):
    response = client.put(f"/api/v1/documents/{draft_ts['doc_id']}/test-brief",
                          json={"text": "x" * 20001, "expected_content": BRIEF_BODY})

    assert response.status_code == 422
    assert client.get(f"/api/v1/documents/{draft_ts['doc_id']}/test-brief").json()["content"] == BRIEF_BODY


def test_saving_the_brief_needs_update_access_to_the_project(outsider_client, draft_ts):
    response = outsider_client.put(f"/api/v1/documents/{draft_ts['doc_id']}/test-brief",
                                   json={"text": "New brief.", "expected_content": BRIEF_BODY})

    assert response.status_code == 403


def test_saving_the_brief_of_an_unknown_document_is_not_found(client):
    response = client.put("/api/v1/documents/nope.none.0001.0001-TS/test-brief",
                          json={"text": "x", "expected_content": ""})

    assert response.status_code == 404


def test_test_document_describes_a_specification_ts(client, draft_ts):
    response = client.get(f"/api/v1/documents/{draft_ts['doc_id']}/test-document")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True and body["kind"] == "TS" and body["contract_version"] == 2


def test_test_document_offers_a_new_specification_only_for_an_empty_legacy_ts(client, flow, admin_user):
    empty = delivery_verify.create_ts(flow, admin_user, "# Empty\n", approved=False)
    legacy = delivery_verify.create_ts(flow, admin_user, delivery_verify.LEGACY_BODY, approved=False)

    assert client.get(f"/api/v1/documents/{empty['doc_id']}/test-document").json()["can_start_spec"] is True
    assert client.get(f"/api/v1/documents/{legacy['doc_id']}/test-document").json()["can_start_spec"] is False


def test_test_document_needs_read_access_to_the_project(outsider_client, draft_ts):
    assert outsider_client.get(f"/api/v1/documents/{draft_ts['doc_id']}/test-document").status_code == 403


def test_test_document_of_an_unknown_document_is_not_found(client):
    assert client.get("/api/v1/documents/nope.none.0001.0001-TS/test-document").status_code == 404


def test_saving_cases_renders_them_into_the_body(client, draft_ts):
    second = {**CASE, "case_id": "TC-002", "title": "log check", "procedure": "read the log",
              "expected": "no errors"}

    response = client.put(f"/api/v1/documents/{draft_ts['doc_id']}/test-spec", json={"cases": [CASE, second]})

    assert response.status_code == 200, response.json()
    assert [case["case_id"] for case in response.json()["cases"]] == ["TC-001", "TC-002"]
    saved = client.get(f"/api/v1/documents/{draft_ts['doc_id']}/test-brief").json()["content"]
    assert "### TC-002: log check" in saved and "test_contract_version: 2" in saved


def test_saving_an_invalid_case_writes_nothing(client, draft_ts):
    broken = {key: value for key, value in CASE.items() if key != "procedure"}

    response = client.put(f"/api/v1/documents/{draft_ts['doc_id']}/test-spec", json={"cases": [broken]})

    assert response.status_code == 422 and error_of(response) == "invalid_spec"
    assert response.json()["detail"]["errors"]
    assert client.get(f"/api/v1/documents/{draft_ts['doc_id']}/test-brief").json()["content"] == BRIEF_BODY


def test_saving_cases_with_a_malformed_payload_is_an_input_error(client, draft_ts):
    response = client.put(f"/api/v1/documents/{draft_ts['doc_id']}/test-spec", json={"cases": "TC-001"})

    assert response.status_code == 422


def test_saving_cases_into_a_document_that_is_not_a_ts_is_refused(client, document):
    response = client.put(f"/api/v1/documents/{document['doc_id']}/test-spec", json={"cases": [CASE]})

    assert response.status_code == 422 and error_of(response) == "not_ts"


def test_saving_cases_over_legacy_executable_cases_is_refused(client, flow, admin_user):
    legacy = delivery_verify.create_ts(flow, admin_user, delivery_verify.LEGACY_BODY, approved=False)

    response = client.put(f"/api/v1/documents/{legacy['doc_id']}/test-spec", json={"cases": [CASE]})

    assert response.status_code == 409 and error_of(response) == "legacy_executable_ts"


def test_saving_cases_needs_update_access_to_the_project(outsider_client, draft_ts):
    response = outsider_client.put(f"/api/v1/documents/{draft_ts['doc_id']}/test-spec", json={"cases": [CASE]})

    assert response.status_code == 403


def test_saving_cases_of_an_unknown_document_is_not_found(client):
    response = client.put("/api/v1/documents/nope.none.0001.0001-TS/test-spec", json={"cases": [CASE]})

    assert response.status_code == 404
