"""The cancel side of TR commits: revert the rewound region's TR commits, newest first,
for the rewind, the terminal reopen and the [Retry] button.

Split out of ``commit.py``, which imports every name here back, so
``flowgate.delivery.report.commit.commit`` still exports them. This module must not import
``commit`` (that would add an import cycle).
"""
from __future__ import annotations

import logging
from typing import Any, Iterable, Optional

from flowgate.delivery.report.commit.commit_common import db_docs, doc_code
from flowgate.delivery.gate.repository import git_integration as db_git
from flowgate.delivery.report.repository import tr_commit_ledger as db_ledger
from flowgate.delivery.report.repository import tr_history_recovery as db_recovery
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.report.commit.commit_recovery import recover_tr_history

# The logger of ``commit.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.report.commit.commit")


# ── cancel side ───────────────────────

# Two of the five are worth a person's second press and three are not:
# a dirty worktree and a busy lock go away when the person tidies up or waits, while
# a merged group, a missing worktree and a git-inactive project will answer exactly
# the same thing forever — offering [Retry] there is a button that lies.
CANCEL_BLOCK_RETRYABLE = {
    "already_merged": False,
    "no_worktree": False,
    "git_inactive": False,
    "dirty_worktree": True,
    "git_busy": True,
    "history_recovery_required": False,
}


def empty_cancel_result() -> dict[str, Any]:
    """The the plan ``tr_commit_cancel`` object in its "nothing happened" form."""
    return {
        "attempted": False, "blocked_reason": None,
        "canceled": [], "skipped": [], "stopped_reason": None, "retryable": False,
        # merged/pushed rows the gate correctly refused to
        # reset/revert. Always present, like `conflict_session` below, so a terminal reopen
        # is never mistaken for the plain "nothing happened" shape.
        "terminal_reopened": [],
        # the parked conflict, when a revert stopped on one. Always present so a
        # reader never has to tell "no conflict" apart from "an older build's payload".
        "conflict_session": None,
    }


def _park_conflict(
    session: dict,
    *,
    kind: str,
    group_id: str,
    row: dict,
    code: str,
    target_sha: str,
    original_sha: Optional[str],
    subject: str,
    body: str,
) -> Optional[dict[str, Any]]:
    """Keep a conflicted revert as a session instead of wiping it.

    Until this existed, both loops answered a conflict by destroying the evidence and
    labelling the step `retryable=False` — truthfully, since pressing again produces the
    same conflict, and uselessly, since the one thing that WOULD help (looking at the
    file) had just been deleted. FlowGate already resolves conflicts, with an inline
    editor and an AI run, for the finalize merge; all of that hangs off a conflict session
    row, so this makes one.

    Returns the session summary for the response, or None when the conflict could not be
    parked at all — no unmerged path, or a session already open for this group. None means
    the old destroy ran instead, so the caller's remaining bookkeeping is unchanged either
    way. `git clean` appears in neither path (0382).
    """
    parked = git_service.open_tr_conflict_session(
        session,
        kind=kind,
        group_id=group_id,
        ledger_row_id=int(row["id"]),
        doc_id=str(row.get("doc_id") or ""),
        doc_code=code,
        target_sha=target_sha,
        original_sha=original_sha,
        subject=subject,
        body=body,
    )
    if not parked:
        git_service.restore_after_failed_revert(session)
        return None
    return {
        "merge_id": parked["merge_id"],
        "kind": kind,
        "files": parked["files"],
        "doc_id": row.get("doc_id"),
        "doc_code": code,
        "review_state": git_service.TR_CONFLICT_REVIEW_OPEN,
    }


def _line(row: dict, code: str) -> dict[str, Any]:
    sha = row.get("commit_sha")
    return {
        "doc_id": row.get("doc_id"), "doc_code": code,
        "history_track": "tr2" if code.endswith("-TR2") else "tr",
        "commit": sha[:7] if sha else None,
    }


def _skip_line(row: dict, code: str, reason: str) -> dict[str, Any]:
    return {**_line(row, code), "reason": reason}


