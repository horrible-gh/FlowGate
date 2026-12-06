"""POST /api/v1/client-reports/tree-read-failed: a signed-in browser reports a failed tree read."""
import json

import pytest

from testkit.seed import boot as boot_seed

REPORT = "/api/v1/client-reports/tree-read-failed"


def test_report_is_stored_with_the_user_and_acknowledged(client, admin_user, report_queue, report_body):
    response = client.post(REPORT, json=report_body())

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    row, = boot_seed.browser_report_rows()
    assert row["request_id"] == "request-123"
    assert json.loads(row["extra_json"])["user_id"] == admin_user["user_id"]


def test_same_report_twice_is_one_row(client, report_queue, report_body):
    first = client.post(REPORT, json=report_body())
    again = client.post(REPORT, json=report_body())

    assert first.status_code == again.status_code == 200
    assert len(boot_seed.browser_report_rows()) == 1


def test_report_of_another_failure_is_a_row_of_its_own(client, report_queue, report_body):
    first = client.post(REPORT, json=report_body())
    other = client.post(REPORT, json=report_body(id="tree-87654321"))

    assert first.status_code == other.status_code == 200
    assert len(boot_seed.browser_report_rows()) == 2


def test_no_response_status_is_accepted(client, report_queue, report_body):
    response = client.post(REPORT, json=report_body(status="no_response"))

    assert response.status_code == 200
    assert json.loads(boot_seed.browser_report_rows()[0]["extra_json"])["status"] == "no_response"


def test_report_about_an_unknown_project_is_404(client, report_queue, report_body):
    response = client.post(REPORT, json=report_body(project_id="no-such-project"))

    assert response.status_code == 404
    assert boot_seed.browser_report_rows() == []


def test_anonymous_report_is_refused(api_client, report_queue, report_body):
    response = api_client().post(REPORT, json=report_body())

    assert response.status_code in (401, 403)
    assert boot_seed.browser_report_rows() == []


@pytest.mark.parametrize("fields", [
    {"id": "bad"},                              # shorter than 8 characters
    {"id": "has space 12345"},                  # outside the allowed characters
    {"screen": "url"},
    {"status": "504"},                          # a string is not a status
    {"elapsed_ms": -1},
    {"elapsed_ms": 86400001},
    {"request_id": "x" * 65},
    {"project_id": ""},
    {"occurred_at": "not a date"},
    {"url": "https://example.test/secret"},     # the report takes no URL
    {"id": None},                               # missing field
])
def test_invalid_report_is_422_and_stores_nothing(client, report_queue, fields, report_body):
    response = client.post(REPORT, json=report_body(**fields))

    assert response.status_code == 422
    assert boot_seed.browser_report_rows() == []


@pytest.mark.parametrize("status", [200, 399, 600])
def test_status_outside_400_to_599_is_422(client, report_queue, status, report_body):
    response = client.post(REPORT, json=report_body(status=status))

    assert response.status_code == 422
    assert "400..599" in response.json()["detail"]
    assert boot_seed.browser_report_rows() == []


def test_entry_the_queue_refuses_is_503(client, report_queue, report_body):
    report_queue.refuse()

    response = client.post(REPORT, json=report_body())

    assert response.status_code == 503
    assert response.json()["detail"] == "report queue unavailable"


def test_entry_still_being_written_is_503(client, report_queue, report_body):
    report_queue.stall()

    response = client.post(REPORT, json=report_body())

    assert response.status_code == 503
    assert response.json()["detail"] == "report persistence pending"


def test_entry_that_never_reached_the_table_is_never_acknowledged(client, report_queue, report_body):
    report_queue.lose()

    response = client.post(REPORT, json=report_body())

    assert response.status_code == 503
    assert response.json()["detail"] == "report persistence unavailable"
    assert boot_seed.browser_report_rows() == []


def test_each_user_has_reports_of_their_own(api_client, admin_user, viewer, report_queue, report_body):
    first = api_client(admin_user).post(REPORT, json=report_body())
    second = api_client(viewer).post(REPORT, json=report_body())

    assert first.status_code == second.status_code == 200
    assert len(boot_seed.browser_report_rows()) == 2


@pytest.mark.parametrize("secret_text", ["token=supersecretvalue", "Bearer supersecretvalue"])
def test_credential_like_text_in_the_request_id_is_never_stored(client, report_queue, report_body, secret_text):
    response = client.post(REPORT, json=report_body(request_id=secret_text))

    assert response.status_code == 200
    row, = boot_seed.browser_report_rows()
    assert "supersecretvalue" not in row["request_id"]
    assert "supersecretvalue" not in row["extra_json"]
