"""Chain control: cancel, pause, the active-run probes, auto-resume queueing and the explicit release of a paused chain.

Moved out of chain.py as is; chain.py re-exports every name defined here.
"""

from __future__ import annotations

from typing import Optional
from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.infra.db.connection import now_iso
from flowgate.ai.invoke import chat_run_hooks
from flowgate.infra.process import process_runner

from flowgate.ai.invoke.engine.runtime import group_resume_lock as _group_resume_lock
from flowgate.ai.invoke.engine.runtime import (
    REVIEW_HOP_KIND,
    REWORK_HOP_KIND,
    _actual_work_executor_provider_id,
    _auto_resume_lock,
    _http_error,
    _svc,
    logger,
)


# ── Status / cancel (scenarios 6, 8) ───────────────────────────────────
#
# `get_status` itself lives on `diagnostics.py` (the review: it is a read-only
# projection over a run, exactly diagnostics' charter) -- this module reaches it as
# `diagnostics.get_status`, the same one-way edge it already had for
# `diagnostics._run_detail_from_row`.

def _stop_resolver_continuation(run_id: str, run: Optional[dict]) -> bool:
    """F179-2: a stop also ends the server going on with a person's conflict resolve from this run (also
    while it waits for the next run, when the run shown is already over). The screen may still show an
    earlier run of the resolve when the server has gone on to the next: that next run is stopped too."""
    if run is not None and (run.get("action_scope") != "resolve_conflict" or run.get("merge_id") is None):
        return False
    try:
        from flowgate.delivery.gate.merge import resolver_continue
        current = resolver_continue.stop(run_id, None if run is None else run.get("merge_id"))
    except Exception:
        logger.warning("ai-invoke %s: resolver continuation stop failed", run_id, exc_info=True)
        return False
    if current and current != run_id:
        # resolver_continue.LOCK is free here (its lock order: no run lookup while it is held).
        try:
            cancel_run(current)
        except Exception:
            logger.warning("ai-invoke %s: stop of the resolve's current run %s failed", run_id, current, exc_info=True)
    return current is not None


def cancel_run(run_id: str) -> dict:
    run = _svc().get_run_record(run_id)
    if run is None:
        if _stop_resolver_continuation(run_id, None):
            return {"ok": True, "run_id": run_id, "status": "finished"}
        raise _http_error(404, "run_not_found", "Unknown or expired run id.")
    if run["status"] == "finished":
        # Cancel raced the natural finish — idempotent OK, no kill.
        _stop_resolver_continuation(run_id, run)
        return {"ok": True, "run_id": run_id, "status": "finished"}
    if run.get("action_scope") == "chat" and run.get("chat_edit_once_token_id"):
        # F175-7: an edit-once call's cancel goes on its lease row before anything is stopped, so a restart before
        # its cleanup still gives the one time back. Unrecorded, nothing is cancelled and the caller is told to retry
        # -- answering "cancelling" would let the startup reclaim read the user's cancel as a restart cut-off. False
        # (no lease row left) needs nothing: no restart can find the run.
        try:
            db_group_ai_leases.mark_cancel_requested(run.get("group_id"), run_id, now_iso())
        except Exception:
            logger.warning("ai-invoke %s: cancel mark failed; cancel refused", run_id, exc_info=True)
            raise _http_error(503, "cancel_not_recorded",
                              "The cancel could not be recorded. Nothing was stopped; retry the cancel.",
                              run_id=run_id) from None

    def announce() -> None:
        run["status"] = "cancelling"

    # a chat run closes its command requests
    # first; the port's handler announces the cancel under its command launch gate, so no
    # command process can start once the run is cancelling. No-op for other scopes.
    if not chat_run_hooks.chat_run_cancel(run, announce) and run.get("action_scope") == "chat":
        # with no port handler registered (or one that failed), the in-module chat
        # command service closes the gate itself -- the cancel is announced only under the
        # run's command launch gate, after the gate has closed launches (a launch already
        # past its live check spawned before the announcement and is killed by the stop).
        from flowgate.interaction.chat.runtime import command as chat_command_service

        try:
            chat_command_service.stop_run(run_id, on_closed=announce)
        except Exception:
            logger.warning("chat command stop failed for %s", run_id, exc_info=True)
    if run["status"] != "cancelling":
        announce()
    run["cancel_event"].set()
    _stop_resolver_continuation(run_id, run)
    proc = run.get("proc")
    if proc is not None:
        try:
            process_runner.kill_process_tree(proc)
        except Exception:
            logger.warning("ai-invoke cancel kill failed for %s", run_id, exc_info=True)
    from flowgate.delivery.report.self_check import progress as tr_self_check_progress
    try:
        tr_self_check_progress.end_owned(run, boundary="run", reason="user_cancel")
    except Exception:
        logger.warning("ai-invoke %s: Self-check cleanup unconfirmed", run_id)
    return {"ok": True, "run_id": run_id, "status": "cancelling"}


