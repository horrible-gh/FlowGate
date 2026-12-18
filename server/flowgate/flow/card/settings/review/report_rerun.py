"""A one-stage TEST card whose report the review AI rejected runs its test again by itself.

The server writes a TEST card's report (TSR) from the recorded case results, so its review is one round with no rework
AI (``assignment.start_stage``) and a rejection used to wait for a person's command, which runs the test again as a new
attempt (``assignment.REPORT_RERUN``: ``execution.reopen_attempt(rerun=True)``). Here the review AI's rejection takes
that same path without a command while the card's ``review_count`` allows another review. The reviews are counted
across the attempts of the run: the attempts already replaced as ``report_rerun`` and the current one. Each rejection
earns its rerun as a work card's rejection earns its rework (``review_gate``: count=1 runs review → rework → advance):
a count of N reruns the test up to N times, so 1 reruns it once. ``-1`` has no limit, as for every other review
(``assignment._rounds``); 0, no value and a value outside today's choices never rerun. A rejection once the reruns
are spent waits for a person as before.

Only the review AI's own rejection reruns: its loop stopped as ``awaiting_author_revision`` (the engine's end on an
``issues`` verdict with no rework AI) and the assignment's verdict is not a pass. A person's rejection, a card opened
in two stages (``scenario_pre_approval``: its plan has an instruction stage), any other card, a paused or stopped run,
a newer review seq (a command's) and an attempt replaced meanwhile do not. ``AUTO`` (an AI run's end) takes a running
run only; ``HELD`` (a reconciliation, an answered question) also takes an idle one, as an approval does
(``approval_wakes``), woken with cause ``work_resumed`` and reason ``report_rerun``.

The rerun never depends on a later run read or resume: a refusal for a passing cause (a lock timeout, the old
attempt's work still ending, an AI run's end on an idle run) is tried again by the server's own timer in ``HELD``
(``_retry_later``), and a rejection consumed before the process ended is followed at server start (``recover``,
called from ``app.lifecycle`` after the Graph execution recovery).
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Optional

from flowgate.flow.card.settings import repository
from flowgate.flow.card.settings.runtime import run_reads, run_steps
from flowgate.flow.card.settings.stages import assignment as sa

_log = logging.getLogger(__name__)

AUTHOR_REVISION = "awaiting_author_revision"         # the engine's stop on ``issues`` with no rework AI
WAKE_CAUSE, WAKE_REASON = "work_resumed", "report_rerun"
UNLIMITED = -1
HELD = "held"                                        # ``assigned.HELD``


# A rerun refused for a passing cause (the Stop gate's or the Flow guard's lock timed out, the old attempt's work still
# ending: ``reopen_attempt`` refused, an AI run's end on an idle run) is tried again by the server itself every
# RETRY_DELAY seconds, at most RETRY_MAX times in a row, in ``HELD`` -- no run read or resume has to reconcile the Flow.
# One timer per review (attempt, seq). A process end loses the timers and the post-commit job alike: ``recover`` at
# server start takes every consumed rejection still due.
RETRY_DELAY = 15.0
RETRY_MAX = 40                                       # 10 minutes
_RETRY_TTL = 3600.0
_retry_lock = threading.Lock()
_retries: dict = {}                                  # (attempt_id, seq) -> (tries so far, monotonic time of the last)
_retry_pending: set = set()                          # the reviews whose retry timer has not fired yet
REPLACED, REFUSED, RETRY = "replaced", "refused", "retry"


class _NotReplaced(Exception):
    """An idle run was woken for a replacement that did not happen: the Flow guard rolls the wake back."""


def review_budget(stored: Optional[dict]) -> Optional[int]:
    """The card's result review count as the reviews it allows (``assignment._rounds``): -1 no limit, None none."""
    return sa._rounds(sa._review_count((stored or {}).get("review_count")))


def reviews_left(budget: Optional[int], reruns: int) -> bool:
    """The review that just ended, after ``reruns`` earlier reruns, earns its rerun: one rerun per review of the
    card's count, as a work card's every rejected review earns its rework (count=1: review → rerun)."""
    if budget == UNLIMITED:
        return True
    if budget is None:
        return False
    return int(reruns) < int(budget)


def due_verdict(a: dict, loop: Optional[dict]) -> bool:
    """``a`` is a result review the review AI ended without passing (its loop's ``awaiting_author_revision`` stop)."""
    if a.get("stage") != sa.RESULT_REVIEW or a.get("actor") != sa.AI:
        return False
    if a.get("verdict") in (sa.PASSED, sa.AUTO_APPROVED):
        return False
    return bool(loop) and loop.get("stop_detail") == AUTHOR_REVISION


