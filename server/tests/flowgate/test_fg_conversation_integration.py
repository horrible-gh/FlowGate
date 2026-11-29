"""AI invoke / turn integration of the Conversation contract.

(generic hook ports, composition root, handler failures never fail a run,
no-op without registration), §3.3/§3.4 (API tool and CLI transport), §3.7 (cancel,
finalize, startup recovery), §3.9 (reply re-anchor), §5.1 (HTTP routes) and completion
conditions 1-4, 8, 10, 14 and 26 end to end.
"""
from __future__ import annotations

import inspect
import json
import sys
import threading
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _fg_conversation_support import (  # noqa: E402
    ADMIN, CHAT_DOC, GROUP, OTHER_USER, PROJECT, RUN_ID, USER, FakeExecutor, add_turn, bind_worktree,  # noqa: F401
    clean_commands_state, clean_hooks, clean_runs, fg_store, init_worktree, make_run, seed, set_policy,  # noqa: F401
    use_executor, wait_until,
)

from flowgate.interaction.chat.session import commands  # noqa: E402
from flowgate.interaction.chat.session import contracts as c  # noqa: E402
from flowgate.interaction.chat.session import integration  # noqa: E402
from flowgate.interaction.chat.session import legacy_adapter  # noqa: E402
from flowgate.interaction.chat.session import repository as repo  # noqa: E402
from flowgate.interaction.chat.session import routes  # noqa: E402
from flowgate.ai.invoke import service as svc  # noqa: E402
from flowgate.ai.invoke import chat_run_hooks  # noqa: E402

SERVER_DIR = Path(__file__).resolve().parents[2]


@pytest.fixture()
def env(fg_store, tmp_path, monkeypatch, clean_commands_state, clean_runs, clean_hooks):
    from flowgate.flow.card.document_edit import integration as edit_integration
    from flowgate.flow.graph.ports import card_document_ports
    monkeypatch.setattr(card_document_ports, "_handlers", dict(card_document_ports._handlers))
    edit_integration.register()  # The same required document write port as startup.
    seed(fg_store)
    # Command routing now resolves its current source token from storage. Keep the
    # real lookup and root checks; supply the live token the fixture run names.
    from flowgate.account.identity.repository import tokens
    tokens.create({"token_id": f"tok_{RUN_ID}", "hash": "integration-chat-token",
                   "pepper_id": "test", "project": PROJECT, "group_id": GROUP,
                   "doc_ref": CHAT_DOC, "action_scope": "chat", "ai_run_id": RUN_ID,
                   "issued_to": USER, "source_access": "read_write",
                   "created_at": "2026-01-01T00:00:00+00:00", "expires_at": "2099-01-01T00:00:00+00:00"})
    root = init_worktree(tmp_path / "wt")
    bind_worktree(monkeypatch, root)
    executor = FakeExecutor()
    use_executor(monkeypatch, executor)
    set_policy(monkeypatch, c.POLICY_USER_APPROVAL)
    events = []
    monkeypatch.setattr(legacy_adapter, "emit_event",
                        lambda event, project, group, payload: events.append((event, payload)))
    return {"root": root, "executor": executor, "events": events, "store": fg_store}


# ── ports without handlers ───────────────────────────────────────────────────

def test_unregistered_ports_are_no_ops(clean_hooks):
    run = {"action_scope": "chat", "run_id": "r"}
    assert chat_run_hooks.chat_tools(run) == []
    assert chat_run_hooks.chat_mention_sections("http://x/api/v1", "raw") == []
    assert chat_run_hooks.chat_run_cancel(run, lambda: None) is False
    chat_run_hooks.chat_run_start(run)
    chat_run_hooks.chat_run_prepare(run)
    chat_run_hooks.chat_run_finalize(run)
    chat_run_hooks.conversation_reply_appended("doc", {})
    assert "chat_command_capability" not in run
    assert "source_start_tree" not in run


def test_handler_failures_never_escape(clean_hooks):
    def boom(*_a):
        raise RuntimeError("handler bug")

    for name in chat_run_hooks.HOOK_NAMES:
        chat_run_hooks.register(name, boom)
    run = {"action_scope": "chat"}
    chat_run_hooks.chat_run_start(run)
    chat_run_hooks.chat_run_prepare(run)
    chat_run_hooks.chat_run_finalize(run)
    chat_run_hooks.conversation_reply_appended("doc", {})
    assert chat_run_hooks.chat_tools(run) == []
    assert chat_run_hooks.chat_run_cancel(run, lambda: None) is False


