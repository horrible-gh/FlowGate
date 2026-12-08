"""Durable hop-handoff bookkeeping: the handoff bundle and row, the parked-stop settle, the auto-resume queue accessors and the paused-row readers.

Moved out of chain.py as is; chain.py re-exports every name defined here.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional
from flowgate.infra.db.connection import now_iso

from flowgate.ai.invoke.engine import finalize
from flowgate.ai.invoke.engine.providers import terminal
from flowgate.ai.invoke.engine import review
from flowgate.ai.invoke.engine.runtime import (
    HOP_HANDOFF_GRACE_SEC,
    HOP_HANDOFF_INTERRUPTED_STOP_CODE,
    HOP_HANDOFF_STOP_CODE,
    PARK_NOTIFY_STOP_CODES,
    QUESTION_ANSWER_UNVERIFIED_STOP_CODE,
    REVIEW_NO_VERDICT_STOP_CODE,
    _actual_work_executor_provider_id,
    _auto_resume_lock,
    _svc,
    excerpt,
    logger,
)


def _carry(pending: dict, pending_key: str, run: dict, run_key: str):
    """The queued value when the queue has one, otherwise the run's.

    `is not None` rather than truthiness on purpose: chain_docs_reached=0 and
    provider_pinned=False are real values, not "unset".
    """
    value = pending.get(pending_key)
    return value if value is not None else run.get(run_key)


def _carry_work_executor_provider_id(pending: dict, run: dict) -> Optional[str]:
    """work_executor_provider_id survives on KEY PRESENCE, not `_carry`'s None-check.

    Every other field above treats a stored `None` as "unset, ask the run" — but for this
    field `None` is itself a legitimate CAPTURED value: an existing pre-migration paused row
    (the new column defaults to NULL), or a captured provider later deleted (the FK's
    `ON DELETE SET NULL`), both mean "captured — nobody" — not "never captured".
    Re-deriving from `run` in either case reaches into the CURRENT hop's own run, which —
    once the chain has moved on to its review/rework hop — is the reviewer's own run, not
    the work hop's; that reviewer would then be captured as the work executor and a
    following rework would wrongly land on the reviewer instead of the original author
    (human rejection 2026-09-21, rej_01M31D24MZB58B80). Only a truly absent key — the plain
    inbox handoff payload, which carries no gate fields at all — means "not yet captured".
    """
    if "work_executor_provider_id" in pending:
        return pending.get("work_executor_provider_id")
    return _actual_work_executor_provider_id(run)


def _handoff_bundle(pending: dict, run: Optional[dict]) -> dict:
    """The queued intent plus this hop's session picks = one set that revives the next hop.

    The payload inbox enqueues has no provider pin, handoff note, or hop budget: those
    ride the run rather than the token, hop to hop. The durable row is only meaningful
    when both halves are joined — storing only half drops a resume back to the project
    default provider and an empty note (the defect 0365 hit).
    """
    run = run or {}
    return {
        "doc_ref": pending.get("doc_ref") or run.get("doc_ref"),
        # Preserve run-to-end as None in the durable handoff row.
        "to_end": bool(pending.get("to_end") or run.get("target_to_end")),
        "target_seq": (
            None
            if pending.get("to_end") or run.get("target_to_end")
            else pending.get("target_seq")
        ),
        "review_mode": bool(pending.get("review_mode")),
        "instruction_mode": (
            pending.get("instruction_mode") or run.get("continuation_instruction_mode")
        ),
        "auto_approve_item_seqs": (
            pending.get("auto_approve_item_seqs")
            if pending.get("auto_approve_item_seqs") is not None
            else run.get("continuation_auto_approve_item_seqs")
        ),
        "locale": pending.get("locale") or run.get("continuation_locale") or "ko",
        "issued_to": pending.get("issued_to") or run.get("issued_to"),
        "api_base_url": pending.get("api_base_url") or run.get("api_base_url"),
        # the queued value wins when it has one. The inbox's payload never carries
        # these (they ride the run), so a plain inbox handoff still reads them off the run
        # exactly as before — but a gate bundle DOES carry them, and it must not be
        # overwritten by a review/rework hop's run, which is mode="single" and holds None
        # for every continuous-only field. That overwrite is precisely how a chain reviews
        # its first step and then silently stops reviewing.
        "provider_overrides": _carry(pending, "provider_overrides",
                                     run, "continuation_provider_overrides"),
        "base_provider_id": _carry(pending, "base_provider_id",
                                   run, "continuation_base_provider_id"),
        # the provider that ACTUALLY produced
        # this hop's work, kept separately from base_provider_id (the header/default). Once
        # the bundle has captured it, this keeps that captured value instead of letting a
        # LATER hop's own run overwrite the original author — a review/rework hop's own run
        # DOES populate run["provider_id"] (with the reviewer's own provider, once that hop
        # itself executes), so the guard here is the `pending` value taking precedence, not
        # the run's value being absent.
        # rev4 (human rejection 2026-09-21, rej_01M31D24MZB58B80): "captured" is decided by
        # KEY PRESENCE, not `is not None` — see _carry_work_executor_provider_id.
        "work_executor_provider_id": _carry_work_executor_provider_id(pending, run),
        "provider_pinned": _carry(pending, "provider_pinned",
                                  run, "continuation_provider_pinned"),
        "note_overrides": _carry(pending, "note_overrides",
                                 run, "continuation_note_overrides"),
        "default_note": _carry(pending, "default_note", run, "continuation_default_note"),
        "step_timeout_sec": _carry(pending, "step_timeout_sec",
                                   run, "continuation_step_timeout_sec"),
        # flowgate.default.0443 T0002 (R0001): the "재시작 횟수" pick carries forward
        # the same way the budget pick above does — dropped here, a re-spawned hop
        # silently falls back to RESTART_MAX_ATTEMPTS_DEFAULT.
        "restart_max_attempts": _carry(pending, "restart_max_attempts",
                                       run, "continuation_restart_max_attempts"),
        # 0414 P0007 handoff point 3·4: the two [검수] maps join the durable bundle. DB0009 §5-3
        # calls omitting them the worst of the I3 violations — a lost provider means a
        # pricier resume, a lost review selection means "approved with nobody reviewing it".
        "review_count_overrides": _carry(pending, "review_count_overrides",
                                         run, "continuation_review_count_overrides"),
        "reviewer_overrides": _carry(pending, "reviewer_overrides",
                                     run, "continuation_reviewer_overrides"),
        "requested_ai_group_id": _carry(pending, "requested_ai_group_id", run, "requested_ai_group_id"),
        "reworker_provider_id": _carry(pending, "reworker_provider_id", run, "continuation_reworker_provider_id"),
        "chain_id": _carry(pending, "chain_id", run, "chain_id"),
        "chain_docs_target": _carry(pending, "chain_docs_target", run, "chain_docs_target"),
        "chain_docs_reached": _carry(pending, "chain_docs_reached", run, "chain_docs_reached"),
        "stop_run_id": run.get("run_id"),
    }


def _write_handoff_row(
    group_id: Optional[str],
    pending: dict,
    run: Optional[dict],
    *,
    stop_code: str = HOP_HANDOFF_STOP_CODE,
) -> None:
    """Record the handoff intent as a system stop row.

    Upholds invariant I3: this upsert overwrites every column, so omitting even one drops
    a resume to the default provider / empty note. A stop row a person created
    (stop_kind='user') is left alone: a user pause outranks a system row.
    Best effort — a failed write must never kill a chain that is running.
    """
    if not group_id:
        return
    bundle = _handoff_bundle(pending, run)
    if not bundle.get("doc_ref") or not bundle.get("issued_to"):
        return
    try:
        from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused

        existing = db_paused.get_by_group(group_id)
        if existing is not None and (existing.get("stop_kind") or "user") != "system":
            return
        stamp = now_iso()
        db_paused.upsert(
            group_id=group_id,
            doc_ref=bundle["doc_ref"],
            paused_by=bundle["issued_to"],
            paused_at=stamp,
            continuation_target_seq=bundle.get("target_seq"),
            docs_target=(run or {}).get("docs_target"),
            docs_reached=int((run or {}).get("docs_reached") or 0),
            chain_id=bundle.get("chain_id"),
            chain_docs_target=bundle.get("chain_docs_target"),
            chain_docs_reached=int(bundle.get("chain_docs_reached") or 0),
            stop_kind="system",
            stop_code=stop_code,
            stop_run_id=bundle.get("stop_run_id"),
            stop_last_message_excerpt=(
                review._review_no_verdict_excerpt(run) if stop_code == REVIEW_NO_VERDICT_STOP_CODE
                else excerpt((run or {}).get("last_message"))
            ),
            requested_ai_group_id=bundle.get("requested_ai_group_id"),
            continuation_reworker_provider_id=bundle.get("reworker_provider_id"),
            continuation_base_provider_id=bundle.get("base_provider_id"),
            continuation_provider_pinned=bundle.get("provider_pinned"),
            continuation_provider_overrides=bundle.get("provider_overrides"),
            # the actual work-hop executor rides
            # this row too, or a restart-triggered resume loses it and resolve_step_executor
            # falls back to the header default (the exact bug this TR fixes).
            continuation_work_executor_provider_id=bundle.get("work_executor_provider_id"),
            continuation_default_note=bundle.get("default_note"),
            continuation_note_overrides=bundle.get("note_overrides"),
            continuation_instruction_mode=bundle.get("instruction_mode"),
            continuation_auto_approve_item_seqs=bundle.get("auto_approve_item_seqs"),
            continuation_step_timeout_sec=bundle.get("step_timeout_sec"),
            continuation_restart_max_attempts=bundle.get("restart_max_attempts"),
            #  W2/W4: written on EVERY handoff settlement and every system park.
            # These two run on every hop, so a miss here loses the selection from the second
            # hop onward — the quietest possible way to break invariant R1.
            continuation_review_count_overrides=bundle.get("review_count_overrides"),
            continuation_reviewer_overrides=bundle.get("reviewer_overrides"),
        )
    except Exception:  # noqa: BLE001 — the record is an aid, not a precondition
        logger.warning("ai-invoke handoff row write failed for %s", group_id, exc_info=True)
        return False


def _clear_handoff_row(group_id: Optional[str], stop_run_id: Optional[str]) -> None:
    """Call only after the follow-up hop has actually started.

    delete_system_stop removes only the **system** row for that stop_run_id — a pause a
    person pressed meanwhile, or a newer stop row, survives.
    """
    if not group_id or not stop_run_id:
        return
    try:
        from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused

        db_paused.delete_system_stop(group_id, stop_run_id)
    except Exception:  # noqa: BLE001
        logger.warning("ai-invoke handoff row cleanup failed for %s", group_id, exc_info=True)


def _resettle_stop_after_park(run: dict, stop_code: str) -> None:
    """Decide the run's stop a SECOND time, because the gate ran after finalize.

    The order is the whole problem. `_finalize_run` goes first and, seeing a queued next hop,
    closes the run out as `hop_handoff` — "this hop produced its document; the next hop starts
    in a new worker". It writes the `ai_invoke_runs` row, fires the finished payload the
    miniplayer keeps, and settles the failure notification. ONLY THEN does
    `_maybe_auto_resume_hop` reach the review gate, and only there can the auto-approval or the
    advance actually fail. Parking a durable row with `stop_code=approve_failed` while those
    three surfaces still say "handoff" is precisely the diagnostic loss the earlier implementation reported:
    the stored run claimed the chain moved on, and the real exception — sitting in
    `review_reject_detail` since `_settle_gate_pass` — reached no one.

    So the stop is re-derived from the SAME two functions finalize used (`is_resumable`,
    `_stop_reason_text`, which now reads that detail) and the same surfaces are refreshed: the
    persisted record, the finished event, the human notification. Consistency, not a second
    opinion — one stop code, one sentence, everywhere.

    A park that does not change the verdict returns having touched nothing, which is what keeps
    the record write, the finished event and the notification exactly-once for the ordinary
    case (a run that already ended on this very code — a cancel, an inbox-tagged stop — and is
    only being parked so the chain stays resumable).
    """
    if not run or not run.get("run_id"):
        return
    if run.get("status") != "finished":
        # Not finalized yet, so nothing has been written to correct: whatever _finalize_run
        # computes next is the first and only verdict. No park path reaches here today.
        return
    before_code = run.get("stop_code")
    before_reason = run.get("stop_reason")
    run["stop_code"] = stop_code
    run["resumable"] = finalize.is_resumable(stop_code)
    run["stop_reason"] = finalize._stop_reason_text(stop_code, run)
    if run["stop_code"] == before_code and run["stop_reason"] == before_reason:
        return
    terminal.attempt(run, "park_notify:" + stop_code, lambda:
        finalize._notify_chain_failure_if_needed(
            run, notify_codes=PARK_NOTIFY_STOP_CODES, error_text=run.get("stop_reason")))
    terminal.publish(run)


def _park_handoff(run: dict, pending: dict, stop_code: str) -> None:
    """Terminus of every branch that decides not to spawn the next hop.

    Three things must happen.
      1. Leave a durable row, distinguishing the reason via stop_code, so the user can
         resume the chain from the same place. No branch disappears silently.
      2. Correct the run's OWN stop_code and, ONLY when the reason is
         `REVIEW_NO_VERDICT_STOP_CODE`, fire the failure signal (the earlier implementation — that
         section is entirely about review_no_verdict; nothing in the earlier implementation asks for the other
         six REVIEW_STOP_CODES to speak here). `_finalize_run` could only tag this hop
         `hop_handoff` — a gate bundle was already queued before it even spawned (the earlier implementation
         §2.4 "queue first, then launch"), so `respawn_pending` was true and the real
         reason (e.g. `review_no_verdict`) was not knowable yet. `_notify_chain_failure_
         if_needed` re-reads `run["stop_code"]` to decide whether to speak at all, so
         without this correction a review hop that exhausts its retries here writes a
         paused row but never raises the one required 🔔 failure signal. The check is
         NOT redundant with that function's own `stop_code in ENGINE_NOTIFY_STOP_CODES`
         gate: all seven REVIEW_STOP_CODES are members of that set (line ~199), so
         calling unconditionally here would also notify on `review_verdict_hold` /
         `review_stalled` / `review_reject_denied` / `review_reject_failed` — none of
         which the earlier implementation asked for, and the first of which is "waiting on a human answer,
         not a failure" by the exact same reasoning `question_pending` is kept silent
         (see the comment above `_notify_chain_failure_if_needed`). Every OTHER caller of
         this function already passes a stop_code (`hop_handoff_failed`, `cancelled`,
         `approve_denied`, ...) that isn't in `ENGINE_NOTIFY_STOP_CODES`, or a mode that
         isn't continuous/scope-oracle, so this stays a no-op for them regardless.
      3. Release the lease the handoff switched to releasing. _finalize_run only calls
         begin_handoff and skips release when it sees a queue, so without this the
         group's next run is blocked until the lease expires. release only deletes rows
         whose run_id matches, so calling it twice is safe (restart reclaim included).
    """
    if not terminal.claim_abandon(run):
        return
    group_id = run.get("group_id")
    # Release is owner-checked and independent of park persistence/broadcast.
    # If storage is unavailable the failed step remains retryable and visible.
    released = terminal.attempt(run, "lease_release", lambda:
        terminal.release_owned_lease(run, f"handoff_abandoned:{stop_code}"))
    run["lease_cleanup_pending"] = not released
    terminal.attempt(run, "park_row:" + stop_code, lambda:
        terminal.require_success(
            _svc()._write_handoff_row(group_id, pending, run, stop_code=stop_code), "park row persist"))
    if run.get("status") != "finished":
        run["stop_code"] = stop_code
        run["resumable"] = finalize.is_resumable(stop_code)
        run["stop_reason"] = finalize._stop_reason_text(stop_code, run)
    else:
        _resettle_stop_after_park(run, stop_code)


def startup_recover_handoffs() -> int:
    """Turn handoffs whose in-memory queue was lost to a restart into an explicit
    awaiting-resume state.

    At startup this process's ``_auto_resume`` is empty, so every ``hop_handoff`` row
    still in the table means "the process died just as it was about to spawn the next
    hop". The row is NOT deleted — that would be losing the intent. Only stop_code
    changes, taking it out of the grace check and making it a card the user can resume.
    """
    try:
        from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused

        from flowgate.ai.invoke.repository import ai_run_identity

        rows = [
            row for row in db_paused.list_all_system_stops()
            if (row.get("stop_code") or "") == HOP_HANDOFF_STOP_CODE
            # a handoff stamped with a v0.1 (aiv_) run is v0.1's to recover.
            and not ai_run_identity.foreign_run_id(row.get("stop_run_id"))
        ]
        for row in rows:
            db_paused.mark_stop_code(
                row["group_id"], HOP_HANDOFF_INTERRUPTED_STOP_CODE,
                stop_run_id=row.get("stop_run_id"),
            )
        if rows:
            logger.warning(
                "[ai_invoke] startup recovered %d interrupted hop handoff(s)", len(rows)
            )
        return len(rows)
    except Exception:  # noqa: BLE001
        logger.warning("ai-invoke handoff startup recovery failed", exc_info=True)
        return 0


def peek_auto_resume(group_id: Optional[str]) -> Optional[dict]:
    """The queued next hop for this group, WITHOUT consuming it (used by the settle judge to
    recognize a hop that handed the chain off)."""
    if not group_id:
        return None
    with _auto_resume_lock:
        return _svc()._auto_resume.get(group_id)


def pop_auto_resume(group_id: Optional[str]) -> Optional[dict]:
    if not group_id:
        return None
    with _auto_resume_lock:
        return _svc()._auto_resume.pop(group_id, None)


def _pop_auto_resume_if_same(group_id: Optional[str], expected: dict) -> bool:
    """Consume only the exact queue entry previously peeked.

    DB I/O happens between peek and consume. A producer may replace the entry during that
    window, so equality is deliberately insufficient: an identical new dict is still a new
    intent and must remain queued.
    """
    if not group_id:
        return False
    with _auto_resume_lock:
        if _svc()._auto_resume.get(group_id) is not expected:
            return False
        _svc()._auto_resume.pop(group_id, None)
        return True


def clear_auto_resume(group_id: Optional[str]) -> None:
    if not group_id:
        return
    with _auto_resume_lock:
        _svc()._auto_resume.pop(group_id, None)


def _handoff_row_in_flight(row: dict) -> bool:
    """Is this a hop handoff that is still plausibly landing?

    True only for a ``hop_handoff`` system row whose group still has a live run, or whose
    write is younger than :data:`HOP_HANDOFF_GRACE_SEC`. Anything else — a handoff the
    startup recovery re-labelled, a parked failure, a user pause — is a real card.
    """
    if (row.get("stop_kind") or "user") != "system":
        return False
    if (row.get("stop_code") or "") != HOP_HANDOFF_STOP_CODE:
        return False
    if _svc()._active_run_for_group(row.get("group_id") or "") is not None:
        return True
    stamp = row.get("updated_at") or row.get("paused_at")
    if not stamp:
        return False
    try:
        written = datetime.fromisoformat(str(stamp))
    except ValueError:
        return False
    if written.tzinfo is None:
        written = written.astimezone()
    age = (datetime.now(timezone.utc) - written.astimezone(timezone.utc)).total_seconds()
    return age < HOP_HANDOFF_GRACE_SEC


def _paused_row_stop_reason(row: dict) -> Optional[str]:
    """The sentence behind a parked chain's stop code.

    The paused row stores the code; the run that parked it stores the words — including the
    exception detail an `approve_failed` carries, now that _resettle_stop_after_park writes
    the gate's verdict back onto that run. `stop_run_id` is the join.

    The two codes must still agree. A row whose code was rewritten after the run was persisted
    — `startup_recover_handoffs` turning `hop_handoff` into `hop_handoff_interrupted` is the
    live example — would otherwise be captioned with the previous stop's sentence, which is
    worse than no sentence. Best-effort throughout: a card with no explanation still beats a
    bootstrap that 500s.
    """
    run_id = row.get("stop_run_id")
    if not run_id:
        return None
    try:
        from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs

        record = db_runs.get(run_id) or {}
    except Exception:  # noqa: BLE001
        logger.warning("paused-chain stop reason lookup failed for %s", run_id, exc_info=True)
        return None
    if (record.get("stop_code") or "") != (row.get("stop_code") or ""):
        if row.get("stop_code") == QUESTION_ANSWER_UNVERIFIED_STOP_CODE:
            # an answer's resume re-parks the row on this hold without rewriting
            # the asking hop's record, and the hold needs no run detail to be explained.
            return finalize.stop_reason_text(QUESTION_ANSWER_UNVERIFIED_STOP_CODE)
        return None
    return record.get("stop_reason")