def _cancel_line(row: dict, code: str, cancel_sha: Optional[str]) -> dict[str, Any]:
    return {**_line(row, code), "cancel_commit": cancel_sha[:7] if cancel_sha else None}


def _doc_codes(rows: list[dict]) -> dict[str, str]:
    """``doc_id -> the earlier implementation`` for the rows in play, assembled from the documents of the
    moment (never from a stored copy — seq moves, the design K9)."""
    codes: dict[str, str] = {}
    for doc_id in {row.get("doc_id") for row in rows if row.get("doc_id")}:
        try:
            codes[doc_id] = doc_code(db_docs.get_by_id(doc_id))
        except Exception:
            codes[doc_id] = str(doc_id)
    return codes


def cancel_tr_commits(
    group_id: str,
    reopened_doc_ids: Iterable[str],
    *,
    exclude_row_ids: Optional[Iterable[int]] = None,
    opened_session: Optional[dict] = None,
) -> dict[str, Any]:
    """Revert the rewound region's TR commits, newest first.

    Shared by the rewind (P0006 §3) and the [Retry] retry (P0006 §4) — one gate
    ladder, one loop, one fallback set, so the two can never answer differently.

    ``exclude_row_ids`` takes single ledger ROWS out of the target list. It exists because
    "do not touch a step the person has already redone" is a statement about a row, not
    about a document: a step that was re-approved after a failed cancel has a fresh live
    row AND the stale one the cancel never got to, and dropping the whole document drops
    both. Only:func:`cancel_retry` passes it; the rewind's own cancel has no
    such rows yet.

    Raises nothing that the caller has to translate; it does let a truly unexpected
    error propagate so ``_rearm_git`` can drop the whole key rather than
    report a half-truth. The rewind itself has already committed and stands either way
.
    """
    result = empty_cancel_result()

    # G1 before the gates, on purpose: a group that never made a commit — documents
    # only, or git off — must end on the quiet "No commit to undo", not on a
    # `git_inactive` result screen implying something went wrong (note 1).
    excluded = {int(row_id) for row_id in (exclude_row_ids or []) if row_id is not None}
    targets = [
        row for row in db_ledger.live_rows(group_id, reopened_doc_ids)
        if int(row["id"]) not in excluded
    ]
    if not targets:
        # an interrupted reapply leaves its commit in the tree with no live
        # row yet, so while its journal is open "no targets" does not mean "nothing to
        # cancel". Refuse exactly as the gated path below does instead of reporting the
        # quiet no-op (the G1 case above has no journal, so it still ends quiet).
        if db_recovery.has_unresolved(group_id):
            return _blocked(
                result, group_id, "history_recovery_required", "recovery_required"
            )
        result["attempted"] = True
        return result

    codes = _doc_codes(targets)
    if opened_session is None:
        opened = git_service.open_cancel_session(
            group_id, [row.get("commit_sha") for row in targets]
        )
        if not opened.get("ok"):
            return _blocked(result, group_id, opened["blocked_reason"], opened["block_sub"])
        session = opened["session"]
    else:
        session = opened_session
    try:
        if db_recovery.has_unresolved(group_id):
            return _blocked(
                result, group_id, "history_recovery_required", "recovery_required"
            )
        result["attempted"] = True
        stopped = False
        for row in targets:
            row_id, code = row["id"], codes.get(row.get("doc_id"), "")
            if stopped:
                # Ordered work: skipping the conflicting commit and reverting the one
                # under it would conflict harder, so everything older is left alone.
                result["skipped"].append(_skip_line(row, code, "not_attempted"))
                continue
            if db_ledger.is_canceled(row_id):
                result["skipped"].append(_skip_line(row, code, "already_canceled"))
                continue

            sha = row.get("commit_sha") or ""
            subject = git_service.cancel_subject(row.get("commit_subject"))
            body = git_service.cancel_body(sha, code, group_id)
            outcome = git_service.revert_tr_commit(
                session, commit_sha=sha, subject=subject, body=body,
            )

            if outcome["kind"] == "blocked":
                sub = outcome.get("sub") or "revert_conflict"
                if sub == "revert_conflict":
                    # park it so it can still be resolved. Only a genuine conflict
                    # is parked: a timeout or a refused commit leaves nothing anybody could
                    # edit their way out of, and an unfinishable session on a group would
                    # block the next rewind for no gain.
                    result["conflict_session"] = _park_conflict(
                        session, kind=db_git.SESSION_KIND_TR_REVERT, group_id=group_id,
                        row=row, code=code, target_sha=sha, original_sha=sha,
                        subject=subject, body=body,
                    )
                else:
                    git_service.restore_after_failed_revert(session)
                db_ledger.record_cancel_attempt(row_id, failed_reason=sub)
                result["skipped"].append(_skip_line(row, code, "conflict"))
                result["stopped_reason"] = "conflict"
                stopped = True
                continue

            if outcome["kind"] == "empty":
                # Nothing left to undo. The row still becomes `canceled` — the state
                # is about the commit's effect being gone, not about who removed it —
                # but with no cancel commit, because an empty commit is noise.
                db_ledger.mark_canceled(row_id, cancel_commit=None, reason="empty_revert")
                result["skipped"].append(_skip_line(row, code, "already_canceled"))
                continue

            # Written per row, immediately: a crash one row later must
            # not leave a revert in git that the ledger still calls live, or the next
            # rewind would revert the revert.
            if db_ledger.mark_canceled(row_id, cancel_commit=outcome["commit"]):
                result["canceled"].append(_cancel_line(row, code, outcome["commit"]))
            else:
                _log.warning(
                    "tr cancel: ledger row %s was already canceled by another writer",
                    row_id,
                )
                result["skipped"].append(_skip_line(row, code, "already_canceled"))

        # Never true out of this loop: a conflict repeats on retry and the worktree
        # needs a person, so the screen offers no button.
        result["retryable"] = False
        return result
    finally:
        # Before the re-arm, always: `reopen_group_git` takes the same project lock and
        # it is not re-entrant (③).
        if opened_session is None:
            git_service.close_cancel_session(session)


