"""Archived, final-approved and discarded: the state of a Flow as the explorer tree judges it."""
from __future__ import annotations

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.workspace.document.core.roots.live import is_live_root
from flowgate.workspace.project.repository import module_archive

_d = tables.documents.c


def _module_name(name: str | None) -> str:
    return (name or "").strip() or "none"


def flow_states(groups: list[dict]) -> dict[str, dict[str, bool]]:
    """``{group_id: {archived, final_approved, discarded}}`` of one page of ``groups`` rows.

    The three values are independent and may overlap.
    """
    if not groups:
        return {}
    archived_modules = {
        project_id: {_module_name(name) for name in module_archive.archived_names(project_id)}
        for project_id in {group["project_id"] for group in groups}
    }
    states = {
        group["group_id"]: {
            "archived": (group.get("archived_at") is not None
                         or _module_name(group.get("module")) in archived_modules[group["project_id"]]),
            "final_approved": False,
            "discarded": False,
        }
        for group in groups
    }
    documents = get_store()._fetch_all(
        sa.select(_d.group_id, _d.type_code, _d.doc_review_status, _d.status, _d.superseded_by).where(
            _d.group_id.in_(list(states)),
            sa.or_(_d.type_code == "DC",
                   sa.and_(_d.type_code.in_(["R", "B"]), _d.doc_review_status == "wf_done")),
        )
    )
    for document in documents:
        state = states[document["group_id"]]
        if document["type_code"] == "DC":
            state["discarded"] = True
        elif is_live_root(document):
            state["final_approved"] = True
    return states
