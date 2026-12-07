"""GET /projects/{id}/ai-connection-tests (history), /current and /{test_id}: what a test reports."""
import pytest

from testkit.seed import ai_providers as provider_seed

PROJECT = "/api/v1/projects/{}/ai-connection-tests"
PUBLIC_FIELDS = {"test_id", "project_id", "provider_id", "provider_name", "lifecycle", "result", "reason_code",
                 "diagnostic_summary", "is_stale", "created_at", "started_at", "finished_at"}


def done(project, provider, **fields):
    return provider_seed.connection_test_row(project, provider, lifecycle="completed", verdict="suitable", **fields)


def test_detail_reports_the_public_fields_of_a_test(client, base, project, provider):
    row = done(project, provider)

    response = client.get(f"/api/v1/projects/{project['project_id']}/ai-connection-tests/{row['evaluation_id']}")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == PUBLIC_FIELDS
    assert (body["test_id"], body["provider_name"]) == (row["evaluation_id"], "Probe CLI")
    assert (body["lifecycle"], body["result"], body["reason_code"], body["is_stale"]) == (
        "completed", "responded", None, False)
    assert body["created_at"] and body["started_at"] and body["finished_at"]


def test_detail_of_a_failed_test_names_its_reason(client, base, project, provider):
    row = provider_seed.connection_test_row(project, provider, lifecycle="failed", reason_code="auth_failed")

    body = client.get(f"{base}/{row['evaluation_id']}").json()

    assert (body["lifecycle"], body["result"], body["reason_code"]) == ("failed", None, "auth_failed")


def test_detail_of_an_unknown_test_is_not_found(client, base, provider):
    response = client.get(f"{base}/aiev_nosuchtest")

    assert response.status_code == 404
    assert response.json() == {"error": {"code": "connection_test_not_found",
                                         "message": "Connection test not found."}}


def test_detail_of_a_test_of_another_project_is_not_found(client, other_project, project, provider):
    row = done(project, provider)

    response = client.get(f"{PROJECT.format(other_project['project_id'])}/{row['evaluation_id']}")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "connection_test_not_found"


def test_detail_in_an_unknown_project_is_not_found(client):
    response = client.get(f"{PROJECT.format('noproject')}/aiev_x")

    assert response.status_code == 404 and response.json() == {"detail": "Resource not found"}


def test_detail_is_open_to_a_viewer_and_closed_to_others(api_client, base, project, provider, viewer, outsider):
    row = done(project, provider)
    path = f"{base}/{row['evaluation_id']}"

    allowed = api_client(viewer).get(path)
    refused = api_client(outsider).get(path)
    anonymous = api_client().get(path)

    assert allowed.status_code == 200 and allowed.json()["test_id"] == row["evaluation_id"]
    assert refused.status_code == 403 and refused.json() == {"detail": "Forbidden"}
    assert anonymous.status_code == 401


def test_current_without_any_test_is_empty(client, project, provider):
    response = client.get(f"/api/v1/projects/{project['project_id']}/ai-connection-tests/current",
                          params={"provider_id": provider["id"]})

    assert response.status_code == 200
    assert response.json() == {"provider_id": provider["id"], "current": None, "latest_history": None}


def test_current_reports_the_latest_test_of_the_present_settings(client, base, project, provider):
    older = done(project, provider)
    newer = provider_seed.connection_test_row(project, provider, lifecycle="failed", reason_code="timeout")

    body = client.get(f"{base}/current", params={"provider_id": provider["id"]}).json()

    assert body["provider_id"] == provider["id"]
    assert body["current"]["test_id"] == newer["evaluation_id"] and body["current"]["lifecycle"] == "failed"
    assert body["latest_history"]["test_id"] == newer["evaluation_id"]
    assert older["evaluation_id"] not in (body["current"]["test_id"], body["latest_history"]["test_id"])


def test_current_prefers_a_running_test_over_an_older_finished_one(client, base, project, provider):
    done(project, provider)
    active = provider_seed.connection_test_row(project, provider, lifecycle="running")

    body = client.get(f"{base}/current", params={"provider_id": provider["id"]}).json()

    assert body["current"]["test_id"] == active["evaluation_id"] and body["current"]["lifecycle"] == "running"
    assert body["current"]["started_at"] and body["current"]["finished_at"] is None


