"""Independent, retryable terminal cleanup for an exited provider.

No provider execution or workflow advancement belongs here. Callers must cross the
provider-return boundary first. Each step claims only a short in-memory lock; a
blocked record writer cannot prevent recovery from attempting lease cleanup.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone

from flowgate.ai.invoke.repository import group_ai_leases
from flowgate.ai.invoke.repository import project_ai_leases
from flowgate.ai.invoke.engine.runtime import _svc, logger


def check_owner(run: dict) -> bool:
    """Fail before cleanup/publication effects when execution ownership is uncertain."""
    from flowgate.ai.invoke.repository.ai_run_identity import assert_owner
    try:
        assert_owner(run)
    except Exception:
        run["identity_conflict"] = True
        run["scratch_retained"] = run.get("scratch_dir")
        run.setdefault("terminal_cleanup_errors", {})["identity"] = "ownership_unconfirmed"
        logger.warning("ai-invoke %s: ownership unconfirmed; preserving records and scratch",
                       run.get("run_id"))
        return False
    return True


def attempt(run: dict, name: str, action) -> bool:
    """Run a cleanup effect once on success; leave failures available for retry."""
    lock = run.setdefault("_terminal_lock", threading.RLock())
    with lock:
        done = run.setdefault("_terminal_done", set())
        busy = run.setdefault("_terminal_busy", set())
        if name in done:
            return True
        if name in busy:
            return False
        busy.add(name)
    try:
        action()
    except Exception as exc:
        with lock:
            errors = run.setdefault("terminal_cleanup_errors", {})
            errors[name] = type(exc).__name__
        logger.exception("ai-invoke %s: terminal cleanup step %s failed",
                         run.get("run_id"), name)
        return False
    else:
        with lock:
            done.add(name)
            run.setdefault("terminal_cleanup_errors", {}).pop(name, None)
        return True
    finally:
        with lock:
            busy.discard(name)


def provider_stopped(run: dict) -> bool:
    # API runs have no child. The worker flag, not the absence of a PID, fences them.
    if run.get("_provider_active"):
        return False
    # a remote Job not yet settled (or whose unconfirmed end could
    # not be fenced by token revocation) keeps the run "alive" so leases are not released.
    if run.get("remote_job_active"):
        return False
    proc = run.get("proc")
    if proc is not None:
        try:
            return proc.poll() is not None
        except Exception:
            logger.exception("ai-invoke %s: cannot confirm provider exit", run.get("run_id"))
            return False
    return True


def release_owned_lease(run: dict, reason: str) -> None:
    """Never delete by group/project alone, even after a successor has adopted."""
    if run.get("action_scope") == "resolve_base_dirty":
        project_ai_leases.release(str(run.get("project_id") or ""), run["run_id"])
        row = project_ai_leases.get_active(str(run.get("project_id") or ""))
    elif run.get("lease_scope") == "conversation":
        from flowgate.ai.invoke.repository import chat_ai_leases
        chat_ai_leases.release(run["group_id"], run["run_id"], reason=reason)
        if chat_ai_leases.get_by_run_id(run["run_id"]):
            raise RuntimeError("terminal chat lease still belongs to this run")
        return
    elif run.get("group_id"):
        group_ai_leases.release(run["group_id"], run["run_id"], reason=reason)
        row = group_ai_leases.get(run["group_id"])
    else:
        return
    if row and row.get("run_id") == run["run_id"]:
        raise RuntimeError("terminal lease still belongs to this run")
    if run.get("group_id") and not run.get("graph_exec_id") and run.get("action_scope") != "resolve_base_dirty":
        # The legacy lease release committed; no Flow guard is held here.
        from flowgate.flow.graph.run.execution import service as execution
        execution.settle(run["group_id"])



def _handoff(run: dict) -> None:
    group_ai_leases.begin_handoff(run["group_id"], run["run_id"])
    row = group_ai_leases.get(run["group_id"])
    if row and row.get("run_id") == run["run_id"] and row.get("state") != "releasing":
        raise RuntimeError("handoff lease did not enter releasing")


def cleanup(run: dict, *, handoff: bool = False, reason: str = "normal_finish") -> bool:
    """Low-level fallback usable even when judge/finalize were never called.

    A release failure is visible in terminal_cleanup_errors/lease_cleanup_pending.
    It never claims the DB was fixed. The dead worker still becomes non-live, so
    the existing manual recovery remains usable during an actual DB outage.
    """
    if not check_owner(run):
        return False
    if not provider_stopped(run):
        run["lease_cleanup_pending"] = True
        return False
    from flowgate.delivery.report.self_check import progress as tr_self_check_progress
    children_ok = attempt(run, "self_check_end", lambda: tr_self_check_progress.end_owned(
        run, boundary="run", reason=reason))
    from flowgate.flow.graph.ports import graph_execution_hooks
    graph_ok = attempt(run, "graph_execution_end", lambda: graph_execution_hooks.call("finish", run))
    # Once abandoned/released, a late finalizer must never reopen handoff.
    if run.get("_terminal_abandoned") or "lease_release" in run.get("_terminal_done", ()):
        handoff = False
    if handoff and run.get("action_scope") != "resolve_base_dirty":
        lease_ok = attempt(run, "lease_handoff", lambda: _handoff(run))
    else:
        lease_ok = attempt(run, "lease_release", lambda: release_owned_lease(run, reason))
    lease_ok = lease_ok and graph_ok and children_ok
    run["lease_cleanup_pending"] = not lease_ok

    def _cleanup_run_snapshots() -> None:
        from flowgate.ai.source.snapshot import materialization as snapshot_materialization_service
        # The FK'd actor must be a real users.user_id: the run's own issued-to user when
        # known, else the reserved system user (migration 038) — never a free-text label.
        snapshot_materialization_service.cleanup_for_run(
            str(run.get("run_id") or ""),
            actor=run.get("issued_to") or snapshot_materialization_service.SYSTEM_ACTOR_USER_ID,
        )

    attempt(run, "snapshot_cleanup", _cleanup_run_snapshots)

    if run.get("action_scope") == "resolve_conflict" and run.get("merge_id") is not None:
        # flowgate.v02test.0068: a resolver that ended with conflicts left FAILED - say so on its
        # session, where the conflict card and the Git execution waiting on it read it.
        def _note_resolver_end() -> None:
            from flowgate.delivery.gate.merge import conflict as git_conflict
            git_conflict.note_resolver_finished(int(run["merge_id"]), run)

        attempt(run, "resolver_end", _note_resolver_end)

    run.setdefault("outcome", "none")
    if not run.get("outcome"):
        run["outcome"] = "none"
    run.setdefault("end_reason", "worker_error")
    if not run.get("finished_at"):
        run["finished_at"] = datetime.now(timezone.utc).isoformat()
    run["duration_ms"] = int((time.monotonic() - run.get("started_mono", time.monotonic())) * 1000)
    run["status"] = "finished"
    run["proc"] = None

    # Keep token IDs and redaction history for diagnostics, discard the live credential.
    # The normal scope-token policies (consumption, reuse, handoff) remain authoritative.
    run.pop("raw_token", None)
    publish(run)
    return lease_ok


def publish(run: dict) -> None:
    """At most one successful publication per verdict, including a later park."""
    if not check_owner(run):
        return
    run["_record_persisted"] = False
    version = str((run.get("stop_code"), run.get("end_reason"), run.get("outcome")))
    if not attempt(run, "persist:" + version, lambda:
            require_success(_svc()._persist_run_record(run), "run record persist")):
        return
    run["_record_persisted"] = True
    attempt(run, "finished_event:" + version, lambda: _svc()._broadcast(
        run, "ai_invoke_finished", _svc().finished_payload(run)))
    attempt(run, "refresh_event:" + version, lambda: _svc()._broadcast(
        run, "group_view_refresh",
        {"group_id": run.get("group_id"), "reason": "ai_invoke_finished"}))


def abandon_handoff(run: dict, *, stop_code: str) -> None:
    """Preserve the predecessor's intent and release only its ownership on failure."""
    if not claim_abandon(run):
        return
    pending = run.get("_terminal_pending")
    if pending is None:
        pending = _svc().peek_auto_resume(run.get("group_id"))
    if pending is not None:
        run["_terminal_pending"] = pending
        _svc()._park_handoff(run, pending, stop_code)
        # Identity CAS protects an intent replaced by a successor or another producer.
        attempt(run, "consume_abandoned_handoff", lambda:
                _svc()._pop_auto_resume_if_same(run.get("group_id"), pending))