def test_non_chat_runs_never_reach_the_handlers(clean_hooks):
    seen = []
    integration.register()
    chat_run_hooks.register(chat_run_hooks.ON_CHAT_RUN_START, lambda run: seen.append(run))
    chat_run_hooks.chat_run_start({"action_scope": "work"})
    assert seen == [] and chat_run_hooks.chat_tools({"action_scope": "work"}) == []


def test_graph_and_control_tower_tools_come_before_run_command(clean_hooks):
    # Graph reads  and the control tower tools come before run_command;
    # the attachment request (chat.0017) right after it. Kept apart from the order-agnostic checks below.
    integration.register()
    names = [t["name"] for t in chat_run_hooks.chat_tools({"action_scope": "chat", "chat_command_capability": True})]
    at = names.index("run_command")
    # the card role read / change follow the control tower tools.
    # then the AI list read before a placement.
    assert names[:at] == ["read_flow_canvas", "read_flow_current_run", "place_flow_cards", "start_flow_run",
                          "get_card_roles", "set_card_roles", "get_ai_options", "read_flow_recovery_basis",
                          "retry_flow_card", "restart_flow_run"]
    assert names[at + 1] == "request_attachment_upload"
    without = [t["name"] for t in chat_run_hooks.chat_tools({"action_scope": "chat"})]
    assert {"read_flow_canvas", "read_flow_current_run", "place_flow_cards", "start_flow_run",
            "request_attachment_upload"} <= set(without)


def test_register_connects_every_port_idempotently(clean_hooks):
    integration.register()
    integration.register()
    assert all(chat_run_hooks.registered(name) for name in chat_run_hooks.HOOK_NAMES)
    with_cap = [t["name"] for t in chat_run_hooks.chat_tools({"action_scope": "chat", "chat_command_capability": True})]
    without = [t["name"] for t in chat_run_hooks.chat_tools({"action_scope": "chat"})]
    # run_command only with the capability (a read-only run is admitted without it) ...
    assert "run_command" in with_cap and "run_command" not in without
    assert [name for name in with_cap if name != "run_command"] == without
    # ... while document delegation is independent of command capability.
    assert without[-5:] == ["read_card_document", "revise_card_document", "read_document_by_id",
                            "revise_document_by_id", "create_new_document"]


# ── call sites in the existing engine (composition, order) ───────────────────

def _source(rel):
    return (SERVER_DIR / rel).read_text(encoding="utf-8")


def test_engine_call_sites_are_in_place():
    admission = _source("flowgate/ai/invoke/engine/admission.py")
    assert admission.index("chat_run_hooks.chat_run_start(run)") < admission.index("    _register_run(run, chain)")
    # no worktree snapshot inside the /ai-invoke/start request any more ...
    start_run = admission[admission.index("def start_run("):admission.index("def _normalized_instruction_mode(")]
    assert "_chat_start_tree(" not in start_run and "start_snapshot(" not in start_run
    assert '"source_start_tree": None,' in start_run
    # ... the worker takes it after the handoff gate opens and before the first provider starts.
    worker = _source("flowgate/ai/invoke/engine/worker.py")
    body = worker[worker.index("def _worker(run: dict, chain: list[dict], prompt: str)"):]
    assert body.index("if not _await_handoff_gate(run):") < body.index("_prepare_chat_start_tree(run)") \
        < body.index("_svc()._execute_provider_chain(run, current_chain, current_prompt)")
    finalize = _source("flowgate/ai/invoke/engine/finalize.py")
    steps = finalize[finalize.index("steps = ("):finalize.index("for name, action in steps")]
    assert steps.index('("source"') < steps.index('("chat_run"') < steps.index('("diagnostics"')
    chain = _source("flowgate/ai/invoke/engine/chain.py")
    assert chain.index("chat_run_hooks.chat_run_cancel(run, announce)") < chain.index('run["cancel_event"].set()')
    turns = _source("flowgate/workspace/conversation/turns/turn.py")
    assert turns.index("chat_run_hooks.conversation_reply_appended(doc_id, row)") < turns.index(
        "conversation_events.broadcast_turn_appended(doc, result)")
    startup = _source("flowgate/app/lifecycle.py")
    assert "integration.register()" in startup and "start_conversation_integration()" in startup
    main = _source("flowgate/app/routers.py")
    assert "from flowgate.interaction.chat.session.routes import router as _conversation_router" in main


