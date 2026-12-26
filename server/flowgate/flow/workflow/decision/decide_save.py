"""Workflow decision save of the decision service: the report steps added to a decided sequence,
the audit trail of a forced encoding, and decide_workflow itself."""
from __future__ import annotations

import json as _json
from contextlib import contextmanager
from typing import Optional

from flowgate.account.identity.repository.users import SYSTEM_USER_ID
from flowgate.workspace.document.repository import documents as db_documents
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.infra.db.connection import get_store, in_transaction
from flowgate.workspace.document.repository.document_type_labels import get_type_name
from flowgate.flow.workflow.decision.service import (
    AUTO_REPORT_MAP,
    SERVER_ASSEMBLED_REPORT_TYPES,
    _log,
    _reject_corrupted_labels,
    force_encoding_reason_accepted,
)
from flowgate.flow.workflow.decision.sequence_query import _normalized_sequence_note


def _log_force_encoding_reason(
    doc_id: str, doc: Optional[dict], reason: str, actor_user_id: Optional[str] = None
) -> None:
    """Best-effort audit trail for a bypass.

    The workflow sequence tables have no meta column, so — like the chat path — the
    reason goes to db_events. Never blocks the write it guards: inside the caller's
    transaction a failed INSERT is undone to its own savepoint.
    """
    try:
        import json as _json

        from flowgate.flow.workflow.repository import workflow_events as _db_events

        with _best_effort_savepoint("force_encoding_reason"):
            _db_events.create({
                "event_type": "action_taken",
                "project_id": (doc or {}).get("project_id"),
                "group_id": (doc or {}).get("group_id"),
                "document_id": None,
                "actor_user_id": actor_user_id or SYSTEM_USER_ID,
                "from_state": None,
                "to_state": None,
                "metadata": _json.dumps(
                    {
                        "action_code": "force_encoding_reason_used",
                        "path": "workflow_sequence",
                        "doc_id": doc_id,
                        "reason": reason,
                    },
                    ensure_ascii=False,
                ),
            })
    except Exception:  # noqa: BLE001 — audit trail must never block the write
        _log.warning("force_encoding_reason event failed for %s", doc_id, exc_info=True)


def expand_steps_with_reports(sequence: list[dict], locale: str = "ko") -> list[dict]:
    """Ensure every instruction step is immediately followed by its report step.

    Idempotent: a sequence that already places the report right after the instruction
    (as the client modal submits) passes through unchanged; a bare sequence (as an AI
    worker submits) gets the report steps inserted. Inserted items are labeled from the
    document type table, and the whole list is renumbered so ``id`` stays contiguous.
    """
    # Work on copies: an attached report is filled in below before its own pass appends it.
    items = [dict(item) for item in sequence]
    expanded: list[dict] = []
    for idx, item in enumerate(items):
        expanded.append(item)
        report_type = AUTO_REPORT_MAP.get((item.get("type") or "").upper())
        if not report_type:
            continue
        nxt = items[idx + 1] if idx + 1 < len(items) else None
        if nxt is not None and (nxt.get("type") or "").upper() == report_type:
            # Report already attached (e.g. client modal) — don't duplicate. the earlier implementation (O0):
            # an automatic report row belongs to its instruction's card, so a new one (no
            # ``item_id``) always takes that card id — whether the payload left it out or
            # named a different one. The report is ``nxt`` — ``expanded[-1]`` is still the
            # instruction here; the report is appended on the next pass. A report naming its
            # row (``item_id``) is an existing row and keeps what that row says.
            if (
                nxt.get("item_id") is None
                and nxt.get("source_wp_card_id") != item.get("source_wp_card_id")
            ):
                nxt["source_wp_card_id"] = item.get("source_wp_card_id")
            continue
        expanded.append({
            "type": report_type,
            "label": get_type_name(report_type, locale),
            # a worker omits automatic report rows from PATCH items.
            # Rebuilding that row must not erase the instruction handoff the report runs with.
            # a server-assembled row has no handoff to inherit —
            # nobody instructed it, the server builds it from the test result. Same constant as
            # the provider line below, so the two can never drift apart again.
            "note": (
                "" if report_type in SERVER_ASSEMBLED_REPORT_TYPES
                else _normalized_sequence_note(item.get("note"))
            ),
            # the source pair is NOT withheld from a server-assembled row.
            # An automatic report belongs to the same poured plan revision as its instruction,
            # so plan_revision_freshness() has to be able to see it too.
            "source_doc_id": item.get("source_doc_id"),
            "source_revision_no": item.get("source_revision_no"),
            "provider_id": (
                None if report_type in SERVER_ASSEMBLED_REPORT_TYPES
                else item.get("provider_id")
            ),
            "provider_display_name": (
                None if report_type in SERVER_ASSEMBLED_REPORT_TYPES
                else item.get("provider_display_name")
            ),
            "review_count": (
                0 if report_type in SERVER_ASSEMBLED_REPORT_TYPES
                else int(item.get("review_count") or 0)
            ),
            "reviewer_provider_id": (
                None if report_type in SERVER_ASSEMBLED_REPORT_TYPES
                else item.get("reviewer_provider_id")
            ),
            "reviewer_provider_display_name": (
                None if report_type in SERVER_ASSEMBLED_REPORT_TYPES
                else item.get("reviewer_provider_display_name")
            ),
            # Never fold pre-instruction onto a result row.
            "pre_instruction_text": None,
            "pre_instruction_attachment": None,
            # the report row belongs to the same card.
            "source_wp_card_id": item.get("source_wp_card_id"),
        })
    for new_id, item in enumerate(expanded, start=1):
        item["id"] = new_id
    return expanded


