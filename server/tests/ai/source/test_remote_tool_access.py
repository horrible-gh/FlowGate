"""Who may call ``POST /remote/{operation}``: authentication (401), scopes (403), worker token kinds, history."""
import pytest

from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.source.repository import remote_tool_grants
from testkit.seed import ai_source

URL = "/api/v1/remote"
READ_BODY = {"path": "app/main.py"}
PAST = "2000-01-01T00:00:00+00:00"

OPERATION_BODIES = {
    "read": {"path": "app/main.py"},
    "stat": {"path": "app/main.py"},
    "grep": {"pattern": "TODO"},
    "glob": {"pattern": "**/*.py"},
    "write": {"path": "docs/new.md", "content": "x", "mode": "create"},
    "patch": {"path": "app/main.py", "old_string": "hi", "new_string": "yo"},
    "move": {"source_path": "docs/readme.md", "target_path": "docs/moved.md"},
    "remove": {"path": "docs/readme.md"},
}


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


@pytest.mark.parametrize("doc_type, action_scope, may_write", [
    ("TR", "edit", True), ("TR", "new", True),
    ("TSR", "edit", False), ("TS", "edit", False), ("TS", "new", False), ("TSR", "new", False),
    ("N", "edit", False), ("NR", "edit", False), ("CH", "edit", False), ("N", "new", False),
    ("TR", "review", False),
])
def test_worker_token_may_write_only_for_implementation_steps(remote, source, doc_type, action_scope, may_write):
    token = source.worker_token(doc_type, action_scope=action_scope)["raw_token"]

    written, body = remote(token, "write", {"path": "docs/by-worker.md", "content": "w", "mode": "create"})
    read, _ = remote(token, "read", READ_BODY)

    assert written == (200 if may_write else 403)
    assert (source.root / "docs/by-worker.md").exists() is may_write
    assert read == 200
    if not may_write:
        assert body["error"]["code"] == "forbidden"


@pytest.mark.parametrize("action_scope", ["new", "edit"])
@pytest.mark.parametrize("doc_type", ["TS", "TSR"])
@pytest.mark.parametrize("operation, expected", [
    ("read", 200), ("grep", 200), ("glob", 200), ("stat", 200),
    ("write", 403), ("patch", 403), ("move", 403), ("remove", 403),
])
def test_test_card_token_reads_but_never_changes_source(remote, source, doc_type, action_scope, operation, expected):
    token = source.worker_token(doc_type, action_scope=action_scope)["raw_token"]
    before = source.get("app/main.py")

    status, body = remote(token, operation, OPERATION_BODIES[operation])

    assert status == expected
    if expected == 403:
        assert body["error"]["code"] == "forbidden"
        assert source.get("app/main.py") == before and (source.root / "docs/readme.md").exists()
        assert not (source.root / "docs/new.md").exists() and not (source.root / "docs/moved.md").exists()
    else:
        assert body["ok"] is True


def test_worker_token_gets_its_grant_on_the_first_call(remote, source):
    issued = source.worker_token("TR")
    grant_id = f"worker_{issued['token_id']}"
    assert remote_tool_grants.get_by_id(grant_id) is None

    status, _ = remote(issued["raw_token"], "stat", READ_BODY)

    assert status == 200
    assert remote_tool_grants.get_scopes(grant_id) == {"read", "write", "grep", "remove"}


def test_stale_worker_grant_is_reconciled_to_the_token_kind(remote, source):
    issued = source.plain_token()
    grant_id = f"worker_{issued['token_id']}"
    ai_source.store_grant(source.project_id, issued, ["read", "write", "grep", "remove"], grant_id=grant_id)

    status, body = remote(issued["raw_token"], "write", {"path": "docs/stale.md", "content": "no"})

    assert status == 403 and body["error"]["code"] == "forbidden"
    assert not (source.root / "docs/stale.md").exists()
    assert remote_tool_grants.get_scopes(grant_id) == {"read", "grep"}


@pytest.mark.parametrize("operation, expected", [
    ("read", 200), ("grep", 200), ("glob", 200), ("stat", 200),
    ("write", 403), ("patch", 403), ("remove", 403), ("move", 403),
])
def test_chat_token_reads_but_never_changes_source(remote, source, operation, expected):
    token = source.chat_token()["raw_token"]
    before = source.get("app/main.py")

    status, body = remote(token, operation, OPERATION_BODIES[operation])

    assert status == expected
    if expected == 403:
        assert body["error"]["code"] == "forbidden"
        assert source.get("app/main.py") == before and (source.root / "docs/readme.md").exists()
        assert not (source.root / "docs/new.md").exists() and not (source.root / "docs/moved.md").exists()
    else:
        assert body["ok"] is True


def test_history_records_success_and_not_found(remote, source, op_log):
    token = source.grant(["read", "grep"])

    assert remote(token, "read", READ_BODY)[0] == 200
    assert remote(token, "read", {"path": "app/missing.py"})[0] == 404
    assert remote(token, "glob", {"pattern": "**/*.md"})[0] == 200

    size = len(source.get("app/main.py"))
    assert op_log() == [
        {"op": "read", "result": "success", "error_code": None, "target_path": "app/main.py",
         "target_pattern": None, "bytes_processed": size},
        {"op": "read", "result": "not_found", "error_code": "not_found", "target_path": "app/missing.py",
         "target_pattern": None, "bytes_processed": None},
        {"op": "glob", "result": "success", "error_code": None, "target_path": None,
         "target_pattern": "**/*.md", "bytes_processed": None},
    ]


def test_mutation_success_names_the_report_to_continue_with(remote, source):
    token = source.grant(["write"], report_doc_id="flow.none.0001.0099-TR")

    status, body = remote(token, "write", {"path": "docs/new.md", "content": "hello", "mode": "create"})

    assert status == 200
    assert body["continuation"]["next_action"] == "write_report"
    assert body["continuation"]["report_doc_id"] == "flow.none.0001.0099-TR"
    assert "flow.none.0001.0099-TR" in body["continuation"]["ment"]


def test_mutation_without_a_report_continues_with_a_new_one(remote, source):
    status, body = remote(source.grant(["write"]), "write", {"path": "docs/new.md", "content": "hello"})

    assert status == 200
    assert body["continuation"]["report_doc_id"] is None and body["continuation"]["next_action"] == "write_report"


def test_a_write_tells_explorer_screens_to_refresh_and_a_read_does_not(remote, source, event_sink):
    event_sink.subscribe(source.owner["user_id"])
    token = source.grant(["read", "write"])

    assert remote(token, "read", READ_BODY)[0] == 200
    assert "file_explorer_refresh" not in event_sink.types()
    assert remote(token, "write", {"path": "docs/new.md", "content": "hello"})[0] == 200

    refreshes = [event for event in event_sink.drain() if event.event_type == "file_explorer_refresh"]
    assert len(refreshes) == 1
    assert refreshes[0].payload == {"operation": "write", "source": "remote_worker"}
    assert refreshes[0].project == source.project_id


@pytest.mark.parametrize("operation", ["read", "stat", "glob", "grep", "write", "patch", "remove"])
@pytest.mark.parametrize("escape", ["../escape", "/abs/escape"])
def test_a_path_outside_the_source_root_is_refused_by_every_path_operation(remote, source, operation, escape):
    body = {**OPERATION_BODIES[operation], "path": escape}

    status, answer = remote(source.grant(["read", "grep", "write", "remove"]), operation, body)

    assert status == 422 and answer["error"]["code"] == "invalid_request"
    assert not (source.root.parent / "escape").exists()
