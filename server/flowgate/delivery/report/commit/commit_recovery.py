"""Recovery of an interrupted TR commit reapply: the durable ``tr_history_recovery`` journal
between Git and the ledger, and the helpers that finish or compensate one reapplied commit.

Split out of ``commit.py``, which imports every name here back, so
``flowgate.delivery.report.commit.commit`` still exports them. This module must not import
``commit`` (that would add an import cycle).
"""
from __future__ import annotations

import logging
from typing import Any

from flowgate.delivery.report.commit.commit_common import commit_subject
from flowgate.delivery.report.repository import tr_commit_ledger as db_ledger
from flowgate.delivery.report.repository import tr_history_recovery as db_recovery
from flowgate.infra.db.connection import get_store
from flowgate.delivery.gate.merge import review as git_service

# The logger of ``commit.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.report.commit.commit")


def _session_head(session: dict) -> str:
    proc = git_service._run_git(
        ["rev-parse", "HEAD"], cwd=session["wt_path"],
        timeout=git_service.GIT_READ_TIMEOUT_SEC,
    )
    sha = (proc.stdout or "").strip()
    if proc.returncode != 0 or len(sha) != 40:
        raise RuntimeError("cannot read reapply worktree HEAD")
    return sha


def _tree_matches(session: dict, ref: str) -> bool:
    if not ref:
        return False
    proc = git_service._run_git(
        ["diff", "--quiet", ref, "HEAD"], cwd=session["wt_path"],
        timeout=git_service.GIT_READ_TIMEOUT_SEC,
    )
    return proc.returncode == 0


def _finalize_reapply(journal: dict, row: dict, git_sha: str) -> dict:
    with get_store().transaction():
        new_row = db_ledger.record_reapply(
            group_id=row["group_id"], doc_id=row["doc_id"],
            commit_sha=git_sha,
            commit_subject=row.get("commit_subject") or "",
            restored_from_id=int(row["id"]),
        )
        if not new_row or new_row.get("state") != "live" or new_row.get("commit_sha") != git_sha:
            raise RuntimeError("reapply ledger finalize did not create the expected live row")
        db_recovery.resolve(
            journal["recovery_id"], resolution="ledger_completed",
        )
    return new_row


def _compensate_reapply(session: dict, journal: dict, git_sha: str, reason: Exception | str) -> bool:
    pre_head = str(journal.get("pre_git_head_sha") or "")
    try:
        if _session_head(session) != git_sha:
            return False
        outcome = git_service.revert_tr_commit(
            session,
            commit_sha=git_sha,
            subject=f"Revert failed reapply {git_sha[:7]}",
            body=(
                "FlowGate automatic compensation: Git reapply succeeded but "
                f"ledger finalize failed. recovery={journal['recovery_id']}"
            ),
        )
        if outcome.get("kind") != "ok":
            return False
        if not _tree_matches(session, pre_head):
            return False
        db_recovery.resolve(
            journal["recovery_id"], resolution="compensated",
            error_detail=str(reason),
        )
        return True
    except Exception:
        _log.warning("tr reapply compensation failed", exc_info=True)
        return False


def _require_recovery(journal: dict, error: Exception | str) -> None:
    try:
        db_recovery.mark_recovery_required(journal["recovery_id"], str(error))
    except Exception:
        # Leaving prepared/git_applied unresolved is itself fail-closed. Never delete
        # the row merely because the phase update also failed.
        _log.warning("tr reapply recovery-required journal update failed", exc_info=True)


def recover_tr_history(group_id: str) -> dict[str, Any]:
    """Resolve durable interrupted reapply state under the same project Git mutex.

    Conservative by design: only a proved pre-Git tree, a recorded git_applied HEAD,
    or a tree already matching the pre-Git state is resolved. Anything ambiguous
    stays recovery_required.
    """
    pending = db_recovery.unresolved_by_group(group_id)
    if not pending:
        return {"status": "clear", "resolved": [], "remaining": []}

    source_rows: dict[int, dict] = {}
    target_shas: list[str] = []
    for journal in pending:
        source = db_ledger.get_by_id(int(journal["source_ledger_row_id"]))
        if source:
            source_rows[int(journal["source_ledger_row_id"])] = source
            if source.get("cancel_commit"):
                target_shas.append(source["cancel_commit"])

    opened = git_service.open_cancel_session(group_id, target_shas)
    if not opened.get("ok"):
        return {
            "status": "blocked",
            "blocked_reason": opened.get("blocked_reason"),
            "resolved": [],
            "remaining": [row["recovery_id"] for row in pending],
        }

    session = opened["session"]
    resolved: list[dict] = []
    try:
        for journal in pending:
            rid = journal["recovery_id"]
            source = source_rows.get(int(journal["source_ledger_row_id"]))
            if (
                not source
                or source.get("group_id") != group_id
                or source.get("doc_id") != journal.get("doc_id")
                or source.get("state") != "canceled"
            ):
                _require_recovery(journal, "source ledger row missing or no longer canceled")
                continue

            head = _session_head(session)
            pre_head = str(journal.get("pre_git_head_sha") or "")
            git_sha = str(journal.get("git_commit_sha") or "")

            if head == pre_head:
                try:
                    db_recovery.resolve(rid, resolution="compensated",
                                        error_detail="recovered before durable Git effect")
                    resolved.append({"recovery_id": rid, "resolution": "compensated"})
                except Exception as exc:
                    _require_recovery(journal, exc)
                continue

            if git_sha and head == git_sha:
                try:
                    _finalize_reapply(journal, source, git_sha)
                    resolved.append({"recovery_id": rid, "resolution": "ledger_completed"})
                    continue
                except Exception as exc:
                    if _compensate_reapply(session, journal, git_sha, exc):
                        resolved.append({"recovery_id": rid, "resolution": "compensated"})
                        continue
                    _require_recovery(journal, exc)
                    continue

            # A compensation may have committed another SHA while restoring exactly
            # the pre-reapply tree. Tree equality is enough to prove inactive source
            # effect; history identity is not rewritten.
            if pre_head and _tree_matches(session, pre_head):
                try:
                    db_recovery.resolve(rid, resolution="compensated",
                                        error_detail="recovered from compensated tree")
                    resolved.append({"recovery_id": rid, "resolution": "compensated"})
                except Exception as exc:
                    _require_recovery(journal, exc)
                continue

            _require_recovery(journal, "cannot prove ledger completion or compensation")
    finally:
        git_service.close_cancel_session(session)

    remaining = [row["recovery_id"] for row in db_recovery.unresolved_by_group(group_id)]
    return {"status": "clear" if not remaining else "recovery_required",
            "resolved": resolved, "remaining": remaining}
