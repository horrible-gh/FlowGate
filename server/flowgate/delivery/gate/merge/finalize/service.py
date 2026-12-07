"""Finalize state machine, group updates, push, and reopen operations.

Extracted from git_service.py (Appendix A).
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from flowgate.workspace.document.repository import documents as db_documents
from flowgate.infra.db.connection import get_store

from flowgate.delivery.gate.publish import approval_intent
from flowgate.infra.git.base.slot import default_base_commit_message
from flowgate.delivery.gate.merge.commit import (
    COMMIT_SUBJECT_MAX,
    _absorb_worker_edits,
    _artifact_payload,
    _merge_commit_subject,
)
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.infra.git.command import git_failure_details
from flowgate.infra.git.credentials import GitServiceError, _author_env_from_cfg
from flowgate.infra.git.refs import (
    _ahead_of_base,
    _dirty_files,
    _full_sha_matches,
    _is_ancestor,
    _rev_parse,
    _unpushed_local_merge_of,
    _untracked_files,
    _worktree_untracked_summary_for_path,
)
from flowgate.infra.git.worktree.service import worktree_branch_name

_log = logging.getLogger(__name__)

ACTION_VALUES = ("merge", "merge_only", "push", "commit_push", "commit_only", "wait")
APPROVAL_FINALIZE_ACTIONS = ("merge", "merge_only", "push", "commit_push")
FINALIZE_MAIN_CHOICES = ("merge", "merge_only", "wait")
FINALIZE_AUX_CHOICES = ("push",)


@dataclass(frozen=True)
class ApprovalFinalizeContext:
    """Unforgeable-in-HTTP capability for finalize-before-approval execution.

    0669 unit 6b (0666 D 3.7): the capability is a final_approval_publish job context,
    not a borrowed project lock. ``job_ctx`` is the job's ``job_store.JobContext``
    (its lease is what ``_validate_approval_context`` re-checks); the job already holds
    W or B plus R. ``lock_holder`` is ``job:{job_id}`` — the attempt record names it
    so ``merge_target.attempt_phase`` asks the job, not the project lock, whether the
    attempt's runner is alive. ``frozen_sha`` is what F3~F5 pinned: the merge/push
    source, re-checked against the Group branch right before Git runs. ``on_phase``
    records each publish phase (L 2.28) before the Git step it precedes.
    """

    doc_id: str
    group_id: str
    actor_user_id: str
    lock_holder: str = ""
    # the one-shot id this request would hand to a conflict session
    # so the deferred approval can be found again later. Generated per
    # final-approval REQUEST, never derived from the merge session it may create.
    approval_intent_id: str = ""
    job_ctx: Any = None
    frozen_sha: Optional[str] = None
    on_phase: Optional[Callable[..., None]] = None

    def phase(self, name: str, evidence: Optional[dict] = None) -> None:
        if self.on_phase is not None:
            self.on_phase(name, evidence or {})

# NR the earlier change — the approved v4 mockup drives the finalize
# UI from two INDEPENDENT axes (scope of application x push to remote) instead of a flat card
# list, so 6 actions fit where 4 used to. Published ADDITIVELY next to the legacy
# `choices`/`aux_choices` (which stay exactly as they were) so an older client
# keeps rendering while the axis client prefers this matrix. Display order is the
# approved one: merge → commit → wait.
FINALIZE_AXIS_SCOPES = ("merge", "commit", "none")
FINALIZE_AXIS_MATRIX = {
    "merge": {"push": "merge", "no_push": "merge_only"},
    "commit": {"push": "commit_push", "no_push": "commit_only"},
    "none": {"push": "push", "no_push": "wait"},
}

# Actions that produce a commit and therefore need a commit subject from the
# operator. `push` is deliberately absent: since the 0331 contract fix it only
# ships existing commits and 409s on a dirty worktree, so asking for a message
# there would promise a commit the server will not make.
FINALIZE_COMMIT_ACTIONS = ("merge", "merge_only", "commit_push", "commit_only")

UNMERGE_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$", re.IGNORECASE)

# RESPONSE/SSE label (not a persisted git state:
# the group_git_state.status CHECK has no such value). A wf_done group that
# produced NO work (its work branch sits at the base tip with a clean worktree —
# e.g. a pure R/CH/AC inquiry with no T) is auto-terminated: its slot is torn
# down (worktree removed, local branch force-deleted, ledger unregistered) with
# NO merge and NO push, so base never gets an empty `--no-ff` merge commit and
# origin never gets a leaked empty branch. The DB row is left status="none" +
# worktree_registered=0 (indistinguishable from an un-provisioned slot, which is
# exactly right — there is nothing to finalize); finalize/status responses report
# this label so callers can tell an auto-discard from a real merge/push.
DISCARDED_STATUS = "discarded"
NOOP_CONVERGEABLE_STATUSES = ("awaiting_choice",)

_NONE_STATE = {
    "branch": None, "base_branch": None, "status": "none", "default_action": None,
    "choices": [], "aux_choices": [], "action_axes": None,
    "ahead_count": None, "behind_count": None, "work_base_ref": None, "merge_id": None,
}

_UNTRACKED_MERGE_RE = re.compile(
    r"untracked working tree files? would be (?:overwritten|removed) by", re.I
)

_TRACKED_MERGE_RE = re.compile(
    r"local changes to the following files would be overwritten by merge", re.I
)

def _group_root_wf_done(group_id: str) -> bool:
    """True when the group's workflow root (R/B) reached final approval.

    the query itself moved to db.documents so the ai-invoke stale-card
    cleanup can ask the SAME question without importing this module's private helper.
    Kept as a name because this file calls it from three finalize paths."""
    return db_documents.group_root_wf_done(group_id)


def _groups_root_wf_done(group_ids: list[str]) -> set[str]:
    """Batch form of _group_root_wf_done: one IN query
    instead of one probe per group. project_git_status ran the per-group probe
    inside its slot loop — 8 groups × 2 client calls = 12 of the 68 queries in
    the the requirement screen-load log, growing linearly with group count."""
    return db_documents.groups_root_wf_done(group_ids)


def _group_ac_doc_id(group_id: str) -> Optional[str]:
    """Newest AC (final-approval) doc id of the group, or None. Never raises —
    the field is advisory navigation state for the header [open] button
    ."""
    try:
        row = get_store()._fetch_one(
            "SELECT doc_id FROM documents "
            "WHERE group_id = ? AND type_code = 'AC' AND status != 'archived' "
            "ORDER BY doc_id DESC",
            [group_id],
        )
        return row["doc_id"] if row else None
    except Exception:
        _log.warning("ac_doc_id lookup failed for %s", group_id, exc_info=True)
        return None


def _group_ac_doc_ids(group_ids: list[str]) -> dict[str, str]:
    """Batch form of _group_ac_doc_id. MAX(doc_id) per
    group ≡ the single version's ORDER BY doc_id DESC first row. Same advisory
    never-raise contract: on failure every pending row simply carries no
    ac_doc_id and the [open] button falls back to the R root."""
    if not group_ids:
        return {}
    try:
        placeholders = ", ".join("?" for _ in group_ids)
        rows = get_store()._fetch_all(
            "SELECT group_id, MAX(doc_id) AS doc_id FROM documents "
            f"WHERE group_id IN ({placeholders}) AND type_code = 'AC' "
            "AND status != 'archived' GROUP BY group_id",
            list(group_ids),
        )
        return {r["group_id"]: r["doc_id"] for r in rows if r.get("doc_id")}
    except Exception:
        _log.warning("ac_doc_id batch lookup failed", exc_info=True)
        return {}


def _group_has_changes(
    cfg: dict, state: dict, project_name: Optional[str], group_id: Optional[str] = None
) -> Optional[bool]:
    """Whether a group's work branch carries real, mergeable work.

    True  — commits ahead of the base branch, OR any uncommitted / untracked edit
            in the worktree (finalize's `add -A` absorb would turn these into a
            commit, so they count as work).
    False — nothing to merge/push. Either measured (branch at the base tip with a
            pristine worktree) or proven by ABSENCE: no branch was ever assigned,
            or a healthy base checkout cannot even name the branch AND no worktree
            directory exists — leaving nowhere a source change could be hiding.
    None  — divergence genuinely cannot be measured: git is off, the project's own
            base checkout is missing/broken, or the branch is uncountable while a
            worktree directory that could still be holding work is on disk. The
            caller must then keep the conservative awaiting_choice gate — never
            discard on doubt.

    (revision 3 rejection): "Git cannot determine whether changes exist"
    must not be treated as "changes exist". Absence used to fold into the
    blanket ``None``, which parked phantom slots — no branch at all, or a ledger
    row naming a branch whose ref and worktree are both already gone — in the
    finalize gate with nothing to finalize. Those two are now answers. Everything
    that is merely *unreadable* still answers ``None``.
    """
    from flowgate.delivery.gate.merge import review as _gs
    if not project_name or not _gs.git_available():
        return None
    branch = (state.get("branch") or "").strip()
    if not branch:
        # No branch was ever assigned: a source change has no branch to live on
        # and no worktree to live in. Proven empty, not unknown.
        return False
    wt_path = _gs.src_root(project_name, branch)
    base_branch = (cfg.get("base_branch") or "main").strip() or "main"
    base_root = _gs.src_root(project_name, base_branch)
    if not (base_root / ".git").exists():
        # The project's own checkout is missing: git cannot be consulted about
        # ANYTHING here, not even whether the branch exists. Still unknown.
        return None
    work_base_ref = (
        _gs.resolve_group_work_base_ref(_gs._project_of_group(group_id), group_id, config=cfg)
        if group_id else base_branch
    )
    source_ref = _gs._worktree_start_point(base_root, work_base_ref or base_branch)
    ahead = _ahead_of_base(base_root, source_ref, branch)
    if ahead is None:
        # A working base checkout that still cannot count this branch means the
        # ref is absent or unreadable. With no worktree directory either, the
        # group has nowhere left to hold work — that is "nothing", not "unknown"
        # (the shape the earlier change's reviewer actually hit: a ledger row
        # naming a branch whose ref and directory were both already gone).
        return None if wt_path.is_dir() else False
    if ahead > 0:
        return True
    # merged into LOCAL base but never pushed is unfinished work,
    # not "nothing" — auto-discarding it here would tear the slot down unpushed.
    if (work_base_ref or base_branch) == base_branch and _unpushed_local_merge_of(
        base_root, base_branch, branch,
    ) is not None:
        return True
    # ahead == 0: no committed work. Uncommitted/untracked worktree edits still
    # count (a merge/push would absorb them), so inspect the worktree too.
    if wt_path.is_dir():
        return bool(_gs._dirty(wt_path))
    return False


def _auto_discard_group(project_id: str, group_id: str) -> str:
    """Tear down a PROVEN no-work group's slot without any merge or push. Reuses
    `_cleanup_group_slot(force_discard=True)` (worktree remove --force → prune →
    branch -D → unregister); with ahead_count==0 the force-deleted local branch
    holds no unique commit, so nothing is lost, and origin is never touched.

    Best-effort: if the Group's G is busy the group is left `none` (its
    badge stays hidden — a no-work group is not "pending" — and the next status
    query retries the discard). Never raises. Returns the label the caller should
    treat the group as having: DISCARDED_STATUS on success, "none" when the lock
    was busy (the DB status stays "none" either way — see the constant)."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.git.locks import manager as locks
    from flowgate.infra.git.worktree.service import _slot_lock, _slot_unlock
    # unit 9b: the Group's G instead of the project mutex (a no-work slot never
    # touches origin, so no R). No wait: never block a status GET / an approval on a
    # busy lock — retry opportunistically on the next transition query instead. A
    # context of its own, since a caller may already hold other domains.
    try:
        lock_ctx, held, _refused = _slot_lock(project_id, group_id, mode=locks.NO_WAIT,
                                              fresh=True)
    except Exception:
        _log.warning("no-work discard lock failed for %s", group_id, exc_info=True)
        return "none"
    if held is None:
        return "none"
    try:
        cleaned = _gs._cleanup_group_slot(project_id, group_id, force_discard=True)
    finally:
        _slot_unlock(lock_ctx, held)
    if not cleaned:
        # Cleanup could not complete (e.g. worktree remove blocked) — leave the
        # slot registered so a later query retries rather than orphaning it.
        return "none"
    # Slot unregistered; clear any pending badge and nudge the explorer to re-fetch
    # the group dropdown (mirrors cleanup_disposed_group's post-cleanup emit).
    _gs._emit_pending_changed(project_id, group_id, "none")
    return DISCARDED_STATUS


def _decide_pending_transition(
    project_id: str, cfg: dict, state: dict, group_id: str
) -> str:
    """Resolve a wf_done group out of `none` into its real status.

    A group with actual work (or whose divergence cannot be proven empty) enters
    `awaiting_choice` — the finalize gate, exactly as before. A PROVEN no-work
    group is auto-discarded instead (no merge, no push). Returns the status the
    caller should treat the group as having: "awaiting_choice", "discarded", or
    "none" (no-work but the discard lock was busy — retry later). Never raises the
    git error out to the caller."""
    from flowgate.delivery.gate.merge import review as _gs
    project_name = _gs._project_name(project_id)
    if _group_has_changes(cfg, state, project_name, group_id) is False:
        return _gs._auto_discard_group(project_id, group_id)
    # Had changes, or divergence unmeasurable → preserve the original safe gate.
    _gs._set_status(group_id, "awaiting_choice")
    return "awaiting_choice"


