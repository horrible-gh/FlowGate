"""The six final submissions of the API tool loop: what is sent, what ends the run and what a refusal does."""
import json

import pytest

from testkit.fakes.ai_api_loop import DOC, FIRST_TOKEN, GROUP, api_loop, call  # noqa: F401  (fixture)

DOCUMENT = {"title": "Report", "content": "# Report", "doc_type": "NR"}
EDIT = {"content": "# Report", "expected_revision": 0, "edit_reason": "user_comment"}
DECISION = {"doc_class": "standard", "sequence": [{"id": 1, "type": "T", "label": "Task"}]}
REFUSED = {"ok": False, "code": "not_accepted"}
REFUSED_TEXT = '{"ok": false, "code": "not_accepted"}'
SEQUENCE = {"items": [{"type": "T", "label": "Task"}]}
RESOLVED = {"files": [{"path": "a.py", "content": "x = 1\n"}], "complete": True}


def events(loop):
    return [(event["action"], event["ok"], event["status"]) for event in loop.run.get("submission_events", [])]


def last_tool(loop):
    return loop.run["last_tool_name"], loop.run["last_tool_status"], loop.run["last_tool_error"]


def test_workflow_decision_is_sent_once_and_ends_a_single_run(api_loop):
    api_loop.model(call("decide_workflow", DECISION))

    assert api_loop.execute(scope="workflow_decide") == ("started_ok", None)

    assert api_loop.sent == [("_workflow_decide", FIRST_TOKEN, DECISION)]
    assert last_tool(api_loop) == ("workflow_decide", 200, None)
    assert api_loop.run["turn_limit_exhausted"] is False


def test_refused_workflow_decision_goes_back_to_the_model(api_loop):
    api_loop.model(call("decide_workflow", DECISION, "a")).model(call("decide_workflow", DECISION, "b"))
    api_loop.answer("_workflow_decide", 422, REFUSED)

    assert api_loop.execute(scope="workflow_decide") == ("started_ok", None)

    assert api_loop.tool_results()[0] == ("a", f"Workflow decision failed (HTTP 422): {REFUSED_TEXT}")
    assert len(api_loop.inputs("_workflow_decide")) == 2
    assert api_loop.run["register_errors"] == [] and events(api_loop) == []


def test_conflict_resolution_is_posted_to_the_merge_session(api_loop):
    api_loop.http.answer(200, {"ok": True, "result": {"status": "resolved"}})
    api_loop.model(call("resolve_git_conflict", RESOLVED))

    assert api_loop.execute(scope="resolve_conflict") == ("started_ok", None)

    assert api_loop.http.requests == [{"method": "POST", "path": f"/groups/{GROUP}/git/merge/5/resolve-token",
                                       "token": FIRST_TOKEN, "body": RESOLVED}]
    assert last_tool(api_loop) == ("resolve_conflict", 200, None)


def test_refused_conflict_resolution_goes_back_to_the_model(api_loop):
    api_loop.http.answer(422, REFUSED)
    api_loop.model(call("resolve_git_conflict", RESOLVED, "a")).model(call("resolve_git_conflict", RESOLVED, "b"))

    api_loop.execute(scope="resolve_conflict")

    assert api_loop.tool_results()[0] == ("a", f"Conflict resolve failed (HTTP 422): {REFUSED_TEXT}")
    assert len(api_loop.http.requests) == 2


@pytest.mark.parametrize("tool, data, path", [
    ("answer_question", {"body": "Yes."}, "answers"),
    ("escalate_question", {"reason": "A person decides."}, "escalate"),
])
def test_question_responder_posts_its_answer(api_loop, tool, data, path):
    api_loop.question_item = 7
    api_loop.model(call(tool, data))

    assert api_loop.execute() == ("started_ok", None)

    assert api_loop.http.requests == [{"method": "POST", "path": f"/q/{DOC}/items/7/{path}",
                                       "token": FIRST_TOKEN, "body": data}]
    assert api_loop.run["last_tool_name"] == tool
    assert events(api_loop) == []


def test_accepted_answer_keeps_the_error_of_the_refused_one(api_loop):
    api_loop.question_item = 7
    api_loop.http.answer(409, REFUSED)
    api_loop.model(call("answer_question", {"body": "No."}, "a")).model(call("answer_question", {"body": "Yes."}, "b"))

    api_loop.execute()

    assert api_loop.tool_results() == [("a", REFUSED_TEXT), ("b", '{"ok": true}')]
    assert last_tool(api_loop) == ("answer_question", 200, "not_accepted")
    assert api_loop.run["register_errors"] == []


def test_answer_without_a_claimed_question_is_not_sent(api_loop):
    api_loop.question_item = 7

    def lose_claim():
        api_loop.question_item = None

    api_loop.model(call("answer_question", {"body": "Yes."}, "a"), then=lose_claim)
    api_loop.model(call("register_document", DOCUMENT, "b"))

    api_loop.execute()

    assert api_loop.http.requests == []
    assert api_loop.tool_results()[0] == ("a", '{"error": "question_responder_claim_lost"}')


def test_chat_reply_is_registered(api_loop):
    api_loop.model(call("send_chat_reply", {"body": "Hello."}))

    assert api_loop.execute(scope="chat") == ("started_ok", None)

    assert api_loop.sent == [("_conversation_turn_register", FIRST_TOKEN, {"body": "Hello."})]
    assert last_tool(api_loop) == ("conversation_turn_register", 200, None)
    assert events(api_loop) == [("chat", True, 200)]


