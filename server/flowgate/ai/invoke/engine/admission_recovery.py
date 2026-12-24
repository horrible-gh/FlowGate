"""Group AI lease recovery for admission: orphaned-lease end records at boot, review-loop
ownership and the unowned-loop sweep, remote held-run recovery and the manual force-release.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta
from typing import Callable, Optional

import sqlalchemy as sa

from flowgate.ai.invoke.repository import ai_run_identity
from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as db_loops
from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused
from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.infra.db import connection as db_connection
from flowgate.infra.db import tables
from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.ai.invoke.repository import chat_ai_leases as db_chat_ai_leases
from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.infra.db.connection import now_iso
from flowgate.account.identity.tokens import service as token_service

from flowgate.ai.invoke.engine.providers import terminal
from flowgate.ai.invoke.engine import review
from flowgate.ai.invoke.engine.runtime import (
    REVIEW_LOOP_SWEEP_GRACE_SEC,
    REVIEW_LOOP_ORPHAN_TTL_SEC,
    _http_error,
    _svc,
    logger,
)

_o = tables.ai_run_owners.c
_e = tables.graph_attempt_runs.c
_g = tables.graph_runs.c


def _record_orphaned_lease_run(lease_row: dict, end_reason: str) -> None:
    """Give a dead lease's run a durable end record, if it doesn't already have one
    (items 1-2). A lease row alone (group/run/token/timestamps) has
    no doc_ref or mode — both live on the token it was issued with — so this looks
    the token up. Best-effort: a run this cannot explain still gets its lease
    cleared by the caller either way, it just won't carry the extra explanation.
    """
    from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs

    run_id = str(lease_row.get("run_id") or "")
    if not run_id:
        return
    from flowgate.ai.invoke.repository import ai_run_identity
    identity_owner = ai_run_identity.get_store()._fetch_one(
        sa.select(tables.ai_run_owners).where(_o.run_id == run_id))
    if identity_owner and any(identity_owner.get(key) != lease_row.get(key)
                              for key in ("project_id", "group_id")):
        raise ai_run_identity.RunIdentityConflict()
    if end_reason == "orphaned_by_restart":
        from flowgate.ai.roles import invocations
        invocations.orphan(run_id)
    existing = db_runs.get(run_id)
    if existing is not None:
        # A replay may follow a partial recovery that persisted the orphan run before
        # its loop UPDATE. Retry only that same restart outcome; never reinterpret a
        # normally finished or manually released run as a restart-orphaned loop.
        if end_reason == "orphaned_by_restart" and existing.get("end_reason") == end_reason:
            try:
                db_loops.stop_for_restart_orphan(run_id)
            except Exception:
                logger.warning(
                    "orphaned-lease review-loop stop failed for run %s", run_id, exc_info=True
                )
        return
    doc_ref, mode, issued_to = "", "single", None
    token_id = lease_row.get("token_id")
    if token_id:
        token = db_tokens.get_by_id(token_id)
        if token:
            doc_ref = token.get("doc_ref") or ""
            mode = "continuous" if token.get("continuation_target_seq") is not None else "single"
            issued_to = token.get("issued_to")
    stamp = now_iso()
    started = identity_owner["started_at"] if identity_owner else lease_row.get("acquired_at") or stamp
    db_runs.upsert({
        "execution_nonce": identity_owner["execution_nonce"] if identity_owner else None,
        "run_id": run_id,
        "group_id": lease_row["group_id"],
        "project_id": lease_row["project_id"],
        "doc_ref": doc_ref,
        "mode": mode,
        "outcome": "none",
        "end_reason": end_reason,
        "resumable": False,
        "started_at": started,
        "finished_at": stamp,
        "token_id": token_id,
        "issued_to": issued_to,
        "created_at": started,
        "updated_at": stamp,
    })
    if end_reason == "orphaned_by_restart":
        try:
            db_loops.stop_for_restart_orphan(run_id, at=stamp)
        except Exception:
            logger.warning(
                "orphaned-lease review-loop stop failed for run %s", run_id, exc_info=True
            )


def _reclaim_orphan_lease_token(lease_row: dict, reason: str) -> None:
    """Best-effort revoke of a dead lease's still-active token.

    A lease alone only blocks re-entry into the group; the `token_id` it was issued
    with is a separate credential that otherwise survives a restart until its own
    TTL, letting a human replay it back into the same group. No-op when the lease
    carries no token_id, the token cannot be found, or the token is already
    consumed or revoked -- a consumed single-use token must never be flipped to
    revoked after the fact (that would rewrite a settled audit trail for a token
    nobody can replay anyway), and an already-revoked token must not draw a second
    `token_revoked` event. Whether an end record exists or was written for this
    victim's run plays no part in this decision; only the token's own
    consumed/revoked state does. Goes through token_service.revoke() (never
    db/tokens.py directly) so the existing workflow_events.token_revoked audit
    contract is preserved, and that call is itself idempotent under a race --
    including a race against a sibling process, decided by the atomic claim
    marker in db_tokens.revoke rather than any in-process lock (the earlier implementation
    review rev1).
    """
    token_id = lease_row.get("token_id")
    if not token_id:
        return
    token = db_tokens.get_by_id(token_id)
    if token is None:
        return
    if token.get("consumed_at") or token.get("revoked_at"):
        return
    token_service.revoke(token_id, reason=reason)


def _recover_graph_lease_row(store, row: dict) -> None:
    """One previous-process Graph execution: restart end record, then lease expiry."""
    from datetime import timezone
    from flowgate.workspace.project.repository import groups as db_groups

    group = db_groups.get_by_id(row["group_id"]) or {}
    # Include admitted requests: replay must not reuse their previous AI id.
    _svc()._record_orphaned_lease_run({
        "run_id": row["ai_run_id"], "group_id": row["group_id"],
        "project_id": group.get("project_id"), "acquired_at": row["created_at"],
    }, "orphaned_by_restart")
    if row["status"] == "running" and row["lease_token"] is not None:
        stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        store._execute(
            sa.update(tables.graph_attempt_runs)
            .where(_e.exec_id == row["exec_id"], _e.status == 'running', _e.ai_run_id == row["ai_run_id"],
                   _e.lease_token == row["lease_token"])
            .values(lease_expires_at=stamp))


def _startup_recover_graph_leases(held: frozenset = frozenset()) -> None:
    """Before traffic or handoff replay, retire the previous process's Graph owners.

    Graph workers have no group lease. Persist the same restart end record first,
    then expire their execution lease so the existing Graph recovery (including
    Stop) can fence/reset them without waiting for the heartbeat TTL. A run in
    this process's registry is never treated as a restart orphan.

    (step 2): a run whose remote Job is not settled
    (``held``) gets neither the end record nor the lease expiry; the remote supervisor
    resumes both once the Job is settled.
    """
    store = db_connection.get_store()
    if not store.table_exists("graph_attempt_runs"):
        return
    rows = store._fetch_all(
        sa.select(tables.graph_attempt_runs, _g.group_id).join(tables.graph_runs, _g.run_id == _e.run_id)
        .where(_e.status.in_(['requested', 'running']), _e.ai_run_id.is_not(None)))
    for row in rows:
        if ai_run_identity.foreign_run_id(row["ai_run_id"]):
            continue  # a v0.1 run on the shared DB is never this process's orphan
        if _svc().get_run_record(row["ai_run_id"]) is not None:
            continue
        if row["ai_run_id"] in held:
            continue
        try:
            _recover_graph_lease_row(store, row)
        except Exception:
            logger.warning("orphaned Graph execution recovery failed for %s", row["exec_id"], exc_info=True)


def _recover_orphan_group_lease_row(row: dict) -> None:
    """One reclaimed group lease: restart end record and orphan token revoke."""
    try:
        _svc()._record_orphaned_lease_run(row, "orphaned_by_restart")
    except Exception:
        logger.warning(
            "orphaned-lease end record failed for run %s", row.get("run_id"), exc_info=True
        )
    # Independent of the end-record write above: a victim
    # whose run already has a normal end record -- e.g. the process died after
    # persisting ai_invoke_runs but before releasing the lease -- still carries
    # an active orphan token that must be reclaimed here.
    try:
        _reclaim_orphan_lease_token(row, "orphaned_by_restart")
    except Exception:
        logger.warning(
            "orphaned-lease token revoke failed for run %s token %s",
            row.get("run_id"), row.get("token_id"), exc_info=True,
        )


# Waits between the tries of one edit-once restore; a storage error that outlasts them keeps the lease row.
_RESTORE_RETRY_DELAYS_SEC = (0.2, 0.5)


def _restore_cancelled_edit_once(lease_row: dict) -> bool:
    """A cancelled edit-once chat call whose process died before its cleanup gives its one time back here,
    while its lease row is still on the table. The row carries the commit (user, microsecond stamp) and the cancel;
    a call the restart merely cut off has no cancel and stays read_only. ``restore_once`` keeps its own guard, so a
    mode the user saved after the commit stays, and a restore finalize already made is not repeated.

    True: restored. False: nothing to restore (no commit or no cancel on the row) or the guard did not match -- the
    caller may release the lease. A storage error is retried, then raised: the caller must keep the lease row, the
    only record of the commit and the cancel, so a later sweep can try again.
    """
    committed_at = lease_row.get("edit_once_committed_at")
    user_id = lease_row.get("edit_once_user_id")
    if not committed_at or not user_id or not lease_row.get("cancel_requested_at"):
        return False
    # admission's own handle on the source-access repository (imported here, at call time, to stay out of the import
    # cycle): this module adds no upward import of its own.
    from flowgate.ai.invoke.engine import admission
    for delay in (*_RESTORE_RETRY_DELAYS_SEC, None):
        try:
            return admission.db_source_access.restore_once(
                user_id, lease_row["project_id"], lease_row["group_id"], committed_at, now_iso())
        except Exception:
            if delay is None:
                logger.error("orphaned-lease edit_once restore failed for run %s; lease kept",
                             lease_row.get("run_id"), exc_info=True)
                raise
            logger.warning("orphaned-lease edit_once restore failed for run %s; retrying",
                           lease_row.get("run_id"), exc_info=True)
            time.sleep(delay)
    return False


def _restart_held_run_ids() -> Optional[frozenset]:
    """Runs whose restart recovery waits for their remote Job (None = unknown)."""
    from flowgate.ai.invoke.engine.providers import remote_supervisor
    try:
        return frozenset(remote_supervisor.held_run_ids())
    except Exception:
        logger.warning("[ai_invoke] remote restart holds unreadable", exc_info=True)
        return None


_startup_recovery_before: Optional[str] = None


def startup_recovery_started_at() -> Optional[str]:
    """The shared startup boundary; Graph only closes requests older than this instant."""
    return _startup_recovery_before


def _utc_instant(value):
    from datetime import timezone
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def review_loop_owner(loop_row: dict, *, now=None, include_recent: bool = True) -> Optional[str]:
    """Read-only sweeper ownership, optionally excluding the time-based grace."""
    from datetime import timezone

    held = _restart_held_run_ids()
    if held is None:
        return "remote_hold"
    instant = _utc_instant(now) if now is not None else datetime.now(timezone.utc)
    before = instant - timedelta(seconds=REVIEW_LOOP_SWEEP_GRACE_SEC) if include_recent else None
    return review_loop_owner_evidence(loop_row, held=held, before=before, now=instant)


def review_loop_owner_evidence(loop_row: dict, *, held, before, now=None,
                               remote_settled: bool = False) -> Optional[str]:
    """Read-only evidence: foreign, live_run, question_wait, handoff, remote_hold, group_lease,
    graph_lease, recent, or None. Never misidentify a normal execution as an orphan.

    before=None disables the startup-only recent check (also reusable by the TTL sweep).
    remote_settled is only for the supervisor's confirmed-settled hold release: its
    durable hold is marked resumed AFTER recovery, so that old hold must not protect itself.
    Unsettled remote work still protects the loop in that path.
    """
    from datetime import timezone
    from flowgate.ai.invoke.engine.providers import remote_supervisor
    run_id = loop_row["run_id"]
    if ai_run_identity.foreign_run_id(run_id):
        return "foreign"
    if _svc().is_run_live(run_id):
        return "live_run"
    try:
        # a loop parked at its hop boundary for its questions has no live run, lease or
        # hand-off by design; its open wait (attempt still active) owns it until the answers resume it.
        from flowgate.flow.card.settings.wait import question_loop as question_loop_wait
        if question_loop_wait.owns(run_id):
            return "question_wait"
    except Exception:
        logger.warning("review-loop question wait ownership unreadable for %s", run_id, exc_info=True)
        return "question_wait"
    try:
        from flowgate.flow.card.settings.review import stage as review_stage
        from flowgate.flow.graph.run.execution import store as ledger
        from flowgate.ai.invoke.engine import chain
        if review_stage.handoff_owned_by(run_id):
            return "handoff"
        store = db_connection.get_store()
        if store.table_exists("graph_attempt_runs") and any(
                ledger.handing_off(row["run_id"]) for row in store._fetch_all(
                    sa.select(_e.run_id).where(_e.ai_run_id == run_id).distinct())):
            return "handoff"
        if store.table_exists("ai_invoke_paused_chains"):
            paused = db_paused.get_by_group(loop_row["group_id"])
            if paused and paused.get("stop_run_id") == run_id and chain._handoff_row_in_flight(paused):
                return "handoff"
    except Exception:
        logger.warning("review-loop hand-off ownership unreadable for %s", run_id, exc_info=True)
        return "handoff"
    try:
        remote = (remote_supervisor.run_has_unsettled_job(run_id) if remote_settled
                  else remote_supervisor.remote_alive(run_id))
        if run_id in held or remote:
            return "remote_hold"
    except Exception:
        logger.warning("review-loop remote ownership unreadable for %s", run_id, exc_info=True)
        return "remote_hold"
    instant = _utc_instant(now) if now is not None else datetime.now(timezone.utc)
    lease = db_group_ai_leases.get_by_run_id(run_id)
    # Same read-only expiry rule as run_reads._lease_held (expires_at > now).
    if lease and lease.get("expires_at"):
        try:
            if _utc_instant(lease["expires_at"]) > instant:
                return "group_lease"
        except ValueError:
            pass
    store = db_connection.get_store()
    if store.table_exists("graph_attempt_runs"):
        from flowgate.flow.graph.run.execution import store as ledger
        for row in store._fetch_all(sa.select(_e.status, _e.lease_expires_at).where(
                _e.ai_run_id == run_id, _e.status.in_(['requested', 'running']))):
            if row["status"] == "requested" or (row.get("lease_expires_at") and
                    _utc_instant(row["lease_expires_at"]) > _utc_instant(ledger.now())):
                return "graph_lease"
    if before is not None and loop_row.get("updated_at") and \
            _utc_instant(loop_row["updated_at"]) >= _utc_instant(before):
        return "recent"
    return None


# Only eligible rows from the immediately preceding sweep can be closed.
_review_loop_sweep_candidates: dict[tuple, str] = {}
_review_loop_sweep_lock = threading.Lock()


def sweep_unowned_review_loops(*, now=None) -> int:
    """Runtime-only, fail-closed recovery. Never write an AI end record or release leases."""
    global _review_loop_sweep_candidates
    from datetime import timezone
    count = 0
    with _review_loop_sweep_lock:
        previous, _review_loop_sweep_candidates = _review_loop_sweep_candidates, {}
        try:
            store = db_connection.get_store()
            if not store.table_exists("ai_invoke_document_review_loops"):
                return 0
            instant = _utc_instant(now) if now is not None else datetime.now(timezone.utc)
            held = _restart_held_run_ids()
            if held is None:
                logger.warning("[ai_invoke] review-loop sweep skipped: remote Job holds unknown")
                return 0
            for row in db_loops.list_active_unstopped():
                try:
                    if review_loop_owner_evidence(row, held=held,
                            before=instant - timedelta(seconds=REVIEW_LOOP_SWEEP_GRACE_SEC), now=instant):
                        continue
                    group = db_groups.get_by_id(row["group_id"]) or {}
                    owner = ai_run_identity.get_store()._fetch_one(
                        sa.select(tables.ai_run_owners).where(_o.run_id == row["run_id"]))
                    if owner and (owner.get("group_id") != row["group_id"] or
                                  owner.get("project_id") != group.get("project_id")):
                        logger.warning("[ai_invoke] review-loop sweep identity conflict for %s", row["run_id"])
                        continue
                    if row.get("deadline_at") and _utc_instant(row["deadline_at"]) <= instant:
                        reason, detail = "total_timeout", review.UNOWNED_LOOP_DEADLINE_STOP_DETAIL
                    elif _utc_instant(row["updated_at"]) <= instant - timedelta(seconds=REVIEW_LOOP_ORPHAN_TTL_SEC):
                        reason, detail = "retry_exhausted", review.UNOWNED_LOOP_STOP_DETAIL
                    else:
                        continue
                    key = (row["run_id"], row["current_stage"], row["round_no"], row["updated_at"])
                    _review_loop_sweep_candidates[key] = reason
                    if previous.get(key) != reason:
                        continue
                    if db_runs.get(row["run_id"]) is None:
                        logger.warning("[ai_invoke] unowned review loop %s has no end record", row["run_id"])
                    count += bool(db_loops.stop_unowned(row["run_id"], stop_reason=reason,
                        detail=detail, expected_updated_at=row["updated_at"]))
                except Exception:
                    logger.warning("review-loop sweep failed for %s", row.get("run_id"), exc_info=True)
        except Exception:
            logger.warning("review-loop sweep scan failed", exc_info=True)
        if count:
            logger.warning("[ai_invoke] sweeper closed %d unowned review loop(s)", count)
    return count


def _close_orphan_review_loop(row: dict, *, held, before, remote_settled=False) -> bool:
    from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs
    from flowgate.workspace.project.repository import groups as db_groups
    from flowgate.ai.roles import invocations
    if row.get("stop_reason") is not None or row.get("current_stage") not in ("review", "rework"):
        return False
    if review_loop_owner_evidence(row, held=held, before=before, remote_settled=remote_settled):
        return False
    group = db_groups.get_by_id(row["group_id"]) or {}
    owner = ai_run_identity.get_store()._fetch_one(
        sa.select(tables.ai_run_owners).where(_o.run_id == row["run_id"]))
    if owner and (owner.get("group_id") != row["group_id"] or
                  owner.get("project_id") != group.get("project_id")):
        raise ai_run_identity.RunIdentityConflict()
    # Identity validation and end persistence precede the terminal CAS. A failed write
    # leaves the loop available for retry; a normally completed hop's record is immutable.
    if db_runs.get(row["run_id"]) is None:
        stamp = now_iso()
        started = owner["started_at"] if owner else row["started_at"]
        invocations.orphan(row["run_id"])
        db_runs.upsert({
            "execution_nonce": owner["execution_nonce"] if owner else None,
            "run_id": row["run_id"], "group_id": row["group_id"],
            "project_id": group.get("project_id"), "doc_ref": row["doc_ref"],
            "mode": "single", "outcome": "none", "end_reason": "orphaned_by_restart",
            "resumable": False, "started_at": started, "finished_at": stamp,
            "created_at": started, "updated_at": stamp,
        })
    return db_loops.stop_for_restart_orphan(row["run_id"], detail=
        "review loop orphaned by server restart (no live run, hold or lease)")


def _startup_recover_orphan_review_loops(held, before, *, run_id=None,
                                        remote_settled=False) -> None:
    count = 0
    try:
        if not db_connection.get_store().table_exists("ai_invoke_document_review_loops"):
            return
        rows = [db_loops.get(run_id)] if run_id else db_loops.list_active_unstopped()
        for row in rows:
            if row is None:
                continue
            try:
                count += bool(_close_orphan_review_loop(row, held=held, before=before,
                                                       remote_settled=remote_settled))
            except Exception:
                logger.warning("orphaned review-loop recovery failed for %s", row["run_id"], exc_info=True)
    except Exception:
        logger.warning("orphaned review-loop startup scan failed", exc_info=True)
    if count:
        logger.warning("[ai_invoke] startup closed %d orphaned review loop(s)", count)


def resume_remote_held_recovery(run_id: str) -> list[dict]:
    """(step 4): the restart recovery that was held for
    ``run_id`` while its remote Job was alive, done now that the Job is settled.

    Group lease: released with the same restart end record and orphan token revoke the
    startup reclaim gives every other run. Graph: the same end record and execution lease
    expiry ``_startup_recover_graph_leases`` gives. Returns the Graph execution rows the
    caller hands to the Graph execution recovery.
    """
    lease = db_group_ai_leases.get_by_run_id(run_id)
    if lease:
        # A restore that could not be stored raises before the release: the lease row (the commit and the
        # cancel) stays, the hold is not marked resumed, and the supervisor's next tick tries again.
        _restore_cancelled_edit_once(lease)
        db_group_ai_leases.release(lease["group_id"], run_id, reason="orphaned_by_restart")
        _recover_orphan_group_lease_row(lease)
    store = db_connection.get_store()
    rows = []
    if store.table_exists("graph_attempt_runs"):
        of_run = sa.null() if run_id is None else _e.ai_run_id == run_id    # ``== None`` would be IS NULL
        rows = store._fetch_all(
            sa.select(tables.graph_attempt_runs, _g.group_id).join(tables.graph_runs, _g.run_id == _e.run_id)
            .where(_e.status.in_(['requested', 'running']), of_run))
        for row in rows:
            _recover_graph_lease_row(store, row)
    held = _restart_held_run_ids()
    if held is not None:
        _startup_recover_orphan_review_loops(held - {run_id}, None, run_id=run_id,
                                            remote_settled=True)
    return rows


def startup_recover_leases() -> int:
    """Reclaim AI-run leases orphaned by a server restart.

    Called once from ``server/startup.py``, before the app accepts traffic. Every
    lease still on the table at that instant is dead: this process's own ``_runs``
    registry starts empty, so nothing it has admitted yet could hold one. Bound to
    the process's own start time so a multi-process deployment cannot reclaim a
    lease a sibling process is mid-admission on.
    """
    global _startup_recovery_before
    before = now_iso()
    _startup_recovery_before = before
    # Group leases carry a microsecond acquired_at, so one the dead process took in this same second is
    # still older than the boundary; chat leases keep the whole-second one.
    group_lease_before = db_group_ai_leases.stamp_us()
    kept: list[dict] = []

    def restore_or_keep(row: dict) -> None:
        try:
            _restore_cancelled_edit_once(row)
        except Exception:
            kept.append(row)
            raise
    # (step 2): a run whose remote Job is not settled
    # keeps its leases (held); unknown holds keep every lease rather than free a live one.
    held = _restart_held_run_ids()
    if held is None:
        logger.warning("[ai_invoke] startup lease reclaim skipped: remote Job holds unknown")
        victims = []
    else:
        # v0.1 (aiv_) leases on the shared table are live v0.1 runs, not our orphans.
        victims = db_group_ai_leases.reclaim_orphaned(
            group_lease_before, keep_run_ids=held,
            owns_run_id=lambda run_id: not ai_run_identity.foreign_run_id(run_id),
            before_release=restore_or_keep)
        victims += db_chat_ai_leases.reclaim_orphaned(
            before, keep_run_ids=held,
            owns_run_id=lambda run_id: not ai_run_identity.foreign_run_id(run_id))
    # A kept row's run is just as dead: it gets its end record and token revoke now, and its lease (the restore's
    # record) waits for the next startup, which retries the restore and then reclaims it.
    for row in victims + kept:
        _recover_orphan_group_lease_row(row)
    if kept:
        logger.error("[ai_invoke] startup kept %d orphaned group lease(s) whose edit_once restore failed", len(kept))
    if victims:
        logger.warning("[ai_invoke] startup reclaimed %d orphaned group lease(s)", len(victims))
    # work item 4: the same startup also recovers hop handoffs that were cut
    # off. It pairs with lease reclaim: one recovers the lock, the other the intent.
    if held is not None:
        _startup_recover_graph_leases(held)
        _startup_recover_orphan_review_loops(held, before)
    _svc().startup_recover_handoffs()
    # question items whose AI responder died with the previous process
    # become a visible 'failed / interrupted' the Q&A panel can re-dispatch, instead of a
    # 'dispatched' claim that would refuse the next dispatch forever.
    try:
        from flowgate.workspace.question import q as _q_service

        _q_service.startup_recover_question_responders()
    except Exception:
        logger.warning("question responder startup recovery failed", exc_info=True)
    return len(victims)


def force_release_group_lease(group_id: str) -> dict:
    """Manually release a group's lease from the blocked screen.

    Refuses (and leaves the lease untouched) when the lease's run is still live —
    the same :func:`is_run_live` gate everything else uses, so this can never cut
    off a run that is actually working. Only a lease whose run this process cannot
    find, or has already finished, is orphaned and eligible.
    """
    lease = db_group_ai_leases.get(group_id)
    if lease is None:
        raise _http_error(404, "lease_not_found", "No AI run lease is held for this group.",
                          group_id=group_id)
    run_id = str(lease.get("run_id") or "")
    if _svc().is_run_live(run_id):
        raise _http_error(409, "run_still_live",
                          "This group's AI run is still active; it cannot be force-released.",
                          group_id=group_id, run_id=run_id)
    # A lease the startup kept after a failed edit_once restore still carries the commit and the cancel;
    # the manual release gives the one time back first, or refuses and keeps that record.
    try:
        _restore_cancelled_edit_once(lease)
    except Exception:
        raise _http_error(503, "edit_once_restore_failed",
                          "The cancelled edit-once call could not get its one time back; the lease is kept. Retry.",
                          group_id=group_id, run_id=run_id) from None
    released = db_group_ai_leases.release(group_id, run_id, reason="manual_force_release")
    if released:
        try:
            _svc()._record_orphaned_lease_run(lease, "orphaned_by_manual_release")
        except Exception:
            logger.warning("orphaned-lease end record failed for run %s", run_id, exc_info=True)
    return {"ok": True, "group_id": group_id, "run_id": run_id, "released": bool(released)}
