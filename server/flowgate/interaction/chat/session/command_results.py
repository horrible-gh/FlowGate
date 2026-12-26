"""Chat command requests: the ``run_command`` tool text, request views and the AI result.

Split out of ``commands``; ``commands`` re-exports every name defined here.
"""
from __future__ import annotations

import json
from typing import Optional

from flowgate.interaction.chat.session import command_policy as policy
from flowgate.interaction.chat.session import contracts as c
from flowgate.interaction.chat.session import backends

TOOL_NAME = "run_command"
TOOL_DESCRIPTION = (
    "Run one local command (tests, build/lint/typecheck, git status/diff/log/add/commit, ...) in "
    "this conversation's group worktree and get its exit_code/stdout/stderr back. Give the "
    "program and its arguments separately: no shell, no pipes/redirection/&&, no inline "
    "`python -c`/`node -e`. `cwd` is relative to the worktree root (default '.'). The user's "
    "command policy decides whether it runs immediately, waits for their approval, or is "
    "refused; a refusal or an expired approval comes back as a result so you can continue. "
    "Use this instead of saying you cannot run tests or git commands."
)
TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "program": {"type": "string", "description": "Executable name only, e.g. pytest, git, npm"},
        "args": {"type": "array", "items": {"type": "string"}, "maxItems": policy.ARGS_MAX},
        "cwd": {"type": "string", "description": "Worktree-relative directory, default '.'"},
        "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": policy.TIMEOUT_MAX_SEC},
    },
    "required": ["program"],
    "additionalProperties": False,
}
TOOL_PROMPT_HINT = (
    "When the work needs a test, build or git command, call `run_command`; its result (or the "
    "user's refusal) comes back here and you continue from it."
)

_TRUNCATION_NOTE = "Only the end of the output is included; the full output is shown to the user."
_RESULT_BUILD_ATTEMPTS = 4


# ── views ────────────────────────────────────────────────────────────────────

def _rejected_by(row: dict) -> Optional[str]:
    if row.get("status") != c.REJECTED:
        return None
    return c.DECIDED_BY_POLICY if row.get("decision_source") == c.DECIDED_BY_POLICY else c.DECIDED_BY_USER


def public(row: dict) -> dict:
    """The browser / CLI view of one request (the full stored tails, redacted)."""
    args = list(row.get("args") or [])
    _category, high_impact = policy.classify(row["program"], args)
    return {
        "request_id": row["request_id"], "ai_run_id": row["ai_run_id"], "doc_id": row["doc_id"],
        "project_id": row["project_id"], "group_id": row["group_id"],
        "program": row["program"], "args": args, "command": policy.display(row["program"], args),
        "cwd": row["cwd_relative"], "timeout_seconds": row["timeout_seconds"],
        "category": row["category"], "high_impact": high_impact, "policy": row["policy"],
        "provider_name": row.get("provider_name"), "status": row["status"],
        "decision_source": row.get("decision_source"), "rejected_by": _rejected_by(row),
        "decided_by": row.get("decided_by"), "decided_at": row.get("decided_at"),
        "started_at": row.get("started_at"), "finished_at": row.get("finished_at"),
        "duration_ms": row.get("duration_ms"), "exit_code": row.get("exit_code"),
        "timed_out": bool(row.get("timed_out")),
        "stdout_tail": backends.redact(row.get("stdout_tail")),
        "stderr_tail": backends.redact(row.get("stderr_tail")),
        "stdout_truncated": bool(row.get("stdout_truncated")),
        "stderr_truncated": bool(row.get("stderr_truncated")),
        "error_code": row.get("error_code"),
        "created_at": row.get("created_at"), "updated_at": row.get("updated_at"),
        "anchor_seq": row.get("anchor_seq"), "anchor_position": row.get("anchor_position"),
        "anchor_state": row.get("anchor_state"),
    }


