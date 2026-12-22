"""The ``gate_publish`` job: a confirm's Git apply, archive and completion.

A confirm that needs Git work is accepted with this job (``intake``); the gate stays open and held until the job is
done. The job is a Runner executor (``job_runner``), so it uses the existing claim, lease, fenced writes, lock manager
domains and their order (G, then W or B, then R, then M), backoff and reconcile. Phases, each recorded before its step:

    start -> snapshot (G, M) -> merge (B or W) -> push (merge: B or W, then R; commit: R) -> archive (M)
          -> db_finalize -> done

* order: the gate jobs of one group run in their acceptance order (``job_store.gate_publish_predecessor``: a job whose
  earlier job of the group is unfinished is not claimed), and from its acceptance until its snapshot is pinned a
  decision holds the group branch against the group result writers (``repository.snapshot_reservations``: the attempt
  integration and the end cleanup wait), so nothing integrated after the acceptance enters its snapshot.
* snapshot: under the group's G the group branch HEAD - the result already approved and integrated - is the frozen SHA,
  pinned in ``refs/flowgate/gate-pin/<decision>`` (M) and stored on the decision before G is let go. A pin an earlier
  claim made and could not store is that snapshot: it is taken back (checked to be a commit of the group branch), never
  replaced by the HEAD of now. Uncommitted files of the work tree are never taken (counted in the evidence only).
* merge (merge mode): the frozen SHA into the group's work base branch (``git_adapter.merge``): already contained ->
  nothing changes; a conflict is handed to the existing merge review with the decision id in its session, and the job
  waits (parked, going on by itself once the review closed). commit mode makes no commit: the frozen SHA is the result.
* push (``push`` on): a plain push of the result to origin (merge: the work base branch, commit: the group branch). A
  failed or timed-out command is judged by reading the remote: holding our SHA (or a descendant) is pushed, unreadable
  is unknown, a network failure retries with backoff, anything else needs recovery. Never forced. the earlier implementation (NR /
  §4.3): merge mode holds W(target) or B, then R, for the whole phase, checks the local target and its checkout
  against the applied SHA (pushing the local target, another owner's result on top recorded as ``foreign_included``),
  and a push refused because only the remote went ahead (``push_remote_ahead``) merges the fetched remote tip into the
  target (the ``remote_sync`` effect, its own attempt) and pushes again, at most ``sync_round_limit()`` rounds. A sync
  conflict goes to the merge review like a merge conflict; the decision's applied SHA stays its merge result.
* archive (``archive`` on): the intent is stored first (the phase's effect ``unknown``), then
  ``refs/flowgate/gate-archive/<decision>`` at the frozen SHA (and ``-applied`` at a merge result), then the
  checkpoint row with the effect ``succeeded`` in one transaction - the same ref and SHA again is reused, another SHA
  needs recovery. An archive cut off after its ref never reads as "no effect".
* db_finalize: one Flow guard transaction - the job ``succeeded`` (fenced by its lease), the decision ``succeeded``
  (by its version), the gate ``done`` with its attempt ended (``gate_confirmed``, linked to the decision) and what
  follows by the run's own rules (a paused / stopping / idle run's propagation waits). A DB failure after the Git work
  retries this phase only.

Every write of the worker - the job row, the decision, a phase's evidence, the checkpoint - is one short transaction
that first writes the job row under the claim's lease (``_guarded``: a fenced write, so a lost or discarded lease
writes nothing) and checks the decision is still this job's and unfinished. A worker whose lease went away during a
Git command therefore leaves the phase's evidence as it was before the command (``unknown``), and the next owner
judges it from Git. Every step first reads what an earlier claim left (the phase's effect row, the refs, the merge
attempt), so a restart, a lost lease or a reconcile never repeats a merge, a push or an archive. A failure the job
cannot get past parks it: ``recovery_required`` with ``phase_note`` gate_failed / gate_recovery (never retried on its
own) and the decision ``failed`` (no effect outside, the design) or ``recovery_required`` (effects present or
unknown, §7.3.2), for the person's retry / cancel / resolve (``recovery``). A Stop's cancel request is honoured at every
phase boundary: with no effect the decision is canceled and the job cancelled (the Stop then puts the gate back to
pending), with effects the job parks for recovery. Locks are never held across the DB phase, and no Git or network
wait happens in a Flow guard.

Nothing of a remote's credentials is kept: errors are safe codes, texts are scrubbed (``redact``).
"""
from __future__ import annotations

