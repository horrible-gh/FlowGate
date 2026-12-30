"""API provider tool loop: a scripted model and scripted FlowGate answers around the real ``_api_execute``.

The loop itself always runs. Only what it reaches outside is replaced: the two model adapters and the
register calls behind the invoke service seam, the source / help / self-check tools, and FlowGate's own
HTTP address (a server on a free local port). No provider, no database and no real wait is involved.

    api_loop.model(call("read_help", {}))          # one model turn: text and / or tool calls
    api_loop.model_fails(error, then=...)          # one model call that raises
    api_loop.answer("_inbox_register", 422, {...}) # the next answer of a register call or a tool
    api_loop.http.answer(200, {...})               # the next answer of FlowGate over HTTP
    api_loop.execute(scope="new")                  # run the loop and return its result

``then`` runs inside the model call, before it answers: ``api_loop.expire`` ends the run's time and
``api_loop.signal.set`` cancels the run. Unscripted tools answer ``{"ok": true}``; an unscripted model
call fails the test. With ``claude_url`` set (``claude_messages``) the Claude adapter is the real one and
calls that server instead.
"""
from __future__ import annotations

import copy
import json
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Optional

import pytest

DOC = "prj.none.0001.0001-R"
GROUP = "prj.none.0001"
FIRST_TOKEN = "token-first"
PROVIDERS = {
    "openai": {"id": "p-openai", "kind": "openai", "api_base_url": "http://model.test/v1/", "api_model": "gpt-test"},
    "claude": {"id": "p-claude", "kind": "claude", "api_base_url": "http://claude.test", "api_model": "claude-test"},
    "glm": {"id": "p-glm", "kind": "custom", "api_base_url": "http://glm.test/v4", "api_model": "glm-test"},
}
DOCUMENT_TOOLS = ("read_document", "read_help", "create_question", "read_source_file", "search_source",
                  "run_self_check", "register_document")
SEAM_CALLS = ("_inbox_register", "_conversation_turn_register", "_workflow_decide", "_api_read_document")


def call(name: Optional[str], tool_input: Any = None, call_id: str = "c1") -> dict:
    return {"id": call_id, "name": name, "input": tool_input}


class CancelSignal:
    """The run's cancel event; ``wait`` records the delay and returns at once."""

    def __init__(self):
        self.waits: list[float] = []
        self.cancel_on_wait = False
        self._set = False

    def set(self) -> None:
        self._set = True

    def is_set(self) -> bool:
        return self._set

    def wait(self, timeout=None) -> bool:
        self.waits.append(timeout)
        self._set = self._set or self.cancel_on_wait
        return self._set


class FlowGateHttp:
    """FlowGate's own address: records every request and answers from a queue (default 200 ``{"ok": true}``), or with
    what ``forward(request)`` answers."""

    def __init__(self, forward: Optional[Callable[[dict], tuple[int, dict]]] = None):
        self.requests: list[dict] = []
        self._answers: list[tuple[int, dict]] = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def _handle(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                owner.requests.append({"method": self.command, "path": self.path,
                                       "token": (self.headers.get("Authorization") or "").removeprefix("Bearer "),
                                       "body": json.loads(raw) if raw else None})
                if forward is not None:
                    status, payload = forward(owner.requests[-1])
                else:
                    status, payload = owner._answers.pop(0) if owner._answers else (200, {"ok": True})
                data = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = _handle

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, args=(0.02,), daemon=True)
        self._thread.start()
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"

    def answer(self, status: int, payload: dict) -> None:
        self._answers.append((status, payload))

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(5)


@dataclass
class ModelTurn:
    text: Optional[str] = None
    calls: list = field(default_factory=list)
    error: Optional[BaseException] = None
    then: Optional[Callable[[], None]] = None


@dataclass
class ModelRequest:
    adapter: str
    base_url: str
    model: str
    key: str
    conversation: list
    timeout: Optional[float]
    tools: Any              # the tool names offered, or the one forced tool's name
    forced: bool
    extra: dict
    schema: Any = None      # the input schema of the one forced tool


