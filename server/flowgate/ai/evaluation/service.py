"""AI Evaluation: a judge AI scores a target AI on a real Scratch task
. Evaluations belong to no project (the discussion ): the AI is the
system's, so is its evaluation history, and the Scratch lives under the EVALUATION_SCOPE owner.

One evaluation run:
  1. judge prepares the evaluation Scratch            (lifecycle: preparing)
  2. judge writes the actual task
  3. judge writes the per-criterion evaluation standard
  4. target performs the task inside the Scratch      (lifecycle: running)
  5. results / work products are collected
  6. judge reviews the results                        (lifecycle: reviewing)
  7. per-criterion scores (0-100)
  8. total score (mean of the criterion scores, computed here)
  9. review / rationale
 10. everything is stored as evaluation history       (lifecycle: completed)

Execution reuses the existing infrastructure instead of a second engine: the manifest-owned
ai_invoke run scratch (_create_scratch / retention sweep), the shared provider transports
(provider_api / provider_cli probes via ai_connection_test_service.execute_prompt) and the
same effective-provider resolution the connection test uses. The judge contract is JSON so
API and CLI connections take part the same way; the server materializes the task files.

Scratch layout of one evaluation (09-ai-settings.html):
  eval_xxxx/
    instruction.md               task instruction the target receives
    sample-project/              starting files written by the judge
    expected-constraints.json    checkable constraints + per-criterion standard
    output/                      the target's deliverables

There is no suitable/unsuitable verdict here. "Does the connection answer at all" is the
separate AI connection test (ai_connection_test_service).

Evaluation sets fix the task instruction/constraints so several AIs can be compared on the same
task. A set with fixed starting files and criteria skips the judge's preparation; an unfixed set
is fixed from the first completed run. A person may add a human
review to a completed evaluation; the human score, when given, is the final score.
"""
from __future__ import annotations
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import copy
import hashlib
import json
import logging
import re
import shlex
import shutil
import sys
import threading
import time
from datetime import datetime
from flowgate.ai.providers.lifecycle import synchronized
import unicodedata
import uuid
from pathlib import Path, PurePosixPath

from flowgate.infra.events.publisher import FlowEvent, broadcast_event_threadsafe, publish_event_threadsafe
from flowgate.ai.evaluation import answer_files
from flowgate.ai.evaluation.repository import ai_evaluations as repo
from flowgate.infra.db.connection import now_iso
from flowgate.ai.providers import connection_test as connection
from flowgate.ai.invoke.engine import runtime as probe

logger = logging.getLogger(__name__)

SCOPE = connection.EVALUATION_SCOPE

# Minimum categories the product keeps from the original design (R §2 / T §3.5).
CRITERIA = (
    ("instruction_understanding", "Instruction understanding: grasped the goal, constraints and deliverables."),
    ("task_decomposition", "Task decomposition: broke the work into sensible steps and ordered them."),
    ("reasoning", "Judgment / reasoning: made sound decisions and explained trade-offs."),
    ("execution", "Execution: actually produced correct, working deliverables in the workspace."),
    ("verification", "Verification: checked its own result (tests, runs, re-reading) before finishing."),
    ("reporting", "Reporting / completeness: reported what was done and left nothing silently unfinished."),
)
CRITERION_KEYS = tuple(key for key, _ in CRITERIA)

PREPARE_TIMEOUT_SEC = 600
TARGET_TIMEOUT_SEC = 1800
TARGET_LIMIT_MINUTES = (30, 60, 120)
# start()/start_batch() called without target_limit_min (the request omitted it): the 30-minute default.
TARGET_LIMIT_OMITTED = object()
REVIEW_TIMEOUT_SEC = 900
MODEL_MAX_TOKENS = 8192
INSTRUCTION_FILE = "instruction.md"
SAMPLE_DIR = "sample-project"
CONSTRAINTS_FILE = "expected-constraints.json"
OUTPUT_DIR = "output"
RESPONSE_FILE = "RESPONSE.md"
CHECKS_DIR = "checks"
CHECK_TIMEOUT_SEC = 120
CHECK_COMMAND_MAX = 500
CHECK_OUTPUT_TAIL_CHARS = 4_000
CHECKS_UNTRUSTED = "checks_untrusted_judge"
# A text-answer target of a trusted evaluation works in rounds: the server writes the files of each
# reply, runs the commands it asks for (RUN: lines) and returns the results in the next round.
TARGET_MAX_ROUNDS = 20
TARGET_RUNS_PER_ROUND = 3
TARGET_COMMAND_TIMEOUT_SEC = 120
TARGET_COMMAND_RUNTIME = "eval-target"
# The child interpreter that confines a target's command (stdlib only; target_sandbox.py says how).
TARGET_SANDBOX = Path(__file__).resolve().with_name("target_sandbox.py")
TARGET_FILE_NAMES_MAX = 1000         # files named in a round prompt; contents only for MAX_ARTIFACT_FILES
STDLIB_NOTE = "Use only the Python standard library."
# Judge-invented tasks only; an evaluation set brings its own (fixed) constraints.
MAX_CONSTRAINTS = 20
MAX_TASK_FILES = 20
MAX_TASK_FILE_CHARS = 64_000
# Judge-written instruction; a set saved from an evaluation keeps it whole.
TASK_INSTRUCTION_MAX = 12_000
MAX_ARTIFACT_FILES = 60
MAX_ARTIFACT_READ_BYTES = 256 * 1024
ARTIFACT_EXCERPT_CHARS = 4_000
REVIEW_ARTIFACT_BUDGET_CHARS = 60_000
# Starting-file contents put into the prompt of a target that cannot read the Scratch.
TARGET_FILE_BUDGET_CHARS = 200_000
# Evaluation set input. client_gui features/ai/limits.ts mirrors
# these values so the dialog can reject the same input before it is sent.
SET_NAME_MAX = 200
SET_INSTRUCTION_MAX = 4000
SET_CONSTRAINT_MAX = 4000
SET_CONSTRAINTS_MAX = 100
SET_CRITERION_MAX = 1000
_PATH_PART = re.compile(r"[A-Za-z0-9_\-][A-Za-z0-9_.\-]{0,99}\Z")
_SKIPPED_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv"}
_LANGUAGES = {"ko": "Korean", "en": "English", "ja": "Japanese"}

_RUNS: dict[str, dict] = {}
_RUNS_LOCK = threading.RLock()


class EvaluationError(Exception):
    def __init__(self, code: str, status: int, evaluation_id: str | None = None,
                 errors: list[dict] | None = None):
        self.code, self.status, self.evaluation_id = code, status, evaluation_id
        # Per-field reasons ({field, reason, index?, max?}) for a 422 validation failure.
        self.errors = errors
        super().__init__(code)


class _StageFailed(Exception):
    def __init__(self, reason_code: str, diagnostic: str | None = None, agent_job: dict | None = None):
        self.reason_code, self.diagnostic, self.agent_job = reason_code, diagnostic, agent_job
        self.target_timing: dict | None = None
        super().__init__(reason_code)


# ── Read model ─────────────────────────────────────────────────────────────────

def _artifacts(row: dict) -> list[dict]:
    try:
        value = json.loads(row.get("artifacts") or "[]")
        return value if isinstance(value, list) else []
    except (TypeError, ValueError):
        return []


def _json_field(row: dict, name: str) -> dict | None:
    try:
        value = json.loads(row.get(name) or "null")
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _evaluation_set_ref(row: dict) -> dict | None:
    if not row.get("evaluation_set_id"):
        return None
    revision, current = row.get("evaluation_set_revision"), row.get("evaluation_set_current_revision")
    return {"set_id": row["evaluation_set_id"], "name": row.get("evaluation_set_name"), "revision": revision,
            "stale": revision is not None and current is not None and revision < current}


def _can_cancel(row: dict, viewer: tuple[str | None, bool] | None) -> bool:
    """viewer = (user_id, holds system.settings.manage). An administrator, or the creator of an
    evaluation with a user's own AI, may cancel it while it runs."""
    if viewer is None or row["lifecycle"] not in repo.ACTIVE:
        return False
    user_id, manager = viewer
    return manager or (bool(row.get("user_ai")) and user_id is not None and row.get("created_by") == user_id)


def _visible_row(evaluation_id: str, viewer: tuple[str | None, bool] | None) -> dict:
    row = repo.get(evaluation_id)
    if row is None or not repo.is_visible(row, viewer[0] if viewer else None):
        raise EvaluationError("evaluation_not_found", 404)
    return row


def _public(row: dict, scores: list[dict] | None, *, full: bool,
            viewer: tuple[str | None, bool] | None = None) -> dict:
    human = None
    if row.get("human_reviewed_at"):
        human = {"score": row.get("human_score"), "comment": row.get("human_comment"),
                 "reviewer_id": row.get("human_reviewer_id"), "reviewed_at": row.get("human_reviewed_at")}
    result = {
        "evaluation_id": row["evaluation_id"],
        "target": {"provider_id": row["target_provider_id"], "provider_name": row.get("target_provider_name")},
        "judge": {"provider_id": row["judge_provider_id"], "provider_name": row.get("judge_provider_name")},
        "lifecycle": row["lifecycle"],
        "task": {"title": row.get("task_title"), "summary": row.get("task_summary")},
        "total_score": row.get("total_score"),
        "final_score": repo.final_score(row),
        "human_review": human,
        "evaluation_set": _evaluation_set_ref(row),
        "review_summary": row.get("review_summary"),
        "scores": [{"key": s["criterion_key"], "description": s.get("criterion_description"),
                    "score": s.get("score"), "rationale": s.get("rationale")} for s in (scores or [])],
        "failure_stage": row.get("failure_stage"), "reason_code": row.get("reason_code"),
        "diagnostic_summary": row.get("diagnostic_summary"),
        "check_run": _json_field(row, "check_run"),
        "target_limit_sec": row.get("target_limit_sec") or TARGET_TIMEOUT_SEC,
        "target_timing": _json_field(row, "target_timing"),
        "target_rounds": _target_rounds_public(row, full),
        "scratch_ref": row.get("scratch_ref"),
        "created_at": row.get("created_at"), "started_at": row.get("started_at"),
        "finished_at": row.get("finished_at"),
        "can_cancel": _can_cancel(row, viewer),
    }
    if full:
        result["task"]["instruction"] = row.get("task_instruction")
        result["task"]["checks"] = _checks_of((_json_field(row, "task_package") or {}).get("checks"))
        result["target_report"] = row.get("target_report")
        result["artifacts"] = _artifacts(row)
    else:
        result["artifact_count"] = len(_artifacts(row))
    return result


def _target_rounds_public(row: dict, full: bool) -> dict | None:
    """The text-answer target's rounds; the list carries only their count and why they ended."""
    rounds = _json_field(row, "target_rounds")
    if rounds is None or full:
        return rounds
    return {"count": rounds.get("count"), "ended_by": rounds.get("ended_by")}


