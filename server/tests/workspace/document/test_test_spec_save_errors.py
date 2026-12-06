"""The structured TS save (test-spec): every validation error at once, and what a save keeps."""
import pytest

from testkit.seed import delivery_verify

BRIEF_TEXT = "Check the screen after a deploy."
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


def error_of(response):
    detail = response.json().get("detail")
    return detail.get("error") if isinstance(detail, dict) else detail


def test_every_invalid_case_is_reported_in_one_response(client, draft_ts):
    missing_procedure = {key: value for key, value in CASE.items() if key != "procedure"}
    missing_expected = {**{key: value for key, value in CASE.items() if key != "expected"}, "case_id": "TC-002"}

    response = client.put(f"/api/v1/documents/{draft_ts['doc_id']}/test-spec",
                          json={"cases": [missing_procedure, missing_expected]})

    assert response.status_code == 422 and error_of(response) == "invalid_spec"
    errors = response.json()["detail"]["errors"]
    assert len(errors) >= 2
    assert all("code" in error and "message" in error for error in errors)


def test_saving_cases_keeps_the_brief_text(client, draft_ts):
    second = {**CASE, "case_id": "TC-002", "title": "log check", "procedure": "read the log",
              "expected": "no errors"}

    response = client.put(f"/api/v1/documents/{draft_ts['doc_id']}/test-spec", json={"cases": [CASE, second]})

    assert response.status_code == 200, response.json()
    saved = client.get(f"/api/v1/documents/{draft_ts['doc_id']}/test-brief").json()["content"]
    assert BRIEF_TEXT in saved


def test_saving_an_empty_case_list_leaves_no_cases(client, draft_ts):
    response = client.put(f"/api/v1/documents/{draft_ts['doc_id']}/test-spec", json={"cases": []})

    assert response.status_code == 200, response.json()
    assert response.json()["cases"] == []
