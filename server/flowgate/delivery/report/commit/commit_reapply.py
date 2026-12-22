"""The reapply side of TR commits: the forward restore puts canceled TR commits back, and the
Git status panel's "restore the source again" button retries it.

Split out of ``commit.py``, which imports every name here back, so
``flowgate.delivery.report.commit.commit`` still exports them. This module must not import
``commit`` (that would add an import cycle).
"""
from __future__ import annotations

import logging
from typing import Any, Iterable, Optional

from flowgate.delivery.report.commit.commit_common import db_docs
from flowgate.delivery.gate.repository import git_integration as db_git
from flowgate.delivery.report.repository import tr_commit_ledger as db_ledger
from flowgate.delivery.report.repository import tr_history_recovery as db_recovery
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.report.commit.commit_cancel import (
    _blocked, _doc_codes, _line, _park_conflict, _skip_line,
)
from flowgate.delivery.report.commit.commit_recovery import (
    _compensate_reapply, _finalize_reapply, _require_recovery, _session_head, recover_tr_history,
)

# The logger of ``commit.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.report.commit.commit")


# ── reapply side (K11 — the forward restore peels the cancel commits off) ──

# 's closed set for the other direction. Four of the five are the cancel loop's
# own vocabulary; `superseded` and `no_cancel_commit` are what only a reapply can hit.
REAPPLY_SKIP_REASONS = (
    "superseded", "no_cancel_commit", "empty_revert", "conflict", "not_attempted",
    "compensated",
)


def empty_restore_result() -> dict[str, Any]:
    """The ``tr_commit_restore`` object in its "nothing happened" form.

    Same five keys as :func:`empty_cancel_result` with ``canceled`` renamed ``reapplied``,
    on purpose: the screen that reads one reads the other, and a second shape would be a
    second set of branches to get wrong.
    """
    return {
        "attempted": False, "blocked_reason": None,
        "reapplied": [], "skipped": [], "stopped_reason": None, "retryable": False,
        "conflict_session": None,
    }


def _reapply_line(row: dict, code: str, new_sha: Optional[str]) -> dict[str, Any]:
    """One restored step. ``commit`` stays the ORIGINAL TR commit — that is the thing the
    person recognises; the reapply commit is the mechanism and rides alongside."""
    cancel = row.get("cancel_commit")
    return {
        **_line(row, code),
        "cancel_commit": cancel[:7] if cancel else None,
        "reapply_commit": new_sha[:7] if new_sha else None,
    }


