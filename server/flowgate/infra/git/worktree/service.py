"""Group worktree creation, synchronization, and disposal lifecycle.

Extracted from git_service.py (Appendix A).
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import stat
import sys
import threading
from pathlib import Path
from typing import Callable, Optional

from flowgate.delivery.report.repository import tr_commit_ledger as db_tr_ledger
from flowgate.infra.storage.paths import get_storage_root

from flowgate.infra.git.base.slot import _record_attempt
from flowgate.infra.git.branch_namespace import FG_BRANCH_PREFIX
from flowgate.infra.git.command import GIT_LOCAL_TIMEOUT_SEC, git_stop_check

from flowgate.infra.git.credentials import GitServiceError, _scrub
from flowgate.infra.git.refs import _commits_present, _untracked_files

_log = logging.getLogger(__name__)

BRANCH_MAX_LEN = 100

# `worktree remove` recursively deletes a FULL source checkout
# (measured: 864 files / 112 MB) and the storage root is routinely an SMB share,
# where every unlink is a round trip. Under the 30 s local budget the subprocess
# was killed MID-DELETE, leaving a half-erased tree whose `.git` file was already
# gone — the state that then failed every retry forever. Deletion gets its own,
# far larger budget; it is a local filesystem walk, not a network call.
GIT_WORKTREE_RM_TIMEOUT_SEC = 300

# ``ensure_worktree`` keeps its 'skipped' | 'ok' | 'failed' contract, but a caller that must tell a
# refusal that passes (another provision job queued / running: ``git_busy``; a branch merge holding the group:
# ``branch_merge_claim_active``) from a broken slot reads this thread's last failure reason right after the call
# (``take_worktree_failure_reason``). Every failure that goes through ``_fail_worktree`` is noted, so the reason also
# reaches the caller's diagnostics.
TRANSIENT_WORKTREE_FAILURES = frozenset({"git_busy", "branch_merge_claim_active"})
_failure = threading.local()


def _note_worktree_failure(reason: Optional[str]) -> None:
    _failure.reason = reason


def take_worktree_failure_reason() -> Optional[str]:
    """This thread's last ``ensure_worktree`` failure reason (None when none), cleared as it is read."""
    reason = getattr(_failure, "reason", None)
    _failure.reason = None
    return reason


def sanitize_branch(raw: str) -> str:
    s = (raw or "").lower()
    s = re.sub(r"[^a-z0-9._-]", "-", s)
    s = re.sub(r"-{2,}", "-", s)
    s = s.strip("-.")
    s = s[:BRANCH_MAX_LEN]
    if not s or ".." in s or "@{" in s:
        raise GitServiceError(422, "invalid_branch_name", f"cannot derive a branch name from {raw!r}")
    return s


FG_FLOW_PREFIX = FG_BRANCH_PREFIX + "flow/"
FG_LINE_PREFIX = FG_BRANCH_PREFIX + "line/"


def _module_segment(module: str) -> str:
    """``sanitize_branch(module)``; a valid module id it would empty (``-``, ``--``) is kept as it is."""
    try:
        return sanitize_branch(module)
    except GitServiceError:
        if re.fullmatch(r"[a-z0-9_-]{1,%d}" % BRANCH_MAX_LEN, module or ""):
            return module
        raise


def worktree_branch_name(project_id: str, module: str, group_id: str) -> str:
    """A new Flow branch: ``fg/flow/<module>/<number>`` (no project id). A group with a ledger branch keeps it."""
    group_no = (group_id or "").rsplit(".", 1)[-1]
    return f"{FG_FLOW_PREFIX}{_module_segment(module)}/{sanitize_branch(group_no)}"


def legacy_worktree_branch_name(project_id: str, module: str, group_id: str) -> str:
    """The Flow branch name used before ``fg/``: ``<project>_<module>_<number>``."""
    group_no = (group_id or "").rsplit(".", 1)[-1]
    return sanitize_branch(f"{project_id}_{module}_{group_no}")