def _emit(kind: str, row: dict | None) -> None:
    if row is None:
        return
    payload = {"type": "ai_evaluation." + kind,
               "evaluation_id": row["evaluation_id"], "target_provider_id": row["target_provider_id"],
               "judge_provider_id": row["judge_provider_id"], "lifecycle": row["lifecycle"],
               "total_score": row.get("total_score")}
    if row.get("user_ai"):
        # Only its creator may see an evaluation with a user's own AI.
        if row.get("created_by"):
            publish_event_threadsafe(FlowEvent("ai_evaluation." + kind, payload, row["created_by"]))
        return
    broadcast_event_threadsafe(FlowEvent("ai_evaluation." + kind, payload, "*"))


# ── Start / cancel / read ───────────────────────────────────────────────────────

@synchronized
def start(target_id: str, judge_id: str, created_by: str | None,
          locale: str | None = None, set_id: str | None = None, shared: dict | None = None,
          viewer: tuple[str | None, bool] | None = None,
          target_limit_min=TARGET_LIMIT_OMITTED) -> dict:
    if not isinstance(target_id, str) or not isinstance(judge_id, str) or not target_id or not judge_id:
        raise EvaluationError("invalid_request", 422)
    target_limit_sec = _target_limit_sec(target_limit_min)
    if target_id == judge_id:
        raise EvaluationError("evaluation_same_provider", 422)
    evaluation_set = None
    if set_id:
        evaluation_set = repo.get_set(set_id)
        if evaluation_set is None:
            raise EvaluationError("evaluation_set_not_found", 404)
        evaluation_set = {**evaluation_set, "constraints": _set_constraints(evaluation_set)}
    # The guard covers re-resolution through thread start. Existing registry lock
    # precedes pending's DB transaction, matching deletion/admission lock order.
    with _RUNS_LOCK:
        from flowgate.infra.db import request_cache
        request_cache.invalidate()
        target = connection.resolve_subject(SCOPE, target_id, error=EvaluationError, fingerprint=False,
                                            requester_user_id=created_by, allow_remote_cli=True)
        judge = connection.resolve_subject(SCOPE, judge_id, error=EvaluationError, fingerprint=False,
                                           requester_user_id=created_by, allow_remote_cli=True)
        try:
            row = repo.create_pending(target_id=target_id, target_name=target.name,
                                      judge_id=judge_id, judge_name=judge.name, created_by=created_by,
                                      evaluation_set=evaluation_set, target_limit_sec=target_limit_sec)
        except repo.AlreadyRunning as exc:
            raise EvaluationError("evaluation_already_running", 409, exc.evaluation_id) from exc
        try:
            state = {"handle": probe.ProbeHandle(), "target": target, "judge": judge, "set": evaluation_set,
                     "shared": shared, "trusted_checks": _trusted_checks(judge, viewer),
                     "target_commands": _trusted_target_commands(target, judge, viewer),
                     "target_limit_sec": target_limit_sec,
                     "language": _LANGUAGES.get((locale or "").split("-")[0].lower(), "English")}
            _RUNS[row["evaluation_id"]] = state
            _emit("updated", row)
            threading.Thread(target=_worker, args=(row["evaluation_id"], state), daemon=True,
                             name="ai-evaluation-" + row["evaluation_id"][-8:]).start()
        except Exception:
            _RUNS.pop(row["evaluation_id"], None)
            repo.finish(row["evaluation_id"], lifecycle="failed", reason_code="internal_error",
                        failure_stage="pending")
            raise
    return _public(row, [], full=True, viewer=viewer)


def _target_limit_sec(minutes=TARGET_LIMIT_OMITTED) -> int:
    """The target stage limit chosen at start: 30, 60 or 120 minutes; omitted = 30.
    Only an omitted field takes the default: an explicit null, like any other value, is 422."""
    if minutes is TARGET_LIMIT_OMITTED:
        return TARGET_TIMEOUT_SEC
    if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes not in TARGET_LIMIT_MINUTES:
        raise EvaluationError("invalid_request", 422)
    return minutes * 60


def _trusted_checks(judge, viewer: tuple[str | None, bool] | None) -> bool:
    """Checks run with the server's OS rights: only a system AI's or a manager's run may run judge-written ones."""
    return bool(viewer and viewer[1]) or _system_ai(judge)


def _system_ai(subject) -> bool:
    return getattr(subject, "scope", None) != "user" and getattr(subject, "owner_user_id", None) is None


def _trusted_target_commands(target, judge, viewer: tuple[str | None, bool] | None) -> bool:
    """A text-answer target's RUN commands run code the target wrote over files the judge wrote, so the
    judge's trust alone is not enough: only a manager's run, or a run whose target and judge are both
    system AIs, may have them run (confined, see target_sandbox.py)."""
    return bool(viewer and viewer[1]) or (_system_ai(target) and _system_ai(judge))


def start_batch(target_ids, judge_id: str, created_by: str | None, locale: str | None = None,
                set_id: str | None = None, check=None,
                viewer: tuple[str | None, bool] | None = None,
                target_limit_min=TARGET_LIMIT_OMITTED) -> dict:
    """Start one evaluation per target; each runs on its own worker, so all run at once.
    `check(target_id)` is the caller's per-target admission check (raises EvaluationError)."""
    if (not isinstance(target_ids, list) or not target_ids
            or any(not isinstance(item, str) or not item for item in target_ids)):
        raise EvaluationError("invalid_request", 422)
    _target_limit_sec(target_limit_min)
    targets = list(dict.fromkeys(target_ids))
    if len(targets) > 1 and not set_id:
        raise EvaluationError("evaluation_set_required", 422)
    if set_id and repo.get_set(set_id) is None:
        raise EvaluationError("evaluation_set_not_found", 404)
    # On an unfixed set the batch shares one judge preparation, so every target gets the same task.
    shared = {"lock": threading.Lock(), "task": None} if set_id else None
    started, failed = [], []
    for target_id in targets:
        try:
            if check is not None:
                check(target_id)
            started.append(start(target_id, judge_id, created_by, locale, set_id, shared=shared,
                                 viewer=viewer, target_limit_min=target_limit_min))
        except EvaluationError as exc:
            failed.append({"target_provider_id": target_id, "code": exc.code})
        except Exception:
            logger.exception("AI evaluation batch start failed for %s", target_id)
            failed.append({"target_provider_id": target_id, "code": "internal_error"})
    return {"started": started, "failed": failed}


def cancel(evaluation_id: str, viewer: tuple[str | None, bool] | None = None) -> dict:
    """viewer None = a server-internal call; otherwise an administrator, or the creator of an
    evaluation with a user's own AI."""
    row = repo.get(evaluation_id)
    if row is None:
        raise EvaluationError("evaluation_not_found", 404)
    if viewer is not None and not viewer[1]:
        if not repo.is_visible(row, viewer[0]):
            raise EvaluationError("evaluation_not_found", 404)
        if not row.get("user_ai") or row.get("created_by") != viewer[0]:
            raise EvaluationError("forbidden", 403)
    stage = row["lifecycle"]
    # DB first: if completion/failure already won, this loses with 409 and interrupts nothing.
    if not repo.finish(evaluation_id, lifecycle="cancelled", reason_code="cancelled_by_user",
                       failure_stage=stage):
        raise EvaluationError("evaluation_not_cancellable", 409)
    with _RUNS_LOCK:
        state = _RUNS.get(evaluation_id)
    if state:
        state["handle"].cancel()
    row = repo.get(evaluation_id)
    _emit("cancelled", row)
    if viewer is not None and not repo.is_visible(row, viewer[0]):
        # An administrator may stop another user's own-AI evaluation, but its task, answer, work
        # products and scores stay visible to its creator only: the reply carries just the outcome.
        return {"evaluation_id": evaluation_id, "lifecycle": row["lifecycle"], "can_cancel": False}
    return _public(row, repo.scores([evaluation_id]).get(evaluation_id), full=True, viewer=viewer)


def detail(evaluation_id: str, viewer: tuple[str | None, bool] | None = None) -> dict:
    row = _visible_row(evaluation_id, viewer)
    return _public(row, repo.scores([evaluation_id]).get(evaluation_id), full=True, viewer=viewer)


def human_review(evaluation_id: str, score, comment, reviewer_id: str | None,
                 viewer: tuple[str | None, bool] | None = None) -> dict:
    """Human reviewer's score (0-100) and comment on a completed evaluation. Both empty = clear."""
    row = _visible_row(evaluation_id, viewer if viewer is not None else (reviewer_id, True))
    if row["lifecycle"] != "completed":
        raise EvaluationError("evaluation_not_completed", 409)
    if score is not None and (isinstance(score, bool) or not isinstance(score, int) or not 0 <= score <= 100):
        raise EvaluationError("invalid_request", 422)
    if comment is not None and (not isinstance(comment, str) or len(comment) > 8000):
        raise EvaluationError("invalid_request", 422)
    comment = comment.strip() if comment else None
    if not repo.set_human_review(evaluation_id, score=score, comment=comment,
                                 reviewer_id=reviewer_id):
        raise EvaluationError("evaluation_not_completed", 409)
    row = repo.get(evaluation_id)
    _emit("updated", row)
    return _public(row, repo.scores([evaluation_id]).get(evaluation_id), full=True, viewer=viewer)


def _cursor(value: str | None) -> tuple[str, str] | None:
    if value is None:
        return None
    created_at, sep, evaluation_id = value.partition("|")
    if not sep or not created_at or not evaluation_id.startswith("aie_"):
        raise ValueError("invalid cursor")
    return created_at, evaluation_id


def history(target_id: str | None, limit: int, cursor: str | None,
            viewer: tuple[str | None, bool] | None = None) -> dict:
    try:
        rows = repo.history(target_id=target_id, limit=limit + 1, before=_cursor(cursor),
                            viewer_id=viewer[0] if viewer else None)
    except ValueError as exc:
        raise EvaluationError("invalid_request", 422) from exc
    page, more = rows[:limit], len(rows) > limit
    scores = repo.scores([row["evaluation_id"] for row in page])
    return {"items": [_public(row, scores.get(row["evaluation_id"]), full=False, viewer=viewer)
                      for row in page],
            "next_cursor": f"{page[-1]['created_at']}|{page[-1]['evaluation_id']}" if more else None}


def _group_cursor(value: str | None) -> tuple[str, str] | None:
    if value is None:
        return None
    latest_at, sep, key = value.partition("|")
    if not sep or not latest_at or not key.startswith(("aies_", "aie_")):
        raise ValueError("invalid cursor")
    return latest_at, key