def test_start_hook_grants_the_capability_and_prepare_snapshots(env):
    integration.register()
    add_turn(CHAT_DOC, "user")
    run = make_run(source_root=env["root"], capability=False, chat_start_seq=None, register=False)
    chat_run_hooks.chat_run_start(run)
    assert run["chat_command_capability"] is True
    assert run["chat_start_seq"] == 1
    # admission's hook stays cheap -- the snapshot is the worker's prepare step.
    assert "source_start_tree" not in run and "source_change_capture" not in run
    chat_run_hooks.chat_run_prepare(run)
    # No worktree-wide snapshot: prepare only starts recording the run's own writes.
    assert run["source_change_capture"] == c.CAPTURE_READY and run["source_start_tree"] is None
    assert legacy_adapter.source_ledger().is_open(RUN_ID)
    legacy_adapter.source_ledger().discard_run(RUN_ID)


def test_start_hook_without_worktree_keeps_the_run(env, monkeypatch):
    integration.register()
    bind_worktree(monkeypatch, None)
    run = make_run(source_root=env["root"], capability=False, register=False)
    chat_run_hooks.chat_run_start(run)
    chat_run_hooks.chat_run_prepare(run)
    assert run["chat_command_capability"] is True
    assert run["source_change_capture"] == c.CAPTURE_UNAVAILABLE
    # run_command then answers 409 worktree_unavailable as a tool result, not a failure.
    status, result = commands.run_tool(run, {"program": "git", "args": ["status"]})
    assert status == 409 and result["ok"] is False
    assert result["error"]["code"] == "chat_command_worktree_unavailable"


def test_cancel_through_the_engine_closes_commands_first(env):
    integration.register()
    run = make_run(source_root=env["root"])
    row = commands.create_request(run, {"program": "git", "args": ["status"]})
    assert svc.cancel_run(RUN_ID)["status"] == "cancelling"
    assert run["status"] == "cancelling" and run["cancel_event"].is_set()
    stored = repo.get_command(row["request_id"])
    assert stored["status"] == c.CANCELLED and stored["error_code"] == "chat_command_run_cancelled"
    with pytest.raises(c.ConversationError) as late:
        commands.create_request(run, {"program": "git"})
    assert late.value.code == "chat_command_run_cancelled"


def test_finalize_hook_closes_commands_then_records_the_change(env):
    integration.register()
    run = make_run(source_root=env["root"])
    chat_run_hooks.chat_run_start(run)
    chat_run_hooks.chat_run_prepare(run)
    pending = commands.create_request(run, {"program": "git", "args": ["status"]})
    # One file written with the run's own token, one written by somebody else (a card run)
    # in the same worktree meanwhile: only the first is the run's change.
    with legacy_adapter.source_ledger().recording({"ai_run_id": RUN_ID}, env["root"], ["made_by_run.txt"]):
        (env["root"] / "made_by_run.txt").write_text("x\n", encoding="utf-8")
    (env["root"] / "made_by_card.txt").write_text("y\n", encoding="utf-8")
    run["status"] = "finished"
    chat_run_hooks.chat_run_finalize(run)
    assert repo.list_open_commands_for_run(RUN_ID) == []
    assert repo.get_command(pending["request_id"])["error_code"] == "chat_command_run_finished"
    change = repo.get_run_change(RUN_ID)
    assert change and [f["path"] for f in change["files"]] == ["made_by_run.txt"]
    assert ("chat_run_changes", {"project_id": PROJECT, "group_id": GROUP, "doc_id": CHAT_DOC,
                                 "run_id": RUN_ID, "files_changed": 1}) in env["events"]


def test_finalize_of_a_cancelled_run_uses_the_cancel_reason(env):
    integration.register()
    run = make_run(source_root=env["root"])
    pending = commands.create_request(run, {"program": "git"})
    run["cancel_event"].set()
    chat_run_hooks.chat_run_finalize(run)
    assert repo.get_command(pending["request_id"])["error_code"] == "chat_command_run_cancelled"