def realize_wf_done_transition(group_id: str) -> None:
    """Eagerly realize the lazy none→awaiting_choice transition at final-approval
    time. The lazy design only realizes on the NEXT
    status query, so a plain AC approval emitted no git_pending_changed and the
    header badge stayed stale until a reload. Called from the approval paths
    right after the workflow root flips to wf_done; never raises — a git hiccup
    must not disturb the approval that already stood."""
    from flowgate.delivery.gate.merge import review as _gs
    try:
        project_id = _gs._project_of_group(group_id)
        cfg = _gs.db_git.get_config(project_id)
        state = _gs.db_git.get_state(group_id)
        if (
            cfg is None or not cfg.get("enabled")
            or state is None or not state.get("worktree_registered")
        ):
            return
        if (state.get("status") or "none") == "none" and _gs._group_root_wf_done(group_id):
            # a no-work group is discarded (no merge/push) rather than
            # parked in awaiting_choice; a real group still gets the finalize gate.
            _gs._decide_pending_transition(project_id, cfg, state, group_id)
    except Exception:
        _log.warning(
            "wf_done git transition realization failed for %s", group_id, exc_info=True
        )


def _resolve_pending_noop(
    project_id: str, cfg: dict, state: dict, group_id: str, status: str
) -> str:
    """Converge an ALREADY-pending slot that turns out to have nothing to merge.

    `_decide_pending_transition` only guards the
    none→awaiting_choice *transition*, so a slot that entered the gate before that
    guard existed (or entered it while divergence was briefly unmeasurable) keeps
    showing a finalize gate forever with nothing to finalize: the reviewer's
    "there is nothing to merge, but the document still shows a merge section". The emptiness proof and the
    teardown are exactly the ones the regression already blessed for the transition —
    this only widens *when* they are applied, from "on entry" to "whenever the gate
    would be shown".

    Only `awaiting_choice` is eligible — see NOOP_CONVERGEABLE_STATUSES for why
    `waiting`, `conflict` and the terminal statuses are not.

    Returns the status the caller should treat the slot as having: the original
    `status` when it has (or might have) work, DISCARDED_STATUS after teardown, or
    "none" when the emptiness was proven but the discard lock was busy (the panel
    hides either way; the next query retries the teardown).
    """
    from flowgate.delivery.gate.merge import review as _gs
    if status not in NOOP_CONVERGEABLE_STATUSES:
        return status
    if _gs._group_has_changes(cfg, state, _gs._project_name(project_id), group_id) is not False:
        return status
    return _gs._auto_discard_group(project_id, group_id)


def group_finalize_is_noop(group_id: str) -> bool:
    """True when this group provably has NOTHING to merge or push.

    one server-side answer to "nothing to merge"
    that every finalize surface reads, so the approval toast, the Git panel
    auto-open, the AC approval dialog's choice block and the document's Git card
    can never disagree with each other (forbids the client re-deriving it).

    Conservative by construction: anything that might still carry work — a live
    conflict/merge session, a terminal slot that really did merge, an unmeasurable
    divergence with a worktree still on disk, or an unexpected failure — answers
    False, which preserves the existing actionable warning.

    A project with git off (or no project at all) also answers False, keeping the
    D contract that such a ride-along reports ``{ok: false}`` intact: a
    git_action cannot reach a git-inactive group in the first place
    (``precheck_approve_git_action`` refuses it with 422 before the approval runs),
    so quieting it here would only weaken a guard nothing legitimate depends on.
    """
    from flowgate.delivery.gate.merge import review as _gs
    try:
        project_id = _gs._project_of_group(group_id)
        if not project_id:
            return False
        cfg = _gs.db_git.get_config(project_id)
        if cfg is None or not cfg.get("enabled"):
            return False
        state = _gs.db_git.get_state(group_id)
        if state is None:
            return True
        status = (state.get("status") or "none")
        if status in ("conflict", "merging", "merged", "pushed"):
            # A real git operation is live or already ran — never quiet.
            return False
        # `worktree_registered=0` is NOT proof the slot is empty (this document's
        # revision 5 rejection): db_git.unregister_worktree() only flips the flag —
        # it never clears `branch` — so a slot torn down by the no-work auto-discard
        # race (or by cleanup running ahead of a stale caller) can still name a
        # branch whose on-disk worktree carries real, undeclared edits. Probe
        # `_group_has_changes` exactly as the registered path does instead of
        # trusting the flag alone; only a proven-empty (or never-assigned) branch
        # answers quiet, and an unmeasurable divergence still keeps the warning.
        return _gs._group_has_changes(cfg, state, _gs._project_name(project_id), group_id) is False
    except Exception:
        _log.warning("finalize no-op probe failed for %s", group_id, exc_info=True)
        return False


def approval_git_in_flight(group_id: str) -> Optional[bool]:
    """Whether a final approval of THIS group is still running its Git right now.

    : the approval orchestrator holds the
    project Git lock as ``approval:<AC doc id>:<uuid>`` from before Git starts until
    after the approval transaction has committed (slot cleanup runs after the
    release), and AC doc ids start with their group id. A browser whose approve
    request timed out reads this to tell "the server is still working" from "the
    server finished/failed" before it lets anyone press approve again. Reads the
    lock row only; never waits on it.

    Returns ``None`` — never ``False`` — when the lock row itself could not be
    read: a failed probe is not evidence that no approval is running, and the
    caller must keep the approve button locked until a probe actually succeeds
    and reports ``False``.

    unit 6b: an approval is now a final_approval_publish job, so "in flight"
    is the Group's freeze claim (F1 until the approval commits or the freeze is
    released) or a live job of this Group that has not reached F1 yet. Unit 9c
    dropped the old ``approval:`` lock-row check with the project mutex itself.
    """
    from flowgate.infra.db import operation_job as db_jobs
    from flowgate.infra.db import request_cache as _request_cache
    try:
        _request_cache.invalidate()
        if db_jobs.get_group_freeze_claim(group_id) is not None:
            return True
        return bool(db_jobs.active_jobs_of_group(group_id, "final_approval_publish"))
    except Exception:
        _log.warning("approval lock probe failed for %s", group_id, exc_info=True)
        return None


def approval_job_of_group(group_id: str) -> Optional[dict]:
    """the Group's live final approval job as the screen reads it —
    ``approval_publish.job_view`` (``stage``: freezing / freeze_wait / pending / blocked /
    running / retry_wait / recovery_required) plus ``blocker`` (``blocker_of``). None when
    no approval job is waiting or running, i.e. the last one (if any) is terminal. A failed
    read is None too: ``approval_in_flight`` beside it keeps the "unknown" answer."""
    from flowgate.delivery.gate.publish import approval as approval_publish
    try:
        return approval_publish.approval_job_state(group_id)
    except Exception:
        _log.warning("approval job lookup failed for %s", group_id, exc_info=True)
        return None


def get_finalize_state(group_id: str, *, preview_ac: bool = False) -> dict:
    out = _finalize_state(group_id, preview_ac=preview_ac)
    out["state"]["approval_in_flight"] = approval_git_in_flight(group_id)
    out["state"]["approval_job"] = approval_job_of_group(group_id)
    return out


def _finalize_state(group_id: str, *, preview_ac: bool = False) -> dict:
    from flowgate.delivery.gate.merge import review as _gs
    project_id = _gs._project_of_group(group_id)
    cfg = _gs.db_git.get_config(project_id)
    state = _gs.db_git.get_state(group_id)
    if cfg is None or not cfg.get("enabled") or state is None:
        return {"ok": True, "state": {
            "group_id": group_id, **_NONE_STATE, "base_remote_behind_count": None,
        }}

    persisted_status = state.get("status") or "none"
    stored_clean_retry = approval_intent.clean_retry_of_state(state)
    retry_status = (stored_clean_retry or {}).get("terminal_status")
    retry_matches_state = (
        retry_status in {"merged", "pushed"} and retry_status == persisted_status
    ) or (
        retry_status in {"discarded", "archived", "stashed"}
        and persisted_status == "none"
    )
    clean_retry = stored_clean_retry if retry_matches_state else None
    status = retry_status if clean_retry is not None else persisted_status
    if (
        not state.get("worktree_registered")
        and persisted_status not in _gs.CLEANUP_STATUSES
        and clean_retry is None
    ):
        return {"ok": True, "state": {
            "group_id": group_id, **_NONE_STATE, "base_remote_behind_count": None,
        }}
    # Lazy none→awaiting_choice transition: the workflow module never
    # calls into git; the first state query after wf_done realizes the transition.
    # a proven no-work group is auto-discarded here instead of being
    # gated — it has nothing to finalize, so report it as the empty NONE state.
    if status == "none" and _gs._group_root_wf_done(group_id):
        status = _gs._decide_pending_transition(project_id, cfg, state, group_id)
        if status != "awaiting_choice":
            # discarded (torn down, no merge/push) or none (discard lock busy —
            # retry next query): either way there is no finalize gate to show.
            return {"ok": True, "state": {
                "group_id": group_id, **_NONE_STATE, "base_remote_behind_count": None,
            }}
    # an ALREADY-pending slot with nothing to merge must lose the
    # gate too, not just a slot entering it now ("the document still shows a merge section").
    elif _gs._resolve_pending_noop(project_id, cfg, state, group_id, status) != status:
        return {"ok": True, "state": {
            "group_id": group_id, **_NONE_STATE, "base_remote_behind_count": None,
        }}

    base_branch = (cfg.get("base_branch") or "main").strip() or "main"
    work_base_ref = _gs.resolve_group_work_base_ref(project_id, group_id, config=cfg) or base_branch
    branch = state.get("branch")
    ahead = behind = None
    project_name = _gs._project_name(project_id)
    base_remote_behind = None
    if project_name and _gs.git_available():
        base_root = _gs.src_root(project_name, base_branch)
        _base_remote_ahead, base_remote_behind = _gs._base_ahead_behind(base_root, work_base_ref)
        if (base_root / ".git").exists():
            source_ref = _gs._worktree_start_point(base_root, work_base_ref)
            if source_ref.startswith("origin/"):
                base_remote_behind = 0
            proc = _gs._run_git(
                ["rev-list", "--left-right", "--count", f"{source_ref}...{branch}"],
                cwd=base_root,
            )
            if proc.returncode == 0:
                m = re.match(r"^\s*(\d+)\s+(\d+)\s*$", proc.stdout or "")
                if m:
                    behind, ahead = int(m.group(1)), int(m.group(2))

    # Display status for response: may differ from persisted status for preview_ac.
    # At this point, if status is 'none', the root must be wf_in_progress
    # (else lines 2336-2343 would have transitioned it when root is wf_done).
    # When preview_ac=True and status=='none', show a preliminary awaiting_choice
    # for the AC approval dialog.
    display_status = status
    if status == "none" and preview_ac:
        # but only when the group actually has something to
        # finalize. Faking the gate unconditionally is what put a merge/push
        # choice block into the AC approval dialog of a group with no work at all
        # ("there is nothing to merge, but the merge dialog still appears"), and then rode that stale
        # choice into an approval whose finalize could only fail: by the time it
        # ran, the approval's own no-work auto-discard had already unregistered
        # the slot, so the operator got "Git integration is not active" as a
        # warning toast plus an auto-opened Git panel.
        if _gs._group_has_changes(cfg, state, project_name, group_id) is not False:
            display_status = "awaiting_choice"

    # Suggested commit message: only meaningful
    # while the group awaits a commit-producing choice; null otherwise.
    if display_status in ("awaiting_choice", "waiting"):
        subject, source = _gs.resolve_commit_message(group_id)
        commit_message: Optional[dict] = {"suggested": subject, "source": source}
    else:
        commit_message = None

    actionable = display_status in ("awaiting_choice", "waiting")
    open_session = _gs.db_git.get_open_session_by_group(group_id)
    group_update_merge_id = (
        open_session.get("merge_id")
        if open_session is not None
        and _gs.db_git.session_kind(open_session) == _gs.db_git.SESSION_KIND_GROUP_UPDATE
        else None
    )
    # 0481 D0006 §6.4 / L0007 §2.11: the finalize panel's own "승인 대기" entry
    # badge needs to tell a still-resolving conflict (review_state is None/absent)
    # apart from one already sitting in resolved_pending_review/re_review/
    # applying/reconciling — this endpoint is the only state poll GitFinalizePanel
    # makes, so the review gate's phase has to ride along with it rather than
    # forcing a second round-trip to GET .../review just to render a badge.
    review_state = None
    reconciliation_kind = None
    conflict_kind = None
    if display_status == "conflict" and state.get("merge_id") is not None:
        try:
            merge_session = _gs.db_git.get_session(int(state["merge_id"]))
        except Exception:
            merge_session = None
        if merge_session is not None and _gs.db_git.session_kind(merge_session) == _gs.db_git.SESSION_KIND_MERGE:
            merge_context = _gs.db_git.session_context(merge_session)
            review_state = merge_context.get("review_state")
            reconciliation_kind = merge_context.get("reconciliation_kind")
        elif merge_session is not None and _gs.db_git.session_kind(merge_session) in _gs.db_git.TR_SESSION_KINDS:
            # a resolved TR conflict waits on the same review screen, so it
            # is published in the same vocabulary (its own context keeps 'resolved').
            conflict_kind = _gs.db_git.session_kind(merge_session)
            if _gs.db_git.session_context(merge_session).get("review_state") == _gs.TR_CONFLICT_REVIEW_RESOLVED:
                review_state = _gs.REVIEW_STATE_PENDING
    # the ledger's merge_id now also points at a COMPLETED attempt (a
    # merged group keeps its attempt so the real target survives a restart). The
    # response keeps its old meaning — a merge_id is only published while it names
    # an actionable conflict session — and the target rides along separately.
    ledger_merge_id = state.get("merge_id") if status == "conflict" else None
    recovery_view = None
    if state.get("merge_id"):
        from flowgate.delivery.gate.merge.finalize import recovery
        recovery_row = _gs.db_git.get_session(int(state["merge_id"]))
        if recovery.supported(recovery_row):
            recovery_context = _gs.db_git.session_context(recovery_row)
            if recovery.needed(recovery_context) or recovery.has_preservation(recovery_context):
                recovery_view = recovery.projection(recovery_row)
                if not recovery_view['approval']['approved'] and recovery_row.get('status') != 'aborted':
                    ledger_merge_id = state['merge_id']
    finalize_target = None
    try:
        if status == "conflict":
            pinned = merge_target.fixed_target_of_group(group_id)
            finalize_target = pinned.public() if pinned is not None else None
        elif status == "merged":
            done = merge_target.completed_target_of_state(state)
            finalize_target = done.public() if done is not None else None
    except Exception:
        _log.warning("finalize target lookup failed for %s", group_id, exc_info=True)
    return {"ok": True, "state": {
        "group_id": group_id,
        "branch": branch,
        "base_branch": base_branch,
        "work_base_ref": work_base_ref,
        # an omitted finalize target means the work base. The UI shows
        # the recorded floor and warns before a non-base merge_only it cannot unmerge.
        "default_target": work_base_ref,
        "default_target_unmerge_supported": work_base_ref == base_branch,
        **_work_base_view(group_id, state),
        "status": display_status,
        "default_action": cfg.get("default_finalize_action") or "wait",
        "choices": list(FINALIZE_MAIN_CHOICES if actionable else ()),
        "aux_choices": list(FINALIZE_AUX_CHOICES if actionable else ()),
        # Additive: the axis client renders from this and
        # ignores choices/aux_choices; a client that does not know the key falls
        # back to the legacy card list untouched above.
        "action_axes": {
            "scopes": list(FINALIZE_AXIS_SCOPES),
            "matrix": {k: dict(v) for k, v in FINALIZE_AXIS_MATRIX.items()},
            "commit_actions": list(FINALIZE_COMMIT_ACTIONS),
        } if actionable else None,
        "ahead_count": ahead,
        "behind_count": behind,
        # Local-ref-only measurement: state polling never fetches the network.
        "base_remote_behind_count": base_remote_behind,
        "merge_id": group_update_merge_id or ledger_merge_id,
        "merge_commit": (clean_retry or {}).get("merge_commit") or state.get("merge_commit"),
        "review_state": review_state,
        "recovery": recovery_view,
        "reconciliation_kind": reconciliation_kind,
        # (additive): tr_revert / tr_reapply when the conflict is a TR one.
        "conflict_kind": conflict_kind,
        # the coupling marker. True means this
        # group's Git is finishing a final approval that is still waiting, so no
        # surface may offer a NEW finalize — only "go resolve the conflict". The
        # same fact the finalize() guard above rejects on, so the screen and the
        # server never disagree about it.
        "final_approval_bound": approval_intent.group_is_final_approval_bound(group_id),
        # A11/B8: terminal Git with an unconsumed intent is approval-only retry.
        "approval_pending": (
            display_status in approval_intent.CLEAN_TERMINAL_STATUSES
            and (clean_retry is not None or approval_intent.find_intent_session(group_id)[1] is not None)
        ),
        # Additive: the attempt's pinned target (conflict) or the
        # completed attempt's actual target (merged); null for legacy/no attempt.
        "finalize_target": finalize_target,
        "commit_message": commit_message,
        # True only for the display-only pre-approval preview;
        # the persisted status is still 'none'. Advisory for the FE.
        "preview": preview_ac,
    }}


