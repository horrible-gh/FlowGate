"""Remarks on the cases of a test scenario."""
from __future__ import annotations

import uuid
from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_TABLE = "test_case_remarks"
_r = tables.test_case_remarks.c


def available() -> bool:
    return get_store().table_exists(_TABLE)


def list_by_doc(doc_id: str, case_id: Optional[str] = None) -> list[dict]:
    """Oldest first. Empty when the table is not there yet (a database before migration 214)."""
    if not doc_id or not available():
        return []
    query = sa.select(tables.test_case_remarks).where(_r.doc_id == doc_id)
    if case_id:
        query = query.where(_r.case_id == case_id)
    return get_store()._fetch_all(query.order_by(_r.created_at, _r.remark_id))


def get(remark_id: str) -> Optional[dict]:
    if not remark_id or not available():
        return None
    return get_store()._fetch_one(sa.select(tables.test_case_remarks).where(_r.remark_id == remark_id))


def insert(*, doc_id: str, case_id: str, author_kind: str, author_name: str, phase: str,
           body: str) -> dict:
    remark_id = "tcr_" + uuid.uuid4().hex
    now = now_iso()
    get_store()._execute(
        sa.insert(tables.test_case_remarks).values(
            remark_id=remark_id, doc_id=doc_id, case_id=case_id, author_kind=author_kind,
            author_name=author_name, phase=phase, state="open", body=body, ai_reply=None, created_at=now,
            updated_at=now, resolved_at=None)
    )
    return get(remark_id) or {}


def update(remark_id: str, *, state: Optional[str] = None,
           ai_reply: Optional[str] = None) -> Optional[dict]:
    """Change the state and / or the AI's answer; fields left ``None`` keep their value."""
    changed = {}
    now = now_iso()
    if state is not None:
        changed["state"] = state
        changed["resolved_at"] = now if state == "resolved" else None
    if ai_reply is not None:
        changed["ai_reply"] = ai_reply
    if changed:
        get_store()._execute(
            sa.update(tables.test_case_remarks).where(_r.remark_id == remark_id)
            .values(**changed, updated_at=now)
        )
    return get(remark_id)


def list_by_scenario(scenario_id: str, scenario_case_id: Optional[str] = None) -> list[dict]:
    """Remarks keyed by a test scenario and its case id (migration 243), oldest first."""
    if not scenario_id:
        return []
    query = sa.select(tables.test_case_remarks).where(_r.scenario_id == scenario_id)
    if scenario_case_id:
        query = query.where(_r.scenario_case_id == scenario_case_id)
    return get_store()._fetch_all(query.order_by(_r.created_at, _r.remark_id))


def set_scenario_keys(remark_id: str, *, scenario_id: str, scenario_case_id: str) -> Optional[dict]:
    """Key a remark by its test scenario and case id; its other columns stay."""
    get_store()._execute(
        sa.update(tables.test_case_remarks).where(_r.remark_id == remark_id)
        .values(scenario_id=scenario_id, scenario_case_id=scenario_case_id)
    )
    return get(remark_id)
