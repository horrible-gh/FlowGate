"""Control of queued Self-check runs: waking a queue worker, cancelling a request that has
not started, the forced stop and forced end of a run, and the status of a card.

Split out of ``queue.py``, which imports every name here back, so
``flowgate.delivery.report.self_check.queue`` still exports them. This module must not import
``queue``.
"""
from __future__ import annotations

import logging
import threading
from datetime import timedelta

from flowgate.delivery.report.repository import tr_self_check_runs as db_runs
from flowgate.delivery.report.self_check.queue_place import CANCELLED_WAITING, FORCE_STOPPED, QueueError, _now
from flowgate.delivery.report.self_check.queue_snapshot import cleanup_snapshot

# The logger of ``queue.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.report.self_check.queue")


#: The event a sleeping queue worker waits on; the workers themselves are in ``queue.py``.
_wake = threading.Event()


def wake() -> None:
    """A request was queued or a slot freed: wake a sleeping worker. Workers are started by the
    server's startup (``lifecycle.recover_git_sessions``) or explicitly by ``start``; a request
    queued while none runs waits in the store (the wait limit still applies)."""
    _wake.set()


# ── cancel / force stop / status (for 1-C, 1-D) ─────────────────────────────

def cancel_waiting(run_id: str, reason: str = CANCELLED_WAITING) -> dict | None:
    """Cancel a request that has not started (``queued -> cancelled``, error ``reason``) and
    remove its snapshot. None = the run is not waiting (already started or ended)."""
    from flowgate.delivery.report.self_check import service as service
    ended = db_runs.cancel_queued(run_id, reason)
    if ended is None:
        return None
    cleanup_snapshot(ended)
    service._emit(ended)
    return db_runs.get_run(run_id) or ended


#: run id -> error code a forced stop records instead of ``cancelled`` (read by
#: ``tr_self_check_service._finish``).
_forced: dict[str, str] = {}
_forced_lock = threading.Lock()


def forced_code(run_id: str) -> str | None:
    with _forced_lock:
        return _forced.get(run_id)


def force_stop(run_id: str, reason: str = FORCE_STOPPED, wait_sec: float = 10.0) -> dict:
    """Cancel waiting requests or retry verified termination of executing requests.

    Return the stored run plus stop_reason (None after termination). Unconfirmed
    cancellation keeps protection and records its bounded reason; other service
    errors become QueueError. A recovered cancellation may end cancelled, while
    the active worker may record failed with the requested force-stop reason.
    """
    from flowgate.delivery.report.self_check import service as service
    row = db_runs.get_run(run_id)
    if row is None:
        raise QueueError("selfcheck_run_not_found")
    if row["status"] == db_runs.QUEUED:
        return dict(cancel_waiting(run_id, reason) or db_runs.get_run(run_id), stop_reason=None)
    if row["status"] not in ("pending", "running"):
        return dict(row, stop_reason=None)
    with _forced_lock:
        _forced[run_id] = reason
    try:
        db_runs.request_cancel(run_id)
        with service._controls_lock:
            item = service._controls.get(run_id)
        if item is None:
            try:
                service._cancel(run_id, lambda: db_runs.get_run(run_id))
            except service.SelfCheckError as exc:
                if exc.code != "selfcheck_cancel_unconfirmed":
                    raise QueueError(exc.code) from exc
                current = db_runs.get_run(run_id)
                if current is None:
                    raise QueueError("selfcheck_run_not_found") from exc
                why = service.stop_reason(current, exc.details.get("cancel", {}).get("reason"))
                db_runs.record_stop_reason(run_id, why)
                latest = db_runs.get_run(run_id)
                if latest is None:
                    raise QueueError("selfcheck_run_not_found")
                return dict(latest, stop_reason=service.stop_reason(latest, why))
            current = db_runs.get_run(run_id)
            if current is None:
                raise QueueError("selfcheck_run_not_found")
            if service.stop_overdue(current):
                service._reprove(current)
                current = db_runs.get_run(run_id)
            if current is None:
                raise QueueError("selfcheck_run_not_found")
            why = service.stop_reason(current)
            db_runs.record_stop_reason(run_id, why)
            return dict(current, stop_reason=why)
        item[1].set()
        item[0].cancel()
        deadline = _now() + timedelta(seconds=wait_sec)
        while _now() < deadline:
            current = db_runs.get_run(run_id)
            if current is None:
                raise QueueError("selfcheck_run_not_found")
            if current["status"] not in ("pending", "running"):
                return dict(current, stop_reason=None)
            threading.Event().wait(0.1)
        current = db_runs.get_run(run_id)
        if current and current["status"] in ("pending", "running"):
            service._reprove(current)
            current = db_runs.get_run(run_id)
        if current is None:
            raise QueueError("selfcheck_run_not_found")
        why = service.stop_reason(current)
        db_runs.record_stop_reason(run_id, why)
        return dict(current, stop_reason=why)
    finally:
        with _forced_lock:
            _forced.pop(run_id, None)