@pytest.mark.parametrize("context, based_on", [
    ({"delivered_head_seq": 4, "head_seq": 9}, 4), ({"head_seq": 9}, 9), ({}, 0),
], ids=["delivered part", "whole", "empty"])
def test_chat_reply_is_based_on_the_last_delivered_turn(api_loop, context, based_on):
    api_loop.context = (200, context)
    api_loop.model(call("send_chat_reply", {"body": "Hello."}))

    api_loop.execute(scope="chat")

    assert api_loop.run["_chat_based_on_seq"] == based_on


def test_refused_chat_reply_is_recorded_and_sent_again(api_loop):
    api_loop.answer("_conversation_turn_register", 422, REFUSED)
    api_loop.model(call("send_chat_reply", {"body": "One."}, "a")).model(call("send_chat_reply", {"body": "Two."}, "b"))

    api_loop.execute(scope="chat")

    assert api_loop.tool_results() == [("a", f"Chat reply registration failed (HTTP 422): {REFUSED_TEXT}")]
    assert api_loop.run["register_errors"] == [{"status": 422, "reason": "not_accepted", "turn": 1}]
    assert events(api_loop) == [("chat", False, 422), ("chat", True, 200)]


def test_sequence_edit_replaces_the_sequence_of_the_document(api_loop):
    api_loop.http.answer(409, REFUSED)
    api_loop.model(call("save_workflow_sequence", SEQUENCE, "a")).model(call("save_workflow_sequence", SEQUENCE, "b"))

    assert api_loop.execute(scope="workflow_sequence_edit") == ("started_ok", None)

    request = {"method": "PATCH", "path": "/workflow/sequence", "token": FIRST_TOKEN,
               "body": {"doc_id": DOC, **SEQUENCE}}
    assert api_loop.http.requests == [request, request]
    assert api_loop.tool_results() == [("a", f"Workflow sequence registration failed (HTTP 409): {REFUSED_TEXT}")]
    assert last_tool(api_loop) == ("sequence_edit_register", 200, None)
    assert events(api_loop) == [("sequence_edit", False, 409), ("sequence_edit", True, 200)]


def test_document_is_registered_and_ends_a_single_run(api_loop):
    api_loop.answer("_inbox_register", 201, {"ok": True, "doc_id": "new-doc", "message": "saved", "extra": 1})
    api_loop.model(call("register_document", DOCUMENT))

    assert api_loop.execute() == ("started_ok", None)

    assert api_loop.sent == [("_inbox_register", FIRST_TOKEN, DOCUMENT)]
    assert api_loop.tool_results() == [("c1", '{"ok": true, "doc_id": "new-doc", "message": "saved"}')]
    assert api_loop.run["submission_events"][0]["doc_id"] == "new-doc"
    trace = api_loop.run["api_turn_trace"][0]
    assert (trace["disposition"], trace["register_succeeded"]) == ("registered", True)


def test_accepted_edit_returns_the_whole_answer_to_the_model(api_loop):
    answer = {"ok": True, "doc_id": DOC, "revision_no": 2, "change_summary": {"added": 3}, "next_mention": "Go on."}
    api_loop.answer("_inbox_register", 200, answer)
    api_loop.model(call("register_document", EDIT))

    assert api_loop.execute(scope="edit") == ("started_ok", None)

    assert api_loop.tool_results() == [("c1", json.dumps(answer))]


@pytest.mark.parametrize("recorded_id, added", [("corr-1", 0), ("corr-other", 1)], ids=["recorded", "not recorded"])
def test_binding_refusal_that_is_already_recorded_is_not_recorded_twice(api_loop, recorded_id, added):
    error = {"code": "forbidden", "message": "wrong document", "details": {"correlation_id": "corr-1"}}
    record = {"correlation_id": recorded_id, "turn": None, "telemetry": {"turn": None}}
    api_loop.answer("_inbox_register", 403, {"ok": False, "error": error})
    api_loop.model(call("register_document", DOCUMENT, "a")).model(call("register_document", DOCUMENT, "b"))

    api_loop.execute(register_errors=[record])

    turn = None if added else 1
    assert api_loop.run["register_errors"] == [
        {"correlation_id": recorded_id, "turn": turn, "telemetry": {"turn": turn}},
        *[{"status": 403, "reason": json.dumps(error), "turn": 1}] * added]


@pytest.mark.parametrize("scope, data, text", [
    ("new", DOCUMENT, f"Registration failed (HTTP 422): {REFUSED_TEXT}"),
    ("edit", EDIT, REFUSED_TEXT),
], ids=["new", "edit"])
def test_refused_document_is_recorded_and_sent_again(api_loop, scope, data, text):
    api_loop.answer("_inbox_register", 422, REFUSED)
    api_loop.model(call("register_document", data, "a")).model(call("register_document", data, "b"))

    api_loop.execute(scope=scope)

    assert api_loop.tool_results()[0] == ("a", text)
    assert api_loop.run["register_errors"] == [{"status": 422, "reason": "not_accepted", "turn": 1}]
    assert [ok for _action, ok, _status in events(api_loop)] == [False, True]
    assert json.loads(api_loop.tool_results()[1][1])["ok"] is True
