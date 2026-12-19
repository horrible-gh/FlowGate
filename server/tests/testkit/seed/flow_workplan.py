"""Work plan (WP) documents of a Flow, made through the document service.

    from testkit.seed import flow_workplan
    plan = flow_workplan.create_plan(flow, user)             # N x1, T x2 on the Flow's root requirement
    flow_workplan.read_body(plan)                            # the stored canonical body

The creation route is retired, so the plan is numbered and filed here the way the plan routes read it:
canonical ``document.json`` under the Flow's storage, the root document as ``target_id``.
"""
from __future__ import annotations

import json

DEFAULT_COUNTS = {"N": 1, "T": 2}


def create_plan(flow: dict, owner: dict, *, counts: dict | None = None, root: dict | None = None,
                title: str = "Work plan", status: str = "draft", doc_review_status: str | None = None,
                **fields) -> dict:
    """A WP document of ``flow`` hanging from ``root`` (a new root requirement when omitted).

    ``counts`` maps a counted type code to its quantity; the plan has no provider assigned.
    ``doc_review_status`` (for example ``wf_done``) is set on the document after it is made; ``fields`` go to the
    document service unchanged.
    """
    from flowgate.flow.card.documents import repository
    from flowgate.flow.workplan.plan import service as wp
    from flowgate.infra.storage import paths
    from flowgate.workspace.document.core import service
    from flowgate.workspace.project.numbering import service as numbering
    from flowgate.workspace.document.repository import documents as documents_repository
    from testkit.seed import documents

    flow_id, project_id = flow["group_id"], flow["project_id"]
    module = flow.get("module") or "none"
    root = root or documents.create_document(flow, owner, type_code="R", title="Root requirement")
    code = numbering.reserve_document(group_id=flow_id, doc_type="WP", module=module)
    path = paths.document_path(project_id=project_id, group_code=flow_id, doc_code=code, filename=wp.DOCUMENT_FILENAME,
                               module=module, branch=repository.project_branch(project_id))
    quantities = counts or DEFAULT_COUNTS
    counted = list(quantities)
    body = wp.validate(wp.initial_body(counted, [], project_id, quantities=quantities), project_id=project_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(wp.dumps(body), encoding="utf-8")
    created = service.create_document({
        "doc_id": f"{flow_id}.{code}", "project_id": project_id, "module": module, "group_id": flow_id,
        "type_code": "WP", "seq": int(code.split("-", 1)[0]), "title": title, "status": status,
        "owner_id": owner["user_id"], "target_id": root["doc_id"],
        "file_path": paths.to_storage_relative(path, project_id), **fields,
    }, actor_user_id=owner["user_id"])
    if doc_review_status:
        created = documents_repository.update(created["doc_id"], {"doc_review_status": doc_review_status})
    return created


def read_body(plan: dict) -> dict:
    """The canonical body the plan routes read for ``plan`` (a document row)."""
    from flowgate.flow.workplan.plan import service as wp
    from flowgate.workspace.document.repository import documents

    return json.loads(wp.plan_path_for_doc(documents.get_by_id(plan["doc_id"])).read_text(encoding="utf-8"))


def plan_cards(plan: dict) -> list[dict]:
    """The cards of the work plan in plan order, as the sequence save reads them (``card_id``, ``key``, ``type``)."""
    from flowgate.flow.workplan.plan import card_order
    from flowgate.flow.workplan.plan import service as wp
    from flowgate.workspace.document.repository import documents

    row = documents.get_by_id(plan["doc_id"])
    body = wp.load_body(wp.plan_path_for_doc(row), project_id=row.get("project_id"), doc_id=row["doc_id"])
    return card_order.plan_cards(body)


def add_project_doc_type(project: dict, code: str, name: str, series: str, *, is_active: int = 1,
                         sort_order: int = 0) -> None:
    """A document type row of the project itself (an override of the global row of the same code, or a type of its own),
    with its Korean name, as the type settings of a project leave it."""
    from flowgate.infra.db.connection import get_store, now_iso

    store, now = get_store(), now_iso()
    store._execute(
        "INSERT INTO document_types (project_id, type_code, type_name, series, is_system, is_active, sort_order, "
        "created_at, updated_at) VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?)",
        [project["project_id"], code, name, series, is_active, sort_order, now, now])
    row = store._fetch_one("SELECT id FROM document_types WHERE project_id = ? AND type_code = ? AND series = ?",
                           [project["project_id"], code, series])
    store._execute("INSERT INTO document_type_names (document_type_id, locale, type_name) VALUES (?, 'ko', ?)",
                   [row["id"], name])


def disable_provider(provider_id: str) -> None:
    """Switch a registered AI provider off: the effective chain no longer lists it."""
    from flowgate.infra.db.connection import get_store

    get_store()._execute("UPDATE ai_providers SET enabled = 0 WHERE provider_id = ?", [provider_id])