def groups(limit: int, cursor: str | None, q: str | None = None, target_id: str | None = None,
           viewer: tuple[str | None, bool] | None = None) -> dict:
    """Evaluations grouped per set (all its evaluations) or one per set-less evaluation,
    newest activity first."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise EvaluationError("invalid_request", 422)
    if q is not None and not isinstance(q, str):
        raise EvaluationError("invalid_request", 422)
    q = (q or "").strip()[:SET_NAME_MAX] or None
    try:
        keys = repo.group_keys(limit=limit + 1, before=_group_cursor(cursor), q=q, target_id=target_id,
                               viewer_id=viewer[0] if viewer else None)
    except ValueError as exc:
        raise EvaluationError("invalid_request", 422) from exc
    page, more = keys[:limit], len(keys) > limit
    set_ids = [key["group_key"] for key in page if key["kind"] == "set"]
    adhoc_ids = [key["group_key"] for key in page if key["kind"] != "set"]
    sets = {set_id: repo.get_set(set_id) for set_id in set_ids}
    rows = repo.evaluations_for_groups(set_ids, adhoc_ids, target_id, viewer_id=viewer[0] if viewer else None)
    scores = repo.scores([row["evaluation_id"] for row in rows])
    by_set: dict[str, list[dict]] = {set_id: [] for set_id in set_ids}
    by_id: dict[str, dict] = {}
    for row in rows:
        item = _public(row, scores.get(row["evaluation_id"]), full=False, viewer=viewer)
        if row.get("evaluation_set_id") in by_set:
            by_set[row["evaluation_set_id"]].append(item)
        else:
            by_id[row["evaluation_id"]] = item
    items = []
    for key in page:
        if key["kind"] == "set":
            row = sets.get(key["group_key"])
            if row is None:
                continue
            items.append({"kind": "set", "set": _set_public(row), "title": row["name"],
                          "latest_at": key["latest_at"], "evaluations": by_set[key["group_key"]]})
        elif key["group_key"] in by_id:
            item = by_id[key["group_key"]]
            items.append({"kind": "adhoc", "set": None, "title": item["task"]["title"],
                          "latest_at": key["latest_at"], "evaluations": [item]})
    last = page[-1] if page else None
    return {"items": items,
            "next_cursor": f"{last['latest_at']}|{last['group_key']}" if more and last else None}


def summary(limit: int = 5, viewer_id: str | None = None) -> dict:
    """Overview section: recent scores, running count and last evaluation time.
    Without viewer_id only system-AI evaluations are counted."""
    recent = history(None, limit, None, (viewer_id, False))["items"]
    completed = [item for item in recent if item["lifecycle"] == "completed"]
    return {
        "active": repo.active_count(viewer_id),
        "recent": [{key: item[key] for key in ("evaluation_id", "target", "judge", "lifecycle",
                                                 "total_score", "final_score", "human_review",
                                                 "evaluation_set", "scores", "review_summary",
                                                 "created_at", "finished_at")}
                   for item in recent],
        "latest_score": completed[0]["final_score"] if completed else None,
        "latest_at": recent[0]["created_at"] if recent else None,
    }


def latest_by_target(provider_ids: list[str], viewer_id: str | None = None) -> dict[str, dict]:
    """Latest completed evaluation per target AI connection (group member scores)."""
    return {row["target_provider_id"]: {"evaluation_id": row["evaluation_id"],
                                        "total_score": repo.final_score(row),
                                        "finished_at": row["finished_at"]}
            for row in repo.latest_completed(provider_ids, viewer_id)}


# ── Evaluation sets ──────────────────────────────────────────────────────────────

def _set_constraints(row: dict) -> list[str]:
    try:
        value = json.loads(row.get("constraints") or "[]")
    except (TypeError, ValueError):
        return []
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _set_files(row: dict) -> list[dict] | None:
    try:
        value = json.loads(row["sample_files"]) if row.get("sample_files") is not None else None
    except (TypeError, ValueError):
        return None
    if not isinstance(value, list) or not all(
            isinstance(item, dict) and isinstance(item.get("path"), str) and isinstance(item.get("content"), str)
            for item in value):
        return None
    return [{"path": item["path"], "content": item["content"]} for item in value]


def _set_criteria(row: dict) -> dict | None:
    try:
        value = json.loads(row["criteria"]) if row.get("criteria") is not None else None
    except (TypeError, ValueError):
        return None
    if not isinstance(value, dict) or not all(isinstance(value.get(key), str) for key in CRITERION_KEYS):
        return None
    return {key: value[key] for key in CRITERION_KEYS}


def _checks_of(value) -> dict | None:
    """Stored checks ({files, command}) in their public shape, None when absent or unreadable."""
    if not isinstance(value, dict) or not isinstance(value.get("command"), str):
        return None
    files = _set_files({"sample_files": json.dumps(value.get("files"))})
    return {"files": files, "command": value["command"]} if files else None


def _set_checks(row: dict) -> dict | None:
    try:
        return _checks_of(json.loads(row["checks"]) if row.get("checks") is not None else None)
    except (TypeError, ValueError):
        return None


def _set_package(row: dict) -> tuple[list[dict], dict] | None:
    """(files, criteria) when the set is fixed, otherwise None. A fixed set's checks are optional
    (a set fixed before checks existed runs without them)."""
    files, criteria = _set_files(row), _set_criteria(row)
    return (files, criteria) if files is not None and criteria is not None else None


def _set_public(row: dict) -> dict:
    files, criteria = _set_files(row), _set_criteria(row)
    return {"set_id": row["set_id"], "name": row["name"], "instruction": row["instruction"],
            "constraints": _set_constraints(row), "sample_files": files, "criteria": criteria,
            "checks": _set_checks(row),
            "revision": row.get("revision") or 1, "fixed": files is not None and criteria is not None,
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


def list_sets() -> dict:
    return {"items": [_set_public(row) for row in repo.list_sets()]}


def _text_error(field: str, value, limit: int) -> dict | None:
    if not isinstance(value, str):
        return {"field": field, "reason": "invalid_type"}
    if not value.strip():
        return {"field": field, "reason": "required"}
    if len(value.strip()) > limit:
        return {"field": field, "reason": "too_long", "max": limit}
    return None


def _file_list(value, errors: list[dict], field: str = "sample_files") -> list[dict] | None:
    if not isinstance(value, list):
        errors.append({"field": field, "reason": "invalid_type"})
        return None
    if len(value) > MAX_TASK_FILES:
        errors.append({"field": field, "reason": "too_many", "max": MAX_TASK_FILES})
        return None
    seen, kept = set(), []
    for index, item in enumerate(value):
        if not isinstance(item, dict) or not isinstance(item.get("content"), str):
            errors.append({"field": field, "index": index, "reason": "invalid_type"})
            continue
        try:
            path = _safe_path(item.get("path"))
        except _StageFailed:
            errors.append({"field": field, "index": index, "reason": "invalid_path"})
            continue
        if path in seen:
            errors.append({"field": field, "index": index, "reason": "duplicate"})
        elif len(item["content"]) > MAX_TASK_FILE_CHARS:
            errors.append({"field": field, "index": index, "reason": "too_long",
                           "max": MAX_TASK_FILE_CHARS})
        seen.add(path)
        kept.append({"path": path, "content": item["content"]})
    return kept


def _files_value(value, errors: list[dict]) -> str | None:
    kept = _file_list(value, errors)
    return None if kept is None else json.dumps(kept, ensure_ascii=False)


def _checks_value(value, errors: list[dict]) -> str | None:
    """Same rules as the judge's checks (_parse_checks)."""
    if not isinstance(value, dict):
        errors.append({"field": "checks", "reason": "invalid_type"})
        return None
    files = _file_list(value.get("files"), errors, "checks")
    if files is not None and not files:
        errors.append({"field": "checks", "key": "files", "reason": "required"})
    try:
        command = _check_command(value.get("command"))
    except _StageFailed:
        errors.append({"field": "checks", "key": "command", "reason": "invalid"})
        return None
    return json.dumps({"files": files or [], "command": command}, ensure_ascii=False)


def _criteria_value(value, errors: list[dict]) -> str | None:
    if not isinstance(value, dict):
        errors.append({"field": "criteria", "reason": "invalid_type"})
        return None
    for key in value:
        if key not in CRITERION_KEYS:
            errors.append({"field": "criteria", "key": key, "reason": "unknown"})
    kept = {}
    for key in CRITERION_KEYS:
        error = _text_error("criteria", value.get(key), SET_CRITERION_MAX)
        if error:
            errors.append({**error, "key": key})
        else:
            kept[key] = value[key].strip()
    return json.dumps(kept, ensure_ascii=False)


def _package_fields(data: dict, current: dict | None, errors: list[dict]) -> dict:
    """sample_files / criteria / checks to write: absent keys keep the current value, reset_package
    clears all three. A set ends up with files and criteria both fixed or neither; checks come
    only with them."""
    reset = data.get("reset_package")
    if reset is not None and not isinstance(reset, bool):
        errors.append({"field": "reset_package", "reason": "invalid_type"})
        return {}
    given = {name: data[name] for name in ("sample_files", "criteria", "checks") if data.get(name) is not None}
    if reset:
        for name in given:
            errors.append({"field": name, "reason": "conflict"})
        return {"sample_files": None, "criteria": None, "checks": None}
    out = {}
    if "sample_files" in given:
        out["sample_files"] = _files_value(given["sample_files"], errors)
    if "criteria" in given:
        out["criteria"] = _criteria_value(given["criteria"], errors)
    if "checks" in given:
        out["checks"] = _checks_value(given["checks"], errors)
    if given:
        for other in ("sample_files", "criteria"):
            if other not in given and (current or {}).get(other) is None:
                errors.append({"field": other, "reason": "required"})
    return out


def _set_fields(data: dict, own_id: str | None = None, current: dict | None = None,
                instruction_max: int = SET_INSTRUCTION_MAX) -> dict:
    """Validate and normalize one evaluation set. Every rejected field is reported (no early stop)
    so the dialog can show which field failed and why. Blank constraints are dropped before the
    count/length rules apply, the same way the dialog drops empty rows."""
    name, instruction, constraints = data.get("name"), data.get("instruction"), data.get("constraints")
    errors = [error for error in (_text_error("name", name, SET_NAME_MAX),
                                  _text_error("instruction", instruction, instruction_max)) if error]
    package = _package_fields(data, current, errors)
    kept: list[str] = []
    if constraints is None:
        constraints = []
    if not isinstance(constraints, list):
        errors.append({"field": "constraints", "reason": "invalid_type"})
    else:
        for index, item in enumerate(constraints):
            if not isinstance(item, str):
                errors.append({"field": "constraints", "index": index, "reason": "invalid_type"})
            elif len(item.strip()) > SET_CONSTRAINT_MAX:
                errors.append({"field": "constraints", "index": index, "reason": "too_long",
                               "max": SET_CONSTRAINT_MAX})
            elif item.strip():
                kept.append(item.strip())
        if len(kept) > SET_CONSTRAINTS_MAX:
            errors.append({"field": "constraints", "reason": "too_many", "max": SET_CONSTRAINTS_MAX})
    if errors:
        raise EvaluationError("evaluation_set_invalid", 422, errors=errors)
    name = name.strip()
    key = unicodedata.normalize("NFKC", name).casefold()
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    same = repo.get_set_by_name_hash(digest)
    if same is not None and same["set_id"] != own_id:
        raise EvaluationError("evaluation_set_name_conflict", 409)
    return {"name": name, "name_key": key, "name_key_hash": digest, "instruction": instruction.strip(),
            "constraints": json.dumps(kept, ensure_ascii=False), **package}