_STATUS_MESSAGES = {
    c.SUCCEEDED: "The command ran and exited with code 0.",
    c.TIMED_OUT: "The command was killed after reaching its timeout.",
    c.PENDING_APPROVAL: "Waiting for the user's approval.",
    c.APPROVED: "Approved; starting.",
    c.RUNNING: "Running.",
}
_CANCEL_MESSAGES = {
    c.REASON_CANCELLED_BY_USER: "The user cancelled this command before it completed.",
    c.REASON_APPROVAL_WAIT_EXPIRED: (
        "The user did not decide within the approval wait limit, so the request was withdrawn and "
        "nothing was run. You may request it again."
    ),
    c.REASON_RUN_BUDGET_EXHAUSTED: (
        "This AI run's remaining time was not enough to wait for or finish the command, so it was "
        "cancelled."
    ),
    c.REASON_RUN_FINISHED: "The AI run finished before the command completed, so it was cancelled.",
    c.REASON_RUN_CANCELLED: "The AI run was cancelled, so the command was cancelled.",
    c.REASON_MODE_CHANGED: "The user changed the chat mode, which no longer allows this command, so it was cancelled.",
    c.REASON_SERVER_RESTARTED: "The server restarted before the command completed, so it was cancelled.",
}


def _message(row: dict) -> str:
    status = row["status"]
    if status == c.REJECTED:
        if _rejected_by(row) == c.DECIDED_BY_POLICY:
            return "The user's command policy refuses command execution; nothing was run."
        return "The user rejected this command; nothing was run."
    if status == c.CANCELLED:
        return _CANCEL_MESSAGES.get(row.get("error_code"), "The command was cancelled before it completed.")
    if status == c.FAILED:
        if row.get("exit_code") is not None:
            return f"The command ran and failed with exit code {row['exit_code']}."
        return "The command could not be started."
    return _STATUS_MESSAGES.get(status, status)


def _json_len(value) -> int:
    return len(json.dumps(value, ensure_ascii=False))


def _clip_text(text: str, limit: int) -> tuple[str, bool]:
    """Longest prefix whose JSON-escaped form (without quotes) fits ``limit``."""
    if _json_len(text) - 2 <= limit:
        return text, False
    low, high = 0, min(len(text), limit)
    while low < high:
        mid = (low + high + 1) // 2
        if _json_len(text[:mid]) - 2 <= limit:
            low = mid
        else:
            high = mid - 1
    return text[:low], True


def _clip_args(args: list[str], limit: int) -> tuple[list[str], bool]:
    """Leading args whose serialized list fits ``limit`` (the last one may be cut)."""
    if _json_len(args) <= limit:
        return list(args), False
    kept: list[str] = []
    for arg in args:
        if _json_len([*kept, arg]) <= limit:
            kept.append(arg)
            continue
        room = limit - _json_len([*kept, ""])
        if room > 0:
            part, _ = _clip_text(str(arg), room)
            if part:
                kept.append(part)
        break
    return kept, True


def _allocate_streams(out: str, err: str, budget: int) -> tuple[str, str]:
    """Tails of both streams within one shared budget (rule 2)."""
    budget = max(0, int(budget))
    half = budget // 2

    def tail(text: str, size: int) -> str:
        return text[-size:] if size > 0 else ""

    if len(out) <= half and len(err) <= half:
        return out, err
    if len(out) <= half:
        return out, tail(err, budget - len(out))
    if len(err) <= half:
        return tail(out, budget - len(err)), err
    return tail(out, half), tail(err, budget - half)