def queue(flow_id: str, a: dict, loop: Optional[dict], mode: str, jobs: list) -> None:
    """After the verdict of ``a`` was recorded: the automatic rerun as a post-commit job (outside every guard). ``loop``
    None reads the assignment's loop (a verdict consumed before: a reconciliation's ``after_verdict``)."""
    if a.get("stage") != sa.RESULT_REVIEW or a.get("actor") != sa.AI:
        return
    try:
        if loop is None:
            loop = run_steps.loop_of_assignment(a["attempt_id"], a["stage"], a["seq"])
        if not due_verdict(a, loop) or not sa.one_stage_test_attempt(a["attempt_id"]):
            return
        if not _may_rerun(flow_id, a):
            return                                       # judged again under the gate and the guard (``rerun``)
    except Exception:  # noqa: BLE001 — unreadable: the card waits for a person, as before
        _log.warning("report rerun not judged flow=%s node=%s", flow_id, a.get("node_key"), exc_info=True)
        return
    jobs.append(lambda: rerun(flow_id, dict(a), mode))


def _may_rerun(flow_id: str, a: dict) -> bool:
    """Outside every lock, so a card waiting for a person after its last review takes no exclusive Stop gate on each
    reconciliation: ``a`` is still the attempt's latest result review and the card allows another review."""
    from flowgate.flow.graph.store import run_store  # noqa: PLC0415

    run_id, key, attempt_id = a["run_id"], a["node_key"], a["attempt_id"]
    if run_store.active_attempt_id(run_id, key) != attempt_id:
        return False
    latest = sa.current_review_assignment(attempt_id, sa.RESULT_REVIEW)
    if latest is None or int(latest["seq"]) != int(a["seq"]):
        return False
    return reviews_left(review_budget(repository.values(flow_id, key)), _reruns(run_id, key))


def _reruns(run_id: str, node_key: str) -> int:
    from flowgate.flow.graph.store import run_store  # noqa: PLC0415

    row = run_store._one("SELECT COUNT(*) AS n FROM graph_node_attempts WHERE run_id = ? AND node_key = ? "
                         "AND invalidated_reason = ?", [run_id, node_key, run_store.REPORT_RERUN_REASON])
    return int((row or {}).get("n") or 0)


def rerun(flow_id: str, a: dict, mode: str) -> bool:
    """The rejected report's test run again as a new attempt through the command's own replacement
    (``execution.reopen_attempt(rerun=True)``: judged again there — fence, Hold, Time Machine, work in flight), under
    the Flow's exclusive Stop gate and one Flow guard. True when the attempt was replaced. A refusal for a passing
    cause schedules the server's own retry (``_retry_later``); a final one (a paused or stopped run, a replaced
    attempt, a newer review, the last review, an idle run no approval would wake) leaves the card to a person or to
    the command that resumes the run."""
    from flowgate.flow.graph.run.execution import service as execution, fencing  # noqa: PLC0415
    from flowgate.flow.graph.engine.run import apply as run_apply  # noqa: PLC0415
    from flowgate.flow.graph.engine.nodes import dispatch as node_dispatch  # noqa: PLC0415
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard  # noqa: PLC0415
    from flowgate.flow.graph.store import run_store  # noqa: PLC0415
    from flowgate.flow.graph.ports import graph_execution_hooks  # noqa: PLC0415

    run_id, key, attempt_id = a["run_id"], a["node_key"], a["attempt_id"]
    jobs: list = []

    def replace() -> str:
        active = run_store.active_run(flow_id)
        if active is None or active["run_id"] != run_id:
            return REFUSED
        idle = active["status"] == run_store.IDLE
        if active["status"] != run_store.RUNNING and not idle:
            return REFUSED                               # paused, stopping, stopped: its resume reconciles the card
        if run_store.active_attempt_id(run_id, key) != attempt_id:
            return REFUSED                               # replaced already (a command, a duplicate delivery)
        latest = sa.current_review_assignment(attempt_id, sa.RESULT_REVIEW)
        if latest is None or int(latest["seq"]) != int(a["seq"]):
            return REFUSED                               # a command's newer review owns the card
        if not reviews_left(review_budget(repository.values(flow_id, key)), _reruns(run_id, key)):
            return REFUSED                               # the last review: the card waits for a person
        row = next((r for r in run_store.node_runs(run_id) if r["node_key"] == key), None)
        if row is None or row["status"] != "review":
            return REFUSED
        if idle and mode != HELD:
            return RETRY                                 # an idle run at an AI run's end: the server's HELD retry
        ctx = run_apply.load_context(active, run_reads.project_of(flow_id), None, jobs)
        if not node_dispatch.report_rerun(ctx, row):
            return REFUSED                               # no rejected server report in review (``report_rerun_due``)
        if idle:
            if active.get("idle_reason") == "stopped" or not graph_execution_hooks.call("approval_wakes", ctx):
                return REFUSED
            if run_store.set_run_status(run_id, run_store.IDLE, run_store.RUNNING) != 1:
                return RETRY
            ctx.run["idle_reason"] = None
            run_apply.emit_run_status(ctx, run_store.IDLE, run_store.RUNNING, WAKE_CAUSE, WAKE_REASON)
        execution.reopen_attempt(ctx, row, rerun=True)
        if run_store.active_attempt_id(run_id, key) == attempt_id:
            if idle:
                raise _NotReplaced(key)                  # the wake is rolled back with the guard
            return RETRY                                 # refused by ``reopen_attempt`` (work still ending, ...)
        return REPLACED

    try:
        with fencing.exclusive(flow_id, own_ok=True):
            outcome = with_flow_guard(flow_id, replace)
    except _NotReplaced:
        outcome = RETRY
    except Exception:  # noqa: BLE001 — a lock timeout or a failed guard: tried again by the server
        _log.warning("report rerun unavailable flow=%s node=%s", flow_id, key, exc_info=True)
        outcome = RETRY
    if outcome != REPLACED:
        jobs.clear()
        if outcome == RETRY:
            _retry_later(flow_id, a)
        else:
            _retry_done(a)
        return False
    _retry_done(a)
    _log.info("report rerun flow=%s node=%s attempt=%s seq=%s", flow_id, key, attempt_id, a.get("seq"))
    for job in jobs:                                     # committed replacement; the AI starts outside the locks
        try:
            job()
        except Exception:  # noqa: BLE001 — a post-commit job never fails its caller
            _log.exception("report rerun post-commit job failed")
    return True