class ApiLoop:
    def __init__(self, http: FlowGateHttp):
        self.http = http
        self.signal = CancelSignal()
        self.time_left = 1000.0
        self.key: Any = "secret-key"
        self.requests: list[ModelRequest] = []
        self.sent: list[tuple[str, Optional[str], Any]] = []    # (name, token, input) of each replaced call
        self.unscripted = 0
        self.document_tools: Any = DOCUMENT_TOOLS               # an exception here is raised instead
        self.question_item: Optional[int] = None
        self.commands_allowed = False
        self.real_texts = False                                 # True: the text tools read the stored files
        self.context: tuple[int, Any] = (200, {"head_seq": 3, "turns": [{"seq": 3, "body": "hello"}]})
        self.conflicts = (1, 0)                                 # open files, open chunks
        self.tokens: dict[str, dict] = {}
        self.target_to_end: Optional[int] = None
        self.run: dict = {}
        self.claude_url: Optional[str] = None                   # a model server the real Claude adapter calls
        self.conversation: list = []                            # the loop's own list, also after the last call
        self._turns: list[ModelTurn] = []
        self._answers: dict[str, list] = {}

    # script ------------------------------------------------------------------
    def model(self, *calls: dict, text: Optional[str] = None, then=None) -> "ApiLoop":
        self._turns.append(ModelTurn(text=text, calls=list(calls), then=then))
        return self

    def model_fails(self, error: BaseException, then=None) -> "ApiLoop":
        self._turns.append(ModelTurn(error=error, then=then))
        return self

    def answer(self, name: str, status: Any, payload: Optional[dict] = None) -> "ApiLoop":
        """Queue an answer of a register call or a tool; an exception as ``status`` is raised instead."""
        self._answers.setdefault(name, []).append(status if payload is None else (status, payload))
        return self

    def continuation_token(self, raw: str, *, scope: str = "new", doc: str = DOC) -> str:
        """Make ``raw`` a valid next-step token of the run's project and group."""
        self.tokens[raw] = {"token_id": f"id-of-{raw}", "action_scope": scope, "project": "prj",
                            "group_id": GROUP, "doc_ref": doc}
        return raw

    def expire(self) -> None:
        self.time_left = 0.0

    # run ---------------------------------------------------------------------
    def execute(self, scope: str = "new", provider: str = "openai", prompt: str = "Do the bound work.",
                **fields) -> tuple:
        from flowgate.ai.invoke.engine import worker_api

        self.run = {
            "run_id": "run-loop", "project_id": "prj", "group_id": GROUP, "doc_ref": DOC, "module": "none",
            "merge_id": 5, "action_scope": scope, "mode": "single", "docs_target": 1, "locale": "en",
            "raw_token": FIRST_TOKEN, "token_id": "id-first", "provider": {"name": "Loop AI"},
            "continuation_instruction_mode": None, "cancel_event": self.signal,
            "started_mono": time.monotonic(), "timeout_sec": 1000,
            "api_base_url": self.http.url, "_transport_api_base_resolved": self.http.url, **fields}
        connection = dict(PROVIDERS[provider])
        if self.claude_url and connection["kind"] == "claude":
            connection["api_base_url"] = self.claude_url
        return worker_api._api_execute(connection, prompt, self.run)

    # results -----------------------------------------------------------------
    def inputs(self, name: str) -> list:
        return [tool_input for sent, _token, tool_input in self.sent if sent == name]

    def tokens_of(self, name: str) -> list:
        return [token for sent, token, _input in self.sent if sent == name]

    def tool_results(self) -> list[tuple[str, str]]:
        """``(call id, text)`` of every tool result in the conversation, for both message shapes."""
        found = []
        for message in self.conversation:
            if message.get("role") == "tool":
                found.append((message["tool_call_id"], message["content"]))
            elif isinstance(message.get("content"), list):
                found += [(part["tool_use_id"], part["content"]) for part in message["content"]
                          if part.get("type") == "tool_result"]
        return found

    def result_reasons(self) -> list[tuple[str, Optional[str]]]:
        """``(call id, refusal reason)`` of every tool result; the reason is None for a success."""
        found = []
        for call_id, text in self.tool_results():
            error = json.loads(text).get("error")
            found.append((call_id, error["details"]["reason"] if error else None))
        return found

    # replaced parts ----------------------------------------------------------
    def _take(self, name: str, token: Optional[str], tool_input: Any, default: tuple) -> tuple:
        self.sent.append((name, token, copy.deepcopy(tool_input)))
        queued = self._answers.get(name)
        found = queued.pop(0) if queued else default
        if isinstance(found, BaseException):
            raise found
        return found

    def _call_model(self, adapter, base_url, model, key, conversation, timeout, tool_name, tool_desc,
                    tool_schema, force_tool=False, **extra):
        from flowgate.ai.roles.invocations import ModelResponse

        self.conversation = conversation
        tools = [spec["name"] for spec in tool_name] if isinstance(tool_name, list) else tool_name
        self.requests.append(ModelRequest(adapter, base_url, model, key, copy.deepcopy(conversation), timeout,
                                          tools, force_tool, extra, tool_schema))
        if not self._turns:
            self.unscripted += 1
            raise AssertionError("the loop called the model more often than the test scripted")
        turn = self._turns.pop(0)
        if turn.then is not None:
            turn.then()
        if turn.error is not None:
            raise turn.error
        calls = copy.deepcopy(turn.calls)
        message = {"role": "assistant", "content": turn.text, "calls": [c["id"] for c in calls]}
        return ModelResponse(turn.text, calls, message, {"model": model})

    def _call_claude(self, *args, **kwargs):
        from flowgate.ai.invoke.engine.providers import api as provider_api

        if self.claude_url:
            return provider_api._call_anthropic(*args, **kwargs)
        return self._call_model("claude", *args, **kwargs)

    def _definitions(self, run: dict) -> list[dict]:
        from flowgate.ai.source.tools import api_server
        from flowgate.workspace.question import tools as question_tools

        if isinstance(self.document_tools, BaseException):
            raise self.document_tools
        scope = (run.get("register_context") or {}).get("action") or run["action_scope"]
        schemas = {**api_server.SCHEMAS, "register_document": api_server.REGISTER_SCHEMAS[scope]}
        names = [name for name in self.document_tools
                 if self.question_item is None or name != "register_document"]
        return [{"name": name, "description": api_server.DESCRIPTIONS[name], "schema": schemas[name],
                 "completion": name == "register_document"} for name in names
                ] + question_tools.definitions(self.question_item)

    def _verify(self, raw: str) -> dict:
        if raw not in self.tokens:
            raise LookupError("unknown token")
        return dict(self.tokens[raw])

    def _secret(self, _scope, _provider_id):
        if isinstance(self.key, BaseException):
            raise self.key
        return self.key


