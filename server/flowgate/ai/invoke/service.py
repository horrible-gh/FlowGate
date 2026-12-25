"""AI invoke engine — the stable import path.

The implementation lives in the `ai_invoke/` package next to this file, laid out along
's module boundaries. This module is the compatibility surface asks for
and re-exports the package facade. 0550 adds one deliberately narrow boundary here:
pre-worker admission failures must not strand a group lease, and unexpected failures
must cross the HTTP boundary with a useful code/message instead of becoming an opaque
500 that the client can only render as "AI run failed to start".
"""

from __future__ import annotations

from fastapi import HTTPException

from flowgate.ai.invoke.engine.runtime import admission_run_id, admission_identity, ScratchPathConflict

from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.invoke.engine import facade as _facade
from flowgate.ai.invoke.engine.facade import *  # noqa: F401,F403  (inventory: facade.__all__)


# Keep the real implementation addressable for tests and for this compatibility wrapper.
# Package-internal seams resolve ai_invoke_service.start_run at call time, so this wrapper
# covers both the route's first hop and continuation/review hops without changing facade.py.
_admission_start_run = start_run


def get_stored_run(run_id: str) -> dict | None:
    """The run's database row, for a run that is no longer in memory (e.g. after a restart)."""
    from flowgate.ai.invoke.repository import ai_invoke_runs
    from flowgate.infra.db.connection import get_store
    # The transaction rolls back on lookup failure, so a PostgreSQL connection cannot
    # return to the pool in aborted state.
    with get_store().transaction():
        return ai_invoke_runs.get(run_id)


def _rollback_partial_group_admission(kwargs: dict, active_before: dict | None,
                                      expected_run_id: str | None) -> None:
    """Best-effort cleanup for a start_run exception before a usable run exists.

    start_run acquires a durable group lease before token/mention/scratch/run setup. Several
    operations after that acquire can raise. The normal named failures clean themselves up,
    but an unexpected exception used to escape with the lease still present, leaving the UI
    on the AI release action even though no worker ever started.

    Never touch a lease that existed before this call, a project-scoped run, or a lease whose
    run is already present in the live registry. Those are real owners, not partial admission.
    """
    if not expected_run_id or active_before is not None or kwargs.get("action_scope") == "resolve_base_dirty":
        return
    execution = admission_identity.get()
    if execution:
        from flowgate.ai.invoke.repository import ai_run_identity
        try:
            ai_run_identity.assert_owner(execution)
        except Exception:
            return
    group_id = str(kwargs.get("group_id") or "")
    if not group_id:
        return
    try:
        active = db_group_ai_leases.get_active(group_id)
    except Exception:
        _facade.logger.warning(
            "ai-invoke partial-admission cleanup could not read lease for %s",
            group_id,
            exc_info=True,
        )
        return
    if not active:
        return
    run_id = str(active.get("run_id") or "")
    if run_id != expected_run_id:
        return
    # A registered run has crossed the in-memory admission boundary. Its worker/finalizer owns
    # cleanup; releasing it here would turn an unrelated post-start exception into split-brain.
    with _facade._runs_lock:
        if run_id in _facade._runs:
            return
    issued_to = kwargs.get("issued_to")
    lease_owner = active.get("worker_identity")
    if issued_to and lease_owner and lease_owner != issued_to:
        return
    action_scope = kwargs.get("action_scope")
    lease_scope = active.get("action_scope")
    if action_scope and lease_scope and lease_scope != action_scope:
        return

    token_id = active.get("token_id")
    if token_id:
        try:
            token_service.revoke(token_id, reason="ai_invoke_partial_admission_rollback")
        except Exception:
            _facade.logger.warning(
                "ai-invoke partial-admission token rollback failed run_id=%s token_id=%s",
                run_id,
                token_id,
                exc_info=True,
            )
    try:
        db_group_ai_leases.release(
            group_id,
            run_id,
            reason="admission_rollback_unexpected_start_failure",
        )
    except Exception:
        _facade.logger.warning(
            "ai-invoke partial-admission lease rollback failed run_id=%s group_id=%s",
            run_id,
            group_id,
            exc_info=True,
        )