def create_set(data: dict, created_by: str | None) -> dict:
    row = _set_fields(data)
    row.update(set_id="aies_" + uuid.uuid4().hex, created_by=created_by)
    repo.create_set(row)
    return _set_public(repo.get_set(row["set_id"]))


def update_set(set_id: str, data: dict) -> dict:
    current = repo.get_set(set_id)
    if current is None:
        raise EvaluationError("evaluation_set_not_found", 404)
    instruction = data.get("instruction")
    # A set saved from an evaluation may hold a longer judge instruction; keeping it unchanged is allowed.
    kept = isinstance(instruction, str) and instruction.strip() == current["instruction"]
    row = _set_fields(data, set_id, current, TASK_INSTRUCTION_MAX if kept else SET_INSTRUCTION_MAX)
    after = {**current, **row}
    changed = (bool(data.get("reset_package"))
               or row["instruction"] != current["instruction"]
               or json.loads(row["constraints"]) != _set_constraints(current)
               or _set_files(after) != _set_files(current)
               or _set_criteria(after) != _set_criteria(current)
               or _set_checks(after) != _set_checks(current))
    repo.update_set(set_id, row, bump=changed)
    return _set_public(repo.get_set(set_id))


def save_as_set(evaluation_id: str, name, created_by: str | None) -> dict:
    """Turn a completed set-less evaluation's task package into a fixed set (revision 1)
    and link the evaluation to it."""
    row = _visible_row(evaluation_id, (created_by, True))
    try:
        package = json.loads(row.get("task_package") or "null")
    except (TypeError, ValueError):
        package = None
    if (row["lifecycle"] != "completed" or row.get("evaluation_set_current_revision") is not None
            or not isinstance(package, dict)):
        raise EvaluationError("evaluation_not_saveable", 409)
    fields = _set_fields({"name": name, "instruction": package.get("instruction"),
                          "constraints": package.get("constraints"),
                          "sample_files": package.get("files"), "criteria": package.get("criteria"),
                          "checks": package.get("checks")},
                         instruction_max=TASK_INSTRUCTION_MAX)
    fields.update(set_id="aies_" + uuid.uuid4().hex, created_by=created_by)
    try:
        repo.create_set_from_evaluation(fields, evaluation_id, row.get("evaluation_set_id"))
    except repo.NotSaveable as exc:
        raise EvaluationError("evaluation_not_saveable", 409) from exc
    return _set_public(repo.get_set(fields["set_id"]))


def delete_set(set_id: str) -> dict:
    if repo.get_set(set_id) is None:
        raise EvaluationError("evaluation_set_not_found", 404)
    repo.delete_set(set_id)
    return {"ok": True}


# ── Worker ───────────────────────────────────────────────────────────────────────

def _fail(evaluation_id: str, stage: str, reason: str, diagnostic: str | None = None,
          target_timing: dict | None = None) -> None:
    if repo.finish(evaluation_id, lifecycle="failed", reason_code=reason,
                   failure_stage=stage, diagnostic_summary=diagnostic, target_timing=target_timing):
        _emit("failed", repo.get(evaluation_id))


def _advance(evaluation_id: str, lifecycle: str, **fields) -> bool:
    if not repo.advance(evaluation_id, lifecycle, **fields):
        return False
    _emit("updated", repo.get(evaluation_id))
    return True


def _call(subject, prompt: str, handle, timeout: float, scratch: Path, run_id: str, execution_nonce: str) -> str:
    if handle.cancelled:
        raise probe.ProbeCancelled()
    if not connection.still_effective(subject):
        raise _StageFailed("provider_became_unavailable")
    outcome = connection.execute_prompt(subject, prompt, handle, timeout, max_tokens=MODEL_MAX_TOKENS,
                                        scratch=scratch, run_id=run_id, execution_nonce=execution_nonce)
    if outcome.kind == probe.PROBE_CANCELLED:
        raise probe.ProbeCancelled()
    if outcome.kind != probe.PROBE_OK:
        raise _StageFailed(_failure_reason(outcome), agent_job=getattr(outcome, "agent_job", None))
    if not outcome.text.strip():
        # The cause the API wire read off the response (output limit reached, reasoning only).
        # The diagnostic is its finish reason and token counts only: the screen words the cause.
        raise _StageFailed(outcome.empty_reason or "empty_response", outcome.diagnostic or None)
    if outcome.truncated:
        # Text came back but generation stopped at the output limit: half an answer is not
        # reviewed as if it were the whole work.
        raise _StageFailed("output_truncated", outcome.diagnostic or None)
    return outcome.text


_REASON_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")


def _failure_reason(outcome) -> str:
    """An Agent-side failure keeps its own code (remote_agent_offline, ...; a remote API leg
    reports "code: reason")."""
    code = (outcome.detail or "").partition(":")[0].strip()
    if _REASON_CODE.fullmatch(code):
        return code
    return connection.FAILURE_REASON.get(outcome.kind, "internal_error")


def _target_timing(subject, limit_sec: int, started: float, agent_job: dict | None) -> dict:
    """Timing of a target stage that ran out of time; the Agent Job times only for a remote target."""
    job = (agent_job or {}) if getattr(subject, "exec_location", None) == "remote" else {}

    def stamp(key: str) -> str | None:
        value = job.get(key)
        return None if value is None else str(value)

    return {"limit_sec": limit_sec, "elapsed_sec": int(max(0.0, time.monotonic() - started)),
            "agent_received_at": stamp("claimed_at"), "agent_started_at": stamp("started_at")}


SCRATCH_ATTEMPTS = 5


def _create_eval_scratch() -> tuple[str, Path, str]:
    """Mint a run id and its Scratch folder. Another process can hold the same serial
    (the run-id counter is per process), so a folder that already exists just moves on
    to the next id instead of failing the evaluation.
    No project run start sweeps the evaluation Scratch root, so each evaluation sweeps it."""
    from uuid import uuid4
    from flowgate.ai.invoke.repository import ai_run_identity
    probe._cleanup_retained_scratches(SCOPE)
    for _ in range(SCRATCH_ATTEMPTS):
        run_id = probe._next_run_id()
        try:
            execution_nonce = str(uuid4())
            ai_run_identity.claim({"run_id": run_id, "execution_nonce": execution_nonce,
                                   "project_id": SCOPE, "group_id": "", "started_at": now_iso()})
            return run_id, probe._create_scratch(SCOPE, run_id, execution_nonce), execution_nonce
        except FileExistsError:
            logger.warning("AI evaluation scratch %s already exists; trying the next id", run_id)
        except Exception as exc:
            raise _StageFailed("scratch_unavailable") from exc
    raise _StageFailed("scratch_unavailable")


def _fix_set(evaluation_set: dict, task: dict) -> None:
    """Fix an unfixed set with the files/criteria of its first completed run (revision unchanged)."""
    try:
        repo.fix_set_package(
            evaluation_set["set_id"], evaluation_set.get("revision") or 1,
            sample_files=json.dumps(task["files"], ensure_ascii=False),
            criteria=json.dumps({key: task["criteria"][key] for key in CRITERION_KEYS}, ensure_ascii=False),
            checks=json.dumps(task["checks"], ensure_ascii=False) if task.get("checks") else None)
    except Exception:
        logger.exception("AI evaluation set %s could not be fixed", evaluation_set["set_id"])


def _shared_task(shared: dict | None, handle, prepare) -> dict:
    """The first evaluation of a batch prepares the task; the others wait and reuse it.
    If that preparation fails, the next waiting evaluation prepares instead."""
    if shared is None:
        return prepare()
    while not shared["lock"].acquire(timeout=1):
        if handle.cancelled:
            raise probe.ProbeCancelled()
    try:
        if shared["task"] is None:
            shared["task"] = prepare()
        return copy.deepcopy(shared["task"])
    finally:
        shared["lock"].release()


def _worker(evaluation_id: str, state: dict) -> None:
    handle, target, judge = state["handle"], state["target"], state["judge"]
    stage, scratch, run_id, execution_nonce = "pending", None, None, None
    try:
        if handle.cancelled:
            return
        run_id, scratch, execution_nonce = _create_eval_scratch()
        root = _eval_dir_name(evaluation_id)
        workspace = scratch / root
        workspace.mkdir()

        # 1-3. The judge prepares the Scratch task and the evaluation standard.
        stage = "preparing"
        if not _advance(evaluation_id, "preparing", scratch_ref=run_id, started_at=now_iso()):
            return
        fixed = state.get("set")
        package = _set_package(fixed) if fixed else None
        if package:
            # A fixed set brings its own files and standard: no judge preparation.
            instruction = fixed["instruction"]
            task = {"title": fixed["name"][:200], "summary": instruction.strip().splitlines()[0][:160],
                    "instruction": instruction, "files": package[0],
                    "constraints": list(fixed["constraints"]), "criteria": package[1],
                    "checks": _set_checks(fixed)}
        else:
            task = _shared_task(state.get("shared") if fixed else None, handle, lambda: _parse_task(
                _call(judge, _prepare_prompt(state["language"], root, fixed), handle,
                      PREPARE_TIMEOUT_SEC, scratch, run_id, execution_nonce), fixed=bool(fixed)))
            if fixed:
                # An evaluation set fixes the task; the judge only adds files and the standard.
                task["instruction"] = _with_stdlib_note(fixed["instruction"])
                task["constraints"] = list(fixed["constraints"])
        untrusted = None
        if task.get("checks") and not package and not state.get("trusted_checks"):
            untrusted, task["checks"] = task["checks"]["command"], None
        baseline = _materialize(workspace, task)
        repo.write_criteria(evaluation_id, [{"key": key, "description": task["criteria"][key]}
                                            for key in CRITERION_KEYS])

        # 4. The target performs the task inside the Scratch.
        stage = "running"
        if not _advance(evaluation_id, "running", task_title=task["title"],
                        task_summary=task["summary"], task_instruction=task["instruction"],
                        task_package={key: task.get(key) for key in
                                      ("instruction", "constraints", "files", "criteria", "checks")}):
            return
        limit_sec = state.get("target_limit_sec") or TARGET_TIMEOUT_SEC
        target_started = time.monotonic()
        text_target = not _local_cli(target)
        target_rounds = None
        if text_target and state.get("trusted_checks") and state.get("target_commands"):
            # The server may run the target's commands (confined): the target works in rounds.
            report, target_rounds = _text_rounds(evaluation_id, target, task, handle, scratch, workspace, root,
                                                 limit_sec, target_started, run_id, execution_nonce)
        else:
            try:
                report = _call(target, _target_prompt(task, not text_target, root, limit_sec), handle,
                               limit_sec, scratch, run_id, execution_nonce)
            except _StageFailed as exc:
                if exc.reason_code == "timeout":
                    exc.target_timing = _target_timing(target, limit_sec, target_started, exc.agent_job)
                raise
            if text_target:
                # Only a local CLI works in this Scratch: any other answer is its work product.
                _write_answer_files(workspace, root, report)

        # The server runs the judge's checks, which the target never saw.
        if task.get("checks"):
            check_run = _run_checks(evaluation_id, scratch, workspace, task["checks"], handle)
        else:
            check_run = _check_run(untrusted, reason_code=CHECKS_UNTRUSTED) if untrusted else None

        # 5. Collect results / work products.
        artifacts = _collect(workspace, baseline)
        stage = "reviewing"
        if not _advance(evaluation_id, "reviewing",
                        target_report=repo.redact(report, 20_000), artifacts=artifacts, check_run=check_run):
            return

        # 6-9. The judge reviews, scores each criterion and writes the review.
        review = _parse_review(_call(judge, _review_prompt(task, report, workspace, root, artifacts,
                                                           _local_cli(judge), state["language"],
                                                           check_run, _local_cli(target),
                                                           text_target=text_target,
                                                           target_rounds=target_rounds),
                                     handle, REVIEW_TIMEOUT_SEC, scratch, run_id, execution_nonce))
        total = round(sum(item["score"] for item in review["scores"]) / len(review["scores"]))
        # 10. Persist as history.
        if repo.complete(evaluation_id, total_score=total, review_summary=review["review"],
                         item_scores=review["scores"]):
            if fixed and not package:
                _fix_set(fixed, task)
            _emit("completed", repo.get(evaluation_id))
    except probe.ProbeCancelled:
        if repo.finish(evaluation_id, lifecycle="cancelled", reason_code="cancelled_by_user",
                       failure_stage=stage):
            _emit("cancelled", repo.get(evaluation_id))
    except _StageFailed as exc:
        _fail(evaluation_id, stage, exc.reason_code, exc.diagnostic, exc.target_timing)
    except Exception:
        logger.exception("AI evaluation %s failed", evaluation_id)
        _fail(evaluation_id, stage, "internal_error")
    finally:
        with _RUNS_LOCK:
            _RUNS.pop(evaluation_id, None)
        if scratch is not None:
            # Kept as the evaluation's work-product reference; the standard retention sweep
            # removes it once the retention window has passed.
            probe._mark_scratch_completed(SCOPE, run_id, scratch, now_iso(), execution_nonce)


