"""Recovery of an interrupted attempt: the landed-merge settlement, the remote queries and the finish of a
completed review.

Split out of ``target.py``. ``target`` re-exports these names lazily (module ``__getattr__``), so importing them
from ``flowgate.delivery.gate.merge.finalize.target`` keeps working without an import cycle.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from flowgate.infra.db.connection import now_iso
from flowgate.delivery.gate.repository.git_integration import (
    is_branch_merge_session as _is_branch_merge_session,
)
from flowgate.infra.git.credentials import GitServiceError

from flowgate.delivery.gate.merge.finalize.target import (
    ATTEMPT_COMPLETED, ATTEMPT_INTERRUPTED, MERGE_INPUTS_KEY, MergeTargetContext, OWN_MISMATCH, OWN_OWNED,
    RECOVERY_MERGE_COMMIT_KEY, _LANDED_COMPLETED, _LANDED_NONE, _LANDED_UNKNOWN, resolve_session_target,
    target_record,
)
from flowgate.delivery.gate.merge.finalize.target_workspace import release_workspace, workspace_ownership
from flowgate.delivery.gate.merge.finalize.target_attempt import (
    _remember_default_target, _return_merging_to_waiting, _update_context, close_attempt,
    finish_manual_attempt, is_manual_session,
)

# The logger of ``target.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.finalize.target")


def recover_interrupted_attempt(session: dict, reason: str) -> Optional[str]:
    """Settle an open attempt that never reached a conflict and whose runner is gone.

    Returns ``"interrupted"`` (closed, group back to ``waiting``), ``"completed"``
    (the merge had already landed — reconciled to what really happened) or ``None``
    (left intact: not this attempt's workspace, or the outcome cannot be proven).

    * Ownership is checked FIRST; a workspace owned by someone else keeps its git
      state, and the row stays open (§9.1/§9.3).
    * A half-started merge (MERGE_HEAD) is undone with ``merge --abort`` only.
    * A merge commit that already landed is never called interrupted: without a
      push it IS the result; with a push the remote decides — our commit there →
      completed, still the pre-push position → the local merge commit is undone
      (``reset --keep`` to the recorded pre-merge head: the E6 rollback, refusing
      rather than discarding local changes) and the attempt is interrupted;
      unreachable or a third position → left open for the next pass.
    """
    ctx = resolve_session_target(session)
    assert ctx.merge_id is not None
    ownership = workspace_ownership(ctx)
    if ownership == OWN_MISMATCH:
        _log.warning(
            "interrupted attempt %s: target workspace is not its own — left intact", ctx.merge_id,
        )
        return None
    from flowgate.delivery.gate.merge import review as _gs
    rec = target_record(session) or {}
    if rec.get(RECOVERY_MERGE_COMMIT_KEY):
        # : an unpushed-merge recovery row has no merge inputs; it is
        # judged by the merge commit it names.
        return _recover_recovery_attempt(session, ctx, rec, reason)
    root = ctx.root
    if ownership == OWN_OWNED and root is not None and root.exists():
        if _gs._merge_in_progress(root):
            # task 3(b): audited on the attempt's session.
            proc = _gs._abort_merge(
                root, merge_id=ctx.merge_id, reason="interrupted_recovery_abort",
            )
            if proc.returncode != 0:
                _log.warning(
                    "interrupted attempt %s merge --abort failed — left intact: %s",
                    ctx.merge_id, proc.reason,
                )
                if ctx.merge_id is not None:
                    _gs._record_abort_failure(ctx.merge_id, "interrupted_recovery", proc)
                return None
        else:
            landed = _settle_landed_merge(session, ctx)
            if landed == _LANDED_COMPLETED:
                return ATTEMPT_COMPLETED
            if landed == _LANDED_UNKNOWN:
                return None
    # OWN_STALE: this attempt never took the workspace (the marker is a closed
    # attempt's reclaimable leftover) — close the row, leave the tree to the next
    # attempt's reclaim. release_workspace() refuses it by marker anyway.
    close_attempt(ctx.merge_id, ATTEMPT_INTERRUPTED, error={"code": reason})
    _return_merging_to_waiting(session.get("group_id"))
    if ctx.managed_workspace:
        release_workspace(ctx)
    return ATTEMPT_INTERRUPTED


def _recover_recovery_attempt(
    session: dict, ctx: MergeTargetContext, rec: dict, reason: str,
) -> Optional[str]:
    """Restart table of the earlier implementation: local target lost M -> interrupted; no push ->
    completed; push and origin has M (a crash right after the push) -> completed without
    pushing again; push and origin lacks M -> interrupted (M is never rewound); origin
    unreadable -> left open."""
    from flowgate.delivery.gate.merge import review as _gs
    merge_commit = rec[RECOVERY_MERGE_COMMIT_KEY]
    root = ctx.root
    if root is None or not root.exists():
        return None
    contained = _gs._is_ancestor(root, merge_commit, f"refs/heads/{ctx.target_branch}")
    if contained is None:
        return None
    if contained:
        published: Optional[bool] = False
        if rec.get("push"):
            published = _remote_contains(ctx, merge_commit)
            if published is None:
                return None
        if not rec.get("push") or published:
            finish_manual_attempt(
                ctx, merge_commit=_gs._rev_parse(root, merge_commit, short=True) or merge_commit[:7],
                merge_commit_sha=merge_commit, pushed=bool(rec.get("push")), recovered=True,
            )
            return ATTEMPT_COMPLETED
    close_attempt(ctx.merge_id, ATTEMPT_INTERRUPTED, error={"code": reason})
    _return_merging_to_waiting(session.get("group_id"))
    return ATTEMPT_INTERRUPTED


def _remote_contains(ctx: MergeTargetContext, sha: str) -> Optional[bool]:
    """Whether origin's target branch contains ``sha`` (see origin_branch_contains)."""
    return origin_branch_contains(ctx.project_id, ctx.root, ctx.target_branch, sha)


def fetch_origin_pruned(project_id: str, repo: Path) -> bool:
    """origin synced with the config, then ``fetch --prune origin``.
    Pruning drops the tracking ref of a branch deleted on origin, so a later read of
    ``refs/remotes/origin/<b>`` never reports a deleted branch as still holding its old
    tip (``fetch.prune=false`` repositories included). False = sync or fetch failed."""
    from flowgate.delivery.gate.merge import review as _gs
    cfg = _gs.db_git.get_config(project_id) or {}
    try:
        _gs.ensure_origin_matches_config(repo, (cfg.get("repo_url") or "").strip())
    except GitServiceError:
        return False
    proc = _gs._run_git(
        ["fetch", "--prune", "origin"], cwd=repo, timeout=_gs.GIT_NET_TIMEOUT_SEC,
        username=cfg.get("username"), secret=_gs._load_secret_for(cfg) or "",
    )
    return proc.returncode == 0


def origin_branch_contains(project_id: str, repo: Path, branch: str, sha: str) -> Optional[bool]:
    """Whether origin's ``branch`` contains ``sha``: a pruned fetch, then ancestry against
    the refreshed tracking ref. A branch absent on origin = False. None = cannot be told."""
    from flowgate.delivery.gate.merge import review as _gs
    if not fetch_origin_pruned(project_id, repo):
        return None
    remote = f"refs/remotes/origin/{branch}"
    if not _gs._ref_exists(repo, remote):
        return False
    return _gs._is_ancestor(repo, sha, remote)


def _flag_manual_reconciliation(merge_id: int, reason: str, observed: Optional[str]) -> None:
    _update_context(merge_id, attempt_reconcile={
        "status": "manual_reconciliation_needed", "reason": reason,
        "observed": observed, "at": now_iso(),
    })


def _query_target_remote(ctx: MergeTargetContext) -> tuple[bool, Optional[str]]:
    """``(reachable, sha)`` of ``refs/heads/<target>`` on origin; sha None = absent.

    this backs crash/startup recovery of an
    interrupted finalize attempt — if ``repo_url`` was repointed at a different
    remote after the merge/push that this call is trying to settle, reading a
    stale ``origin`` could close the attempt as pushed, undo a landed merge
    commit, or route it to manual reconciliation on the WRONG remote's data. Sync
    origin to the current config first; a sync failure is treated the same as an
    unreachable remote (``ls-remote`` never runs against a possibly-stale origin).
    """
    from flowgate.delivery.gate.merge import review as _gs
    cfg = _gs.db_git.get_config(ctx.project_id) or {}
    try:
        _gs.ensure_origin_matches_config(ctx.root, (cfg.get("repo_url") or "").strip())
    except GitServiceError:
        return False, None
    proc = _gs._run_git(
        ["ls-remote", "origin", f"refs/heads/{ctx.target_branch}"],
        cwd=ctx.root, timeout=_gs.GIT_NET_TIMEOUT_SEC,
        username=cfg.get("username"), secret=_gs._load_secret_for(cfg) or "",
    )
    if proc.returncode != 0:
        return False, None
    lines = (proc.stdout or "").strip().splitlines()
    sha = lines[0].split("\t", 1)[0].strip() if lines else ""
    return True, sha or None


def _settle_landed_merge(session: dict, ctx: MergeTargetContext) -> str:
    """Did this attempt's merge commit land before the process died? (see caller)"""
    from flowgate.delivery.gate.merge import review as _gs
    inputs = _gs.db_git.session_context(session).get(MERGE_INPUTS_KEY)
    if not isinstance(inputs, dict) or not inputs.get("pre_head") or not inputs.get("source_head"):
        return _LANDED_NONE                     # the merge itself never started
    root = ctx.root
    assert root is not None and ctx.merge_id is not None
    head = _gs._rev_parse(root, "HEAD")
    if not head or head == inputs["pre_head"]:
        return _LANDED_NONE                     # never committed, or already rolled back
    if (
        _gs._rev_parse(root, "HEAD^1") != inputs["pre_head"]
        or _gs._rev_parse(root, "HEAD^2") != inputs["source_head"]
    ):
        # HEAD moved to something that is not this attempt's merge commit.
        _flag_manual_reconciliation(ctx.merge_id, "target_head_moved", head)
        return _LANDED_UNKNOWN
    merge_commit = _gs._rev_parse(root, "HEAD", short=True)
    rec = target_record(session) or {}
    if not rec.get("push"):
        _finish_landed_merge(session, ctx, merge_commit, pushed=False)
        return _LANDED_COMPLETED
    reachable, observed = _query_target_remote(ctx)
    if not reachable:
        return _LANDED_UNKNOWN
    if observed == head:
        _finish_landed_merge(session, ctx, merge_commit, pushed=True)
        return _LANDED_COMPLETED
    if observed == inputs.get("expected_remote_head"):
        proc = _gs._run_git(["reset", "--keep", inputs["pre_head"]], cwd=root)
        if proc.returncode != 0:
            _log.warning(
                "interrupted attempt %s: unpushed merge commit could not be undone — left intact",
                ctx.merge_id,
            )
            return _LANDED_UNKNOWN
        return _LANDED_NONE
    _flag_manual_reconciliation(ctx.merge_id, "push_remote_third", observed)
    return _LANDED_UNKNOWN


def _finish_landed_merge(
    session: dict, ctx: MergeTargetContext, merge_commit: Optional[str], *, pushed: bool,
) -> None:
    """The clean-path end state for a merge that landed before the crash: ledger
    first, then the attempt (the same order finalize now uses), then slot cleanup."""
    from flowgate.delivery.gate.merge import review as _gs
    assert ctx.merge_id is not None
    if _is_branch_merge_session(session):
        # no group ledger, no slot — the attempt row IS the whole record.
        from flowgate.delivery.gate.merge.branches import merge as branch_merge
        branch_merge.finish_landed_merge(session, ctx, merge_commit, pushed=pushed)
        return
    group_id = session["group_id"]
    if is_manual_session(session):
        # : a recovered manual merge keeps the Group as well.
        finish_manual_attempt(
            ctx, merge_commit=merge_commit,
            merge_commit_sha=_gs._rev_parse(ctx.root, merge_commit) if ctx.root and merge_commit else None,
            pushed=pushed, recovered=True,
        )
        return
    _gs._set_status(group_id, "merged", merge_id=ctx.merge_id, merge_commit=merge_commit)
    close_attempt(ctx.merge_id, ATTEMPT_COMPLETED, result={
        "merge_commit": merge_commit, "pushed": pushed, "recovered": True,
    })
    release_workspace(ctx)
    _remember_default_target(ctx)
    try:
        _gs._cleanup_group_slot(ctx.project_id, group_id)
    except Exception:
        _log.warning("slot cleanup after recovered merge %s failed", ctx.merge_id, exc_info=True)
    _gs._emit("git_finalize_done", ctx.project_id, group_id, {
        "project": ctx.project_id, "group_id": group_id, "status": "merged",
        "merge_commit": merge_commit, "pushed": pushed,
        "target_branch": ctx.target_branch, "recovered": True,
    })


def finish_completed_review(session: dict) -> bool:
    """A reviewed attempt whose review reached ``completed`` but whose row is still
    open (the process died inside the finish): finish it the same way, idempotently."""
    from flowgate.delivery.gate.merge import review as _gs
    context = _gs.db_git.session_context(session)
    if context.get("review_state") != _gs.REVIEW_STATE_COMPLETED:
        return False
    if _is_branch_merge_session(session):
        from flowgate.delivery.gate.merge.branches import merge as branch_merge
        branch_merge.finish_completed_review(session)
        return True
    rec = target_record(session)
    if rec is not None:
        pushed = bool(rec.get("push"))
    else:
        pushed = (session.get("finalize_action") or context.get("finalize_action")) == "merge"
    group_id = session["group_id"]
    _gs._finish_reviewed_attempt(
        group_id, int(session["merge_id"]), _gs._project_of_group(group_id),
        (context.get("merge_commit") or "")[:7] or None, pushed,
    )
    return True