def _blocked(
    result: dict, group_id: str, reason: str, sub: Optional[str]
) -> dict[str, Any]:
    result["attempted"] = False
    result["blocked_reason"] = reason
    result["retryable"] = CANCEL_BLOCK_RETRYABLE.get(reason, False)
    # The legacy group_git_state block columns intentionally keep their historical
    # closed vocabulary/length. An unresolved 0648 reapply is already durably recorded
    # in tr_history_recovery, so duplicating its longer code here would violate the
    # MySQL/MariaDB VARCHAR/CHECK contract and add a second source of truth.
    if reason != "history_recovery_required":
        try:
            db_ledger.record_block(group_id, reason, sub)
        except Exception:
            _log.warning("tr cancel block record failed for %s", group_id, exc_info=True)
    return result


def _recover_before_cancel(group_id: str) -> None:
    """Run the durable reapply recovery ahead of a cancel, as the reapply retry does.

    Best effort and fail-closed: whatever recovery cannot prove stays unresolved, and the
    cancel that follows still refuses with ``history_recovery_required``. Must be called
    without the project lock held — recovery opens its own cancel session.
    """
    try:
        if db_recovery.has_unresolved(group_id):
            recover_tr_history(group_id)
    except Exception:
        _log.warning("tr cancel: history recovery failed for %s", group_id, exc_info=True)


