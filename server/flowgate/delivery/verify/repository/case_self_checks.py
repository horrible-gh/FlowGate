"""Self-check requests of chat AIs on test cases (``case_self_check_requests``) and their cases.

One request names the cases a chat AI carried out and wants to judge itself, each with the run it was asked for. A
status change is a compare-and-set, and a case's verdict is claimed once (``verdict IS NULL``), so two decisions or
two verdicts sent at once never both win. ``ended_at``: the chat run that asked is over, an approval counts no more.
"""
from __future__ import annotations

import uuid
from typing import Iterable, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_r = tables.case_self_check_requests.c
_i = tables.case_self_check_items.c

PENDING, APPROVED, REJECTED, CANCELLED = "pending", "approved", "rejected", "cancelled"
REQUEST_FIELDS = ("ai_run_id", "doc_id", "project_id", "group_id", "token_id", "issued_to", "provider_name",
                  "scenario_id", "status", "decision_source", "decided_at", "run_start_seq")


def create(items: Iterable[dict], **fields) -> dict:
    """Store one request with its cases (``case_id``, ``case_label``, ``exec_id``), in their order."""
    now = now_iso()
    row = {name: fields.get(name) for name in REQUEST_FIELDS}
    row.update(request_id=f"csc_{uuid.uuid4().hex[:24]}", created_at=now, updated_at=now)
    store = get_store()
    with store.transaction():
        store._execute(sa.insert(tables.case_self_check_requests).values(row))
        for position, item in enumerate(items):
            store._execute(sa.insert(tables.case_self_check_items).values(
                request_id=row["request_id"], case_id=item["case_id"], case_label=item["case_label"],
                exec_id=item["exec_id"], position=position))
    return get(row["request_id"])


def _with_items(rows: list[dict]) -> list[dict]:
    if not rows:
        return []
    items: dict[str, list] = {row["request_id"]: [] for row in rows}
    for item in get_store()._fetch_all(
            sa.select(tables.case_self_check_items).where(_i.request_id.in_(list(items)))
            .order_by(_i.request_id, _i.position)):
        items[item["request_id"]].append(item)
    return [{**row, "items": items[row["request_id"]]} for row in rows]


def _rows(*where) -> list[dict]:
    return _with_items(get_store()._fetch_all(
        sa.select(tables.case_self_check_requests).where(*where).order_by(_r.created_at, _r.request_id)))


def get(request_id: str) -> Optional[dict]:
    return next(iter(_rows(_r.request_id == request_id)), None)


def list_for_doc(doc_id: str) -> list[dict]:
    """The requests of one chat, the oldest first."""
    return _rows(_r.doc_id == doc_id)


def list_for_run(ai_run_id: str, scenario_id: str) -> list[dict]:
    """The requests one chat run made on one scenario, the oldest first."""
    return _rows(_r.ai_run_id == ai_run_id, _r.scenario_id == scenario_id)


def list_open(ai_run_id: Optional[str] = None) -> list[dict]:
    """Requests waiting for a decision or approved, whose chat run is not known to be over."""
    where = [_r.status.in_([PENDING, APPROVED]), _r.ended_at.is_(None)]
    return _rows(*where) if ai_run_id is None else _rows(_r.ai_run_id == ai_run_id, *where)


def decide(request_id: str, status: str, **fields) -> Optional[dict]:
    """Move a waiting request to ``status``; None when it was decided before."""
    now = now_iso()
    changed = get_store()._execute_affected(
        sa.update(tables.case_self_check_requests)
        .where(_r.request_id == request_id, _r.status == PENDING)
        .values(status=status, updated_at=now, **fields))
    return get(request_id) if changed else None


def end(request_id: str, error_code: str) -> Optional[dict]:
    """The chat run that asked is over: a waiting request is cancelled, an approval counts no more."""
    now = now_iso()
    closed = decide(request_id, CANCELLED, error_code=error_code, ended_at=now)
    if closed is not None:
        return closed
    changed = get_store()._execute_affected(
        sa.update(tables.case_self_check_requests)
        .where(_r.request_id == request_id, _r.status == APPROVED, _r.ended_at.is_(None))
        .values(ended_at=now, updated_at=now))
    return get(request_id) if changed else None


def claim_verdict(request_id: str, case_id: str, exec_id: str, verdict: str) -> bool:
    """Take the one verdict an approval gives this case; False when it was taken or the approval counts no more."""
    live = sa.select(_r.request_id).where(
        _r.request_id == request_id, _r.status == APPROVED, _r.ended_at.is_(None)).exists()
    return bool(get_store()._execute_affected(
        sa.update(tables.case_self_check_items)
        .where(_i.request_id == request_id, _i.case_id == case_id, _i.exec_id == exec_id, _i.verdict.is_(None), live)
        .values(verdict=verdict, judged_at=now_iso())))
