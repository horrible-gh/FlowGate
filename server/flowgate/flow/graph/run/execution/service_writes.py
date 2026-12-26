"""The token mapping of an execution and the reads of how its write ended.

Split out of ``service.py``: ``map_token``, the write failure and its detail, the provider failure retry due check
and the instruction continuation due check. ``service`` re-exports every name here.
"""
from __future__ import annotations

import json
import logging

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.ai.invoke.repository import ai_invoke_runs
from flowgate.flow.graph.store import run_store
from flowgate.flow.graph.run.execution import store as ledger, workspace, scheduling, fencing
from flowgate.flow.graph.run import stop, hold, editing, command

# The logger of ``service.py``, where this code lived: log records keep their logger name.
log = logging.getLogger("flowgate.flow.graph.run.execution.service")

_e = tables.graph_attempt_runs.c
_a = tables.graph_node_attempts.c


def map_token(exec_id, token_id):
    if not exec_id:
        return
    from flowgate.account.identity.tokens import service as token_service
    try:
        row = ledger.get(exec_id)
        if not row:
            raise ledger.LeaseLost("execution disappeared before token mapping")
        run = run_store.run_by_id(row["run_id"])
        def body():
            current = ledger.get(exec_id)
            if not current or current["status"] not in ("requested", "running"):
                raise fencing.refuse(row["attempt_id"], "map_token",
                                     "execution_" + str((current or {}).get("status") or "missing"), exec_id=exec_id)
            # a stopping run or an invalidated attempt maps no new token (recorded after the rollback).
            fencing.check(row["attempt_id"], "map_token")
            # ``== None`` would be IS NULL: a missing id matches no attempt.
            named = sa.null() if row["attempt_id"] is None else _a.attempt_id == row["attempt_id"]
            attempt = run_store._one(sa.select(tables.graph_node_attempts).where(named, _a.status == "active"))
            payload = json.loads(current["request_json"])
            doc_id = (payload.get("gate", {}).get("slot", {}).get("doc_id") or payload.get("doc_id"))
            node = next(n for n in run_store.node_runs(row["run_id"]) if n["node_key"] == attempt["node_key"])
            stage = "instruction" if doc_id and doc_id == node.get("instruction_doc_id") else "result"
            if not run_store.node_run_by_token(token_id):
                run_store.map_token(token_id, row["run_id"], attempt["node_key"], stage, map_kind=run_store.MAP_ATTEMPT)
        fencing.guarded(run["group_id"], body)
    except Exception:
        token_service.revoke(token_id, reason="graph_attempt_not_active")
        raise


def write_failure(row):
    """a finished result writer with no result stays open, but is no longer working.
    Derive from the current attempt's durable records, also for runs ended before this fix.
    No new node state or persisted failure is needed; a new request hides the old outcome.

    (T-A1): a writer that exited asking (stop code ``question_pending``) with questions it asked still open is
    ``question_pending`` — a question wait, no failure (``settle._failed``, ``needs_ai_dispatch``, the node wire's
    ``error_code``); once they are all answered it reads ``no_result``, retried as one (``retry_result_stage``).
    """
    return _write_end(row)[0]


def _write_end(row):
    """(``write_failure``'s answer, the finalized ``ai_invoke_runs`` row it was read from or None)."""
    if row.get("status") != "open" or row.get("result_doc_id") or row.get("stage") != "result":
        return None, None
    if not get_store().table_exists("graph_attempt_runs") or ledger.handing_off(row["run_id"]):
        return None, None
    attempt = run_store.active_attempt_id(row["run_id"], row["node_key"])
    if not attempt:
        return None, None
    if run_store._one(sa.select(_e.exec_id).where(
            _e.attempt_id == attempt, _e.status.in_(["requested", "running"])).limit(1)):
        return None, None
    latest = run_store._one(sa.select(tables.graph_attempt_runs).where(_e.attempt_id == attempt)
                            .order_by(_e.created_at.desc(), _e.exec_id.desc()).limit(1))
    if not latest or latest["kind"] != "write" or latest["status"] != "ended" or not latest.get("ai_run_id"):
        return None, None
    job = json.loads(latest["request_json"]).get("job") or {}
    if job.get("stage") != "result":
        return None, None
    ended = ai_invoke_runs.get(latest["ai_run_id"])
    if not ended or ended.get("status") != "finished":
        return None, None
    # A registration whose contact was lost must reconcile normally, never look like missing output.
    from flowgate.flow.graph.engine.run import result_binder, apply as run_apply
    graph = run_store.run_by_id(row["run_id"])
    if not graph or graph["status"] == stop.STOPPING:
        return None, None
    ctx = run_apply.load_context(graph, None, None)
    if result_binder.next_missing_event(ctx, run_apply.read_run_state(ctx), row["node_key"]) is not None:
        return None, None
    if ended.get("end_reason") == "exited" and ended.get("exit_code") == 0             and ended.get("stop_code") in (None, "", "no_output_exhausted", QUESTION_PENDING)             and not ended.get("register_errors"):
        if ended.get("stop_code") == QUESTION_PENDING and _asked_open(graph["group_id"], latest["ai_run_id"]):
            return QUESTION_PENDING, ended
        return "no_result", ended
    return "ai_invoke_failed", ended