# ── Pause / resume / global active list ──────

def pause_run(run_id: str, user_id: str) -> dict:
    """Accept a user pause for a continuous run (L0009 §2.1).

    The run is NOT interrupted: the in-flight step runs to completion and the inbox
    self-chain withholds the next token at the step boundary (P0008 S4). The paused
    row is persisted immediately so a server restart cannot lose the user's intent
    (D0007 decision 2). Repeat pause is idempotent (upsert).
    """
    from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused

    run = _svc().get_run_record(run_id)
    if run is None:
        raise _http_error(404, "run_not_found", "Unknown or expired run id.")
    if run["mode"] != "continuous":
        raise _http_error(422, "pause_not_supported",
                          "Single-mode runs cannot be paused. Use cancel instead.",
                          run_id=run_id)
    if run["status"] == "finished":
        raise _http_error(409, "run_already_finished", "The run has already finished.",
                          run_id=run_id)
    run["pause_requested"] = True
    docs_reached = 0
    try:
        docs_reached = len(_svc()._oracle_new_docs(run))
    except Exception:
        logger.warning("ai-invoke pause oracle query failed for %s", run_id, exc_info=True)
    try:
        db_paused.upsert(
            group_id=run["group_id"],
            doc_ref=run["doc_ref"],
            paused_by=user_id,
            paused_at=now_iso(),
            # None is the durable paused-row spelling of run-to-end.
            continuation_target_seq=(
                None if run.get("target_to_end") else run.get("continuation_target_seq")
            ),
            docs_target=run.get("docs_target"),
            docs_reached=docs_reached,
            chain_id=run.get("chain_id"),
            chain_docs_target=run.get("chain_docs_target"),
            chain_docs_reached=(
                int(run.get("chain_docs_reached") or 0)
                + (0 if run.get("chain_docs_accounted") else docs_reached)
            ),
            # A user pause belongs to one concrete continuous run. Persisting that identity
            # prevents a stale group-level row from tagging an unrelated single run.
            stop_kind="user",
            stop_run_id=run_id,
            # the provider / handoff-note selections live only on the run object
            # (session-scoped by design). The pause is where that memory ends, so they go
            # into the row here — otherwise resume_chain has nothing to restore and falls
            # back to the project default chain's first entry.
            requested_ai_group_id=run.get("requested_ai_group_id"),
            continuation_reworker_provider_id=run.get("continuation_reworker_provider_id"),
            continuation_base_provider_id=run.get("continuation_base_provider_id"),
            continuation_provider_pinned=run.get("continuation_provider_pinned"),
            continuation_provider_overrides=run.get("continuation_provider_overrides"),
            # a user can pause mid review/rework
            # chain too — carry the actual work-hop executor the same way the other
            # session-scoped picks above are carried, or a resume loses it.
            # rev3 (human rejection 2026-09-21): this used to read
            # continuation_selected_provider_id, the chain HEAD picked before the hop ran —
            # a startup fallback moves the real executor to run["provider_id"] instead, and
            # that value must win (_actual_work_executor_provider_id, runtime.py).
            continuation_work_executor_provider_id=_actual_work_executor_provider_id(run),
            continuation_default_note=run.get("continuation_default_note"),
            continuation_note_overrides=run.get("continuation_note_overrides"),
            # the N/T authoring mode + its per-item_seq auto-approve
            # selection must survive the pause the same way the provider/note selections
            # do — this is the root fix for the pause->resume mode-loss bug (resume_chain
            # used to hard-code "auto_approved" because this row never carried anything else).
            continuation_instruction_mode=run.get("continuation_instruction_mode"),
            continuation_auto_approve_item_seqs=run.get("continuation_auto_approve_item_seqs"),
            # same reasoning as the provider/note selections above
            # — this row is where the run object's memory ends, so the per-hop budget pick must
            # be written here or resume_chain has nothing to restore it from.
            continuation_step_timeout_sec=run.get("continuation_step_timeout_sec"),
            # 0443 T0002 (R0001): the "재시작 횟수" pick is exactly as perishable — write it
            # here too or a resumed chain silently falls back to the default retry count.
            continuation_restart_max_attempts=run.get("continuation_restart_max_attempts"),
            # [normal] pause→resume round trip: the pause is where the run object's memory
            # of the [검수] selection ends, so this row is the only thing that can hand it
            # back to resume_chain.
            continuation_review_count_overrides=run.get("continuation_review_count_overrides"),
            continuation_reviewer_overrides=run.get("continuation_reviewer_overrides"),
        )
    except Exception:
        logger.warning("ai-invoke paused-row upsert failed for %s", run_id, exc_info=True)
    return {
        "ok": True,
        "run_id": run_id,
        "group_id": run["group_id"],
        "status": "pause_requested",
        "effective_at": "step_boundary",
    }


