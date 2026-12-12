"""Check card merge target judgement: the basis, the scope floor, the base slot checks and the judgement of
one exact local branch name.

Split out of ``target.py``. ``target`` re-exports these names lazily (module ``__getattr__``), so importing them
from ``flowgate.delivery.gate.merge.finalize.target`` keeps working without an import cycle.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from flowgate.infra.git.credentials import GitServiceError

from flowgate.delivery.gate.merge.finalize.target import (
    CHECK_GIT_UNAVAILABLE, GRAPH_ATTEMPT_BRANCH_PREFIX, _busy_message, _target_error, inspect_workspace,
    open_merge_attempts, project_base_branch, raise_if_base_checkout_off_branch, target_record,
    validate_target_branch,
)
from flowgate.delivery.gate.merge.finalize.target_trace import _check_trace
from flowgate.delivery.gate.merge.finalize.target_plan import (
    _preview_warnings, default_target_of_group, preview_target,
)

# The logger of ``target.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.finalize.target")


# ── Check card merge target ───────
#
# One read-only judgement of "may this group's confirm merge into this local branch",
# used alike by the check card's candidate list, its ``merge_target_branch`` save, the
# confirm's preflight and the run right before the merge. It reuses
# ``validate_target_branch``, ``inspect_workspace``, ``preview_target`` and the base
# checkout checks, and never changes a setting, a ref, a workspace or a ledger row,
# never records a floor (no legacy auto-recovery), never reclaims a stale owner and
# never runs a merge. A read it cannot complete refuses; it never stands in for "allowed".


@dataclass(frozen=True)
class CheckTargetBasis:
    """What every judgement of one group's check card target reads first: the authenticated group's project Git, its
    base checkout, its own branch and the work base (the group's, or the one a confirm recorded)."""

    project_id: str
    group_id: str
    cfg: dict
    base_root: Path
    base_branch: str
    work_base_ref: str
    source_branch: str
    floor_sha: Optional[str] = None
    floor_known: bool = False                  # floor_sha was read (None then: the group has no verified floor)
    base_checked: bool = False
    base_dirty: Optional[bool] = None          # read once for the candidate list; None: read when judged
    slot_registered: bool = True               # False: the group has no worktree yet (settings reads/saves only)


def _git_unavailable(reason: str) -> GitServiceError:
    return GitServiceError(409, CHECK_GIT_UNAVAILABLE, "Git is not available for this merge target",
                           details={"reason": reason})


def check_target_basis(project_id: Optional[str], group_id: str, *,
                       work_base_ref: Optional[str] = None, require_slot: bool = True) -> CheckTargetBasis:
    """The basis of a check card target judgement, or 409 ``gate_git_unavailable`` with ``details.reason``:
    ``no_project`` / ``project_mismatch`` / ``git_disabled`` / ``git_unavailable`` / ``checkout_unavailable`` /
    ``group_slot_missing`` / ``probe_failed``. ``project_id`` is the authenticated group's own project.

    ``require_slot=False`` (the settings candidate list and a ``merge_target_branch`` save)
    also takes a group whose worktree is not provisioned yet -- a card is set up before the group's work starts. Its
    floor is then where its branch will fork (:func:`check_scope_floor`). The confirm and the run keep the slot."""
    from flowgate.delivery.gate.merge import review as _gs
    if not project_id:
        raise _git_unavailable("no_project")
    if _gs._project_of_group(group_id) != project_id:
        raise _git_unavailable("project_mismatch")
    try:
        cfg = _gs.db_git.get_config(project_id)
        if cfg is None or not cfg.get("enabled"):
            raise _git_unavailable("git_disabled")
        if not _gs.git_available():
            raise _git_unavailable("git_unavailable")
        base_root = _gs._base_root_of(project_id)
        if base_root is None or not (base_root / ".git").exists():
            raise _git_unavailable("checkout_unavailable")
        state = _gs.db_git.get_state(group_id)
        branch = ((state or {}).get("branch") or "").strip()
        registered = bool(state) and bool(branch) and bool(int(state.get("worktree_registered") or 0))
        if not registered and require_slot:
            raise _git_unavailable("group_slot_missing")
        work_base = work_base_ref or default_target_of_group(project_id, group_id, cfg)
    except GitServiceError:
        raise
    except Exception as exc:  # noqa: BLE001 — a basis that cannot be read is no basis (fail closed)
        _log.warning("check target basis failed for %s", group_id, exc_info=True)
        raise _git_unavailable("probe_failed") from exc
    return CheckTargetBasis(
        project_id=project_id, group_id=group_id, cfg=cfg, base_root=base_root,
        base_branch=project_base_branch(cfg), work_base_ref=work_base, source_branch=branch,
        slot_registered=registered,
    )


def _commit_of(root: Path, ref: str) -> Optional[str]:
    from flowgate.delivery.gate.merge import review as _gs
    proc = _gs._run_git(["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], cwd=root)
    sha = (proc.stdout or "").strip() if proc.returncode == 0 else ""
    return sha or None


def check_scope_floor(basis: CheckTargetBasis) -> Optional[str]:
    """The group's verified scope floor (the upper end of the incoming count), read without any write.

    ``resolve_scope_floor`` with ``recover=False``: a legacy group without a floor record is never recorded here
    (no floor, no audit row, no ``groups.work_base_ref`` pin). None when there is no verified floor -- no usable
    record, or one failing an integrity rule: a target other than the work base then cannot be told
    (``merge_target_preview_unavailable``) and is never measured from a branch tip instead. A ledger or Git read
    failure is the judgement's own basis failing: 409 ``gate_git_unavailable``."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.git.base.scope import REASON_LEDGER_UNAVAILABLE
    if not basis.slot_registered:
        # No group branch yet: it forks from the work base start point when provisioned (the floor ``record_fork``
        # records then), so that commit is the floor. A start point that does not resolve cannot be told (None).
        try:
            return _commit_of(basis.base_root, _gs._worktree_start_point(basis.base_root, basis.work_base_ref))
        except Exception as exc:  # noqa: BLE001 — a failed Git read is no floor and no "allowed"
            raise _git_unavailable("probe_failed") from exc
    try:
        state = _gs.db_git.get_state(basis.group_id) or {}
        return _gs.resolve_scope_floor(basis.project_id, basis.group_id, basis.base_root, state=state,
                                       config=basis.cfg, head=f"refs/heads/{basis.source_branch}",
                                       recover=False)["floor_sha"]
    except GitServiceError as exc:
        reason = (exc.details or {}).get("reason")
        if reason == REASON_LEDGER_UNAVAILABLE:
            raise _git_unavailable("ledger_unavailable") from exc
        if reason == "git_error":
            raise _git_unavailable("probe_failed") from exc
        return None
    except Exception as exc:  # noqa: BLE001 — an unreadable record is no floor and no "allowed"
        _log.warning("check target scope floor read failed for %s", basis.group_id, exc_info=True)
        raise _git_unavailable("probe_failed") from exc


def _base_dirty(root: Path) -> bool:
    """``refs._dirty``'s tracked-change question (``--untracked-files=no``), except that a failed or timed-out
    ``git status`` stays a failure (409 ``gate_git_unavailable``) instead of reading as a clean checkout."""
    from flowgate.delivery.gate.merge import review as _gs
    proc = _gs._run_git(["status", "--porcelain", "--untracked-files=no"], cwd=root)
    if proc.returncode != 0:
        raise _git_unavailable("probe_failed")
    return bool((proc.stdout or "").strip())


def _raise_if_base_slot_unavailable(basis: CheckTargetBasis, own_merge_id: Optional[int], *,
                                    tracked_changes: bool = True) -> None:
    """The project base target's existing slot checks: an open conflict / stopped merge, tracked local changes, and
    another open attempt into the base (in use). ``own_merge_id`` is the caller's own attempt, never "another".
    The tracked-change read happens only when nothing is stopped; it failing refuses (``gate_git_unavailable``).
    ``tracked_changes=False`` (the candidate list, the earlier change) leaves that one Git read to the single
    judgement; the other checks read the ledger and the checkout's MERGE_HEAD file only."""
    from flowgate.infra.git.locks.mutex import base_merge_in_progress, guard_base_free

    own = str(own_merge_id) if own_merge_id is not None else None
    try:
        guard_base_free(basis.project_id)
    except GitServiceError as exc:
        if own is None or str((exc.details or {}).get("merge_id")) != own:
            raise
    stopped = base_merge_in_progress(basis.project_id)
    if stopped is not None and (own is None or str(stopped.get("merge_id")) != own):
        raise GitServiceError(409, "merge_conflict_open", "a merge is stopped in the base checkout",
                              details={"merge_id": stopped.get("merge_id"),
                                       "blocking_group_id": stopped.get("group_id")})
    if tracked_changes and stopped is None and (
            basis.base_dirty if basis.base_dirty is not None else _base_dirty(basis.base_root)):
        raise GitServiceError(409, "base_dirty", "base checkout has local modifications")
    for session in open_merge_attempts(basis.project_id):
        rec = target_record(session)
        if rec and rec.get("is_project_base") and str(session.get("merge_id")) != own:
            raise _target_error(409, "merge_target_busy", "another merge attempt uses the project base",
                                basis.base_branch, merge_id=session.get("merge_id"),
                                blocking_group_id=session.get("group_id"))


def judge_check_target(
    project_id: Optional[str], group_id: str, target: str, *,
    work_base_ref: Optional[str] = None, scope_floor_sha: Optional[str] = None,
    own_merge_id: Optional[int] = None, basis: Optional[CheckTargetBasis] = None, require_slot: bool = True,
) -> dict:
    """THE judgement of one exact local branch name as the check card merge target of ``group_id``.

    Raises ``GitServiceError`` with the the design codes: 409 ``gate_git_unavailable`` (``details.reason``), 422
    ``merge_target_invalid``, 409 ``merge_target_remote_only`` / ``merge_target_internal_slot`` /
    ``merge_target_same_branch`` / ``base_checkout_branch_mismatch`` / ``base_dirty`` / ``merge_conflict_open`` /
    ``merge_target_busy`` / ``merge_target_owner_mismatch`` / ``merge_target_preview_unavailable`` /
    ``merge_target_incoming_work_base``, 404 ``merge_target_not_found``. Otherwise returns::

        {target_branch, target_sha, project_base_branch, work_base_ref, source_branch, is_project_base,
         is_work_base, unmerge_supported, incoming_work_base_commits, scope_floor_sha, warnings}

    ``incoming_work_base_commits`` / ``scope_floor_sha`` are None for the work base itself (no count needed).
    ``work_base_ref`` / ``scope_floor_sha`` are what a confirm recorded (the earlier implementation re-checks a run against them instead of
    the group's current work base and floor); ``own_merge_id`` is the caller's own open attempt, never "busy" (an owner
    mismatch on its workspace is still refused). Without a recorded floor the group's verified floor is read without
    any write (:func:`check_scope_floor`); a group with none cannot have a target other than its work base told.
    ``require_slot`` is :func:`check_target_basis`'s (False only for a settings save).
    """
    from flowgate.delivery.gate.merge import review as _gs
    if basis is None:
        basis = check_target_basis(project_id, group_id, work_base_ref=work_base_ref, require_slot=require_slot)
    root = basis.base_root
    name = target
    if not _plain_branch_name(name):
        raise _target_error(422, "merge_target_invalid", "invalid target branch", str(name))
    checked = _gs._run_git(["check-ref-format", "--branch", name], cwd=root)
    if checked.returncode != 0 or (checked.stdout or "").strip() != name:
        raise _target_error(422, "merge_target_invalid", "target is not a valid Git branch name", name)
    try:
        validate_target_branch(basis.project_id, root, name)
    except GitServiceError as exc:
        if exc.code == "merge_target_internal_slot" and name == basis.source_branch:
            raise _slot_error(basis, name) from exc
        if exc.code == "invalid_state":
            raise _git_unavailable("checkout_unavailable") from exc
        raise
    except Exception as exc:  # noqa: BLE001 — the ledger could not be read: never an allowed target
        _log.warning("check target ledger read failed for %s", group_id, exc_info=True)
        raise _git_unavailable("ledger_unavailable") from exc
    sha = _commit_of(root, f"refs/heads/{name}")
    if sha is None:
        raise _target_error(422, "merge_target_invalid", "target branch does not resolve to a commit", name)

    def incoming_of(branch: str) -> tuple[Optional[int], Optional[str]]:
        # The floor is a recorded one or the group's verified floor, read without a write; with none there is
        # nothing to count from (never a branch tip): "cannot be told".
        floor_sha = scope_floor_sha or (basis.floor_sha if basis.floor_known else check_scope_floor(basis))
        if not floor_sha:
            return None, None
        preview = preview_target(basis.group_id, branch, work_base_ref=basis.work_base_ref, floor_sha=floor_sha)
        floor = preview.get("scope_floor")
        return preview.get("incoming_work_base_commits"), (_commit_of(root, floor) if floor else None)

    return _judge_local_target(basis, name, sha, incoming_of, own_merge_id)


def _plain_branch_name(name) -> bool:
    return (isinstance(name, str) and bool(name) and name == name.strip() and name != "HEAD"
            and not name.startswith("-") and not any(ord(c) < 32 or ord(c) == 127 for c in name))


def _slot_error(basis: CheckTargetBasis, name: str, owner_group_id: Optional[str] = None) -> GitServiceError:
    """``validate_target_branch``'s ledger verdict; the group's own slot is named as the same branch."""
    if name == basis.source_branch:
        return _target_error(409, "merge_target_same_branch", "the group's own branch cannot be its merge target", name)
    return _target_error(409, "merge_target_internal_slot",
                         "a registered group worktree branch cannot be a finalize target", name,
                         connected_group_id=owner_group_id)


def _judge_local_target(basis: CheckTargetBasis, name: str, sha: str, incoming_of,
                        own_merge_id: Optional[int], *, listing: bool = False) -> dict:
    """The part of the judgement after the name resolved to a local, non-slot commit — shared by the single
    judgement and the candidate list. ``incoming_of(name)`` answers ``(incoming_work_base_commits | None when it
    cannot be told, scope floor sha)`` for a name other than the work base.

    ``listing=True`` is the candidate list's share: only the steps that need no Git
    read of their own -- the group's own branch, a Graph attempt branch, the target workspace / base slot in use.
    The base checkout's branch, its tracked changes and the work base history the target lacks (``incoming_of``
    is not called) are left to the single judgement of the name that is saved, confirmed or run."""
    if name == basis.source_branch:
        raise _target_error(409, "merge_target_same_branch", "the group's own branch cannot be its merge target", name)
    if name.startswith(GRAPH_ATTEMPT_BRANCH_PREFIX):
        raise _target_error(409, "merge_target_internal_slot", "a Graph attempt branch cannot be a merge target", name)
    if not basis.base_checked and not listing:
        raise_if_base_checkout_off_branch(basis.project_id, basis.base_branch)
    is_base = name == basis.base_branch
    if is_base:
        _raise_if_base_slot_unavailable(basis, own_merge_id, tracked_changes=not listing)
    else:
        verdict, details = _inspect_traced(basis.project_id, name)
        # Only a ``busy`` workspace (one claim, its marker naming the same attempt and owner) can be the caller's
        # own resumed attempt; a mismatch -- another owner's marker, several claims -- stays refused whatever id.
        own = verdict == "busy" and own_merge_id is not None and str(details.get("merge_id")) == str(own_merge_id)
        if verdict == "busy" and not own:
            raise _target_error(409, "merge_target_busy", _busy_message(name, details), name, **details)
        if verdict == "mismatch":
            raise _target_error(409, "merge_target_owner_mismatch",
                                "the target workspace owner does not match any open attempt", name, **details)
    incoming, floor = None, None
    if name != basis.work_base_ref and not listing:
        incoming, floor = incoming_of(name)
        if incoming is None:
            raise _target_error(409, "merge_target_preview_unavailable",
                                "whether the target lacks work base history could not be told", name,
                                work_base_ref=basis.work_base_ref)
        if incoming > 0:
            raise _target_error(409, "merge_target_incoming_work_base",
                                "the target lacks work base history that would flow into it", name,
                                work_base_ref=basis.work_base_ref, incoming_work_base_commits=incoming)
    return {
        "target_branch": name, "target_sha": sha,
        "project_base_branch": basis.base_branch, "work_base_ref": basis.work_base_ref,
        "source_branch": basis.source_branch,
        "is_project_base": is_base, "is_work_base": name == basis.work_base_ref,
        "unmerge_supported": is_base,
        "incoming_work_base_commits": incoming,
        "scope_floor_sha": floor,
        "warnings": _preview_warnings(name, basis.work_base_ref, basis.base_branch),
    }


def _inspect_traced(project_id: str, branch: str) -> tuple[str, dict]:
    """``inspect_workspace`` as a judgement calls it; inside a view its calls and time are counted (H1-b)."""
    trace = _check_trace.get()
    if trace is None:
        return inspect_workspace(project_id, branch)
    started = time.monotonic()
    try:
        return inspect_workspace(project_id, branch)
    finally:
        elapsed = time.monotonic() - started
        with trace.lock:
            trace.inspect_calls += 1
            trace.inspect_ms += elapsed
