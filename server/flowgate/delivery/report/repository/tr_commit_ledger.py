"""TR commit ledger storage (, migration 086).

One row per TR **approval round** — not per document. A TR that was rewound and
approved again gets a second row, and which row is live is read off ``state``
. Rows are never deleted; a cancel writes ``state='canceled'`` onto the
row it cancels. FlowGate is a time machine, not an eraser.

``id`` is the earlier implementation's ``ledger_row_no``: insert order is commit topology order, because
every TR commit is made on the same branch under the project git lock.
Nothing here stores ``seq`` or ``doc_code`` — both move when the workflow is edited,
so every read joins ``documents`` for the value of the moment (DB0008 §2-1/§4-6).

Statements are SQLAlchemy Core and run through ``get_store()._fetch_one/_fetch_all/
_execute``; :func:`reappliable_rows` reads the table twice and stays SQL text.
"""
from __future__ import annotations

import json
from typing import Any, Iterable, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_l = tables.tr_commit_ledger.c
_d = tables.documents.c
_ggs = tables.group_git_state.c
_a = tables.graph_node_attempts.c

# ``integration_reason`` of an attempt that only moved the Flow branch forward to the upstream's commit. Its row names
# that commit, which the upstream made and not the group.
FORWARD_PULL_REASON = "fast_forward"

STATE_VALUES = ("no_commit", "live", "canceled")
# closed this set;  mirrors it in a CHECK. Nothing may add a
# seventh code without going back through P.
SKIP_REASONS = (
    "no_changes", "artifacts_only", "git_inactive",
    "no_worktree", "git_busy", "commit_failed",
)
# blocked_reason + its sub-reason, parked on group_git_state because they
# belong to the group, not to one TR row (DB0008 §2-2).
BLOCK_REASONS = ("git_inactive", "already_merged", "no_worktree", "git_busy")


def get_by_id(row_id: int) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.tr_commit_ledger).where(_l.id == row_id)
    )


def by_attempt(attempt_id: str) -> Optional[dict]:
    """the durable result, including the no-change case."""
    # The column is nullable and ``== None`` would match a stored NULL: no attempt matches no row.
    held = sa.null() if attempt_id is None else _l.attempt_id == attempt_id
    return get_store()._fetch_one(sa.select(tables.tr_commit_ledger).where(held))


def _latest_for_doc(doc_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.tr_commit_ledger).where(_l.doc_id == doc_id).order_by(_l.id.desc())
    )


def ownership_rows(group_id: str) -> list[dict[str, Any]]:
    """Uncapped ledger rows needed to derive current TR2 active ownership.

    This is deliberately separate from list_by_group(), whose LIMIT is a UI/read-model
    concern and must never truncate an authorization decision. Terminal-reopened rows
    remain visible here because state='live' still means their source effect survives.
    """
    return get_store()._fetch_all(
        sa.select(_l.id, _l.group_id, _l.doc_id, _l.state, _l.restored_from_id,
                  _l.reopened_terminal_at, _d.type_code.label("doc_type_code"))
        .select_from(tables.tr_commit_ledger)
        .outerjoin(tables.documents, _d.doc_id == _l.doc_id)
        .where(_l.group_id == group_id)
        .order_by(_l.id)
    )


# ── writes (DB0008 §4.1) ──────────────────────────────────────────────────────

def record_commit(
    *, group_id: str, doc_id: str, commit_sha: str, commit_subject: str,
    attempt_id: Optional[str] = None, node_key: Optional[str] = None,
) -> Optional[dict]:
    """The approval made a commit — one ``live`` row (DB0008 §4-1 first form)."""
    now = now_iso()
    get_store()._execute(sa.insert(tables.tr_commit_ledger).values(
        group_id=group_id, doc_id=doc_id, state='live', commit_sha=commit_sha, commit_subject=commit_subject,
        cancel_attempt_log='[]', created_at=now, updated_at=now, attempt_id=attempt_id, node_key=node_key))
    return _latest_for_doc(doc_id)