def mark_user_paused(group_id: str, run_id: Optional[str]) -> bool:
    """Tag only the continuous run that owns the persisted user-pause row.

    Group identity alone is not enough: a stale system stop can coexist with a later
    single review in the same group. Returning the decision lets boundary callers avoid
    withholding a token unless the row and live run identities agree.
    """
    if not run_id:
        return False
    run = _svc()._active_run_for_group(group_id)
    if (
        run is None
        or run.get("run_id") != run_id
        or run.get("mode") != "continuous"
        or run.get("status") == "finished"
        or not run.get("pause_requested")
    ):
        return False
    try:
        from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused

        row = db_paused.get_by_group(group_id)
    except Exception:
        logger.warning("user-pause identity lookup failed for %s", group_id, exc_info=True)
        return False
    if (
        row is None
        or (row.get("stop_kind") or "user") != "user"
        or row.get("stop_run_id") != run_id
    ):
        return False
    run["user_paused"] = True
    return True


# ── Per-hop re-spawn for unmanned continuous chains (Q153 opt-1) ────────

def has_active_run(group_id: Optional[str]) -> bool:
    """True when an engine-driven run is live for this group. The inbox self-chain uses this
    to separate an unmanned ENGINE chain (which re-spawns a worker — and re-resolves the
    provider — per hop) from a copy-mention semi-manned chain (no engine worker to re-spawn,
    so it must keep next_token self-continuation)."""
    if not group_id:
        return False
    return _svc()._active_run_for_group(group_id) is not None


def is_active_run_to_end(group_id: Optional[str]) -> bool:
    """Whether the live engine run for this group is a run-to-end continuation.

    The only durable-while-running carrier of that intent is the active run dict's
    ``target_to_end`` (set by admission.start_run from the ``continuation_to_end``/``-1``
    sentinel and carried hop to hop by _spawn_auto_resume/resume_chain). A consumed token
    never carries this fact — it always stores a concrete resolved number — so the inbox
    self-chain (which only ever sees the just-consumed token) asks here instead of trying
    to read it off the token.
    """
    if not group_id:
        return False
    run = _svc()._active_run_for_group(group_id)
    return bool(run is not None and run.get("target_to_end"))


def request_auto_resume(group_id: Optional[str], payload: dict) -> None:
    """Queue the next hop of an unmanned continuous chain for a fresh worker. Called by the
    inbox self-chain at a step boundary INSTEAD of handing next_token to the still-running
    worker; consumed by _maybe_auto_resume_hop when the current hop's worker settles.

    the same intent is also written to the DB. The in-memory dict does
    not survive a restart, and the abnormal-exit branch pops and discards it — either way
    "what was going to happen next" quietly disappeared. Rather than adding a new store
    this reuses ai_invoke_paused_chains: it already has every column needed to revive one
    chain, and resume_chain restarts the chain from that single row.
    """
    if not group_id:
        return
    with _auto_resume_lock:
        queued = dict(payload)
        existing = _svc()._auto_resume.get(group_id)
        if (
            existing
            and existing.get("last_stage") in (REVIEW_HOP_KIND, REWORK_HOP_KIND)
            and not payload.get("last_stage")
        ):
            # A rework registers its edit through inbox while the gate-owned successor
            # intent is already queued.  Inbox's ordinary handoff has no gate fields and
            # the single-mode child run has None for their continuous-only counterparts;
            # replacing the dict here therefore used to turn count=N into count=0 at the
            # very next gate.  Refresh ordinary routing fields from inbox, but retain the
            # gate's last_stage/progress markers and carrier maps.
            queued = {**existing, **payload}
        _svc()._auto_resume[group_id] = queued
    _svc()._write_handoff_row(group_id, queued, _svc()._active_run_for_group(group_id))


