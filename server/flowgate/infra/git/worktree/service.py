"""Group worktree creation, synchronization, and disposal lifecycle.

Extracted from git_service.py (Appendix A).
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Callable, Optional

from flowgate.delivery.report.repository import tr_commit_ledger as db_tr_ledger

from flowgate.infra.git.base.slot import _record_attempt
from flowgate.infra.git.command import GIT_LOCAL_TIMEOUT_SEC, git_stop_check

from flowgate.infra.git.credentials import GitServiceError, _scrub
from flowgate.infra.git.refs import _commits_present
from flowgate.infra.git.worktree.branch_names import (  # noqa: F401 -- re-exported from here
    BRANCH_MAX_LEN,
    FG_FLOW_PREFIX,
    FG_LINE_PREFIX,
    _line_stem,
    _module_segment,
    legacy_worktree_branch_name,
    line_branch_name,
    line_branch_no,
    line_branch_pattern,
    sanitize_branch,
    worktree_branch_name,
)
from flowgate.infra.git.worktree.disposal import (  # noqa: F401 -- re-exported from here
    DISPOSED_GROUP_ABORT_TRIGGER,
    GIT_WORKTREE_RM_TIMEOUT_SEC,
    _OTHER_FLOW,
    _abort_disposed_merge_session,
    _cleanup_flow_work,
    _cleanup_group_slot,
    _cleanup_line_slots,
    _flow_work_shared,
    _force_rmtree,
    _is_group_disposed,
    _on_disk,
    flow_work_collision,
    flow_work_target,
)
from flowgate.infra.git.worktree.provision_events import (  # noqa: F401 -- re-exported from here
    TRANSIENT_WORKTREE_FAILURES,
    _emit_worktree_failed,
    _emit_worktree_ready,
    _fail_worktree,
    _failure,
    _note_worktree_failure,
    _record_floor_safe,
    _record_reopen_floor,
    _worktree_start_point,
    take_worktree_failure_reason,
)

_log = logging.getLogger(__name__)


def ensure_worktree(
    project_id: str, module: str, group_id: str, trigger: str = "remote_access",
    start_point: Optional[str] = None, should_stop: Optional[Callable[[], bool]] = None,
) -> str:
    """Create/guarantee the group's branch + worktree. Idempotent; never raises.

    Returns 'skipped' | 'ok' | 'failed'. A failure only emits git_worktree_failed —
    the workflow itself proceeds on the fallback source path.

    ``should_stop`` (the caller's stop check) is asked once the shared base checkout is ready and right
    before this request would start or join the Group's provision job; True returns 'cancelled' with nothing
    recorded as a failure. The base checkout and a job already running (other requests may wait on it) go on.
    """
    from flowgate.delivery.gate.merge import review as _gs
    _note_worktree_failure(None)
    try:
        cfg = _gs.db_git.get_config(project_id)
        if cfg is None or not cfg.get("enabled"):
            return "skipped"  # non-integrated project: strictly no-op
        project_name = _gs._project_name(project_id)
        if not project_name:
            _record_attempt(project_id, "failed", "project_name missing", trigger, "none")
            _gs._fail_worktree(project_id, group_id, None, "project_name missing")
            return "failed"
        try:
            # A group with a ledger branch keeps it (a group made before ``fg/`` keeps its old name).
            recorded = str((_gs.db_git.get_state(group_id) or {}).get("branch") or "").strip()
            module = module or _gs._module_of(group_id)
            branch = recorded or worktree_branch_name(project_id, module, group_id)
        except GitServiceError as exc:
            _gs._fail_worktree(project_id, group_id, None, exc.code)
            return "failed"
        legacy = ""
        if not recorded:
            try:
                legacy = legacy_worktree_branch_name(project_id, module, group_id)
            except GitServiceError:
                legacy = ""
        if not _gs.git_available():
            _record_attempt(project_id, "failed", "git_unavailable", trigger, "none")
            _gs._fail_worktree(project_id, group_id, branch, "git_unavailable")
            return "failed"

        try:
            claim = _gs.get_branch_merge_group_claim(group_id)
        except Exception:
            _record_attempt(project_id, "failed", "branch_merge_claim_query_failed", trigger, "none")
            _gs._fail_worktree(project_id, group_id, branch, "branch_merge_claim_query_failed")
            return "failed"
        if claim is not None:
            # Normal ownership protection, not a broken worktree.  Keep the public
            # ensure_worktree return contract for callers, but do not poison the
            # durable provision-failure ledger or emit git_worktree_failed.
            _record_attempt(project_id, "blocked", "branch_merge_claim_active", trigger, "none")
            _note_worktree_failure("branch_merge_claim_active")
            return "failed"

        # The worktree_provision job (G/R/M) runs once in this request; a terminal
        # reopen supplies its start_point. If the base checkout is not established
        # yet, provision it first (below).
        routed = _provision_by_job(cfg, project_id, project_name, group_id, branch, trigger,
                                   start_point, legacy, should_stop)
        if routed is not None:
            return routed

        # No base checkout yet. Provision it first (B/R, ``provision_base``),
        # then take the same job path; the old mutex path is no longer reached from here.
        provision = _gs.provision_base(project_id, trigger)
        if provision["status"] == "failed":
            _gs._fail_worktree(project_id, group_id, branch, provision["reason"] or "git_error")
            return "failed"
        # B/R are released here; a stopped request ends before the job (fetch, worktree add, reset).
        if _stop_asked(should_stop):
            return "cancelled"
        routed = _provision_by_job(cfg, project_id, project_name, group_id, branch, trigger,
                                   start_point, legacy, should_stop)
        if routed is not None:
            return routed
        _gs._fail_worktree(project_id, group_id, branch, "base_checkout_missing")
        return "failed"
    except Exception as exc:  # noqa: BLE001 — the hook must never break its caller
        _log.warning("ensure_worktree failed for %s", group_id, exc_info=True)
        try:
            _gs._fail_worktree(project_id, group_id, None, _scrub(str(exc)))
        except Exception:
            pass
        return "failed"


def _stop_asked(should_stop: Optional[Callable[[], bool]]) -> bool:
    """The caller's stop check; none, or one that raises, reads as not stopped."""
    try:
        return bool(should_stop is not None and should_stop())
    except Exception:  # noqa: BLE001 — a broken stop check never fails the preparation
        return False


def _pre_fg_branch(base_root: Path, branch: str, legacy: str) -> str:
    """``legacy`` when the base checkout has it (local or origin) and not ``branch``, else ``branch``: a group
    without a ledger name that still has its pre-``fg/`` branch keeps it. Raises ``ref_check_failed``."""
    from flowgate.delivery.gate.merge import review as _gs
    if not legacy or legacy == branch:
        return branch
    refs = [f"refs/{kind}/{name}" for name in (branch, legacy) for kind in ("heads", "remotes/origin")]
    proc = _gs._run_git(["for-each-ref", "--format=%(refname)", *refs], cwd=base_root)
    if proc.returncode != 0:
        raise GitServiceError(503, "ref_check_failed", "cannot read the group branch refs")
    names = {line.strip() for line in (proc.stdout or "").splitlines()}
    has = lambda name: f"refs/heads/{name}" in names or f"refs/remotes/origin/{name}" in names  # noqa: E731
    return legacy if has(legacy) and not has(branch) else branch


def _provision_by_job(
    cfg: dict, project_id: str, project_name: str, group_id: str, branch: str, trigger: str,
    start_point: Optional[str] = None, legacy: str = "",
    should_stop: Optional[Callable[[], bool]] = None,
) -> Optional[str]:
    """None = not the job path (base checkout missing): the caller goes the old way. ``legacy``: the pre-``fg/``
    name of a group without a ledger name (its existing branch is kept). ``should_stop`` True right before the job
    is started or joined: 'cancelled'."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.git.base.slot import _judge_base_slot
    from flowgate.infra.git.worktree import provision as worktree_provision
    project_base_branch = (cfg.get("base_branch") or "main").strip() or "main"
    base_root = _gs.src_root(project_name, project_base_branch)
    if _judge_base_slot(base_root, project_base_branch) != "checkout":
        return None
    try:
        branch = _pre_fg_branch(base_root, branch, legacy)
    except GitServiceError as exc:
        _gs._fail_worktree(project_id, group_id, branch, exc.code)
        return "failed"
    # Idempotence, lock-free (read only): ledger registered and the slot intact. A
    # start_point must be checked against the slot under G, so it always goes to the job.
    state = _gs.db_git.get_state(group_id)
    wt_path = _gs.src_root(project_name, branch)
    if (
        not start_point
        and state is not None
        and state.get("worktree_registered")
        and state.get("branch") == branch
        and wt_path.is_dir()
        and _gs._worktree_link_ok(wt_path)
    ):
        work_base_ref = (
            _gs.resolve_group_work_base_ref(project_id, group_id, config=cfg)
            or project_base_branch
        )
        _gs.db_git.clear_provision_failure(group_id)
        _gs._emit_worktree_ready(
            project_id, group_id, branch, work_base_ref, wt_path,
            created=False, base_root=base_root,
        )
        return "ok"
    if _stop_asked(should_stop):
        return "cancelled"
    return worktree_provision.provision(cfg, project_id, project_name, group_id, branch, trigger,
                                        start_point, legacy if legacy != branch else "")


def _ensure_worktree_locked(
    cfg: dict, project_id: str, project_name: str, group_id: str, branch: str,
    trigger: str = "remote_access", start_point: Optional[str] = None,
) -> str:
    from flowgate.delivery.gate.merge import review as _gs
    try:
        claim = _gs.get_branch_merge_group_claim(group_id)
    except Exception:
        _gs._fail_worktree(project_id, group_id, branch, "branch_merge_claim_query_failed")
        return "failed"
    if claim is not None:
        # The slot is healthy but owned by a branch merge.  Fail closed without
        # rewriting group_git_state.provision_error or emitting a failure SSE.
        return "failed"

    project_base_branch = (cfg.get("base_branch") or "main").strip() or "main"
    base_root = _gs.src_root(project_name, project_base_branch)
    work_base_ref = (
        _gs.resolve_group_work_base_ref(project_id, group_id, config=cfg)
        or project_base_branch
    )
    wt_path = _gs.src_root(project_name, branch)
    username = cfg.get("username")
    secret = _gs._load_secret_for(cfg) or ""

    # Base checkout: clone (empty slot) or lossless adopt (occupied slot) —
    # replaces the old clone-only path that failed with base_path_occupied.
    provision = _gs._provision_base_locked(cfg, project_id, project_name, trigger)
    if provision["status"] == "failed":
        _gs._fail_worktree(project_id, group_id, branch, provision["reason"] or "git_error")
        return "failed"

    # Idempotence: ledger says the worktree exists and the directory is present.
    state = _gs.db_git.get_state(group_id)
    if (
        state is not None
        and state.get("worktree_registered")
        and state.get("branch") == branch
        and wt_path.is_dir()
        # `is_dir()` alone declared a half-deleted corpse "ready"
        # and returned ok — no re-provisioning, and a git_worktree_ready event for
        # a tree that no longer holds the source.
        and _gs._worktree_link_ok(wt_path)
    ):
        if start_point and not _commits_present(wt_path, [start_point]):
            _gs._fail_worktree(project_id, group_id, branch, "terminal_commit_absent")
            return "failed"
        if start_point:
            _record_reopen_floor(project_id, group_id, base_root, branch, work_base_ref, start_point)
        _gs.db_git.clear_provision_failure(group_id)   # a stale marker must not linger
        _gs._emit_worktree_ready(
            project_id, group_id, branch, work_base_ref, wt_path,
            created=False, base_root=base_root,
        )
        return "ok"

    if wt_path.exists():
        # Unregistered directory squatting on the slot: never delete automatically.
        _gs._fail_worktree(project_id, group_id, branch, "worktree_path_occupied")
        return "failed"

    try:
        # without this, a new group worktree
        # created straight after a repo_url change (no manual fetch in between)
        # fetches the OLD remote — the regression's "a new group worktree may be created
        # from an outdated base" scenario.
        _gs.ensure_origin_matches_config(base_root, (cfg.get("repo_url") or "").strip())
    except GitServiceError as exc:
        _gs._fail_worktree(project_id, group_id, branch, exc.code)
        return "failed"

    proc = _gs._run_git(
        ["fetch", "origin"],
        cwd=base_root, timeout=_gs.GIT_NET_TIMEOUT_SEC, username=username, secret=secret,
    )
    if proc.returncode != 0:
        _gs._fail_worktree(project_id, group_id, branch, proc.stderr.strip())
        return "failed"

    fork_ref = fork_sha = None
    # Terminal reopen supplies C1 explicitly.  Never silently fall back to base HEAD:
    # pushed-but-unmerged content normally is not in the configured base yet.
    if start_point:
        present = _gs._run_git(["cat-file", "-e", f"{start_point}^{{commit}}"], cwd=base_root)
        if present.returncode != 0:
            _gs._fail_worktree(project_id, group_id, branch, "terminal_commit_absent")
            return "failed"
        if _gs._ref_exists(base_root, f"refs/heads/{branch}"):
            contains = _gs._run_git(["merge-base", "--is-ancestor", start_point, branch], cwd=base_root)
            if contains.returncode != 0:
                _gs._fail_worktree(project_id, group_id, branch, "terminal_branch_mismatch")
                return "failed"
            proc = _gs._run_git(["worktree", "add", str(wt_path), branch], cwd=base_root)
        elif _gs._ref_exists(base_root, f"refs/remotes/origin/{branch}"):
            contains = _gs._run_git(
                ["merge-base", "--is-ancestor", start_point, f"origin/{branch}"], cwd=base_root,
            )
            if contains.returncode != 0:
                _gs._fail_worktree(project_id, group_id, branch, "terminal_branch_mismatch")
                return "failed"
            proc = _gs._run_git(
                ["worktree", "add", "--track", "-b", branch, str(wt_path), f"origin/{branch}"],
                cwd=base_root,
            )
        else:
            # condition 1 — re-provisioning from bare C1 would silently
            # drop any base commit made after C1 was merged (base B1 = B0+C1 may
            # already have moved on to B2). C1 is an ancestor of the current base
            # tip whenever the merge that terminalized it actually landed, so fork
            # from that tip instead — C1's content stays in history either way.
            # If the tip does NOT contain C1, this base/history relationship
            # cannot be trusted; fail closed rather than guess.
            base_tip = _worktree_start_point(base_root, work_base_ref)
            contains_c1 = _gs._run_git(
                ["merge-base", "--is-ancestor", start_point, base_tip], cwd=base_root,
            )
            if contains_c1.returncode != 0:
                _gs._fail_worktree(project_id, group_id, branch, "terminal_base_diverged")
                return "failed"
            proc = _gs._run_git(["worktree", "add", "-b", branch, str(wt_path), base_tip], cwd=base_root)
    elif _gs._ref_exists(base_root, f"refs/heads/{branch}"):
        proc = _gs._run_git(["worktree", "add", str(wt_path), branch], cwd=base_root)
    elif _gs._ref_exists(base_root, f"refs/remotes/origin/{branch}"):
        # Reconnect to the group's existing remote branch (restart survival).
        proc = _gs._run_git(
            ["worktree", "add", "--track", "-b", branch, str(wt_path), f"origin/{branch}"],
            cwd=base_root,
        )
    else:
        # resolve the start point to ONE commit and fork
        # from that exact SHA, so the recorded floor is the real fork even if the
        # work-base ref moves between the two git calls.
        fork_ref = _worktree_start_point(base_root, work_base_ref)
        fork_sha = _gs._rev_parse(base_root, f"{fork_ref}^{{commit}}")
        if not fork_sha:
            _gs._fail_worktree(project_id, group_id, branch, "work_base_unresolvable")
            return "failed"
        proc = _gs._run_git(
            ["worktree", "add", "-b", branch, str(wt_path), fork_sha],
            cwd=base_root,
        )
    if proc.returncode != 0:
        _gs._fail_worktree(project_id, group_id, branch, proc.stderr.strip())
        return "failed"

    _gs.db_git.register_worktree(group_id, project_id, branch)
    if start_point:
        _record_reopen_floor(project_id, group_id, base_root, branch, work_base_ref, start_point)
    elif fork_sha:
        _record_floor_safe(
            project_id, group_id, base_root,
            start_ref=fork_sha, work_base_ref=work_base_ref, kind="fork",
            source_ref=fork_ref,
        )
    _gs.db_git.clear_provision_failure(group_id)   # success clears the failure marker
    _gs._emit_worktree_ready(
        project_id, group_id, branch, work_base_ref, wt_path,
        created=True, base_root=base_root,
    )
    return "ok"


def ensure_worktree_async(project_id: str, module: str, group_id: str) -> None:
    """H1 wrapper: run provisioning off the request thread (clone can be slow).

    The decide response must not wait on network git; H2 (worker-token grant
    creation) re-guarantees the worktree before any source access anyway.
    """
    from flowgate.delivery.gate.merge import review as _gs
    import threading

    threading.Thread(
        target=_gs.ensure_worktree,
        args=(project_id, module, group_id, "workflow_decide"),
        daemon=True,
    ).start()


# ── Initial group source sync (v5) ──────
# ensure_worktree above provisions a group's worktree once, at creation, and its
# idempotence check only asks "does the directory exist and match the ledger" -
# never "is it current". A group that starts with N/NR investigation reads
# whatever base the worktree forked from, and by the time real source work (TR)
# begins the base may already have moved on. This is the ONE forced reset+clean
# that closes that gap: performed exactly once per group, right before the
# group's FIRST raw source-capable AI invocation. The caller
# (ai_invoke_service._ensure_initial_source_sync) gates the call on
# tool_registry.kind_for_token() in {"read", "read_write"} -- NEVER on
# resolve_registry()'s source_mode-adjusted advertising value, which never gates
# permission (kind_for_step's own docstring: "Source mode gates advertising
# only, never permission").


def _has_legacy_source_history(group_id: str) -> bool:
    """Trustworthy evidence this group already did real source work before this
    marker existed (a false-positive SKIP is preferable to
    destroying prior work). A tr_commit_ledger row -- live OR canceled -- proves a
    TR actually committed source under this group at some point; canceled still
    counts because the commit genuinely happened (FlowGate never erases
    history -- a cancel only records a revert on top of it, the design).

    A lookup failure is itself ambiguous evidence and is read the same way
    (safety first, never destructively reset on an unclear signal).
    """
    try:
        return bool(db_tr_ledger.commit_rows_by_group(group_id))
    except Exception:
        _log.warning("legacy source history probe failed for %s", group_id, exc_info=True)
        return True


_SYNC_CANCELLED = {"performed": False, "reason": "cancelled", "sha": None}


def ensure_initial_group_source_sync(
    project_id: str, module: str, group_id: str, should_stop: Optional[Callable[[], bool]] = None,
) -> dict:
    """One-time, forced reset --hard + clean -fd of the group worktree to
    the current configured base-branch HEAD.

    module is accepted only for call-site symmetry with ensure_worktree()
    -- the branch this function acts on always comes from db_git.get_state().

    Never raises (same contract as ensure_worktree): every failure mode
    comes back as performed=False with a reason, and the caller decides
    which reasons are a safe no-op (git disabled, already synced, legacy
    history) versus which must block the run (a verification
    failure or a marker-write failure must never let the worker launch against
    an unconfirmed tree).

    Returns {"performed": bool, "reason": str, "sha": Optional[str]}.

    ``should_stop`` (the caller's stop check) is asked before the first git command and right after each
    one, before its result is read; True ends the sync with reason ``cancelled`` (also when that command failed):
    no further command, no marker, G released, so the next call syncs from the start. ``_run_git`` asks it too
    before it would re-run a command (``git_stop_check``), so a stopped call waits for one git process at most.
    """
    def stopped() -> bool:
        return _stop_asked(should_stop)

    with git_stop_check(stopped):
        return _initial_group_source_sync(project_id, group_id, stopped)


def _initial_group_source_sync(project_id: str, group_id: str, stopped: Callable[[], bool]) -> dict:
    from flowgate.delivery.gate.merge import review as _gs

    # A config lookup failure must not block a run (same contract as
    # _require_group_worktree's own get_config try/except above): an unreadable
    # config reads as "not integrated", never as license to hold the AI run hostage.
    try:
        cfg = _gs.db_git.get_config(project_id)
    except Exception:
        _log.warning("initial source sync: config lookup failed for %s", group_id, exc_info=True)
        return {"performed": False, "reason": "config_lookup_failed", "sha": None}
    if cfg is None or not cfg.get("enabled"):
        return {"performed": False, "reason": "git_disabled", "sha": None}

    try:
        # Precheck OUTSIDE the lock: the common case -- a group
        # long past its first sync -- never waits on the mutex at all.
        state = _gs.db_git.get_state(group_id)
        if state is not None and state.get("initial_source_sync_at"):
            return {"performed": False, "reason": "already_synced", "sha": None}

        project_name = _gs._project_name(project_id)
        if not project_name:
            return {"performed": False, "reason": "project_name_missing", "sha": None}

        # Take the Group's G instead of the project mutex — reset --hard and
        # clean -fd touch only this Group's worktree. A frozen Group is not reset.
        lock_ctx, held, _refused = _slot_lock(project_id, group_id, holder_kind="initial_sync")
        if held is None:
            return {"performed": False, "reason": "git_busy", "sha": None}
        try:
            # Marker recheck INSIDE the lock -- the second half of the race guard a
            # concurrent first-read pair needs to land exactly one destructive sync.
            state = _gs.db_git.get_state(group_id)
            if state is not None and state.get("initial_source_sync_at"):
                return {"performed": False, "reason": "already_synced", "sha": None}
            if state is None or not state.get("worktree_registered"):
                return {"performed": False, "reason": "worktree_missing", "sha": None}
            branch = (state.get("branch") or "").strip()
            if not branch:
                return {"performed": False, "reason": "worktree_missing", "sha": None}
            wt_path = _gs.src_root(project_name, branch)
            if not wt_path.is_dir():
                return {"performed": False, "reason": "worktree_missing", "sha": None}

            # A stop is asked before the first command and right after each one, before its result is
            # read -- a stopped call ends ``cancelled`` even when the command it waited on failed, and never
            # writes the marker.
            if stopped():
                return dict(_SYNC_CANCELLED)

            if _has_legacy_source_history(group_id):
                # Safe backfill, never a destructive reset -- the group
                # already has real source work; this only stops future invocations
                # from re-running this same legacy check.
                head_proc = _gs._run_git(["rev-parse", "HEAD"], cwd=wt_path)
                if stopped():
                    return dict(_SYNC_CANCELLED)
                legacy_sha = head_proc.stdout.strip() if head_proc.returncode == 0 else None
                try:
                    _gs.db_git.set_initial_source_sync(group_id, legacy_sha)
                except Exception:
                    _log.warning(
                        "legacy source sync backfill failed for %s", group_id, exc_info=True,
                    )
                    return {"performed": False, "reason": "marker_persist_failed", "sha": None}
                return {"performed": False, "reason": "legacy_source_history", "sha": legacy_sha}

            # Reset to the group's frozen fork point, not the work-base branch's current
            # tip.  This still removes any pre-admission commits/debris,
            # while a later movement of the selected source branch cannot rebaseline an
            # already-created group.  The resolver supplies the durable group value and
            # legacy groups naturally fall back to the project base.
            work_base_ref = (
                _gs.resolve_group_work_base_ref(project_id, group_id, config=cfg)
                or (cfg.get("base_branch") or "main").strip()
                or "main"
            )
            # the recorded fork commit, never the
            # current tip of the work-base NAME (a local tip behind origin would
            # rewind the fork).  Only a group forked before the record existed
            # falls back to the name-based merge-base; the reset then MAKES that
            # commit the fork point and it is recorded below.
            base_sha = None
            if state.get("work_base_sha") and state.get("work_base_state") in ("verified", "confirmed"):
                base_sha = _gs._rev_parse(wt_path, f"{state['work_base_sha']}^{{commit}}")
                if stopped():
                    return dict(_SYNC_CANCELLED)
                if not base_sha:
                    return {"performed": False, "reason": "reset_failed", "sha": None}
            if base_sha is None:
                fork_proc = _gs._run_git(
                    ["merge-base", "HEAD", work_base_ref], cwd=wt_path,
                    timeout=GIT_LOCAL_TIMEOUT_SEC,
                )
                if stopped():
                    return dict(_SYNC_CANCELLED)
                if fork_proc.returncode != 0 or not fork_proc.stdout.strip():
                    return {"performed": False, "reason": "reset_failed", "sha": None}
                base_sha = fork_proc.stdout.strip()

            reset_proc = _gs._run_git(
                ["reset", "--hard", base_sha], cwd=wt_path, timeout=GIT_LOCAL_TIMEOUT_SEC,
            )
            if stopped():
                return dict(_SYNC_CANCELLED)
            if reset_proc.returncode != 0:
                return {"performed": False, "reason": "reset_failed", "sha": None}
            # Use -fd only, never -x -- ignored files are not this
            # feature's business, the same restraint the existing worktree-clean
            # paths use.
            clean_proc = _gs._run_git(
                ["clean", "-fd"], cwd=wt_path, timeout=GIT_LOCAL_TIMEOUT_SEC,
            )
            if stopped():
                return dict(_SYNC_CANCELLED)
            if clean_proc.returncode != 0:
                return {"performed": False, "reason": "reset_failed", "sha": None}

            verify_proc = _gs._run_git(["rev-parse", "HEAD"], cwd=wt_path)
            if stopped():
                return dict(_SYNC_CANCELLED)
            if verify_proc.returncode != 0 or verify_proc.stdout.strip() != base_sha:
                return {"performed": False, "reason": "head_mismatch", "sha": None}

            try:
                _gs.db_git.set_initial_source_sync(group_id, base_sha)
            except Exception:
                _log.warning(
                    "initial source sync marker persist failed for %s", group_id, exc_info=True,
                )
                return {"performed": False, "reason": "marker_persist_failed", "sha": None}

            try:
                from flowgate.infra.git.base import scope as scope_base
                scope_base.record_reset(
                    project_id, group_id, wt_path, sha=base_sha, work_base_ref=work_base_ref,
                )
            except Exception:
                _log.warning("work base record after initial sync failed for %s", group_id,
                             exc_info=True)

            _gs._emit("git_initial_source_sync", project_id, group_id, {
                "project": project_id, "group_id": group_id, "branch": branch, "sha": base_sha,
            })
            return {"performed": True, "reason": "ok", "sha": base_sha}
        finally:
            _slot_unlock(lock_ctx, held)
    except Exception:
        _log.warning("ensure_initial_group_source_sync failed for %s", group_id, exc_info=True)
        return {"performed": False, "reason": "error", "sha": None}


def _slot_lock(project_id: str, group_id: str, *, holder_kind: str = "worktree_cleanup",
               publish: bool = False, mode: str = "interactive", guard: bool = True,
               fresh: bool = False) -> tuple:
    """The Group's G (and R when the step may touch origin), in lock rank order,
    instead of the project mutex, for the inline slot paths (dispose / backlog cleanup,
    no-work discard, initial source sync, work-base confirm, approval retry).

    ``guard``: pass the Group freeze guard after G is won. ``fresh``: a context
    of its own even when one is bound — for best-effort callers that may run inside
    another hold. Returns (ctx, held keys, None), or (ctx, None, refusal details) with
    nothing held. Never queues."""
    from flowgate.infra.git.locks import manager as locks
    ctx = (None if fresh else locks.current_context()) or locks.new_context("req")
    wanted = [("G", group_id, holder_kind)]
    if publish:
        wanted.append(("R", None, "publish"))
    held: list = []
    for domain, gid, kind in wanted:
        o = locks.acquire(domain, project_id, group_id=gid, holder_kind=kind, mode=mode, ctx=ctx)
        if o.ok and domain == "G" and guard and not o.reentrant:
            o = locks._guard_group_admission(ctx, o.lock_key, project_id, group_id, o)
        if not o.ok:
            _slot_unlock(ctx, held)
            return ctx, None, locks.outcome_details(o)
        held.append(o.lock_key)
    return ctx, held, None


def _slot_unlock(ctx, held: Optional[list]) -> None:
    from flowgate.infra.git.locks import manager as locks
    for key in reversed(held or []):
        if ctx.find_held(key) is not None:
            locks.release(ctx, key)