# Only an engine-triggered successor inherits this context. It is reset before
# leaving the predecessor's worker; ordinary/manual admission has no parent.
from contextvars import ContextVar

handoff_parent = ContextVar("ai_invoke_handoff_parent", default=None)


def claim_abandon(run: dict) -> bool:
    """Race recovery against successor gate OPEN with no external I/O in the lock."""
    lock = run.setdefault("_terminal_lock", threading.RLock())
    with lock:
        # a gate that completed the chain already cleared its intent and released
        # its lease (review._settle_gate_pass); there is nothing left to abandon or park.
        if run.get("_handoff_succeeded") or run.get("_chain_completed"):
            return False
        run["_terminal_abandoned"] = True
        return True


def open_successor_gate(gate) -> bool:
    """A recovered predecessor cannot launch a late successor after its lease release."""
    parent = handoff_parent.get()
    if parent is None:
        return gate.open_direct()
    lock = parent.setdefault("_terminal_lock", threading.RLock())
    with lock:
        cancel = parent.get("cancel_event")
        if parent.get("_terminal_abandoned") or (cancel is not None and cancel.is_set()):
            return False
        opened = gate.open_direct()
        if opened:
            parent["_handoff_succeeded"] = True
        return opened


def require_success(result, step: str) -> None:
    if result is False:
        raise RuntimeError(step + " failed")