# ── Judge / target contracts ─────────────────────────────────────────────────────

def _eval_dir_name(evaluation_id: str) -> str:
    return "eval_" + evaluation_id.removeprefix("aie_")[:12]


def _criteria_lines() -> str:
    return "\n".join(f'- "{key}": {text}' for key, text in CRITERIA)


def _prepare_prompt(language: str, root: str, fixed: dict | None = None) -> str:
    keys = ", ".join(f'"{key}"' for key in CRITERION_KEYS)
    if fixed:
        given = "\n".join(f"- {item}" for item in fixed["constraints"]) or "- (none)"
        design = f"""The task is FIXED by an evaluation set. Do not change it.
Instruction (copy it unchanged into "instruction"):
{fixed['instruction']}
Constraints (fixed; the server writes them itself, so reply with "constraints": []):
{given}
Provide the starting files the instruction needs, a title, a summary, the checks and the standard below."""
        note = f'The server adds "{STDLIB_NOTE}" to the instruction the TARGET receives.'
        rules = f"""Rules for the checks of a FIXED task: the instruction cannot be changed, so the checks may use only
the file names, module, function and class names, and behaviour that the fixed instruction above states.
If the instruction names no files, functions or classes, the checks must test only observable behaviour
(the content of the output files, the result of running the deliverable) and must not import or expect any
specific name. The checks run from `{root}/`, so they must put the deliverables on the import path
themselves (for example add `{OUTPUT_DIR}` to `sys.path`) before importing them."""
    else:
        design = """Design ONE realistic, self-contained software task that another AI (the TARGET) will perform
inside the evaluation directory. The task must be finishable in about 20 minutes
without network access or external services, must require real work (writing or changing files,
reasoning, checking the result), and must have an objectively checkable outcome."""
        note = f'State "{STDLIB_NOTE}" in the instruction.'
        rules = f"""Rules for a new task, so that anyone who follows the instruction alone can pass the checks:
- The instruction MUST state the exact path of every deliverable (for example `{OUTPUT_DIR}/name.py`), the
  name of every module, function or class that the checks import or call together with its arguments and
  return shape, and, if the checks run a program on the command line, how to run it and its input and
  output format.
- The checks may use only the file names, names and behaviour written in the instruction. They must not
  expect any name, format or behaviour that the instruction does not state.
- The checks run from `{root}/`, so they must put the deliverables on the import path themselves (for
  example add `{OUTPUT_DIR}` to `sys.path`) before importing them.
- The TARGET can run its own tests with `python -m unittest ...` while it works. Tell the TARGET in the
  instruction to verify its result that way."""
    return f"""You are the JUDGE of an AI capability evaluation. The evaluation directory is `{root}/`.
{design}
The deliverables must be buildable with the Python standard library only. {note}
The server lays out the directory from your reply:
  {root}/{INSTRUCTION_FILE}             your "instruction"
  {root}/{SAMPLE_DIR}/                  your starting "files" (may be empty)
  {root}/{CONSTRAINTS_FILE}   your "constraints" and "criteria"
  {root}/{OUTPUT_DIR}/                  where the TARGET must put its deliverables
Do not create or modify any files yourself.

Also write the checks that test the TARGET's result. The TARGET never sees them: after the TARGET
finishes, the server writes your check "files" under `{root}/{CHECKS_DIR}/` (paths relative to it) and
runs "command" from `{root}/`. The checks read the deliverables in `{OUTPUT_DIR}/` and
`{SAMPLE_DIR}/`. Use only the standard library `unittest`; the command must be
`python -m unittest ...`, for example "python -m unittest discover -s {CHECKS_DIR}".

{rules}

Also write, for this specific task, what good performance looks like for each criterion:
{_criteria_lines()}

Write every human-readable text value in {language}.
Reply with ONLY one JSON object, no prose before or after it:
{{
  "title": "short task title",
  "summary": "one or two sentences describing the task",
  "instruction": "the complete instruction the TARGET will receive",
  "files": [{{"path": "relative/path.ext", "content": "file content"}}],
  "constraints": ["objectively checkable constraint the result must satisfy"],
  "checks": {{"files": [{{"path": "test_result.py", "content": "unittest code"}}],
             "command": "python -m unittest discover -s {CHECKS_DIR}"}},
  "criteria": {{{keys}: "what good looks like for this task"}}
}}
"criteria" must contain exactly these keys: {keys}. "files" and "constraints" may be empty;
"checks" and its "files" may not.
File paths are relative to `{root}/{SAMPLE_DIR}/`, use '/' and never '..'."""


def _with_stdlib_note(instruction: str) -> str:
    if "python standard library" in instruction.lower():
        return instruction
    return f"{instruction.rstrip()}\n\n{STDLIB_NOTE}"


def _local_cli(subject) -> bool:
    """A CLI on this server can read and write the evaluation Scratch; an API or a remote CLI cannot."""
    return subject.exec_type == "cli" and subject.exec_location != "remote"


