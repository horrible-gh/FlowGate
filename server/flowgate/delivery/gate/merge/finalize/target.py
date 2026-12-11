"""Central merge-target resolver for group finalize attempts.

The work base (group worktree origin,
update-from-base, base status, fetch/push monitoring, group diff, review package)
and the finalize TARGET (the branch a group's work is merged into) are separate
axes. This module owns only the second one:

* ``plan_finalize_target`` — validates a requested target (allowed local branch,
  never remote-only / never a registered group slot / never a workspace another
  attempt owns) and pins the base default when none is requested.
* ``open_attempt`` — every group finalize merge writes its attempt record into the
  existing ``git_merge_session`` row BEFORE git runs, with the target frozen in the
  session ``context`` (no new table/column). Every later step — conflict files,
  resolve, review, approve/reject/re-review, push reconciliation, abort, TTL sweep,
  startup recovery, unmerge eligibility — reads the target back through
  ``resolve_session_target`` instead of recomputing ``project.base_branch``.
* Managed target workspace — a non-base target is never checked out by switching
  the shared base checkout. It gets its own linked worktree at a deterministic
  path with an owner marker, owned by exactly one open attempt.

A session without a target record is a legacy session (created before this
change): it resolves to the project base and the shared base checkout.
"""
from __future__ import annotations

import hashlib
import json
import logging
import contextvars
import importlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from flowgate.infra.db.connection import now_iso
from flowgate.delivery.gate.repository.git_integration import (  # pure session readers
    MERGE_REVIEW_SESSION_KINDS as _MERGE_REVIEW_KINDS,
    is_branch_merge_session as _is_branch_merge_session,
)

from flowgate.infra.process.route_logging import forward_to_file_log
from flowgate.infra.git.credentials import GitServiceError
from flowgate.delivery.gate.merge.finalize.target_trace import _traced_read

# this module's WARNING lines (the 0119 ``check target lookup`` diagnostic among them) reach
# logs/default.log. A plain getLogger(__name__) propagates to a handler-less root (route_logging.get_logger), so the
# diagnostic line had never been written to the server log.
_log = forward_to_file_log(logging.getLogger(__name__))

# Session-context keys (git_merge_session.context JSON — no schema change).
TARGET_RECORD_KEY = "merge_target"
# Top-level mirror of the target branch; the earlier implementation's branch-delete guard reads this key.
TARGET_BRANCH_KEY = "target_branch"
ATTEMPT_STATE_KEY = "attempt_state"
# F161-10: a completed manual merge taken back out of the local target (not merged any more).
ROLLED_BACK_KEY = "rolled_back"

ATTEMPT_IN_PROGRESS = "in_progress"
ATTEMPT_CONFLICT = "conflict"
ATTEMPT_COMPLETED = "completed"
ATTEMPT_FAILED = "failed"
ATTEMPT_INTERRUPTED = "interrupted"
ATTEMPT_ABORTED = "aborted"

# attempt_phase() vocabulary for OPEN sessions.
PHASE_IN_PROGRESS = "in_progress"
PHASE_INTERRUPTED = "interrupted"
PHASE_CONFLICT = "conflict"

# workspace_ownership() vocabulary — asked BEFORE any git write in a target root.
OWN_OWNED = "owned"
OWN_ABSENT = "absent"
OWN_STALE = "stale_other"
OWN_MISMATCH = "mismatch"

# What a merge was about to run from, pinned right before ``git merge`` so a crash
# between the merge commit / push and the attempt close is reconciled, not guessed.
MERGE_INPUTS_KEY = "merge_inputs"

_LANDED_NONE = "none"
_LANDED_COMPLETED = "completed"
_LANDED_UNKNOWN = "unknown"

MERGE_ACTIONS = ("merge", "merge_only")

# optional target-record keys. A record without them is read exactly as
# before; ``origin=manual_merge`` marks a manual merge attempt (Group kept on success),
# ``recovery_merge_commit`` an attempt that completes an earlier unpushed merge.
ORIGIN_MANUAL_MERGE = "manual_merge"
RECOVERY_MERGE_COMMIT_KEY = "recovery_merge_commit"

# Managed target workspace layout. The merge folder of an ordinary branch is that branch's own
# source folder (``src_root(project_name, branch)``). Its owner marker never sits in ``src``: it lives
# in the base repository's git common dir under ``flowgate/merge_targets/<workspace_key>/``. A
# base-target branch merge cannot use the base branch's source folder (that is the shared base
# checkout), so its temporary detached folder is ``DETACHED_TREE`` next to its marker.
MERGE_TARGETS_DIR = ("flowgate", "merge_targets")
DETACHED_TREE = "detached"
OWNER_MARKER = "owner.json"
_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")
_SLUG_MAX = 40
_DIGEST_LEN = 16


