"""Briefing, INDEX view, TV dashboard summary, handover, workflow gaps and the action queue of the legacy inbox
service.

Split out of ``legacy_service.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import os
from datetime import date, datetime

from flowgate.infra import db


STALE_OPEN_HOURS = 72
WORKFLOW_GAP_RULES = {
    "stale_open_days": 3,
    "overdue_grace_days": 0,
    "followup_grace_days_from_n": 2,
    "followup_grace_days_from_t": 2,
    "review_stuck_days": 2,
}
PRIORITY_ORDER = {
    "urgent": 0,
    "high": 1,
    "medium": 2,
    "low": 3,
}


# ── Briefing ─────────────────────────────────────────────────────────

class BriefContext:
    """Per-request prefetch shared by the brief / gaps / queue / handover path.

    Previously these four entry points each re-queried the same data.
    A single /brief request ran get_open_documents() up to four times, executed
    detect_workflow_gaps() twice in full, and issued five separate N+1 cascades
    (one query per open document, per queue item, per conflict event) — 100+
    queries for 30 open documents, growing linearly with the document count.

    The shared state is an *explicit object* threaded
    as an optional argument, not a module-level request-scoped cache. The server
    has no request-scope plumbing to hang a cache on, and a module-level one
    would leak a stale snapshot across requests and threads. Passing it also
    keeps the data flow visible at each call site.

    Every lookup is lazy and memoised, so each underlying query runs at most once
    per context and only if something actually asks for it — a standalone
    detect_workflow_gaps() does not pay for the linked-document scan it never
    reads, while a /brief request shares all of them.

    Callers that pass no context keep the previous behaviour: each public
    function builds a private one, so signatures stay backward compatible.
    """

    def __init__(self):
        self._open_docs: list[dict] | None = None
        self._linked_by_target: dict[str, list[dict]] | None = None
        self._followups_by_target: dict[str, set] | None = None
        self._latest_events: dict[str, dict | None] = {}
        self._workflow_gaps: dict | None = None

    @property
    def open_docs(self) -> list[dict]:
        """The open-document snapshot every consumer shares.

        Sharing it also makes one response internally consistent; the four
        separate queries could each observe a different commit.
        """
        if self._open_docs is None:
            self._open_docs = db.get_open_documents()
        return self._open_docs

    @property
    def linked_by_target(self) -> dict[str, list[dict]]:
        """target_id -> NR/TR documents. One scan instead of N+1 ①②③."""
        if self._linked_by_target is None:
            self._linked_by_target = db.get_linked_result_documents_map()
        return self._linked_by_target

    @property
    def followups_by_target(self) -> dict[str, set]:
        """target_id -> follow-up type codes. One query instead of N+1 ④.

        NR is included so get_handover()'s pending list resolves from it too.
        """
        if self._followups_by_target is None:
            self._followups_by_target = db.get_followup_type_map(("T", "TR", "NR"))
        return self._followups_by_target

    def linked(self, doc_id: str) -> list[dict]:
        """NR/TR documents referencing doc_id (same shape as db.get_linked_result_documents)."""
        return self.linked_by_target.get(doc_id, [])

    def has_followup(self, doc_id: str, types: tuple[str, ...]) -> bool:
        """Whether a follow-up document of any of `types` targets doc_id."""
        existing = self.followups_by_target.get(doc_id)
        return bool(existing and existing.intersection(types))

    def latest_events(self, doc_ids: list[str]) -> dict[str, dict | None]:
        """Memoised latest-event map; queries only ids not seen yet."""
        missing = [d for d in doc_ids if d and d not in self._latest_events]
        if missing:
            # Record every requested id first so documents without any event are
            # remembered as "looked up, none found" and never re-queried.
            for doc_id in missing:
                self._latest_events[doc_id] = None
            self._latest_events.update(db.get_latest_events_map(missing))
        return self._latest_events

    def workflow_gaps(self) -> dict:
        """detect_workflow_gaps() computed at most once per request."""
        if self._workflow_gaps is None:
            self._workflow_gaps = detect_workflow_gaps(ctx=self)
        return self._workflow_gaps


def get_brief(ctx: BriefContext | None = None) -> dict:
    ctx = ctx or BriefContext()
    open_docs = ctx.open_docs
    missing_nr_tr: list[dict] = []

    for doc in open_docs:
        if doc.get("type") not in ("N", "T"):
            continue
        if not ctx.linked(doc["doc_id"]):
            missing_nr_tr.append({
                "doc_id": doc["doc_id"],
                "type": doc["type"],
                "project": doc["project"],
                "module": doc.get("module"),
                "title": doc["title"],
                "status": doc["status"],
            })

    # Both of these used to recompute the gaps independently (the queue summary
    # via build_action_queue); the context computes them once.
    workflow_gaps = ctx.workflow_gaps()
    queue_summary = get_action_queue_summary(ctx=ctx)

    return {
        "open_documents": open_docs,
        "recent_events": db.get_recent_events(5),
        "missing_nr_tr_documents": missing_nr_tr,
        "queue_summary": queue_summary,
        "workflow_gaps": workflow_gaps,
    }


# ── INDEX View ───────────────────────────────────────────────────────

def build_index_view() -> dict:
    """Build INDEX view data based on DB state."""
    grouped = db.get_documents_grouped_by_status()
    order = ["open", "closed", "rejected"]
    status_groups = []
    total = 0

    for status in order:
        docs = grouped.get(status, [])
        status_groups.append({
            "status": status,
            "count": len(docs),
            "documents": docs,
        })
        total += len(docs)

    return {
        "status_groups": status_groups,
        "total_count": total,
        "generated_at": datetime.now().isoformat(),
    }


def rebuild_index_view() -> dict:
    """Rebuild INDEX view based on DB state in case of discrepancies."""
    # INDEX is based on DB queries, so rebuild is defined as regenerating the latest DB snapshot.
    view = build_index_view()
    view["rebuilt"] = True
    return view


# ── TV Dashboard Summary ─────────────────────────────────────────────

def get_tv_dashboard_summary() -> dict:
    """Return TV status summary for the dashboard.

    Return structure:
        {
            "counts": {"Open": int, "Running": int, "Fail": int, "Reject": int},
            "by_status": {"Open": [doc...], ...},
        }
    """
    target_statuses = ("Open", "Running", "Fail", "Reject")
    by_status: dict[str, list[dict]] = {s: [] for s in target_statuses}
    rows = db.get_active_tvs_by_statuses(list(target_statuses))
    for row in rows:
        tv_st = row.get("tv_status") or ""
        if tv_st in by_status:
            by_status[tv_st].append(row)
    counts = {s: len(items) for s, items in by_status.items()}
    return {
        "counts": counts,
        "by_status": by_status,
        "total": sum(counts.values()),
    }


# ── Handover ─────────────────────────────────────────────────────────

def get_handover(ctx: BriefContext | None = None) -> dict:
    """Return the handover draft structure for the next session."""
    ctx = ctx or BriefContext()
    # Same rule as db.get_pending_nr_tr_documents(): open N/T documents with no
    # NR/TR follow-up. Resolved from the prefetched map instead of one query per
    # open document.
    pending = [
        doc for doc in ctx.open_docs
        if doc.get("type") in ("N", "T") and not ctx.has_followup(doc["doc_id"], ("NR", "TR"))
    ]
    return {
        "pending": pending,
        "open": ctx.open_docs,
        "recently_closed": db.get_recently_closed_or_rejected_documents(10),
        "queue_summary": get_action_queue_summary(ctx=ctx),
        "workflow_gaps": ctx.workflow_gaps(),
    }


def get_rejected_history() -> dict:
    """Summarize and return rejected documents and their rejection reason events."""
    items = db.get_rejected_documents_with_reasons()
    for item in items:
        reasons = item.get("reject_events") or []
        latest_reason = reasons[0] if reasons else None
        item["latest_reason"] = latest_reason
        item["next_action"] = (
            "Upload a new memo to inbox after addressing the rejection reason"
            if latest_reason else
            "Please record the rejection reason event first"
        )
    return {
        "total": len(items),
        "items": items,
    }


def _with_latest_event(docs: list[dict], ctx: "BriefContext | None" = None) -> list[dict]:
    """Inject the latest event summary into the document list."""
    doc_ids = [d["doc_id"] for d in docs]
    # This runs once per gap category and once per queue category (12 times per
    # /brief), over heavily overlapping document sets. The context memoises the
    # union so the repeats cost nothing.
    latest_map = ctx.latest_events(doc_ids) if ctx else db.get_latest_events_map(doc_ids)

    enriched: list[dict] = []
    for doc in docs:
        event = latest_map.get(doc["doc_id"])
        item = dict(doc)
        item["latest_event"] = event
        item["latest_event_summary"] = (
            f"{event.get('event_type')} | {event.get('note') or ''}".strip()
            if event else ""
        )
        enriched.append(item)
    return enriched


def _find_target_docs_with_no_followup(
    open_docs: list[dict],
    followup_types: tuple[str, ...],
    ctx: "BriefContext | None" = None,
) -> list[dict]:
    """Find open documents that have no follow-up document with the given target_id."""
    result: list[dict] = []
    for doc in open_docs:
        followers = ctx.linked(doc["doc_id"]) if ctx else db.get_linked_result_documents(doc["doc_id"])
        if not any(f.get("type") in followup_types for f in followers):
            result.append(doc)
    return result


def _stale_open_documents(open_docs: list[dict], stale_hours: int) -> list[dict]:
    """Return open documents that have not been updated for at least the specified number of hours."""
    now = datetime.now()
    stale: list[dict] = []
    for doc in open_docs:
        updated_raw = doc.get("updated_at")
        if not updated_raw:
            continue
        try:
            updated_at = datetime.fromisoformat(updated_raw)
        except ValueError:
            continue
        hours = (now - updated_at).total_seconds() / 3600.0
        if hours >= stale_hours:
            stale.append(doc)
    return stale


def _parse_iso_datetime(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def _days_since(raw_datetime: str | None, now: datetime) -> float | None:
    dt = _parse_iso_datetime(raw_datetime)
    if dt is None:
        return None
    return (now - dt).total_seconds() / 86400.0


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def _append_gap_item(result: list[dict], doc: dict, reason: str):
    item = dict(doc)
    item["gap_reason"] = reason
    result.append(item)


def _build_gap_category(docs: list[dict], ctx: "BriefContext | None" = None) -> dict:
    enriched = _with_latest_event(docs, ctx)
    sorted_items = _sort_queue_items(enriched)
    return {
        "count": len(sorted_items),
        "items": sorted_items,
        "sample": sorted_items[:3],
    }


def detect_workflow_gaps(now: datetime | None = None, ctx: "BriefContext | None" = None) -> dict:
    """Detect operational gaps (stale/overdue/follow-up/review bottlenecks)."""
    now_dt = now or datetime.now()
    today = now_dt.date()
    ctx = ctx or BriefContext()
    open_docs = ctx.open_docs

    stale_open: list[dict] = []
    overdue: list[dict] = []
    unassigned_important: list[dict] = []
    missing_followup_from_n: list[dict] = []
    missing_followup_from_t: list[dict] = []
    review_stuck: list[dict] = []

    for doc in open_docs:
        doc_id = doc.get("doc_id") or ""
        doc_type = doc.get("type")
        priority = (doc.get("priority") or "").strip().lower()
        owner = (doc.get("owner") or "").strip()

        updated_days = _days_since(doc.get("updated_at"), now_dt)
        created_days = _days_since(doc.get("created_at"), now_dt)

        if updated_days is not None and updated_days >= WORKFLOW_GAP_RULES["stale_open_days"]:
            _append_gap_item(
                stale_open,
                doc,
                f"open for {int(updated_days)}+ days since last updated_at",
            )

        due = _parse_iso_date(doc.get("due_date"))
        if due is not None:
            overdue_days = (today - due).days
            if overdue_days > WORKFLOW_GAP_RULES["overdue_grace_days"]:
                _append_gap_item(
                    overdue,
                    doc,
                    f"due date {due.isoformat()} passed (+{overdue_days} days)",
                )

        if priority in ("high", "urgent") and not owner:
            _append_gap_item(unassigned_important, doc, f"{priority} priority document has no owner")

        if doc_type == "N" and created_days is not None and created_days >= WORKFLOW_GAP_RULES["followup_grace_days_from_n"]:
            if not ctx.has_followup(doc_id, ("T",)):
                _append_gap_item(
                    missing_followup_from_n,
                    doc,
                    f"no follow-up T within {int(created_days)} days of creation",
                )

        if doc_type == "T" and created_days is not None and created_days >= WORKFLOW_GAP_RULES["followup_grace_days_from_t"]:
            if not ctx.has_followup(doc_id, ("TR",)):
                _append_gap_item(
                    missing_followup_from_t,
                    doc,
                    f"no follow-up TR within {int(created_days)} days of creation",
                )

        if doc_type in ("NR", "TR") and updated_days is not None and updated_days >= WORKFLOW_GAP_RULES["review_stuck_days"]:
            _append_gap_item(
                review_stuck,
                doc,
                f"review document has been open for {int(updated_days)}+ days",
            )

    categories = {
        "stale_open": _build_gap_category(stale_open, ctx),
        "overdue": _build_gap_category(overdue, ctx),
        "unassigned_important": _build_gap_category(unassigned_important, ctx),
        "missing_followup_from_n": _build_gap_category(missing_followup_from_n, ctx),
        "missing_followup_from_t": _build_gap_category(missing_followup_from_t, ctx),
        "review_stuck": _build_gap_category(review_stuck, ctx),
    }

    counts = {name: cat["count"] for name, cat in categories.items()}
    return {
        "rules": dict(WORKFLOW_GAP_RULES),
        "counts": counts,
        "total": sum(counts.values()),
        "categories": categories,
    }


def _parse_due_date(due_date: str | None) -> tuple[int, str]:
    if not due_date:
        return (1, "9999-12-31")
    return (0, due_date)


def _queue_sort_key(doc: dict) -> tuple[int, tuple[int, str], str]:
    priority = (doc.get("priority") or "").strip().lower()
    priority_rank = PRIORITY_ORDER.get(priority, len(PRIORITY_ORDER))
    due_key = _parse_due_date(doc.get("due_date"))
    updated = doc.get("updated_at") or "9999-12-31T23:59:59"
    return (priority_rank, due_key, updated)


def _sort_queue_items(docs: list[dict]) -> list[dict]:
    return sorted(docs, key=_queue_sort_key)


def build_action_queue(ctx: BriefContext | None = None) -> dict:
    """Build the operational priority queue by category."""
    ctx = ctx or BriefContext()
    open_docs = ctx.open_docs
    workflow_gaps = ctx.workflow_gaps()
    open_n = [d for d in open_docs if d.get("type") == "N"]
    open_t = [d for d in open_docs if d.get("type") == "T"]
    open_review = db.get_documents_by_status_and_types("open", ("NR", "TR"))
    rejected = db.get_documents_by_status("rejected")
    stale_open = workflow_gaps["categories"]["stale_open"]["items"]

    needs_dispatch = _find_target_docs_with_no_followup(open_n, ("T",), ctx)
    needs_result = _find_target_docs_with_no_followup(open_t, ("NR", "TR"), ctx)

    # One query for every conflict event's document instead of one per event
    # (N+1 ⑤). Insertion order still follows the event order.
    conflict_docs_map: dict[str, dict] = {}
    conflict_events = db.get_conflict_events(50)
    conflict_doc_map = db.get_documents_by_ids(
        [e.get("doc_id") for e in conflict_events if e.get("doc_id")]
    )
    for e in conflict_events:
        doc_id = e.get("doc_id")
        if not doc_id or doc_id in conflict_docs_map:
            continue
        doc = conflict_doc_map.get(doc_id)
        if doc:
            conflict_docs_map[doc_id] = doc

    if os.path.exists(db.CONFLICT_DIR):
        for fname in sorted(os.listdir(db.CONFLICT_DIR)):
            if fname.startswith("_"):
                continue
            base = {
                "doc_id": f"conflict-file:{fname}",
                "type": "-",
                "project": "-",
                "module": "",
                "title": fname,
                "status": "conflict",
                "updated_at": "",
                "target_id": "",
            }
            conflict_docs_map[base["doc_id"]] = base

    categories_raw = {
        "needs_dispatch": needs_dispatch,
        "needs_result": needs_result,
        "needs_review": open_review,
        "rejected_followup": rejected,
        "conflict": list(conflict_docs_map.values()),
        "stale_open": stale_open,
    }

    # Prime the latest-event cache for every category in one query, so the
    # per-category _with_latest_event() calls below are all cache hits.
    ctx.latest_events([
        d.get("doc_id") for docs in categories_raw.values() for d in docs if d.get("doc_id")
    ])

    categories: dict[str, dict] = {}
    for name, docs in categories_raw.items():
        enriched = _with_latest_event(docs, ctx)
        with_actions: list[dict] = []
        for item in enriched:
            doc_id = item.get("doc_id") or ""
            if doc_id.startswith("conflict-file:"):
                item["next_action"] = "Check conflict reason, then decide to reprocess or discard"
            else:
                linked_docs = ctx.linked(doc_id) if doc_id else []
                _, desc = _suggest_next_action(item, linked_docs)
                item["next_action"] = desc
            with_actions.append(item)
        sorted_items = _sort_queue_items(with_actions)
        categories[name] = {
            "count": len(sorted_items),
            "items": sorted_items,
            "sample": sorted_items[:3],
        }

    return {
        "stale_open_hours": STALE_OPEN_HOURS,
        "workflow_gaps": workflow_gaps,
        "categories": categories,
    }


def get_action_queue_summary(ctx: BriefContext | None = None) -> dict:
    queue = build_action_queue(ctx=ctx or BriefContext())
    categories = queue["categories"]
    return {
        "stale_open_hours": queue["stale_open_hours"],
        "counts": {k: v["count"] for k, v in categories.items()},
        "samples": {k: v["sample"] for k, v in categories.items()},
        "workflow_gaps": {
            "rules": queue["workflow_gaps"]["rules"],
            "counts": queue["workflow_gaps"]["counts"],
            "total": queue["workflow_gaps"]["total"],
            "samples": {
                k: v["sample"]
                for k, v in queue["workflow_gaps"]["categories"].items()
            },
        },
    }


def _suggest_next_action(doc: dict, linked_docs: list[dict]) -> tuple[str, str]:
    """Suggest the next action based on document status/links."""
    doc_type = doc.get("type")
    status = doc.get("status")

    if status == "rejected":
        return "followup_rework", "Check rejection reason and request rework"

    if status == "open" and doc_type == "N":
        has_t = any(d.get("type") == "T" for d in linked_docs)
        if not has_t:
            return "dispatch", "Draft follow-up T work order"

    if status == "open" and doc_type == "T":
        has_tr = any(d.get("type") == "TR" for d in linked_docs)
        if not has_tr:
            return "result_request", "Draft follow-up TR result request"

    if status == "open" and doc_type in ("NR", "TR"):
        return "review_request", "Draft review request"

    return "monitor", "Monitor status and provide further instructions"


def build_worker_draft(doc_id: str) -> dict | None:
    """Build a dispatch draft for the operations leader to send to a worker."""
    doc = db.get_document_by_id(doc_id)
    if not doc:
        return None

    linked_docs = db.get_linked_result_documents(doc_id)
    target_id = (doc.get("target_id") or "").strip()
    target_doc = db.get_document_by_id(target_id) if target_id else None
    recent_events = db.get_recent_events_by_doc_id(doc_id, 5)
    latest_event = recent_events[0] if recent_events else None

    action_type, action_description = _suggest_next_action(doc, linked_docs)

    project = doc.get("project", "")
    module = doc.get("module") or ""
    module_text = module if module else "(all)"
    title = doc.get("title", "")
    status = doc.get("status", "")

    worker_message = (
        "[FlowGate Work Order Draft]\n"
        f"- Target Document: {doc_id} ({doc.get('type', '')})\n"
        f"- Project/Module: {project}/{module_text}\n"
        f"- Title: {title}\n"
        f"- Current Status: {status}\n"
        f"- Suggested Action: {action_type} ({action_description})\n"
        f"- target_id: {target_id or '-'}\n"
        "- Linked Documents: "
        + (
            ", ".join(f"{d.get('doc_id')}[{d.get('type')}/{d.get('status')}]" for d in linked_docs)
            if linked_docs else
            "none"
        )
        + "\n"
        + "- Latest Event: "
        + (
            f"{latest_event.get('event_type')} / {latest_event.get('note') or ''}" if latest_event else "none"
        )
        + "\n"
        + "- Allowed Files/Restricted Scope: [operator to confirm]\n"
        + "- Request: Please review the draft based on the above information and reply with your work plan."
    )

    return {
        "doc": {
            "doc_id": doc_id,
            "type": doc.get("type"),
            "title": title,
            "project": project,
            "module": module,
            "status": status,
            "updated_at": doc.get("updated_at"),
            "target_id": target_id,
        },
        "target_document": target_doc,
        "linked_documents": linked_docs,
        "recent_events": recent_events,
        "latest_event": latest_event,
        "suggested_action": {
            "type": action_type,
            "description": action_description,
        },
        "worker_message_template": worker_message,
    }
