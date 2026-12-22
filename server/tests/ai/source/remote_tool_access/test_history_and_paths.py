"""What a ``POST /remote/{operation}`` call leaves behind, and paths outside the source root."""
import pytest

from testkit.seed.ai_source import OPERATION_BODIES, READ_BODY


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
