"""Tool calls of one turn: order, refusals, the length limits of results and the GLM rules."""
import json

import pytest

from flowgate.ai.invoke import chat_run_hooks
from flowgate.ai.source.tools.api_server import ToolError
from testkit.fakes.ai_api_loop import FIRST_TOKEN, api_loop, call  # noqa: F401  (fixture)

DOCUMENT = {"title": "Report", "content": "# Report", "doc_type": "NR"}
DECISION = {"doc_class": "standard", "sequence": [{"id": 1, "type": "T", "label": "Task"}]}
SUBMIT = call("register_document", DOCUMENT, "submit")


def test_tools_of_one_turn_run_in_order_and_each_gets_its_result(api_loop):
    api_loop.answer("search_source", 200, {"ok": True, "total": 2})
    api_loop.model(call("read_source_file", {"path": "a.py"}, "a"), call("search_source", {"pattern": "x"}, "b"),
                   call("read_document", {"section": "Goal", "lines": None}, "c")).model(SUBMIT)

    api_loop.execute()

    assert api_loop.sent[:3] == [("read_source_file", FIRST_TOKEN, {"path": "a.py"}),
                                 ("search_source", FIRST_TOKEN, {"pattern": "x"}),
                                 ("_api_read_document", FIRST_TOKEN, {"section": "Goal"})]
    assert api_loop.tool_results()[:3] == [
        ("a", '{"ok": true}'), ("b", '{"ok": true, "total": 2}'), ("c", '{"ok": true}')]
    assert (api_loop.run["tool_calls_received"], api_loop.run["tool_calls_executed"]) == (4, 4)


def test_submission_waits_for_the_tools_of_its_turn(api_loop):
    api_loop.model(SUBMIT, call("read_source_file", {"path": "a.py"}, "a"))

    api_loop.execute()

    assert [name for name, _token, _input in api_loop.sent] == ["read_source_file", "_inbox_register"]


def test_second_submission_of_a_turn_is_refused(api_loop):
    api_loop.model(call("register_document", DOCUMENT, "a"),
                   call("register_document", {**DOCUMENT, "title": "Other"}, "b"))

    api_loop.execute()

    assert api_loop.inputs("_inbox_register") == [DOCUMENT]
    assert api_loop.result_reasons() == [("b", "invalid_tool_call"), ("a", None)]


def test_unknown_tool_and_wrong_input_are_refused_while_the_rest_runs(api_loop):
    api_loop.model(call("delete_everything", {}, "a"), call("read_source_file", {}, "b"),
                   call("read_source_file", None, "c"), call("read_help", {"child": "x"}, "d"),
                   call("read_source_file", {"path": "a.py"}, "e")).model(SUBMIT)

    api_loop.execute()

    invalid = "schema_validation_failed"
    assert api_loop.result_reasons()[:5] == [
        ("a", "invalid_tool_call"), ("b", invalid), ("c", invalid), ("d", invalid), ("e", None)]
    assert api_loop.inputs("read_source_file") == [{"path": "a.py"}]
    assert api_loop.run["tool_call_misses"] == 0


def test_tool_refusal_goes_back_to_the_model(api_loop):
    api_loop.answer("read_source_file", ToolError(409, "group_worktree_unavailable"))
    api_loop.model(call("read_source_file", {"path": "a.py"}, "a")).model(SUBMIT)

    api_loop.execute()

    assert json.loads(api_loop.tool_results()[0][1]) == {
        "ok": False, "op": "read_source_file",
        "error": {"code": "conflict", "message": "group_worktree_unavailable",
                  "details": {"reason": "group_worktree_unavailable"}}}


def test_unexpected_tool_failure_leaves_the_loop(api_loop):
    api_loop.answer("read_source_file", OSError("disk"))
    api_loop.model(call("read_source_file", {"path": "a.py"}))

    with pytest.raises(OSError, match="disk"):
        api_loop.execute()


@pytest.mark.parametrize("tool, data, recorded", [
    ("read_source_file", {"path": "a.py"}, None), ("read_help", {}, None),
    ("read_document", {}, "api_bound_request"), ("run_self_check", {"program": "pytest"}, "api_bound_request")])
def test_last_tool_name_is_recorded_for_the_bound_tools_only(api_loop, tool, data, recorded):
    api_loop.model(call(tool, data)).model_fails(ConnectionResetError("stop here"))

    api_loop.execute()

    assert api_loop.run.get("last_tool_name") == recorded


def test_tool_result_is_cut_at_its_limit(api_loop):
    payload = {"ok": True, "content": "x" * 20000}
    api_loop.answer("read_source_file", 200, payload)
    api_loop.model(call("read_source_file", {"path": "a.py"}, "a")).model(SUBMIT)

    api_loop.execute()

    assert api_loop.tool_results()[0] == ("a", json.dumps(payload)[:16000])


def test_refused_registration_text_is_cut_at_its_limit(api_loop):
    payload = {"ok": False, "error_message": "x" * 5000}
    api_loop.answer("_inbox_register", 422, payload)
    api_loop.model(call("register_document", DOCUMENT, "a")).model(SUBMIT)

    api_loop.execute()

    assert api_loop.tool_results()[0] == ("a", "Registration failed (HTTP 422): " + json.dumps(payload)[:2000])


