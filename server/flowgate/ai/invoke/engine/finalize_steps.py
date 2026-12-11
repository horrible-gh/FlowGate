"""Run finalization, the prepare steps (`finalize_steps.py`).

The timeout diagnostics that separate "made no progress" from "hit the absolute ceiling", the handoff
note a previous timeout leaves, and the individual steps `_finalize_run` runs under the retryable terminal boundary: the messages,
the stop classification, the source and chat-run closes, the diagnostics, the review checkpoint,
the scratch settlement and its audit log, and the test-gate auto-resume.

Moved out of finalize.py as is; finalize.py re-exports every name defined here.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional

from flowgate.workspace.document.repository import documents as db_docs
from flowgate.infra.storage import paths as storage_paths
from flowgate.ai.invoke.engine.providers import terminal
from flowgate.ai.invoke.engine import review
from flowgate.ai.invoke.engine.runtime import (
    SOURCE_DIRTY_FILES_LIMIT,
    TEST_RUN_PENDING_STOP_CODE,
    _absolute_cap_sec,
    _mark_scratch_completed,
    _safe_scratch_log,
    _svc,
    logger,
)
from flowgate.ai.invoke.engine.finalize_stop import (
    _resolve_stop_code,
    _stop_reason_text,
    is_resumable,
)


# ── the earlier implementation: the durable reading of a watchdog stop ───────────────
# 's verdict lives in `run["watchdog_kill"]`, and every number in it is an offset
# from a monotonic clock that means nothing once this process is gone. These helpers
# turn it into the pair that goes on the row: a fixed vocabulary the next step can
# branch on, and one sentence a person can read.
#
# The sentence is English, like `stop_reason` — the column right beside it, written by
# `_stop_reason_text`, and read by the same UI. A stored row has no locale to be written
# in; the rework block that quotes this line localizes its own labels around it (§4-5).
_TIMEOUT_KINDS = ("no_progress", "absolute_cap")


def _format_span(seconds: int) -> str:
    """Short, stable reading of a duration — whole minutes once there is one."""
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} sec"
    return f"{seconds // 60} min"


def _resolve_timeout_diagnostics(run: dict) -> tuple[Optional[str], Optional[str]]:
    """`(timeout_kind, timeout_diagnosis)` for a finished run, or `(None, None)`.

    Called once from `_finalize_run` AFTER `duration_ms` is fixed, so the total this
    sentence quotes is exactly the total the row stores. Two rounding rules matter:
    `duration_ms` is floored to whole seconds, and the stalled window is then clamped to
    that total. The watchdog measured its own number one poll before finalize measured
    the total, so without the clamp a boundary case can print a stall longer than the run
    that contains it.

    A run with no watchdog mark — a plain `communicate()` expiry, an API-mode run, any row
    written before the earlier implementation — returns `(None, None)`. That NULL is the third state:
    not "unknown kind of stall", but "nothing watched this one".
    """
    kill = run.get("watchdog_kill")
    if not isinstance(kill, dict):
        return None, None
    kind = kill.get("kind")
    if kind not in _TIMEOUT_KINDS:
        return None, None
    total_sec = max(0, int(run.get("duration_ms") or 0) // 1000)
    stalled_sec = min(max(0, int(kill.get("stalled_sec") or 0)), total_sec)
    evidence = kill.get("progress_evidence")
    detail = (" Progress evidence: " + json.dumps(evidence, ensure_ascii=True, sort_keys=True)
              if isinstance(evidence, dict) else "")
    if kind == "absolute_cap":
        # §2-2: a run that was still producing when it hit the ceiling must NOT be filed as
        # stalled. The observation count is the evidence, and it is honest about the blind
        # case too (a run whose samples never read stops here with 0 observations).
        cap_sec = int(kill.get("absolute_cap_sec") or _absolute_cap_sec())
        return kind, (
            f"Reached the {_format_span(cap_sec)} absolute run ceiling after "
            f"{_format_span(total_sec)}; not a no-progress stop "
            f"(progress observations: {int(kill.get('progress_observations') or 0)})." + detail
        )
    return kind, (
        f"No document registration, source change or effective Self-check progress during the last "
        f"{_format_span(stalled_sec)} of {_format_span(total_sec)} total." + detail
    )


def previous_timeout_handoff(group_id: str, doc_ref: Optional[str] = None) -> Optional[dict]:
    """What the run right before this one left behind — but only if it timed out (§4-1/2).

    Read while the rework prompt is being assembled, which is before the new run has a row
    of its own (finalize writes that), so "the latest finished row" really is the previous
    hop. Exactly ONE row is considered: if the newest run exited cleanly this returns None
    even when an older timeout sits behind it, because a stop that has already been
    superseded is not a handoff.

    Returns None for every other shape too — no row at all, a cancel, a fast_fail, another
    group, another document — and that None is what keeps the existing rework prompt
    byte-identical for every run that is not resuming a timeout.

    Never raises. A handoff is an aid; if the row cannot be read the worker gets exactly
    the prompt it would have got before this existed.
    """
    try:
        from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs

        row = db_runs.latest_finished_for_group(group_id, doc_ref=doc_ref)
    except Exception:
        logger.warning("ai-invoke previous-run handoff lookup failed for group %s",
                       group_id, exc_info=True)
        return None
    if not row:
        return None
    if row.get("end_reason") != "timeout" and row.get("stop_code") != "timeout":
        return None
    source_dirty = row.get("source_dirty")
    return {
        "run_id": row.get("run_id"),
        "finished_at": row.get("finished_at"),
        "timeout_kind": row.get("timeout_kind"),
        "timeout_diagnosis": row.get("timeout_diagnosis"),
        # Three states, kept apart: True (files below), False (the tree was clean), None
        # (the run could not read git at all, so nothing is claimed either way).
        "source_dirty": None if source_dirty is None else bool(source_dirty),
        # A dirty run with an empty list stays dirty — the block says so rather than
        # inventing file names for it.
        "source_dirty_files": (
            list(row.get("source_dirty_files") or [])[:SOURCE_DIRTY_FILES_LIMIT]
            if source_dirty else []
        ),
    }


def _auto_resume_test_gate_chain(run: dict) -> None:
    """Best-effort finalization hook for the test-gate continuation.

    ``test_run_service.continue_chain_after_test_gate`` owns the decision (gate passed?
    target beyond the TSR?) and enters the ordinary resume_chain CAS path; the test-result
    side calls the same function, so whichever end of the race sees both facts first
    resumes and the paused-row CAS turns the other into a no-op.
    """
    if run.get("stop_code") != TEST_RUN_PENDING_STOP_CODE:
        return
    doc_id = run.get("test_gate_doc_id")
    if not doc_id:
        return
    try:
        from flowgate.delivery.verify.runs import service as test_run_service

        test_run_service.resume_test_gate_chain_for_hop(
            doc_id,
            api_base_url=run.get("api_base_url"),
            locale=run.get("continuation_locale"),
        )
    except Exception:
        logger.warning("test-gate auto-resume failed for %s", run.get("run_id"), exc_info=True)


def _finalize_messages(run: dict) -> None:
    if not run.get("last_message") and run.get("last_message_seen"):
        run["last_message"] = run["last_message_seen"]
        run["last_message_received"] = True
    if not run.get("chain_docs_accounted"):
        run["chain_docs_reached"] = (
            int(run.get("chain_docs_reached") or 0) + int(run.get("docs_reached") or 0)
        )
        run["chain_docs_accounted"] = True


def _finalize_stop(run: dict, respawn_pending: bool) -> None:
    code = _resolve_stop_code(run, respawn_pending)
    reason = _stop_reason_text(code, run)
    if not run.get("post_process_recovered"):
        run.update(stop_code=code, resumable=is_resumable(code), stop_reason=reason)


# ── the earlier change the earlier implementation (A-1): delete a run scratch only once its submission settled ──
# `outcome == "complete"` says the run's judge was satisfied; it never said the LAST thing
# the worker produced reached the server. the review reproduced the gap: a run whose final
# rework hop failed with a 403 still read `complete` (a stale review-count judge), so its
# unsubmitted draft was deleted with the run scratch. The delete branch now additionally
# needs a settled submission, read from durable state, and everything else takes the
# existing retained path (`scratch_retained` + the system scratch TTL sweep).
#
# "settled" is decided by ORDER, not by presence. accepted any reached
# document (or a re-asked judge) as proof, so "submit OK -> revise -> last submit 403/422"
# deleted the newest, unsubmitted draft. The run's submission ledger
# (submission_ledger.py) keeps every attempt in order; the scratch goes only when the
# current hop has no failure, or when a success that is still durable in the documents
# table came AFTER the last failure.
#
# "settled" no longer means "delete now". It only decides whether the
# run left unsubmitted drafts behind (`scratch_retained`, the carry-over source). The
# directory of every run, settled or not, is removed only by the retained sweep once the
# system scratch retention (scratch_ttl_value/unit) has passed.


def _verified_success(run: dict, event: dict) -> tuple[bool, str]:
    """Is this success event still true in durable state? `(ok, why_not)`."""
    doc_id = event.get("doc_id")
    if not doc_id:
        # A chat turn / sequence edit carries no document. Its order is proven by the
        # ledger; its durability only by the hop's own engine judge, re-asked now.
        judge = run.get("completion_oracle")
        if run.get("scope_oracle_run") and judge is not None and _oracle_hop_fresh(run):
            return (True, "") if bool(judge()) else (False, "judge_not_satisfied")
        return False, "success_without_document"
    allowed = {d for d in (event.get("token_doc_ref"), run.get("doc_ref")) if d}
    allowed.update(run.get("reached_doc_ids") or [])
    if event.get("action") != "new" and allowed and doc_id not in allowed:
        return False, "success_for_other_document"
    doc = db_docs.get_by_id(doc_id)
    if not doc:
        return False, "success_document_missing"
    recorded = event.get("revision_no")
    if recorded is not None and int(doc.get("revision_no") or 0) < int(recorded):
        return False, "success_revision_rolled_back"
    return True, ""


def _oracle_hop_fresh(run: dict) -> bool:
    return (
        run.get("oracle_hop_kind") is None
        or run.get("hop_kind") is None
        or run.get("oracle_hop_kind") == run.get("hop_kind")
    )


def _ordered_settlement(run: dict, evidence: dict, *, prefix: str = "") -> tuple[bool, str]:
    """The ledger rule shared by single runs and review-loop hops."""
    from flowgate.ai.invoke.engine import submission_ledger

    events = submission_ledger.hop_events(run)
    failures = [e for e in events if not e.get("ok")]
    successes = [e for e in events if e.get("ok")]
    evidence["submission_events"] = len(events)
    if run.get(submission_ledger.DROPPED_KEY):
        evidence["submission_events_dropped"] = int(run.get(submission_ledger.DROPPED_KEY) or 0)
    if failures:
        last_failure = failures[-1]
        evidence["last_failure_status"] = last_failure.get("status")
        evidence["last_failure_seq"] = last_failure.get("seq")
    if successes:
        evidence["last_success_seq"] = successes[-1].get("seq")
    register_errors = run.get("register_errors") or []
    if not failures:
        if register_errors:
            # An error the ledger never saw (older caller, overflow): its place in the order
            # is unknown, so nothing proves the newest draft went in.
            return False, f"{prefix}registration_error_unordered"
        if run.get(submission_ledger.DROPPED_KEY):
            return False, f"{prefix}submission_ledger_overflow"
        return True, f"{prefix}{'submitted' if successes else 'no_registration_error'}"
    after = [e for e in successes if int(e.get("seq") or 0) > int(failures[-1].get("seq") or 0)]
    if not after:
        return False, f"{prefix}last_submission_failed"
    ok, why_not = _verified_success(run, after[-1])
    if not ok:
        evidence["success_check"] = why_not
        return False, f"{prefix}submission_after_error_unverified"
    return True, f"{prefix}submitted_after_error"


def _submission_settlement(run: dict) -> tuple[bool, str, dict]:
    """`(settled, reason, evidence)` for a finished run. Never raises, never writes.

    * not `complete`                       -> not settled (`non_complete_outcome`)
    * a document review loop               -> the loop checkpoint for THIS hop must have
      recorded durable progress (`last_hop_outcome == "succeeded"`); a failed or
      unconfirmed last hop keeps the scratch whatever the run-level outcome says. Then the
      ordered rule below runs on this hop's events as well.
    * ordered rule (submission_ledger)     -> settled when this hop recorded no failed
      submission (and no unordered `register_errors`), or when the LAST success came after
      the LAST failure and is still true in the documents table (same document as the
      token / run, revision not behind what the server answered). A success first and a
      failure last is NOT settled — the newest draft is the one that did not go in.
    """
    register_errors = run.get("register_errors") or []
    evidence: dict = {
        "outcome": run.get("outcome"),
        "hop_kind": run.get("hop_kind"),
        "register_errors": len(register_errors),
        "oracle_scope": run.get("oracle_scope"),
    }
    try:
        if run.get("outcome") != "complete":
            return False, "non_complete_outcome", evidence
        loop = run.get("document_review_loop")
        if loop:
            evidence.update({
                "loop_stage": loop.get("current_stage"),
                "loop_last_hop_kind": loop.get("last_hop_kind"),
                "loop_last_hop_outcome": loop.get("last_hop_outcome"),
                "loop_stop_reason": loop.get("stop_reason"),
            })
            if not run.get("document_review_loop_checkpointed"):
                return False, "review_loop_hop_unconfirmed", evidence
            # `document_review_loop_checkpointed` is set right after THIS hop's checkpoint
            # and cleared at every stage switch, so the row below describes the last hop.
            if loop.get("last_hop_outcome") != "succeeded":
                return False, "review_loop_hop_failed", evidence
            settled, reason = _ordered_settlement(run, evidence, prefix="review_loop_")
            return settled, ("review_loop_hop_succeeded" if reason in (
                "review_loop_submitted", "review_loop_no_registration_error") else reason), evidence
        settled, reason = _ordered_settlement(run, evidence)
        return settled, reason, evidence
    except Exception:
        logger.warning("ai-invoke %s: submission settlement check failed", run.get("run_id"),
                       exc_info=True)
        return False, "settlement_check_failed", evidence


def _retained_manifest_reason(run: dict, scratch: Path) -> str:
    """Why `_mark_scratch_completed` refused, instead of the old `non_complete_outcome`.

    A-2/C4: a complete run whose manifest was missing was logged as if its outcome
    had been the problem. Re-reading the validator is read-only and names the real cause.
    """
    try:
        from flowgate.ai.invoke.engine.runtime import _validate_scratch_manifest

        manifest, reason = _validate_scratch_manifest(run["project_id"], run["run_id"], scratch)
    except Exception:
        return "manifest_unreadable"
    if manifest is None:
        reason = str(reason)
        return reason if reason.startswith("manifest") else f"manifest_{reason}"
    # Valid manifest, yet the completion stamp was refused: a pending delete journal, a
    # busy journal lock or a failed atomic replace (runtime logs which at WARNING).
    return "manifest_update_failed"


def _scratch_audit_log(run: dict, action: str, reason: str, evidence: dict,
                       manifest_updated: bool) -> None:
    """One durable line per run scratch decision.

    `_safe_scratch_log` writes at INFO, which the server's file log does not keep (the review
    §0-5: zero `ai-invoke scratch` lines in a 22.7 MB day). This line is WARNING so the
    deletion or retention and its reason survive the process. Identifiers and counters
    only — no token, prompt, path outside the managed root or file content.
    """
    payload = {
        "run_id": run.get("run_id"),
        "action": action,
        "reason": reason,
        "manifest_updated": bool(manifest_updated),
        "token_id": run.get("token_id"),
        **{key: value for key, value in evidence.items() if value is not None},
    }
    run["scratch_cleanup"] = payload
    try:
        logger.warning("ai-invoke scratch audit %s", json.dumps(payload, ensure_ascii=True,
                                                               sort_keys=True, default=str))
    except Exception:
        pass


def _finalize_scratch(run: dict) -> None:
    if not terminal.check_owner(run):
        run["scratch_retained"] = run.get("scratch_dir")
        return
    scratch = Path(run["scratch_dir"])
    completed_at = datetime.now(timezone.utc).isoformat()
    # Stamped whatever happens next: the retained sweep measures its TTL from it.
    manifest_updated = _mark_scratch_completed(
        run["project_id"], run["run_id"], scratch, completed_at, run.get("execution_nonce")
    )
    settled, settle_reason, evidence = _submission_settlement(run)
    evidence["submission"] = settle_reason
    # finalize never deletes the run scratch. Before this, a complete run
    # with a settled submission was removed right here, so the system scratch retention
    # (scratch_ttl_value/unit) never applied to it and notes, drafts and logs that lived only
    # in the scratch were lost at once. Every outcome now keeps the directory; the retained
    # sweep (_cleanup_retained_scratches) removes it once `completed_at` (stamped above) or
    # the durable finished_at is older than the current system retention.
    if run["outcome"] != "complete":
        cleanup_reason = "non_complete_outcome"
    elif not manifest_updated:
        cleanup_reason = _retained_manifest_reason(run, scratch)
    elif not settled:
        cleanup_reason = settle_reason
    else:
        cleanup_reason = "settled_retention_active"
    if settled and manifest_updated:
        # `scratch_retained` keeps its meaning "unsubmitted drafts were left behind": it
        # drives the next run's carry-over (carryover._previous_run_problem) and the
        # retained-path notice. A settled run has nothing to hand over, so it stays empty
        # while the directory itself waits for the TTL sweep like every other run scratch.
        run["scratch_retained"] = None
    else:
        try:
            run["scratch_retained"] = storage_paths.to_storage_relative(scratch, run["project_id"])
        except Exception:
            run["scratch_retained"] = run["scratch_dir"]
    _safe_scratch_log(run["project_id"], run["run_id"], scratch, "retained", cleanup_reason)
    _scratch_audit_log(run, "retained", cleanup_reason, evidence, manifest_updated)


def _finalize_source(run: dict) -> None:
    if run.get("post_process_recovered"):
        return
    access = _source_access(run)
    if access == "read":
        # A read-mode run cannot change source: no worktree query, nothing spilled.
        _set_source_spill(run, None if run.get("dirty_baseline") is None else [])
        return
    if access == "read_write" and run.get("action_scope") == "chat":
        # Measured once after the run's commands are closed (record_deferred_source).
        run["source_measure_deferred"] = True
        return
    _record_status_paths(run)


def _source_access(run: dict) -> Optional[str]:
    """The run token's source access: read / read_write / execute; None otherwise or on failure."""
    token_id = run.get("token_id")
    if not token_id:
        return None
    try:
        from flowgate.account.identity.repository import tokens as db_tokens
        token = db_tokens.get_by_id(str(token_id))
    except Exception:
        return None
    if not token:
        return None
    if token.get("source_access") == "read" and token.get("command_access"):
        return "execute"
    return token.get("source_access")