def _terminal_reopen(
    result: dict[str, Any], targets: list[dict], codes: dict[str, str],
) -> dict[str, Any]:
    """the merged/pushed reopen path.

    ``open_cancel_session`` has already refused with ``already_merged`` before
    acquiring the project lock or touching the worktree — no reset, no revert, base
    content untouched. That refusal is not a failure of this reopen; it IS the
    terminal reopen the earlier implementation asks for: the commit stays exactly as merged, and each
    target row is marked so :func:`~flowgate.delivery.report.repository.tr_commit_ledger.live_rows`
    stops offering it as a cancel target a plain rewind could never actually reach
    (it is buried under the merge). The workflow-level rewind that made the document
    editable again already ran before this function was ever called (T1's contract,
    unchanged); reapproval commits only the new delta on top of base, which already
    contains this content.
    """
    result["attempted"] = True
    result["history_mode"] = "terminal_reopen"
    result["_terminal_commit_sha"] = targets[0].get("commit_sha")
    for row in targets:
        code = codes.get(row.get("doc_id"), "")
        db_ledger.mark_terminal_reopened(row["id"])
        result["terminal_reopened"].append(_line(row, code))
    return result


def cancel_for_reopen(
    group_id: str, reopened_doc_ids: Iterable[str],
    terminal_session: Optional[dict] = None,
) -> dict[str, Any]:
    """Uncommit an exact live TR suffix and retain its content in the worktree.

    A group whose targets are already ``merged``/``pushed`` takes the DIFFERENT path
    defines: see:func:`_terminal_reopen`.
    """
    result = empty_cancel_result()
    reopened_doc_ids = list(reopened_doc_ids)
    docs = db_docs.get_documents_by_ids(reopened_doc_ids) if reopened_doc_ids else {}
    durable = any((docs.get(doc_id) or {}).get("type_code") == "TR2"
                  for doc_id in reopened_doc_ids)
    result["history_mode"] = "durable_revert" if durable else "legacy_uncommit"
    if terminal_session is None:
        # settle an interrupted reapply BEFORE reading the targets. Its Git
        # commit may be in the tree with no ledger row yet; read first, and the rewind
        # cancels nothing and reopens the TR2 over source it can never apply to again.
        # The strict terminal path already holds the project lock recovery would take.
        _recover_before_cancel(group_id)
    targets = db_ledger.live_rows(group_id, reopened_doc_ids)
    if not targets:
        # Recovery above could not settle it (lock contention, an unprovable journal):
        # the reapply commit may still be in the tree with no row to cancel, so the
        # rewind must not report "nothing to cancel" over it. Fail closed.
        if db_recovery.has_unresolved(group_id):
            return _blocked(
                result, group_id, "history_recovery_required", "recovery_required"
            )
        result["attempted"] = True
        return result

    codes = _doc_codes(targets)
    opened = git_service.open_cancel_session(
        group_id, [row.get("commit_sha") for row in targets],
    )
    if not opened.get("ok"):
        if opened["blocked_reason"] == "already_merged":
            # The normal session deliberately reports terminal status before G8--G10.
            # Reopen will re-provision the slot, so take a terminal-specific locked
            # session to fail closed if an extant worktree has unrelated edits.
            if terminal_session is not None:
                return _terminal_reopen(result, targets, codes)
            terminal = git_service.open_terminal_reopen_session(group_id)
            if not terminal.get("ok"):
                return _blocked(
                    result, group_id, terminal["blocked_reason"], terminal["block_sub"],
                )
            try:
                if db_recovery.has_unresolved(group_id):
                    return _blocked(
                        result, group_id, "history_recovery_required", "recovery_required"
                    )
                return _terminal_reopen(result, targets, codes)
            finally:
                git_service.close_cancel_session(terminal["session"])
        return _blocked(result, group_id, opened["blocked_reason"], opened["block_sub"])

    session = opened["session"]
    try:
        if db_recovery.has_unresolved(group_id):
            return _blocked(
                result, group_id, "history_recovery_required", "recovery_required"
            )
        if durable:
            durable_result = cancel_tr_commits(group_id, reopened_doc_ids,
                                               opened_session=session)
            durable_result["history_mode"] = "durable_revert"
            return durable_result
        result["attempted"] = True
        outcome = git_service.uncommit_tr_suffix(
            session, [row.get("commit_sha") for row in targets],
        )
        if outcome["kind"] != "ok":
            sub = outcome.get("sub") or "unsafe_suffix"
            for row in targets:
                db_ledger.record_cancel_attempt(row["id"], failed_reason=sub)
                result["skipped"].append(
                    _skip_line(row, codes.get(row.get("doc_id"), ""), "not_attempted")
                )
            # The cancel session has already passed all preflight gates. A suffix
            # validation or reset failure is an attempted-operation failure, not a
            # missing-worktree block; preserve its precise subcode for the caller.
            result["stopped_reason"] = sub
            return result

        for row in targets:
            code = codes.get(row.get("doc_id"), "")
            if db_ledger.mark_canceled(row["id"], cancel_commit=None):
                result["canceled"].append(_cancel_line(row, code, None))
            else:
                result["skipped"].append(_skip_line(row, code, "already_canceled"))
        return result
    finally:
        git_service.close_cancel_session(session)