def test_reply_port_moves_the_anchor(env):
    integration.register()
    run = make_run(source_root=env["root"], chat_start_seq=0)
    row = commands.create_request(run, {"program": "git"})
    seq = add_turn(CHAT_DOC, "ai", RUN_ID)
    chat_run_hooks.conversation_reply_appended(CHAT_DOC, {"speaker": "ai", "source_run_id": RUN_ID, "seq": seq})
    stored = repo.get_command(row["request_id"])
    assert (stored["anchor_seq"], stored["anchor_position"], stored["anchor_state"]) == (seq, "before", "reply")


def test_startup_registers_and_recovers(env):
    from flowgate.app import lifecycle as startup

    run = make_run(source_root=env["root"])
    row = commands.create_request(run, {"program": "git"})
    chat_run_hooks.clear()
    startup.start_conversation_integration()
    assert chat_run_hooks.registered(chat_run_hooks.PROVIDE_CHAT_TOOLS)
    stored = repo.get_command(row["request_id"])
    assert stored["status"] == c.CANCELLED and stored["error_code"] == "chat_command_server_restarted"


# ── the API provider tool loop (same live run, result back to the model) ─────

def test_api_worker_exposes_run_command_and_returns_the_result_to_the_same_run(env, monkeypatch):
    integration.register()
    set_policy(monkeypatch, c.POLICY_ALWAYS_APPROVE)
    noisy = ('"quoted"\n' * 9000)
    use_executor(monkeypatch, FakeExecutor(exit_code=1, stdout=noisy, stderr=noisy))
    run = make_run(source_root=env["root"])
    chat_run_hooks.chat_run_start(run)
    assert run["chat_command_access"] == "edit"
    run.update({"raw_token": "raw-token", "docs_target": 0, "timed_out": False,
                "api_base_url": "http://127.0.0.1:8089/flowgate/api/v1"})
    monkeypatch.setattr(svc.ai_settings_service, "get_provider_secret", lambda *_: "key")
    monkeypatch.setattr(svc, "_conversation_context", lambda *_: (200, {"head_seq": 0, "turns": []}))
    registered = {}
    monkeypatch.setattr(svc, "_conversation_turn_register",
                        lambda run, token, payload: registered.update(payload=payload) or (201, {"ok": True}))
    calls = []

    def fake_call(*args):
        conversation, tool_name = args[3], args[5]
        calls.append({"tools": [t["name"] for t in tool_name], "conversation": list(conversation)})
        if len(calls) == 1:
            return None, [{"id": "call_cmd", "name": "run_command",
                           "input": {"program": "git", "args": ["status"]}}], {"role": "assistant"}
        return "done", [{"id": "call_reply", "name": "send_chat_reply", "input": {"body": "ran it"}}], {
            "role": "assistant"}

    monkeypatch.setattr(svc, "_call_openai", fake_call)
    outcome = svc._api_execute({"id": "p", "kind": "openai", "api_base_url": "https://api.example",
                                "api_model": "m"}, "prompt", run)
    assert outcome == ("started_ok", None)
    tools = calls[0]["tools"]
    assert tools[:2] == ["read_chat_history", "read_help"] and tools[-1] == "send_chat_reply"
    assert tools.count("run_command") == 1
    assert tools[-6:-1] == ["read_card_document", "revise_card_document", "read_document_by_id",
                            "revise_document_by_id", "create_new_document"]
    assert "`run_command`" in calls[0]["conversation"][2]["content"]
    tool_msg = next(m for m in calls[1]["conversation"] if m.get("role") == "tool")
    assert tool_msg["tool_call_id"] == "call_cmd"
    assert len(tool_msg["content"]) <= c.AI_RESULT_MAX_CHARS
    result = json.loads(tool_msg["content"])
    assert result["status"] == "failed" and result["exit_code"] == 1
    assert result["stdout_truncated"] is True and result["stderr_truncated"] is True
    assert registered["payload"] == {"body": "ran it"}
    assert run["last_tool_name"] == "conversation_turn_register"