import logging
from typing import Optional

from flowgate.delivery.gate.decisions.publish import git_adapter as git
from flowgate.delivery.gate.decisions import engine_access as legacy
from flowgate.delivery.gate.decisions.publish import redact
from flowgate.delivery.gate.decisions import repository as repo
from flowgate.delivery.gate.decisions.publish.job_core import (  # noqa: F401 (re-exported)
    KIND, PHASES, JOB_EVENT, STOP_REQUESTED, _store, _locks, _runner, _db, _LEASE_CLEARED, _Stop, Plan, plan_of,
    _payload, _evidence, _guarded, _move_in, _clean_effect, _effect, _phase, effects_now, _blocked, _Transient,
    _Failure, _Recovery, _park, _transient, _self_cancel, _boundary, _mode, _acquire, _release, _slot, _DbRetry,
    _outside_job_context, wake_next, after_terminal, _retry_reserved_integrations,
)
from flowgate.delivery.gate.decisions.publish.job_sync import (  # noqa: F401 (re-exported)
    SYNC_PHASE, SYNC_ROUNDS_ENV, SYNC_ROUNDS_DEFAULT, FOREIGN_LIST_MAX, sync_round_limit, _target_is_base,
    _push, _push_attempt, _target_check, _foreign_included, _last_sync_commit, sync_commit_to_keep,
    _landed_sync_commit, _sync_effect, _sync_round, _target_at, _sync_done, _settle_sync,
)

_log = logging.getLogger(__name__)


# ── the steps ────────────────────────────────────────────────────────────────

def _snapshot(ctx, plan: Plan) -> str:
    decision = repo.get(plan.decision_id)
    slot = _slot(plan)
    pin = git.pin_ref(plan.decision_id)
    held: list = []
    try:
        frozen = decision.get("frozen_sha")
        if frozen and (repo.effect(plan.decision_id, "snapshot") or {}).get("status") == repo.DONE:
            if git.rev(slot.base_root, pin) == frozen:
                return frozen
        _acquire(ctx, "G", plan, held=held)
        adopted = False
        if not frozen:
            head = git.rev(slot.base_root, f"refs/heads/{slot.group_branch}")
            if head is git.READ_ERROR:
                raise _Transient("group_branch_unreadable")
            if head is None:
                raise _Failure("group_branch_missing")
            pinned = git.rev(slot.base_root, pin)
            if pinned is git.READ_ERROR:
                raise _Transient("pin_ref_unreadable")
            if pinned:
                # An earlier claim pinned this decision's snapshot and ended before storing it: that pin is the
                # snapshot (it is named by the decision id). It must be a commit of the group branch; the HEAD of now
                # is never taken instead.
                if not git.commit_exists(slot.base_root, pinned) or \
                        git.covers(slot.base_root, head, pinned) is not True:
                    raise _Recovery("pin_ref_mismatch")
                frozen, adopted = pinned, True
            else:
                frozen = head
        uncommitted = git.uncommitted(slot.wt_path)
        if not adopted:
            _acquire(ctx, "M", plan, held=held)
            made = git.create_ref(slot.base_root, pin, frozen)
            if made == "error":
                raise _Transient("pin_ref_unwritable")
            if made == "other":
                raise _Recovery("pin_ref_mismatch")
        accepted_head = (decision.get("settings") or {}).get("group_head")
        job_ev = _evidence(ctx.job)
        job_ev.update({"frozen_sha": frozen, "group_branch": slot.group_branch, "uncommitted_excluded": uncommitted})
        store = _store()
        effect = _clean_effect({
            "status": repo.DONE, "target_ref": pin, "sha_after": frozen, "sha_before": accepted_head,
            "evidence": {"group_branch": slot.group_branch, "uncommitted_excluded": uncommitted, "changed": False,
                         "head_at_accept": accepted_head, "pin_taken_back": adopted,
                         "moved_since_accept": bool(accepted_head) and accepted_head != frozen}})

        def write(current: dict) -> None:
            if current.get("frozen_sha") != frozen:
                _move_in(current, frozen_sha=frozen)
            repo.record_effect(plan.decision_id, "snapshot", **effect)

        _guarded(ctx, plan, write, {"phase": "snapshot", "evidence": store._canonical_json(job_ev)})
        return frozen
    finally:
        _release(ctx, held)