# ── Workflow decision save ────────────────────────────────────────────────────────

@contextmanager
def _best_effort_savepoint(name: str):
    """A best-effort write inside an open transaction: its failure rolls back to the savepoint
    instead of aborting the caller's transaction. Outside a transaction it is a plain block."""
    if not in_transaction():
        yield
        return
    store = get_store()
    store._execute(f"SAVEPOINT {name}")
    try:
        yield
    except BaseException:
        store._execute(f"ROLLBACK TO SAVEPOINT {name}")
        store._execute(f"RELEASE SAVEPOINT {name}")
        raise
    store._execute(f"RELEASE SAVEPOINT {name}")


def decide_workflow(
    doc_id: str,
    doc_class: str,
    sequence: list[dict],
    force_encoding_reason: Optional[str] = None,
    locale: str = "ko",
    actor_user_id: Optional[str] = None,
) -> dict:
    """Save the workflow decision (one-time initial call).

    Parameters
    ----------
    doc_id : str
        Target document canonical ID (e.g. R016)
    doc_class : str
        Classification (R / Q / B)
    sequence : list[dict]
        Sequence item list (P002 §2-1 format)
    actor_user_id : str | None
        User who decided (a worker token's issuer), named by the recorded events

    Returns
    -------
    dict
        P002 §2-2 response format

    Raises
    ------
    LookupError
        "doc_not_found:{doc_id}" — document not found
    ValueError
        "already_decided:{doc_id}" — sequence already decided
    """
    doc = db_documents.get_by_id(doc_id)
    if doc is None:
        raise LookupError(f"doc_not_found:{doc_id}")

    existing = db_wfseq.get_sequence_by_doc_id(doc_id)
    if existing is not None:
        raise ValueError(f"already_decided:{doc_id}")

    # Attach report steps (NR/TR/TSR) so the AI decision path matches the client modal.
    sequence = expand_steps_with_reports(sequence)

    # reject a corrupted step label outright instead of the previous
    # silent _safe_label swap, which discarded what the sender meant to write without
    # telling them (against proposal 3's "reject on the spot" intent). Runs before
    # insert_sequence below — a rejection here leaves no partial sequence behind.
    _reject_corrupted_labels(sequence, force_encoding_reason, locale)
    if force_encoding_reason_accepted(force_encoding_reason):
        _log_force_encoding_reason(doc_id, doc, force_encoding_reason, actor_user_id)

    store = get_store()
    with store.transaction():
        db_wfseq.insert_sequence(doc_id)
        seq_row = db_wfseq.get_sequence_by_doc_id(doc_id)
        seq_id = seq_row["id"]
        for idx, item in enumerate(sequence):
            db_wfseq.insert_sequence_item(
                sequence_id=seq_id,
                item_seq=item["id"],
                type_=item["type"],
                # already validated above — not corrupted, so no
                # fallback swap is needed (label=_safe_label removed, the review mode).
                label=item["label"] or "",
                doc_class=doc_class,
                sort_order=idx,
            )

    db_documents.update(
        doc_id,
        {
            "workflow_steps": _json.dumps([item["type"] for item in sequence]),
            "doc_review_status": "wf_in_progress",
        },
    )

    # record an explicit "start" signal now that the document
    # entered wf_in_progress. This feeds the dashboard state board only (get_work_state_summary);
    # it is intentionally NOT a notification-feed event. Never let an event-log failure break the
    # decision itself — the workflow is already persisted above. Inside a caller's transaction (the
    # Graph Flow guard of an unassigned Flow) a failed INSERT would abort it on PostgreSQL, so the
    # signal runs under its own savepoint and only its own write is lost.
    try:
        from flowgate.flow.workflow.pipeline import event_logger as _event_logger

        with _best_effort_savepoint("work_started_signal"):
            _event_logger.log_work_started(
                project_id=doc["project_id"],
                actor_user_id=doc.get("owner_id") or actor_user_id or SYSTEM_USER_ID,
                document_id=doc["id"],
                doc_id=doc_id,
                group_id=doc.get("group_id"),
            )
    except Exception:  # noqa: BLE001 — state-board signal is best-effort, never fatal
        _log.warning("work_started signal failed for %s", doc_id, exc_info=True)

    # H1: a git-integrated project gets its group branch + worktree provisioned
    # right after the decision is recorded. Runs on a background thread
    # (a first-time clone is network-bound) and reports via git_worktree_ready/failed
    # SSE; H2 (worker-token grant creation) re-guarantees it before any source access.
    # Non-integrated projects: ensure_worktree is a strict no-op.
    try:
        if doc.get("project_id") and doc.get("group_id"):
            from flowgate.delivery.gate.merge import review as _git_service

            _git_service.ensure_worktree_async(
                doc["project_id"],
                doc.get("module") or "default",
                doc["group_id"],
            )
    except Exception:  # noqa: BLE001 — provisioning must never break the decision
        _log.warning("git worktree hook failed for %s", doc_id, exc_info=True)

    head = db_wfseq.get_effective_head(seq_id)
    head_out = None
    if head:
        head_out = {
            "id": head.get("id"),
            "type": head.get("type"),
            "label": head.get("label"),
        }

    return {
        "status": "decided",
        "doc_id": doc_id,
        "sequence_count": len(sequence),
        "head": head_out,
    }
