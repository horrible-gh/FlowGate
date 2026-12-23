"""Who may call ``POST /remote/{operation}``: authentication (401) and scopes (403)."""
import pytest

from flowgate.account.identity.tokens import service as token_service
from testkit.seed.ai_source import OPERATION_BODIES, READ_BODY

URL = "/api/v1/remote"
PAST = "2000-01-01T00:00:00+00:00"


def test_grant_with_read_scope_reads_a_file(api_client, source):
    worker_client = api_client(token=source.grant(["read"]))

    response = worker_client.post(f"{URL}/read", json=READ_BODY)

    body = response.json()
    assert response.status_code == 200
    assert body["ok"] is True and body["op"] == "read" and body["path"] == "app/main.py"
    assert body["content"] == source.get("app/main.py").decode("utf-8")
    assert body["size"] == len(source.get("app/main.py")) and body["truncated"] is False
    assert "continuation" not in body


@pytest.mark.parametrize("token", [None, "not-a-token"])
def test_request_without_a_valid_token_is_401_and_not_logged(api_client, source, op_log, token):
    caller_client = api_client(token=token)

    response = caller_client.post(f"{URL}/read", json=READ_BODY)

    assert response.status_code == 401 and response.json().get("detail")
    assert op_log() == []


@pytest.mark.parametrize("trouble", [{"status": "revoked"}, {"expires_at": PAST}], ids=["revoked", "expired"])
def test_revoked_or_expired_grant_is_401(remote, source, trouble):
    status, body = remote(source.grant(["read"], **trouble), "read", READ_BODY)

    assert status == 401 and body["error"]["code"] == "unauthorized"


def test_consumed_worker_token_stops_working(remote, source):
    issued = source.plain_token()
    assert remote(issued["raw_token"], "read", READ_BODY)[0] == 200

    token_service.consume(issued["token_id"], source.project_id)
    status, body = remote(issued["raw_token"], "read", READ_BODY)

    assert status == 401 and body.get("detail")


def test_revoked_worker_token_stops_working(remote, source):
    issued = source.plain_token()
    assert remote(issued["raw_token"], "stat", READ_BODY)[0] == 200

    token_service.revoke(issued["token_id"])
    status, body = remote(issued["raw_token"], "stat", READ_BODY)

    assert status == 401 and body.get("detail")


def test_unknown_operation_is_422_and_not_logged(remote, source, op_log):
    status, body = remote(source.grant(["read", "write"]), "destroy", READ_BODY)

    assert status == 422 and body["error"]["code"] == "invalid_request" and body["op"] == "destroy"
    assert op_log() == []


def test_unreadable_json_body_is_a_422_after_authentication(api_client, source):
    worker_client = api_client(token=source.grant(["read"]))
    anonymous_client = api_client()
    headers = {"Content-Type": "application/json"}

    refused = worker_client.post(f"{URL}/read", content=b"{not json", headers=headers)
    unauthenticated = anonymous_client.post(f"{URL}/read", content=b"{not json", headers=headers)

    assert refused.status_code == 422 and refused.json()["error"]["code"] == "invalid_request"
    assert unauthenticated.status_code == 401


def test_missing_scope_is_403_and_logged_as_denied(api_client, source, op_log):
    worker_client = api_client(token=source.grant(["write"]))

    response = worker_client.post(f"{URL}/read", json=READ_BODY)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"
    assert op_log() == [{"op": "read", "result": "denied", "error_code": "forbidden",
                         "target_path": "app/main.py", "target_pattern": None, "bytes_processed": None}]


@pytest.mark.parametrize("scopes, operation, expected", [
    (["read"], "read", 200), (["read"], "stat", 200), (["read"], "grep", 403), (["read"], "glob", 403),
    (["grep"], "glob", 200), (["grep"], "grep", 200), (["grep"], "read", 403), (["grep"], "stat", 403),
    (["write"], "write", 200), (["write"], "patch", 200), (["write"], "move", 200), (["write"], "remove", 403),
    (["write"], "read", 403), (["remove"], "remove", 200), (["remove"], "write", 403),
    (["read", "grep"], "write", 403), (["read", "grep"], "patch", 403), (["read", "grep"], "move", 403),
    (["read", "grep"], "remove", 403),
])
def test_each_operation_needs_its_own_scope(remote, source, scopes, operation, expected):
    status, body = remote(source.grant(scopes), operation, OPERATION_BODIES[operation])

    assert status == expected
    assert body["ok"] is (expected == 200)
    if expected == 403:
        assert body["error"]["code"] == "forbidden"


@pytest.mark.parametrize("operation", ["show", "diff", "log", "merge_preview"])
def test_git_inspection_needs_the_read_scope(remote, source, operation):
    status, body = remote(source.grant(["grep", "write", "remove"]), operation, {})

    assert status == 403 and body["error"]["code"] == "forbidden"


def test_scope_is_judged_before_the_path(remote, source):
    status, _ = remote(source.grant(["write"]), "read", {"path": "../escape"})

    assert status == 403