def _work_base_view(group_id: str, state: dict) -> dict:
    from flowgate.delivery.gate.merge import review as _gs
    try:
        view = _gs.describe_group_work_base(state)
    except Exception:
        _log.warning("work base view failed for %s", group_id, exc_info=True)
        return {}
    return {key: view.get(key) for key in (
        "work_base_sha", "work_base_sync_sha", "work_base_state", "work_base_reason",
    )}


def _finalize_context(group_id: str) -> tuple[dict, dict, str, Path, Path]:
    """(cfg, state, project_id, base_root, wt_path) with the entry guards applied."""
    from flowgate.delivery.gate.merge import review as _gs
    project_id = _gs._project_of_group(group_id)
    cfg = _gs.db_git.get_config(project_id)
    state = _gs.db_git.get_state(group_id)
    if cfg is None or not cfg.get("enabled") or state is None or not state.get("worktree_registered"):
        raise GitServiceError(
            409, "invalid_state", f"Git integration is not active for group '{group_id}'"
        )
    project_name = _gs._project_name(project_id)
    if not project_name:
        raise GitServiceError(404, "not_found", f"project '{project_id}' not found")
    base_branch = (cfg.get("base_branch") or "main").strip() or "main"
    base_root = _gs.src_root(project_name, base_branch)
    wt_path = _gs.src_root(project_name, state["branch"])
    return cfg, state, project_id, base_root, wt_path


def _guard_group_update_ai_idle(group_id: str) -> None:
    """Do not absorb or merge a worktree owned by a live AI run or valid lease."""
    from flowgate.ai.invoke.repository import group_ai_leases
    from flowgate.ai.invoke import service as ai_invoke_service

    if ai_invoke_service.has_active_run(group_id):
        raise GitServiceError(409, "run_already_active", "an AI run is active for this group")
    if group_ai_leases.get_active(group_id) is not None:
        raise GitServiceError(409, "group_lease_active", "an AI lease is active for this group")


def _group_lock(project_id: str, group_id: str, holder_kind: str):
    """unit 9a (D "group update from base / untracked recover"): the Group's G
    instead of the project mutex, through the Group freeze guard (L 2.10) — a frozen
    Group's source is not merged into or cleaned. Returns (ctx, lock_key); a refusal is
    the old git_busy 409 with the lock manager's reason and blocker. Nothing is queued."""
    from flowgate.infra.git.locks import manager as locks
    ctx = locks.current_context() or locks.new_context("req")
    o = locks.acquire("G", project_id, group_id=group_id, holder_kind=holder_kind, ctx=ctx)
    if o.ok and not o.reentrant:
        o = locks._guard_group_admission(ctx, o.lock_key, project_id, group_id, o)
    if not o.ok:
        raise GitServiceError(409, "git_busy", "another git operation is in progress",
                              details=locks.outcome_details(o))
    return ctx, o.lock_key


def _group_unlock(ctx, lock_key: str) -> None:
    from flowgate.infra.git.locks import manager as locks
    if ctx.find_held(lock_key) is not None:
        locks.release(ctx, lock_key)


def _domains_held(ctx, project_id: str, domains: tuple) -> list:
    """B / R on ``ctx`` in L 2.4 order for one step; the held keys, for ``_domains_release``.
    A refusal releases what was taken and raises the old git_busy 409."""
    from flowgate.infra.git.locks import manager as locks
    held: list = []
    for domain in domains:
        o = locks.acquire(domain, project_id, ctx=ctx,
                          holder_kind="publish" if domain == "R" else "base_mutation")
        if not o.ok:
            _domains_release(ctx, held)
            raise GitServiceError(409, "git_busy", "another git operation is in progress",
                                  details=locks.outcome_details(o))
        held.append(o.lock_key)
    return held


def _domains_release(ctx, held: list) -> None:
    from flowgate.infra.git.locks import manager as locks
    for key in reversed(held):
        if ctx.find_held(key) is not None:
            locks.release(ctx, key)


def update_from_base(group_id: str, *, require_clean: bool = False, reconstruct: bool = False, before_update=None) -> dict:
    """Explicit-only refresh from the group's effective work base."""
    from flowgate.delivery.gate.merge import review as _gs
    _gs.guard_group_branch_merge_free(group_id)
    cfg, state, project_id, base_root, wt_path = _gs._finalize_context(group_id)
    if _gs.db_git.get_open_session_by_group(group_id) is not None:
        raise GitServiceError(409, "invalid_state", "resolve or abort the current group update first")
    _guard_group_update_ai_idle(group_id)
    _gs.guard_base_free(project_id)
    if not _gs.git_available():
        raise GitServiceError(500, "git_unavailable", "git binary not found on server")
    # unit 9a: G for the whole update; B and R only around the base fetch below.
    lock_ctx, lock_key = _group_lock(project_id, group_id, "group_update")
    try:
        _gs.guard_group_branch_merge_free(group_id)
        _guard_group_update_ai_idle(group_id)
        from flowgate.ai.invoke.repository import group_ai_leases
        from flowgate.ai.invoke import service as ai_invoke_service

        # AI admission uses this same atomic group lease. Hold it across the
        # worktree mutation, so an AI start after the idle probe cannot pass.
        lease_run_id = f"group-update:{uuid.uuid4()}"
        lease = group_ai_leases.acquire(
            group_id=group_id, project_id=project_id, run_id=lease_run_id,
            chain_id=None, action_scope="group_update", worker_identity=None,
        )
        if lease is None or lease.get("run_id") != lease_run_id:
            raise GitServiceError(409, "group_lease_active", "an AI lease is active for this group")
        try:
            activated = group_ai_leases.activate(
                group_id, lease_run_id, None, "group_update", None,
                group_ai_leases.ACTIVE_HEARTBEAT_TTL_SEC,
            )
            if activated is None:
                raise GitServiceError(409, "group_lease_active", "group update lease was lost")
            if ai_invoke_service.has_active_run(group_id):
                raise GitServiceError(409, "run_already_active", "an AI run is active for this group")
            return _update_from_base_locked(group_id, cfg, state, project_id, base_root, wt_path,
                                            lock_ctx=lock_ctx, require_clean=require_clean, reconstruct=reconstruct, before_update=before_update)
        finally:
            group_ai_leases.release(group_id, lease_run_id, reason="group_update_finished")
    finally:
        _group_unlock(lock_ctx, lock_key)


