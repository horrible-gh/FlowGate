"""The test cases of a Flow (``flow_test_cases``) and their groups (``flow_test_case_groups``).

A Flow case stands for one case that several test cards of the Flow have: ``test_cases.flow_case_id`` names it. It keeps
what was set in the Flow's case window: its group, its title once it was changed there (``title_edited_at``) and its
content once it was changed there (``content_edited_at``; ``content_edited_over``: the card case and definition version
that change was made over, which tells the order of two changes within one second). ``set_in_window_at``: when it was
last added, changed or put in a group there; empty for one made only to link the cases of cards. ``merged_into``: the
Flow case that took this one over when both came to be the same case, so an id given out earlier still finds it.

Ids: ``tfc_`` Flow case, ``tfg_`` group. Every write runs in the caller's transaction, under the Flow guard.
"""
from __future__ import annotations

from typing import Iterable, Optional

import sqlalchemy as sa

from flowgate.delivery.verify.repository.scenario_store import (
    _all, _definition, _insert, _new_id, _one, DEFINITION_FIELDS)
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_g = tables.flow_test_case_groups.c
_f = tables.flow_test_cases.c
_c = tables.test_cases.c
_s = tables.test_scenarios.c
_v = tables.test_case_versions.c

EDITED_FIELDS = ("title", "title_edited_at", *DEFINITION_FIELDS, "content_edited_at", "content_edited_over",
                 "case_group_id", "set_in_window_at", "merged_into")


def _update(table: str, key: str, value: str, sets: dict) -> None:
    get_store()._execute_affected(
        f"UPDATE {table} SET {', '.join(f'{name} = ?' for name in sets)} WHERE {key} = ?", [*sets.values(), value])


# ── groups ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def list_groups(flow_id: str) -> list[dict]:
    """Oldest first."""
    return _all(sa.select(tables.flow_test_case_groups).where(_g.flow_id == flow_id)
                .order_by(_g.created_at, _g.case_group_id))


def insert_group(flow_id: str, name: str, *, by: Optional[str] = None) -> Optional[dict]:
    """A new group; None when the Flow has one of that name."""
    now = now_iso()
    row = {"case_group_id": _new_id("tfg_"), "flow_id": flow_id, "name": name, "created_by": by, "created_at": now,
           "updated_by": by, "updated_at": now}
    return row if _insert("flow_test_case_groups", row, "fg_tfg_ins") else None


def rename_group(case_group_id: str, name: str, *, by: Optional[str] = None) -> None:
    _update("flow_test_case_groups", "case_group_id", case_group_id,
            {"name": name, "updated_by": by, "updated_at": now_iso()})


def delete_group(case_group_id: str, *, also_leave: Iterable[str] = ()) -> None:
    """Delete the group only: its cases stay, in no group. ``also_leave``: Flow cases that leave their own group too."""
    for flow_case_id in also_leave:
        _update("flow_test_cases", "flow_case_id", flow_case_id, {"case_group_id": None})
    _update("flow_test_cases", "case_group_id", case_group_id, {"case_group_id": None})
    get_store()._execute_affected("DELETE FROM flow_test_case_groups WHERE case_group_id = ?", [case_group_id])


# ── Flow cases ─────────────────────────────────────────────────────────────────────────────────────────────────────

def list_flow_cases(flow_id: str) -> list[dict]:
    """Oldest first, the ones another took over (``merged_into``) included."""
    return _all(sa.select(tables.flow_test_cases).where(_f.flow_id == flow_id).order_by(_f.created_at, _f.flow_case_id))


def insert_flow_case(flow_id: str, *, title: str, definition: dict, by: Optional[str] = None, **edited) -> dict:
    """``edited``: what of ``EDITED_FIELDS`` is known already (the group, the times of a case made in the window)."""
    now = now_iso()
    row = {"flow_case_id": _new_id("tfc_"), "flow_id": flow_id, **{key: None for key in EDITED_FIELDS},
           "title": title, **_definition(definition), **edited,
           "created_by": by, "created_at": now, "updated_by": by, "updated_at": now}
    _insert("flow_test_cases", row, "fg_tfc_ins")
    return _one(sa.select(tables.flow_test_cases).where(_f.flow_case_id == row["flow_case_id"]))


def update_flow_case(flow_case_id: str, sets: dict, *, by: Optional[str] = None) -> None:
    unknown = set(sets) - set(EDITED_FIELDS)
    if unknown:
        raise ValueError(f"not Flow case fields: {', '.join(sorted(unknown))}")
    _update("flow_test_cases", "flow_case_id", flow_case_id, {**sets, "updated_by": by, "updated_at": now_iso()})


def delete_flow_case(flow_case_id: str) -> None:
    """Delete the Flow case and the ones it took over."""
    get_store()._execute_affected("DELETE FROM flow_test_cases WHERE flow_case_id = ? OR merged_into = ?",
                                  [flow_case_id, flow_case_id])


# ── the cases of the cards ─────────────────────────────────────────────────────────────────────────────────────────

def list_card_cases(flow_id: str) -> list[dict]:
    """The cases of every scenario of the Flow, the removed ones too, with their card (``node_key``) and the time their
    content last changed (``content_changed_at``: their current definition version's)."""
    return _all(sa.select(tables.test_cases, _s.node_key, _v.changed_at.label("content_changed_at"))
                .select_from(tables.test_cases)
                .join(tables.test_scenarios, _s.scenario_id == _c.scenario_id)
                .outerjoin(tables.test_case_versions, sa.and_(_v.case_id == _c.case_id,
                                                              _v.definition_version == _c.definition_version))
                .where(_s.flow_id == flow_id).order_by(_c.created_at, _c.case_id))


def link_cases(case_ids: Iterable[str], flow_case_id: str) -> None:
    """Point the cases at their Flow case. Nothing else of them changes, their time of change neither."""
    for case_id in case_ids:
        _update("test_cases", "case_id", case_id, {"flow_case_id": flow_case_id})
