"""Recent-activity items of the dashboard: time and metadata parsing, document and review signals, event normalization.

``service`` re-exports every name defined here.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

_log = logging.getLogger(__name__)

_d = tables.documents.c
_dr = tables.document_reviews.c


def _parse_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value or "").strip()
        if not text:
            raise ValueError("empty timestamp")
        if text.endswith("Z"):
            text = f"{text[:-1]}+00:00"
        parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _utc_iso(value: Any) -> str:
    return _parse_time(value).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _metadata(raw: Any) -> tuple[dict[str, Any], str]:
    text = str(raw or "").strip()
    if not text:
        return {}, ""
    try:
        value = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return {}, text
    return (value if isinstance(value, dict) else {}), text


def _joined_document(row: dict, project_id: str) -> dict | None:
    if row.get("joined_doc_id") and row.get("joined_doc_project_id") == project_id:
        return {
            "doc_id": row["joined_doc_id"],
            "project_id": row["joined_doc_project_id"],
            "group_id": row.get("joined_doc_group_id"),
            "type_code": row.get("joined_doc_type_code"),
            "title": row.get("joined_doc_title"),
        }
    return None


def _document_dto(doc: dict | None) -> dict | None:
    if not doc:
        return None
    return {
        "doc_id": doc["doc_id"],
        "type_code": doc.get("type_code"),
        "title": doc.get("title"),
        # Populated by _attach_review_signals after the item list is
        # built. `verdict` is the latest AI review verdict (pass|issues|hold|null), `finding_count` the
        # number of AI findings, `status` the doc_review_status. The 🔔 feed uses these to paint the
        # trust colour (🟢🟡🔴) and AI badge on each row so "shown as done but needs checking" (AI issues)
        # is flagged in-list — the source is the same document_reviews the triage cockpit reads
        #. Left as null when the document has no review yet.
        "review": None,
    }


def _finding_count(findings: Any) -> int:
    """Number of AI findings recorded on a review (findings is a JSON-array string)."""
    if not findings:
        return 0
    try:
        data = json.loads(findings) if isinstance(findings, str) else findings
    except (ValueError, TypeError):
        return 0
    return len(data) if isinstance(data, list) else 0


def _attach_review_signals(items: list[dict]) -> None:
    """Enrich each item's document DTO with its AI verdict + review status.

    The live feed paints every completed row with a trust colour
    (🟢 pass / 🟡 hold / 🔴 issues) and an AI badge so the user can see "says it is done but needs checking" without
    opening the document. The signals already exist — latest `document_reviews.verdict` + `doc_review_status`
    (same source as the triage cockpit) — so this is a read-only projection: no new column,
    no migration. Defensive by design: a minimal store without a document_reviews table (or a fresh install
    before the first review) simply yields null verdicts and the rows render neutral.
    """
    doc_ids = {
        item["document"]["doc_id"]
        for item in items
        if item.get("document")
    }
    if not doc_ids:
        return
    store = get_store()
    ordered = sorted(doc_ids)

    statuses: dict[str, Any] = {}
    try:
        for row in store._fetch_all(
            sa.select(_d.doc_id, _d.doc_review_status).where(_d.doc_id.in_(ordered))
        ):
            statuses[row["doc_id"]] = row.get("doc_review_status")
    except Exception:  # pragma: no cover - defensive against minimal/legacy stores
        _log.debug("feed review-status enrichment skipped", exc_info=True)

    verdicts: dict[str, dict] = {}
    try:
        for row in store._fetch_all(
            sa.select(_dr.doc_id, _dr.verdict, _dr.findings).where(_dr.doc_id.in_(ordered))
            .order_by(_dr.created_at.desc(), _dr.id.desc())
        ):
            verdicts.setdefault(row["doc_id"], row)  # newest-first → first seen is latest
    except Exception:  # pragma: no cover - table absent in minimal test stores / fresh installs
        _log.debug("feed review-verdict enrichment skipped", exc_info=True)

    for item in items:
        doc = item.get("document")
        if not doc:
            continue
        doc_id = doc["doc_id"]
        review = verdicts.get(doc_id)
        doc["review"] = {
            "status": statuses.get(doc_id),
            "verdict": review.get("verdict") if review else None,
            "finding_count": _finding_count(review.get("findings")) if review else 0,
        }


def _transition(row: dict, *, strip_review_prefix: bool = False) -> dict:
    def clean(value: Any) -> str | None:
        if value is None:
            return None
        text = str(value)
        if strip_review_prefix and text.startswith("review:"):
            return text.removeprefix("review:")
        return text

    return {
        "from_state": clean(row.get("from_state")),
        "to_state": clean(row.get("to_state")),
    }


def _normalize_activity(
    row: dict,
    project_id: str,
    documents: dict[str, dict],
    groups: dict[str, dict],
) -> dict | None:
    metadata, metadata_text = _metadata(row.get("metadata"))
    event_type = row.get("event_type")
    joined_doc = _joined_document(row, project_id)
    doc = joined_doc
    transition = None

    if event_type == "doc_created":
        activity_type = "document_created"
    elif event_type == "action_taken":
        if metadata.get("action_code") != "doc_created" or not metadata.get("doc_id"):
            return None
        activity_type = "document_created"
        doc = documents.get(str(metadata["doc_id"]))
    elif event_type == "doc_edited":
        activity_type = "document_edited"
        metadata_doc_id = metadata.get("doc_id")
        if metadata_doc_id:
            doc = documents.get(str(metadata_doc_id))
    elif event_type == "qna_answered":
        activity_type = "question_answered"
        doc = (
            documents.get(str(metadata.get("a_doc_id")))
            or documents.get(str(metadata.get("q_doc_id")))
        )
        transition = _transition(row)
    elif event_type == "group_approved":
        activity_type = "group_approved"
        doc = None
        if row.get("from_state") is not None or row.get("to_state") is not None:
            transition = _transition(row)
    elif event_type == "continuous_work_ended":
        # The single terminal signal of an unmanned continuous run,
        # surfaced as a distinct "continuous work finished" notification so the final completion reads
        # differently from the per-step doc_created inflow. `doc` is the joined terminal
        # document (event carries document_id → joined_doc); navigation points at it so the
        # user lands on the last document of the finished chain. Only this terminal event is
        # promoted — intermediate state_changed stays excluded.
        activity_type = "continuous_work_completed"
        if not doc:
            metadata_doc_id = metadata.get("doc_id")
            if metadata_doc_id:
                doc = documents.get(str(metadata_doc_id))
    elif event_type == "continuous_work_failed":
        # Gap A: failure-path counterpart of continuous_work_ended. An
        # unmanned chain whose server-side test_run went RED assembles no TSR and stops silently; this
        # is the ONE terminal signal of that stop, surfaced as a distinct "continuous work failed" notification
        # pointing at the TS document that failed so the user lands on it. Fires once per failed run —
        # same once-per-terminal-event discipline as the completion signal, no 0118 per-step noise.
        activity_type = "continuous_work_failed"
        if not doc:
            metadata_doc_id = metadata.get("doc_id")
            if metadata_doc_id:
                doc = documents.get(str(metadata_doc_id))
    elif event_type == "test_run_repair":
        # the auto-recovery loop re-fired an INFRA-failed test run. Surfaced so
        # the user can see the retry; points at the TS document under repair. Bounded per doc.
        activity_type = "test_run_repair"
        if not doc:
            metadata_doc_id = metadata.get("doc_id")
            if metadata_doc_id:
                doc = documents.get(str(metadata_doc_id))
    elif event_type == "test_run_repair_exhausted":
        # the loop hit the attempt cap and stopped — the one case the user must
        # intervene. Points at the TS document; the attempt history rides in the event metadata.
        activity_type = "test_run_repair_exhausted"
        if not doc:
            metadata_doc_id = metadata.get("doc_id")
            if metadata_doc_id:
                doc = documents.get(str(metadata_doc_id))
    elif event_type in ("qna_responder_failed", "qna_user_decision_required"):
        # an unanswered Q the automatic responder could not
        # close. Points at the document that hosts the Q so the user lands on its Q&A panel.
        activity_type = event_type
        if not doc:
            metadata_doc_id = metadata.get("doc_id")
            if metadata_doc_id:
                doc = documents.get(str(metadata_doc_id))
    elif event_type == "state_changed":
        action = str(metadata.get("action") or "")
        is_question_answer = (
            (joined_doc and joined_doc.get("type_code") == "Q"
             and row.get("to_state") in {"answered", "closed"})
            or action == "auto_answered"
            or metadata_text == "q_answered"
        )
        is_review = (
            str(row.get("from_state") or "").startswith("review:")
            or str(row.get("to_state") or "").startswith("review:")
            or action.startswith("review_")
        )
        if is_question_answer:
            activity_type = "question_answered"
        elif is_review:
            activity_type = "workflow_state_changed"
        elif joined_doc:
            activity_type = "document_state_changed"
        elif row.get("group_id"):
            activity_type = "workflow_state_changed"
        else:
            return None
        transition = _transition(row, strip_review_prefix=is_review)
    else:
        return None

    if doc and doc.get("project_id") != project_id:
        doc = None

    group_id = doc.get("group_id") if doc else row.get("group_id")
    group = groups.get(group_id) if group_id else None
    if doc and row.get("group_id") and doc.get("group_id") != row.get("group_id"):
        _log.warning(
            "Dashboard activity group mismatch event_id=%s", row.get("id")
        )

    try:
        occurred_at = _utc_iso(row.get("created_at"))
    except (TypeError, ValueError):
        _log.warning(
            "Dashboard activity excluded due to invalid time event_id=%s", row.get("id")
        )
        return None

    navigation: dict[str, Any]
    if doc:
        navigation = {
            "kind": "document",
            "doc_id": doc["doc_id"],
            "group_id": doc.get("group_id"),
        }
    elif group:
        navigation = {"kind": "group", "group_id": group["group_id"]}
    else:
        navigation = {"kind": "none"}

    actor = None
    if row.get("actor_user_id") and row.get("actor_username"):
        actor = {
            "user_id": row["actor_user_id"],
            "username": row["actor_username"],
        }

    return {
        "event_id": row["id"],
        "activity_type": activity_type,
        "occurred_at": occurred_at,
        "actor": actor,
        "group": (
            {"group_id": group["group_id"], "title": group["title"]}
            if group else None
        ),
        "document": _document_dto(doc),
        "transition": transition,
        "navigation": navigation,
    }
