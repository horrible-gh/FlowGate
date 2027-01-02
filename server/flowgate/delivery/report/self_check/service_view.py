"""Self-check run views: the error the service raises, the public form of a run row and its
summary, the refusal reason codes, the stop deadline and stop reason of a run, and the
read-only run lookups of a group.

Split out of ``service.py``, which imports every name here back, so
``flowgate.delivery.report.self_check.service`` still exports them. This module must not
import ``service``.
"""
from __future__ import annotations

import logging
import re
import threading

from flowgate.delivery.report.repository import tr_self_check_runs as db_runs
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.report.self_check import progress as progress
from flowgate.delivery.report.self_check import proof as proof
from flowgate.delivery.report.self_check import result as result_block
from flowgate.shared import locale as request_locale

# The logger of ``service.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.report.self_check.service")


_BEARER_RE = re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+|bearer\s+)[^\s\"']+")
_SECRET_RE = re.compile(r"(?i)\b((?:FLOWGATE_TOKEN|[A-Z0-9_]*(?:API_KEY|ACCESS_TOKEN|SECRET_KEY|PASSWORD))\s*[:=]\s*)[^\s\"']+")


class SelfCheckError(Exception):
    def __init__(self, status: int, code: str, detail: str | None = None, details: dict | None = None):
        self.status, self.code, self.detail = status, code, detail or code
        self.details = details or {}
        super().__init__(self.detail)


def _emit(row: dict | None) -> None:
    if row:
        progress.publish(row["self_check_run_id"], status=row["status"])
        git_service._emit("self_check_run_updated", row["project_id"], row["group_id"], {
            "project_id": row["project_id"], "group_id": row["group_id"],
            "tr_doc_id": row["tr_doc_id"], "self_check_run_id": row["self_check_run_id"],
            "draft": row.get("tr_doc_id") is None,
            "status": row["status"], "cancel_requested": row["cancel_requested"],
            "recovery_state": row["recovery_state"]})


def _redact(value: str | None) -> str:
    text = value or ""
    text = _BEARER_RE.sub(r"\1[REDACTED]", text)
    text = _SECRET_RE.sub(r"\1[REDACTED]", text)
    return text


def public(row: dict) -> dict:
    keep = ("self_check_run_id", "project_id", "group_id", "tr_doc_id", "status", "policy_version",
            "program", "args", "resolved_executable_name", "executable_origin", "cwd_relative",
            "timeout_seconds", "exit_code", "timed_out", "cancel_requested", "stdout_tail", "stderr_tail",
            "source_head_before", "source_head_after", "source_branch_before", "source_branch_after",
            "source_changed_during_run", "worktree_state_changed", "recovery_state", "error_code",
            "created_at", "started_at", "finished_at", "updated_at", "linked_at",
            # a Graph attempt run's basis (None for a group worktree run).
            "attempt_id", "input_commit",
            # when the request entered the queue (None for a pre-queue run).
            "enqueued_at")
    result = {key: row.get(key) for key in keep}
    result["stop_reason"] = stop_reason(row)
    result["stdout_tail"] = _redact(result["stdout_tail"])
    result["stderr_tail"] = _redact(result["stderr_tail"])
    # (D 5): the result block summary and its environment evidence. Evidence only --
    # status / exit_code / timed_out above stay the run's verdict fields.
    result["result_summary"] = result_block.loads(row.get("result_summary"))
    result["environment_evidence"] = result_block.loads(row.get("environment_evidence"))
    # (D 5): the share asked for and the processors reserved; the run's process tree
    # is limited to cpu_reservation processors (None: a run admitted before the host cap).
    result["cpu_share_requested"] = row.get("cpu_share_requested")
    result["cpu_reservation"] = row.get("cpu_reservation")
    if row.get("verify_stage_key"):
        from flowgate.delivery.report.self_check import quota as quota
        result["verification"] = quota.allowance({"stage_key": row["verify_stage_key"],
            "max_runs": row["verify_max_runs"], "run_timeout_sec": row["verify_timeout_sec"]},
            request_locale.current_locale())
    return result


_ACTIVE = ("pending", "running")


def summary(row: dict) -> dict:
    """Which run holds a Group's single run slot, for any reader of that Group (the earlier implementation,
    ). The slot is per Group, not per TR: the holder may be another TR's run
    or a draft run. No arguments and no output tails -- only what tells the run apart and
    where it is read (``group_read_path``, under the API base)."""
    rid = row["self_check_run_id"]
    draft = row.get("tr_doc_id") is None
    keep = ("project_id", "group_id", "tr_doc_id", "status", "recovery_state", "cancel_requested",
            "program", "created_at", "started_at", "updated_at", "linked_at", "attempt_id")
    return {"self_check_run_id": rid, **{key: row.get(key) for key in keep}, "draft": draft,
            "owner_kind": "draft" if draft else "tr", "group_read_path": f"/self-check/group/runs/{rid}"}