def reapply_tr_commits(group_id: str, doc_ids: Iterable[str]) -> dict[str, Any]:
    """Put canceled TR commits back with a durable Git-to-ledger recovery boundary."""
    result = empty_restore_result()

    # A retry is also the explicit recovery entry point for an interrupted reapply.
    if db_recovery.has_unresolved(group_id):
        recover_tr_history(group_id)
        if db_recovery.has_unresolved(group_id):
            return _blocked(
                result, group_id, "history_recovery_required", "recovery_required"
            )

    rows = db_ledger.reappliable_rows(group_id, doc_ids)
    codes = _doc_codes(rows)
    targets: list[dict] = []
    for row in rows:
        code = codes.get(row.get("doc_id"), "")
        if int(row.get("newer_live") or 0) > 0:
            result["skipped"].append(_skip_line(row, code, "superseded"))
        elif not row.get("cancel_commit"):
            result["skipped"].append(_skip_line(row, code, "no_cancel_commit"))
        else:
            targets.append(row)

    if not targets:
        result["attempted"] = True
        return result

    opened = git_service.open_cancel_session(
        group_id, [row.get("cancel_commit") for row in targets]
    )
    if not opened.get("ok"):
        return _blocked(result, group_id, opened["blocked_reason"], opened["block_sub"])

    session = opened["session"]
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
                result["skipped"].append(_skip_line(row, code, "not_attempted"))
                continue

            # Rows were discovered before open_cancel_session() acquired the project
            # mutex. A deletion that won first must make the stale restore a no-op.
            fresh_doc = db_docs.get_by_id(row["doc_id"])
            fresh_row = db_ledger.get_by_id(row_id)
            if (not fresh_doc or not fresh_row
                    or fresh_row.get("group_id") != group_id
                    or fresh_row.get("doc_id") != row.get("doc_id")
                    or fresh_row.get("state") != "canceled"
                    or fresh_row.get("cancel_commit") != row.get("cancel_commit")):
                result["skipped"].append(_skip_line(row, code, "not_attempted"))
                result["stopped_reason"] = "stale_history_target"
                stopped = True
                continue

            try:
                journal = db_recovery.create_prepared(
                    project_id=session["project_id"], group_id=group_id,
                    doc_id=row["doc_id"], source_ledger_row_id=row_id,
                    pre_git_head_sha=_session_head(session),
                )
            except Exception:
                _log.warning("tr reapply: recovery journal prepare failed", exc_info=True)
                result["skipped"].append(_skip_line(row, code, "not_attempted"))
                result["stopped_reason"] = "recovery_journal_failed"
                stopped = True
                continue

            cancel_sha = row.get("cancel_commit") or ""
            subject = git_service.reapply_subject(row.get("commit_subject"))
            body = git_service.reapply_body(
                cancel_sha, row.get("commit_sha") or "", code, group_id
            )
            outcome = git_service.reapply_tr_commit(
                session, cancel_commit=cancel_sha, subject=subject, body=body,
            )

            if outcome["kind"] == "blocked":
                sub = outcome.get("sub") or "reapply_conflict"
                if sub == "revert_conflict":
                    result["conflict_session"] = _park_conflict(
                        session, kind=db_git.SESSION_KIND_TR_REAPPLY, group_id=group_id,
                        row=row, code=code, target_sha=cancel_sha,
                        original_sha=row.get("commit_sha"), subject=subject, body=body,
                    )
                else:
                    git_service.restore_after_failed_revert(session)
                db_ledger.record_cancel_attempt(row_id, failed_reason=sub)
                try:
                    db_recovery.resolve(
                        journal["recovery_id"], resolution=None, error_detail=sub
                    )
                except Exception as exc:
                    _require_recovery(journal, exc)
                    result["blocked_reason"] = "history_recovery_required"
                    result["stopped_reason"] = "history_recovery_required"
                result["skipped"].append(_skip_line(row, code, "conflict"))
                if result["stopped_reason"] is None:
                    result["stopped_reason"] = "conflict"
                stopped = True
                continue

            if outcome["kind"] == "empty":
                try:
                    db_recovery.resolve(
                        journal["recovery_id"], resolution=None,
                        error_detail="empty_revert",
                    )
                except Exception as exc:
                    _require_recovery(journal, exc)
                    result["blocked_reason"] = "history_recovery_required"
                    result["stopped_reason"] = "history_recovery_required"
                    stopped = True
                result["skipped"].append(_skip_line(row, code, "empty_revert"))
                continue

            git_sha = outcome["commit"]
            try:
                db_recovery.mark_git_applied(journal["recovery_id"], git_sha)
                journal = db_recovery.by_recovery_id(journal["recovery_id"]) or journal
                _finalize_reapply(journal, row, git_sha)
            except Exception as finalize_error:
                journal = db_recovery.by_recovery_id(journal["recovery_id"]) or journal
                if _compensate_reapply(session, journal, git_sha, finalize_error):
                    result["skipped"].append(_skip_line(row, code, "compensated"))
                    result["stopped_reason"] = "recovery_compensated"
                else:
                    _require_recovery(journal, finalize_error)
                    result["blocked_reason"] = "history_recovery_required"
                    result["stopped_reason"] = "history_recovery_required"
                stopped = True
                continue

            result["reapplied"].append(_reapply_line(row, code, git_sha))

        result["retryable"] = False
        return result
    finally:
        git_service.close_cancel_session(session)

def restore_for_return(group_id: str, restored_doc_ids: Iterable[str]) -> dict[str, Any]:
    """The forward restore's reapply — the mirror of :func:`cancel_for_reopen`.

    Runs AFTER the document transaction has committed, never inside it: git is slow, it
    takes the project lock, and the rewind side already split for exactly that reason.
    """
    return reapply_tr_commits(group_id, restored_doc_ids)


def reapply_retry(group_id: str) -> dict[str, Any]:
    """The Git status panel's "restore the source again" button — cancel_retry's mirror.

    Deliberately does NOT read the return point. A completed forward restore deletes it
    (`return_point_cleared`), so a retry hung off the snapshot would answer "nothing to do"
    in precisely the case that needs an answer: the documents came forward, the source did
    not, and the return point is gone. The targets are instead every canceled row of the
    group whose document is approved right now, and the "no newer live row" condition
    inside :func:`~flowgate.delivery.report.repository.tr_commit_ledger.reappliable_rows` is what keeps
    that from applying anything twice.

    Touches no document.
    """
    doc_ids: list[str] = []
    seen: set[str] = set()
    for row in db_ledger.list_by_group(group_id):
        doc_id = row.get("doc_id")
        if not doc_id or doc_id in seen or row.get("state") != "canceled":
            continue
        seen.add(doc_id)
        doc = db_docs.get_by_id(doc_id)
        if doc and (doc.get("doc_review_status") or "") == "approved":
            doc_ids.append(doc_id)
    if not doc_ids:
        result = empty_restore_result()
        result["attempted"] = True
        return result
    return reapply_tr_commits(group_id, doc_ids)
