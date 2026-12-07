"""What the assembled app puts around every route: validation answers, NUL refusal, request id and CORS.

Routes other than the boot package's own are asked through a constant path, so these tests describe
the app's shared behaviour and leave the contract of those routes to their own packages.
"""
import pytest

from config import settings
from testkit import seed
from testkit.seed import boot as boot_seed

REPORT = "/api/v1/client-reports/tree-read-failed"
AGENT_ENROLLMENT = "/api/v1/agent/enrollments"
SYSTEM_AGENTS = "/api/v1/system/agents"
ME = "/auth/me"


# ââ 422 answers âââââââââââââââââââââââââââââââââââââââââââââââââââââ

def test_validation_error_lists_every_field_problem(client, report_queue):
    response = client.post("/api/v1/client-reports/tree-read-failed", json={"id": "tree-12345678", "extra": 1})

    assert response.status_code == 422
    problems = {tuple(error["loc"]): error["type"] for error in response.json()["detail"]}
    assert problems[("body", "extra")] == "extra_forbidden"
    assert problems[("body", "screen")] == "missing"


def test_agent_route_validation_answers_the_agent_envelope(api_client):
    response = api_client().post(AGENT_ENROLLMENT, json={"enrollment_token": "enr_x"})

    assert response.status_code == 422
    body = response.json()
    assert body["ok"] is False
    assert body["error"]["code"] == "validation_failed"
    assert body["error"]["message"] == "Invalid Agent field"
    assert body["error"]["details"]["reason"] == "missing"


def test_agent_envelope_never_repeats_the_submitted_secret(api_client):
    response = api_client().post(AGENT_ENROLLMENT, json={"enrollment_token": "enr_very-secret-value", "extra": 1})

    assert response.status_code == 422
    assert "enr_very-secret-value" not in response.text


def test_system_agent_route_validation_answers_the_agent_envelope(client):
    response = client.post(SYSTEM_AGENTS, json={"max_concurrent_jobs": 4})

    assert response.status_code == 422
    assert response.json()["error"]["details"] == {"field": "name", "reason": "missing"}


def test_other_routes_keep_the_detail_list(api_client, admin_user):
    response = api_client(admin_user).post("/api/v1/client-reports/tree-read-failed", json={})

    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)
    assert "ok" not in response.json()


# ââ NUL characters âââââââââââââââââââââââââââââââââââââââââââââââââ

def test_nul_in_a_json_body_is_refused_before_the_route_runs(client, report_queue, report_body):
    response = client.post("/api/v1/client-reports/tree-read-failed",
                           json=report_body(request_id="request\x00id"))

    assert response.status_code == 422
    assert "NUL" in response.json()["detail"]
    assert boot_seed.browser_report_rows() == []


def test_nul_in_a_json_key_is_refused(client, report_queue, report_body):
    body = report_body()
    body["bad\x00key"] = 1

    response = client.post("/api/v1/client-reports/tree-read-failed", json=body)

    assert response.status_code == 422
    assert "NUL" in response.json()["detail"]


def test_nul_in_the_path_is_refused(client):
    response = client.get(ME + "/a%00b")

    assert response.status_code == 422


def test_nul_in_the_query_is_refused(client):
    response = client.get(ME + "?x=a%00b")

    assert response.status_code == 422


def test_text_that_only_spells_a_nul_escape_is_accepted(client, report_queue, report_body):
    response = client.post("/api/v1/client-reports/tree-read-failed",
                           json=report_body(request_id=r"literal \u0000"))

    assert response.status_code == 200


# ââ request id ââââââââââââââââââââââââââââââââââââââââââââââââââââââ

def test_every_response_carries_a_request_id(api_client):
    response = api_client().get(ME)

    assert response.status_code in (401, 403)
    assert response.headers["x-request-id"]


def test_request_id_of_the_caller_is_returned(api_client):
    response = api_client().get(ME, headers={"X-Request-ID": "req-from-caller-1"})

    assert response.headers["x-request-id"] == "req-from-caller-1"


# ââ CORS ââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

def allowed_origin() -> str:
    origins = [origin.strip() for origin in settings.ALLOWED_ORIGIN.split(",") if origin.strip()]
    if not origins or origins == ["*"]:
        pytest.skip("this run allows no single named origin")
    return origins[0]


def preflight(api_client, origin: str):
    return api_client().request("OPTIONS", ME, headers={"Origin": origin, "Access-Control-Request-Method": "GET"})


def test_preflight_from_the_allowed_origin_is_answered(api_client):
    origin = allowed_origin()

    response = preflight(api_client, origin)

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert response.headers["access-control-allow-credentials"] == "true"


def test_preflight_from_another_origin_gets_no_allow_header(api_client):
    allowed_origin()

    response = preflight(api_client, "https://evil.example")

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_response_exposes_the_download_name_and_request_id_headers(api_client):
    origin = allowed_origin()

    response = api_client().get(ME, headers={"Origin": origin})

    exposed = response.headers["access-control-expose-headers"].lower()
    assert "content-disposition" in exposed and "x-request-id" in exposed


def test_signed_in_request_from_the_allowed_origin_is_answered_with_the_origin(api_client):
    origin = allowed_origin()
    user = seed.users.create_user()

    response = api_client(user).get(ME, headers={"Origin": origin})

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