def test_api_worker_input_error_result_stays_whole_json(env, monkeypatch):
    integration.register()
    run = make_run(source_root=env["root"])
    run.update({"raw_token": "raw-token", "docs_target": 0, "timed_out": False,
                "api_base_url": "http://127.0.0.1:8089/flowgate/api/v1"})
    monkeypatch.setattr(svc.ai_settings_service, "get_provider_secret", lambda *_: "key")
    monkeypatch.setattr(svc, "_conversation_context", lambda *_: (200, {"head_seq": 0, "turns": []}))
    monkeypatch.setattr(svc, "_conversation_turn_register", lambda run, token, payload: (201, {"ok": True}))
    calls = []

    def fake_call(*args):
        calls.append(list(args[3]))
        if len(calls) == 1:
            bad = {"program": "git", "args": ["--git-dir=" + '"' * 8000, "status"]}
            return None, [{"id": "call_cmd", "name": "run_command", "input": bad}], {"role": "assistant"}
        return "done", [{"id": "call_reply", "name": "send_chat_reply", "input": {"body": "ok"}}], {
            "role": "assistant"}

    monkeypatch.setattr(svc, "_call_openai", fake_call)
    outcome = svc._api_execute({"id": "p", "kind": "openai", "api_base_url": "https://api.example",
                                "api_model": "m"}, "prompt", run)
    assert outcome == ("started_ok", None)
    tool_msg = next(m for m in calls[1] if m.get("role") == "tool")
    assert len(tool_msg["content"]) <= c.AI_RESULT_MAX_CHARS
    result = json.loads(tool_msg["content"])
    assert result["ok"] is False and result["error"]["code"] == "chat_command_invalid_cwd"
    assert result["meta_truncated"] is True


def test_api_read_only_run_is_not_offered_run_command_and_a_call_is_refused(env, monkeypatch):
    """Port registered, read-only token: no run_command tool; a call made anyway gets the
    explicit capability refusal in the same conversation, and nothing is stored or run."""
    integration.register()
    set_policy(monkeypatch, c.POLICY_ALWAYS_APPROVE)
    run = make_run(run_id="aiv_api_reader", source_root=env["root"], capability=False, source_access="read")
    chat_run_hooks.chat_run_start(run)
    run.update({"raw_token": "raw-token", "docs_target": 0, "timed_out": False,
                "api_base_url": "http://127.0.0.1:8089/flowgate/api/v1"})
    monkeypatch.setattr(svc.ai_settings_service, "get_provider_secret", lambda *_: "key")
    monkeypatch.setattr(svc, "_conversation_context", lambda *_: (200, {"head_seq": 0, "turns": []}))
    monkeypatch.setattr(svc, "_conversation_turn_register", lambda run, token, payload: (201, {"ok": True}))
    calls = []

    def fake_call(*args):
        calls.append({"tools": [t["name"] for t in args[5]], "conversation": list(args[3])})
        if len(calls) == 1:
            return None, [{"id": "call_cmd", "name": "run_command",
                           "input": {"program": "git", "args": ["status"]}}], {"role": "assistant"}
        return "done", [{"id": "call_reply", "name": "send_chat_reply", "input": {"body": "ok"}}], {
            "role": "assistant"}

    monkeypatch.setattr(svc, "_call_openai", fake_call)
    outcome = svc._api_execute({"id": "p", "kind": "openai", "api_base_url": "https://api.example",
                                "api_model": "m"}, "prompt", run)
    assert outcome == ("started_ok", None)
    print("READ_API_TOOLS=" + ",".join(calls[0]["tools"]))
    guidance = calls[0]["conversation"][2]["content"]
    for forbidden in ["place_flow_cards", "start_flow_run", "update_card_roles",
                      "revise_card_document", "revise_document_by_id", "create_new_document",
                      "retry_flow_card", "restart_flow_run"]:
        assert forbidden not in guidance
    assert "run_command" not in calls[0]["tools"]
    assert not {"place_flow_cards", "start_flow_run", "revise_card_document", "revise_document_by_id",
                "create_new_document", "retry_flow_card", "restart_flow_run"} & set(calls[0]["tools"])
    assert {"read_card_document", "read_document_by_id", "request_attachment_upload"} <= set(calls[0]["tools"])
    assert "`run_command`" not in calls[0]["conversation"][2]["content"]
    tool_msg = next(m for m in calls[1]["conversation"] if m.get("role") == "tool")
    result = json.loads(tool_msg["content"])
    assert result["ok"] is False and result["error"]["code"] == "chat_command_capability_required"
    assert repo.list_open_commands_for_run("aiv_api_reader") == []
    assert env["executor"].spawned == []