#: the reason-specific code next to a refusal's general code,
#: as ``details.reason_code`` (409 already_running / cancel_unconfirmed) or as the code of a
#: refused re-verification. Keys are ``tr_self_check_proof`` reason codes.
_REASON_CODES = {
    proof.OWNER_ALIVE: "selfcheck_owner_alive",
    proof.OWNERSHIP_UNKNOWN: "selfcheck_ownership_unknown",
    proof.OWNER_SERVER_UNPROVEN: "selfcheck_ownership_unknown",
    proof.TREE_UNPROVEN: "selfcheck_tree_unproven",
    "recovery_error": "selfcheck_tree_unproven",
}


def _already_running(run_id: str, target: dict) -> SelfCheckError:
    """``selfcheck_already_running`` with the holder's summary; ``same_owner`` = the caller's
    own TR or draft token started it. A holder of another owner (another TR, another draft
    token) adds ``reason_code: selfcheck_foreign_run`` -- the caller can read it through the
    Group route but neither read nor cancel it through its own."""
    details = {}
    try:
        row = db_runs.get_run(run_id)
    except Exception:
        _log.warning("selfcheck %s: reading the active run failed", run_id, exc_info=True)
        row = None
    if row:
        own_tr = target.get("tr_doc_id") is not None and row.get("tr_doc_id") == target.get("tr_doc_id")
        own_token = target.get("owner_token_id") is not None and row.get("owner_token_id") == target.get("owner_token_id")
        details["run"] = {**summary(row), "same_owner": bool(own_tr or own_token)}
        if not (own_tr or own_token):
            details["reason_code"] = "selfcheck_foreign_run"
    return SelfCheckError(409, "selfcheck_already_running", run_id, details=details)


def _with_baseline(row: dict, baseline_run_id: str | None) -> dict:
    """(D 5): ``public(row)`` plus, when a baseline run id is named, the baseline
    judgement against it. Read-only and advisory; a judgement that fails is reported as not
    reusable, never as a pass."""
    result = public(row)
    if baseline_run_id is None:
        return result
    from flowgate.delivery.report.self_check import baseline as baseline
    try:
        result["baseline_comparison"] = baseline.compare(row, baseline_run_id)
    except Exception:
        _log.warning("selfcheck %s: baseline comparison failed", row.get("self_check_run_id"), exc_info=True)
        result["baseline_comparison"] = {"baseline_run_id": baseline_run_id, "run_id": row.get("self_check_run_id"),
                                         "reusable": False, "reasons": [{"code": "comparison_failed"}],
                                         "comparison": None, "anchor": None, "advisory": True,
                                         "note": baseline.ADVISORY_NOTE}
    return result


def stop_deadline(row: dict):
    """Shared card/reaper deadline from the admitted timeout, never current settings."""
    from datetime import datetime, timedelta, timezone
    if not row.get("started_at"):
        return None
    try:
        started = datetime.fromisoformat(str(row["started_at"]).replace("Z", "+00:00"))
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        seconds = int(row.get("verify_timeout_sec") or row["timeout_seconds"])
        return started + timedelta(seconds=seconds + 60)
    except (ValueError, TypeError, KeyError, OverflowError):
        return None


def stop_overdue(row: dict) -> bool:
    """Retry cancelled runs at the same persisted deadline displayed by the card."""
    from datetime import datetime, timezone
    deadline = stop_deadline(row)
    return bool(row.get("cancel_requested") and deadline is not None
                and datetime.now(timezone.utc) >= deadline)


def stop_reason(row: dict, reason: str | None = None) -> str | None:
    """Public, bounded reason codes; reads do not reconcile or kill anything."""
    if row.get("status") not in _ACTIVE or not row.get("cancel_requested"):
        return None
    reason = reason or row.get("recovery_reason")
    server = proof.owner_server_state(proof.owner_instance_of(row))
    if server.detail.get("cause") == "other_node":
        return "host_changed"
    if reason in ("host_changed", "processes_remain", "owner_alive", "release_unconfirmed"):
        return reason
    if reason in (proof.TREE_UNPROVEN, "process_terminate_failed"):
        return "processes_remain"
    if server.state == proof.MATCH and (not server.detail.get("self") or _worker_alive(row["self_check_run_id"])):
        return "owner_alive"
    return "ownership_unknown" if not server.gone and server.state != proof.MATCH else "release_unconfirmed"


def _worker_alive(run_id: str) -> bool:
    return any(t.name == f"selfcheck-{run_id}" and t.is_alive() for t in threading.enumerate())


def group_draft_run(run_id: str) -> dict | None:
    """A still-unlinked draft run by id, for a console user (the route checks permission)."""
    row = db_runs.get_run(run_id)
    return row if row and row.get("tr_doc_id") is None else None


def group_run(run_id: str) -> dict | None:
    """Any run by id, for a reader of its Group (the route checks the Group)."""
    return db_runs.get_run(run_id)


def group_active_runs(project_id: str, group_id: str) -> list[dict]:
    """The Group's open runs as summaries (0053 1-B: queued, claimed and running queue runs, and
    a pre-queue run holding the Group's slot), oldest first."""
    return [summary(row) for row in db_runs.group_open_runs(project_id, group_id)]