QUESTION_PENDING = "question_pending"
# the one ``ai_invoke_failed`` end an explicit command writes again on the same attempt.
PROVIDER_FAILED = "provider_failed"


def provider_failure_retry_due(row):
    """the node's result writer ended because its provider itself failed — the finalized
    run exited on its own (``end_reason`` ``exited``) with the canonical stop code ``provider_failed`` (a non-zero CLI
    exit or a ``turn.failed`` / ``error`` event, ``finalize.provider_failure_of``: a model at capacity, a dropped
    stream) and registered nothing, nothing refused. Read from the same durable records as ``write_failure`` (it is
    ``ai_invoke_failed`` here: the current attempt has no requested / running execution, its latest one is that
    writer's ended result write, no registration is waiting to be reconciled, the run is not stopping). Every other
    ``ai_invoke_failed`` end keeps its own policy: a cancel, a pause, a timeout (``end_reason`` is not ``exited``),
    ``providers_exhausted``, a refused worker (``group_lease_denied``), an inbox stop or a refused registration
    (``register_errors``). A read only: nothing is requested or written here."""
    failure, ended = _write_end(row)
    return failure == "ai_invoke_failed" and ended is not None and ended.get("end_reason") == "exited"         and ended.get("stop_code") == PROVIDER_FAILED and not ended.get("register_errors")


# the short causes a failed result writer's card shows (the node wire's ``dispatch.error_detail``)
PROVIDER_CAPACITY = "provider_capacity"
_SHOWN_STOPS = (PROVIDER_FAILED, "timeout", "providers_exhausted")


def write_failure_detail(row):
    """the short cause of the node's ``ai_invoke_failed`` result writer — ``provider_capacity``
    (its provider said the model is at capacity: the canonical ``stop_reason`` the finalize wrote from the provider's
    own words, ``finalize._stop_reason_text``), else its stop code when it is one of ``_SHOWN_STOPS``; None for any
    other end (nothing is guessed). The provider's whole output stays in the run's log and records."""
    failure, ended = _write_end(row)
    if failure != "ai_invoke_failed" or not ended:
        return None
    code = ended.get("stop_code")
    if code == PROVIDER_FAILED and "at capacity" in str(ended.get("stop_reason") or "").lower():
        return PROVIDER_CAPACITY
    return code if code in _SHOWN_STOPS else None


def _asked_open(flow_id, ai_run_id):
    """T-A1: the questions ``ai_run_id`` asked in the Flow are not all answered (an unreadable read keeps the wait:
    nothing retries a writer whose questions cannot be told answered)."""
    from flowgate.ai.invoke.engine.finalize import open_questions_raised_by_run
    try:
        return bool(open_questions_raised_by_run(flow_id, ai_run_id))
    except Exception:  # noqa: BLE001 — unreadable: still waiting, never a failure nor a retry
        log.warning("graph writer question read failed flow=%s run=%s", flow_id, ai_run_id, exc_info=True)
        return True


def instruction_continuation_due(row, asker_ai_run_id, answered=True):
    """T-A1: the instruction stage may go on from ``asker_ai_run_id``'s answers — the node's active attempt has no
    requested / running execution and its latest execution is ``asker_ai_run_id``'s instruction write, and (``answered``)
    every question it asked is answered. So the same answers told twice (a person's answer and the responder's end)
    continue once, an attempt opened again since continues nothing, and an earlier run of the stage answered again after
    a later one was requested (its instruction written again, that one perhaps asking in turn) continues nothing: never
    its approval, review or retry over the later run's document or questions. Judged inside the continuation's hold
    (``review_stage._answered_hold``) and the instruction retry's guard (``node_dispatch.retry_instruction_stage``);
    ``answered`` False: the wait's own read (``question_wait._waiting``)."""
    if not asker_ai_run_id or not get_store().table_exists("graph_attempt_runs"):
        return False
    attempt = run_store.active_attempt_id(row["run_id"], row["node_key"])
    if not attempt:
        return False
    if run_store._one(sa.select(_e.exec_id).where(
            _e.attempt_id == attempt, _e.status.in_(["requested", "running"])).limit(1)):
        return False
    latest = run_store._one(sa.select(tables.graph_attempt_runs).where(_e.attempt_id == attempt)
                            .order_by(_e.created_at.desc(), _e.exec_id.desc()).limit(1))
    if not latest or latest["kind"] != "write" or latest.get("ai_run_id") != asker_ai_run_id:
        return False
    if (json.loads(latest["request_json"]).get("job") or {}).get("stage") != "instruction":
        return False
    if not answered:
        return True
    graph = run_store.run_by_id(row["run_id"]) or {}
    return bool(graph.get("group_id")) and not _asked_open(graph["group_id"], asker_ai_run_id)
