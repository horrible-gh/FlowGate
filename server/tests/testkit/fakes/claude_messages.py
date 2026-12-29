"""A model server on a free local port that keeps the rules of Claude's Messages API.

It answers 400, as the real API does, to a request that breaks one of the rules below, and otherwise plays the next
scripted answer. With it the Claude calls of ``api_loop`` go through the real adapter and over HTTP:

    claude_messages.answers(call("read_chat_history", {"before_seq": 2}, "a"))   # one model turn
    api_loop.execute(scope="chat", provider="claude")
    claude_messages.requests    # the bodies it was sent
    claude_messages.refusals    # why it answered 400, one text per refused request

Checked: a system message with content is never the first and only follows a user turn at the end of one; every
``tool_use`` is answered by the next user turn and no other result is in it; content parts have a known shape and an
image is readable base64 of a known type.
"""
from __future__ import annotations

import base64
import binascii
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional

import pytest

IMAGE_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp")


def _part_problem(part: dict) -> Optional[str]:
    kind = part.get("type")
    if kind == "text":
        return None if part.get("text") else "text content blocks must be non-empty"
    if kind == "image":
        source = part.get("source") or {}
        if source.get("type") != "base64" or source.get("media_type") not in IMAGE_TYPES:
            return "image source is not supported"
        try:
            return None if base64.b64decode(source.get("data") or "", validate=True) else "image is empty"
        except binascii.Error:
            return "image data is not base64"
    if kind == "tool_use":
        return None if part.get("id") and part.get("name") else "tool_use needs an id and a name"
    if kind == "tool_result":
        content = part.get("content")
        inner = content if isinstance(content, list) else []
        if any(item.get("type") not in ("text", "image") for item in inner):
            return "a tool_result holds text and images only"
        return next(filter(None, map(_part_problem, inner)), None)
    return f"unknown content type {kind!r}"


def _turns(messages: list) -> list[tuple[str, list]]:
    """``(role, content parts)`` with consecutive messages of one role taken as one turn."""
    turns: list[tuple[str, list]] = []
    for message in messages:
        content = message.get("content")
        parts = [{"type": "text", "text": content}] if isinstance(content, str) else list(content or [])
        if turns and turns[-1][0] == message.get("role"):
            turns[-1][1].extend(parts)
        else:
            turns.append((message.get("role"), parts))
    return turns


def request_problem(body: dict) -> Optional[str]:
    """Which rule the request breaks, or None."""
    if not body.get("model") or not body.get("max_tokens") or not body.get("messages"):
        return "model, max_tokens and messages are required"
    turns = _turns(body["messages"])
    asked: set = set()
    for index, (role, parts) in enumerate(turns):
        if role not in ("user", "assistant", "system"):
            return f"unexpected role {role!r}"
        if role == "system":
            if index == 0:
                return "a system message cannot be the first message; use the top-level system parameter"
            if turns[index - 1][0] != "user" or (index + 1 < len(turns) and turns[index + 1][0] != "assistant"):
                return "a system message must follow a user turn and precede an assistant turn"
        problem = next(filter(None, map(_part_problem, parts)), None)
        if problem:
            return f"messages.{index}: {problem}"
        answered = {part["tool_use_id"] for part in parts if part["type"] == "tool_result"}
        if answered != asked:
            return "each tool_use needs a tool_result in the next user turn, and each tool_result its tool_use"
        asked = {part["id"] for part in parts if part["type"] == "tool_use"}
    return None


class ClaudeMessages:
    def __init__(self):
        self.requests: list[dict] = []
        self.refusals: list[str] = []
        self._answers: list[list] = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                status, payload = owner._answer(self.path, self.headers, body)
                data = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, args=(0.02,), daemon=True)
        self._thread.start()
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"

    def answers(self, *calls: dict) -> "ClaudeMessages":
        """Queue one model turn that calls these tools."""
        self._answers.append([{"type": "tool_use", **item} for item in calls])
        return self

    def _answer(self, path, headers, body) -> tuple[int, dict]:
        self.requests.append(body)
        problem = request_problem(body)
        if path != "/v1/messages" or not headers.get("x-api-key") or not headers.get("anthropic-version"):
            problem = "wrong address or headers"
        elif problem is None and not self._answers:
            problem = "the test scripted no further answer"
        if problem:
            self.refusals.append(problem)
            return 400, {"type": "error", "error": {"type": "invalid_request_error", "message": problem}}
        return 200, {"id": "msg_test", "type": "message", "role": "assistant", "model": body["model"],
                     "content": self._answers.pop(0), "stop_reason": "tool_use",
                     "usage": {"input_tokens": 1, "output_tokens": 1}}

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(5)


@pytest.fixture
def claude_messages(api_loop):
    """The server; the Claude calls of ``api_loop`` go to it until the end of the test."""
    server = ClaudeMessages()
    api_loop.claude_url = server.url
    yield server
    server.close()
