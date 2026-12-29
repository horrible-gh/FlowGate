"""Model calls of the API tool loop: both adapters, failures of the first and of later turns, cancel and timeout."""
import urllib.error

import pytest

from flowgate.ai.source.tools.api_server import ToolError
from flowgate.infra.crypto.api_key import ApiKeyCryptoError
from testkit.fakes.ai_api_loop import api_loop, call  # noqa: F401  (fixture)
from testkit.fakes.claude_messages import claude_messages  # noqa: F401  (fixture)

DOCUMENT = {"title": "Report", "content": "# Report", "doc_type": "NR"}
SUBMIT = call("register_document", DOCUMENT, "submit")
READ = call("read_help", {}, "read")


def http_error(code=500, reason="Server Error"):
    return urllib.error.HTTPError("http://model.test", code, reason, {}, None)


def startup_trace(loop):
    return [(turn["disposition"], turn.get("startup_attempt"), turn.get("startup_result"))
            for turn in loop.run["api_turn_trace"]]


def test_openai_adapter_receives_the_connection_and_the_offered_tools(api_loop):
    api_loop.model(READ).model(SUBMIT)

    api_loop.execute(provider="openai")

    request = api_loop.requests[0]
    assert (request.adapter, request.base_url, request.model, request.key) == (
        "openai", "http://model.test/v1", "gpt-test", "secret-key")
    assert (request.timeout, request.forced, request.extra) == (600, True, {})
    assert request.tools == [*api_loop.document_tools, "search_question_answers"]
    assert api_loop.requests[1].conversation[-1] == {
        "role": "tool", "tool_call_id": "read", "content": '{"ok": true}'}


def test_claude_adapter_receives_tool_results_as_user_messages(api_loop):
    api_loop.model(READ).model(SUBMIT)

    api_loop.execute(provider="claude")

    request = api_loop.requests[1]
    assert (request.adapter, request.base_url, request.model, request.extra) == (
        "claude", "http://claude.test", "claude-test", {})
    assert request.conversation[0]["role"] == "system"
    assert request.conversation[-1] == {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "read", "content": '{"ok": true}'}]}


@pytest.mark.parametrize("scope, read, submit", [
    ("chat", READ, call("send_chat_reply", {"body": "Hello."}, "submit")),
    ("new", READ, SUBMIT),
    ("resolve_conflict", call("read_source_file", {"path": "a.py"}, "read"),
     call("resolve_git_conflict", {"files": [], "complete": True}, "submit")),
], ids=["chat", "document", "conflict"])
def test_a_server_with_the_rules_of_claude_takes_every_request_of_a_run_without_images(
        claude_messages, api_loop, scope, read, submit):
    claude_messages.answers(read).answers(submit)

    assert api_loop.execute(scope=scope, provider="claude") == ("started_ok", None)

    assert claude_messages.refusals == []
    first, second = claude_messages.requests
    assert first["system"] == second["system"] and first["system"].startswith("You are a FlowGate API agent.")
    assert [message["role"] for message in second["messages"][-2:]] == ["assistant", "user"]
    assert second["messages"][-1]["content"] == [
        {"type": "tool_result", "tool_use_id": "read", "content": '{"ok": true}'}]
    submitted = [tool_input for _name, _token, tool_input in api_loop.sent]
    submitted += [request["body"] for request in api_loop.http.requests]
    assert submitted[-1] == submit["input"]


@pytest.mark.parametrize("provider, extra", [("claude", {"max_tokens": 16384}), ("openai", {})])
def test_only_a_claude_conflict_run_raises_the_output_limit(api_loop, provider, extra):
    api_loop.model(call("resolve_git_conflict", {"files": [], "complete": True}))

    api_loop.execute(scope="resolve_conflict", provider=provider)

    assert api_loop.requests[0].extra == extra


def test_call_timeout_is_the_time_left_when_that_is_shorter(api_loop):
    api_loop.time_left = 42.0
    api_loop.model(SUBMIT)

    api_loop.execute()

    assert api_loop.requests[0].timeout == 42.0


@pytest.mark.parametrize("key, detail", [
    (None, "api_key_not_set"), (ApiKeyCryptoError("unreadable"), "api_key_unreadable")], ids=["missing", "unreadable"])
def test_run_without_a_usable_key_calls_no_model(api_loop, key, detail):
    api_loop.key = key

    assert api_loop.execute() == ("spawn_failed", detail)
    assert api_loop.requests == []


def test_run_without_a_tool_list_calls_no_model(api_loop):
    api_loop.document_tools = ToolError(409, "toolset_unavailable", "no tools for this step")

    assert api_loop.execute() == ("api_error", "toolset_unavailable")
    assert api_loop.requests == []


def test_first_connection_failure_is_retried_until_it_succeeds(api_loop):
    api_loop.model_fails(ConnectionResetError("reset one")).model_fails(TimeoutError("late two")).model(SUBMIT)

    assert api_loop.execute() == ("started_ok", None)

    assert api_loop.signal.waits == [0.1, 0.2]
    assert api_loop.run["startup_retry_count"] == 2
    assert api_loop.run["startup_retry_history"] == [
        {"provider_id": "p-openai", "retry_no": 1, "detail": "reset one"},
        {"provider_id": "p-openai", "retry_no": 2, "detail": "late two"}]
    assert startup_trace(api_loop) == [("model_transport_error", 1, "retrying"),
                                       ("model_transport_error", 2, "retrying"), ("registered", 3, "started")]
    assert (api_loop.run["api_turns_used"], api_loop.run["model_http_calls"]) == (1, 3)