def _merge(ctx, plan: Plan, frozen: str) -> str:
    """The merge into the recorded local target branch; returns the applied SHA (the target head holding the frozen SHA)."""
    done = repo.effect(plan.decision_id, "merge")
    if done and done["status"] == repo.DONE and done.get("sha_after"):
        return done["sha_after"]
    slot = _slot(plan)
    base_branch = (slot.cfg.get("base_branch") or "main").strip() or "main"
    basis = ((repo.get(plan.decision_id) or {}).get("settings") or {}).get("target_basis") or {}
    is_base = basis.get("is_project_base", plan.target_branch == base_branch)
    held: list = []
    try:
        if is_base:
            _acquire(ctx, "B", plan, held=held)
        else:
            _acquire(ctx, "W", plan, target_key=plan.target_branch, held=held)
        _phase(ctx, "merge")
        def started(evidence: dict) -> None:
            _effect(ctx, plan, "merge", status=repo.UNKNOWN, target_ref=f"refs/heads/{plan.target_branch}",
                    sha_before=evidence.get("pre_head"), evidence={**evidence, "frozen_sha": frozen},
                    new_attempt=True)
        try:
            git.validate_merge_target(slot, repo.get(plan.decision_id), ctx.job_id)
            left = git.merge_state(slot, plan.decision_id, ctx.job_id)
            if left is not None:
                return _merge_outcome(ctx, plan, left, frozen)
            result = git.merge(slot, plan.decision_id, ctx.job_id, plan.target_branch, frozen, started,
                               target_sha=plan.target_sha)
        except git.git_error_type() as exc:
            code = exc.code or "merge_failed"
            row = repo.effect(plan.decision_id, "merge")
            prior = (row or {}).get("evidence") or {}
            safe = {"target_branch": plan.target_branch, "accepted_target_sha": plan.target_sha,
                    "stage": "merge_check", "merge_id": prior.get("merge_id")}
            safe.update({k: v for k, v in (exc.details or {}).items() if k in (
                "target_branch", "accepted_target_sha", "observed_target_sha", "target_deleted", "stage",
                "merge_id", "reason", "changed", "observed_unavailable")})
            if row and row["status"] == repo.UNKNOWN and "changed" not in safe:
                mid = prior.get("merge_id")
                session = git._gs().db_git.get_session(mid) if mid else None
                observed = git.rev(slot.base_root, f"refs/heads/{plan.target_branch}")
                if session and session.get("status") == "aborted" and observed == row.get("sha_before"):
                    safe.update(changed=False, observed_target_sha=observed, stage="merge_failed_closed")
            # An unknown effect remains unknown unless no external change is proved.
            unknown = row is not None and row["status"] == repo.UNKNOWN and safe.get("changed") is not False
            _effect(ctx, plan, "merge", status=repo.UNKNOWN if unknown else repo.EFFECT_FAILED,
                    target_ref=f"refs/heads/{plan.target_branch}", error_code=code,
                    evidence={**prior, **safe, "changed": None if unknown else safe.get("changed", False)})
            if plan.target_sha is None and int(getattr(exc, "status", 409) or 409) >= 500:
                raise _Transient(code)
            raise _Recovery(code) if unknown or safe.get("changed") else _Failure(code)
        return _merge_outcome(ctx, plan, result, frozen)
    finally:
        git._mt().invalidate_check_targets(plan.project_id)
        _release(ctx, held)


