"""What the API tool loop writes to the model: whole first messages and re-requests, and what follows a new token."""
import urllib.error

import pytest

from testkit.fakes.ai_api_loop import DOC, FIRST_TOKEN, GROUP, api_loop, call  # noqa: F401  (fixture)

DOCUMENT = {"title": "Report", "content": "# Report", "doc_type": "NR"}
DECISION = {"doc_class": "standard", "sequence": [{"id": 1, "type": "T", "label": "Task"}]}
SYSTEM = {"role": "system", "content": (
    "You are a FlowGate API agent. Use the supplied tools to perform the bound work. A natural-language claim of "
    "completion never registers, replies, decides, or completes the work: call the required tool with its complete "
    "payload. Only use exposed tools and their declared JSON schemas. Use ordinary FlowGate read/search/git and "
    "Merge Context for reads, comparisons, history, and merge analysis. Persistent edits use canonical source "
    "mutation tools.")}
HELP = ("Use the `read_help` tool for personalized FlowGate help: empty input returns the index, item returns one "
        "item, and item plus child returns one child.")
CONFLICT = (
    "Use tools, not HTTP: remote/read maps to `read_source_file` (path, start_line/end_line, ref); other remote "
    "operations map to `*_source`; resolve-token maps to `resolve_git_conflict`. Read only needed lines "
    "(16,000-character result limit). Never resolve unread chunks; fix failed reads or stop. Submit each file as "
    "`chunks`, a few files per call with complete=false. Check remaining_conflicts; complete=true ends the job.")
NEW_TASK = """## What to do now
Task: Write the new result for this card stage
Before completion: Check required references and actual evidence / Prepare the complete body and verify what will be saved
Submit/complete: once, at the end, after the required work.
Final format: Follow the new submission contract and required changed-file reporting"""
GENERIC_TASK = """## What to do now
Task: Perform the current task specified above
Before completion: No additional prerequisites
Submit/complete: once, at the end, after the required work.
Final format: Follow the submission format specified above"""
CHAT_TASK = """## What to do now
Task: Answer the last user message
Before completion: No additional prerequisites
Submit/complete: once, at the end, after the required work.
Final format: Follow the turn body/based_on_seq contract / Keep the assigned probe on the last line of submitted body/content"""
CHAT_CONTEXT = (
    "The server fetched this invocation's configured conversation context window. Reply from it directly. If "
    "`older_history` is present and earlier context is needed, call `read_chat_history` with its `before_seq`; "
    "`read_help` with item=documents/access explains the paging contract.")
CHAT_COMMAND = (" When the work needs a test, build or git command, call `run_command`; its result (or the user's "
                "refusal) comes back here and you continue from it.")
CHAT_TURNS = '\n{"head_seq": 3, "turns": [{"seq": 3, "body": "hello"}]}'
CLAIM = " Do not merely say that you registered or attached it.\n\n"
NUDGE_DOCUMENT = ("Use the available tools to inspect or change the bound work, then call `register_document` when "
                  "complete." + CLAIM + NEW_TASK)
NUDGE_DECISION = ("The required action is not complete. Call the `decide_workflow` tool now with the actual full "
                  "payload." + CLAIM + GENERIC_TASK)
NUDGE_READ_CHAT = ("Use the available tools to inspect the bound work, then call `send_chat_reply` when complete."
                   + CLAIM + CHAT_TASK)
NUDGE_CHAT = NUDGE_READ_CHAT.replace("to inspect the bound", "to inspect or change the bound")
NUDGE_CONFLICT = ("Use the available tools to inspect or change the bound work, then call `resolve_git_conflict` "
                  "when complete." + CLAIM + GENERIC_TASK)


def user(text):
    return {"role": "user", "content": text}


@pytest.mark.parametrize("scope, expected", [
    ("new", f"{HELP}\n\nDo the bound work.\n\n{NEW_TASK}"),
    ("workflow_decide", f"{HELP}\n\nDo the bound work.\n\n{GENERIC_TASK}"),
    ("resolve_conflict", f"{CONFLICT}\n\n{HELP}\n\nDo the bound work.\n\n{GENERIC_TASK}"),
])
def test_first_conversation(api_loop, scope, expected):
    api_loop.model_fails(ValueError("stop here"))

    api_loop.execute(scope=scope)

    assert api_loop.requests[0].conversation == [SYSTEM, user(expected)]


@pytest.mark.parametrize("commands, text", [(False, CHAT_CONTEXT), (True, CHAT_CONTEXT + CHAT_COMMAND)],
                         ids=["read only", "with commands"])
def test_first_chat_conversation(api_loop, commands, text):
    api_loop.commands_allowed = commands
    api_loop.model_fails(ValueError("stop here"))

    api_loop.execute(scope="chat")

    assert api_loop.requests[0].conversation == [
        SYSTEM, user(f"{HELP}\n\nDo the bound work."), user(f"{text}{CHAT_TURNS}\n\n{CHAT_TASK}")]
    assert ("run_command" in api_loop.requests[0].tools) is commands


def test_chat_without_its_conversation_calls_no_model(api_loop):
    api_loop.context = (403, {"error": "forbidden"})

    assert api_loop.execute(scope="chat") == ("api_error", "conversation_context_unavailable")

    assert api_loop.requests == [] and api_loop.run["last_tool_error"] == "forbidden"