@dataclass(frozen=True)
class MergeTargetContext:
    """One attempt's target, resolved from a single source of truth."""

    project_id: str
    base_branch: str
    target_branch: str
    is_project_base: bool
    root: Optional[Path]
    workspace_dir: Optional[Path] = None
    workspace_key: Optional[str] = None
    merge_id: Optional[int] = None
    owner: Optional[str] = None
    lock_holder: Optional[str] = None
    started_at: Optional[str] = None
    legacy: bool = False
    target_kind: str = "branch"
    target_group_id: Optional[str] = None
    managed_workspace: bool = True
    # the target came from the group's work base (no explicit request).
    defaulted_to_work_base: bool = False

    @property
    def unmerge_supported(self) -> bool:
        """``finalize.unmerge`` rewinds the shared base checkout only (0594 §15)."""
        return self.is_project_base

    def public(self) -> dict:
        return {
            "target_branch": self.target_branch,
            "target_kind": self.target_kind,
            "target_group_id": self.target_group_id,
            "managed_workspace": self.managed_workspace,
            "is_project_base": self.is_project_base,
            "unmerge_supported": self.unmerge_supported,
            "merge_id": self.merge_id,
            "started_at": self.started_at,
            "legacy": self.legacy,
        }


def project_base_branch(cfg: Optional[dict]) -> str:
    return ((cfg or {}).get("base_branch") or "main").strip() or "main"