@pytest.mark.parametrize("source_access,offered", [("read_write", True), ("read", False), (None, False)])
def test_api_worker_without_registration_keeps_existing_chat_tools(env, monkeypatch, source_access, offered):
    """No chat tool port: the in-module tools stay, with run_command only for a read_write token."""
    from _fg_conversation_support import add_run_token

    add_run_token("aiv_plain", token_id="tok", source_access=source_access)
    seen = {}
    run = {"project_id": PROJECT, "group_id": GROUP, "issued_to": USER, "run_id": "aiv_plain",
           "docs_target": 0, "raw_token": "raw",
           "token_id": "tok", "doc_ref": CHAT_DOC, "action_scope": "chat", "mode": "single",
           "cancel_event": threading.Event(), "provider": {"name": "x"}, "timed_out": False,
           "api_base_url": "http://127.0.0.1:8089/flowgate/api/v1"}
    monkeypatch.setattr(svc.ai_settings_service, "get_provider_secret", lambda *_: "key")
    monkeypatch.setattr(svc, "_remaining_sec", lambda _run: 60)
    monkeypatch.setattr(svc, "_conversation_context", lambda *_: (200, {"head_seq": 0, "turns": []}))
    monkeypatch.setattr(svc, "_conversation_turn_register", lambda *_: (201, {"ok": True}))

    def fake_call(*args):
        seen["tool_name"] = args[5]
        return "hi", {"id": "c1", "input": {"body": "hi"}}, {"role": "assistant"}

    monkeypatch.setattr(svc, "_call_openai", fake_call)
    assert svc._api_execute({"id": "p", "kind": "openai", "api_base_url": "https://x", "api_model": "m"},
                            "prompt", run) == ("started_ok", None)
    expected = ["read_chat_history", "read_help", "run_command", "send_chat_reply"]
    if not offered:
        expected.remove("run_command")
    assert [t["name"] for t in seen["tool_name"]] == expected


# ── the CLI mention ──────────────────────────────────────────────────────────

def _mention(command_execution, source_access="read_write", command_access=None):
    from flowgate.ai.prompt import invoke_mention as invoke_mention_service

    return invoke_mention_service.build_conversation_mention(
        doc_id=CHAT_DOC, project=PROJECT, module="v02", group_name=GROUP, raw_token="raw-run-token",
        token_id="tok_1", api_base_url="http://127.0.0.1:8089/flowgate/api/v1/",
        source_access=source_access, command_execution=command_execution,
        command_access=command_access,
    )


def test_cli_mention_section_only_for_a_live_run(env):
    integration.register()
    live = _mention(True)
    assert "## Command execution" in live
    assert "POST http://127.0.0.1:8089/flowgate/api/v1/chat-commands" in live
    assert "Authorization: Bearer raw-run-token" in live
    assert "## Command execution" not in _mention(False)
    chat_run_hooks.clear()
    fallback = _mention(True)
    assert "## Command execution" in fallback  # Existing command-service fallback.
    assert "Card document read and edit" not in fallback


@pytest.mark.parametrize("source_access", ["read", None])
@pytest.mark.parametrize("registered", [True, False])
def test_read_only_mention_never_offers_commands(env, source_access, registered):
    if registered:
        integration.register()
    text = _mention(True, source_access=source_access)
    assert "## Command execution" not in text and "/chat-commands" not in text
    assert text.count("## 현재 모드") == 1
    assert "## 현재 모드\n---\n읽기\n" in text
    assert "chat_command_execute_mode_denied" not in text


def test_read_only_mention_keeps_the_other_chat_tool_sections(env):
    """Hiding run_command must not hide the reading-mode tools (graph read, attachment
    request, card document read) -- the 0032 / chat.0017 contract."""
    integration.register()
    reader = _mention(True, source_access="read")
    writer = _mention(True)
    for marker in ["/canvas", "/runs/current", "/attachment-requests", "/documents/{doc_id}", "/ai-options"]:
        assert marker in reader and marker in writer
    assert "/help/items/documents/edit" not in reader
    assert "/help/items/documents/edit" in writer
    assert "/revisions" not in reader and "place_flow_cards" not in reader
    assert "## Command execution" in writer and "## Command execution" not in reader


