"""What each kind of worker token may do on ``POST /remote/{operation}``."""
import pytest

from flowgate.ai.source.repository import remote_tool_grants
from testkit.seed import ai_source
from testkit.seed.ai_source import OPERATION_BODIES, READ_BODY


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