def _merge_outcome(ctx, plan: Plan, result: dict, frozen: str) -> str:
    outcome = result.get("outcome")
    target_ref = f"refs/heads/{plan.target_branch}"
    basis = ((repo.get(plan.decision_id) or {}).get("settings") or {}).get("target_basis") or {}
    pre_head = result.get("pre_head") or basis.get("accepted_target_sha")
    if outcome == git.CONTAINED:
        _effect(ctx, plan, "merge", status=repo.DONE, target_ref=target_ref, sha_before=pre_head,
                sha_after=result["merge_commit"], evidence={"changed": False, "frozen_sha": frozen})
        return result["merge_commit"]
    if outcome == git.MERGED and result.get("merge_commit"):
        fields = _clean_effect({"status": repo.DONE, "target_ref": target_ref, "sha_before": pre_head,
                                "sha_after": result["merge_commit"],
                                "evidence": {"changed": True, "merge_id": result.get("merge_id"),
                                             "merge_commit": result["merge_commit"], "frozen_sha": frozen}})

        def write(current: dict) -> None:
            repo.record_effect(plan.decision_id, "merge", **fields)
            _move_in(current, target_sha=result["merge_commit"])

        _guarded(ctx, plan, write)
        return result["merge_commit"]
    store = _store()
    if outcome == git.CONFLICT:
        _effect(ctx, plan, "merge", status=repo.PENDING, target_ref=target_ref, error_code="merge_conflict",
                evidence={"changed": False, "merge_id": result.get("merge_id"), "conflict": True,
                          "conflict_count": len(result.get("files") or [])})
        raise _Failure("merge_conflict", note=store.GATE_PARKED_CONFLICT, auto=True)
    if outcome == "conflict_closed":
        _effect(ctx, plan, "merge", status=repo.EFFECT_FAILED, target_ref=target_ref,
                error_code="merge_conflict_aborted", evidence={"changed": False, "merge_id": result.get("merge_id")})
        raise _Failure("merge_conflict_aborted")
    _effect(ctx, plan, "merge", status=repo.UNKNOWN, target_ref=target_ref, error_code="merge_attempt_unsettled",
            evidence={"merge_id": result.get("merge_id")})
    raise _Recovery("merge_attempt_unsettled")


def _archive(ctx, plan: Plan, frozen: str, applied: Optional[str]) -> None:
    done = repo.effect(plan.decision_id, "archive")
    checkpoint = repo.checkpoint_of_decision(plan.decision_id)
    if done and done["status"] == repo.DONE and checkpoint:
        return
    slot = _slot(plan)
    ref, extra = git.archive_ref(plan.decision_id), git.applied_ref(plan.decision_id)
    with_applied = bool(applied) and applied != frozen
    _phase(ctx, "archive")
    if done is None or done["status"] != repo.UNKNOWN:
        # The intent before any ref: an archive cut off after its ref reads as unknown, never as none.
        _effect(ctx, plan, "archive", status=repo.UNKNOWN, target_ref=ref, sha_after=frozen,
                evidence={"applied_ref": extra if with_applied else None, "applied_sha": applied}, new_attempt=True)
    held: list = []
    try:
        _acquire(ctx, "M", plan, held=held)
        first = git.create_ref(slot.base_root, ref, frozen)
        second = git.create_ref(slot.base_root, extra, applied) if with_applied else None
    finally:
        _release(ctx, held)
    if "error" in (first, second):
        raise _Transient("archive_ref_unwritable")
    if "other" in (first, second):
        _effect(ctx, plan, "archive", status=repo.UNKNOWN, target_ref=ref, error_code="archive_ref_mismatch")
        raise _Recovery("archive_ref_mismatch")

    def write(_current: dict) -> None:
        found = repo.checkpoint_of_decision(plan.decision_id)
        if found is None:
            found = repo.insert_checkpoint({
                "decision_id": plan.decision_id, "group_id": plan.group_id, "run_id": plan.run_id,
                "node_key": plan.node_key, "attempt_id": plan.attempt_id, "source_sha": frozen,
                "applied_sha": applied, "ref_name": ref, "applied_ref": extra if second is not None else None,
                "restore_info": {"kind": "gate_checkpoint", "consumable": False, "branch": plan.group_branch,
                                 "mode": plan.mode}})
        # The refs are this decision's own (named by its id): found already there, they are still its effect.
        repo.record_effect(plan.decision_id, "archive", **_clean_effect({
            "status": repo.DONE, "target_ref": ref, "sha_after": frozen, "archive_id": found["archive_id"],
            "evidence": {"changed": True, "reused": first == "same", "applied_ref": found.get("applied_ref"),
                         "applied_sha": applied}}))

    _guarded(ctx, plan, write)


