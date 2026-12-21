"""Read models of TR commits for the two screens: the workflow strip markers and the Git
status panel summary.

Split out of ``commit.py``, which imports every name here back, so
``flowgate.delivery.report.commit.commit`` still exports them. This module must not import
``commit`` (that would add an import cycle).
"""
from __future__ import annotations

import logging
from typing import Any, Iterable, Optional

from flowgate.delivery.report.commit.commit_common import doc_code
from flowgate.delivery.report.repository import tr_commit_ledger as db_ledger
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.report.commit.commit_cancel import CANCEL_BLOCK_RETRYABLE

# The logger of ``commit.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.report.commit.commit")

# panel_commit_list_max — how many rows the Git status panel shows before it
# folds the rest into "N more". The response never truncates silently: the total travels
# with the list ("no silent truncation").
PANEL_COMMIT_LIST_MAX = 20


# ── read models for the two screens ───────────────────────

def _row_view(row: dict, doc: Optional[dict] = None) -> dict[str, Any]:
    """One ledger row as a screen reads it. Short hashes are cut here (introduction);
    the ledger keeps the full 40 characters."""
    sha = row.get("commit_sha")
    cancel = row.get("cancel_commit")
    return {
        "doc_id": row.get("doc_id"),
        "history_track": "tr2" if (doc or row).get("type_code") == "TR2" else "tr",
        "doc_code": doc_code(doc) if doc is not None else _code_from_row(row),
        "state": row.get("state"),
        "commit": sha[:7] if sha else None,
        "subject": row.get("commit_subject"),
        "skipped_reason": row.get("skip_reason"),
        "cancel_commit": cancel[:7] if cancel else None,
        # K11 — two live rows for one step are otherwise indistinguishable.
        # A boolean, not the raw id: the screen says "restored", it does not join.
        "restored": row.get("restored_from_id") is not None,
        # `state` stays 'live' forever (the
        # commit really happened and was never reverted), but a terminal-reopened
        # row is no longer today's live/cancelable commit for this document; the
        # panel must render it as historical, not as the active step.
        "terminal_reopened": row.get("reopened_terminal_at") is not None,
    }


def _code_from_row(row: dict) -> str:
    seq, type_code = row.get("seq"), (row.get("type_code") or "").upper()
    if seq is None or not type_code:
        return str(row.get("doc_id") or "")
    return f"{int(seq):04d}-{type_code}"