def _set_source_spill(run: dict, spilled: Optional[list[str]]) -> None:
    if spilled is None:
        run["source_dirty"], run["source_dirty_files"] = None, []
    else:
        run["source_dirty"] = bool(spilled)
        run["source_dirty_files"] = spilled[:SOURCE_DIRTY_FILES_LIMIT]


def _record_status_paths(run: dict) -> None:
    baseline = run.get("dirty_baseline")
    now_paths = _svc()._git_status_paths(Path(run["source_root"]) if run.get("source_root") else None)
    if baseline is None or now_paths is None:
        _set_source_spill(run, None)
    else:
        _set_source_spill(run, sorted(now_paths - baseline))


def record_deferred_source(run: dict, status: Optional[tuple] = None) -> None:
    """Record a deferred edit-mode chat spill once.

    ``status`` = ``(tracked, untracked)`` from the commit's ``git status -z -uall`` of the
    run's source root; without it the tree is queried here. Baseline entries are
    ``git status --porcelain`` lines, so a collapsed ``dir/`` covers the files under it.
    """
    if not run.pop("source_measure_deferred", False):
        return
    if status is None:
        _record_status_paths(run)
        return
    baseline = run.get("dirty_baseline")
    if baseline is None:
        _set_source_spill(run, None)
        return
    known = {_porcelain_path(entry) for entry in baseline}
    dirs = tuple(entry for entry in known if entry.endswith("/"))
    tracked, untracked = status
    spilled = [path for path in tracked if path not in known]
    spilled += [path for path in untracked if path not in known and not path.startswith(dirs)]
    _set_source_spill(run, sorted(set(spilled)))