def _line_stem(flow_branch: str) -> str:
    """What a line branch name has before its ``NN``: ``fg/line/<module>/<number>/`` for ``fg/flow/...``, else
    ``<Flow branch>_``. Lines of ``fg/`` Flows live under ``fg/line/``: Git cannot add refs under an existing ref, and
    the line worktree must not sit inside the Flow worktree."""
    if flow_branch.startswith(FG_FLOW_PREFIX) and len(flow_branch) > len(FG_FLOW_PREFIX):
        return FG_LINE_PREFIX + flow_branch[len(FG_FLOW_PREFIX):] + "/"
    return flow_branch + "_"


def line_branch_name(flow_branch: str, line_no: int) -> str:
    """The branch of line N (N >= 2) of ``flow_branch``."""
    return f"{_line_stem(flow_branch)}{line_no:02d}"


def line_branch_no(flow_branch: str, name: str) -> Optional[int]:
    """The line number (N >= 2) ``name`` stands for, only when it is exactly ``line_branch_name``'s name; else None."""
    if not flow_branch or not name:
        return None
    stem = _line_stem(flow_branch)
    digits = name[len(stem):] if name.startswith(stem) else ""
    if not re.fullmatch(r"[0-9]{2,}", digits):
        return None
    number = int(digits)
    return number if number >= 2 and line_branch_name(flow_branch, number) == name else None


def line_branch_pattern(flow_branch: str) -> str:
    """``for-each-ref`` pattern listing the candidates for ``flow_branch``'s line branches (filter with
    ``line_branch_no``)."""
    return f"refs/heads/{_line_stem(flow_branch)}*"


def _force_rmtree(path: Path) -> bool:
    """Delete a directory tree that git could not, best-effort. True when gone.

    Used for orphan slots only (a path git refuses to own). Read-only files are a
    normal Windows leftover — clear the attribute and retry rather than aborting
    the whole sweep on one file, which is exactly how the corpse trees were born."""

    def _retry(func, target, _exc):
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except Exception:
            _log.debug("rmtree could not remove %s", target, exc_info=True)

    try:
        # `onerror` is deprecated since 3.12 in favour of `onexc`; the runtime is
        # already on 3.14, so prefer the supported hook and keep the old one as a
        # fallback rather than letting a removed kwarg fail the whole teardown.
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=_retry)
        else:
            shutil.rmtree(path, onerror=_retry)
    except Exception:
        _log.warning("rmtree failed for %s", path, exc_info=True)
    return not path.exists()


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


def _worktree_start_point(base_root: Path, base_branch: str) -> str:
    """Where a brand-new group branch forks from.

    Historically always `origin/<base>` when that ref existed, so a group always
    started from the newest published state. But `base_commit` deliberately does
    NOT push (its commit rides along on the next finalize's base push), so a
    locally committed file stayed absent from every worktree created afterwards —
    i.e. "commit it and the agent can see it" was still false even after the operator could commit
    untracked files through the UI.

    So: prefer the LOCAL base branch whenever it already contains everything
    origin has (fast-forward-ahead or equal) — it is then strictly the newer of
    the two and loses nothing. Only when origin is ahead or the two have
    diverged does `origin/<base>` win, preserving the original intent; a genuine
    divergence is the `base_diverged` condition and stays finalize's problem,
    not this function's.
    """
    from flowgate.delivery.gate.merge import review as _gs
    remote = f"origin/{base_branch}"
    if not _gs._ref_exists(base_root, f"refs/remotes/{remote}"):
        return base_branch
    if not _gs._ref_exists(base_root, f"refs/heads/{base_branch}"):
        return remote
    contains = _gs._run_git(["merge-base", "--is-ancestor", remote, base_branch], cwd=base_root)
    return base_branch if contains.returncode == 0 else remote