def test_first_connection_failure_ends_the_run_after_two_retries(api_loop):
    for _ in range(3):
        api_loop.model_fails(urllib.error.URLError(ConnectionRefusedError("refused")))

    status, detail = api_loop.execute()

    assert status == "spawn_failed" and "refused" in detail
    assert len(api_loop.requests) == 3
    assert startup_trace(api_loop)[-1] == ("model_transport_error", 3, "failed")


@pytest.mark.parametrize("error, result, status", [
    (http_error(401, "Unauthorized"), ("api_error", "401 Unauthorized"), 401),
    (ValueError("not json"), ("spawn_failed", "not json"), 0),
], ids=["http", "unreadable answer"])
def test_other_first_turn_failures_are_not_retried(api_loop, error, result, status):
    api_loop.model_fails(error)

    assert api_loop.execute() == result

    assert len(api_loop.requests) == 1 and api_loop.signal.waits == []
    assert (api_loop.run["model_last_http_status"], api_loop.run["api_turns_used"]) == (status, 1)


@pytest.mark.parametrize("error, status, disposition", [
    (http_error(503, "Busy"), 503, "model_http_error"),
    (ConnectionResetError("reset"), 0, "model_transport_error"),
], ids=["http", "transport"])
def test_failure_after_the_first_turn_ends_the_loop_without_a_retry(api_loop, error, status, disposition):
    api_loop.model(READ, text="Reading.").model_fails(error)

    assert api_loop.execute() == ("started_ok", None)

    assert len(api_loop.requests) == 2 and api_loop.signal.waits == []
    assert api_loop.run["model_last_http_status"] == status
    assert api_loop.run["api_turn_trace"][-1]["disposition"] == disposition
    assert api_loop.run["last_message"] == "Reading."
    assert api_loop.run["turn_limit_exhausted"] is False


@pytest.mark.parametrize("error, kind, status", [
    (http_error(503, "Busy"), "model_http_error", 503), (ConnectionResetError("reset"), "model_transport_error", None),
], ids=["http", "transport"])
def test_every_model_call_is_reported_to_the_launch_record(api_loop, error, kind, status):
    outcome = {"model_calls": []}
    api_loop.model_fails(ConnectionResetError("first")).model(READ).model_fails(error)

    api_loop.execute(_launch_outcome=outcome)

    assert outcome == {
        "model_calls": [("failed", None), ("reported", "gpt-test"), ("failed", None)],
        "model_call_failure": {"kind": kind, "call_no": 3, "turn_no": 2, "http_status": status}}


def test_failure_on_the_last_turn_is_not_a_used_up_turn_limit(api_loop):
    api_loop.model(READ).model(READ).model(READ).model_fails(http_error())

    api_loop.execute()

    assert (api_loop.run["api_turns_used"], api_loop.run["turn_limit_exhausted"]) == (4, False)


def test_run_without_a_submission_stops_at_the_turn_limit(api_loop):
    for _ in range(4):
        api_loop.model(READ)

    assert api_loop.execute() == ("started_ok", None)

    assert (api_loop.run["api_turns_used"], api_loop.run["turn_limit_exhausted"]) == (4, True)


def test_cancelled_run_calls_no_model(api_loop):
    api_loop.signal.set()

    assert api_loop.execute() == ("started_ok", None)

    assert api_loop.requests == [] and api_loop.run["last_message_received"] is False


def test_cancel_during_a_model_call_keeps_the_answer_and_stops_after_it(api_loop):
    api_loop.model(READ, then=api_loop.signal.set)

    assert api_loop.execute() == ("started_ok", None)

    assert api_loop.inputs("read_help") == [{}]
    assert len(api_loop.requests) == 1 and api_loop.run["turn_limit_exhausted"] is False


def test_model_error_of_a_cancelled_run_is_not_retried(api_loop):
    api_loop.model_fails(ConnectionResetError("closed by cancel"), then=api_loop.signal.set)

    assert api_loop.execute() == ("api_error", "closed by cancel")
    assert "model_last_http_status" not in api_loop.run


def test_cancel_while_waiting_for_a_retry_ends_the_run(api_loop):
    api_loop.signal.cancel_on_wait = True
    api_loop.model_fails(ConnectionResetError("reset"))

    assert api_loop.execute() == ("spawn_failed", "reset")
    assert len(api_loop.requests) == 1


def test_expired_run_calls_no_model(api_loop):
    api_loop.expire()

    assert api_loop.execute() == ("started_ok", None)

    assert api_loop.requests == [] and api_loop.run["timed_out"] is True


def test_time_that_ends_between_turns_stops_the_loop(api_loop):
    api_loop.model(READ, then=api_loop.expire)

    assert api_loop.execute() == ("started_ok", None)

    assert len(api_loop.requests) == 1
    assert api_loop.run["timed_out"] is True and api_loop.run["turn_limit_exhausted"] is False


def test_time_that_ends_during_the_first_turn_retry_ends_normally(api_loop):
    api_loop.model_fails(ConnectionResetError("reset"), then=api_loop.expire)

    assert api_loop.execute() == ("started_ok", None)

    assert len(api_loop.requests) == 1 and api_loop.signal.waits == []
    assert api_loop.run["timed_out"] is True and api_loop.run["last_message_received"] is False