_C_ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}


def _porcelain_path(entry: str) -> str:
    """A non-``-z`` porcelain path as ``-z`` prints it: a rename's target, C-unquoted."""
    if " -> " in entry:
        entry = entry.split(" -> ", 1)[1]
    if len(entry) < 2 or entry[0] != '"' or entry[-1] != '"':
        return entry
    body, out, i = entry[1:-1], bytearray(), 0
    while i < len(body):
        octal = body[i + 1:i + 4]
        if body[i] == "\\" and len(octal) == 3 and all(c in "01234567" for c in octal):
            out.append(int(octal, 8) & 0xFF)
            i += 4
        elif body[i] == "\\" and body[i + 1:i + 2] in _C_ESCAPES:
            out.append(_C_ESCAPES[body[i + 1]])
            i += 2
        else:
            out += body[i].encode("utf-8")
            i += 1
    return out.decode("utf-8", errors="replace")


def _finalize_chat_run(run: dict) -> None:
    """close the run's open command requests, then measure its changes.

    Commands first: nothing of a finished run may stay pending or running, and the end
    snapshot must not race a test still writing files. Both halves are chat-only.
    """
    if run.get("action_scope") != "chat" or run.get("post_process_recovered"):
        return
    from flowgate.interaction.chat.runtime import (
        command as chat_command_service,
        run_changes as chat_run_changes_service,
    )

    try:
        chat_command_service.cancel_for_run(run["run_id"])
    except Exception:
        logger.warning("chat command cleanup failed for %s", run.get("run_id"), exc_info=True)
    record_deferred_source(run)
    chat_run_changes_service.finalize_run(run)


def _finalize_diagnostics(run: dict) -> None:
    run["duration_ms"] = int((time.monotonic() - run["started_mono"]) * 1000)
    run["timeout_kind"], run["timeout_diagnosis"] = _resolve_timeout_diagnostics(run)


def _finalize_review_checkpoint(run: dict) -> None:
    if run.get("document_review_loop") and not run.get("document_review_loop_checkpointed"):
        try:
            review._checkpoint_document_review_loop(run)
        except Exception as exc:
            logger.exception("document review-loop checkpoint failed for %s", run["run_id"])
            review.force_stop_loop_after_checkpoint_failure(run, exc)
