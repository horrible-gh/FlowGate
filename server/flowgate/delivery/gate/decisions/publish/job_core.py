"""The ``gate_publish`` job's plan, its fenced writes, its outcomes and its locks, and the wake-ups after a job ends.

Split out of ``job.py``, which imports every name here back, so ``flowgate.delivery.gate.decisions.publish.job``
still exports them. This module must not import ``job`` or ``job_sync``.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, Optional

from flowgate.delivery.gate.decisions.publish import git_adapter as git
from flowgate.delivery.gate.decisions import engine_access as legacy
from flowgate.delivery.gate.decisions.publish import redact
from flowgate.delivery.gate.decisions import repository as repo

# The logger of ``job.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.decisions.publish.job")

KIND = "gate_publish"
PHASES = ("start", "snapshot", "merge", "push", "archive", "db_finalize")
JOB_EVENT = "gate_publish_job_changed"
STOP_REQUESTED = "stop_requested"


def _store():
    from flowgate.delivery.gate.jobs import store as job_store
    return job_store


def _locks():
    from flowgate.infra.git.locks import manager as lock_manager
    return lock_manager


def _runner():
    from flowgate.delivery.gate.jobs import runner as job_runner
    return job_runner


def _db():
    from flowgate.infra.db.connection import get_store, now_iso
    return get_store, now_iso


_LEASE_CLEARED = {"lease_owner": None, "lease_token": None, "lease_until": None}


class _Stop(Exception):
    """End this claim: ``result`` for ``finish_run`` (blocked / transient), or None when the outcome is written."""

    def __init__(self, result=None):
        super().__init__(getattr(result, "code", None))
        self.result = result


@dataclass
class Plan:
    decision_id: str
    run_id: str
    node_key: str
    attempt_id: str
    group_id: str
    project_id: str
    mode: Optional[str]                 # merge | commit | None (hold / unset)
    push: bool
    archive: bool
    target_branch: Optional[str]
    group_branch: Optional[str]
    target_sha: Optional[str] = None

    @property
    def push_branch(self) -> Optional[str]:
        return self.target_branch if self.mode == "merge" else self.group_branch


def plan_of(job: dict, decision: dict) -> Plan:
    eff = (decision.get("settings") or {}).get("effective") or {}
    mode = eff.get("merge_mode") if eff.get("merge_mode") in ("merge", "commit") else None
    return Plan(decision["decision_id"], decision["run_id"], decision["node_key"], decision["attempt_id"],
                decision["group_id"], job["project_id"], mode, bool(eff.get("push")) and mode is not None,
                bool(eff.get("archive")), decision.get("target_branch"),
                (decision.get("settings") or {}).get("group_branch"),
                ((decision.get("settings") or {}).get("target_basis") or {}).get("accepted_target_sha"))


def _payload(job: dict) -> dict:
    from flowgate.delivery.gate.publish.approval_freeze import _json
    return _json(job.get("payload"))


def _evidence(job: dict) -> dict:
    from flowgate.delivery.gate.publish.approval_freeze import _json
    return _json(job.get("evidence"))


# ── fenced writes: every worker write is one short transaction under the lease ─

def _guarded(ctx, plan: Plan, write: Callable[[dict], object], job_changes: Optional[dict] = None):
    """``write(decision)`` in one short transaction that first writes the job row under this claim's lease (a fenced
    write: ``LeaseLost`` once another claim, a reconcile or a close took the job) and checks the decision is still
    this job's and holds its gate (accepted / failed / recovery_required). A resolve or cancel that ended the decision
    ended the job in the same transaction, so a late worker's write vanishes either way. Returns what ``write``
    returned; the job's local copy is updated only after the commit."""
    store = _store()
    get_store, _now = _db()
    store.ensure_lease(ctx)
    changes = dict(job_changes or {})
    with get_store().transaction():
        written = store.fenced_write(ctx, changes, update_local=False)
        current = repo.get(plan.decision_id)
        if current is None or current.get("job_id") != ctx.job_id or current["status"] not in repo.RESERVING:
            raise store.LeaseLost(ctx.job_id)
        out = write(current)
    ctx.job.update(written)
    return out


def _move_in(current: dict, to_status: Optional[str] = None, **changes) -> None:
    """One decision change at the version read inside the caller's fenced transaction."""
    if not repo.move(current["decision_id"], current["decision_version"], to_status, **changes):
        raise AssertionError(f"gate decision {current['decision_id']} moved under its job's lease")


def _clean_effect(fields: dict) -> dict:
    if "evidence" in fields:
        fields["evidence"] = redact.scrub_value(fields["evidence"])
    if fields.get("error_code"):
        fields["error_code"] = redact.safe_code(fields["error_code"])
    return fields