def slot_commit_states(doc_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """``doc_id -> marker state`` for the workflow strip.

    The newest ledger row per document wins — a TR rewound and re-approved shows its
    new commit, not the canceled one. ``no_commit`` rows return nothing at all: a step
    that changed no source stays quiet, which is the point of the marker being absent.
    Never raises — a failed lookup just means no markers, and the strip looks exactly
    as it did before this feature.
    """
    try:
        latest = db_ledger.latest_by_doc(doc_ids)
    except Exception:
        _log.warning("tr commit slot states lookup failed", exc_info=True)
        return {}
    out: dict[str, dict[str, Any]] = {}
    for doc_id, row in latest.items():
        if row.get("state") not in ("live", "canceled"):
            continue
        sha, cancel = row.get("commit_sha"), row.get("cancel_commit")
        out[doc_id] = {
            "state": row.get("state"),
            "commit": sha[:7] if sha else None,
            "subject": row.get("commit_subject"),
            "cancel_commit": cancel[:7] if cancel else None,
            # K11 — the marker comes back to "committed" through the exact same
            # newest-row-wins rule that made it go away; this only lets the hover line
            # say the commit is a restored one rather than a fresh approval.
            "restored": row.get("restored_from_id") is not None,
        }
    return out


def _reapply_pending(rows: list[dict]) -> bool:
    """Is there a canceled commit this group could still put back?

    Computed from the rows already in hand rather than by a second query — this panel
    is where the review pulled an N+1 out, and one more per-slot round trip is
    how that comes back. It answers the same question
    :func:`~flowgate.delivery.report.repository.tr_commit_ledger.reappliable_rows` answers: a canceled
    row with a cancel commit and no newer live row for the same document.

    Bounded by the caller's LIMIT, so on a group with hundreds of rounds this can read
    False while an older row is still restorable. That is the honest direction to be
    wrong in: it hides a button, it never offers one that would do nothing.
    """
    newest_live: dict[str, int] = {}
    for row in rows:
        if row.get("state") != "live":
            continue
        doc_id = row.get("doc_id")
        row_id = int(row.get("id") or 0)
        if row_id > newest_live.get(doc_id, 0):
            newest_live[doc_id] = row_id
    for row in rows:
        if row.get("state") != "canceled" or not row.get("cancel_commit"):
            continue
        if int(row.get("id") or 0) > newest_live.get(row.get("doc_id"), 0):
            return True
    return False


def _last_block(block: Optional[dict]) -> Optional[dict[str, Any]]:
    """The last time the cancel/reapply gate refused this group, with its verdict.

    ``retryable`` is read off the ONE table (:data:`CANCEL_BLOCK_RETRYABLE`) rather than
    re-decided here, so the panel and the result screen can never disagree about whether
    a second press is worth offering.
    """
    reason = (block or {}).get("last_cancel_block_reason")
    if not reason:
        return None
    return {
        "reason": reason,
        "sub": (block or {}).get("last_cancel_block_sub"),
        "at": (block or {}).get("last_cancel_block_at"),
        "retryable": CANCEL_BLOCK_RETRYABLE.get(reason, False),
    }


def _summarize(rows: list[dict], block: Optional[dict] = None) -> dict[str, Any]:
    counts = {"live": 0, "canceled": 0, "no_commit": 0, "terminal_reopened": 0}
    for row in rows:
        # a terminal-reopened row keeps
        # `state = 'live'` (the commit is permanent history) but is no longer the
        # active/cancelable live commit for its document; counting it as `live`
        # here is exactly the miscount the earlier implementation forbids ("latest live marker"
        # must not point at a terminal-reopened C1). It gets its own bucket
        # instead of being dropped, so the panel still accounts for every row.
        if row.get("reopened_terminal_at"):
            counts["terminal_reopened"] += 1
            continue
        state = row.get("state")
        if state in counts:
            counts[state] += 1
    listed = [_row_view(row) for row in rows[:PANEL_COMMIT_LIST_MAX]]
    return {
        **counts,
        "commits": listed,
        "more": max(0, len(rows) - len(listed)),
        # whether the panel may draw [restore the source again] is decided
        # here and sent, not guessed on the screen from the row list.
        "reapply_pending": _reapply_pending(rows),
        "last_block": _last_block(block),
    }


EMPTY_SUMMARY = {
    "live": 0, "canceled": 0, "no_commit": 0, "terminal_reopened": 0, "commits": [], "more": 0,
    "reapply_pending": False, "last_block": None,
    # the parked conflict this group is sitting on, if any. Sent rather than
    # inferred: the panel must not have to guess from a `git_busy` block whether the group
    # is waiting on somebody else's git command or on a conflict of its own.
    "conflict_session": None,
}


def group_commit_summary(group_id: str) -> dict[str, Any]:
    """The Git status panel's per-slot block.

    ``live``/``canceled``/``no_commit`` counts are always exact; ``commits`` carries at
    most PANEL_COMMIT_LIST_MAX rows and ``more`` says how many were folded away, so the
    panel can render "N more" instead of quietly showing a short list.
    """
    try:
        rows = db_ledger.list_by_group(group_id)
        block = db_ledger.blocks_by_group([group_id]).get(group_id)
    except Exception:
        _log.warning("tr commit summary failed for %s", group_id, exc_info=True)
        return dict(EMPTY_SUMMARY)
    return {
        **_summarize(rows, block),
        "conflict_session": git_service.tr_conflict_session(group_id),
    }


def group_commit_summaries(group_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """:func:`group_commit_summary` for a whole panel in one query.

    Groups with no ledger row are absent from the result; the caller substitutes the
    empty summary, so a group that predates this feature renders exactly as before.
    """
    ids = [g for g in group_ids if g]
    if not ids:
        return {}
    try:
        rows = db_ledger.list_by_groups(ids)
        blocks = db_ledger.blocks_by_group(ids)
    except Exception:
        _log.warning("tr commit summaries failed", exc_info=True)
        return {}
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        grouped.setdefault(row.get("group_id"), []).append(row)
    return {
        gid: {
            **_summarize(rows_of, blocks.get(gid)),
            "conflict_session": git_service.tr_conflict_session(gid),
        }
        for gid, rows_of in grouped.items()
    }