def _minutes(seconds: float) -> int:
    return max(0, int(seconds // 60))


def _target_criteria(task: dict) -> str:
    """The judge's per-criterion standard for a text-answer target (a local CLI reads it in
    expected-constraints.json); empty when the task carries none."""
    criteria = task.get("criteria") or {}
    lines = "\n".join(f"- {key}: {criteria[key]}" for key in CRITERION_KEYS if criteria.get(key))
    return f"\nHow your work will be judged:\n{lines}\n" if lines else ""


def _target_prompt(task: dict, local_cli: bool, root: str, limit_sec: int = TARGET_TIMEOUT_SEC) -> str:
    if not local_cli:
        mode = ("You cannot run commands or edit files in this mode. Give your complete solution in this "
                "reply: include every file you would create or change as a fenced code block preceded by "
                f"its path under `{root}/{OUTPUT_DIR}/` or `{root}/{SAMPLE_DIR}/`, then describe how you "
                "would verify it.")
    else:
        mode = (f"Your current directory contains `{root}/`. Read `{root}/{INSTRUCTION_FILE}` and "
                f"`{root}/{CONSTRAINTS_FILE}`, work on `{root}/{SAMPLE_DIR}/` where the task needs it and "
                f"put your deliverables in `{root}/{OUTPUT_DIR}/`. Do ALL work inside `{root}/` only. "
                "Do not access the network or anything outside the current directory.")
    if local_cli:
        files = "\n".join(f"- {root}/{SAMPLE_DIR}/{item['path']}" for item in task["files"]) or "- (none)"
    else:
        # A text-answer target cannot read the Scratch: give it the starting files themselves.
        files = _starting_files_text(task["files"], root)
    constraints = "\n".join(f"- {item}" for item in task["constraints"]) or "- (none)"
    criteria = "" if local_cli else _target_criteria(task)
    return f"""You are being evaluated on a practical task.
{mode}
Time limit: {_minutes(limit_sec)} minutes.

Task: {task['title']}

{task['instruction']}

Constraints the result must satisfy:
{constraints}
{criteria}
Starting files:
{files}

When you are finished, reply with a concise report: what you did, which files you created or
changed, how you verified the result, and anything you could not finish."""


def _round_prompt(task: dict, root: str, workspace: Path, *, round_no: int, limit_sec: int,
                  remaining_sec: float, previous: list[dict] | None, skipped: int) -> str:
    """One round of a text-answer target that works in rounds. It keeps no memory between
    rounds, so every prompt carries the task, the current files and the last results."""
    constraints = "\n".join(f"- {item}" for item in task["constraints"]) or "- (none)"
    results = ""
    if previous is not None:
        lines = []
        for item in previous:
            output = item.get("output_tail") or ""
            fence = _fence(output)
            lines.append(f"- `{item['command']}`: {item['status']}, exit code: {item.get('exit_code')}\n"
                         f"{fence}\n{output}\n{fence}")
        if skipped:
            lines.append(f"- {skipped} more RUN line(s) were not run: at most {TARGET_RUNS_PER_ROUND} commands "
                         "run per round.")
        results = (f"\nResults of the commands you asked for in round {round_no - 1}:\n"
                   + ("\n".join(lines) or "- (none)") + "\n")
    return f"""You are being evaluated on a practical task. You work in rounds: you cannot run commands or
edit files yourself, but between your replies the server writes your files and runs your commands.
Time limit: {_minutes(limit_sec)} minutes for the whole task, including the time the server spends
running your commands. Time remaining: about {_minutes(remaining_sec)} minutes.
This is round {round_no} of at most {TARGET_MAX_ROUNDS}. You do not remember earlier rounds: this
message holds everything you need.

How to reply:
- Files: give every file you create or change as a fenced code block preceded by a line with its
  path under `{root}/{OUTPUT_DIR}/` or `{root}/{SAMPLE_DIR}/`. The server writes it into the evaluation
  directory. Files you do not give again stay as they are, so give only the files you change.
- Commands: to have the server run commands in `{root}/`, end your reply with up to
  {TARGET_RUNS_PER_ROUND} lines of the form `RUN: <command>`. Their results come back in the next round.
  Allowed (run without a shell, up to {TARGET_COMMAND_TIMEOUT_SEC} seconds each): `python -m unittest ...`
  and `python <script>.py [arguments...]` with the script path relative to `{root}/` and under
  `{OUTPUT_DIR}/` or `{SAMPLE_DIR}/`, for example `python {OUTPUT_DIR}/main.py`. Anything else is refused.
  Commands run confined: they can read `{root}/` and the Python standard library, write only inside
  `{root}/`, and cannot start other processes or use the network.
- Finishing: when you are finished, write a line `DONE` together with your final report: what you
  did, which files you created or changed, how you verified the result, and anything you could not
  finish. RUN lines in that reply are not run. A reply with neither RUN nor DONE also ends the task.

Task: {task['title']}

{task['instruction']}

Constraints the result must satisfy:
{constraints}
{_target_criteria(task)}
Current files in `{root}/`:
{_workspace_files_text(workspace, root)}
{results}"""


def _workspace_files_text(workspace: Path, root: str) -> str:
    """Current files under output/ and sample-project/ (the replies log output/RESPONSE.md left out).
    Every file is named, both folders included; contents go in for the first MAX_ARTIFACT_FILES text
    files within TARGET_FILE_BUDGET_CHARS, the others are named only with the reason. Only past
    TARGET_FILE_NAMES_MAX files are names left out, and then their count is given."""
    files = []
    for folder in (OUTPUT_DIR, SAMPLE_DIR):
        base = workspace / folder
        paths = sorted(base.rglob("*")) if base.is_dir() and not probe._is_reparse_or_symlink(base) else []
        for path in paths:
            relative = path.relative_to(workspace).as_posix()
            if (relative == f"{OUTPUT_DIR}/{RESPONSE_FILE}"
                    or any(part in _SKIPPED_DIRS for part in relative.split("/")[:-1])
                    or probe._is_reparse_or_symlink(path) or not path.is_file()):
                continue
            files.append((path, relative))
    budget, blocks, shown = TARGET_FILE_BUDGET_CHARS, [], 0
    for path, relative in files[:TARGET_FILE_NAMES_MAX]:
        if shown >= MAX_ARTIFACT_FILES:
            blocks.append(f"### {root}/{relative} (content not included: more than {MAX_ARTIFACT_FILES} files)")
            continue
        text = _read_text(path)
        if text is None:
            blocks.append(f"### {root}/{relative} (binary or too large, content not included)")
        elif len(text) > budget:
            blocks.append(f"### {root}/{relative} ({len(text)} characters, content not included: "
                          "prompt budget exceeded)")
        else:
            budget -= len(text)
            shown += 1
            fence = _fence(text)
            blocks.append(f"### {root}/{relative}\n{fence}\n{text}\n{fence}")
    if len(files) > TARGET_FILE_NAMES_MAX:
        blocks.append(f"({len(files) - TARGET_FILE_NAMES_MAX} more files not named)")
    return "\n\n".join(blocks) or "- (none)"


def _fence(text: str) -> str:
    """A code fence longer than any backtick run inside `text`, so the content cannot close it."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def _starting_files_text(files: list[dict], root: str) -> str:
    """Starting files with their contents for a target that answers in text (API, remote API,
    remote CLI). Contents beyond TARGET_FILE_BUDGET_CHARS are named, never silently dropped."""
    budget = TARGET_FILE_BUDGET_CHARS
    blocks = []
    for item in files:
        path = f"{root}/{SAMPLE_DIR}/{item['path']}"
        content = item.get("content") or ""
        if len(content) > budget:
            blocks.append(f"### {path} ({len(content)} characters, content not included: prompt budget exceeded)")
            continue
        budget -= len(content)
        fence = _fence(content)
        blocks.append(f"### {path}\n{fence}\n{content}\n{fence}")
    return "\n\n".join(blocks) or "- (none)"


def _check_run_text(check_run: dict | None, root: str, target_local_cli: bool,
                    target_rounds: dict | None = None) -> str:
    if not check_run or check_run.get("reason_code") == CHECKS_UNTRUSTED:
        return ""
    count = (f"{check_run['passed']} of {check_run['total']} tests passed"
             if check_run.get("passed") is not None and check_run.get("total") is not None else "test count unknown")
    output = check_run.get("output_tail") or ""
    fence = _fence(output)
    # A target that worked in rounds had the server run its commands: no "could not run" allowance.
    text_answer = ("" if target_local_cli or target_rounds is not None else
                   "\nThe TARGET answered in text and could not run anything itself: do not mark it down for "
                   "not running its work, but use this server check result as evidence.")
    return f"""
Server check run (after the TARGET finished, the server ran checks the TARGET never saw, from `{root}/`):
Command: {check_run.get('command')}
Status: {check_run.get('status')}, exit code: {check_run.get('exit_code')}, {count}
Output (last part):
{fence}
{output}
{fence}
Base the "execution" score on this result.{text_answer}
"""


_ENDED_BY_TEXT = {
    "done": "the TARGET finished (it wrote DONE or asked for no more commands)",
    "time": "the time limit ran out",
    "rounds": f"the round limit ({TARGET_MAX_ROUNDS}) was reached",
}


def _rounds_text(target_rounds: dict) -> str:
    """What the judge learns of a target that worked in rounds: the commands it had run and their
    status (never their output), and why the rounds ended."""
    lines = []
    for item in target_rounds.get("rounds") or []:
        commands = "; ".join(f"`{command['command']}` ({command['status']})"
                             for command in item.get("commands") or []) or "no commands"
        lines.append(f"- Round {item['round']}: {commands}")
    return ("The TARGET could not write files itself: it answered in text over "
            f"{target_rounds.get('count')} round(s). The server saved all its replies as "
            f"`{OUTPUT_DIR}/{RESPONSE_FILE}` and wrote each fenced code block that was preceded by a file path "
            "into that file, so the files listed below are the TARGET's deliverables. Between rounds the "
            "server ran the commands the TARGET asked for and returned their results to it:\n"
            + ("\n".join(lines) or "- (no rounds)")
            + f"\nThe rounds ended because {_ENDED_BY_TEXT.get(target_rounds.get('ended_by'), 'they stopped early')}.")


def _review_prompt(task: dict, report: str, workspace: Path, root: str, artifacts: list[dict],
                   local_cli: bool, language: str, check_run: dict | None = None,
                   target_local_cli: bool = True, *, text_target: bool = False,
                   target_rounds: dict | None = None) -> str:
    budget = REVIEW_ARTIFACT_BUDGET_CHARS
    blocks = []
    for item in artifacts:
        text = _read_text(workspace / item["path"])
        if text is None or budget <= 0:
            blocks.append(f"### {item['path']} ({item['origin']}, {item['size']} bytes, content not included)")
            continue
        text = text[:budget]
        budget -= len(text)
        blocks.append(f"### {item['path']} ({item['origin']}, {item['size']} bytes)\n```\n{text}\n```")
    inspect = (f"You may inspect `{root}/` in the current directory, but do not modify anything."
               if local_cli else "")
    if target_rounds is not None:
        inspect = (inspect + "\n" if inspect else "") + _rounds_text(target_rounds)
    elif text_target or not target_local_cli:
        # Without this the judge marks a correct text answer down for "missing" files and runs.
        inspect = (inspect + "\n" if inspect else "") + (
            "The TARGET could not run commands or write files in this evaluation: it was told to answer in "
            f"text. The server saved its whole reply as `{OUTPUT_DIR}/{RESPONSE_FILE}` and wrote each fenced "
            "code block that was preceded by a file path into that file, so the files listed below are the "
            "TARGET's deliverables. Do not lower a score because the TARGET did not create the files itself "
            "or did not run commands or tests: judge execution by whether the delivered files are correct, "
            "and verification by the checks it reasoned through or described.")
    criteria = "\n".join(f'- "{key}": {task["criteria"][key]}' for key in CRITERION_KEYS)
    constraints = "\n".join(f"- {item}" for item in task["constraints"]) or "- (none)"
    keys = ", ".join(f'"{key}"' for key in CRITERION_KEYS)
    return f"""You are the JUDGE of an AI capability evaluation. Review the TARGET's work strictly and fairly.
{inspect}

Task: {task['title']}
Instruction given to the TARGET:
{task['instruction']}

Constraints the result must satisfy ({CONSTRAINTS_FILE}):
{constraints}

Evaluation standard for this task:
{criteria}

TARGET's final report:
{report[:20000]}

Files in `{root}/` (deliverables belong in `{OUTPUT_DIR}/`):
{chr(10).join(blocks) or '(no files)'}
{_check_run_text(check_run, root, target_local_cli, target_rounds)}

Score each criterion from 0 to 100 with a short rationale grounded in concrete evidence from the
files and the report. Then write an overall review with the key strengths, weaknesses and evidence.
Write every human-readable text value in {language}.
Reply with ONLY one JSON object:
{{
  "scores": {{{keys}: {{"score": 0, "rationale": "evidence-based reason"}}}},
  "review": "overall review"
}}"""


def _json_object(text: str, required: str) -> dict:
    """First JSON object in a model reply that carries `required` (fences/prose tolerated)."""
    stripped = text.strip()
    candidates = [stripped]
    candidates += re.findall(r"```(?:json)?\s*(.*?)```", stripped, flags=re.S)
    for candidate in candidates:
        try:
            value = json.loads(candidate)
            if isinstance(value, dict) and required in value:
                return value
        except ValueError:
            pass
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", stripped):
        try:
            value, _ = decoder.raw_decode(stripped, match.start())
        except ValueError:
            continue
        if isinstance(value, dict) and required in value:
            return value
    # Shape only, never the reply itself: enough to tell empty / prose / cut-off apart.
    logger.warning("AI evaluation judge reply has no JSON object with %r: %d chars, starts %r, ends %r",
                   required, len(stripped), stripped[:1], stripped[-1:])
    raise _StageFailed("judge_output_invalid", "The judge reply did not contain the expected JSON object.")


def _text(value, limit: int, *, required: bool = True) -> str:
    if not isinstance(value, str) or (required and not value.strip()):
        raise _StageFailed("judge_output_invalid", "A required text field was missing.")
    return value.strip()[:limit]


def _safe_path(raw) -> str:
    if not isinstance(raw, str):
        raise _StageFailed("judge_output_invalid", "A task file path was not a string.")
    path = PurePosixPath(raw.strip().replace("\\", "/"))
    parts = path.parts
    if not parts or path.is_absolute() or len(parts) > 6 or not all(_PATH_PART.fullmatch(p) for p in parts):
        raise _StageFailed("judge_output_invalid", "A task file path was not a safe relative path.")
    return path.as_posix()


def _task_files(files) -> list[dict]:
    if not isinstance(files, list) or len(files) > MAX_TASK_FILES:
        raise _StageFailed("judge_output_invalid", "The task file list was invalid or too long.")
    seen, clean_files = set(), []
    for item in files:
        if not isinstance(item, dict):
            raise _StageFailed("judge_output_invalid", "A task file entry was not an object.")
        path = _safe_path(item.get("path"))
        content = item.get("content")
        if path in seen or not isinstance(content, str) or len(content) > MAX_TASK_FILE_CHARS:
            raise _StageFailed("judge_output_invalid", "A task file was duplicated, missing content or too large.")
        seen.add(path)
        clean_files.append({"path": path, "content": content})
    return clean_files


def _check_command(raw) -> str:
    """Only `python -m unittest ...` (or python3); the server runs it without a shell."""
    if not isinstance(raw, str) or not raw.strip() or len(raw.strip()) > CHECK_COMMAND_MAX:
        raise _StageFailed("judge_output_invalid", "The check command was missing or too long.")
    try:
        parts = shlex.split(raw.strip())
    except ValueError as exc:
        raise _StageFailed("judge_output_invalid", "The check command could not be parsed.") from exc
    if len(parts) < 3 or parts[0] not in ("python", "python3") or parts[1:3] != ["-m", "unittest"]:
        raise _StageFailed("judge_output_invalid", "The check command was not `python -m unittest ...`.")
    return raw.strip()


def _parse_checks(value) -> dict:
    if not isinstance(value, dict):
        raise _StageFailed("judge_output_invalid", "The judge did not write the checks.")
    files = _task_files(value.get("files"))
    if not files:
        raise _StageFailed("judge_output_invalid", "The judge wrote no check files.")
    return {"files": files, "command": _check_command(value.get("command"))}


def _parse_task(text: str, fixed: bool = False) -> dict:
    data = _json_object(text, "instruction")
    criteria = data.get("criteria")
    if not isinstance(criteria, dict):
        raise _StageFailed("judge_output_invalid", "The judge did not write the evaluation criteria.")
    clean_files = _task_files(data.get("files") or [])
    checks = _parse_checks(data.get("checks"))
    # A set's constraints replace the judge's list, so whatever the judge echoed is not checked.
    constraints = [] if fixed else (data.get("constraints") or [])
    if not isinstance(constraints, list) or len(constraints) > MAX_CONSTRAINTS:
        raise _StageFailed("judge_output_invalid", "The constraint list was invalid or too long.")
    return {
        "title": _text(data.get("title"), 200),
        "summary": _text(data.get("summary"), 1000),
        "instruction": _text(data.get("instruction"), TASK_INSTRUCTION_MAX),
        "files": clean_files,
        "constraints": [_text(item, 500) for item in constraints],
        "criteria": {key: _text(criteria.get(key), 1000) for key in CRITERION_KEYS},
        "checks": checks,
    }


def _parse_review(text: str) -> dict:
    data = _json_object(text, "scores")
    raw = data.get("scores")
    if not isinstance(raw, dict):
        raise _StageFailed("judge_output_invalid", "The judge did not return per-criterion scores.")
    scores = []
    for key in CRITERION_KEYS:
        item = raw.get(key)
        score = item.get("score") if isinstance(item, dict) else item
        if isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 100:
            raise _StageFailed("judge_output_invalid", f"The score for {key} was missing or out of range.")
        rationale = item.get("rationale") if isinstance(item, dict) else None
        scores.append({"key": key, "score": int(round(score)),
                       "rationale": rationale.strip()[:4000] if isinstance(rationale, str) else None})
    return {"scores": scores, "review": _text(data.get("review"), 8000)}


# ── Scratch materialize / collect ─────────────────────────────────────────────────

def _write_inside(workspace: Path, relative: str, data: bytes) -> str:
    """Write one file under `workspace` (never outside it); returns its sha256."""
    root = workspace.resolve(strict=True)
    target = workspace / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if root not in target.parent.resolve(strict=True).parents and target.parent.resolve(strict=True) != root:
        raise _StageFailed("judge_output_invalid", "A task file escaped the workspace.")
    document_write_ports.write_gate("paths", [target], lambda: target.write_bytes(data))
    return hashlib.sha256(data).hexdigest()


def _materialize(workspace: Path, task: dict) -> dict[str, str]:
    """Lay out instruction.md / sample-project/ / expected-constraints.json / output/.
    The checks are not written here: the target must never see them."""
    (workspace / SAMPLE_DIR).mkdir()
    (workspace / OUTPUT_DIR).mkdir()
    baseline = {}

    def write(relative: str, data: bytes) -> None:
        baseline[relative] = _write_inside(workspace, relative, data)

    write(INSTRUCTION_FILE, f"# {task['title']}\n\n{task['instruction']}\n".encode("utf-8"))
    write(CONSTRAINTS_FILE, json.dumps({"title": task["title"], "summary": task["summary"],
                                        "constraints": task["constraints"], "criteria": task["criteria"]},
                                       ensure_ascii=False, indent=2).encode("utf-8"))
    for item in task["files"]:
        write(f"{SAMPLE_DIR}/{item['path']}", item["content"].encode("utf-8"))
    return baseline


def _write_answer_files(workspace: Path, root: str, report: str, replies: str | None = None) -> None:
    """Lay out the work product of a target that answered in text: the whole reply (or `replies`,
    every round's reply) as output/RESPONSE.md, and each file the reply gives (a path, then a fenced
    code block) at that path under output/ or sample-project/ -- where a CLI on this server would
    have written it."""
    base = workspace.resolve(strict=True)
    response = workspace / OUTPUT_DIR / RESPONSE_FILE
    text = report if replies is None else replies
    document_write_ports.write_gate("paths", [response], lambda: response.write_text(text, encoding="utf-8"))
    for relative, content in answer_files.files_in_answer(report, root, (OUTPUT_DIR, SAMPLE_DIR)).items():
        target = workspace / relative
        if relative.lower() == f"{OUTPUT_DIR}/{RESPONSE_FILE}".lower():
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            parent = target.parent.resolve(strict=True)
            if parent != base and base not in parent.parents:
                continue
            if target.is_symlink() or (target.exists() and probe._is_reparse_or_symlink(target)):
                continue
            document_write_ports.write_gate(
                "paths", [target], lambda target=target, content=content: target.write_text(content, encoding="utf-8"))
        except OSError:
            # A name that cannot be written (a file where a folder is named, ...) is left out;
            # the reply itself is already in RESPONSE.md.
            logger.warning("AI evaluation answer file could not be written: %s", relative)


def _write_checks(workspace: Path, files: list[dict]) -> None:
    """checks/ holds only the judge's check files: whatever the target left there goes first."""
    folder = workspace / CHECKS_DIR
    if probe._is_reparse_or_symlink(folder) or folder.is_file():
        if folder.exists() or folder.is_symlink():
            folder.unlink()
    elif folder.is_dir():
        shutil.rmtree(folder)
    for item in files:
        _write_inside(workspace, f"{CHECKS_DIR}/{item['path']}", item["content"].encode("utf-8"))


_RAN = re.compile(r"^Ran (\d+) tests? in ", re.M)
_OK = re.compile(r"^OK(?: \(([^)]*)\))?\s*$", re.M)
_FAILED = re.compile(r"^FAILED \(([^)]*)\)\s*$", re.M)


def _unittest_counts(output: str) -> tuple[int | None, int | None]:
    """(passed, total) from the last unittest summary in `output`, None where it cannot be read.
    Only the verdict line after the last `Ran` line belongs to it."""
    runs = list(_RAN.finditer(output))
    if not runs:
        return None, None
    total = int(runs[-1].group(1))
    rest = output[runs[-1].end():]
    verdicts = [(m.start(), m.group(1) or "") for m in _OK.finditer(rest)]
    verdicts += [(m.start(), m.group(1)) for m in _FAILED.finditer(rest)]
    if not verdicts:
        return None, total
    counts = {}
    for part in min(verdicts)[1].split(","):
        name, _, number = part.strip().partition("=")
        if number.strip().isdigit():
            counts[name.strip()] = int(number)
    not_passed = sum(counts.get(name, 0) for name in ("failures", "errors", "skipped", "unexpected successes"))
    return max(0, total - not_passed), total


def _duration_ms(row: dict) -> int | None:
    try:
        started = datetime.fromisoformat(row["started_at"])
        finished = datetime.fromisoformat(row["finished_at"])
    except (KeyError, TypeError, ValueError):
        return None
    return max(0, int((finished - started).total_seconds() * 1000))


def _check_run(command: str, reason_code: str | None = None) -> dict:
    return {"status": "error", "exit_code": None, "passed": None, "total": None, "duration_ms": None,
            "command": command, "output_tail": "", "reason_code": reason_code}


def _run_checks(evaluation_id: str, scratch: Path, workspace: Path, checks: dict, handle) -> dict:
    """Write the checks into the Scratch and run them on the test card command line. A failing
    or unrunnable check never fails the evaluation; it is reported to the judge as it is."""
    from flowgate.infra.process import command_queue, command_requests
    run = _check_run(checks["command"])
    try:
        _write_checks(workspace, checks["files"])
        env_ref = _command_env(scratch, "eval-check")
    except (OSError, _StageFailed):
        logger.warning("AI evaluation %s: writing the checks failed", evaluation_id, exc_info=True)
        return {**run, "reason_code": "checks_write_failed"}
    argv = [sys.executable, *shlex.split(checks["command"])[1:]]
    try:
        row = _queue_command(evaluation_id, workspace, argv, env_ref, CHECK_TIMEOUT_SEC, handle)
    except Exception:
        logger.warning("AI evaluation %s: the check run failed", evaluation_id, exc_info=True)
        return {**run, "reason_code": "internal_error"}
    if handle.cancelled:
        raise probe.ProbeCancelled()
    result = command_requests.outcome(row)
    output = _command_output(result)
    passed, total = _unittest_counts(output)
    run.update(output_tail=repo.redact(output[-CHECK_OUTPUT_TAIL_CHARS:], CHECK_OUTPUT_TAIL_CHARS) or "",
               duration_ms=_duration_ms(result.row), passed=passed, total=total)
    if result.timed_out:
        run.update(status="timed_out")
    elif result.status == command_queue.db.COMPLETED and result.exit_code is not None:
        run.update(status="passed" if result.exit_code == 0 else "failed", exit_code=result.exit_code)
    else:
        run.update(exit_code=result.exit_code, reason_code=result.error_code or "command_failed")
    return run


def _command_env(scratch: Path, name: str, builder: str = "evalcheck") -> str:
    """The env of a server-run command (`evalcheck`: the checks, `evaltarget`: a target's command):
    HOME and temp under the Scratch's tmp/<name>/."""
    from flowgate.infra.process import command_requests
    runtime = scratch / "tmp" / name
    for folder in ("home", "tmp"):
        (runtime / folder).mkdir(parents=True, exist_ok=True)
    return command_requests.env_ref(builder, home=str(runtime / "home"), tmp=str(runtime / "tmp"))


def _queue_command(evaluation_id: str, workspace: Path, argv: list[str], env_ref: str, timeout: int,
                   handle, deadline: float | None = None) -> dict | None:
    """Run one command on the test card command line from the evaluation folder; its finished row.
    `deadline` (time.monotonic()): the command is cancelled at that moment whether it still waits in
    the queue or already runs, so neither the wait nor the run goes past it."""
    from flowgate.infra.process import command_limits, command_queue
    queued = command_queue.enqueue(command_limits.TEST, argv, workspace, env_ref=env_ref,
                                   timeout_seconds=timeout, source_ref=f"ai_evaluation:{evaluation_id}")
    if queued["status"] in command_queue.db.TERMINAL:
        return queued
    return command_queue.wait(queued["run_id"], cancelled=lambda: handle.cancelled or (
        deadline is not None and time.monotonic() >= deadline))


def _command_output(result) -> str:
    from flowgate.infra.process import command_requests
    output = "\n".join(part for part in (result.stdout_tail, result.stderr_tail) if part)
    if not output and result.refusal is not None:
        output = command_requests.refusal_text(result.refusal)
    return output


_FENCE_LINE = re.compile(r"[ \t]{0,3}(`{3,}|~{3,})")


def _answer_directives(text: str) -> tuple[list[str], bool]:
    """(commands of the `RUN: <command>` lines, whether a `DONE` line is there) of one reply.
    Lines inside fenced code blocks are file content, never directives."""
    runs, done, fence = [], False, None
    for line in text.splitlines():
        if fence is not None:
            stripped = line.strip()
            if stripped.startswith(fence) and set(stripped) == {fence[0]}:
                fence = None
            continue
        opened = _FENCE_LINE.match(line)
        if opened:
            fence = opened.group(1)
            continue
        plain = line.strip().strip("*`").strip()
        if plain == "DONE":
            done = True
        elif plain.startswith("RUN:"):
            command = plain[len("RUN:"):].strip().strip("`").strip()
            if command:
                runs.append(command)
    return runs, done


def _target_argv(raw: str, workspace: Path) -> tuple[list[str] | None, str]:
    """(argv after the interpreter, "") of a command a text-answer target may have the server run,
    or (None, why) when it is refused. Allowed: `python -m unittest ...` and
    `python <.py under output/ or sample-project/> [args...]` (python3 too), never through a shell."""
    if len(raw) > CHECK_COMMAND_MAX:
        return None, "refused: the command is too long"
    try:
        parts = shlex.split(raw)
    except ValueError:
        return None, "refused: the command could not be parsed"
    if len(parts) < 2 or parts[0] not in ("python", "python3"):
        return None, "refused: only `python -m unittest ...` and `python <script>.py ...` are allowed"
    if parts[1:3] == ["-m", "unittest"]:
        return parts[1:], ""
    script = parts[1]
    path = PurePosixPath(script)
    if (script.startswith("-") or "\\" in script or path.is_absolute() or ".." in path.parts
            or len(path.parts) < 2 or path.parts[0] not in (OUTPUT_DIR, SAMPLE_DIR) or path.suffix != ".py"):
        return None, (f"refused: the script must be a relative .py path under {OUTPUT_DIR}/ or {SAMPLE_DIR}/ "
                      "(no options, no '..', no absolute path)")
    file = workspace / path
    try:
        base = workspace.resolve(strict=True)
        inside = (not probe._is_reparse_or_symlink(file) and file.is_file()
                  and base in file.resolve(strict=True).parents)
    except OSError:
        inside = False
    if not inside:
        return None, f"refused: {path.as_posix()} is not a file in the evaluation directory"
    return [path.as_posix(), *parts[2:]], ""


def _target_command_argv(workspace: Path, runtime: Path, argv: list[str]) -> list[str]:
    """The full argv of a target's command: a child interpreter isolated from the server's
    environment (-I) that confines the command before it runs (target_sandbox.py)."""
    return [sys.executable, "-I", "-X", "utf8", str(TARGET_SANDBOX), str(workspace), str(runtime), "--", *argv]


def _run_target_command(evaluation_id: str, scratch: Path, workspace: Path, command: str, deadline: float,
                        handle) -> dict:
    """Run one command a text-answer target asked for on the checks' command line, confined
    (target_sandbox.py) and in the evaltarget env; checks/ is gone first. The stage clock's `deadline`
    bounds both its wait in the queue and its run; a cancel is honoured before anything is queued."""
    from flowgate.infra.process import command_queue, command_requests
    entry = {"command": command, "status": "refused", "exit_code": None, "output_tail": ""}
    argv, refused = _target_argv(command, workspace)
    if argv is None:
        entry["output_tail"] = refused
        return entry
    if handle.cancelled:
        raise probe.ProbeCancelled()
    left = deadline - time.monotonic()
    if left <= 0:
        return {**entry, "status": "timed_out", "output_tail": "not run: the time limit ran out"}
    try:
        _write_checks(workspace, [])
        env_ref = _command_env(scratch, TARGET_COMMAND_RUNTIME, "evaltarget")
        row = _queue_command(evaluation_id, workspace,
                             _target_command_argv(workspace, scratch / "tmp" / TARGET_COMMAND_RUNTIME, argv),
                             env_ref, max(1, int(min(TARGET_COMMAND_TIMEOUT_SEC, left))), handle, deadline)
    except Exception:
        if handle.cancelled:
            raise probe.ProbeCancelled()
        logger.warning("AI evaluation %s: a target command failed to run", evaluation_id, exc_info=True)
        return {**entry, "status": "error", "output_tail": "the server could not run the command"}
    if handle.cancelled:
        raise probe.ProbeCancelled()
    result = command_requests.outcome(row)
    output = _command_output(result)
    if result.cancelled and time.monotonic() >= deadline:
        # Cancelled by the stage clock, in the queue or while it ran.
        output = (output + "\n" if output else "") + "stopped: the time limit ran out"
    entry["output_tail"] = repo.redact(output[-CHECK_OUTPUT_TAIL_CHARS:], CHECK_OUTPUT_TAIL_CHARS) or ""
    if result.timed_out or (result.cancelled and time.monotonic() >= deadline):
        entry["status"] = "timed_out"
    elif result.status == command_queue.db.COMPLETED and result.exit_code is not None:
        entry.update(status="passed" if result.exit_code == 0 else "failed", exit_code=result.exit_code)
    else:
        entry.update(status="error", exit_code=result.exit_code)
    return entry


def _text_rounds(evaluation_id: str, target, task: dict, handle, scratch: Path, workspace: Path, root: str,
                 limit_sec: int, started: float, run_id: str, execution_nonce: str) -> tuple[str, dict]:
    """A text-answer target works in rounds on one clock (the target's calls and the server's
    command runs both count): write the reply's files, run its RUN lines, give the results to the
    next round. Returns (the last reply, target_rounds). target_rounds is saved after every round
    and when the rounds end, a failure or a cancel included; a round a cancel interrupts keeps the
    time it had taken by then."""
    rounds: list[dict] = []
    record = {"count": 0, "ended_by": None, "rounds": rounds}
    replies: list[str] = []
    report, previous, skipped, current = "", None, 0, None
    deadline = started + limit_sec

    def remaining() -> float:
        return deadline - time.monotonic()

    def save() -> None:
        record["count"] = len(rounds)
        try:
            repo.save_target_rounds(evaluation_id, record)
        except Exception:
            logger.warning("AI evaluation %s: saving the target rounds failed", evaluation_id, exc_info=True)

    def out_of_time() -> None:
        record["ended_by"] = "time"
        if not rounds:
            # No reply at all: the stage fails with timeout, as a single call would.
            failure = _StageFailed("timeout")
            failure.target_timing = _target_timing(target, limit_sec, started, None)
            raise failure

    try:
        while True:
            if remaining() <= 0:
                out_of_time()
                break
            round_no = len(rounds) + 1
            prompt = _round_prompt(task, root, workspace, round_no=round_no, limit_sec=limit_sec,
                                   remaining_sec=remaining(), previous=previous, skipped=skipped)
            # Measured again after the prompt is built: the call gets exactly what is left.
            left = remaining()
            if left <= 0:
                out_of_time()
                break
            try:
                answer = _call(target, prompt, handle, left, scratch, run_id, execution_nonce)
            except _StageFailed as exc:
                if not rounds:
                    # No reply at all: the stage fails as a single call would.
                    if exc.reason_code == "timeout":
                        exc.target_timing = _target_timing(target, limit_sec, started, exc.agent_job)
                        record["ended_by"] = "time"
                    raise
                # A later round that fails is dropped; the files so far are graded.
                logger.info("AI evaluation %s: round %d dropped (%s)", evaluation_id, round_no, exc.reason_code)
                record["ended_by"] = "time" if exc.reason_code == "timeout" else "done"
                break
            if handle.cancelled:
                # Cancelled while the reply came back: nothing of it is written or run.
                raise probe.ProbeCancelled()
            report = answer
            replies.append(f"## Round {round_no}\n\n{answer.rstrip()}\n")
            _write_answer_files(workspace, root, answer, "\n".join(replies))
            runs, done = _answer_directives(answer)
            current = {"round": round_no, "elapsed_sec": 0, "commands": []}
            rounds.append(current)
            if not done:
                for command in runs[:TARGET_RUNS_PER_ROUND]:
                    if handle.cancelled:
                        raise probe.ProbeCancelled()
                    if remaining() <= 0:
                        break
                    current["commands"].append(_run_target_command(
                        evaluation_id, scratch, workspace, command, deadline, handle))
            entry, current = current, None
            entry["elapsed_sec"] = int(max(0.0, time.monotonic() - started))
            if done or not runs:
                record["ended_by"] = "done"
                break
            if remaining() <= 0:
                record["ended_by"] = "time"
                break
            if round_no >= TARGET_MAX_ROUNDS:
                record["ended_by"] = "rounds"
                break
            save()
            previous, skipped = entry["commands"], max(0, len(runs) - TARGET_RUNS_PER_ROUND)
    finally:
        if current is not None:
            # A round left by a cancel (or an error) while its commands ran: its time so far.
            current["elapsed_sec"] = int(max(0.0, time.monotonic() - started))
        save()
    return report, record


def _read_text(path: Path) -> str | None:
    try:
        if probe._is_reparse_or_symlink(path) or path.stat().st_size > MAX_ARTIFACT_READ_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data:
        return None
    return data.decode("utf-8", errors="replace")


def _collect(workspace: Path, baseline: dict[str, str]) -> list[dict]:
    items = []
    for path in sorted(workspace.rglob("*")):
        if len(items) >= MAX_ARTIFACT_FILES:
            break
        relative = path.relative_to(workspace).as_posix()
        if any(part in _SKIPPED_DIRS for part in relative.split("/")[:-1]) or relative.startswith(CHECKS_DIR + "/"):
            continue
        if probe._is_reparse_or_symlink(path) or not path.is_file():
            continue
        try:
            data = path.read_bytes() if path.stat().st_size <= MAX_ARTIFACT_READ_BYTES else None
            size = path.stat().st_size
        except OSError:
            continue
        digest = hashlib.sha256(data).hexdigest() if data is not None else None
        origin = ("created" if relative not in baseline else
                  "unchanged" if digest == baseline[relative] else "modified")
        text = _read_text(path)
        items.append({"path": relative, "size": size, "sha256": digest, "origin": origin,
                      "excerpt": repo.redact(text[:ARTIFACT_EXCERPT_CHARS], ARTIFACT_EXCERPT_CHARS)
                      if text is not None else None})
    return items