@pytest.mark.parametrize("registered", [True, False])
def test_execute_mention_offers_commands_without_write(env, registered):
    """an execute token is told how to run commands and that it may
    not change source; it is never offered the edit-mode commit message."""
    if registered:
        integration.register()
    text = _mention(True, source_access="read", command_access="execute")
    assert "## Command execution" in text and "/chat-commands" in text
    assert text.count("## 현재 모드") == 1
    assert "## 현재 모드\n---\n실행\n" in text
    assert "chat_command_execute_mode_denied" in text
    assert "소스·문서 수정은 불가합니다." in text
    assert "commit_message" not in text
    # command_access is honoured only on a read token (never a damaged combination).
    invalid = _mention(True, source_access=None, command_access="execute")
    assert invalid.count("## 현재 모드") == 1
    assert "## 현재 모드\n---\n읽기\n" in invalid
    assert "chat_command_execute_mode_denied" not in invalid
    assert "## Command execution" not in invalid and "/chat-commands" not in invalid


def test_start_hook_offers_an_execute_run_the_limited_command_tool(env):
    integration.register()
    run = make_run(run_id="aiv_exec", source_root=env["root"], capability=False, register=False,
                   source_access="read", command_access="execute")
    chat_run_hooks.chat_run_start(run)
    assert run["chat_command_capability"] is True and run["chat_command_access"] == "execute"
    tool = next(t for t in chat_run_hooks.chat_tools(run) if t["name"] == "run_command")
    assert "execute mode" in tool["description"] and "execute mode" in tool["prompt_hint"]
    writer = make_run(run_id="aiv_writer2", source_root=env["root"], capability=False, register=False)
    chat_run_hooks.chat_run_start(writer)
    assert writer["chat_command_access"] == "edit"
    tool = next(t for t in chat_run_hooks.chat_tools(writer) if t["name"] == "run_command")
    assert "execute mode" not in tool["description"]


def test_start_hook_withholds_the_capability_from_a_read_only_run(env):
    integration.register()
    run = make_run(run_id="aiv_reader", source_root=env["root"], capability=False, register=False,
                   source_access="read")
    chat_run_hooks.chat_run_start(run)
    assert run["chat_command_capability"] is False
    assert "run_command" not in [t["name"] for t in chat_run_hooks.chat_tools(run)]
    with pytest.raises(c.ConversationError) as exc:
        commands.create_request(run, {"program": "git", "args": ["status"]})
    assert exc.value.code == "chat_command_capability_required"
    writer = make_run(run_id="aiv_writer", source_root=env["root"], capability=False, register=False)
    chat_run_hooks.chat_run_start(writer)
    assert writer["chat_command_capability"] is True
    assert "run_command" in [t["name"] for t in chat_run_hooks.chat_tools(writer)]


# ── chat settings: the command policy ────────────────────────────────────────

def test_command_policy_is_a_chat_setting(env):
    from flowgate.interaction.chat.runtime import settings as css

    assert css.resolve_command_policy(USER) == "user_approval"
    css.save_chat_settings(USER, {"command_policy": "always_approve"})
    assert css.resolve_command_policy(USER) == "always_approve"
    settings, is_default = css.resolve_chat_settings(USER)
    assert settings["command_policy"] == "always_approve" and is_default is True
    with pytest.raises(css.ChatSettingsError):
        css.validate_patch({"command_policy": "sometimes"})
    response = css.settings_response(USER)
    assert response["settings"]["command_policy"] == "always_approve"
    assert response["domain"]["command_policy"] == ["always_approve", "user_approval", "reject"]


# ── HTTP routes ──────────────────────────────────────────────────────────────

def _client(user):
    app = FastAPI()
    app.include_router(routes.router, prefix="/flowgate/api/v1")
    app.dependency_overrides[routes.get_current_user] = lambda: user
    return TestClient(app)