def move_live_commit(attempt_id: str, commit_sha: str, commit_subject: str) -> int:
    """The attempt's ``live`` row names a later commit of the same card: work gathered into it. Affected rows."""
    held = sa.null() if attempt_id is None else _l.attempt_id == attempt_id
    return get_store()._execute_affected(
        sa.update(tables.tr_commit_ledger).where(held, _l.state == 'live')
        .values(commit_sha=commit_sha, commit_subject=commit_subject, updated_at=now_iso()))


def record_reapply(
    *, group_id: str, doc_id: str, commit_sha: str, commit_subject: str,
    restored_from_id: int,
) -> Optional[dict]:
    """The forward restore put this TR's source back — a NEW ``live`` row.

    Deliberately not a state change on the canceled row. That row's entire content is
    "this commit existed and was reverted"; flipping it back to ``live`` would make the
    rewind disappear from the record, which is the history edit the design K5 refuses. So the
    ledger grows the same way git does: 085 wrote the commit, the cancel wrote the revert,
    and this writes the revert of the revert, each one still readable afterwards.

    ``restored_from_id`` names the canceled row this one put back. It is what lets a
    screen distinguish "this step was committed" from "this step was committed, reverted
    and restored" — two live rows for one document are otherwise identical.
    """
    now = now_iso()
    get_store()._execute(sa.insert(tables.tr_commit_ledger).values(
        group_id=group_id, doc_id=doc_id, state='live', commit_sha=commit_sha, commit_subject=commit_subject,
        restored_from_id=int(restored_from_id), cancel_attempt_log='[]', created_at=now, updated_at=now))
    return _latest_for_doc(doc_id)


def record_no_commit(
    *, group_id: str, doc_id: str, skip_reason: str,
    attempt_id: Optional[str] = None, node_key: Optional[str] = None,
) -> Optional[dict]:
    """The approval made no commit — one ``no_commit`` row carrying why.

    K3 is the whole reason this row exists at all: "the TR changed no source" and
    "the commit could not even be attempted" must stay distinguishable later, when
    a rewind reports that there was nothing to cancel.
    """
    now = now_iso()
    get_store()._execute(sa.insert(tables.tr_commit_ledger).values(
        group_id=group_id, doc_id=doc_id, state='no_commit', skip_reason=skip_reason, cancel_attempt_log='[]',
        created_at=now, updated_at=now, attempt_id=attempt_id, node_key=node_key))
    return _latest_for_doc(doc_id)


# ── reads ─────────────────────────────────────────────────────────────────────

def live_rows(group_id: str, doc_ids: Iterable[str]) -> list[dict[str, Any]]:
    """G1 — the cancel targets, newest commit first.

    Ordered by ``id DESC`` and NOT by seq: a TR that was rewound and re-approved
    has a small seq but a late commit, and reverts must peel the newest one first.

    Excludes rows:func:`mark_terminal_reopened` has already marked. A
    terminal row's commit is buried under a merge — no reset can ever reach it as a
    contiguous HEAD suffix — so offering it here would only ever end in
    ``unsafe_suffix``. It is not live-for-cancel-purposes even though ``state`` still
    says ``live``; that column is the historical-fact flag, not this one's.
    """
    ids = [d for d in doc_ids if d]
    if not ids:
        return []
    return get_store()._fetch_all(
        sa.select(_l.id, _l.group_id, _l.doc_id, _l.commit_sha, _l.commit_subject, _l.state)
        .where(_l.group_id == group_id, _l.state == 'live', _l.reopened_terminal_at.is_(None), _l.doc_id.in_(ids))
        .order_by(_l.id.desc())
    )


def revert_pending_doc_ids(group_id: str) -> list[str]:
    """(RC3) — TR2 documents of this group that are reopened (not approved)
    while their own approval commit is still live and cancelable, in doc_id order.

    One query for the whole group: the workflow boundaries (reopen, approve, next-empty)
    ask "is anything in this group still waiting for its commit cancel?". Terminal rows
    are excluded for the same reason :func:`live_rows` excludes them.
    """
    rows = get_store()._fetch_all(
        sa.select(_l.doc_id).distinct()
        .select_from(tables.tr_commit_ledger)
        .join(tables.documents, _d.doc_id == _l.doc_id)
        .where(_l.group_id == group_id, _l.state == 'live', _l.reopened_terminal_at.is_(None),
               _d.type_code == 'TR2', sa.func.coalesce(_d.doc_review_status, '') != 'approved')
        .order_by(_l.doc_id)
    )
    return [r["doc_id"] for r in rows]