def _effect(ctx, plan: Plan, phase: str, **fields) -> dict:
    fields = _clean_effect(fields)
    return _guarded(ctx, plan, lambda _current: repo.record_effect(plan.decision_id, phase, **fields))


def _phase(ctx, phase: str, **evidence) -> None:
    store = _store()
    changes: dict = {"phase": phase}
    if evidence:
        ev = _evidence(ctx.job)
        ev.update(redact.scrub_value(evidence))
        changes["evidence"] = store._canonical_json(ev)
    store.ensure_lease(ctx)
    store.job_write(ctx, **changes)


def effects_now(decision: dict) -> str:
    """``repository.effects_state`` checked against the decision's own refs: an archive ref of this decision that
    exists while no phase says so (an archive cut off before its evidence) is an unknown effect, never none. A ref
    that cannot be read is unknown too. Read only, no lock (a local ref read). The push phase's ``remote_sync`` is one
    of ``repository.EXTERNAL_PHASES``: a sync commit is an effect, a sync cut off is unknown."""
    state = repo.effects_state(decision["decision_id"])
    if state != repo.EFFECTS_NONE:
        return state
    eff = (decision.get("settings") or {}).get("effective") or {}
    if not eff.get("archive"):
        return state
    try:
        slot = git.slot_of(decision["group_id"])
    except git.git_error_type():
        return state
    for ref in (git.archive_ref(decision["decision_id"]), git.applied_ref(decision["decision_id"])):
        found = git.rev(slot.base_root, ref)
        if found is git.READ_ERROR or found:
            return repo.EFFECTS_UNKNOWN
    return state


# ── outcomes ─────────────────────────────────────────────────────────────────

def _blocked(domain: str, o) -> _Stop:
    store, locks = _store(), _locks()
    b = o.blocker or {}
    if o.kind in (locks.BUSY, locks.GROUP_FROZEN):
        return _Stop(store.RunResult(store.BLOCKED, code=o.kind, blocked_domain=domain, blocked_lock_key=o.lock_key,
                                     blocked_holder=b.get("holder_ctx_id") or b.get("job_id"),
                                     blocked_operation=b.get("holder_kind") or b.get("kind")))
    if o.kind == locks.RECOVERY_REQUIRED:
        return _Recovery(f"gate_lock_{domain}_recovery_required")
    return _Transient((o.cause or o.kind or "lock_store_error"))


class _Transient(_Stop):
    def __init__(self, code: str):
        super().__init__(None)
        self.code = redact.safe_code(code)


class _Failure(_Stop):
    """Parks the job: decision ``failed`` with no effect outside, else ``recovery_required``."""

    def __init__(self, code: str, note: Optional[str] = None, auto: bool = False):
        super().__init__(None)
        self.code = redact.safe_code(code)
        self.note = note
        self.auto = auto


class _Recovery(_Failure):
    def __init__(self, code: str):
        super().__init__(code)
        self.force_recovery = True


def _park(ctx, plan: Plan, code: str, *, note: Optional[str] = None, auto: bool = False,
          force_recovery: bool = False) -> None:
    store = _store()
    _get_store, now_iso = _db()
    effects = repo.effects_state(plan.decision_id)
    to = repo.RECOVERY_REQUIRED if force_recovery or effects != repo.EFFECTS_NONE else repo.FAILED
    if note is None:
        note = store.GATE_PARKED_RECOVERY if to == repo.RECOVERY_REQUIRED else store.GATE_PARKED_FAILED

    def write(current: dict) -> None:
        if current["status"] == to:
            _move_in(current, last_error_code=code)
        else:
            _move_in(current, to, last_error_code=code)

    _guarded(ctx, plan, write, dict(status="recovery_required", last_error_code=code, phase_note=note, retryable=1,
                                    recovery_since=now_iso() if auto else None, **_LEASE_CLEARED))
    _log.warning("gate publish parked: %s decision=%s code=%s (%s)", ctx.job_id, plan.decision_id, code, to)
    # A Stop waiting for this gate goes on: a parked job with no effect is canceled by it, one with effects waits.
    _outside_job_context(ctx, lambda: after_terminal(plan.group_id, plan.run_id))


def _transient(ctx, plan: Plan, code: str):
    store = _store()
    if int(ctx.job.get("attempt_count") or 0) + 1 > store.retry_max_attempts():
        _park(ctx, plan, code)
        return None
    return store.RunResult(store.TRANSIENT, code=code)


def _self_cancel(ctx, plan: Plan) -> None:
    """A Stop asked to cancel and nothing was done outside: decision canceled, job cancelled."""
    store = _store()
    _get_store, now_iso = _db()
    _guarded(ctx, plan, lambda current: _move_in(current, repo.CANCELED, last_error_code=STOP_REQUESTED),
             dict(status="cancelled", phase_note=store.GATE_CANCEL_NO_EFFECT, result=store.GATE_CANCEL_NO_EFFECT,
                  finished_at=now_iso(), **_LEASE_CLEARED))