def test_cli_routes_with_the_run_token(env, monkeypatch):
    run = make_run(source_root=env["root"])
    token = {"token_id": run["current_token_id"], "ai_run_id": RUN_ID, "project": PROJECT, "group_id": GROUP}
    monkeypatch.setattr(legacy_adapter, "verify_token", lambda raw: dict(token) if raw == "good" else (_ for _ in ()).throw(Exception("bad")))
    client = _client({"user_id": USER})
    res = client.post("/flowgate/api/v1/chat-commands", json={"program": "git", "args": ["status"], "wait_seconds": 0},
                      headers={"Authorization": "Bearer good"})
    assert res.status_code == 200 and res.json()["terminal"] is False
    rid = res.json()["request"]["request_id"]
    for headers in ({}, {"Authorization": "Bearer bad"}):
        denied = client.post("/flowgate/api/v1/chat-commands", json={"program": "git"}, headers=headers)
        assert denied.status_code == 403 and denied.json() == {
            "ok": False, "error": {"code": "chat_command_forbidden", "message": denied.json()["error"]["message"]}}
    bad_input = client.post("/flowgate/api/v1/chat-commands", json={"program": "bash"},
                            headers={"Authorization": "Bearer good"})
    assert bad_input.status_code == 422 and bad_input.json()["error"]["code"] == "chat_command_program_denied"
    commands.decide(rid, {"user_id": USER}, "reject")
    done = client.get(f"/flowgate/api/v1/chat-commands/{rid}?wait=not-a-number", headers={"Authorization": "Bearer good"})
    assert done.status_code == 200 and done.json()["terminal"] is True
    assert done.json()["result"]["rejected_by"] == "user"
    missing = client.get("/flowgate/api/v1/chat-commands/ccr_none?wait=0", headers={"Authorization": "Bearer good"})
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "chat_command_not_found"


def test_decision_route_contract(env):
    run = make_run(source_root=env["root"])
    row = commands.create_request(run, {"program": "git"})
    rid = row["request_id"]
    owner, stranger = _client({"user_id": USER}), _client({"user_id": OTHER_USER})
    res = stranger.post(f"/flowgate/api/v1/chat-commands/{rid}/decision", json={"decision": "approve"})
    assert res.status_code == 403 and res.json()["error"]["code"] == "chat_command_decision_forbidden"
    res = owner.post(f"/flowgate/api/v1/chat-commands/{rid}/decision", json={"decision": "approve", "group_id": GROUP})
    assert res.status_code == 422 and res.json()["error"]["code"] == "chat_command_invalid_decision"
    res = owner.post(f"/flowgate/api/v1/chat-commands/{rid}/decision", json={"decision": "approve"})
    assert res.status_code == 200 and res.json()["ok"] is True
    assert res.json()["request"]["status"] in ("approved", "running", "succeeded")
    again = owner.post(f"/flowgate/api/v1/chat-commands/{rid}/decision", json={"decision": "approve"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "chat_command_already_decided"
    res = owner.post("/flowgate/api/v1/chat-commands/ccr_none/decision", json={"decision": "approve"})
    assert res.status_code == 404 and res.json()["error"]["code"] == "chat_command_not_found"
    assert wait_until(lambda: repo.get_command(rid)["status"] == c.SUCCEEDED)


def test_activity_and_diff_routes(env, monkeypatch):
    integration.register()
    monkeypatch.setattr(legacy_adapter, "has_permission", lambda user, perm, project: True)
    run = make_run(source_root=env["root"])
    chat_run_hooks.chat_run_start(run)
    chat_run_hooks.chat_run_prepare(run)
    commands.create_request(run, {"program": "git"})
    with legacy_adapter.source_ledger().recording({"ai_run_id": RUN_ID}, env["root"], ["keep.txt"]):
        (env["root"] / "keep.txt").write_text("one\ntwo\nthree\n", encoding="utf-8")
    chat_run_hooks.chat_run_finalize(run)
    client = _client({"user_id": USER})
    body = client.get(f"/flowgate/api/v1/chat-activity/{CHAT_DOC}").json()
    assert body["ok"] is True and len(body["commands"]) == 1 and len(body["changes"]) == 1
    assert body["commands"][0]["status"] == "cancelled"
    diff = client.get(f"/flowgate/api/v1/chat-activity/{CHAT_DOC}/runs/{RUN_ID}/diff?path=keep.txt")
    assert diff.status_code == 200 and diff.json()["data"]["status"] == "M"
    missing = client.get(f"/flowgate/api/v1/chat-activity/{CHAT_DOC}/runs/aiv_none/diff?path=keep.txt")
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "chat_run_change_not_found"
    nodoc = client.get("/flowgate/api/v1/chat-activity/fgp.v02.0001.0042-CH")
    assert nodoc.status_code == 404 and nodoc.json()["error"]["code"] == "chat_document_not_found"
    monkeypatch.setattr(legacy_adapter, "has_permission", lambda user, perm, project: False)
    denied = client.get(f"/flowgate/api/v1/chat-activity/{CHAT_DOC}")
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "forbidden"


def test_route_handlers_are_plain_functions():
    for route in routes.router.routes:
        assert not inspect.iscoroutinefunction(route.endpoint), route.path