def _record_floor_safe(
    project_id: str, group_id: str, repo: Path, *, start_ref: str, work_base_ref: str,
    kind: str, source_ref: Optional[str] = None, terminal_commit: Optional[str] = None,
    head: Optional[str] = None,
) -> None:
    """Record the group's fork commit. A failure never breaks
    provisioning: the group simply has no usable floor, which every scope read
    reports as ``group_work_base_unverified`` instead of guessing one."""
    from flowgate.infra.git.base import scope as scope_base
    try:
        scope_base.record_fork(
            project_id, group_id, repo, start_ref=start_ref, work_base_ref=work_base_ref,
            kind=kind, terminal_commit=terminal_commit, head=head, source_ref=source_ref,
        )
    except Exception:
        _log.warning("work base fork record failed for %s", group_id, exc_info=True)


def _record_reopen_floor(
    project_id: str, group_id: str, base_root: Path, branch: str, work_base_ref: str,
    terminal_commit: str,
) -> None:
    """A terminal reopen starts a new scope: the floor is where the reopened branch
    meets the work base now (C1 included when it was merged there)."""
    from flowgate.delivery.gate.merge import review as _gs
    source = _worktree_start_point(base_root, work_base_ref)
    proc = _gs._run_git(["merge-base", f"refs/heads/{branch}", source], cwd=base_root)
    floor = (proc.stdout or "").strip() if proc.returncode == 0 else ""
    if not floor:
        _log.warning("terminal reopen floor unresolvable for %s", group_id)
        try:
            _gs.db_git.set_work_base_record(
                group_id, work_base_sha=None, work_base_sync_sha=None, state="unverified",
                evidence={"origin": "reopen_fork", "reason": "work_base_missing",
                          "terminal_commit": terminal_commit},
            )
        except Exception:
            _log.warning("work base reopen record failed for %s", group_id, exc_info=True)
        return
    _record_floor_safe(
        project_id, group_id, base_root, start_ref=floor, work_base_ref=work_base_ref,
        kind="reopen_fork", source_ref=source, terminal_commit=terminal_commit,
        head=f"refs/heads/{branch}",
    )


def _emit_worktree_ready(
    project_id: str, group_id: str, branch: str, base_branch: str, wt_path: Path, *,
    created: bool, base_root: Optional[Path] = None,
) -> None:
    from flowgate.delivery.gate.merge import review as _gs
    try:
        rel = wt_path.relative_to(get_storage_root()).as_posix()
    except Exception:
        rel = str(wt_path)
    payload = {
        "project": project_id,
        "group_id": group_id,
        "branch": branch,
        "base_branch": base_branch,
        "worktree_path": rel,
        "created": created,
    }
    # `worktree add` checks out a COMMIT, so whatever is
    # sitting uncommitted in the base checkout does not exist in the tree the
    # workers read. That isolation is correct and stays — but the
    # operator learns about it, today, only by watching an agent claim a file is
    # missing. Ship the count at the moment the worktree appears so the UI can
    # warn up front. Advisory only: never let it fail the provisioning.
    try:
        if base_root is not None:
            untracked = _untracked_files(base_root)
            if untracked:
                payload["base_untracked_count"] = len(untracked)
                payload["base_untracked"] = untracked[:20]
    except Exception:
        _log.warning("worktree-ready untracked probe failed for %s", group_id, exc_info=True)
    _gs._emit("git_worktree_ready", project_id, group_id, payload)


def _emit_worktree_failed(
    project_id: str, group_id: str, branch: Optional[str], error: str
) -> None:
    from flowgate.delivery.gate.merge import review as _gs
    _gs._emit("git_worktree_failed", project_id, group_id, {
        "project": project_id,
        "group_id": group_id,
        "branch": branch,
        "error": error,
    })