FORCE_ENDED = "selfcheck_force_ended"


def force_end(run_id: str, actor_user_id: str | None, wait_sec: float = 5.0) -> dict | None:
    """Command execution screen [Force stop]: end the run now, whatever holds it. Waiting -> cancelled.
    Started -> its worker here (if any) is told to stop; what is still provably its own on this
    host is killed (best effort); then the row is written cancelled (``selfcheck_force_ended``)
    without the owner-server proof the reaper needs, its G / W are released and its RAM and
    concurrency room go back. None = no such run; an ended run is returned as it is."""
    from flowgate.delivery.report.self_check import proof
    from flowgate.delivery.report.self_check import service as service
    row = db_runs.get_run(run_id)
    if row is None:
        return None
    if row["status"] == db_runs.QUEUED:
        return cancel_waiting(run_id, FORCE_ENDED) or db_runs.get_run(run_id)
    if row["status"] not in ("pending", "running"):
        return row
    db_runs.request_cancel(run_id)
    with service._controls_lock:
        item = service._controls.get(run_id)
    if item is not None:
        item[1].set()
        item[0].cancel()
        deadline = _now() + timedelta(seconds=wait_sec)
        while _now() < deadline:
            current = db_runs.get_run(run_id)
            if current is None or current["status"] not in ("pending", "running"):
                return current
            threading.Event().wait(0.1)
    current = db_runs.get_run(run_id) or row
    try:
        from flowgate.infra.git.locks import instance_registry
        if current.get("host_node_key") in (None, instance_registry.node_key()):
            proof.terminate_tree(current)
    except Exception:  # noqa: BLE001 -- the operator ends it anyway
        _log.warning("selfcheck %s: killing its processes before the forced end failed", run_id, exc_info=True)
    ended = db_runs.force_end_by_user(run_id, actor_user_id)
    if ended is None:
        return db_runs.get_run(run_id)
    try:
        service.lock_manager.selfcheck_release_recovered(row["project_id"], row["group_id"], run_id)
    except Exception:  # noqa: BLE001
        _log.warning("selfcheck %s: releasing its locks after the forced end failed", run_id, exc_info=True)
    if service._is_queue_run(ended):
        cleanup_snapshot(ended)
    wake()
    service._emit(ended)
    return ended


def _brief(row: dict) -> dict:
    return {"self_check_run_id": row["self_check_run_id"], "status": row["status"],
            "enqueued_at": row.get("enqueued_at"), "started_at": row.get("started_at"),
            "finished_at": row.get("finished_at"), "exit_code": row.get("exit_code"),
            "timed_out": row.get("timed_out"), "error_code": row.get("error_code"),
            "recovery_state": row.get("recovery_state"), "tr_doc_id": row.get("tr_doc_id")}


def card_status(key: str, limit: int = 20) -> dict:
    """A card's queue state: ``state`` is ``running`` (a run executes; ``started_at`` set),
    ``queued`` (waiting only), ``ended`` (its last run ended) or ``idle`` (no run), with the
    waiting runs (and their place in the whole queue), the executing runs and the last ended run."""
    rows = db_runs.card_runs(key, limit=limit)
    waiting = [dict(_brief(r), position=db_runs.queue_position(r["self_check_run_id"]))
               for r in reversed(rows) if r["status"] == db_runs.QUEUED]
    running = [_brief(r) for r in rows if r["status"] in ("pending", "running")]
    ended = next((_brief(r) for r in rows if r["status"] in db_runs.QUEUE_TERMINAL), None)
    state = "running" if running else "queued" if waiting else "ended" if ended else "idle"
    return {"card_key": key, "state": state, "queued": waiting, "running": running, "last_ended": ended}