def _boundary(ctx, plan: Plan) -> None:
    """A phase boundary: the lease is still ours, and a Stop's cancel request is honoured here."""
    store = _store()
    store.ensure_lease(ctx)
    fresh = store.get_job(ctx.job_id)
    if not fresh or int(fresh.get("cancel_requested") or 0) != 1:
        return
    decision = repo.get(plan.decision_id)
    if decision is not None and effects_now(decision) == repo.EFFECTS_NONE:
        _self_cancel(ctx, plan)
        _outside_job_context(ctx, lambda: after_terminal(plan.group_id, plan.run_id))
    else:
        _park(ctx, plan, STOP_REQUESTED, force_recovery=True)
    raise _Stop(None)


# ── locks ────────────────────────────────────────────────────────────────────

def _mode() -> str:
    return "job"


def _acquire(ctx, domain: str, plan: Plan, *, target_key: Optional[str] = None, held: list) -> None:
    store, locks = _store(), _locks()
    store.ensure_lease(ctx)
    o = locks.acquire(domain, plan.project_id, group_id=plan.group_id if domain == "G" else None,
                      target_key=target_key, holder_kind="publish", mode=_mode(), hold_class="long",
                      ctx=ctx.lock_ctx)
    if o.ok and domain == "G" and not o.reentrant:
        o = locks._guard_group_admission(ctx.lock_ctx, o.lock_key, plan.project_id, plan.group_id, o)
    if not o.ok:
        raise _blocked(domain, o)
    held.append(o.lock_key)


def _release(ctx, held: list) -> None:
    locks = _locks()
    for key in reversed(held):
        if ctx.lock_ctx.find_held(key) is not None:
            locks.release(ctx.lock_ctx, key)
    held.clear()


def _slot(plan: Plan) -> git.Slot:
    try:
        return git.slot_of(plan.group_id)
    except git.git_error_type() as exc:
        shown = ((repo.get(plan.decision_id) or {}).get("settings") or {}).get("shown") or {}
        if "merge_target_branch" in shown:
            raise _Failure("gate_git_unavailable") from exc
        raise _Failure(exc.code or "gate_git_unavailable")


class _DbRetry(_Stop):
    def __init__(self, code: str):
        super().__init__(None)
        self.code = code


def _outside_job_context(ctx, call) -> None:
    """Run ``call`` with the job's lock context unbound (it holds nothing between phases), so what it locks is its
    own; the context is bound again for the Runner's own end."""
    locks = _locks()
    locks.unbind(ctx.lock_ctx)
    try:
        call()
    finally:
        locks.bind(ctx.lock_ctx)


def wake_next(flow_id: str) -> None:
    """The group's next gate job in acceptance order may run now (its predecessor ended): its wake-up signal. The
    Sweeper's candidate scan picks it up as well; this only saves the wait. Never raises."""
    try:
        store = _store()
        job = store.next_gate_publish(flow_id)
        if job is not None and job.get("status") in ("pending", "blocked", "retry_wait"):
            store.notify_created(job)
    except Exception:  # noqa: BLE001
        _log.warning("gate publish could not wake the next job of %s", flow_id, exc_info=True)


def after_terminal(flow_id: str, run_id: str) -> None:
    """After a gate job ended or parked (and its commit): a Stop waiting for it goes on, and the group's next gate job
    may run. Never raises."""
    try:
        run = legacy.run_store.run_by_id(run_id)
        if run is not None and run["status"] == "stopping":
            from flowgate.flow.graph.run import stop
            stop.advance(flow_id, run_id)
    except Exception:  # noqa: BLE001
        _log.exception("gate publish could not let the Stop go on run=%s", run_id)
    _retry_reserved_integrations(flow_id)
    wake_next(flow_id)


def _retry_reserved_integrations(flow_id: str) -> None:
    """(D3 ⓐ-2): a reservation that ended with no pin (canceled, resolved, abandoned) releases no G/M a
    waiting integration (``pending`` / ``gate_snapshot_reserved``) hears: the Flow's drain is asked here, after the
    decision's commit and outside every guard, when the Flow's active run has an integration waiting. Never raises."""
    try:
        from flowgate.flow.graph.run.result import merge as result_merge
        run = legacy.run_store.active_run(flow_id)
        if run is not None and run["status"] in ("running", "paused", "idle") and \
                result_merge.in_progress(run["run_id"]):
            result_merge.request(flow_id, failed=False)
    except Exception:  # noqa: BLE001
        _log.exception("gate publish could not retry the waiting integrations of %s", flow_id)