def _fail_worktree(
    project_id: str, group_id: str, branch: Optional[str], error: str
) -> None:
    """Persist the provisioning failure then emit the live SSE.

    The persistent record lets the status query resurface the failure long after
    the one-shot SSE is gone — a worker without a slot no longer
    fails silently. Persistence is best-effort so a bookkeeping error never
    swallows the operator-facing SSE."""
    from flowgate.delivery.gate.merge import review as _gs
    _note_worktree_failure(error)
    try:
        _gs.db_git.upsert_provision_failure(group_id, project_id, branch or "", error)
    except Exception:
        _log.warning("record provision failure failed for %s", group_id, exc_info=True)
    _emit_worktree_failed(project_id, group_id, branch, error)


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


def _is_group_disposed(group_id: str) -> bool:
    """Whether the group has been disposed (terminal DC discard). Lazy import to
    avoid a process_service ↔ git_service import cycle; fail-closed on error so a
    lookup failure never force-deletes a live group's branch."""
    try:
        from flowgate.workspace.document.workflow import process as process_service
        return bool(process_service.is_group_disposed(group_id))
    except Exception:
        return False


# ``context.abort_failure.trigger`` when a disposed group's
# merge could not be aborted.
DISPOSED_GROUP_ABORT_TRIGGER = "disposed_group_abort"