# ── db_finalize (one Flow guard transaction) ─────────────────────────────────

def _complete(ctx, plan: Plan) -> None:
    from flowgate.delivery.gate.decisions.intake import service as intake
    store = _store()
    _get_store, now_iso = _db()
    written: dict = {}
    store.ensure_lease(ctx)

    def body_of(run: dict, jobs: list) -> dict:
        decision = repo.get(plan.decision_id)
        if decision is None or decision.get("job_id") != ctx.job_id:
            raise store.LeaseLost(ctx.job_id)
        if decision["status"] != repo.ACCEPTED:
            raise _Recovery("gate_decision_not_accepted")
        run_ctx = legacy.load_context(run, plan.project_id, decision["actor_user_id"], jobs)
        state = legacy.read_run_state(run_ctx)
        node = state.node(plan.node_key)
        if node is None or node.status != "open":
            raise _Recovery("gate_not_open")
        policies = legacy.policies_of(legacy.run_store.policy_entries(plan.run_id))
        written.update(store.fenced_write(ctx, dict(status="succeeded", phase="done", finished_at=now_iso(),
                                                    result={"decision_id": plan.decision_id, "confirmed": True},
                                                    phase_note=None, **_LEASE_CLEARED), update_local=False))
        if not repo.move(plan.decision_id, decision["decision_version"], repo.SUCCEEDED):
            raise AssertionError("gate decision moved under its job's lease")
        stored = repo.get(plan.decision_id)
        from flowgate.delivery.gate.decisions.intake.run_hold import gate_resume_wake
        gate_resume_wake(run_ctx, decision)
        # An asynchronous publish must not use either generic approval wake/continuation hook to bypass intent.
        run_ctx.gate_resume_deferred = run_ctx.run.get("status") != "running"
        state = legacy.read_run_state(run_ctx)
        intake._apply(run_ctx, state, policies, legacy.GATE_EVENTS["confirmed"], plan.node_key,
                      decision["actor_user_id"], decision.get("decision_comment"), stored)
        return {"status": run["status"]}

    try:
        outcome = legacy.guarded_run(plan.run_id, body_of)
    except (_Stop, store.LeaseLost):
        raise
    except Exception as exc:  # noqa: BLE001 — Git is done; only this phase is retried
        _log.warning("gate publish db_finalize failed: %s (%s)", ctx.job_id, type(exc).__name__, exc_info=True)
        raise _DbRetry("gate_db_finalize_failed")
    ctx.job.update(written)
    _outside_job_context(ctx, lambda: after_terminal(plan.group_id, plan.run_id))
    _log.info("gate publish done: %s decision=%s run=%s", ctx.job_id, plan.decision_id, outcome.get("status"))


# ── executor ─────────────────────────────────────────────────────────────────