def release_paused_chain(*, group_id: str, user_id: str, is_admin: bool = False) -> dict:
    """Explicit user cancel/release of a group-keyed PAUSED CHAIN.

    Paused-row release ONLY -- never a live-run cancel (:func:`cancel_run`) and never
    a lease force-release (:func:`force_release_group_lease`). Order mirrors
    :func:`resume_chain` exactly so the two can never race into a double-consumption
    or a lost row: (1) group lock → (2) active-run / valid-lease check → (3) pause-row
    lookup + ownership judgement → (4) atomic compare-and-swap delete.

    Deliberately narrow lease handling: a VALID lease means resume/start/handoff may
    be mid-flight in another process (memory not finding the run here does not make
    that lease an orphan -- only :func:`force_release_group_lease`'s own liveness
    check gets to decide that), so this refuses with 409 and leaves both the pause row
    and the lease untouched. An EXPIRED lease is invisible here for free --
    ``db_group_ai_leases.get_active`` already reclaims it before answering.

    the active-run and valid-lease branches raise DIFFERENT 409
    codes (``run_already_active`` vs ``group_lease_active``) even though both stop
    the release -- the caller's remedy differs (adopt the other session's run vs.
    release the lease separately from the locked-group screen), and collapsing them
    into one code left both the API caller and the miniplayer unable to tell which
    applies.
    """
    from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused

    with _group_resume_lock(group_id):
        active = _svc()._active_run_for_group(group_id)
        if active is not None:
            raise _http_error(409, "run_already_active",
                              "An active run already exists for this group; the paused "
                              "chain was already resumed elsewhere.",
                              group_id=group_id, run_id=active["run_id"])
        lease = db_group_ai_leases.get_active(group_id)
        if lease is not None:
            # Distinct code from the active-run branch above: a
            # caller resuming elsewhere (run_already_active) and a caller that must
            # separately release an orphaned lease (group_lease_active) need
            # different follow-up actions, and both used to collapse into the same
            # code, leaving neither the API caller nor the UI able to tell them apart.
            raise _http_error(409, "group_lease_active",
                              "A valid group lease is held; resume/start/handoff may be "
                              "in progress. If the lease is actually orphaned, release it "
                              "separately from the locked-group screen.",
                              group_id=group_id, run_id=lease.get("run_id"))
        row = db_paused.get_by_group(group_id)
        if row is None:
            # Nothing to release -- same-request replay after a prior success, or the
            # chain already ended some other way. Idempotent 200, never 404.
            return {"ok": True, "group_id": group_id, "released": False,
                    "already_released": True}
        if not is_admin and row.get("paused_by") != user_id:
            raise _http_error(403, "paused_chain_forbidden",
                              "Only the user who paused this chain (or an admin) may "
                              "release it.", group_id=group_id)
        deleted = db_paused.release_owned(
            group_id,
            paused_by=row.get("paused_by"),
            paused_at=row.get("paused_at"),
            stop_kind=row.get("stop_kind"),
            stop_run_id=row.get("stop_run_id"),
        )
        if isinstance(deleted, db_paused.ReleaseSuperseded):
            # a newer user pause or system stop won the read/delete
            # race -- the row THIS call inspected is gone, but a DIFFERENT row for the
            # same group is still live in the table right now. the earlier implementation permits the
            # idempotent already_released 200 ONLY when nothing exists for the group_id
            # at all (the rev1 bug folded this case into that same success and told the
            # store to delete a card for a chain that never left the table). Surface it
            # as a real, non-success conflict instead so the caller reconciles against
            # the CURRENT server state rather than optimistically dropping the card.
            raise _http_error(
                409, "release_conflict",
                "This paused chain was replaced by a newer pause or system stop "
                "before the release completed. Refresh to see the current state.",
                group_id=group_id,
            )
        if deleted is None:
            # Truly nothing left for this group_id -- same-request replay after a
            # prior success, or the chain ended some other way. Idempotent 200.
            return {"ok": True, "group_id": group_id, "released": False,
                    "already_released": True}
        return {"ok": True, "group_id": group_id, "released": True,
                "already_released": False}
