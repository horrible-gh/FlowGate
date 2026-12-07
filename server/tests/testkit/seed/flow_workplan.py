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


def step(body: dict, key: str) -> dict:
    """The step of a body found by its ``key`` (type code, ``#`` and position)."""
    return next(s for s in body["steps"] if s["key"] == key)


def plan_cards(plan: dict) -> list[dict]:
    """The cards of the work plan in plan order, as the sequence save reads them (``card_id``, ``key``, ``type``)."""
    from flowgate.flow.workplan.plan import card_order
    from flowgate.flow.workplan.plan import service as wp
    from flowgate.workspace.document.repository import documents

    row = documents.get_by_id(plan["doc_id"])
    body = wp.load_body(wp.plan_path_for_doc(row), project_id=row.get("project_id"), doc_id=row["doc_id"])
    return card_order.plan_cards(body)


def assign_type_provider(plan: dict, user: dict, type_code: str = "T") -> dict:
    """Register an AI provider and make it the project's provider for steps of ``type_code`` (the assignment map the
    suggestion reads). Returns the provider's view row."""
    from flowgate.account.settings.ai import service as ai_settings
    from testkit.seed import providers

    provider = providers.register_provider()
    ai_settings.save_doctype_providers(plan["project_id"], [{"doc_type": type_code, "provider_id": provider["id"]}],
                                       user["user_id"])
    return provider


def link_card(flow: dict, user: dict, plan: dict, *, card_id: str = "T#1") -> str:
    """A confirmed work card of ``flow`` carrying the hidden ``wp_source`` setting of ``plan``, as a card deployed
    from the plan has it (deploying is retired, so the setting is written the way the deploy wrote it).
    Returns the card's node key."""
    from flowgate.flow.card.settings import repository as settings
    from testkit.seed import flow_graph

    node_key = flow_graph.linear(flow, user, 1)["keys"]["a"]
    settings.put(flow["group_id"], node_key, "wp_source", {
        "wp_doc_id": plan["doc_id"], "card_id": card_id, "node_type": "custom", "doc_type": "T",
        "wp_revision_no": 0, "instruction_doc_id": None, "instruction_digest": None}, user["user_id"])
    return node_key


def set_status(plan: dict, status: str) -> None:
    """Put the plan document in ``status`` directly (``cancelled`` and ``closed`` make it read-only)."""
    from flowgate.workspace.document.repository import documents

    documents.update(plan["doc_id"], {"status": status})


def fill_attachments(plan: dict, count: int) -> None:
    """Register ``count`` attachments on the plan document through the attachment registry, as uploads leave them."""
    from flowgate.workspace.document.attachments import registry

    for number in range(count):
        registry.registry_insert(
            doc_id=plan["doc_id"], original_filename=f"seed-{number}.txt", filename=f"seed-{number}.txt",
            file_path=f"seed-{number}.txt", size=1, content_type="text/plain", content_sha256=f"{number:064x}",
            uploaded_by=plan.get("owner_id"))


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


# ── revision history, restore points and the applications journal ──

def revision_rows(plan: dict, revision_no: int) -> list[dict]:
    """The recovery rows kept for ``revision_no`` of the plan (a save keeps its previous revision as one)."""
    from flowgate.workspace.document.repository import document_revisions

    return document_revisions.list_by_doc_revision(plan["doc_id"], revision_no)


def revision_backup_file(plan: dict, revision_no: int):
    """The file the single recovery row of ``revision_no`` points at."""
    from flowgate.infra.storage import paths
    from flowgate.workspace.document.repository import documents

    doc = documents.get_by_id(plan["doc_id"])
    (row,) = revision_rows(plan, revision_no)
    path = paths.resolve_storage_path(row["backup_path"], doc["project_id"], doc.get("branch") or "main")
    assert path is not None, row
    return path


def add_revision_row(plan: dict, revision_no: int, backup_path: str) -> None:
    """Insert one more recovery row for ``revision_no`` as an old installation without a UNIQUE key may hold: two rows
    for one revision make the restore source ambiguous. The row is written as it is, no lookup follows."""
    from flowgate.infra.db.connection import get_store, now_iso

    get_store()._execute(
        "INSERT INTO document_revisions (doc_id, revision_no, backup_path, edit_reason, linked_doc_id, created_by, "
        "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [plan["doc_id"], int(revision_no), backup_path, "user_comment", None, plan["owner_id"], now_iso()])


def set_revision_backup_path(plan: dict, revision_no: int, backup_path: str) -> None:
    """Point the recovery row(s) of ``revision_no`` at ``backup_path`` (an empty text: no file was recorded)."""
    from flowgate.infra.db.connection import get_store

    get_store()._execute("UPDATE document_revisions SET backup_path = ? WHERE doc_id = ? AND revision_no = ?",
                         [backup_path, plan["doc_id"], int(revision_no)])


def block_revision_folder(plan: dict):
    """Put a plain file where the plan's ``revisions`` folder is made, so a save cannot keep its previous revision.
    Returns the path (unlink it to let saves through again)."""
    from flowgate.flow.workplan.plan import service as wp
    from flowgate.workspace.document.repository import documents

    blocker = wp.plan_path_for_doc(documents.get_by_id(plan["doc_id"])).parent / "revisions"
    blocker.write_text("in the way", encoding="utf-8")
    return blocker


def break_plan_file(plan: dict) -> None:
    """Turn the plan's stored file into text that is not JSON (the revisions kept before stay as they are)."""
    from flowgate.flow.workplan.plan import service as wp
    from flowgate.workspace.document.repository import documents

    wp.plan_path_for_doc(documents.get_by_id(plan["doc_id"])).write_text("not json", encoding="utf-8")


def record_application(plan: dict, **fields) -> dict:
    """Append one row to the plan's applications journal through the journal writer an apply uses.

    The writer runs in a transaction, as every caller of it does. Returns the row written.
    """
    from flowgate.flow.workplan.plan import apply as wpa
    from flowgate.flow.workplan.plan import service as wp
    from flowgate.infra.db.connection import get_store
    from flowgate.workspace.document.repository import documents

    doc = documents.get_by_id(plan["doc_id"])
    row = {"applied_at": "2026-01-01T00:00:00+09:00", "applied_by": plan["owner_id"], "wp_revision_no": 0,
           "instruction_mode": "auto_approved", "workflow_changed": False, **fields}
    with get_store().transaction():
        wpa.append_application(wp.plan_path_for_doc(doc), plan["doc_id"], row)
    return row


def application_journal(plan: dict):
    """The journal file of the plan's applications (it exists once a row was recorded)."""
    from flowgate.flow.workplan.plan import apply as wpa
    from flowgate.flow.workplan.plan import service as wp
    from flowgate.workspace.document.repository import documents

    return wpa._applications_path(wp.plan_path_for_doc(documents.get_by_id(plan["doc_id"])), plan["doc_id"])


def dispose_flow(flow: dict) -> None:
    """Dispose the Flow the way the dispose action does (a terminal discard document is filed in it)."""
    from flowgate.workspace.document.workflow import process

    result = process.dispose_group(flow["group_id"])
    assert result["status"] == "success", result


def archive_flow(flow: dict, actor: dict) -> None:
    """Archive the Flow (display archive) through the repository write the archive route uses."""
    from flowgate.workspace.project.repository import groups

    assert groups.set_archive(flow["group_id"], True, actor["user_id"])
