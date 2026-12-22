"""Archived, final-approved and discarded: the state of a Flow as the explorer tree judges it."""
from __future__ import annotations

from flowgate.infra.db.connection import get_store
from flowgate.workspace.document.core.roots.live import is_live_root
from flowgate.workspace.project.repository import module_archive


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
    placeholders = ",".join("?" for _ in states)
    documents = get_store()._fetch_all(
        "SELECT group_id, type_code, doc_review_status, status, superseded_by FROM documents"
        f" WHERE group_id IN ({placeholders})"
        " AND (type_code = 'DC' OR (type_code IN ('R', 'B') AND doc_review_status = 'wf_done'))",
        list(states),
    )
    for document in documents:
        state = states[document["group_id"]]
        if document["type_code"] == "DC":
            state["discarded"] = True
        elif is_live_root(document):
            state["final_approved"] = True
    return states