def _abort_disposed_merge_session(project_id: str, group_id: str, base_root: Path) -> None:
    """Abort an in-progress merge for a disposed group and release its merge lock.

    A group discarded mid-conflict still owns an open git_merge_session and holds
    the project lock as ``merge:{merge_id}``. Abort the merge (clears the base
    checkout's MERGE_HEAD/index), close the session, and release that lock so slot
    teardown can proceed. Best-effort; idempotent (no open session → no-op)."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.delivery.gate.merge.finalize.target import release_workspace, resolve_session_target
    try:
        session = _gs.db_git.get_open_session_by_group(group_id)
        if session is None:
            return
        # the merge lives in the attempt's pinned target root — the
        # managed workspace for a non-base target, never the base checkout then.
        target = (
            resolve_session_target(session)
            if _gs.db_git.session_kind(session) == _gs.db_git.SESSION_KIND_MERGE else None
        )
        root = target.root if target is not None and target.root is not None else base_root
        merge_id = session.get("merge_id")
        if root.exists() and _gs._merge_in_progress(root):
            # The abort is audited on the session; a
            # failed abort never closes the DB session over a workspace that is still
            # merging — it stays open, marked as a cleanup failure with git's reason, for a person.
            proc = _gs._abort_merge(
                root, merge_id=int(merge_id) if merge_id is not None else None,
                reason="disposed_group_abort",
            )
            if proc.returncode != 0:
                if merge_id is not None:
                    _gs._record_abort_failure(int(merge_id), DISPOSED_GROUP_ABORT_TRIGGER, proc)
                _log.warning(
                    "disposed group %s: merge --abort failed (%s) — session %s left open",
                    group_id, proc.reason, merge_id,
                )
                return
        if merge_id is not None:
            _gs.db_git.close_session(int(merge_id), "aborted")
        if target is not None:
            release_workspace(target)
    except Exception:
        _log.warning("disposed merge-session abort failed for %s", group_id, exc_info=True)


def _cleanup_line_slots(base_root: Path, project_name: str, branch: str, *, force: bool) -> None:
    """Inside the slot cleanup (its lock held), before the Flow branch goes: every line worktree of the Flow
    (``src_root(project, line_branch_name(branch, N))``) is removed with ``--force`` as the group worktree is, and its
    branch deleted as the group branch would be -- always when ``force`` (a disposed or no-work group), otherwise only
    when the Flow branch or the base checkout's HEAD holds it. An unmerged line branch of a merged group is kept: it is
    the independent branch the Flow left (requirement 3.6) and the branch merge can still take it. Never raises."""
    from flowgate.delivery.gate.merge import review as _gs
    try:
        listed = _gs._run_git(["for-each-ref", "--format=%(refname:short) %(objectname)",
                               line_branch_pattern(branch)], cwd=base_root)
        if listed.returncode != 0:
            return
        for text in (listed.stdout or "").splitlines():
            name, _sep, tip = text.strip().partition(" ")
            if not tip or line_branch_no(branch, name) is None:
                continue
            line_root = _gs.src_root(project_name, name)
            if line_root.exists():
                proc = _gs._run_git(["worktree", "remove", "--force", str(line_root)],
                                    cwd=base_root, timeout=GIT_WORKTREE_RM_TIMEOUT_SEC)
                if proc.returncode != 0 or line_root.exists():
                    _log.warning("line worktree remove failed for %s: %s", name, _gs._last_line(proc.stderr))
                    continue
            else:
                _gs._run_git(["worktree", "prune"], cwd=base_root)
            contained = any(_gs._is_ancestor(base_root, tip, ref) is True for ref in (f"refs/heads/{branch}", "HEAD"))
            if force or contained:
                _gs._run_git(["update-ref", "-d", f"refs/heads/{name}", tip], cwd=base_root)
    except Exception:
        _log.warning("line slot cleanup failed for %s", branch, exc_info=True)


def _on_disk(path: Path, *, keep_name: bool = False) -> Path:
    """``path`` made absolute with every symlink resolved; with ``keep_name`` every one but its last component (a
    ``work`` that is itself a symlink is unlinked, never followed, so only the folders above it decide where it is)."""
    path = Path(os.path.normpath(Path(path).absolute()))
    if keep_name and path != Path(path.anchor):
        return Path(os.path.realpath(path.parent)) / path.name
    return Path(os.path.realpath(path))


def flow_work_collision(work: Path, worktree: Path, base_root: Optional[Path]) -> Optional[Path]:
    """The kept path that deleting ``work`` would take in whole or in part; None when there is none. Never raises.

    The storage root, the Flow's worktree and the base checkout may not be ``work`` or lie inside it, and ``work`` may
    not lie inside the worktree or the base checkout. Both sides are compared as spelled and where they are on disk,
    so a symlink on the way (say ``work``'s parent pointing at the base checkout's parent) cannot hide a kept path.
    A filesystem root, or a path that cannot be resolved, counts as a collision."""
    try:
        def forms(path: Path) -> set:
            return {Path(os.path.normpath(Path(path).absolute())), _on_disk(path)}

        inner = [worktree] + ([base_root] if base_root else [])
        for spot in {Path(os.path.normpath(Path(work).absolute())), _on_disk(work, keep_name=True)}:
            if spot == Path(spot.anchor):
                return spot
            for kept in [get_storage_root()] + inner:
                for k in forms(kept):
                    if spot == k or spot in k.parents:
                        return k
            for kept in inner:
                for k in forms(kept):
                    if k in spot.parents:
                        return k
        return None
    except Exception:
        _log.warning("flow work folder %s could not be checked", work, exc_info=True)
        return Path(work)


_OTHER_FLOW = "~other"


def _flow_work_shared(template: str, project_name: str, module: str, number: str, work: Path) -> bool:
    """True when the ``flow_work_dir`` value can give another Flow the folder ``work``, or one that holds it or lies
    inside it. A Flow is its project, module and number (numbers are counted per project and module), so each of the
    three is changed in turn; deleting a folder another Flow also gets would take that Flow's copies with it."""
    from flowgate.infra.storage.paths import expand_flow_work_dir
    own = Path(os.path.normpath(work))
    for other in ((project_name + _OTHER_FLOW, module, number), (project_name, module + _OTHER_FLOW, number),
                  (project_name, module, number + _OTHER_FLOW)):
        theirs = Path(os.path.normpath(expand_flow_work_dir(template, *other)))
        if theirs == own or theirs in own.parents or own in theirs.parents:
            return True
    return False