@pytest.mark.parametrize("scope, commands, nudge", [
    ("new", False, NUDGE_DOCUMENT), ("workflow_decide", False, NUDGE_DECISION), ("resolve_conflict", False, NUDGE_CONFLICT),
    ("chat", False, NUDGE_READ_CHAT), ("chat", True, NUDGE_CHAT),
], ids=["document", "decision", "conflict", "read only chat", "chat with commands"])
def test_answer_without_a_tool_call_is_requested_again_twice(api_loop, scope, commands, nudge):
    api_loop.commands_allowed = commands
    api_loop.model().model().model()

    assert api_loop.execute(scope=scope) == ("started_ok", None)

    assert [request.conversation[-1] for request in api_loop.requests[1:]] == [user(nudge), user(nudge)]
    assert [turn["disposition"] for turn in api_loop.run["api_turn_trace"]] == ["nudge", "nudge", "no_tool"]
    assert api_loop.run["tool_call_misses"] == 3
    assert api_loop.sent == [] and api_loop.http.requests == []


def test_chat_that_only_writes_text_is_registered_with_its_last_text(api_loop):
    api_loop.model(text="First.").model(text="Second.").model(text="Third.")

    assert api_loop.execute(scope="chat") == ("started_ok", None)

    assert api_loop.sent == [("_conversation_turn_register", FIRST_TOKEN, {"body": "Third."})]
    assert (api_loop.run["last_message"], api_loop.run["last_tool_status"]) == ("Third.", 200)


def test_refused_text_only_chat_is_recorded_and_not_sent_again(api_loop):
    api_loop.answer("_conversation_turn_register", 422, {"ok": False, "code": "not_accepted"})
    api_loop.model(text="One.").model(text="Two.").model(text="Three.")

    api_loop.execute(scope="chat")

    assert len(api_loop.sent) == 1
    assert api_loop.run["register_errors"] == [{"status": 422, "reason": "not_accepted", "turn": 3}]


def test_text_beside_a_tool_call_becomes_the_reply_when_the_next_call_fails(api_loop):
    api_loop.model(call("read_help", {}), text="Let me look.")
    api_loop.model_fails(urllib.error.HTTPError("http://model.test", 503, "Busy", {}, None))

    api_loop.execute(scope="chat")

    assert api_loop.inputs("_conversation_turn_register") == [{"body": "Let me look."}]


def test_text_of_a_cancelled_chat_is_not_registered(api_loop):
    api_loop.model(text="Half an answer.", then=api_loop.signal.set)

    api_loop.execute(scope="chat")

    assert api_loop.sent == []


def test_next_document_uses_the_new_token_and_its_instructions(api_loop):
    token = api_loop.continuation_token("token-next", doc="prj.none.0001.0002-T")
    api_loop.answer("_inbox_register", 201, {"ok": True, "next_token": token, "next_mention": "Write the next one."})
    api_loop.model(call("register_document", DOCUMENT, "a")).model(
        call("read_help", {}, "b"), call("register_document", DOCUMENT, "c"))

    assert api_loop.execute(mode="continuous", docs_target=2) == ("started_ok", None)

    assert api_loop.tokens_of("_inbox_register") == [FIRST_TOKEN, token]
    assert api_loop.tokens_of("read_help") == [token]
    assert api_loop.requests[1].conversation[-1] == {
        "role": "tool", "tool_call_id": "a", "content": "Write the next one."}
    assert api_loop.run["register_context"] == {
        "action": "new", "project": "prj", "group": GROUP, "doc": "prj.none.0001.0002-T"}
    assert api_loop.run["current_token_id"] == "id-of-token-next"


def test_token_that_cannot_be_verified_is_used_but_leaves_the_run_context(api_loop):
    api_loop.answer("_inbox_register", 201, {"ok": True, "next_token": "token-unknown"})
    api_loop.model(call("register_document", DOCUMENT)).model(call("register_document", DOCUMENT))

    api_loop.execute(mode="continuous", docs_target=2)

    assert api_loop.tokens_of("_inbox_register") == [FIRST_TOKEN, "token-unknown"]
    assert (api_loop.run["register_context"]["doc"], api_loop.run["current_token_id"]) == (DOC, "id-first")


def test_decided_workflow_continues_with_the_first_document(api_loop):
    token = api_loop.continuation_token("token-next")
    api_loop.target_to_end = 3
    api_loop.answer("_workflow_decide", 200, {"ok": True, "next_token": token, "next_mention": "Write it.",
                                              "continuation_target_seq": 4})
    api_loop.model(call("decide_workflow", DECISION, "a")).model(call("register_document", DOCUMENT, "b"))

    api_loop.execute(scope="workflow_decide", mode="continuous", target_to_end=True)

    assert [request.tools for request in api_loop.requests] == ["decide_workflow", "register_document"]
    assert api_loop.requests[1].conversation[-1]["content"] == "Write it."
    assert "Required for a TR" in api_loop.requests[1].schema["properties"]["commit_message"]["description"]
    assert api_loop.tokens_of("_inbox_register") == [token]
    assert (api_loop.run["docs_target"], api_loop.run["chain_docs_target"]) == (3, 3)