def _retry_key(a: dict) -> tuple:
    return (a.get("attempt_id"), int(a.get("seq") or 0))


def _retry_done(a: dict) -> None:
    with _retry_lock:
        _retries.pop(_retry_key(a), None)


def _retry_later(flow_id: str, a: dict) -> bool:
    """Count this passing refusal of ``a``'s rerun and schedule, outside every lock, the next try in ``HELD``.
    False when a timer is already scheduled or the tries are spent (the card then waits as before)."""
    key = _retry_key(a)
    now = time.monotonic()
    with _retry_lock:
        for old in [k for k, (_n, at) in _retries.items() if now - at > _RETRY_TTL]:
            del _retries[old]
        if key in _retry_pending:
            return False
        tries = _retries.get(key, (0, now))[0] + 1
        if tries > RETRY_MAX:
            _log.warning("report rerun retries spent flow=%s node=%s attempt=%s seq=%s",
                         flow_id, a.get("node_key"), key[0], key[1])
            return False
        _retries[key] = (tries, now)
        _retry_pending.add(key)
    snapshot = dict(a)

    def fire() -> None:
        with _retry_lock:
            _retry_pending.discard(key)                  # a refusal of the try below schedules the next one
        try:
            follow(flow_id, snapshot["attempt_id"], int(snapshot["seq"]))
        except Exception:  # noqa: BLE001 — a timer never raises
            _log.warning("report rerun retry failed flow=%s node=%s", flow_id, snapshot.get("node_key"), exc_info=True)

    _log.info("report rerun flow=%s node=%s refused for now: again in %.0fs (%d/%d)",
              flow_id, a.get("node_key"), RETRY_DELAY, tries, RETRY_MAX)
    timer = threading.Timer(RETRY_DELAY, fire)
    timer.daemon = True
    timer.start()
    return True


def follow(flow_id: str, attempt_id: str, seq: Optional[int] = None) -> bool:
    """The server's own follow-up of a consumed result review verdict (a retry timer, the start recovery): the
    attempt's latest result review is judged as a reconciliation's ``after_verdict`` would (``queue`` in ``HELD``)
    and its rerun runs here. ``seq`` given: only while that review is still the latest. True when replaced."""
    a = sa.current_review_assignment(attempt_id, sa.RESULT_REVIEW)
    if a is None or not a.get("verdict") or (seq is not None and int(a["seq"]) != int(seq)):
        return False
    jobs: list = []
    queue(flow_id, a, None, HELD, jobs)
    replaced = False
    for job in jobs:
        replaced = bool(job()) or replaced
    return replaced


_RECOVER_SQL = (
    "SELECT r.group_id, a.attempt_id FROM graph_node_attempts a "
    "JOIN graph_runs r ON r.run_id = a.run_id AND r.active_group_id = r.group_id "
    "JOIN graph_node_runs n ON n.run_id = a.run_id AND n.node_key = a.node_key "
    "WHERE a.status = 'active' AND n.status = 'review' ORDER BY a.created_at, a.attempt_id")


def recover() -> int:
    """Server start, after the Graph execution recovery: a review AI's rejection consumed before the process ended
    (its post-commit rerun job and any retry timer were lost with it) is followed now, with no run read, resume or
    command. Every candidate is judged again (``follow``); a refusal for a passing cause schedules its retry. Returns
    the number of attempts replaced."""
    from flowgate.flow.graph.store import run_store  # noqa: PLC0415

    if not run_store.available():
        return 0
    replaced = 0
    for item in run_store._all(_RECOVER_SQL, []):
        try:
            if follow(item["group_id"], item["attempt_id"]):
                replaced += 1
        except Exception:  # noqa: BLE001 — one card never stops the others' recovery
            _log.warning("report rerun recovery failed flow=%s attempt=%s", item.get("group_id"),
                         item.get("attempt_id"), exc_info=True)
    if replaced:
        _log.info("report rerun recovery replaced %d attempt(s)", replaced)
    return replaced