def test_workflow_decision_result_is_cut_at_its_limit(api_loop):
    payload = {"ok": True, "sequence": "x" * 5000}
    api_loop.answer("_workflow_decide", 200, payload)
    api_loop.model(call("decide_workflow", DECISION, "a"))

    api_loop.execute(scope="workflow_decide")

    assert api_loop.tool_results() == [("a", json.dumps(payload)[:4000])]


def test_wrong_name_for_the_only_tool_counts_as_no_call(api_loop):
    api_loop.model(call("register_document", DOCUMENT, "a")).model(call("decide_workflow", DECISION, "b"))

    api_loop.execute(scope="workflow_decide", provider="openai")

    assert api_loop.run["tool_call_misses"] == 1
    assert [call_id for call_id, _text in api_loop.tool_results()] == ["b"]
    assert api_loop.requests[1].conversation[-1]["role"] == "user"


def test_glm_wrong_name_and_wrong_input_are_answered_as_refused_calls(api_loop):
    api_loop.model(call("register_document", DOCUMENT, "a"), call("decide_workflow", {"doc_class": "standard"}, "b"))
    api_loop.model(call(None, DECISION, "c"))

    api_loop.execute(scope="workflow_decide", provider="glm")

    assert api_loop.result_reasons() == [("a", "invalid_tool_call"), ("b", "schema_validation_failed"), ("c", None)]
    assert api_loop.inputs("_workflow_decide") == [DECISION]
    assert (api_loop.run["tool_call_misses"], api_loop.run["tool_calls_executed"]) == (0, 1)


def test_glm_second_call_of_the_only_tool_is_refused(api_loop):
    api_loop.model(call("decide_workflow", DECISION, "a"), call("decide_workflow", DECISION, "b"))

    api_loop.execute(scope="workflow_decide", provider="glm")

    assert api_loop.result_reasons() == [("b", "invalid_tool_call"), ("a", None)]


def test_other_providers_leave_the_second_call_of_the_only_tool_unanswered(api_loop):
    api_loop.model(call("decide_workflow", DECISION, "a"), call("decide_workflow", DECISION, "b"))

    api_loop.execute(scope="workflow_decide", provider="openai")

    assert [call_id for call_id, _text in api_loop.tool_results()] == ["a"]
    assert len(api_loop.inputs("_workflow_decide")) == 1


def test_unreadable_input_of_the_only_tool_is_refused_for_glm_only(api_loop):
    api_loop.model(call("save_workflow_sequence", None, "a")).model(
        call("save_workflow_sequence", {"items": []}, "b"))

    api_loop.execute(scope="workflow_sequence_edit", provider="glm")

    assert api_loop.result_reasons() == [("a", "schema_validation_failed")]
    api_loop.model(call("save_workflow_sequence", None, "a"))
    with pytest.raises(TypeError):
        api_loop.execute(scope="workflow_sequence_edit", provider="openai")


def test_read_only_chat_is_refused_the_command_tool(api_loop):
    api_loop.model(call("run_command", {"program": "git"}, "a")).model(call("send_chat_reply", {"body": "Hi."}, "b"))

    api_loop.execute(scope="chat")

    assert api_loop.requests[0].tools == [
        "read_chat_history", "search_text_file", "read_text_file", "read_help", "send_chat_reply"]
    assert json.loads(api_loop.tool_results()[0][1])["error"] == {
        "code": "chat_command_capability_required",
        "message": "this AI chat run was issued without source write access; no command was run",
        "details": {"reason": "chat_command_capability_required"}}


def test_chat_model_reads_a_pasted_text_and_answers_from_it(api_loop):
    api_loop.context = (200, {"head_seq": 3, "turns": [{"seq": 3, "body": "", "texts": [{"text_id": "txt_1"}]}]})
    search, read = {"text_id": "txt_1", "q": "x"}, {"text_id": "txt_1", "offset": 0}
    api_loop.model(call("search_text_file", search, "a"), call("read_text_file", read, "b")).model(
        call("send_chat_reply", {"body": "Hi."}, "c"))

    api_loop.execute(scope="chat")

    assert api_loop.sent[:2] == [("search_text_file", FIRST_TOKEN, search), ("read_text_file", FIRST_TOKEN, read)]
    assert "search_text_file" in api_loop.requests[0].conversation[-1]["content"]
    assert api_loop.tool_results()[:2] == [("a", '{"ok": true}'), ("b", '{"ok": true}')]


def test_only_a_new_piece_of_a_text_leaves_the_turn_limit_as_it_was(api_loop):
    read = {"text_id": "txt_1", "offset": 0}
    for _ in range(5):
        api_loop.answer("read_text_file", 200, {"ok": True, "offset": 0, "end_offset": 9})
        api_loop.model(call("read_text_file", read, "a"))

    api_loop.execute(scope="chat")

    assert (api_loop.run["api_turns_used"], api_loop.run["turn_limit_exhausted"]) == (5, True)


def test_every_chat_call_is_accepted_once_before_its_input_is_checked(api_loop):
    accepted = []
    chat_run_hooks.register(chat_run_hooks.ACCEPT_CHAT_CALL, lambda run, received: accepted.append(dict(received)))
    calls = [call("read_help", {"child": "x"}, "a"), call("send_chat_reply", {"body": "Hi."}, "b")]
    api_loop.model(*calls)

    api_loop.execute(scope="chat")

    assert accepted == calls
    assert api_loop.result_reasons() == [("a", "schema_validation_failed")]