def _rollback_owned_admission_context(run):
    if not run:
        return
    from flowgate.ai.invoke.engine import runtime
    from flowgate.ai.invoke.repository import ai_run_identity, project_ai_leases
    from pathlib import Path
    try:
        ai_run_identity.assert_owner(run)
        with _facade._runs_lock:
            if run["run_id"] in _facade._runs:
                return
    except Exception:
        _facade.logger.warning("ai-invoke admission rollback ownership unconfirmed run_id=%s", run.get("run_id"))
        return
    actions = []
    if run.get("token_id"):
        actions.append(("token", lambda: token_service.revoke(run["token_id"], reason="ai_invoke_admission_rollback")))
    if run.get("scratch_dir"):
        actions.append(("scratch", lambda: runtime._delete_owned_scratch(
            run["project_id"], run["run_id"], Path(run["scratch_dir"]), run["execution_nonce"])))
    if run.get("action_scope") == "resolve_base_dirty":
        actions.append(("project_lease", lambda: project_ai_leases.release(run["project_id"], run["run_id"])))
    elif not run.get("graph_exec_id"):
        actions.append(("group_lease", lambda: db_group_ai_leases.release(
            run["group_id"], run["run_id"], reason="admission_rollback")))
    for stage, action in actions:
        try:
            result = action()
            if stage == "scratch" and not result[0]:
                raise RuntimeError("scratch retained")
        except Exception:
            _facade.logger.warning("ai-invoke admission rollback incomplete run_id=%s stage=%s", run.get("run_id"), stage)


def start_run(*args, **kwargs):
    """Compatibility entry point with a fail-closed partial-admission rollback.

    Expected domain errors retain their established route mapping. Only an unexpected
    exception is normalized to a structured HTTPException after cleanup, so the browser can
    show the real exception class/message and the operator can retry immediately instead of
    being blocked by a lease for a worker that never existed.
    """
    if args:
        # admission.start_run is keyword-only. Keep its TypeError contract rather than invent
        # a positional compatibility surface here.
        return _admission_start_run(*args, **kwargs)

    if kwargs.get("action_scope") == "resolve_conflict":
        from flowgate.flow.card.merge import auto_resolve
        auto_resolve.admission_requested(kwargs.get("merge_id"))
    group_id = str(kwargs.get("group_id") or "")
    active_before = None
    if group_id and kwargs.get("action_scope") != "resolve_base_dirty":
        try:
            active_before = db_group_ai_leases.get_active(group_id)
        except Exception:
            # Admission itself remains authoritative. A diagnostic pre-read must never make a
            # start fail that previously could have succeeded.
            active_before = None

    identity_token = admission_run_id.set(None)
    execution_token = admission_identity.set(None)
    admitted = False
    try:
        result = _admission_start_run(**kwargs)
        admitted = True
        return result
    except (HTTPException, LookupError, ValueError):
        raise
    except ScratchPathConflict as exc:
        # the run's scratch path is held by another execution.
        # Nothing was registered as this run's scratch and no worker/provider exists; undo only
        # what this admission acquired (the lease/token here, the owned context in finally) and
        # answer a structured conflict the operator can act on by starting again (new run id).
        _rollback_partial_group_admission(kwargs, active_before, admission_run_id.get())
        _facade.logger.warning(
            "ai-invoke start refused: scratch path conflict group_id=%s action_scope=%s run_id=%s "
            "phase=%s errno=%s winerror=%s",
            group_id, kwargs.get("action_scope"), exc.run_id, exc.phase, exc.os_errno, exc.os_winerror,
            exc_info=True,
        )
        raise HTTPException(
            status_code=409,
            detail={
                "code": exc.code,
                "message": "This run's scratch folder already exists for another run, so nothing was "
                           "started. Start the run again.",
                "phase": exc.phase,
                "run_id": exc.run_id,
                "retryable": True,
            },
        ) from exc
    except Exception as exc:
        _rollback_partial_group_admission(kwargs, active_before, admission_run_id.get())
        _facade.logger.exception(
            "ai-invoke unexpected pre-run start failure group_id=%s action_scope=%s",
            group_id,
            kwargs.get("action_scope"),
        )
        # The route already preserves HTTPException detail through its normal _err() path.
        # Keep the detail bounded and never include token/prompt/provider-secret material.
        # an OS error's str names the absolute server path; show errno/strerror only.
        detail = (f"[Errno {exc.errno}] {exc.strerror}" if isinstance(exc, OSError) and exc.strerror
                  else str(exc)).strip()
        if len(detail) > 300:
            detail = detail[:300] + "..."
        message = type(exc).__name__ + (f": {detail}" if detail else "")
        # a refused run-ID allocator (contract at an unknown version, e.g. a newer
        # binary activated it) is not a random internal error. Name it on the card.
        cutover = isinstance(exc, RuntimeError) and detail in (
            "ai_run_allocator_cutover_required", "ai_run_allocator_incompatible_version")
        raise HTTPException(
            status_code=500,
            detail={
                "code": "ai_run_allocator_cutover_required" if cutover else "ai_invoke_start_internal_error",
                "message": message,
                "phase": "pre_run_admission",
            },
        ) from exc
    finally:
        if not admitted:
            _rollback_owned_admission_context(admission_identity.get())
        admission_identity.reset(execution_token)
        admission_run_id.reset(identity_token)