def cancel_retry(group_id: str) -> dict[str, Any]:
    """The [Retry] path (P0006 §4 / L0007 §2.7).

    The rewind is long over, so there is no ``reopened`` list to work from; the targets
    come from the stored return point. A step re-approved in the meantime made a NEW
    commit, and reverting that would undo work the person just redid.

    fixed what "do not touch it" was doing here. It used to drop the whole
    DOCUMENT the moment its approval was back, and a document is not the unit: a step
    whose cancel was blocked (a dirty worktree, say) and which was then re-approved holds
    TWO live rows — the stale one the cancel never reached, and the fresh one the
    re-approval just committed. Dropping the document dropped both, so the stale row could
    never be reached again by any path, stayed ``live`` forever, and disappeared from the
    workflow strip (which only reads the newest row per step) while still counting in the
    panel badge. The exclusion is now stated on the row it is actually about: the newest
    live row of a re-approved document, and nothing else.

    Touches no document — this endpoint re-runs a cancel, it does not rewind anything.

    this is the one workflow path ``revert_pending`` leaves open, so it has to
    reach every document that guard holds. The guard reads the ledger (a reopened TR2 with
    a live commit), the return point only says what the last rewind captured — a group
    whose return point is gone or never listed the TR2 (the ``chat.0006`` shape) answered
    "nothing to cancel" here forever while every other mutation stayed refused. Those TR2s
    are added to the targets; they are not approved, so the re-approval exclusion below
    never touches them. An interrupted reapply is settled first for the same reason: the
    cancel refuses while one is unresolved, and the restore paths that used to be its only
    way out are themselves closed by ``revert_pending``.
    """
    from flowgate.flow.workflow.repository import workflow_return_points as db_rp

    _recover_before_cancel(group_id)
    doc_ids: list[str] = []
    reapproved: list[str] = []
    rp = db_rp.get_by_group(group_id)
    if rp:
        # `list_candidates(..., front_seq)` is the whole snapshot: front_seq is the
        # highest seq the return point holds, so nothing in it is filtered out here.
        for item in db_rp.list_candidates(rp["id"], int(rp["front_seq"])):
            doc_id = item.get("doc_id")
            if not doc_id:
                continue
            doc_ids.append(doc_id)
            doc = db_docs.get_by_id(doc_id)
            if doc and (doc.get("doc_review_status") or "") == "approved":
                reapproved.append(doc_id)
    for doc_id in db_ledger.revert_pending_doc_ids(group_id):
        if doc_id not in doc_ids:
            doc_ids.append(doc_id)
    if not doc_ids:
        result = empty_cancel_result()
        # Same fail-closed rule as :func:`cancel_tr_commits`: an unsettled reapply has no
        # live row, so it names no document, yet the retry has not succeeded.
        if db_recovery.has_unresolved(group_id):
            return _blocked(
                result, group_id, "history_recovery_required", "recovery_required"
            )
        result["attempted"] = True
        return result
    exclude: set[int] = set()
    if reapproved:
        exclude = set(db_ledger.newest_live_id_by_doc(reapproved).values())
    return cancel_tr_commits(group_id, doc_ids, exclude_row_ids=exclude)
