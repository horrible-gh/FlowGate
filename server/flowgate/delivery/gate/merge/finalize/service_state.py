"""Finalize state of a group: the no-work probe, the pending transition and the status reads.

Split out of ``service.py``. ``service`` re-exports these names lazily (module ``__getattr__``),
so importing them from ``flowgate.delivery.gate.merge.finalize.service`` keeps working without
an import cycle.
"""
from __future__ import annotations

import logging
from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.infra.git.refs import _ahead_of_base, _unpushed_local_merge_of
from flowgate.delivery.gate.merge.finalize.service import (
    DISCARDED_STATUS,
    NOOP_CONVERGEABLE_STATUSES,
    _finalize_state,
    db_documents,
)

# The logger of ``service.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.finalize.service")

_doc = tables.documents.c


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
        # A missing value matches no row; ``== None`` would match the documents without a group.
        owned = sa.null() if group_id is None else _doc.group_id == group_id
        row = get_store()._fetch_one(
            sa.select(_doc.doc_id).where(owned, _doc.type_code == "AC", _doc.status != "archived")
            .order_by(_doc.doc_id.desc())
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
        rows = get_store()._fetch_all(
            sa.select(_doc.group_id, sa.func.max(_doc.doc_id).label("doc_id"))
            .where(_doc.group_id.in_(list(group_ids)), _doc.type_code == "AC", _doc.status != "archived")
            .group_by(_doc.group_id)
        )
        return {r["group_id"]: r["doc_id"] for r in rows if r.get("doc_id")}
    except Exception:
        _log.warning("ac_doc_id batch lookup failed", exc_info=True)
        return {}


# ── No-work divergence gating ──────────────────
#
# The none→awaiting_choice transition (three sites: realize_wf_done_transition,
# get_finalize_state lazy, project_git_status aggregation) used to fire on
# `wf_done` + `worktree_registered` ALONE, never checking whether the group's
# work branch actually diverged from base. A pure R/CH/AC inquiry (no T = no code
# change) thus landed in `awaiting_choice`, and the only exits were merge (empty
# `--no-ff` commit + base push) or push (empty branch leaked to origin) — hence
# the "forced git finalize with nothing to finalize" bug. These helpers let each
# transition site prove emptiness first and, when proven, auto-discard the slot
# with no merge and no push instead.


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
