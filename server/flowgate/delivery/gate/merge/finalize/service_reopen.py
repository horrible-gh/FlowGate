"""Re-arming a group's Git slot after a reopen (Time Machine rewind past finalize).

Split out of ``service.py``. ``service`` re-exports these names lazily (module ``__getattr__``),
so importing them from ``flowgate.delivery.gate.merge.finalize.service`` keeps working without
an import cycle.
"""
from __future__ import annotations

import logging
from typing import Optional

from flowgate.infra.git.credentials import GitServiceError
from flowgate.infra.git.worktree.service import worktree_branch_name

# The logger of ``service.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.finalize.service")


def reopen_group_git(
    project_id: str, group_id: str, terminal_commit_sha: Optional[str] = None,
    terminal_session: Optional[dict] = None,
) -> None:
    """Re-arm a group's git slot after a time-machine rewind past finalize (the regression,
    extended by the review R1/R2, the earlier change).

    The reverse-time-machine rewinds only the document/workflow layer; the git
    ledger keeps whatever the prior finalize left it in. Restore the invariant
    this module now states explicitly:

        Git status in (awaiting_choice, waiting) ⇒ workflow root == wf_done

    A rewind that takes root back to wf_in_progress must therefore also take the
    git ledger back to a non-pending state, or the header/finalize gate keeps
    treating an unapproved group as "ready to merge".

        merged / pushed
            → terminal: the group's worktree was already torn down and
              unregistered by slot cleanup (0182), so the next finalize on the
              re-worked group is impossible (precheck_approve_git_action 422
              "not a git-active group", or finalize 409 "already finalized" once
              a write-gate self-heal re-registers the worktree but leaves status
              terminal — register_worktree never touches status). Drop the status
              back to 'none' and re-provision the worktree from base HEAD.

        awaiting_choice / waiting
            → inert bookkeeping: finalize was reachable (root had reached
              wf_done) but no real git operation ever ran — no worktree/session
              to lose. Drop the status straight back to 'none'; the existing
              worktree is untouched and stays usable.

        conflict / merging
            → a real git operation/session (an open merge, a base checkout
              mid-conflict) may be live for this group. Silently resetting it out
              from under a rewind would either orphan the session or corrupt the
              shared base checkout, so these are NEVER touched here — the reopen
              itself is refused with 409 before this function runs
              (``raise_if_git_session_blocks_reopen``), leaving both the
              workflow layer and the git session exactly as they were.

    Never raises: the caller's document rewind has already committed and must
    stand regardless.
    """
    from flowgate.delivery.gate.merge import review as _gs
    try:
        cfg = _gs.db_git.get_config(project_id)
        if cfg is None or not cfg.get("enabled"):
            return
        state = _gs.db_git.get_state(group_id)
        if state is None:
            return
        status = (state.get("status") or "none")
        if status in ("merged", "pushed"):
            if not terminal_commit_sha:
                raise GitServiceError(409, "terminal_commit_absent", "terminal reopen requires C1")
            # When called from reopen_to_target, the terminal session holds the Group's
            # G and this code runs inside the workflow DB transaction, where no lock can
            # be taken (0669 unit 7d). Check C1 against the refs here, so a reopen that
            # cannot bring C1 back still aborts as a whole; the provision itself is a
            # worktree_provision job that finish_terminal_reopen runs after the commit.
            if terminal_session is not None:
                project_name = _gs._project_name(project_id)
                if not project_name:
                    raise GitServiceError(409, "terminal_reprovision_failed", "project name missing")
                branch = (str(state.get("branch") or "").strip()
                          or worktree_branch_name(project_id, _gs._module_of(group_id), group_id))
                refused = _terminal_preflight(cfg, project_id, project_name, group_id, branch,
                                              terminal_commit_sha)
                if refused:
                    raise GitServiceError(
                        409, "terminal_reprovision_failed",
                        "cannot preserve the terminal commit while reopening the worktree",
                        details={"reason_code": refused},
                    )
                terminal_session["reprovision"] = {"start_point": terminal_commit_sha}
                _gs._set_status(group_id, "none")
                return
            else:
                provisioned = _gs.ensure_worktree(
                    project_id, _gs._module_of(group_id), group_id,
                    trigger="timemachine_reopen", start_point=terminal_commit_sha,
                )
            if provisioned == "failed":
                raise GitServiceError(
                    409, "terminal_reprovision_failed",
                    "cannot preserve the terminal commit while reopening the worktree",
                )
            _gs._set_status(group_id, "none")
            return
        if status in ("awaiting_choice", "waiting"):
            _gs._set_status(group_id, "none")
            return
        # status in ("none", "conflict", "merging"): nothing to do. conflict/merging are
        # deliberately left alone — see the docstring above.
    except GitServiceError:
        raise
    except Exception:
        _log.warning("git reopen re-arm failed for %s", group_id, exc_info=True)