def _close_after_terminal(ctx, decision: dict) -> None:
    """The decision ended while its job did not (a resolve wrote both; a job row left behind): end the job too."""
    store = _store()
    get_store, now_iso = _db()
    ok = decision["status"] == repo.SUCCEEDED
    note = None if ok else (store.GATE_CANCEL_ABANDONED if decision["status"] == repo.ABANDONED
                            else store.GATE_CANCEL_NO_EFFECT)
    with get_store().transaction():
        written = store.fenced_write(ctx, dict(status="succeeded" if ok else "cancelled", phase="done" if ok else
                                               ctx.job.get("phase"), phase_note=note, finished_at=now_iso(),
                                               result={"decision_id": decision["decision_id"],
                                                       "decision_status": decision["status"]},
                                               **_LEASE_CLEARED), update_local=False)
    ctx.job.update(written)


def run(ctx, entry: str):
    """Runner executor. None once the outcome is written, else the claim's result (blocked / transient)."""
    store = _store()
    if entry != store.PUBLISH:
        raise store.JobProgramError("gate_publish_entry_not_publish", job_id=ctx.job_id, entry=entry)
    job = ctx.job
    decision_id = _payload(job).get("decision_id")
    decision = repo.get(decision_id) if decision_id else None
    if decision is None:                             # never run blindly: parked for a person, never retried alone
        store.job_write(ctx, status="recovery_required", last_error_code="gate_decision_missing",
                        phase_note=store.GATE_PARKED_RECOVERY, retryable=0, recovery_since=None, **_LEASE_CLEARED)
        return None
    if decision["status"] in repo.TERMINAL:
        _close_after_terminal(ctx, decision)
        return None
    plan = plan_of(job, decision)
    try:
        # All claims, including Sweeper and db_finalize-only retries, share the same command-intent fence.
        from flowgate.delivery.gate.decisions.intake.run_hold import gate_resume_wake
        def wake(run, jobs):
            store.ensure_lease(ctx)
            current = repo.get(plan.decision_id)
            if current is None or current.get("job_id") != ctx.job_id or current["status"] not in repo.RESERVING:
                raise store.LeaseLost(ctx.job_id)
            gate_resume_wake(legacy.load_context(run, plan.project_id, current["actor_user_id"], jobs), current)
        _outside_job_context(ctx, lambda: legacy.guarded_run(plan.run_id, wake))
        if (job.get("phase") or "start") != "db_finalize":
            if decision["status"] != repo.ACCEPTED:
                _guarded(ctx, plan, lambda current: current["status"] == repo.ACCEPTED or
                         _move_in(current, repo.ACCEPTED, last_error_code=None))
            _boundary(ctx, plan)
            frozen = _snapshot(ctx, plan)
            applied = frozen
            _boundary(ctx, plan)
            if plan.mode == "merge":
                applied = _merge(ctx, plan, frozen)
                _boundary(ctx, plan)
            if plan.push:
                _push(ctx, plan, applied)
                _boundary(ctx, plan)
            if plan.archive:
                _archive(ctx, plan, frozen, applied if plan.mode == "merge" else None)
                _boundary(ctx, plan)
            _phase(ctx, "db_finalize")
        _complete(ctx, plan)
        return None
    except _DbRetry as stop:
        return store.RunResult(store.TRANSIENT, code=stop.code, db_finalize_only=True)
    except _Transient as stop:
        return _transient(ctx, plan, stop.code)
    except _Failure as stop:
        if plan.mode == "merge" and stop.code == "gate_git_unavailable" and repo.effect(plan.decision_id, "merge") is None:
            basis = ((repo.get(plan.decision_id) or {}).get("settings") or {}).get("target_basis") or {}
            _effect(ctx, plan, "merge", status=repo.EFFECT_FAILED, error_code=stop.code,
                    target_ref=f"refs/heads/{plan.target_branch}", evidence={"changed": False, "stage": "slot_check",
                    "target_branch": plan.target_branch, "accepted_target_sha": basis.get("accepted_target_sha")})
        _park(ctx, plan, stop.code, note=stop.note, auto=stop.auto,
              force_recovery=getattr(stop, "force_recovery", False))
        return None
    except _Stop as stop:
        return stop.result
    except git.git_error_type() as exc:
        _park(ctx, plan, exc.code or "git_error")
        return None


