"""What a provider CLI is given on stdin and how its last message is read back.

Moved out of ``cli`` unchanged; ``cli`` re-exports every name, so ``cli.<name>`` and
``from flowgate.ai.invoke.engine.providers.cli import <name>`` keep working.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

from flowgate.workspace.project.settings.command_template import no_mask

from flowgate.ai.invoke.engine import oracle
from flowgate.ai.invoke.engine.runtime import OUTPUT_TAIL_BYTES


def _cli_stdin(kind: str, prompt: str) -> str:
    if kind == "gemini":
        return json.dumps({"event": "user", "message": {"content": prompt}}) + "\n"
    return prompt


def _agy_result(stdout_text: str) -> tuple[Optional[str], Optional[str]]:
    """Read the last terminal event from the agy NDJSON stream."""
    for line in reversed(stdout_text.splitlines()):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("event") != "result":
            continue
        result = event.get("result")
        if not isinstance(result, dict):
            break
        status = result.get("status")
        if status == "SUCCESS":
            response = result.get("response")
            if isinstance(response, str):
                return response.strip() or None, None
            break
        error = result.get("error")
        if isinstance(error, str) and error.strip():
            return None, error.strip()
        return None, f"agy result status: {status or 'unknown'}"
    return None, "agy stream ended without a valid result"


def _agy_exit(stdout_text: str, stderr_text: str, exit_code: Optional[int]) -> tuple[Optional[int], str]:
    _, error = _agy_result(stdout_text)
    if error:
        stderr_text = "\n".join(part for part in (stderr_text, error) if part)
        if exit_code == 0:
            exit_code = 1
    return exit_code, stderr_text


def _copilot_last_message(stdout_text: str) -> Optional[str]:
    """Last assistant text from copilot's `--output-format=json` event stream.

    The stream is NDJSON — one event object per line, no blank lines anywhere — so the
    blank-line block splitter below returns the WHOLE dump as a single "message" and the
    operator sees MCP server status logs where the answer should be (the discussion, 0295
    ). The answer lives in the last `assistant.message` event's `data.content`;
    `assistant.message_delta` carries the same text in fragments and `result` carries no
    text at all, so neither is a usable substitute.

    Returns None when nothing parses, leaving the caller on its block-splitting fallback —
    a copilot run that failed before emitting any event still has stderr/plain output worth
    showing.
    """
    message: Optional[str] = None
    for line in stdout_text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except Exception:
            continue
        if not isinstance(event, dict) or event.get("type") != "assistant.message":
            continue
        data = event.get("data")
        if not isinstance(data, dict):
            continue
        content = data.get("content")
        if isinstance(content, str) and content.strip():
            message = content.strip()
    return message


def _recover_cli_last_message(run: dict, kind: str, stdout_text: str, last_message_file: Path,
                              mask=no_mask) -> None:
    """A run keeps the tail of its last message (front truncated to LAST_MESSAGE_MAX_BYTES).

    ``mask`` is applied to the recovered message too: codex's last_message.txt is read
    here, apart from the already-masked stdout."""
    message = _cli_last_message(kind, stdout_text, last_message_file)
    if message:
        message = mask(message)
    run["last_message"] = oracle._truncate_front(message)
    run["last_message_received"] = bool(message)


def _cli_last_message(kind: str, stdout_text: str, last_message_file: Path) -> Optional[str]:
    """Per-kind last-message recovery (hive providers.py rule table, rules only):
    claude = full stdout trimmed / codex = --output-last-message file /
    copilot = last `assistant.message` event / custom = last non-blank block of the tail.
    Untruncated; storing it is the caller's concern."""
    message: Optional[str] = None
    if kind == "claude":
        message = stdout_text.strip() or None
    elif kind == "codex":
        try:
            if last_message_file.is_file():
                message = last_message_file.read_text(encoding="utf-8", errors="replace").strip() or None
        except Exception:
            message = None
    elif kind == "copilot":
        message = _copilot_last_message(stdout_text)
    elif kind == "gemini":
        message, _ = _agy_result(stdout_text)
    if message is None and kind not in ("claude", "codex", "gemini"):
        tail = stdout_text[-OUTPUT_TAIL_BYTES:]
        blocks = [b.strip() for b in re.split(r"\n\s*\n", tail) if b.strip()]
        message = blocks[-1] if blocks else None
    return message


def _cli_title_output(kind: str, stdout_text: str, last_message_file: Path) -> Optional[str]:
    """What a request that marks its answer reads (a chat title, a commit message): the last message where
    the kind marks it, else the whole stdout.

    The answer is found by its mark, and the last block alone would lose it when the CLI prints its own
    line after a blank one, or when the answer has a blank line itself."""
    if kind in ("claude", "codex", "gemini") or (kind == "copilot" and _copilot_last_message(stdout_text)):
        return _cli_last_message(kind, stdout_text, last_message_file)
    return stdout_text.strip() or None