@pytest.fixture
def api_loop(monkeypatch, request):
    """An ``ApiLoop`` whose replaced parts stay in place until the end of the test."""
    # The first store of a process connects the server's ports. Connected while the chat hooks are replaced below, they
    # would be gone with the test, for every later test of the process.
    if "store" in request.fixturenames:
        request.getfixturevalue("store")
    from flowgate.account.identity.tokens import service as token_service
    from flowgate.account.settings.ai import service as ai_settings
    from flowgate.ai.invoke import chat_run_hooks
    from flowgate.ai.invoke.engine import admission, runtime, worker_api_tools, worker_tools
    from flowgate.ai.source.tools import api_server
    from flowgate.interaction.chat.runtime import command as chat_command
    from flowgate.workspace.question import tools as question_tools

    http = FlowGateHttp()
    loop = ApiLoop(http)
    seam = runtime._svc()
    ok = (200, {"ok": True})
    monkeypatch.setattr(seam, "_call_openai", lambda *a, **k: loop._call_model("openai", *a, **k))
    monkeypatch.setattr(seam, "_call_anthropic", loop._call_claude)
    monkeypatch.setattr(seam, "_remaining_sec", lambda run: loop.time_left)
    monkeypatch.setattr(seam, "_conversation_context", lambda run, token: loop.context)
    for name in SEAM_CALLS:
        monkeypatch.setattr(seam, name, lambda run, token, data, _name=name: loop._take(_name, token, data, ok))
    for name in ("source_call", "self_check_call"):
        monkeypatch.setattr(api_server, name, lambda run, token, tool, data: loop._take(tool, token, data, ok))
    monkeypatch.setattr(api_server, "read_help", lambda run, token, data: loop._take("read_help", token, data, ok))
    monkeypatch.setattr(worker_api_tools, "_conversation_text_call",
                        lambda run, token, tool, data: worker_tools._conversation_text_call(run, token, tool, data)
                        if loop.real_texts else loop._take(tool, token, data, ok))
    monkeypatch.setattr(api_server, "definitions_for_run", loop._definitions)
    monkeypatch.setattr(api_server, "open_conflict_counts", lambda run: loop.conflicts)
    monkeypatch.setattr(question_tools, "responder_item", lambda run: loop.question_item)
    monkeypatch.setattr(chat_command, "token_allows_commands", lambda run: loop.commands_allowed)
    monkeypatch.setattr(chat_run_hooks, "_handlers", {})
    monkeypatch.setattr(token_service, "verify", loop._verify)
    monkeypatch.setattr(ai_settings, "get_provider_secret", loop._secret)
    monkeypatch.setattr(admission, "_continuation_docs_target", lambda *a, **k: loop.target_to_end)
    yield loop
    http.close()
    assert loop.unscripted == 0, "the loop called the model more often than the test scripted"