def latest_reopened_subject(group_id: str, doc_id: str) -> Optional[str]:
    """Return the durable subject of the most recent prior approval round this
    document's Time Machine reopen left behind, whichever of the two shapes it took.

    Two disjoint sources, both meaning "a reopen happened and nothing overrode the
    subject since":

    * ``state = 'canceled' AND cancel_commit IS NULL AND cancel_reason IS NULL`` — a
      plain live rewind's ``uncommit_tr_suffix`` row. Excludes revert-based
      cancels ('s forward-restore counterpart writes a real ``cancel_commit``), which
      are a different feature's rows and never meant subject reuse.
    * ``state = 'live' AND reopened_terminal_at IS NOT NULL`` — a merged/pushed terminal
      reopen's row. Nothing was uncommitted — the row is
      still ``live`` because the commit is permanent history — but the reopen happened just
      the same and the same default applies: reuse the subject unless the document now
      carries an explicit replacement draft.
    """
    row = get_store()._fetch_one(
        sa.select(_l.commit_subject)
        .where(_l.group_id == group_id, _l.doc_id == doc_id, sa.or_(
            sa.and_(_l.state == 'canceled', _l.cancel_commit.is_(None), _l.cancel_reason.is_(None)),
            sa.and_(_l.state == 'live', _l.reopened_terminal_at.is_not(None))))
        .order_by(_l.id.desc()).limit(1)
    )
    return row.get("commit_subject") if row else None


def mark_terminal_reopened(row_id: int) -> bool:
    """this row's commit is baked into base by a merge/push, so a Time
    Machine reopen may not uncommit it. Record that its cycle closed here instead of
    writing ``state='canceled'``, which would claim, falsely, that the commit was
    reverted (K5 — the ledger never misstates git history).

    The row otherwise stays ``live`` and keeps its ``commit_sha`` forever — the content
    is permanent, merged history. ``reopened_terminal_at`` is the only thing that
    changes: it is what takes the row out of :func:`live_rows`'s cancel-target set and
    makes its subject reusable by :func:`latest_reopened_subject` on the reapproval that
    follows.

    Idempotent by construction — a terminal reopen carries no per-attempt payload (no
    cancel commit, no reason code) the way a real cancel does, so a row already marked
    and one just marked by this call are indistinguishable and equally correct to report
    as terminal. Returns whether the row ended up terminal, not whether THIS call was
    the one that set it.
    """
    now = now_iso()
    get_store()._execute(
        sa.update(tables.tr_commit_ledger)
        .where(_l.id == row_id, _l.state == 'live', _l.reopened_terminal_at.is_(None))
        .values(reopened_terminal_at=now, updated_at=now)
    )
    row = get_by_id(row_id)
    return bool(row) and row.get("reopened_terminal_at") is not None


def reappliable_rows(group_id: str, doc_ids: Iterable[str]) -> list[dict[str, Any]]:
    """K11 — the canceled rows a forward restore looks at, in peel order.

    Returns EVERY canceled row of the region, not only the ones that can be put back,
    with the two disqualifiers carried on the row so the caller can report them instead
    of dropping them. Silent truncation is what the earlier implementation forbids: a step whose source
    stayed reverted must say why, and a row filtered out inside this query has no way to.

    * ``newer_live`` > 0 — a later ``live`` row exists for the same document, i.e. the
      person redid that step by hand after the rewind and its commit is already in the
      tree. Reapplying would apply the same work twice (caller: ``superseded``).
    * ``cancel_commit IS NULL`` — the cancel was an empty revert, so there is no commit to
      peel back off (caller: ``no_cancel_commit``).

    Ordering is the exact inverse of the cancel's, and that one sentence is the whole
    rule: the cancel walked ``id DESC`` and laid its revert commits newest-original-first,
    so the LAST revert it laid down (the row with the SMALLEST id) is the one sitting on
    top of the tree, and that is the one that has to come off first. Across two separate
    rewinds the later batch sits above the earlier one, hence ``canceled_at DESC`` before
    ``id ASC``.
    """
    ids = [d for d in doc_ids if d]
    if not ids:
        return []
    placeholders = ", ".join("?" for _ in ids)
    return get_store()._fetch_all(
        "SELECT l.id, l.group_id, l.doc_id, l.state, l.commit_sha, l.commit_subject, "
        "       l.cancel_commit, l.cancel_reason, l.canceled_at, "
        "       (SELECT COUNT(*) FROM tr_commit_ledger n "
        "          WHERE n.doc_id = l.doc_id AND n.state = 'live' AND n.id > l.id) "
        "         AS newer_live "
        "FROM tr_commit_ledger l "
        f"WHERE l.group_id = ? AND l.state = 'canceled' AND l.doc_id IN ({placeholders}) "
        "ORDER BY l.canceled_at DESC, l.id ASC",
        [group_id, *ids],
    )