def ai_result(row: dict) -> dict:
    """What the model gets back, built to fit ``AI_RESULT_MAX_CHARS`` serialized.

    Item order is the serialization order; ``stdout``/``stderr`` come last. The whole
    ``json.dumps(result, ensure_ascii=False)`` stays within the API worker's tool-result
    cap so its safety-net cut never breaks this JSON.
    """
    args = [str(a) for a in (row.get("args") or [])]
    limit = c.RESULT_META_FIELD_CHARS
    program, cut_program = _clip_text(str(row.get("program") or ""), limit)
    command, cut_command = _clip_text(policy.display(str(row.get("program") or ""), args), limit)
    shown_args, cut_args = _clip_args(args, limit)
    cwd, cut_cwd = _clip_text(str(row.get("cwd_relative") or ""), limit)
    full_out = backends.redact(row.get("stdout_tail")) or ""
    full_err = backends.redact(row.get("stderr_tail")) or ""
    status = row["status"]
    rejected_by = _rejected_by(row)

    def build(stream_budget: int) -> dict:
        out, err = _allocate_streams(full_out, full_err, stream_budget)
        out_cut = len(out) < len(full_out) or bool(row.get("stdout_truncated"))
        err_cut = len(err) < len(full_err) or bool(row.get("stderr_truncated"))
        message = _message(row)
        if out_cut or err_cut:
            message = f"{message} {_TRUNCATION_NOTE}"
        message, cut_message = _clip_text(message, limit)
        result: dict = {
            "ok": True,
            "request_id": row["request_id"],
            "status": status,
            "error_code": row.get("error_code"),
            "rejected": status == c.REJECTED,
        }
        if rejected_by is not None:
            result["rejected_by"] = rejected_by
        result.update({
            "cancelled": status == c.CANCELLED,
            "exit_code": row.get("exit_code"),
            "timed_out": bool(row.get("timed_out")),
            "duration_ms": row.get("duration_ms"),
            "message": message,
            "stdout_truncated": out_cut,
            "stderr_truncated": err_cut,
            "meta_truncated": bool(cut_program or cut_command or cut_args or cut_cwd or cut_message),
            "program": program,
            "command": command,
            "args": shown_args,
            "cwd": cwd,
            "stdout": out,
            "stderr": err,
        })
        return result

    budget = c.RESULT_STREAMS_TOTAL_CHARS
    result = build(budget)
    for _ in range(_RESULT_BUILD_ATTEMPTS):
        over = _json_len(result) - c.AI_RESULT_MAX_CHARS
        if over <= 0:
            return result
        budget = max(0, budget - over)
        result = build(budget)
    if _json_len(result) > c.AI_RESULT_MAX_CHARS:
        result = build(0)
    return result


def error_result(code: str, message: str) -> dict:
    """Error-shaped tool result, held to the same caps as ``ai_result``.

    Input errors may echo what the model sent (an unknown field name, a program), so the
    code and message are clipped like meta fields and the whole serialized result stays
    within ``AI_RESULT_MAX_CHARS``; the worker's safety-net cut never breaks this JSON.
    """
    limit = c.RESULT_META_FIELD_CHARS
    code_text, cut_code = _clip_text(str(code or ""), limit)
    text, cut_message = _clip_text(str(message or ""), limit)
    result = {"ok": False, "op": TOOL_NAME, "error": {"code": code_text, "message": text},
              "meta_truncated": bool(cut_code or cut_message)}
    if _json_len(result) > c.AI_RESULT_MAX_CHARS:
        result["error"]["message"] = ""
    return result


def cli_wait_seconds(value: object) -> float:
    """CLI long-poll request value: default when missing / negative / not a number, capped."""
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            return float(c.CLI_WAIT_DEFAULT_SEC)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or value < 0:
        return float(c.CLI_WAIT_DEFAULT_SEC)
    return float(min(value, c.CLI_WAIT_MAX_SEC))


def cli_payload(row: dict) -> dict:
    """CLI response: request view, terminal flag and (when terminal) the AI result."""
    terminal = row["status"] in c.TERMINAL_STATUSES
    return {"ok": True, "request": public(row), "terminal": terminal,
            "result": ai_result(row) if terminal else None}


def cli_mention_section(api_base: str, raw_token: str) -> str:
    """How a CLI chat worker runs commands through FlowGate (added to the chat mention)."""
    lines = [
        "## Command execution",
        "---",
        "Run tests, builds, linters and git commands for this conversation through FlowGate so",
        "they execute in this group's worktree under the user's command policy (run at once,",
        "wait for the user's approval, or refuse). API tool-calling runs use the `run_command`",
        "tool instead of this endpoint.",
        "",
        f"POST {api_base}/chat-commands",
        f"Authorization: Bearer {raw_token}",
        "",
        '{"program": "pytest", "args": ["-q", "server/tests/test_x.py"], "cwd": ".",',
        ' "timeout_seconds": 300, "wait_seconds": 60}',
        "",
        "program is the executable name only and args are separate strings: no shell, no",
        "pipes/redirection/&&, no inline `python -c` / `node -e`. cwd is relative to the worktree.",
        "When the response has terminal=false (waiting for approval, or still running), keep",
        f"calling GET {api_base}/chat-commands/<request_id>?wait=60 with the same Authorization until",
        "terminal=true. result carries status, error_code, exit_code, stdout, stderr, timed_out,",
        "rejected and rejected_by. A rejected command was not run: do not resend it unchanged;",
        "continue with what you have and say so in your reply. Running commands does not consume",
        "this token, so finish the commands you need before you submit your turn.",
    ]
    return "\n".join(lines)