# ── Runner registration ──────────────────────────────────────────────────────

def _decide(job: dict):
    """L 4.4 rows of this kind: an interrupted claim resumes at its recorded phase - every step reads its own
    evidence first. A job parked for a person stays parked; a conflict hand-off goes on once its review closed."""
    runner, store = _runner(), _store()
    note = job.get("phase_note")
    if note == store.GATE_PARKED_CONFLICT:
        merge_id = (_conflict_merge_id(job))
        if merge_id is not None:
            from flowgate.delivery.gate.merge import review as gs
            session = gs.db_git.get_session(merge_id)
            if session is not None and session.get("status") == "open":
                return runner.Decision(runner.UNDECIDABLE, code="merge_conflict")
        return runner.Decision(runner.NOT_APPLIED)
    if note in (store.GATE_PARKED_FAILED, store.GATE_PARKED_RECOVERY):
        return runner.Decision(runner.UNDECIDABLE, code=job.get("last_error_code") or "gate_parked")
    return runner.Decision(runner.NOT_APPLIED)


def _conflict_merge_id(job: dict) -> Optional[int]:
    """The merge id of the decision's active conflict (0132 NR §4.3): a remote sync waiting for its review
    (``remote_sync`` pending with ``conflict``) first, else the decision's own merge attempt. Every reader of "is the
    conflict review still open" - the Sweeper's ``_decide``, ``recovery._conflict_open`` (retry / cancel) and the
    Stop's ``_settle_gate_decisions`` (through it) - asks here. A sync row still ``unknown`` names the attempt of a
    round not yet settled (a claim cut off after its conflict hand-off, before the ``pending`` record): that attempt
    is the newest of the decision (the merge is done before any sync), so it is the one read too."""
    decision_id = _payload(job).get("decision_id")
    if not decision_id:
        return None
    sync = repo.effect(decision_id, SYNC_PHASE)
    sync_evidence = (sync or {}).get("evidence") or {}
    if sync is not None and sync_evidence.get("merge_id") is not None and (
            sync["status"] == repo.UNKNOWN or (sync["status"] == repo.PENDING and sync_evidence.get("conflict"))):
        merge_id = sync_evidence.get("merge_id")
    else:
        row = repo.effect(decision_id, "merge")
        merge_id = ((row or {}).get("evidence") or {}).get("merge_id")
    try:
        return int(merge_id) if merge_id is not None else None
    except (TypeError, ValueError):
        return None


def notify(job: dict) -> None:
    """After a Runner / Sweeper body moved the job (its commit done): the screen's refresh signal, credential-free."""
    try:
        from flowgate.delivery.gate.merge import review as gs
        p = _payload(job)
        gs._emit(JOB_EVENT, job.get("project_id"), job.get("group_id"), redact.scrub_value({
            "project": job.get("project_id"), "group_id": job.get("group_id"), "job_id": job.get("job_id"),
            "status": job.get("status"), "phase": job.get("phase"),
            "last_error_code": redact.safe_code(job.get("last_error_code"), "") or None,
            "decision_id": p.get("decision_id"), "run_id": p.get("run_id"), "node_key": p.get("node_key")}))
    except Exception:  # noqa: BLE001
        _log.warning("gate publish event failed: %s", job.get("job_id"), exc_info=True)


def install() -> None:
    """Executor, deciders and observer of ``gate_publish`` - and of the end cleanup job (``cleanup``). Idempotent."""
    runner = _runner()
    runner.register_executor(KIND, run)
    for phase in PHASES:
        runner.register_decider(KIND, phase, _decide)
    runner.register_observer(KIND, notify)
    from flowgate.delivery.gate.decisions.publish import cleanup
    cleanup.install()