def normalize_requested_target(value: Optional[str]) -> Optional[str]:
    """``None`` for an omitted/blank request; the exact branch name otherwise.

    The name is never rewritten (no case folding, no prefix stripping) — it must
    name an existing local ref verbatim."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise GitServiceError(422, "invalid_request", "git_target_branch must be a string")
    name = value.strip()
    return name or None


# ── Deterministic managed workspace path ─────────────────────────────────────

def workspace_key(branch: str) -> str:
    """Filesystem-safe, collision-free directory name for one target branch.

    ``<slug>-<sha256(branch)[:16]>``: the slug keeps the path readable (``/``,
    unicode and every other character outside ``[A-Za-z0-9._-]`` fold to ``_``),
    and the digest of the FULL, unmodified name keeps two branches that fold to the
    same slug (``a/b`` vs ``a_b``) apart. The slug never contains a separator and
    never starts with a dot, so the key cannot escape its parent directory."""
    digest = hashlib.sha256(branch.encode("utf-8")).hexdigest()[:_DIGEST_LEN]
    slug = _SLUG_RE.sub("_", branch).strip("._-")[:_SLUG_MAX].strip("._-") or "branch"
    return f"{slug}-{digest}"


# base checkout path -> its git common dir, as ``git rev-parse --git-common-dir`` answered.
_COMMON_DIRS: dict[str, Path] = {}


def _git_common_dir(project_id: str) -> Path:
    """The git common dir of the project's base repository (``git rev-parse --git-common-dir``
    run in the base checkout). Remembered per base checkout path once git answered; while git
    cannot answer, the checkout's own ``.git`` (the common dir of a primary checkout) is used
    and nothing is remembered."""
    from flowgate.delivery.gate.merge import review as _gs
    base_root = _gs._base_root_of(project_id)
    if base_root is None:
        raise GitServiceError(409, "invalid_state", "base checkout is not available")
    key = str(base_root)
    known = _COMMON_DIRS.get(key)
    if known is not None and known.is_dir():
        return known
    try:
        proc = _gs._run_git(["rev-parse", "--git-common-dir"], cwd=base_root)
        out = (proc.stdout or "").strip() if proc.returncode == 0 else ""
    except Exception:  # noqa: BLE001 -- an unreadable checkout falls back to its .git path
        out = ""
    if not out:
        return base_root / ".git"
    common = (base_root / out).resolve()
    _COMMON_DIRS[key] = common
    return common


def marker_dir(project_id: str, branch: str) -> Path:
    """``<git common dir>/flowgate/merge_targets/<workspace_key>``: where ``branch``'s owner marker
    (and the detached folder of a base-target merge) lives.

    Outside ``{storage}/src`` and outside the OS temp directory; recomputable from
    (project, branch) alone after a restart."""
    root = _git_common_dir(project_id).joinpath(*MERGE_TARGETS_DIR)
    path = root / workspace_key(branch)
    # the marker folder itself is never a link: its marker and detached folder are removed through it.
    if path.is_symlink() or root.resolve() not in path.resolve().parents:
        raise GitServiceError(422, "invalid_request", "unsafe merge target workspace path")
    return path


def merge_tree_dir(project_id: str, branch: str, *, detached: bool = False) -> Path:
    """The folder a merge into ``branch`` runs in.

    An ordinary branch merges in its own source folder, ``src_root(project_name, branch)``
    (the folder is the branch's dedicated worktree, kept between merges). A base-target
    branch merge (``detached``) merges in ``DETACHED_TREE`` under :func:`marker_dir`, because
    the base branch's source folder is the shared base checkout. The folder must stay inside
    the area ``src_root`` puts branch folders in, and the shared base checkout is never
    returned. The detached folder must be a real folder directly inside the marker folder:
    a link there (or anything resolving elsewhere) is refused, so preparing and removing it
    never reaches outside the marker folder."""
    if detached:
        wdir = marker_dir(project_id, branch)
        path = wdir / DETACHED_TREE
        if path.is_symlink() or path.resolve().parent != wdir.resolve():
            raise GitServiceError(422, "invalid_request", "unsafe merge target workspace path")
        return path
    from flowgate.delivery.gate.merge import review as _gs
    project_name = _gs._project_name(project_id)
    if not project_name:
        raise GitServiceError(409, "invalid_state", "project name is not available")
    parts = branch.split("/")
    if not branch or any(part in ("", ".", "..") for part in parts):
        raise GitServiceError(422, "invalid_request", "unsafe merge target workspace path")
    path = _gs.src_root(project_name, branch)
    root = path
    for _ in parts:
        root = root.parent
    resolved = path.resolve()
    if root.resolve() not in resolved.parents:
        raise GitServiceError(422, "invalid_request", "unsafe merge target workspace path")
    base_root = _gs._base_root_of(project_id)
    if base_root is not None and resolved == base_root.resolve():
        raise GitServiceError(422, "invalid_request", "the base checkout is not a merge target workspace")
    return path


def read_owner_marker(wdir: Path) -> Optional[dict]:
    """The marker dict, ``None`` when absent, ``{"_invalid": True}`` when unreadable."""
    marker = wdir / OWNER_MARKER
    try:
        if not marker.exists():
            return None
        data = json.loads(marker.read_text(encoding="utf-8"))
    except Exception:
        return {"_invalid": True}
    return data if isinstance(data, dict) else {"_invalid": True}


def _write_owner_marker(ctx: MergeTargetContext) -> None:
    assert ctx.workspace_dir is not None
    ctx.workspace_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "merge_id": ctx.merge_id,
        "owner": ctx.owner,
        "project_id": ctx.project_id,
        "target_branch": ctx.target_branch,
        "created_at": now_iso(),
    }
    (ctx.workspace_dir / OWNER_MARKER).write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )


# ── Session record → context ─────────────────────────────────────────────────

def target_record(session: Optional[dict]) -> Optional[dict]:
    from flowgate.delivery.gate.merge import review as _gs
    # a branch_merge attempt pins its target the same way a finalize does.
    if not session or _gs.db_git.session_kind(session) not in _MERGE_REVIEW_KINDS:
        return None
    rec = _gs.db_git.session_context(session).get(TARGET_RECORD_KEY)
    if isinstance(rec, dict) and isinstance(rec.get("branch"), str) and rec.get("branch"):
        return rec
    return None


def _base_context(project_id: str, base_branch: str, **extra) -> MergeTargetContext:
    from flowgate.delivery.gate.merge import review as _gs
    return MergeTargetContext(
        project_id=project_id, base_branch=base_branch, target_branch=base_branch,
        is_project_base=True, root=_gs._base_root_of(project_id), **extra,
    )


def _resolve_worktree_target_root(
    project_id: str, group_id: Optional[str], expected_branch: str
) -> Optional[Path]:
    """Resolve and validate the actual group worktree root for a worktree target.

    Fail closed (returns None) on missing group, deleted group, project mismatch,
    missing git state, unverified registration, ledger branch mismatch, missing directory,
    or git metadata mismatch. Never fall back to base or managed workspace.
    """
    if not group_id or not expected_branch:
        return None
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.workspace.project.repository import groups as db_groups

    try:
        group_rec = db_groups.get_by_id(group_id)
        if group_rec is None or group_rec.get("deleted_at") is not None:
            return None
        if group_rec.get("project_id") != project_id:
            return None
        state = _gs.db_git.get_state(group_id)
        if state is None or state.get("project_id") != project_id:
            return None
        if not state.get("worktree_registered"):
            return None
        if (state.get("branch") or "").strip() != expected_branch:
            return None
        project_name = _gs._project_name(project_id)
        if not project_name:
            return None
        wt_path = _gs.src_root(project_name, expected_branch)
        if wt_path is None or not wt_path.exists() or not wt_path.is_dir():
            return None
        base_root = _gs._base_root_of(project_id)
        if base_root is None or not base_root.exists():
            return None
        from flowgate.delivery.gate.merge.branches.catalog import _validate_worktree_git_metadata
        _validate_worktree_git_metadata(base_root, wt_path, expected_branch)
        return wt_path.resolve()
    except Exception:
        _log.warning("failed to resolve worktree target root for group %s", group_id, exc_info=True)
        return None


def resolve_session_target(session: dict) -> MergeTargetContext:
    """THE target of one merge session (the single source of truth after start).

    Legacy fallback: no record → the project base and its shared checkout.
    the project comes from the session's owner — a branch_merge row has no group."""
    from flowgate.delivery.gate.merge import review as _gs
    project_id = _gs._session_project(session)
    cfg = _gs.db_git.get_config(project_id) or {}
    base_branch = project_base_branch(cfg)
    merge_id = int(session["merge_id"]) if session.get("merge_id") is not None else None
    rec = target_record(session)
    if rec is None:
        return _base_context(project_id, base_branch, merge_id=merge_id, legacy=True)
    branch = rec["branch"]
    target_kind = rec.get("target_kind") or "branch"
    target_group_id = rec.get("target_group_id")
    managed_workspace = bool(rec.get("managed_workspace", target_kind == "branch" and not rec.get("is_project_base")))
    common = {
        "merge_id": merge_id,
        "owner": rec.get("owner"),
        "lock_holder": rec.get("lock_holder"),
        "started_at": rec.get("started_at"),
        "target_kind": target_kind,
        "target_group_id": target_group_id,
        "managed_workspace": managed_workspace,
    }
    if rec.get("is_project_base"):
        if branch == base_branch:
            return _base_context(project_id, base_branch, **common)
        # The base setting changed after this attempt started: keep the checkout the
        # attempt actually ran in instead of following the new setting.
        project_name = _gs._project_name(project_id)
        root = _gs.src_root(project_name, branch) if project_name else None
        return MergeTargetContext(
            project_id=project_id, base_branch=branch, target_branch=branch,
            is_project_base=True, root=root, **common,
        )
    if target_kind == "worktree":
        root = _resolve_worktree_target_root(project_id, target_group_id, branch)
        return MergeTargetContext(
            project_id=project_id, base_branch=rec.get("base_branch") or base_branch,
            target_branch=branch, is_project_base=False, root=root,
            workspace_dir=None, workspace_key=None, **common,
        )
    # a base-target branch merge ran in the detached folder, never in the branch's source folder.
    detached = bool(rec.get("detached") or rec.get("target_is_base"))
    return MergeTargetContext(
        project_id=project_id, base_branch=rec.get("base_branch") or base_branch,
        target_branch=branch, is_project_base=False,
        root=merge_tree_dir(project_id, branch, detached=detached),
        workspace_dir=marker_dir(project_id, branch), workspace_key=workspace_key(branch), **common,
    )


def session_merge_root(session: dict) -> tuple[Optional[Path], bool]:
    """``(root, is_base)`` where this merge session's merge state lives.

    A legacy row takes exactly the pre-the earlier implementation route (``_base_root_of``) so recovery
    of old sessions does not even read anything new."""
    from flowgate.delivery.gate.merge import review as _gs
    if target_record(session) is None:
        return _gs._base_root_of(_gs._project_of_group(session["group_id"])), True
    target = resolve_session_target(session)
    return target.root, target.is_project_base


def resolve_merge_id_target(merge_id: int) -> Optional[MergeTargetContext]:
    from flowgate.delivery.gate.merge import review as _gs
    session = _gs.db_git.get_session(int(merge_id))
    return resolve_session_target(session) if session else None


# inside one check card candidate computation (``_compute_snapshot``) every listed name's
# ``inspect_workspace`` (and the base slot check) asked for the same open attempts, re-reading every open session of
# the server once per candidate under the view's one CHECK_TARGET_BUDGET_SEC budget. There the first read is kept
# for the rest of that computation (project -> attempts). Outside it -- saving, confirming, running, every merge
# path -- each call still reads the sessions afresh. A failed read is not kept.
_attempts_memo: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar(
    "flowgate_check_target_open_attempts", default=None)


def open_merge_attempts(project_id: str) -> list[dict]:
    """Every open merge attempt of the project (any phase, any target): group finalize
    merges and — the earlier implementation — ordinary branch merges, so a workspace/target claim or a
    branch-delete guard sees both owners."""
    memo = _attempts_memo.get()
    if memo is None:
        return _read_open_merge_attempts(project_id)
    if project_id not in memo:
        memo[project_id] = _traced_read("attempts", _read_open_merge_attempts, project_id)
    return list(memo[project_id])


def _read_open_merge_attempts(project_id: str) -> list[dict]:
    from flowgate.delivery.gate.merge import review as _gs
    out: list[dict] = []
    for session in _gs.db_git.list_open_sessions():
        try:
            if _gs.db_git.session_kind(session) not in _MERGE_REVIEW_KINDS:
                continue
            if _gs._session_project(session) != project_id:
                continue
        except Exception:
            continue
        out.append(session)
    return out


def attempt_phase(session: dict, *, at_boot: bool = False) -> str:
    """Tell an in-flight attempt from a stopped one from a real conflict session.

    open + conflict files (or a review state)       → conflict
    open + no files + its job not terminal          → in_progress
    open + no files + job terminal / gone / no job  → interrupted

    A legacy row (no target record) was only ever written on a conflict, so it
    keeps meaning exactly that.

    unit 6b: a final approval's attempt names ``job:{job_id}``. That job owns
    the attempt's recovery for as long as it is not terminal — it settles the attempt
    itself, under its own W/B and R, when it resumes (``approval_publish``) — so it
    reads as in progress, at boot too. Only a terminal (or vanished) job hands the
    attempt to the sweep/startup recovery. Unit 9c: every attempt runner is a job now
    (approval, manual finalize, branch merge); an attempt naming any other holder was
    left by the old project mutex, which no longer exists, so nothing can be running
    it. ``at_boot`` no longer changes the answer and is kept for the callers."""
    from flowgate.delivery.gate.merge import review as _gs
    rec = target_record(session)
    if rec is None:
        return PHASE_CONFLICT
    context = _gs.db_git.session_context(session)
    if context.get(ATTEMPT_STATE_KEY) == ATTEMPT_CONFLICT or context.get("review_state"):
        return PHASE_CONFLICT
    if _gs.db_git.session_files(int(session["merge_id"])):
        return PHASE_CONFLICT
    if _job_owns_attempt(rec.get("lock_holder")):
        return PHASE_IN_PROGRESS
    return PHASE_INTERRUPTED


JOB_HOLDER_PREFIX = "job:"


def _job_owns_attempt(lock_holder: Optional[str]) -> Optional[bool]:
    """None: not a job holder. True: the job is not terminal (or cannot be read — never
    take an attempt away from a job on a failed read). False: terminal or gone."""
    if not lock_holder or not str(lock_holder).startswith(JOB_HOLDER_PREFIX):
        return None
    from flowgate.infra.db import operation_job as db_jobs
    from flowgate.infra.db import request_cache as _request_cache
    try:
        _request_cache.invalidate()
        job = db_jobs.get_job(str(lock_holder)[len(JOB_HOLDER_PREFIX):])
    except Exception:
        _log.warning("attempt job probe failed for %s", lock_holder, exc_info=True)
        return True
    return bool(job) and job.get("status") not in db_jobs.TERMINAL_STATUSES


def holds_base_checkout(session: dict) -> bool:
    """Whether this open session owns the shared base checkout's merge state.

    A non-base target never touches the base checkout — but that does not make it
    harmless: it owns its own target's managed workspace and blocks every other attempt
    into that target (``inspect_workspace`` → ``merge_target_busy``, the earlier implementation).
    This predicate answers only the base-checkout question. A base attempt that has not
    produced a conflict is either running under the project lock (the lock already
    serializes it) or interrupted (startup/TTL recovery closes it) — neither is a
    conflict the base gate should report."""
    from flowgate.delivery.gate.merge import review as _gs
    if _gs.db_git.session_kind(session) not in _MERGE_REVIEW_KINDS:
        return True
    rec = target_record(session)
    if rec is None:
        return True
    if not rec.get("is_project_base"):
        return False
    return attempt_phase(session) == PHASE_CONFLICT


# ── Validation / ownership ───────────────────────────────────────────────────

def _target_error(status: int, code: str, message: str, branch: str, **details) -> GitServiceError:
    return GitServiceError(status, code, message, details={"target_branch": branch, **details})


def validate_target_branch(project_id: str, base_root: Optional[Path], branch: str) -> None:
    """Server-side allow-list for a non-base target (never trusts a UI filter)."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.delivery.gate.merge.branches.catalog import internal_slot_owner
    if base_root is None or not (base_root / ".git").exists():
        raise GitServiceError(409, "invalid_state", "base checkout is not available")
    if branch.startswith("-") or branch == "HEAD":
        raise _target_error(422, "merge_target_invalid", "invalid target branch", branch)
    if not _gs._ref_exists(base_root, f"refs/heads/{branch}"):
        if _gs._ref_exists(base_root, f"refs/remotes/origin/{branch}"):
            raise _target_error(
                409, "merge_target_remote_only",
                "a remote-only branch cannot be a finalize target", branch,
            )
        raise _target_error(404, "merge_target_not_found", "target branch was not found", branch)
    # Internal slot = an ACTUAL registered group worktree branch (ledger), never a
    # name pattern.
    owner = internal_slot_owner(project_id, branch)
    if owner is not None:
        raise _target_error(
            409, "merge_target_internal_slot",
            "a registered group worktree branch cannot be a finalize target", branch,
            connected_group_id=owner.get("group_id"),
        )


def inspect_workspace(project_id: str, branch: str) -> tuple[str, dict]:
    """``(verdict, details)`` for the managed workspace of ``branch``.

    free     — no open attempt claims it and no marker is on disk (a tree without a
               marker is the branch's idle dedicated worktree, reused by the next attempt)
    stale    — only a marker/tree left behind by a CLOSED attempt whose record
               names the same owner (safe for the next attempt to reclaim)
    busy     — exactly one open attempt claims it and the marker agrees
    mismatch — anything else (two claims, claim without matching marker, marker
               of an unknown/other owner, unreadable marker): fail closed
    """
    from flowgate.delivery.gate.merge import review as _gs
    wdir = marker_dir(project_id, branch)
    claims = []
    for session in open_merge_attempts(project_id):
        rec = target_record(session)
        if rec and not rec.get("is_project_base") and rec.get("managed_workspace", True) and rec.get("branch") == branch:
            claims.append((session, rec))
    marker = read_owner_marker(wdir)
    if claims:
        session, rec = claims[0]
        details = {
            "blocking_group_id": session.get("group_id"),
            "merge_id": session.get("merge_id"),
            "started_at": rec.get("started_at"),
        }
        if _is_branch_merge_session(session):
            # the claim is an ordinary branch merge, not a group's finalize.
            details["blocking_owner_type"] = _gs.db_git.OWNER_BRANCH_MERGE
            details["source_branch"] = rec.get("source_branch")
        details.update(_blocker_details(project_id, session, rec, details))
        if (
            len(claims) == 1 and marker and not marker.get("_invalid")
            and str(marker.get("merge_id")) == str(session.get("merge_id"))
            and marker.get("owner") == rec.get("owner")
        ):
            return "busy", details
        return "mismatch", {**details, "reason": "owner_marker_mismatch"}
    if marker is None:
        return "free", {}
    if marker.get("_invalid"):
        return "mismatch", {"reason": "owner_marker_unreadable"}
    try:
        prior = _gs.db_git.get_session(int(marker.get("merge_id")))
    except Exception:
        prior = None
    prior_rec = target_record(prior)
    if (
        prior is not None and prior.get("status") != "open" and prior_rec
        and prior_rec.get("owner") == marker.get("owner")
        and prior_rec.get("branch") == branch
    ):
        return "stale", {"merge_id": prior.get("merge_id")}
    return "mismatch", {"reason": "owner_marker_mismatch", "merge_id": marker.get("merge_id")}


def _blocker_details(project_id: str, session: dict, rec: dict, details: dict) -> dict:
    """what the refused caller needs to find the blocker: its owner type,
    source, where it stands (state/review_state) and the route of its own screen.
    Best-effort: a read failure here never changes the verdict it decorates."""
    from flowgate.delivery.gate.merge import review as _gs
    merge_id = session.get("merge_id")
    group_id = session.get("group_id")
    out: dict = {"project_id": project_id, "touched_at": session.get("touched_at")}
    try:
        context = _gs.db_git.session_context(session)
        out["attempt_state"] = context.get(ATTEMPT_STATE_KEY)
        out["review_state"] = context.get("review_state")
        if details.get("blocking_owner_type") == _gs.db_git.OWNER_BRANCH_MERGE:
            from flowgate.delivery.gate.merge.branches import merge as branch_merge
            out["blocking_state"] = branch_merge.ui_state(session)
            out["route"] = f"/api/v1/projects/{project_id}/git/merge/{merge_id}"
        else:
            out["blocking_owner_type"] = _gs.db_git.OWNER_GROUP
            out["source_branch"] = (_gs.db_git.get_state(group_id) or {}).get("branch") if group_id else None
            out["blocking_state"] = context.get("review_state") or context.get(ATTEMPT_STATE_KEY)
            out["route"] = f"/api/v1/groups/{group_id}/git/merge/{merge_id}" if group_id else None
    except Exception:
        _log.warning("merge target blocker details failed for merge %s", merge_id, exc_info=True)
    return out


def _busy_message(branch: str, details: dict) -> str:
    """The owner type decides the wording — a branch merge is never called a finalize."""
    from flowgate.delivery.gate.merge import review as _gs
    merge_id = details.get("merge_id")
    if details.get("blocking_owner_type") == _gs.db_git.OWNER_BRANCH_MERGE:
        return (
            f"branch merge #{merge_id} ({details.get('source_branch') or '?'} → {branch}) "
            f"owns this target branch's workspace (state: {details.get('blocking_state') or '?'})"
        )
    return (
        f"the finalize attempt #{merge_id} of group {details.get('blocking_group_id') or '?'} "
        f"owns this target branch's workspace (state: {details.get('blocking_state') or '?'})"
    )


def _reclaim_interrupted_claim(project_id: str, merge_id) -> bool:
    """re-check a busy claim at plan time instead of waiting for the sweep.

    Only an attempt whose runner is gone without ever reaching a conflict/review
    (``PHASE_INTERRUPTED``) is settled here, through the same lock + recovery the sweep
    uses (``cleanup.recover_interrupted_claim``). A live in-progress attempt, a
    conflict/review wait, an unprovable landed merge and an owner mismatch all stay
    exactly as they are, and the caller keeps refusing (fail closed)."""
    from flowgate.delivery.gate.merge import review as _gs
    try:
        session = _gs.db_git.get_session(int(merge_id))
    except Exception:
        return False
    if session is None or session.get("status") != "open":
        return False
    try:
        if attempt_phase(session) != PHASE_INTERRUPTED:
            return False
        from flowgate.delivery.gate.merge import cleanup
        return cleanup.recover_interrupted_claim(session, project_id)
    except Exception:
        _log.warning("plan-time recovery of merge %s failed", merge_id, exc_info=True)
        return False


def raise_if_workspace_unavailable(project_id: str, branch: str) -> str:
    verdict, details = inspect_workspace(project_id, branch)
    if verdict == "busy" and _reclaim_interrupted_claim(project_id, details.get("merge_id")):
        verdict, details = inspect_workspace(project_id, branch)
    if verdict == "busy":
        raise _target_error(
            409, "merge_target_busy", _busy_message(branch, details), branch, **details,
        )
    if verdict == "mismatch":
        raise _target_error(
            409, "merge_target_owner_mismatch",
            "the target workspace owner does not match any open attempt; refusing to take it over",
            branch, **details,
        )
    return verdict


def raise_if_base_checkout_off_branch(project_id: str, base_branch: str) -> None:
    """Invariant: the shared base checkout has the project ``base_branch`` checked out.

    a base checkout switched to another branch makes a
    non-base attempt fail at ``worktree add`` (the branch is "already used") and a base
    attempt merge into the wrong branch. Read-only — one ``symbolic-ref`` — and never
    switches, stashes or resets the checkout. A base slot that is not ``checkout``
    (empty, adopt pending, base ref missing) is left to the existing base-slot guards."""
    from flowgate.delivery.gate.merge import review as _gs
    base_root = _gs._base_root_of(project_id)
    if base_root is None or not _gs.git_available():
        return
    if _gs._judge_base_slot(base_root, base_branch) != "checkout":
        return
    # The full refname less its exact ``refs/heads/`` prefix: ``--short``
    # answers ``heads/main`` once a tag ``main`` exists.
    proc = _gs._run_git(["symbolic-ref", "--quiet", "HEAD"], cwd=base_root)
    head_ref = (proc.stdout or "").strip() if proc.returncode == 0 else ""
    checked_out = head_ref[len("refs/heads/"):] if head_ref.startswith("refs/heads/") else ""
    if checked_out == base_branch:
        return
    shown = f"'{checked_out}'" if checked_out else "a detached HEAD"
    raise GitServiceError(
        409, "base_checkout_branch_mismatch",
        f"base checkout is on {shown} but the project base branch is '{base_branch}'",
        details={
            "base_branch": base_branch,
            "checked_out_branch": checked_out or None,
            "base_root": str(base_root),
        },
    )


CHECK_GIT_UNAVAILABLE = "gate_git_unavailable"
CHECK_OPTIONS_TIMEOUT = "merge_target_options_timeout"
CHECK_OPTIONS_UNAVAILABLE = "merge_target_options_unavailable"
# the candidate list is served stale-while-revalidate. An ok / empty list is served for
# CHECK_TARGET_CACHE_SEC; once older than CHECK_TARGET_REFRESH_SEC, or marked stale by ``invalidate_check_targets``,
# it is still served at once and recomputed in the background (the next read gets the new list). A pick from a list
# that has gone out of date is still refused on save / confirm / run: those judge the one name (``judge_check_target``).
CHECK_TARGET_CACHE_SEC = 1800.0
CHECK_TARGET_REFRESH_SEC = 60.0
# a timed-out view's negative snapshot (no candidates) is kept this long, without renewing its age on hits.
CHECK_TARGET_TIMEOUT_CACHE_SEC = 5.0
CHECK_TARGET_BUDGET_SEC = 3.0
# the candidate computation runs on its own thread under this budget. A request waits for it
# at most CHECK_TARGET_BUDGET_SEC (its answer is then ``timeout``), but the computation still ends and is cached, so a
# later read gets its result instead of starting over under the same 3 s and timing out again on a slow host.
CHECK_TARGET_COMPUTE_SEC = 30.0
# The Graph attempt worktree branches (``flowgate.flow.graph.run.execution.workspace.location``): internal, never a merge target.
GRAPH_ATTEMPT_BRANCH_PREFIX = "graph_attempt_"
# The candidate list's lookup status.
CHECK_STATUS_OK = "ok"
CHECK_STATUS_EMPTY = "empty"
CHECK_STATUS_GIT_UNAVAILABLE = "git_unavailable"
CHECK_STATUS_FAILED = "failed"
CHECK_STATUS_TIMEOUT = "timeout"
# A name failing on one of these is no candidate (left out of the list) and is refused when saved, confirmed or run.
# Any other failure is the judgement's own basis failing (Git, the ledger): never read as "allowed".
CHECK_TARGET_UNFIT = frozenset({
    "merge_target_invalid", "merge_target_remote_only", "merge_target_internal_slot", "merge_target_not_found",
    "merge_target_same_branch", "merge_target_incoming_work_base", "merge_target_preview_unavailable",
    "merge_target_busy", "merge_target_owner_mismatch", "base_dirty", "merge_conflict_open",
})


# ── names that moved to modules importing this one ───────────────────────────────────
#
# These modules import this one at load time, so importing them here would add an import cycle.
# ``target.<name>`` and ``from ...target import <name>`` load them on first use instead (module
# ``__getattr__``, PEP 562). A name is looked up again on every access and never copied into this module:
# ``_check_epoch`` is rebound there, and a copy here would go stale.
_LAZY_EXPORTS = {
    "target_trace": (
        "CHECK_TRACE_SLOWEST", "_check_trace", "_ms", "_error_label", "_CheckTrace", "_trace_stage",
        "_trace_error", "_traced_read", "_traced_name",
    ),
    "target_plan": (
        "fixed_target_of_group", "raise_if_retarget", "set_project_default_target", "plan_finalize_target",
        "default_target_of_group", "preview_target", "_preview_warnings", "work_base_floor",
    ),
    "target_check": (
        "CheckTargetBasis", "_git_unavailable", "check_target_basis", "_commit_of", "check_scope_floor",
        "_base_dirty", "_raise_if_base_slot_unavailable", "judge_check_target", "_plain_branch_name",
        "_slot_error", "_judge_local_target", "_inspect_traced",
    ),
    "target_view": (
        "_check_cache", "_check_inflight", "_check_running", "_check_lock", "_check_epoch", "_CheckFlight",
        "invalidate_check_targets", "reset_check_targets", "settle_check_targets", "_entry", "_verdict",
        "_log_check_trace", "_failed_snapshot", "_listed_verdict", "_spent", "_BudgetSpent",
        "_compute_snapshot", "_servable_hit", "_revalidation_due", "_start_check_flight", "_run_check_flight",
        "_check_snapshot", "_entry_of", "check_target_view",
    ),
    "target_workspace": (
        "prepare_workspace", "_remove_workspace", "release_workspace", "workspace_ownership",
        "session_workspace_ownership", "raise_if_not_workspace_owner",
    ),
    "target_attempt": (
        "open_attempt", "_update_context", "mark_conflict", "close_attempt", "close_session_attempt",
        "_return_merging_to_waiting", "record_merge_inputs", "_remember_default_target", "complete_attempt",
        "is_manual_record", "is_manual_session", "finish_manual_attempt", "_manual_result_row",
        "_latest_manual_rows", "manual_merge_results", "latest_manual_rolled_back", "manual_records_of_target",
        "mark_manual_rolled_back", "manual_merge_standing", "recorded_manual_merge", "fail_attempt",
        "check_unmerge_target", "completed_target_of_state", "merged_on_project_base",
    ),
    "target_recovery": (
        "recover_interrupted_attempt", "_recover_recovery_attempt", "_remote_contains", "fetch_origin_pruned",
        "origin_branch_contains", "_flag_manual_reconciliation", "_query_target_remote",
        "_settle_landed_merge", "_finish_landed_merge", "finish_completed_review",
    ),
}
_LAZY_OWNER = {name: module for module, names in _LAZY_EXPORTS.items() for name in names}


def __getattr__(name: str):
    module = _LAZY_OWNER.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(importlib.import_module(f"{__package__}.{module}"), name)