def _terminal_preflight(
    cfg: dict, project_id: str, project_name: str, group_id: str, branch: str, c1: str,
) -> Optional[str]:
    """C1 checked before the reopen transaction commits (0669 unit 7d): the rules the
    provision job applies after its fetch, read now. None = the slot can come back with
    C1; else the refusal code. A slot still on disk must already contain C1."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.git.worktree import provision as worktree_provision
    from flowgate.infra.git.refs import _commits_present
    project_base_branch = (cfg.get("base_branch") or "main").strip() or "main"
    base_root = _gs.src_root(project_name, project_base_branch)
    wt_path = _gs.src_root(project_name, branch)
    state = _gs.db_git.get_state(group_id) or {}
    if state.get("worktree_registered") and wt_path.is_dir() and _gs._worktree_link_ok(wt_path):
        return None if _commits_present(wt_path, [c1]) else "terminal_commit_absent"
    work_base_ref = (_gs.resolve_group_work_base_ref(project_id, group_id, config=cfg)
                     or project_base_branch)
    try:
        return worktree_provision.check_start_point(base_root, branch, work_base_ref, c1)
    except worktree_provision._Stop as stop:
        return stop.result.code or "ref_check_failed"


def finish_terminal_reopen(session: Optional[dict]) -> Optional[dict]:
    """After the reopen transaction committed: register the C1 provision job while the
    session's G still keeps source writes out, close the session, then run the job once
    in this request (0669 unit 7d). Never raises: the rewind has committed.

    Returns ``{"status": "ok"|"queued"|"failed", "job_id", "code"}`` or None when the
    re-arm had nothing to provision. A queued job is finished by the Runner; a failed one
    is not retried with a plain fork — the next provision inherits C1."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.git.worktree import provision as worktree_provision
    plan = (session or {}).get("reprovision")
    if not plan:
        _gs.close_cancel_session(session)
        return None
    project_id, group_id = session["project_id"], session["group_id"]
    start_point = plan["start_point"]
    job = None
    try:
        cfg = _gs.db_git.get_config(project_id) or {}
        project_name = _gs._project_name(project_id)
        branch = (str((_gs.db_git.get_state(group_id) or {}).get("branch") or "").strip()
                  or worktree_branch_name(project_id, _gs._module_of(group_id), group_id))
        if project_name and _base_checkout_ready(cfg, project_name):
            job = worktree_provision.create(cfg, project_id, project_name, group_id, branch,
                                            "timemachine_reopen", start_point)
    except Exception:
        _log.warning("terminal reopen provision job not registered for %s", group_id,
                     exc_info=True)
    finally:
        _gs.close_cancel_session(session)
    try:
        if job is None:
            # No base checkout or no job row: the old mutex path, start_point included.
            outcome = _gs.ensure_worktree(
                project_id, _gs._module_of(group_id), group_id,
                trigger="timemachine_reopen", start_point=start_point,
            )
            return {"status": "ok" if outcome == "ok" else "failed", "job_id": None,
                    "code": None if outcome == "ok" else "terminal_reprovision_failed"}
        worktree_provision.attempt(job)
        from flowgate.delivery.gate.jobs import store as job_store
        job = job_store.get_job(job["job_id"]) or job
    except Exception:
        _log.warning("terminal reopen provision failed for %s", group_id, exc_info=True)
        return {"status": "failed", "job_id": (job or {}).get("job_id"),
                "code": "terminal_reprovision_failed"}
    status = job.get("status")
    if status == "succeeded":
        return {"status": "ok", "job_id": job["job_id"], "code": None}
    if status in ("pending", "blocked", "running"):
        return {"status": "queued", "job_id": job["job_id"], "code": job.get("last_error_code")}
    return {"status": "failed", "job_id": job["job_id"],
            "code": job.get("last_error_code") or "terminal_reprovision_failed"}


def _base_checkout_ready(cfg: dict, project_name: str) -> bool:
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.git.base.slot import _judge_base_slot
    project_base_branch = (cfg.get("base_branch") or "main").strip() or "main"
    base_root = _gs.src_root(project_name, project_base_branch)
    return _judge_base_slot(base_root, project_base_branch) == "checkout"


def raise_if_git_session_blocks_reopen(project_id: str, group_id: str) -> Optional[dict]:
    """Refuse a workflow reopen (Time Machine rewind) outright while the group's git
    ledger holds an active session.

    ``conflict``/``merging`` mean a real git operation is in flight for this group — an
    open merge session or a base checkout mid-conflict. ``reopen_group_git`` never touches
    those statuses (nothing to silently reset without risking an orphaned session or a
    corrupted shared base checkout), so the reopen request itself must be rejected before
    the rewind transaction runs, preserving both the workflow state and the git session
    untouched. ``awaiting_choice``/``waiting`` are fine to let through — they hold no live
    session and ``reopen_group_git`` resets them to ``none`` after the rewind commits.
    """
    from flowgate.delivery.gate.merge import review as _gs
    cfg = _gs.db_git.get_config(project_id)
    if cfg is None or not cfg.get("enabled"):
        return
    state = _gs.db_git.get_state(group_id)
    if state is None:
        return
    status = (state.get("status") or "none")
    if status in ("merged", "pushed"):
        # A terminal reopen will re-provision this slot after the workflow transaction.
        # Check an extant worktree before that transaction, so a dirty terminal group
        # cannot reopen documents or have its user edits overwritten.
        terminal = _gs.open_terminal_reopen_session(group_id)
        if not terminal.get("ok"):
            reason = terminal.get("blocked_reason") or "git_busy"
            if reason == "dirty_worktree":
                raise GitServiceError(
                    409, "dirty_worktree",
                    "cannot reopen while the terminal worktree has uncommitted changes",
                )
            raise GitServiceError(
                409, reason,
                f"Terminal reopen is currently blocked for project '{project_id}' (try again shortly)",
            )
        return terminal["session"]
    if status == "conflict":
        raise GitServiceError(
            409, "invalid_state",
            "cannot reopen while a merge conflict is unresolved for this group; "
            "resolve or abort it first",
        )
    if status == "merging":
        raise GitServiceError(
            409, "git_busy",
            f"Another git operation is in progress for project '{project_id}' (try again shortly)",
        )
