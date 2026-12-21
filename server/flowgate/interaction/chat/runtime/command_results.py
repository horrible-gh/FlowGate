"""Chat command requests: the browser / CLI view of a request and the result handed to the model.

Split out of ``command``; ``command`` re-exports every name defined here.
"""
from __future__ import annotations

from flowgate.interaction.chat.runtime import command_policy as policy
from flowgate.delivery.report.self_check.service import _redact

# What one result hands back to the model per stream. The durable row keeps 64 KiB.
RESULT_STREAM_CHARS = 12000


def public(row: dict) -> dict:
    """The browser/CLI view of one request."""
    args = list(row.get("args") or [])
    _category, high_impact = policy.classify(row["program"], args)
    return {
        "request_id": row["request_id"], "ai_run_id": row["ai_run_id"], "doc_id": row["doc_id"],
        "project_id": row["project_id"], "group_id": row["group_id"],
        "program": row["program"], "args": args, "command": policy.display(row["program"], args),
        "cwd": row["cwd_relative"], "timeout_seconds": row["timeout_seconds"],
        "category": row["category"], "high_impact": high_impact, "policy": row["policy"],
        "provider_name": row.get("provider_name"), "status": row["status"],
        "decision_source": row.get("decision_source"), "decided_by": row.get("decided_by"),
        "decided_at": row.get("decided_at"), "started_at": row.get("started_at"),
        "finished_at": row.get("finished_at"), "duration_ms": row.get("duration_ms"),
        "exit_code": row.get("exit_code"), "timed_out": bool(row.get("timed_out")),
        "stdout_tail": _redact(row.get("stdout_tail")), "stderr_tail": _redact(row.get("stderr_tail")),
        "error_code": row.get("error_code"), "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        # where the row sits in the conversation, decided by the server.
        "anchor_seq": row.get("anchor_seq"), "anchor_position": row.get("anchor_position"),
        "anchor_state": row.get("anchor_state"),
    }


def ai_result(row: dict) -> dict:
    """What the model gets back: enough to judge success, failure or refusal."""
    args = list(row.get("args") or [])
    status = row["status"]
    rejected = status == "rejected"
    rejected_by = None
    if rejected:
        rejected_by = "policy" if row.get("decision_source") == "policy" else "user"
    stdout = _redact(row.get("stdout_tail")) or ""
    stderr = _redact(row.get("stderr_tail")) or ""
    messages = {
        "succeeded": "The command ran and exited with code 0.",
        "failed": "The command ran and failed." if row.get("exit_code") is not None
                  else "The command could not be started.",
        "timed_out": "The command was killed after reaching its timeout.",
        "cancelled": "The command was cancelled before it completed.",
        "rejected": ("The user's command policy refuses command execution; nothing was run."
                     if rejected_by == "policy" else "The user rejected this command; nothing was run."),
        "pending_approval": "Waiting for the user's approval.",
        "approved": "Approved; starting.",
        "running": "Running.",
    }
    return {
        "ok": True,
        "request_id": row["request_id"],
        "command": policy.display(row["program"], args),
        "program": row["program"], "args": args, "cwd": row["cwd_relative"],
        "status": status, "exit_code": row.get("exit_code"),
        "timed_out": bool(row.get("timed_out")), "rejected": rejected, "rejected_by": rejected_by,
        "cancelled": status == "cancelled", "duration_ms": row.get("duration_ms"),
        "stdout": stdout[-RESULT_STREAM_CHARS:], "stdout_truncated": len(stdout) > RESULT_STREAM_CHARS,
        "stderr": stderr[-RESULT_STREAM_CHARS:], "stderr_truncated": len(stderr) > RESULT_STREAM_CHARS,
        "error_code": row.get("error_code"),
        "message": messages.get(status, status),
    }
