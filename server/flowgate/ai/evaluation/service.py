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

import copy
import json
import logging
import threading
import time
from flowgate.ai.providers.lifecycle import synchronized
import uuid
from pathlib import Path

from flowgate.infra.events.publisher import FlowEvent, broadcast_event_threadsafe, publish_event_threadsafe
from flowgate.ai.evaluation.repository import ai_evaluations as repo
from flowgate.infra.db.connection import now_iso
from flowgate.shared import locale as request_locale
from flowgate.ai.providers import connection_test as connection
from flowgate.ai.invoke.engine import runtime as probe

logger = logging.getLogger(__name__)

# The evaluation pieces moved to the modules below; every name stays importable from this module.
from flowgate.ai.evaluation.limits import (
    ARTIFACT_EXCERPT_CHARS, CHECK_COMMAND_MAX, CHECK_OUTPUT_TAIL_CHARS, CHECK_TIMEOUT_SEC, CHECKS_DIR,
    CHECKS_UNTRUSTED, CONSTRAINTS_FILE, CRITERIA, CRITERION_KEYS, INSTRUCTION_FILE, MAX_ARTIFACT_FILES,
    MAX_ARTIFACT_READ_BYTES, MAX_CONSTRAINTS, MAX_TASK_FILE_CHARS, MAX_TASK_FILES, MODEL_MAX_TOKENS, OUTPUT_DIR,
    PREPARE_TIMEOUT_SEC, RESPONSE_FILE, REVIEW_ARTIFACT_BUDGET_CHARS, REVIEW_TIMEOUT_SEC, SAMPLE_DIR, SCOPE,
    SET_CONSTRAINT_MAX, SET_CONSTRAINTS_MAX, SET_CRITERION_MAX, SET_INSTRUCTION_MAX, SET_NAME_MAX, STDLIB_NOTE,
    TARGET_COMMAND_RUNTIME, TARGET_COMMAND_TIMEOUT_SEC, TARGET_FILE_BUDGET_CHARS, TARGET_FILE_NAMES_MAX,
    TARGET_LIMIT_MINUTES, TARGET_LIMIT_OMITTED, TARGET_MAX_ROUNDS, TARGET_RUNS_PER_ROUND, TARGET_SANDBOX,
    TARGET_TIMEOUT_SEC, TASK_INSTRUCTION_MAX, EvaluationError, _LANGUAGES, _PATH_PART, _SKIPPED_DIRS, _StageFailed,
)
from flowgate.ai.evaluation.parsing import (
    _check_command, _json_object, _parse_checks, _parse_review, _parse_task, _safe_path, _task_files, _text,
)
from flowgate.ai.evaluation.sets import (
    _checks_of, _checks_value, _criteria_value, _file_list, _files_value, _package_fields, _set_checks,
    _set_constraints, _set_criteria, _set_fields, _set_files, _set_package, _set_public, _text_error, create_set,
    delete_set, list_sets, update_set,
)
from flowgate.ai.evaluation.artifacts import (
    _collect, _materialize, _read_text, _write_answer_files, _write_checks, _write_inside,
)
from flowgate.ai.evaluation.prompts import (
    _ENDED_BY_TEXT, _check_run_text, _criteria_lines, _eval_dir_name, _fence, _local_cli, _minutes,
    _prepare_prompt, _review_prompt, _round_prompt, _rounds_text, _starting_files_text, _target_criteria,
    _target_prompt, _with_stdlib_note, _workspace_files_text,
)
from flowgate.ai.evaluation.commands import (
    _FAILED, _FENCE_LINE, _OK, _RAN, _answer_directives, _check_run, _command_env, _command_output,
    _duration_ms, _queue_command, _run_checks, _run_target_command, _target_argv, _target_command_argv,
    _unittest_counts,
)
from flowgate.ai.evaluation.rounds import _REASON_CODE, _call, _failure_reason, _target_timing, _text_rounds

_RUNS: dict[str, dict] = {}
_RUNS_LOCK = threading.RLock()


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
                     "language": _LANGUAGES.get((locale or "").split("-")[0].lower(), "English"),
                     "locale": request_locale.normalize(locale) if locale else request_locale.current_locale()}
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
                                                 limit_sec, target_started, run_id, execution_nonce,
                                                 state.get("locale"))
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
            check_run = _run_checks(evaluation_id, scratch, workspace, task["checks"], handle, state.get("locale"))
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