def _update_from_base_locked(group_id, cfg, state, project_id, base_root, wt_path,
                             *, lock_ctx=None, require_clean=False, reconstruct=False, before_update=None) -> dict:
    """Run the existing update while the Group's G and group lease are held. The base
    checkout's part (gate, dirty check, fetch, fast-forward, start point) runs under B
    and R on ``lock_ctx`` (0669 unit 9a), released before the Group merge."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.git.locks import manager as locks
    if lock_ctx is None:
        lock_ctx = locks.current_context() or locks.new_context("req")
    if require_clean and _gs._dirty(wt_path, include_untracked=True):
        raise GitServiceError(409, "uncommitted_changes", "commit changes before updating the worktree")
    base_held = _domains_held(lock_ctx, project_id, ("B", "R"))
    try:
        _gs.guard_base_free(project_id)
        if _gs._dirty(base_root, include_untracked=False):
            raise GitServiceError(
                409, "base_dirty", "base checkout has local modifications",
                details={"files": _dirty_files(base_root, include_untracked=False)},
            )
        base_branch = (cfg.get("base_branch") or "main").strip() or "main"
        work_base_ref = _gs.resolve_group_work_base_ref(project_id, group_id, config=cfg) or base_branch
        username = cfg.get("username")
        secret = _gs._load_secret_for(cfg) or ""
        # the operator-facing "update from
        # base" action is exactly the surface that must reflect a repo_url change.
        _gs.ensure_origin_matches_config(base_root, (cfg.get("repo_url") or "").strip())
        proc = _gs._run_git(
            ["fetch", "origin"], cwd=base_root, timeout=_gs.GIT_NET_TIMEOUT_SEC,
            username=username, secret=secret,
        )
        if proc.returncode != 0:
            # flowgate.v02test.0128: _run_git already retried a passing failure; say why the last
            # try failed (timeout / network / auth / ...) so the screen can name it.
            raise _command_error(proc, "fetch")
        if work_base_ref == base_branch and _gs._ref_exists(base_root, f"refs/remotes/origin/{base_branch}"):
            proc = _gs._run_git(["merge", "--ff-only", f"origin/{base_branch}"], cwd=base_root)
            if proc.returncode != 0:
                ahead, _behind = _gs._base_ahead_behind(base_root, base_branch)
                if ahead is not None and ahead > 0:
                    raise GitServiceError(
                        500, "base_diverged",
                        "base checkout has local-only commits and cannot fast-forward",
                    )
                raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_gs._last_line(proc.stderr))

        source_ref = _gs._worktree_start_point(base_root, work_base_ref)
    finally:
        _domains_release(lock_ctx, base_held)
    # an unverified floor is confirmed by an
    # administrator first, and the source must still contain the current floor
    # (a reset/rewritten work base would move the floor backwards).  The merge
    # then uses the exact SHA that gets recorded, not the moving ref name.
    from flowgate.infra.git.base import scope as scope_base
    try:
        pinned = scope_base.guard_update_source(
            project_id, group_id, wt_path, source_ref=source_ref, config=cfg,
        )
    except GitServiceError as exc:
        # Nothing to absorb is never an error: a Flow whose floor is not usable yet
        # answers no_change when its HEAD already contains the source (no merge, no
        # floor write), so a run's 받아오기 does not stop on a record it does not need.
        if reconstruct or exc.code not in (scope_base.ERR_UNVERIFIED, scope_base.ERR_DIVERGED):
            raise
        source_sha = scope_base.rev_commit(wt_path, source_ref)
        try:
            contained = bool(source_sha) and scope_base.is_ancestor(wt_path, source_sha, "HEAD")
        except scope_base.FloorCheckFailed:
            contained = False
        if not contained:
            raise
        return {"ok": True, "result": {
            "status": "no_change", "branch": state.get("branch"),
            "source_ref": source_ref, "source_sha": source_sha,
            "result_head": scope_base.rev_commit(wt_path, "HEAD"),
            "floor_unusable": exc.code,
        }}
    source_sha = pinned["source_sha"]
    floor_before = pinned["floor_sha"]
    if reconstruct:
        from flowgate.delivery.gate.merge.finalize import reconstruct as rebuild
        return rebuild.apply(group_id, project_id, wt_path, cfg, state, pinned)
    if not require_clean:
        _absorb_worker_edits(
            wt_path, f"chore: preserve {group_id} work before base update",
            _author_env_from_cfg(cfg),
        )
    before = _gs._run_git(["rev-parse", "HEAD"], cwd=wt_path)
    if before_update is not None:
        before_update({"head": (before.stdout or "").strip(), "source_sha": source_sha,
                       "source_ref": source_ref, "floor_before": floor_before})
    # flowgate.v02test.0068: zdiff3, like the finalize merge. Without the base block the update
    # conflict had no "both sides changed" evidence at all: the one-side-dropped check never ran on
    # it and the resolver could not see what each side had changed.
    proc = _gs._run_git(
        [*_gs._GIT_IDENT, "-c", "merge.conflictStyle=zdiff3",
         "merge", "--no-ff", source_sha, "-m",
         f"Merge base '{work_base_ref}' into '{state['branch']}'"],
        cwd=wt_path, author_env=_author_env_from_cfg(cfg),
    )
    if proc.returncode != 0:
        untracked_blockers = _untracked_merge_blockers(proc.stderr)
        tracked_blockers = _tracked_merge_blockers(proc.stderr)
        if untracked_blockers is not None or tracked_blockers is not None:
            _gs._abort_merge(wt_path)
            blockers = (untracked_blockers or []) + (tracked_blockers or [])
            raise GitServiceError(
                409, "group_untracked_conflict",
                "group update is blocked by local worktree files",
                details={
                    "group_id": group_id, "files": blockers, "scope": "group",
                    "untracked_files": untracked_blockers or [],
                    "tracked_files": tracked_blockers or [],
                },
            )
        # the old undefined probe name is gone; refs._unmerged_paths is the same probe.
        conflicts = _gs._unmerged_paths(wt_path)
        if conflicts:
            merge_id = _gs.db_git.create_session(
                group_id, conflicts, kind=_gs.db_git.SESSION_KIND_GROUP_UPDATE,
                context={"prev_status": state.get("status") or "none",
                         "branch": state.get("branch"),
                         # recorded only when the resolution commits.
                         "source_ref": source_ref, "source_sha": source_sha,
                         "floor_before": floor_before},
            )
            # F161-2: conflict kinds + line-ending-only separation; nothing left -> committed now,
            # so the run does not wait on the session. A failed commit undoes the merge, closes
            # the session as aborted and raises here (the Git run gets the error, never a
            # "conflict" whose files are all resolved).
            from flowgate.delivery.gate.merge.conflict import settle_new_update_session
            eol, committed = settle_new_update_session(group_id, merge_id, wt_path, cfg)
            if committed is not None:
                return {"ok": True, "result": {
                    "status": "updated", "branch": state.get("branch"),
                    "source_ref": source_ref, "source_sha": source_sha,
                    "result_head": committed.get("result_head"),
                    "merge_id": merge_id, "eol_only_paths": eol.get("eol_only") or [],
                }}
            # flowgate.v02test.0068: an update conflict is announced like a merge conflict, so the
            # open Git tab reads the conflict card at once instead of on the next tab switch.
            _gs._emit("git_merge_conflict", project_id, group_id, {
                "project": project_id, "group_id": group_id,
                "merge_id": merge_id, "conflict_count": len(conflicts), "kind": "group_update",
            })
            return {"ok": True, "result": {
                "status": "conflict", "merge_id": merge_id,
                "conflict_files": conflicts,
                "source_ref": source_ref, "source_sha": source_sha,
            }}
        _gs._abort_merge(wt_path)
        raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_gs._last_line(proc.stderr))
    after = _gs._run_git(["rev-parse", "HEAD"], cwd=wt_path)
    before_sha = (before.stdout or "").strip()
    changed = before_sha != (after.stdout or "").strip()
    try:
        recorded = scope_base.record_update(
            project_id, group_id, wt_path, source_ref=source_ref, source_sha=source_sha,
            floor_before=floor_before, path="clean" if changed else "no_change", config=cfg,
        )
    except Exception:
        # An update is never reported successful with a floor that does not match
        # it: undo this merge (the preserve commit above stays) and fail.
        if changed and before_sha:
            _gs._run_git(["reset", "--hard", before_sha], cwd=wt_path)
        raise
    return {"ok": True, "result": {
        "status": "updated" if changed else "no_change",
        "branch": state.get("branch"),
        "source_ref": source_ref, "source_sha": source_sha,
        "result_head": recorded["result_head"],
    }}


def group_update_untracked_recover(
    group_id: str, files: list[str], action: str, message: Optional[str] = None
) -> dict:
    """Recover only paths that currently block base->group update in the group worktree."""
    from flowgate.delivery.gate.merge import review as _gs
    cfg, _state, project_id, base_root, wt_path = _gs._finalize_context(group_id)
    cleaned: list[str] = []
    for raw in files or []:
        path = str(raw or "").strip().replace("\\", "/")
        if not path or path.startswith("/") or re.match(r"^[A-Za-z]:", path) or ".." in path.split("/"):
            raise GitServiceError(422, "invalid_request", f"invalid path: {raw!r}")
        if path not in cleaned:
            cleaned.append(path)
    if not cleaned:
        raise GitServiceError(422, "invalid_request", "files must name at least one path")
    if action not in {"commit", "revert", "remove"}:
        raise GitServiceError(422, "invalid_request", "invalid recovery action")
    if not _gs.git_available():
        raise GitServiceError(500, "git_unavailable", "git binary not found on server")
    # unit 9a: the probe and the recovery touch only the Group worktree — G.
    lock_ctx, lock_key = _group_lock(project_id, group_id, "group_update")
    try:
        if _gs.db_git.get_open_session_by_group(group_id) is not None:
            raise GitServiceError(409, "invalid_state", "resolve or abort the current group update first")
        # (W6): classify blockers against the SAME source
        # the real update merges -- the group's work base start point -- not the
        # project base.
        base_branch = (cfg.get("base_branch") or "main").strip() or "main"
        work_base_ref = (
            _gs.resolve_group_work_base_ref(project_id, group_id, config=cfg) or base_branch
        )
        probe_ref = _gs._worktree_start_point(base_root, work_base_ref)
        probe = _gs._run_git(["merge", "--no-commit", "--no-ff", probe_ref], cwd=wt_path)
        untracked_blockers = _untracked_merge_blockers(probe.stderr) or []
        tracked_blockers = _tracked_merge_blockers(probe.stderr) or []
        blockers = tracked_blockers if action == "revert" else untracked_blockers
        # The probe is classification-only. Whether it stopped on a blocker,
        # entered conflicts, or produced a clean no-commit merge, restore HEAD
        # before applying the explicitly requested recovery.
        _gs._abort_merge(wt_path)
        unknown = [path for path in cleaned if path not in blockers]
        if unknown:
            raise GitServiceError(
                422, "invalid_request", "paths are not current group-update blockers",
                details={"files": unknown, "allowed": blockers, "scope": "group"},
            )
        if action == "commit":
            proc = _gs._run_git(["add", "--", *cleaned], cwd=wt_path)
            if proc.returncode == 0:
                subject = _gs.normalize_subject(message) or default_base_commit_message(cleaned)
                proc = _gs._run_git(
                    [*_gs._GIT_IDENT, "commit", "-m", subject], cwd=wt_path,
                    author_env=_author_env_from_cfg(cfg),
                )
        elif action == "revert":
            proc = _gs._run_git(["checkout", "HEAD", "--", *cleaned], cwd=wt_path)
        else:
            current = set(_untracked_files(wt_path, limit=0))
            if any(path not in current for path in cleaned):
                raise GitServiceError(422, "invalid_request", "remove accepts untracked files only")
            proc = _gs._run_git(["clean", "-f", "-q", "--", *cleaned], cwd=wt_path)
        if proc.returncode != 0:
            raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_gs._last_line(proc.stderr))
        return {"ok": True, "result": {
            "action": action, "files": cleaned, "scope": "group",
            "remaining_untracked": _untracked_files(wt_path),
        }}
    finally:
        _group_unlock(lock_ctx, lock_key)


def _validate_approval_context(
    context: ApprovalFinalizeContext,
    group_id: str,
    project_id: str,
) -> dict:
    """Revalidate the document capability and the job lease (0669 unit 6b: the
    capability is the final_approval_publish job's running lease, which replaced the
    borrowed project mutex)."""
    doc = db_documents.get_by_id(context.doc_id)
    root = db_documents.get_by_id((doc or {}).get("target_id") or "")
    if (
        context.group_id != group_id
        or doc is None
        or doc.get("group_id") != group_id
        or str(doc.get("type_code") or "").upper() != "AC"
        or doc.get("doc_review_status") != "pending_review"
        or root is None
        or root.get("group_id") != group_id
        or str(root.get("type_code") or "").upper() not in {"R", "B"}
        or root.get("doc_review_status") != "wf_in_progress"
        or not _approval_job_lease_live(context)
    ):
        raise GitServiceError(
            409, "invalid_state", "approval finalize context is no longer valid"
        )
    return doc


def _approval_job_lease_live(context: ApprovalFinalizeContext) -> bool:
    """The job is still running under this very lease (fresh read, never the cache)."""
    from flowgate.infra.db import operation_job as db_jobs
    from flowgate.infra.db import request_cache as _request_cache
    job_ctx = context.job_ctx
    if job_ctx is None or getattr(job_ctx, "lease_lost", True):
        return False
    _request_cache.invalidate()
    job = db_jobs.get_job(job_ctx.job_id)
    return bool(
        job
        and job.get("lease_token") == job_ctx.lease_token
        and job.get("status") == "running"
        and job.get("group_id") == context.group_id
    )


def _frozen_mismatch(branch: str, observed: Optional[str], frozen: str) -> GitServiceError:
    return GitServiceError(
        409, "frozen_source_mismatch",
        "the group branch moved after the approval froze it; approve again",
        details={"branch": branch, "observed": observed, "frozen_sha": frozen},
    )


def _check_frozen_source(context: ApprovalFinalizeContext, wt_path: Path, branch: str) -> None:
    """L 2.28: right before an approval publishes, the Group branch must still be the
    frozen SHA (the freeze claim keeps it there; anything else is permanent)."""
    if not context.frozen_sha:
        return
    observed = _rev_parse(wt_path, f"refs/heads/{branch}")
    if observed != context.frozen_sha:
        raise _frozen_mismatch(branch, observed, context.frozen_sha)


def _terminal_retry_result(state: dict, action: str) -> dict:
    status = state.get("status") or "none"
    return {
        "ok": True,
        "result": {
            "action": action,
            "status": status,
            "merge_commit": state.get("merge_commit"),
            "pushed": status == "pushed" or (status == "merged" and action == "merge"),
            "merge_id": None,
            "conflict_files": [],
            "terminal_retry": True,
        },
    }


@dataclass(frozen=True)
class ExecuteOptions:
    """How ``_finalize_execute`` runs (0066 D#1 §3-6(6)). The defaults are finalize's
    own behavior; only the manual merge job changes them."""

    snapshot_conversations: bool = True
    absorb: bool = True
    # "work_base": the no-work check counts from the group's work base (finalize);
    # "target": from the local target branch the merge lands on (manual merge).
    no_work_basis: str = "work_base"
    # "discard": slot cleanup + ``discarded`` (finalize); "refuse": 409 nothing_to_merge.
    no_work: str = "discard"
    recheck_after_sync: bool = False
    origin: Optional[str] = None
    # Unpushed-merge recovery records its own completed attempt row (§3-6(7-1)).
    record_recovery: bool = False
    # "cleanup": ledger ``merged`` + slot cleanup (finalize); "keep": slot kept, ``none``.
    on_success: str = "cleanup"


DEFAULT_EXECUTE = ExecuteOptions()
MANUAL_MERGE_EXECUTE = ExecuteOptions(
    snapshot_conversations=False, absorb=False, no_work_basis="target", no_work="refuse",
    recheck_after_sync=True, origin=merge_target.ORIGIN_MANUAL_MERGE, record_recovery=True,
    on_success="keep",
)


def finalize(
    group_id: str,
    action: Optional[str],
    commit_message: Optional[str] = None,
    *,
    approval_context: Optional[ApprovalFinalizeContext] = None,
    target_branch: Optional[str] = None,
    job_holder: Optional[str] = None,
) -> dict:
    """Group finalize. ``target_branch`` names the local branch a merge
    lands on; omitted → the project base (unchanged legacy behavior) or, while an
    attempt is open, that attempt's pinned target. ``approval_context`` (0555) is the
    final approval's capability: since 0669 unit 6b a final_approval_publish job that
    already holds W/B and R (no project lock is taken here) and whose frozen SHA is
    what gets merged or pushed. Without it, since 0669 unit 9a the request hands the
    Git part to a base_publish job (``finalize_publish``), which calls back with
    ``job_holder`` (internal: ``job:{job_id}``, the job already holding G, W/B and R)."""
    from flowgate.delivery.gate.merge import review as _gs
    _gs.guard_group_branch_merge_free(group_id)
    cfg, state, project_id, base_root, wt_path = _gs._finalize_context(group_id)
    if approval_context is not None:
        _validate_approval_context(approval_context, group_id, project_id)
    open_session = _gs.db_git.get_open_session_by_group(group_id)
    if (open_session is not None
            and _gs.db_git.session_kind(open_session) == _gs.db_git.SESSION_KIND_GROUP_UPDATE):
        raise GitServiceError(409, "invalid_state", "resolve or abort the group update first")
    action = action or cfg.get("default_finalize_action") or "wait"
    if action not in ACTION_VALUES:
        raise GitServiceError(422, "invalid_request", f"invalid action: {action!r}")
    # Git work already coupled to a waiting final
    # approval is not something a second surface may restart. The screen hides the
    # control; this is the same fact enforced on the request, so hiding it is not
    # the only thing standing between a stale tab and a duplicate finalize. The
    # approval's own continuation carries the capability and is exempt.
    if approval_context is None and approval_intent.group_is_final_approval_bound(group_id):
        raise GitServiceError(
            409, "final_approval_bound",
            "this group's git finalize belongs to a final approval that is waiting "
            "for the conflict review to finish",
        )
    requested_target = merge_target.normalize_requested_target(target_branch)
    # Retarget contract: checked before every state guard so an open
    # conflict/review attempt reports its pinned target instead of a bare 409.
    pinned_target = merge_target.raise_if_retarget(group_id, requested_target)
    if (
        requested_target is not None
        and action not in merge_target.MERGE_ACTIONS
        and requested_target != merge_target.project_base_branch(cfg)
    ):
        raise GitServiceError(
            422, "merge_target_requires_merge",
            "a finalize target other than the base branch applies to merge actions only",
            details={"target_branch": requested_target, "action": action},
        )

    # Confirmed commit subject: normalize+validate
    # BEFORE any state transition or lock acquisition (422 has no side effects). A
    # blank/omitted value means the unmanned path — resolve it just before use.
    provided_subject = _gs.normalize_subject(commit_message)
    if len(provided_subject) > COMMIT_SUBJECT_MAX:
        raise GitServiceError(
            422, "invalid_request",
            "commit_message must be a single line of at most 200 characters.",
        )

    # Public finalize remains admitted only after wf_done.  The internal approval
    # capability is the sole exception: it permits the pending AC to run Git under
    # the locks its publish job already holds (0669 unit 6b).
    status = (state.get("status") or "none")
    if approval_context is not None and action not in APPROVAL_FINALIZE_ACTIONS:
        raise GitServiceError(
            422, "invalid_request",
            "final approval requires a terminal Git action",
        )
    root_wf_done = (
        _gs._group_root_wf_done(group_id)
        if approval_context is None and status in ("none", "awaiting_choice", "waiting")
        else False
    )
    if approval_context is None and status == "none" and root_wf_done:
        _gs._set_status(group_id, "awaiting_choice")
        status = "awaiting_choice"
    if approval_context is not None and approval_intent.clean_retry_of_state(state) is not None:
        raise GitServiceError(
            409, "approval_retry_pending",
            "terminal Git already belongs to an approval-only retry; resend without git_action",
        )
    if status in ("merged", "pushed"):
        if approval_context is not None:
            return _terminal_retry_result(state, action)
        raise GitServiceError(409, "invalid_state", "already finalized")
    if status == "conflict":
        raise GitServiceError(
            409, "invalid_state", "resolve or abort the merge first",
            details=pinned_target.public() if pinned_target is not None else None,
        )
    if status == "merging":
        raise GitServiceError(
            409, "git_busy",
            f"Another git operation is in progress for project '{project_id}' (try again shortly)",
        )
    allowed_statuses = (
        ("none", "awaiting_choice", "waiting")
        if approval_context is not None
        else ("awaiting_choice", "waiting")
    )
    if status not in allowed_statuses:
        raise GitServiceError(409, "invalid_state", f"finalize not available in state '{status}'")
    if approval_context is None and not root_wf_done:
        raise GitServiceError(
            409,
            "invalid_state",
            "final workflow approval is required before Git finalize",
        )

    if action == "wait":
        _gs._set_status(group_id, "waiting")
        return _finalize_result(group_id, project_id, "wait", "waiting")

    return _finalize_execute(
        group_id, action, commit_message, target_branch,
        cfg=cfg, state=state, project_id=project_id, base_root=base_root, wt_path=wt_path,
        requested_target=requested_target, provided_subject=provided_subject,
        approval_context=approval_context, job_holder=job_holder,
    )


def _finalize_execute(
    group_id: str,
    action: str,
    commit_message: Optional[str],
    target_branch: Optional[str],
    *,
    cfg: dict,
    state: dict,
    project_id: str,
    base_root: Path,
    wt_path: Path,
    requested_target: Optional[str],
    provided_subject: str = "",
    approval_context: Optional[ApprovalFinalizeContext] = None,
    job_holder: Optional[str] = None,
    options: Optional["ExecuteOptions"] = None,
) -> dict:
    """finalize's body after its gates (moved out unchanged).

    ``options`` is None for finalize itself and for every legacy caller: that is the
    exact pre-0066 behavior. The manual merge job (``manual_merge``) passes
    ``MANUAL_MERGE_EXECUTE`` after its own admission (§3-6(6))."""
    from flowgate.delivery.gate.merge import review as _gs
    opts = options or DEFAULT_EXECUTE
    # (1st check): resolve + validate the target and its workspace
    # ownership before waiting on the lock — the authoritative check repeats below.
    target: Optional[merge_target.MergeTargetContext] = None
    if action in merge_target.MERGE_ACTIONS:
        target = merge_target.plan_finalize_target(group_id, project_id, cfg, requested_target)

    # L: a merge mutates the shared base checkout — refuse while another
    # group's unresolved conflict session holds it. Checked BEFORE the lock wait
    # (cheap reject) and again after (race close, below). push never touches base.
    # a non-base target merges in its own managed workspace instead.
    if target is not None and target.is_project_base:
        _gs.guard_base_free(project_id)

    if not _gs.git_available():
        raise GitServiceError(
            500, "git_unavailable",
            "git binary not found on server (install git in the runtime image)",
        )
    # The attempt records its runner as ``job:{job_id}`` — the final approval's job
    # (0669 unit 6b) or the manual finalize's (unit 9a) — and attempt_phase asks that
    # job whether the runner is alive (asked the project lock table).
    attempt_owner = uuid.uuid4().hex
    if approval_context is None and job_holder is None:
        # unit 9a (D "ordinary finalize (non-approval)"): no project mutex. A base_publish
        # job (action finalize) takes G, then B or W for a merge, then R, and runs this
        # same function with ``job_holder``; it runs once here, and a busy domain leaves
        # it queued (git_busy + job id) for the Runner.
        from flowgate.delivery.gate.publish import finalize as finalize_publish
        return finalize_publish.request(project_id, group_id, action, commit_message, target_branch)
    holder = (
        approval_context.lock_holder
        if approval_context is not None
        else job_holder
    )
    _gs.guard_group_branch_merge_free(group_id)
    # every fetch/push this attempt may
    # issue below (unpushed-merge recovery fetch/push, the pinned-attempt merge
    # fetch, the work-branch push) shares this one repository's `origin` — sync
    # it once, up front, before any of them run.
    _gs.ensure_origin_matches_config(base_root, (cfg.get("repo_url") or "").strip())
    if action in merge_target.MERGE_ACTIONS:
        # (2nd check — the real guard): re-resolve the target,
        # re-validate the branch and re-read workspace ownership now that the
        # project lock is ours; a stale UI candidate or a racing attempt stops here.
        target = merge_target.plan_finalize_target(
            group_id, project_id, cfg, requested_target,
        )
        if target.is_project_base:
            # 2nd gate: a conflict session may have opened while we waited on the
            # lock (conflict no longer holds it — 0205 §2.1), so re-check now.
            _gs.guard_base_free(project_id)
    branch = state["branch"]
    base_branch = (cfg.get("base_branch") or "main").strip() or "main"
    username = cfg.get("username")
    secret = _gs._load_secret_for(cfg) or ""
    author_env = _author_env_from_cfg(cfg)   # configured commit author
    resolved_subject: Optional[str] = None
    # proposal 1: paths the absorb commit refused to swallow. Reported on every
    # exit path below — a silently-dropped list is what let 261 files through.
    excluded_artifacts: list[str] = []
    staged_new_file_count = 0

    def finalize_subject() -> str:
        nonlocal resolved_subject
        if resolved_subject is None:
            resolved_subject = provided_subject or _gs.resolve_commit_message(group_id)[0]
        return resolved_subject

    def record_clean_approval_retry(status: str, merge_commit: Optional[str]) -> None:
        if approval_context is None or not approval_context.approval_intent_id:
            return
        intent = approval_intent.build_intent(
            approval_intent_id=approval_context.approval_intent_id,
            group_id=group_id,
            ac_doc_id=approval_context.doc_id,
            requested_by=approval_context.actor_user_id,
            git_action=action,
        )
        approval_intent.record_clean_retry(
            group_id=group_id,
            intent=intent,
            terminal_status=status,
            merge_commit=merge_commit,
        )

    def finish_merged(
        merge_commit: Optional[str], wants_push: bool,
        attempt: Optional["merge_target.MergeTargetContext"] = None,
        *, recovered: bool = False,
    ) -> dict:
        # The one terminal tail for a merge that is really in its target (and,
        # for `merge`, really on origin): a merge this request made, one it only
        # proved after a lost command result, or one an earlier request left
        # unpushed. Cleanup stays here, after the push.
        # a pinned attempt stays as history and the ledger
        # points at it, so the real target survives a restart. Ledger FIRST: a
        # crash between the two leaves an OPEN attempt that recovery reconciles
        # from its merge inputs — never a closed attempt with the group stuck.
        ledger_merge_id = attempt.merge_id if attempt is not None else None
        target_branch = attempt.target_branch if attempt is not None else base_branch
        # A retry can merge cleanly after its held base advances, so no new
        # conflict session exists to consume the old checkpoint by merge_id.
        # The target is proven merged (and pushed when requested) at this point.
        _gs.db_git.consume_active_resolution_checkpoint(project_id, group_id)
        if opts.on_success == "keep":
            # : a manual merge is not the group's completion. The
            # ledger goes back to ``none`` first, then the attempt row becomes the
            # merge history E10/E11 read; the slot, work branch and floor stay.
            assert attempt is not None
            merge_sha = _rev_parse(base_root, merge_commit) if merge_commit else None
            merge_target.finish_manual_attempt(
                attempt, merge_commit=merge_commit, merge_commit_sha=merge_sha,
                pushed=wants_push, recovered=recovered,
            )
            return {
                "ok": True,
                "result": {
                    "action": action, "status": "merged", "group_status": "none",
                    "worktree_kept": True, "merge_commit": merge_commit,
                    "merge_commit_sha": merge_sha, "pushed": wants_push,
                    "recovered": recovered, "merge_id": attempt.merge_id,
                    "conflict_files": [], "target_branch": target_branch,
                    "unmerge_supported": False,
                    **_artifact_payload(excluded_artifacts, staged_new_file_count),
                },
            }
        if approval_context is not None:
            record_clean_approval_retry("merged", merge_commit)
            if ledger_merge_id is not None:
                # The retry snapshot write above leaves merge_id empty; point
                # the ledger at the attempt without touching that snapshot.
                _gs.db_git.set_status(
                    group_id, "merged", merge_id=ledger_merge_id, merge_commit=merge_commit,
                )
        else:
            _gs._set_status(
                group_id, "merged", merge_id=ledger_merge_id, merge_commit=merge_commit,
            )
        if attempt is not None:
            merge_target.complete_attempt(attempt, merge_commit=merge_commit, pushed=wants_push)
        # Approval owns cleanup/notification after its atomic DB commit.
        if approval_context is None:
            # merged content lives in the target — remove the
            # group's worktree, work branch and ledger registration best-effort.
            _gs._cleanup_group_slot(project_id, group_id)
            _gs._emit("git_finalize_done", project_id, group_id, {
                "project": project_id, "group_id": group_id,
                "action": action, "status": "merged", "merge_commit": merge_commit,
                "pushed": wants_push, "target_branch": target_branch,
                **_artifact_payload(excluded_artifacts, staged_new_file_count),
            })
        return {
            "ok": True,
            "result": {
                "action": action, "status": "merged", "merge_commit": merge_commit,
                "pushed": wants_push, "merge_id": None, "conflict_files": [],
                "target_branch": target_branch,
                # an unattended non-base merge cannot be unmerged.
                "unmerge_supported": attempt.unmerge_supported if attempt is not None else True,
                **_artifact_payload(excluded_artifacts, staged_new_file_count),
            },
        }

    if not wt_path.is_dir():
        raise GitServiceError(409, "invalid_state", "group worktree directory is missing")

    # T4: freeze this group's migrated conversations
    # into their markdown files now, before any commit/absorb below, so the file
    # that lands in the git snapshot matches the DB record of truth from this
    # point on. Skipped for a bare `push` — that action requires an already-clean
    # worktree (see the dirty check right below) and must not be newly dirtied by
    # this write; a group with pending conversation writes should use commit_push
    # instead. A write failure here is logged and never blocks finalize — the DB
    # stays authoritative regardless of whether the file update landed.
    # unit 6b: an approval already did both at freeze F2 (approval_freeze._absorb);
    # what it publishes is the frozen SHA, so nothing written to the worktree after
    # the freeze may be absorbed into it here.
    if action != "push" and approval_context is None and opts.snapshot_conversations:
        try:
            from flowgate.workspace.conversation.turns import markdown as conversation_markdown_service
            conversation_markdown_service.snapshot_group_conversations(project_id, group_id)
        except Exception:
            _log.exception("conversation markdown snapshot failed for group %s", group_id)

    # NR the earlier change: `push` sends only commits that
    # already exist — it must never fabricate one. A dirty worktree under
    # `push` is rejected (409) instead of silently absorbed, so it stays
    # distinguishable from `commit_push` (which is allowed to commit first)
    # and so uncommitted work is never lost to a bare push. merge/merge_only/
    # commit_push/commit_only all still absorb leftover worker edits first;
    # the subject is the user-confirmed message, or the resolver result on
    # the unmanned path, resolved lazily
    # so a clean worktree never triggers a translate round-trip.
    if approval_context is not None:
        _check_frozen_source(approval_context, wt_path, branch)
    elif action == "push":
        if _gs._dirty(wt_path):
            raise GitServiceError(
                409, "dirty_worktree",
                "group worktree has uncommitted changes; use commit_push to "
                "commit and push together, or archive before pushing",
                details={"files": _dirty_files(wt_path)},
            )
    elif opts.absorb and _gs._dirty(wt_path):
        # Count accepted untracked paths before staging consumes that state. The
        # classifier is shared with submission-time visibility and staging itself.
        staged_new_file_count = _worktree_untracked_summary_for_path(
            wt_path
        )["staged_new_file_count"]
        # NOT `git add -A`. See _absorb_worker_edits — the unfiltered
        # form is how 261 test-scratch files reached main inside an unrelated
        # commit, invisible to every screen that could have caught them.
        excluded_artifacts = _absorb_worker_edits(
            wt_path, finalize_subject(), author_env
        )

    # no-change short-circuit. After absorbing any worker edits,
    # if the work branch still holds NO commit beyond base there is nothing to
    # merge or push — an explicit merge/push here would only stamp an empty
    # `--no-ff` commit on base or leak an empty branch to origin. Tear the slot
    # down with no merge and no push (mirrors the auto-discard transition).
    # ahead is None when it cannot be counted → fall through to the normal
    # merge/push path (never discard on doubt).
    work_base_ref = _gs.resolve_group_work_base_ref(
        project_id, group_id, config=cfg,
    )
    source_ref = _gs._worktree_start_point(base_root, work_base_ref or base_branch)
    if opts.no_work_basis == "target" and target is not None:
        #  ②: a manual merge counts against the local target it lands on.
        source_ref = f"refs/heads/{target.target_branch}"
    ahead = _ahead_of_base(base_root, source_ref, branch)
    if ahead is None and opts.no_work == "refuse":
        # A manual merge never guesses: an empty merge commit is worse than a refusal.
        raise GitServiceError(409, "invalid_state", "commits to merge cannot be counted",
                              details={"reason": "ahead_unmeasurable"})
    # (request B): ahead == 0 also describes a
    # branch whose merge commit is already in LOCAL base but never reached
    # origin — a merge whose result an earlier request lost. That is not "no
    # work": finish it (push for `merge`), and never discard/clean the slot
    # before the push has landed.
    unpushed_merge = (
        _unpushed_local_merge_of(base_root, base_branch, branch)
        if (
            ahead == 0 and work_base_ref == base_branch
            and action in ("merge", "merge_only")
            # the recovery reads the base checkout, so it can only
            # finish a merge whose target IS the base; a non-base target keeps
            # its own attempt path.
            and target is not None and target.is_project_base
        )
        else None
    )
    if unpushed_merge is not None and opts.record_recovery:
        assert target is not None
        return _finish_unpushed_merge_recovery(
            group_id, project_id, target, action, branch, base_root, base_branch,
            unpushed_merge, holder=holder, attempt_owner=attempt_owner, origin=opts.origin,
            username=username, secret=secret, finish_merged=finish_merged,
        )
    if unpushed_merge is not None:
        _log.warning(
            "finalize %s: branch %s is already merged into local %s by %s but "
            "not pushed — finishing that merge instead of discarding",
            group_id, branch, base_branch, unpushed_merge,
        )
        wants_push = action == "merge"
        already_published = False
        if wants_push:
            proc = _gs._run_git(
                ["fetch", "origin"],
                cwd=base_root, timeout=_gs.GIT_NET_TIMEOUT_SEC, username=username, secret=secret,
            )
            if proc.returncode != 0:
                raise _command_error(proc, "fetch")
            already_published = _is_ancestor(
                base_root, unpushed_merge, f"refs/remotes/origin/{base_branch}",
            ) is True
        if wants_push and not already_published:
            push = _gs._run_git(
                ["push", "origin", base_branch],
                cwd=base_root, timeout=_gs.GIT_NET_TIMEOUT_SEC, username=username, secret=secret,
            )
            if push.returncode != 0:
                # The merge predates this request: never rewind it (that would
                # drop the only copy of the work). Keep the slot and stay
                # retryable; a later finalize finds the same merge again.
                _gs._set_status(group_id, "waiting")
                raise _command_error(push, "push", "push_rejected", "Git push was rejected")
        return finish_merged(
            _rev_parse(base_root, unpushed_merge, short=True) or unpushed_merge[:7],
            wants_push,
        )
    if ahead == 0 and opts.no_work == "refuse":
        #  ②: no attempt row, no slot cleanup, no state change.
        raise GitServiceError(409, "nothing_to_merge", "the target already contains this group's commits")
    if ahead == 0:
        # Approval-coupled no-work is only labelled here.  Slot teardown is
        # delayed until the AC/root transaction commits, so a failed approval
        # can safely prove the same no-work condition again on retry.
        if approval_context is None:
            _gs._cleanup_group_slot(project_id, group_id, force_discard=True)
            _gs._set_status(group_id, "none")
            _gs._emit("git_finalize_done", project_id, group_id, {
                "project": project_id, "group_id": group_id,
                "action": action, "status": DISCARDED_STATUS, "merge_commit": None,
                **_artifact_payload(excluded_artifacts, staged_new_file_count),
            })
        else:
            record_clean_approval_retry(DISCARDED_STATUS, None)
        return {"ok": True, "result": {
            "action": action, "status": DISCARDED_STATUS, "merge_commit": None,
            "pushed": False, "merge_id": None, "conflict_files": [],
            **_artifact_payload(excluded_artifacts, staged_new_file_count),
        }}

    # Publish the work branch to origin ONLY for a bare push. A merge lands
    # the worker's commits into base/default locally (the work branch is a
    # worktree of the same repository, reachable by the base merge without a
    # remote round-trip) and pushes only base; the intermediate work branch
    # is never published to origin on a merge.
    # B the earlier change: the user pressed no push, yet the work
    # branch appeared on the remote and default moved. Only the final merge
    # into default is intended to reach origin.
    if action in ("push", "commit_push"):
        push_src = branch
        if approval_context is not None and approval_context.frozen_sha:
            # unit 6b: push exactly the frozen SHA, recorded before the push.
            push_src = f"{approval_context.frozen_sha}:refs/heads/{branch}"
            approval_context.phase("push_started", {
                "h0": _rev_parse(wt_path, f"refs/remotes/origin/{branch}"),
                "h1": approval_context.frozen_sha, "remote_ref": f"refs/heads/{branch}",
            })
        proc = _gs._run_git(
            ["push", "origin", push_src],
            cwd=wt_path, timeout=_gs.GIT_NET_TIMEOUT_SEC, username=username, secret=secret,
        )
        if proc.returncode != 0:
            raise _command_error(proc, "push", "push_rejected", "Git push was rejected")
        if approval_context is not None:
            approval_context.phase("pushed", {"remote_head": approval_context.frozen_sha})
            record_clean_approval_retry("pushed", None)
        else:
            _gs._set_status(group_id, "pushed")
        # Approval keeps the terminal ledger and slot intact until its DB
        # transaction decides; manual finalize preserves immediate cleanup.
        if approval_context is None:
            _gs._cleanup_group_slot(project_id, group_id)
        return _finalize_result(
            group_id, project_id, action, "pushed",
            pushed=True, artifacts=excluded_artifacts,
            staged_new_file_count=staged_new_file_count,
            emit=approval_context is None,
        )

    if action == "commit_only":
        # NR §3: a local-only commit cannot be followed by terminal cleanup
        # (nothing has left the worktree) — leave the group `waiting` so
        # merge/push/archive can still be chosen for it later.
        _gs._set_status(group_id, "waiting")
        return _finalize_result(
            group_id, project_id, "commit_only", "waiting",
            artifacts=excluded_artifacts,
            staged_new_file_count=staged_new_file_count,
        )

    # action == "merge" / "merge_only"
    # the attempt record exists BEFORE any merge work — clean
    # merges included — with the target pinned in it. Every exit below either
    # completes it, turns it into the conflict session, or closes it as failed.
    assert target is not None
    attempt = merge_target.open_attempt(
        group_id, target, action, holder, attempt_owner, origin=opts.origin,
    )
    try:
        return _finalize_merge_attempt(
            group_id, project_id, cfg, attempt, action, branch, base_root,
            username=username, secret=secret, author_env=author_env,
            excluded_artifacts=excluded_artifacts,
            staged_new_file_count=staged_new_file_count,
            approval_context=approval_context,
            finish_merged=finish_merged,
            recheck_after_sync=opts.recheck_after_sync,
        )
    except BaseException as exc:
        # Only an attempt still in progress is closed as failed — one that has
        # already become a conflict session or completed is left as it is.
        merge_target.fail_attempt(attempt, _attempt_error(exc))
        raise



def _command_error(proc, stage: str, code: str = "git_error",
                   message: str = "Git command failed") -> GitServiceError:
    from flowgate.delivery.gate.merge import review as _gs
    return GitServiceError(500, code, message, details=git_failure_details(proc, stage),
                           diagnostic=_gs._last_line(proc.stderr))


def _attempt_error(exc: BaseException) -> dict:
    """The failed attempt's ``attempt_error``: code + message as before, plus the
    error's details/diagnostic when it has them."""
    error = {
        "code": getattr(exc, "code", None) or type(exc).__name__,
        "message": str(getattr(exc, "message", "") or exc)[:500],
    }
    details = getattr(exc, "details", None)
    if isinstance(details, dict) and details:
        # stored in the session context JSON: never let a non-JSON value mask ``exc``
        error["details"] = json.loads(json.dumps(details, ensure_ascii=False, default=str))
    details = error.get("details") or {}
    error["stage"] = details.get("stage") or "unknown"
    error["cause"] = details.get("cause") or "unknown"
    diagnostic = getattr(exc, "diagnostic", None)
    error["diagnostic"] = (diagnostic if isinstance(diagnostic, str) and diagnostic
                           else error["message"])[:500]
    return error


def _finish_unpushed_merge_recovery(
    group_id: str, project_id: str, target: "merge_target.MergeTargetContext", action: str,
    branch: str, base_root: Path, base_branch: str, merge_commit: str, *,
    holder: str, attempt_owner: str, origin: Optional[str], username, secret,
    finish_merged: Callable[..., dict],
) -> dict:
    """: the manual path's unpushed-merge recovery (finalize's own
    recovery is unchanged). No new merge is made. The attempt row naming the old merge
    commit is written BEFORE any fetch or push, so E10/E11 and a restart can find it, and
    the merge is completed through that row."""
    from flowgate.delivery.gate.merge import review as _gs
    recorded = merge_target.recorded_manual_merge(group_id, target.target_branch, merge_commit)
    if recorded is not None:
        # The same merge already has its completed manual row: its push is E11's job.
        raise GitServiceError(
            409, "nothing_to_merge", "this merge is already recorded; push it from its merge result",
            details={"reason": "already_recorded", "merge_id": recorded,
                     "push_via": "merge_result_push"},
        )
    _log.warning(
        "manual merge %s: branch %s is already merged into local %s by %s but not "
        "recorded — completing that merge", group_id, branch, base_branch, merge_commit,
    )
    attempt = merge_target.open_attempt(
        group_id, target, action, holder, attempt_owner,
        origin=origin, recovery_merge_commit=merge_commit,
    )
    try:
        wants_push = action == "merge"
        already_published = False
        if wants_push:
            # Pruned: a Base branch deleted on origin must not look published through its
            # stale tracking ref (finalize()'s own recovery branch is unchanged).
            proc = _gs._run_git(
                ["fetch", "--prune", "origin"],
                cwd=base_root, timeout=_gs.GIT_NET_TIMEOUT_SEC, username=username, secret=secret,
            )
            if proc.returncode != 0:
                raise _command_error(proc, "fetch")
            already_published = _is_ancestor(
                base_root, merge_commit, f"refs/remotes/origin/{base_branch}",
            ) is True
        if wants_push and not already_published:
            push = _gs._run_git(
                ["push", "origin", base_branch],
                cwd=base_root, timeout=_gs.GIT_NET_TIMEOUT_SEC, username=username, secret=secret,
            )
            if push.returncode != 0:
                # As in finalize: the merge predates this request and is never rewound.
                _gs._set_status(group_id, "waiting")
                raise _command_error(push, "push", "push_rejected", "Git push was rejected")
        return finish_merged(
            _rev_parse(base_root, merge_commit, short=True) or merge_commit[:7],
            wants_push, attempt, recovered=True,
        )
    except BaseException as exc:
        merge_target.fail_attempt(attempt, _attempt_error(exc))
        raise


def _finalize_merge_attempt(
    group_id: str, project_id: str, cfg: dict, attempt: "merge_target.MergeTargetContext",
    action: str, branch: str, base_root: Path, *, username, secret, author_env,
    excluded_artifacts: list[str], staged_new_file_count: int,
    approval_context: Optional[ApprovalFinalizeContext] = None,
    finish_merged: Callable[..., dict],
    recheck_after_sync: bool = False,
) -> dict:
    """Run one pinned finalize attempt in its target root (lock held by caller).

    ``merge_root`` is the shared base checkout for a base target and the managed
    workspace for any other target; ``target_branch`` is the attempt's pinned
    branch. The base checkout is never switched to another branch."""
    from flowgate.delivery.gate.merge import review as _gs
    target_branch = attempt.target_branch
    if not attempt.is_project_base:
        merge_target.prepare_workspace(attempt)
    merge_root = attempt.root
    if merge_root is None:
        raise GitServiceError(409, "invalid_state", "target checkout is not available")
    if attempt.is_project_base:
        # last line before merging in the shared base checkout — it
        # may have been switched while this attempt waited on its locks.
        merge_target.raise_if_base_checkout_off_branch(project_id, attempt.base_branch)
    if attempt.is_project_base and _gs._dirty(base_root, include_untracked=False):
        # E3 — never auto-stash the server's own checkout. Name the dirty files
        # so the FE can tell the operator exactly what to commit or revert in
        # the header Git panel instead of showing a bare 500.
        # 409, not 500: a user-resolvable precondition, in
        # line with the invalid_state/git_busy family; code+details unchanged.
        raise GitServiceError(
            409, "base_dirty",
            "base checkout has local modifications; operator intervention required",
            details={"files": _dirty_files(base_root, include_untracked=False)},
        )
    # One repository: a fetch from the base checkout refreshes the remote refs
    # the managed workspace reads as well (the base working tree is untouched).
    proc = _gs._run_session_git(
        attempt.merge_id, None, "fetch", "finalize_remote_sync",
        ["fetch", "origin"],
        cwd=base_root, timeout=_gs.GIT_NET_TIMEOUT_SEC, username=username, secret=secret,
    )
    if proc.returncode != 0:
        raise _command_error(proc, "fetch")
    if approval_context is not None:
        approval_context.phase("fetched", {"merge_id": attempt.merge_id})
    synced_from = _rev_parse(merge_root, "HEAD") if recheck_after_sync else None
    if _gs._ref_exists(merge_root, f"refs/remotes/origin/{target_branch}"):
        proc = _gs._run_session_git(attempt.merge_id, None, "merge", "finalize_remote_sync",
                                    ["merge", "--ff-only", f"origin/{target_branch}"], cwd=merge_root)
        if proc.returncode != 0:
            failure_details = git_failure_details(proc, "merge")
            if failure_details["cause"] != "unknown":
                raise _command_error(proc, "merge")
            if attempt.is_project_base:
                raise GitServiceError(  # E4
                    500, "base_diverged",
                    "base checkout has local-only commits and cannot fast-forward",
                    details={"stage": "merge", "cause": "conflict_other"},
                    diagnostic=_gs._last_line(proc.stderr),
                )
            raise GitServiceError(
                500, "target_diverged",
                "target branch has local-only commits and cannot fast-forward",
                details={"target_branch": target_branch, "stage": "merge", "cause": "conflict_other"},
                diagnostic=_gs._last_line(proc.stderr),
            )
    if recheck_after_sync:
        #  ③: what origin already had may contain the group's commits;
        # merging now would record the fetched tip as this attempt's merge commit.
        remaining = _ahead_of_base(merge_root, "HEAD", f"refs/heads/{branch}")
        if remaining is None:
            raise GitServiceError(409, "invalid_state", "commits to merge cannot be counted",
                                  details={"reason": "ahead_unmeasurable"})
        if remaining == 0:
            raise GitServiceError(
                409, "nothing_to_merge", "the target already contains this group's commits",
                details={"reason": "target_synced_contains",
                         "target_fast_forwarded": _rev_parse(merge_root, "HEAD") != synced_from},
            )
    # pin the merge inputs BEFORE git merge so a crash between the merge
    # commit / push and the attempt close is reconciled by recovery, not guessed.
    # the same exact inputs of THIS merge let a lost command result
    # be judged against git's own facts instead of the return code (below).
    pre_merge_head = _rev_parse(merge_root, "HEAD")
    branch_tip = _rev_parse(merge_root, f"refs/heads/{branch}")
    merge_source = branch
    if approval_context is not None and approval_context.frozen_sha:
        # unit 6b (L 2.28): the approval merges the frozen SHA, never the branch
        # name; a branch that moved since the freeze is a permanent mismatch.
        if branch_tip != approval_context.frozen_sha:
            raise _frozen_mismatch(branch, branch_tip, approval_context.frozen_sha)
        merge_source = approval_context.frozen_sha
    expected_remote_head = _rev_parse(merge_root, f"refs/remotes/origin/{target_branch}")
    merge_target.record_merge_inputs(
        attempt,
        pre_head=pre_merge_head,
        source_head=branch_tip,
        expected_remote_head=expected_remote_head,
    )
    if approval_context is not None:
        approval_context.phase("merge_inputs_recorded", {
            "merge_id": attempt.merge_id, "pre_head": pre_merge_head, "source_head": branch_tip,
        })
    _gs._set_status(group_id, "merging")
    # the merge commit carries a conventional Merge subject, NOT the
    # work subject — the absorb commit above already holds finalize_subject().
    # Reusing it here stamped two commits of identical title+diff onto origin.
    proc = _gs._run_session_git(
        attempt.merge_id, None, "merge", "finalize_merge",
        [*_gs._GIT_IDENT, "-c", "merge.conflictStyle=zdiff3", "-c", "rerere.enabled=false",
         "-c", "rerere.autoupdate=false", "merge", "--no-ff", "-m",
         _merge_commit_subject(branch, target_branch), merge_source],
        cwd=merge_root, author_env=author_env,
    )
    merge_landed = proc.returncode == 0
    files: list[str] = []
    if not merge_landed:
        # A non-zero result (a timeout kill is -1) is not yet a verdict: git may
        # have written the merge commit and then been held by housekeeping
        #. Conflicts are checked FIRST and keep their own path.
        files_proc = _gs._run_git(["diff", "--name-only", "--diff-filter=U"], cwd=merge_root)
        files = [l.strip() for l in (files_proc.stdout or "").splitlines() if l.strip()]
        if not files and _merge_commit_landed(merge_root, pre_merge_head, branch_tip):
            _log.warning(
                "finalize %s: git merge returned %s (%s) but merge commit %s of %s "
                "is in %s — continuing as a successful merge",
                group_id, proc.returncode, _gs._last_line(proc.stderr),
                _rev_parse(merge_root, "HEAD", short=True), branch, target_branch,
            )
            # A process killed after its commit can leave MERGE_HEAD behind;
            # forget it without touching HEAD, index or worktree.
            if _rev_parse(merge_root, "MERGE_HEAD"):
                _gs._run_session_git(attempt.merge_id, None, "merge", "finalize_merge_quit",
                                     ["merge", "--quit"], cwd=merge_root)
            merge_landed = True
    if merge_landed:
        wants_push = action == "merge"
        landed_head: Optional[str] = None
        if approval_context is not None:
            landed_head = _rev_parse(merge_root, "HEAD")
            approval_context.phase("merged", {"merge_commit": landed_head})
            if wants_push:
                approval_context.phase("push_started", {
                    "h0": expected_remote_head, "h1": landed_head,
                    "remote_ref": f"refs/heads/{target_branch}",
                })
        if wants_push:
            push = _gs._run_session_git(
                attempt.merge_id, None, "push", "finalize_publish",
                ["push", "origin", target_branch],
                cwd=merge_root, timeout=_gs.GIT_NET_TIMEOUT_SEC, username=username, secret=secret,
            )
            if push.returncode != 0:
                # E6 — atomicity: never report merged unless the push landed.
                # Rewind exactly the merge this request made; the slot stays.
                _gs._run_session_git(attempt.merge_id, None, "reset", "finalize_push_failed",
                                     ["reset", "--hard", pre_merge_head or "ORIG_HEAD"], cwd=merge_root)
                _gs._set_status(group_id, "waiting")
                raise _command_error(push, "push", "push_rejected", "Git push was rejected")
            if approval_context is not None:
                approval_context.phase("pushed", {"remote_head": landed_head})
        head = _gs._run_git(["rev-parse", "--short", "HEAD"], cwd=merge_root)
        # finish_merged completes the attempt after the ledger write.
        return finish_merged((head.stdout or "").strip() or None, wants_push, attempt)

    # Merge failed: conflicts keep MERGE_HEAD and become a session; anything
    # else is rolled back to waiting.
    if not files:
        # one non-conflict failure has a specific,
        # user-fixable cause and used to arrive as a bare 500 — an untracked
        # file sitting in the base checkout on a path the merge wants to
        # create. The E3 guard cannot catch it (that guard is tracked-only, by
        # design), so this is where it must be named. git refuses BEFORE
        # starting the merge here, so `merge --abort` below is a harmless no-op.
        blockers = _untracked_merge_blockers(proc.stderr)
        _gs._abort_merge(merge_root, merge_id=attempt.merge_id, reason="finalize_merge_abort")
        _gs._set_status(group_id, "waiting")
        if blockers is not None:
            raise GitServiceError(
                409, "base_untracked_conflict",
                "the merge is blocked by uncommitted new files in the base "
                "checkout; commit or remove them, then retry",
                details={"files": blockers, "stage": "merge", "cause": "conflict_other"},
            )
        raise _command_error(proc, "merge")
    # the review gate's `resolver_baseline` and its
    # eventual `expected_remote_head` CAS-push condition both need the exact
    # inputs this merge attempt started from, captured now while MERGE_HEAD is
    # still the one this conflict is about — a later fetch/merge on this base
    # checkout must never be mistaken for the same merge.
    review_base_head = _rev_parse(merge_root, "HEAD")
    review_merge_head = _rev_parse(merge_root, "MERGE_HEAD")
    review_expected_remote_head = _rev_parse(merge_root, f"refs/remotes/origin/{target_branch}")
    session_context = {
        "review_state": None,
        "auto_authority": False,
        "resolver_baseline": {
            "base_head": review_base_head,
            "merge_head": review_merge_head,
            "expected_remote_head": review_expected_remote_head,
        },
    }
    # a conflict that interrupts a FINAL APPROVAL
    # parks that approval here — in the same context write that turns the attempt
    # into a conflict session, so an "open conflict session, no intent" orphan (a
    # merge nobody could ever approve) is never produced. A plain manual finalize
    # passes no context and its session keeps exactly the shape it always had.
    if approval_context is not None and approval_context.approval_intent_id:
        session_context[approval_intent.INTENT_KEY] = approval_intent.build_intent(
            approval_intent_id=approval_context.approval_intent_id,
            group_id=group_id,
            ac_doc_id=approval_context.doc_id,
            requested_by=approval_context.actor_user_id,
            git_action=action,
        )
    merge_id = attempt.merge_id
    # The attempt record becomes the conflict session: same merge_id, conflict
    # files attached, target context unchanged.
    merge_target.mark_conflict(attempt, files, session_context)
    # a file whose sides differ only in CRLF/LF merges
    # cleanly on normalised text — it is resolved here, before any resolver sees it,
    # and a real conflict keeps only its real chunks. 0594: 10 files / 28 chunks
    # became 6 / 24.
    _gs.apply_eol_separation(merge_id, merge_root)
    from flowgate.infra.git import rerere_checkpoint
    _gs._set_status(group_id, "conflict", merge_id=merge_id)
    recovery = rerere_checkpoint.start_session(group_id, merge_id, merge_root)
    # L: DO NOT transfer the lock to the session. The conflict wait
    # is expressed by the persistent 'conflict' state + open session. Both callers
    # are jobs (0669 units 6b/9a) that release their own locks when this returns.
    session = _gs.db_git.get_session(merge_id)
    _gs._emit("git_merge_conflict", project_id, group_id, {
        "project": project_id, "group_id": group_id,
        "merge_id": merge_id, "conflict_count": len(files),
        "conflict_since": session.get("created_at") if session else None,
    })
    return {
        "ok": True,
        "result": {
            "action": action, "status": "conflict", "merge_commit": None,
            "pushed": False, "merge_id": merge_id, "conflict_files": files,
            "checkpoint_recovery": recovery,
            # None for a manual finalize conflict: only an approval-coupled one
            # parks an intent here ("no intent is forced on every session").
            "approval_intent_id": (
                session_context.get(approval_intent.INTENT_KEY) or {}
            ).get("approval_intent_id"),
            "target_branch": target_branch,
            "unmerge_supported": attempt.unmerge_supported,
            **_artifact_payload(excluded_artifacts, staged_new_file_count),
        },
    }


def _finalize_result(
    group_id: str, project_id: str, action: str, status: str, *,
    pushed: bool = False, artifacts: Sequence[str] = (),
    staged_new_file_count: int = 0, emit: bool = True,
) -> dict:
    from flowgate.delivery.gate.merge import review as _gs
    if emit and status in ("pushed", "merged"):
        _gs._emit("git_finalize_done", project_id, group_id, {
            "project": project_id, "group_id": group_id,
            "action": action, "status": status, "merge_commit": None,
            **_artifact_payload(artifacts, staged_new_file_count),
        })
    return {
        "ok": True,
        "result": {
            "action": action, "status": status, "merge_commit": None,
            "pushed": pushed, "merge_id": None, "conflict_files": [],
            **_artifact_payload(artifacts, staged_new_file_count),
        },
    }


def _merge_commit_landed(
    base_root: Path, pre_merge_head: Optional[str], branch_tip: Optional[str]
) -> bool:
    """Whether a `merge --no-ff` whose command failed really committed the merge.

    (the review: 0600's merge commit existed 11ms
    before auto-gc held the process past the 30s kill). HEAD merely moving proves
    nothing; it must be a merge commit whose first parent is the base HEAD this
    merge started from and whose second parent is exactly the branch tip it was
    asked to merge. Anything else — including an unreadable repository — is a real
    failure for the caller's existing error path.
    """
    if not pre_merge_head or not branch_tip:
        return False
    head = _rev_parse(base_root, "HEAD")
    if not head or head == pre_merge_head:
        return False
    if _rev_parse(base_root, "HEAD^1") != pre_merge_head:
        return False
    if _rev_parse(base_root, "HEAD^2") != branch_tip:
        return False
    return _is_ancestor(base_root, branch_tip, "HEAD") is True


def _untracked_merge_blockers(stderr: Optional[str]) -> Optional[list[str]]:
    """The untracked paths that made git refuse a merge, or None if that is not
    why it failed.

    None vs [] is load-bearing: the caller only swaps in the dedicated error code
    when this failure was actually identified, so an unrelated git error keeps its
    honest 500 instead of being mislabelled. A recognized header with no parsable
    file lines still returns [] — the diagnosis holds even if the list does not.
    """
    lines = (stderr or "").splitlines()
    found = False
    out: list[str] = []
    for line in lines:
        if not found:
            if _UNTRACKED_MERGE_RE.search(line):
                found = True
            continue
        # git indents the offending paths; the first unindented line ends the block.
        if not line[:1].isspace():
            break
        path = line.strip()
        if path:
            out.append(path)
    return out if found else None


def _tracked_merge_blockers(stderr: Optional[str]) -> Optional[list[str]]:
    """Tracked paths whose local modifications made Git refuse the merge."""
    lines = (stderr or "").splitlines()
    found = False
    out: list[str] = []
    for line in lines:
        if not found:
            if _TRACKED_MERGE_RE.search(line):
                found = True
            continue
        if not line[:1].isspace():
            break
        path = line.strip()
        if path:
            out.append(path)
    return out if found else None


def manual_push(project_id: str, branch: Optional[str]) -> dict:
    """POST …/projects/{id}/git/push — recovery re-push of an accumulated branch.

    ``branch`` must EXACTLY match the base branch or one of this project's
    registered slot branches (no prefix/pattern matching, L §2.4). Terminal
    (merged/pushed) slots are allowed — a re-push is a recovery operation."""
    from flowgate.delivery.gate.merge import review as _gs
    cfg = _gs._require_enabled_config(project_id)
    base_branch = (cfg.get("base_branch") or "main").strip() or "main"
    branch = (branch or base_branch).strip() or base_branch
    project_name = _gs._project_name(project_id)
    if not project_name:
        raise GitServiceError(404, "not_found", f"project '{project_id}' not found")

    allowed = {base_branch}
    for r in _gs.db_git.list_states_of_project(project_id):
        if r.get("branch"):
            allowed.add(r["branch"])
    if branch not in allowed:
        raise GitServiceError(
            422, "invalid_request",
            f"branch '{branch}' is not the base branch or a group slot of project '{project_id}'",
        )
    cwd = _gs.src_root(project_name, branch)
    if not cwd.is_dir():
        raise GitServiceError(
            409, "invalid_state", f"checkout for branch '{branch}' is missing"
        )
    # : pushing the BASE branch publishes the shared base checkout —
    # gate it while a conflict session holds base. A work-branch re-push does not
    # touch base and is never gated.
    pushes_base = branch == base_branch
    if pushes_base:
        _gs.guard_base_free(project_id)   # 1st gate (before lock)
    if not _gs.git_available():
        raise GitServiceError(
            500, "git_unavailable",
            "git binary not found on server (install git in the runtime image)",
        )
    # unit 7c: a base_publish job (B for the base branch, then R), run once here.
    # The 2nd base gate, the origin sync and the push are its steps;
    # a busy domain leaves it queued and answers git_busy with the job id.
    from flowgate.delivery.gate.publish import base as base_publish
    return base_publish.request_push(
        project_id, branch, base_branch, cwd, _gs.src_root(project_name, base_branch),
    )


def unmerge(group_id: str, merge_commit: str) -> dict:
    """Undo the latest unpushed merge for a group and re-open its worktree."""
    from flowgate.delivery.gate.merge import review as _gs
    req_sha = (merge_commit or "").strip().lower()
    if not UNMERGE_SHA_RE.match(req_sha):
        raise GitServiceError(
            422, "invalid_request",
            "merge_commit must be a 7 to 40 character hexadecimal sha prefix.",
        )
    project_id = _gs._project_of_group(group_id)
    cfg = _gs._require_enabled_config(project_id)
    state = _gs.db_git.get_state(group_id)
    recorded = merge_target.check_unmerge_target(group_id, state, req_sha)
    ledger_sha = str((state or {}).get("merge_commit") or "").lower()
    if (
        state is None
        or (state.get("status") or "none") != "merged"
        or not ledger_sha
        or _gs._is_group_disposed(group_id)
    ):
        raise GitServiceError(409, "invalid_state", "group is not an unmergeable merged group")
    if not _full_sha_matches(req_sha, ledger_sha):
        raise GitServiceError(409, "stale_target", "requested merge commit does not match this group")
    # unmerge rewinds the SHARED BASE checkout. A group whose
    # completed attempt landed on another branch is refused before anything
    # touches base (no attempt record / no target → legacy base merge, unchanged).
    if not merge_target.merged_on_project_base(state):
        done = merge_target.completed_target_of_state(state)
        details = done.public() if done is not None else {}
        # no rewind exists for a non-base target; name the ones that do.
        details["recovery_options"] = [
            "revert_merge_on_target", "timemachine_reopen", "manual_git",
        ]
        raise GitServiceError(
            409, "unmerge_unsupported_target",
            "unmerge is only available for merges into the project base branch; "
            "revert the merge commit on the target branch, reopen with Time Machine, "
            "or recover it manually",
            details=details,
        )

    base_branch = (recorded or {}).get("target_branch") or (cfg.get("base_branch") or "main").strip() or "main"
    project_name = _gs._project_name(project_id)
    if not project_name:
        raise GitServiceError(404, "not_found", f"project '{project_id}' not found")
    base_root = _gs.src_root(project_name, base_branch)
    if _gs._judge_base_slot(base_root, base_branch) != "checkout":
        raise GitServiceError(409, "invalid_state", "base checkout is not available")
    if not _gs.git_available():
        raise GitServiceError(
            500, "git_unavailable",
            "git binary not found on server (install git in the runtime image)",
        )

    _gs.guard_base_free(project_id)
    # unit 7c: a base_publish job (B, + M for the work branch), run once here. The
    # top-merge checks, the branch, the rewind and the ledger change are its steps; the
    # slot re-provision follows it. A busy domain leaves it queued (git_busy + job id).
    from flowgate.delivery.gate.publish import base as base_publish
    branch = (state.get("branch") or worktree_branch_name(project_id, _gs._module_of(group_id), group_id)).strip()
    return base_publish.request_unmerge(project_id, group_id, branch, base_branch, base_root, ledger_sha)


def precheck_approve_git_action(doc: Optional[dict], git_action: str) -> str:
    """Validate the terminal Git choice before the approval mutex is acquired."""
    from flowgate.delivery.gate.merge import review as _gs
    invalid = GitServiceError(
        422, "invalid_request",
        "git_action is only accepted on AC documents of a git-active group",
    )
    if git_action not in APPROVAL_FINALIZE_ACTIONS:
        raise invalid
    doc = doc or {}
    if doc.get("type_code") != "AC":
        raise invalid
    group_id = doc.get("group_id") or ""
    project_id = _gs._project_of_group(group_id)
    cfg = _gs.db_git.get_config(project_id)
    state = _gs.db_git.get_state(group_id)
    if (
        cfg is None or not cfg.get("enabled")
        or state is None or not state.get("worktree_registered")
    ):
        raise invalid
    return group_id


def precheck_approve_git_target(
    group_id: str, git_action: str, git_target_branch: Optional[str],
) -> Optional[str]:
    """Validate the finalize target carried on an AC approval BEFORE it runs.

    the same server-side resolver the finalize itself uses (allowed
    local branch, not remote-only, not a registered slot, workspace not owned by
    another attempt, no retarget of an open attempt). Raises GitServiceError so the
    approval is refused without being applied; returns the normalized target."""
    from flowgate.delivery.gate.merge import review as _gs
    requested = merge_target.normalize_requested_target(git_target_branch)
    if requested is None:
        return None
    project_id = _gs._project_of_group(group_id)
    cfg = _gs.db_git.get_config(project_id) or {}
    if git_action not in merge_target.MERGE_ACTIONS:
        if requested == merge_target.project_base_branch(cfg):
            return requested
        raise GitServiceError(
            422, "merge_target_requires_merge",
            "a finalize target other than the base branch applies to merge actions only",
            details={"target_branch": requested, "action": git_action},
        )
    merge_target.plan_finalize_target(group_id, project_id, cfg, requested)
    return requested


def run_approve_git_action(
    group_id: str,
    git_action: str,
    git_target_branch: Optional[str] = None,
    *,
    approval_context: Optional[ApprovalFinalizeContext] = None,
) -> dict:
    """Run Git without assuming approval and return a branchable verdict.

    ``git_target_branch`` is the merge target the approval carries;
    omitted → the project base (or an open attempt's pinned target)."""
    from flowgate.delivery.gate.merge import review as _gs
    try:
        finalize_kwargs: dict = {"approval_context": approval_context}
        if git_target_branch is not None:
            # the finalize target carrier must survive this seam.
            finalize_kwargs["target_branch"] = git_target_branch
        outcome = _gs.finalize(group_id, git_action, **finalize_kwargs)
        result = outcome["result"]
        if result.get("status") == "conflict":
            return {
                "ok": True,
                "terminal": False,
                "deferred": True,
                "result": result,
            }
        terminal = result.get("status") in {
            "merged", "pushed", DISCARDED_STATUS, "stashed"
        }
        return {"ok": True, "terminal": terminal, "result": result}
    except GitServiceError as exc:
        error = {"code": exc.code, "message": exc.message}
        if getattr(exc, "details", None):
            error["details"] = exc.details
        if getattr(exc, "diagnostic", None):
            error["diagnostic"] = exc.diagnostic[:500]
        return {
            "ok": False,
            "terminal": False,
            "http_status": exc.status,
            "error": error,
        }


def complete_approve_git_action(
    group_id: str,
    git_action: str,
    outcome: dict,
    *,
    approved: bool,
) -> None:
    """Best-effort cleanup and terminal notification after approval is decided."""
    from flowgate.delivery.gate.merge import review as _gs

    result = outcome.get("result") or {}
    status = result.get("status")
    try:
        project_id = _gs._project_of_group(group_id)
        if approved:
            if status == DISCARDED_STATUS:
                _gs._cleanup_group_slot(project_id, group_id, force_discard=True)
                _gs._set_status(group_id, "none")
            elif status in ("merged", "pushed"):
                # unit 7a: an approval that ran as a final_approval_publish job hands
                # its slot (and its approval pin) to a worktree_cleanup job; anything else
                # is cleaned inline as before.
                from flowgate.infra.git.worktree.cleanup import register_after_approval
                if register_after_approval(project_id, group_id) is None:
                    _gs._cleanup_group_slot(project_id, group_id)
        _gs._emit_pending_changed(project_id, group_id, status)
        _gs._emit("git_finalize_done", project_id, group_id, {
            "project": project_id,
            "group_id": group_id,
            "action": git_action,
            **result,
            "approval": {
                "approved": approved,
                "document_status": "approved" if approved else "pending_review",
                "root_status": "wf_done" if approved else "wf_in_progress",
                "stage": "complete" if approved else "approval_commit",
                "deferred": False,
            },
        })
    except Exception:
        _log.warning(
            "approval finalize post-processing failed for %s", group_id, exc_info=True
        )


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