def test_current_after_a_settings_change_keeps_only_the_stale_history(client, base, project, provider):
    row = done(project, provider)
    provider_seed.update_provider(provider["id"], cli_command="testkit-ai --other")

    body = client.get(f"{base}/current", params={"provider_id": provider["id"]}).json()

    assert body["current"] is None
    assert body["latest_history"]["test_id"] == row["evaluation_id"] and body["latest_history"]["is_stale"] is True


def test_current_of_an_unknown_provider_is_empty(client, base, provider):
    body = client.get(f"{base}/current", params={"provider_id": "aip_nosuch"}).json()

    assert body == {"provider_id": "aip_nosuch", "current": None, "latest_history": None}


def test_current_without_a_provider_id_is_refused(client, base):
    response = client.get(f"{base}/current")

    assert response.status_code == 422 and response.json()["detail"][0]["loc"] == ["query", "provider_id"]


def test_current_in_an_unknown_project_is_not_found(client, provider):
    response = client.get(f"{PROJECT.format('noproject')}/current", params={"provider_id": provider["id"]})

    assert response.status_code == 404 and response.json() == {"detail": "Resource not found"}


def test_current_is_open_to_a_viewer_and_closed_to_others(api_client, base, provider, viewer, outsider):
    query = {"provider_id": provider["id"]}

    allowed = api_client(viewer).get(f"{base}/current", params=query)
    refused = api_client(outsider).get(f"{base}/current", params=query)
    anonymous = api_client().get(f"{base}/current", params=query)

    assert allowed.status_code == 200 and refused.status_code == 403 and anonymous.status_code == 401


def test_history_lists_newest_first_and_pages_by_cursor(client, base, project, provider):
    rows = [done(project, provider) for _ in range(3)]

    first = client.get(f"/api/v1/projects/{project['project_id']}/ai-connection-tests", params={"limit": 2})

    assert first.status_code == 200
    page = first.json()
    assert [item["test_id"] for item in page["items"]] == [rows[2]["evaluation_id"], rows[1]["evaluation_id"]]
    assert page["next_cursor"] == str(rows[1]["project_run_seq"])
    rest = client.get(base, params={"limit": 2, "cursor": page["next_cursor"]}).json()
    assert [item["test_id"] for item in rest["items"]] == [rows[0]["evaluation_id"]]
    assert rest["next_cursor"] is None


def test_history_can_be_limited_to_one_provider(client, base, project, provider, second_provider):
    mine = done(project, provider)
    done(project, second_provider)

    body = client.get(base, params={"provider_id": provider["id"]}).json()

    assert [item["test_id"] for item in body["items"]] == [mine["evaluation_id"]]
    assert all(set(item) == PUBLIC_FIELDS for item in body["items"])


def test_history_of_a_project_without_tests_is_empty(client, base):
    response = client.get(base)

    assert response.status_code == 200 and response.json() == {"items": [], "next_cursor": None}


@pytest.mark.parametrize("limit", [0, 101, -1, "many"])
def test_history_with_a_limit_out_of_range_is_refused_by_validation(client, base, limit):
    response = client.get(base, params={"limit": limit})

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "limit"]


@pytest.mark.parametrize("cursor", ["abc", "0", "-3", "1.5"])
def test_history_with_a_bad_cursor_is_refused_with_invalid_request(client, base, cursor):
    response = client.get(base, params={"cursor": cursor})

    assert response.status_code == 422
    assert response.json() == {"error": {"code": "invalid_request", "message": "Invalid request."}}


def test_history_in_an_unknown_project_is_not_found(client):
    response = client.get(PROJECT.format("noproject"))

    assert response.status_code == 404 and response.json() == {"detail": "Resource not found"}


def test_history_is_open_to_a_viewer_and_closed_to_others(api_client, base, viewer, outsider):
    allowed = api_client(viewer).get(base)
    refused = api_client(outsider).get(base)
    anonymous = api_client().get(base)

    assert allowed.status_code == 200 and refused.status_code == 403 and anonymous.status_code == 401