def flow_work_target(project_name: str, branch: str, base_root: Optional[Path] = None) -> Optional[Path]:
    """The ``work`` folder the Flow of ``branch`` leaves behind, when the slot cleanup may delete it; else None.

    The folder is the one ``paths.flow_work_dir`` computes (the system setting ``flow_work_dir``, so a moved
    ``work`` is deleted where it was moved to). None for a branch that is not a Flow or line branch, for a
    relative path, for a value that does not give each Flow a folder of its own (``_flow_work_shared``: a path
    without the variables that tell the Flow's project, module and number apart), and for a folder that would take
    the storage root, the base checkout or the Flow's worktree with it (``flow_work_collision``). Never raises."""
    from flowgate.infra.storage.paths import expand_flow_work_dir, flow_of_branch, flow_work_dir, flow_work_dir_template
    from flowgate.infra.storage.paths import src_root
    try:
        flow = flow_of_branch(branch)
        work = flow_work_dir(project_name, branch)
        if flow is None or work is None or not work.is_absolute():
            return None
        template = flow_work_dir_template()
        if expand_flow_work_dir(template, project_name, *flow) != work:
            return None  # the setting changed between the two reads: decide on the next cleanup
        work = Path(os.path.normpath(work))
        if _flow_work_shared(template, project_name, *flow, work):
            _log.warning("flow work folder %s is not the Flow's own (shared with other Flows) -- not deleted", work)
            return None
        kept = flow_work_collision(work, src_root(project_name, branch), base_root)
        if kept is not None:
            _log.warning("flow work folder %s would take %s -- not deleted", work, kept)
            return None
        return work
    except Exception:
        _log.warning("flow work folder of %s could not be resolved", branch, exc_info=True)
        return None

def _cleanup_flow_work(project_name: str, branch: str, base_root: Path) -> None:
    """Inside the slot cleanup, with the Flow's worktree gone: delete the Flow's ``work`` folder (self-check
    copies and run folders, see ``flow_work_target``). Best-effort: a folder that cannot be deleted is logged
    and does not hold the slot teardown back -- it holds only copies of the worktree. Never raises."""
    work = flow_work_target(project_name, branch, base_root)
    if work is None or not os.path.lexists(work):
        return
    try:
        if work.is_symlink() or not work.is_dir():
            work.unlink()
        elif not _force_rmtree(work):
            _log.warning("flow work folder could not be removed: %s", work)
    except Exception:
        _log.warning("flow work folder cleanup failed for %s", branch, exc_info=True)