def newest_live_id_by_doc(doc_ids: Iterable[str]) -> dict[str, int]:
    """``doc_id -> the id of its newest live row``, for the cancel retry's row filter.

    A document that was re-approved after a failed cancel has TWO live rows: the stale one
    the cancel never managed to revert, and the fresh one the re-approval just committed.
    Only the fresh one is off limits, and this is how the caller names it — see
    :func:`~flowgate.delivery.report.commit.commit.cancel_retry`.
    """
    ids = [d for d in doc_ids if d]
    if not ids:
        return {}
    rows = get_store()._fetch_all(
        sa.select(_l.doc_id, sa.func.max(_l.id).label("newest_id"))
        .where(_l.state == 'live', _l.doc_id.in_(ids))
        .group_by(_l.doc_id)
    )
    return {
        row["doc_id"]: int(row["newest_id"])
        for row in rows
        if row.get("doc_id") and row.get("newest_id") is not None
    }


def blocks_by_group(group_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """``group_id -> the last time a cancel/reapply gate refused`` (085's three columns).

    One query for the whole Git status panel. The columns are shared by both directions on
    purpose: they answer "why did git refuse this group last time", and the person reading
    the panel needs the same sentence whichever button produced it.
    """
    ids = [g for g in group_ids if g]
    if not ids:
        return {}
    rows = get_store()._fetch_all(
        sa.select(_ggs.group_id, _ggs.last_cancel_block_reason, _ggs.last_cancel_block_sub,
                  _ggs.last_cancel_block_at)
        .where(_ggs.group_id.in_(ids))
    )
    return {row["group_id"]: row for row in rows if row.get("group_id")}


def latest_by_doc(doc_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """``doc_id -> the newest row that actually made a commit``, for the strip marker.

    One query for the whole strip (the N+1 lesson of the review). Ascending
    order makes the last write per doc_id win, i.e. the highest id.

    ``no_commit`` rows are filtered out **in the query**, not after it. Taking the
    newest row of any kind would hide a real commit: a TR that was rewound and
    re-approved while git was busy gets a fresh `no_commit` row on top of its still-live
    commit, and the cell would go blank even though that commit is right there in the
    branch. The marker answers "does this step have a source commit", so the newest row
    that has one is the answer.
    """
    ids = [d for d in doc_ids if d]
    if not ids:
        return {}
    rows = get_store()._fetch_all(
        sa.select(_l.id, _l.group_id, _l.doc_id, _l.state, _l.commit_sha, _l.commit_subject,
                  _l.cancel_commit, _l.cancel_reason, _l.skip_reason, _l.restored_from_id, _l.created_at)
        .where(_l.doc_id.in_(ids), _l.state.in_(['live', 'canceled']), _l.reopened_terminal_at.is_(None))
        .order_by(_l.id)
    )
    latest: dict[str, dict[str, Any]] = {}
    for row in rows:
        latest[row["doc_id"]] = row
    return latest


def list_by_group(group_id: str, limit: int = 200) -> list[dict[str, Any]]:
    """A group's ledger, newest first, joined to the document of the moment.

    ``doc_code`` is assembled by the caller from ``seq``/``type_code`` (DB0008 §4-6
    — the three dialects spell string formatting differently and the application
    already assembles the same short code elsewhere).
    """
    return get_store()._fetch_all(
        sa.select(_l.id, _l.doc_id, _l.state, _l.commit_sha, _l.commit_subject,
                  _l.skip_reason, _l.cancel_commit, _l.cancel_reason, _l.canceled_at,
                  _l.restored_from_id, _l.reopened_terminal_at, _l.created_at,
                  _d.seq, _d.type_code, _d.title)
        .select_from(tables.tr_commit_ledger)
        .outerjoin(tables.documents, _d.doc_id == _l.doc_id)
        .where(_l.group_id == group_id)
        .order_by(_l.id.desc())
        .limit(limit)
    )


def list_by_groups(group_ids: Iterable[str], limit: int = 400) -> list[dict[str, Any]]:
    """Same rows as :func:`list_by_group`, for several groups in ONE query.

    The Git status panel asks for every active slot at once; a per-slot call here is
    the N+1 that the review pulled out of this very screen.
    """
    ids = [g for g in group_ids if g]
    if not ids:
        return []
    return get_store()._fetch_all(
        sa.select(_l.id, _l.group_id, _l.doc_id, _l.state, _l.commit_sha, _l.commit_subject,
                  _l.skip_reason, _l.cancel_commit, _l.cancel_reason, _l.canceled_at,
                  _l.restored_from_id, _l.reopened_terminal_at, _l.created_at,
                  _d.seq, _d.type_code, _d.title)
        .select_from(tables.tr_commit_ledger)
        .outerjoin(tables.documents, _d.doc_id == _l.doc_id)
        .where(_l.group_id.in_(ids))
        .order_by(_l.id.desc())
        .limit(limit)
    )


def commit_rows_by_group(group_id: str) -> list[dict[str, Any]]:
    """The rewind preview's rows — every round that actually made a commit (DB0008 §4-6).

    ``no_commit`` rows are filtered in the query: the preview draws a step line per
    *commit*, and a round that changed no source is drawn from the absence of a row
    ("No source changes"), not from a row saying so (P0006 §2 introduction).

    Ordered by the document's ``seq`` because the dialog lists steps in workflow order,
    not in commit order — the cancel loop is the one that needs ``id DESC``
    (:func:`live_rows`), and mixing the two orders is how a preview ends up disagreeing
    with what the cancel actually does.
    """
    return get_store()._fetch_all(
        sa.select(_l.id, _l.doc_id, _l.state, _l.commit_sha, _l.commit_subject,
                  _l.cancel_commit, _l.cancel_reason, _l.restored_from_id, _d.seq, _d.type_code)
        .select_from(tables.tr_commit_ledger)
        .join(tables.documents, _d.doc_id == _l.doc_id)
        .where(_l.group_id == group_id, _l.state.in_(['live', 'canceled']), _l.reopened_terminal_at.is_(None))
        .order_by(_d.seq, _l.id)
    )


def group_commit_evidence(group_id: str) -> list[dict[str, Any]]:
    """Every commit this group's ledger ever recorded, for work-base floor checks.

    (rule 6): unlike:func:`commit_rows_by_group`
    this keeps terminal-reopened rows and needs no document join — a recorded group
    commit is evidence of group work whatever happened to its document afterwards.
    Not the rows of a pull that made no commit (``FORWARD_PULL_REASON``): their commit
    is the work base's own, and as group work it would refuse every later update.
    Ordered by ``id`` (ledger order = commit order).
    """
    forwarded = sa.exists(sa.select(_a.attempt_id).where(
        _a.attempt_id == _l.attempt_id, _a.integration_reason == FORWARD_PULL_REASON))
    return get_store()._fetch_all(
        sa.select(_l.id, _l.commit_sha, _l.cancel_commit, _l.created_at)
        .where(_l.group_id == group_id, _l.state.in_(['live', 'canceled']), _l.commit_sha.is_not(None), ~forwarded)
        .order_by(_l.id)
    )


# ── cancel-side writes ( ~, the earlier implementation "immediately per row") ─────────────

def is_canceled(row_id: int) -> bool:
    """Has this row already been canceled? Checked per row inside the revert loop.

    K6 forbids a revert of a revert, and the ledger is the only place that
    knows a commit was already peeled off — git itself would happily revert it twice.
    """
    row = get_store()._fetch_one(sa.select(_l.state).where(_l.id == row_id))
    return bool(row) and row.get("state") == "canceled"


def mark_canceled(
    row_id: int, *, cancel_commit: Optional[str], reason: Optional[str] = None
) -> bool:
    """Write the cancel onto the row it cancels. Returns whether THIS call did it.

    ``WHERE state = 'live'`` closes the window between the caller's
    :func:`is_canceled` check and this statement (DB0008 §4-3). ``_execute`` reports
    no row count, so the outcome is read back from the row: if it now carries our
    cancel commit (or our ``empty_revert`` reason) the write was ours, and if another
    writer got there first the caller reclassifies the row as ``already_canceled``
    instead of claiming a cancel it did not make.

    The row is never deleted and ``commit_sha`` is left intact — "this commit existed
    and was reverted" is the fact being recorded.
    """
    now = now_iso()
    get_store()._execute(
        sa.update(tables.tr_commit_ledger).where(_l.id == row_id, _l.state == 'live')
        .values(state='canceled', cancel_commit=cancel_commit, cancel_reason=reason,
                canceled_at=now, updated_at=now)
    )
    row = get_by_id(row_id)
    if not row or row.get("state") != "canceled":
        return False
    if cancel_commit is not None:
        return row.get("cancel_commit") == cancel_commit
    return row.get("cancel_reason") == reason and not row.get("cancel_commit")


def record_cancel_attempt(row_id: int, *, failed_reason: str) -> None:
    """Append one failed cancel attempt to the row's log; the row stays ``live``.

    The response collapses every revert failure into one ``conflict`` code (the plan
    §5-4 closed that set), so the distinction between a conflict, a failed commit and
    a timeout has to live somewhere — it lives here, per attempt, with a timestamp.

    Read-modify-write in Python rather than a dialect JSON function: SQLite, Postgres
    and MySQL spell array append three different ways, and this row is already
    serialized by the project git lock (DB0008 §4-4).
    """
    row = get_by_id(row_id)
    if not row:
        return
    try:
        log = json.loads(row.get("cancel_attempt_log") or "[]")
        if not isinstance(log, list):
            log = []
    except (TypeError, ValueError):
        log = []
    now = now_iso()
    log.append({"at": now, "reason": failed_reason})
    get_store()._execute(
        sa.update(tables.tr_commit_ledger).where(_l.id == row_id)
        .values(cancel_attempt_log=json.dumps(log, ensure_ascii=False), updated_at=now)
    )


def record_block(group_id: str, reason: str, sub: Optional[str] = None) -> None:
    """The group-level "the cancel gate refused, and why" (DB0008 §4-5).

    Only the three diagnostic columns are written — never ``status`` — so recording
    why a cancel was skipped can never move the group's git state. A group that never
    enabled git has no ``group_git_state`` row and this quietly updates nothing, which
    is correct: there is no git state to annotate (DB0008 §5-2).
    """
    # SQLite lets this key be NULL and ``== None`` would match it: no group id matches no row.
    named = sa.null() if group_id is None else _ggs.group_id == group_id
    get_store()._execute(
        sa.update(tables.group_git_state).where(named)
        .values(last_cancel_block_reason=reason, last_cancel_block_sub=sub, last_cancel_block_at=now_iso())
    )


def counts_by_group(group_ids: Iterable[str]) -> dict[str, dict[str, int]]:
    """``group_id -> {live, canceled, no_commit}`` in one query (panel badges)."""
    ids = [g for g in group_ids if g]
    if not ids:
        return {}
    rows = get_store()._fetch_all(
        sa.select(_l.group_id, _l.state, sa.func.count().label("n"))
        .where(_l.group_id.in_(ids))
        .group_by(_l.group_id, _l.state)
    )
    counts: dict[str, dict[str, int]] = {}
    for row in rows:
        bucket = counts.setdefault(
            row["group_id"], {"live": 0, "canceled": 0, "no_commit": 0}
        )
        state = row.get("state")
        if state in bucket:
            bucket[state] = int(row.get("n") or 0)
    return counts