def _cleanup_group_slot(
    project_id: str, group_id: str, *, force_discard: bool = False
) -> bool:
    """Best-effort removal of one terminal slot's leftovers. Never raises.

    Removes, in order: the worktree directory (`git worktree remove --force` —
    merged/pushed content already lives in base/origin, and stray build
    artifacts must not park the leftovers forever), the Flow's line worktrees and
    its ``work`` folder (``flow_work_target``, best-effort), the local work branch, a
    legacy leftover origin work branch (merged groups only — a PUSHED branch
    on origin is the user's chosen outcome and is never touched), and finally
    the ledger registration (status/merge_commit stay as history).

    Scope guard: only a ledger-registered slot that is in a
    terminal status (merged/pushed), belongs to a disposed group, OR is being
    force-discarded (a no-work group, branch at base) is touched — an
    unregistered directory is never deleted. A disposed or force-discarded work
    branch is force-deleted; for a disposed group its unmerged content is
    intentionally thrown away, and for a no-work group the branch holds no unique
    commit so nothing is lost, and origin was never pushed. The caller must hold
    the project git lock. Returns True when the slot ended up unregistered.

    the worktree step is three-way, not two-way. A slot whose
    directory git no longer owns (registration pruned, or the `.git` link
    destroyed by a delete that was interrupted mid-run) is an ORPHAN: `worktree
    remove` rejects it on every attempt, so it is pruned + deleted directly and
    the teardown continues to the branch and the ledger. That does not widen the
    cleanup scope — we are past the gates above, so the ledger itself says this path is
    THIS group's slot and the group is terminal/disposed/no-work. An undeterminable
    registration (git unavailable/timed out) still defers rather than deleting.
    """
    from flowgate.delivery.gate.merge import review as _gs
    try:
        cfg = _gs.db_git.get_config(project_id)
        project_name = _gs._project_name(project_id)
        if cfg is None or not cfg.get("enabled") or not project_name:
            return False
        state = _gs.db_git.get_state(group_id)
        if state is None or not state.get("worktree_registered"):
            return False
        try:
            if _gs.get_branch_merge_group_claim(group_id) is not None:
                return False
        except Exception:
            return False
        # A worktree_cleanup job in flight owns this slot.
        from flowgate.infra.git.worktree.cleanup import owns_slot
        if owns_slot(group_id):
            return False
        status = (state.get("status") or "none")
        # a DISPOSED group's slot is a cleanup target regardless of
        # status. dispose_group never touched git, and the ledger gate below was
        # merged/pushed-only, so a discarded group's worktree dir + local work
        # branch + ledger row survived forever (and the stale row kept polluting
        # the slot dropdown). Its work branch is UNMERGED, so it is force-deleted
        # (-D) — the discarded work is intentionally lost, matching the meaning of
        # disposal.
        disposed = _gs._is_group_disposed(group_id)
        # a force-discarded no-work slot is cleaned up exactly like a
        # disposed one — worktree torn down and the (base-tip, no-unique-commit)
        # local work branch force-deleted, with NO merge and NO push.
        if status not in _gs.CLEANUP_STATUSES and not disposed and not force_discard:
            return False
        branch = (state.get("branch") or "").strip()
        if not branch:
            return False
        base_branch = (cfg.get("base_branch") or "main").strip() or "main"
        base_root = _gs.src_root(project_name, base_branch)
        if not (base_root / ".git").exists() or not _gs.git_available():
            return False
        # A disposed group may still hold an in-progress merge session (conflict/
        # merging): abort it so base checkout's MERGE_HEAD/index are clean before
        # the worktree teardown, and close the ledger session. Idempotent — a no-op
        # once the session is already closed (e.g. cleanup_disposed_group aborted it
        # before taking the lock).
        if disposed and status in ("conflict", "merging"):
            _abort_disposed_merge_session(project_id, group_id, base_root)
        wt_path = _gs.src_root(project_name, branch)

        if wt_path.is_dir():
            # this used to be a two-state branch — directory present
            # meant "healthy worktree, call remove". The third state (directory
            # present, git registration missing or destroyed) fell into the remove
            # path, where git rejects it every single time ("is not a working tree"
            # / "validation failed … '.git' does not exist"), and the bare
            # `return False` below then skipped the branch delete AND the ledger
            # unregister — so the slot could never leave this state. Classify first.
            kind = _gs._classify_worktree_dir(base_root, wt_path)
            if kind == "live":
                proc = _gs._run_git(
                    ["worktree", "remove", "--force", str(wt_path)],
                    cwd=base_root, timeout=GIT_WORKTREE_RM_TIMEOUT_SEC,
                )
                if proc.returncode != 0 or wt_path.exists():
                    # A remove that fails HALFWAY leaves an orphan behind (that is
                    # how B/C above are created), so re-classify instead of giving
                    # up: if git no longer owns the path, finish the job ourselves.
                    kind = _gs._classify_worktree_dir(base_root, wt_path)
                    if kind == "live":
                        # Still a genuine registered worktree — something outside
                        # our control blocked it (file lock, permissions). Preserve
                        # the ledger row so a later sweep retries, as before.
                        _log.warning(
                            "worktree remove failed for %s (rc=%s, still registered): %s",
                            group_id, proc.returncode, _gs._last_line(proc.stderr),
                        )
                        return False
                    _log.warning(
                        "worktree remove for %s left an orphan directory (rc=%s: %s) — "
                        "reclaiming it directly",
                        group_id, proc.returncode, _gs._last_line(proc.stderr),
                    )
            if kind == "unknown":
                # git could not tell us whether the path is registered. Deleting a
                # possibly-live worktree is the one irreversible mistake here, so
                # stay conservative and let the next sweep retry.
                _log.warning(
                    "worktree registration for %s is undeterminable — cleanup deferred",
                    group_id,
                )
                return False
            if kind == "orphan" and wt_path.exists():
                # Orphan: git refuses to own this path, so `worktree remove` can
                # never clear it. Drop the stale bookkeeping, then delete the
                # directory ourselves and CONTINUE to the branch/ledger teardown.
                _gs._run_git(["worktree", "prune"], cwd=base_root)
                if not _force_rmtree(wt_path):
                    _log.warning(
                        "orphan worktree directory for %s could not be removed: %s",
                        group_id, wt_path,
                    )
                    return False
                _log.info("orphan worktree directory reclaimed for %s: %s", group_id, wt_path)
        else:
            # Directory already gone (manual removal) — just drop the stale
            # worktree bookkeeping so the branch delete below can proceed.
            _gs._run_git(["worktree", "prune"], cwd=base_root)

        # The Flow's line worktrees (``<branch>_02``, ``fg/line/.../02``) go with the slot, before its branch.
        _cleanup_line_slots(base_root, project_name, branch, force=disposed or force_discard)
        # The Flow's ``work`` folder (self-check copies, where the flow_work_dir setting puts it) goes with them.
        _cleanup_flow_work(project_name, branch, base_root)

        if _gs._ref_exists(base_root, f"refs/heads/{branch}"):
            if disposed or force_discard:
                # disposed: unmerged work intentionally thrown away.
                # force_discard: branch sits at base tip with no unique
                # commit, so -D loses nothing; origin was never pushed, so no
                # origin ref to retro-delete below. Force-delete (`-d` refuses).
                proc = _gs._run_git(["branch", "-D", branch], cwd=base_root)
            elif status == "merged":
                proc = _gs._run_git(["branch", "-d", branch], cwd=base_root)
                if proc.returncode != 0:
                    # a merge into a NON-base target is not reachable
                    # from the base HEAD, so `-d` refuses it. Force-delete only when
                    # the ledger's completed attempt proves the branch is fully
                    # contained in that target; otherwise keep the ref.
                    from flowgate.delivery.gate.merge.finalize.target import completed_target_of_state
                    done = completed_target_of_state(state)
                    if done is not None and not done.is_project_base:
                        contained = _gs._run_git(
                            ["merge-base", "--is-ancestor", branch,
                             f"refs/heads/{done.target_branch}"],
                            cwd=base_root,
                        )
                        if contained.returncode == 0:
                            proc = _gs._run_git(["branch", "-D", branch], cwd=base_root)
            elif _gs._ref_exists(base_root, f"refs/remotes/origin/{branch}"):
                # pushed: origin retains the content, the local ref is disposable.
                proc = _gs._run_git(["branch", "-D", branch], cwd=base_root)
            else:
                proc = None  # pushed but no origin ref visible — keep the local ref
            if proc is not None and proc.returncode != 0:
                _log.warning(
                    "branch delete failed for %s: %s", group_id, _gs._last_line(proc.stderr)
                )

        if status == "merged" and _gs._ref_exists(base_root, f"refs/remotes/origin/{branch}"):
            # Legacy work branches left behind by merge finalization were never meant to be
            # published; retro-delete best-effort (failure is not a cleanup failure).
            try:
                # this is the one origin push in
                # this module, so it needs the same invariant as the fetch above —
                # kept best-effort like the push itself (a sync failure here must
                # not block the branch/ledger teardown below).
                _gs.ensure_origin_matches_config(base_root, (cfg.get("repo_url") or "").strip())
                _gs._run_git(
                    ["push", "origin", "--delete", branch],
                    cwd=base_root, timeout=_gs.GIT_NET_TIMEOUT_SEC,
                    username=cfg.get("username"), secret=_gs._load_secret_for(cfg) or "",
                )
            except GitServiceError:
                pass

        _gs.db_git.unregister_worktree(group_id)
        return True
    except Exception:
        _log.warning("slot cleanup failed for %s", group_id, exc_info=True)
        return False
