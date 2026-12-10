"""Card documents of a Flow (``flowgate.flow.card.documents`` / ``document_edit``), made through the services.

    from testkit.seed import flow_card
    node = flow_card.custom_card(flow, user)              # instruction (T) and report (TR) lines, empty drafts
    doc = flow_card.line_document(flow, node, "instruction")

A card placed by a draft save gets an empty draft document for each of its lines (``lines.sync_draft``).
"""
from __future__ import annotations

import itertools

_numbers = itertools.count(1)


def custom_card(flow: dict, user: dict, *, label: str | None = None) -> dict:
    """One custom card on a Flow with no draft yet; its lines are ``instruction`` (T) and ``report`` (TR)."""
    from testkit.seed import cards

    return cards.add_cards(flow, user, [label or f"Card {next(_numbers)}"])[0]


def test_card(flow: dict, user: dict, *, label: str | None = None) -> dict:
    """One test card (document node of type TS); its lines are ``scenario`` (TS) and ``report`` (TSR)."""
    from testkit.seed import cards

    return cards.add_cards(flow, user, [label or f"Test {next(_numbers)}"], node_type="document",
                           doc_type="TS")[0]


def scenario_worker(flow: dict, node: dict, doc: dict, user: dict, *, two_stage: bool = False) -> dict:
    """A worker token mapped to an active TEST-card attempt with its persisted stage plan."""
    from flowgate.ai.roles import assignment_store
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
    from flowgate.flow.graph.store import run_store
    from flowgate.infra.db.connection import get_store
    from testkit.seed import ai_roles, tokens

    token = tokens.issue_worker_token(doc, user, action_scope="test_run")

    def bind():
        attempt = ai_roles.stage_attempt(flow, node_key=node["node_key"])
        get_store()._execute(
            "INSERT INTO graph_node_runs (run_id, node_key, status, stage, updated_at) VALUES (?, ?, 'open', 'result', ?)",
            [attempt["run_id"], node["node_key"], ai_roles.STAMP])
        row = ai_roles.assignment_row(attempt, plan_instruction_type="TS" if two_stage else None,
                                      plan_result_type="TSR")
        assignment_store.insert_if_absent(row)
        run_store.map_token(token["token_id"], attempt["run_id"], node["node_key"], "result",
                            map_kind=run_store.MAP_AI_START)

    with_flow_guard(flow["group_id"], bind)
    return token


def line(flow: dict, node: dict, slot: str) -> dict | None:
    """The card line ``slot`` as the card read shows it, with its live ``document`` row (None when it has none)."""
    from flowgate.flow.card.documents import lines

    return lines.line_document(flow["group_id"], node["node_key"], slot, node.get("node_type"), node.get("doc_type"))


def line_document(flow: dict, node: dict, slot: str) -> dict | None:
    """The live document the card line ``slot`` shows, or None."""
    found = line(flow, node, slot)
    return (found or {}).get("document")


def stored_lines(flow: dict) -> list[dict]:
    """The stored line rows of the Flow (``graph_node_documents``)."""
    from flowgate.flow.card.documents import repository

    return list(repository.rows(flow["group_id"]))


def root_documents(flow: dict) -> list[str]:
    """The ids of the Flow's live root documents (R / B), as the card lines see them."""
    from flowgate.flow.card.documents import document_access, slots

    return sorted(d["doc_id"] for d in document_access.flow_documents(flow["group_id"])
                  if document_access.is_alive(d, flow["group_id"])
                  and str(d.get("type_code") or "").upper() in slots.ROOT_TYPES)


def delete_document(doc: dict, user: dict) -> None:
    """Delete a document through the document service (the line that showed it then has no document)."""
    from flowgate.workspace.document.core import service

    service.delete_document(doc["doc_id"], actor_user_id=user["user_id"])


def document(doc_id: str) -> dict | None:
    from flowgate.workspace.document.repository import documents

    return documents.get_by_id(doc_id)


def write_line(client, flow: dict, node: dict, slot: str, text: str) -> dict:
    """Save ``text`` as the body of the card line ``slot`` through the slot revision route; returns the stored row."""
    doc = line_document(flow, node, slot)
    response = client.post(f"/api/v2/flows/{flow['group_id']}/nodes/{node['node_key']}/slots/{slot}/document/revisions",
                           json={"expected_doc_id": doc["doc_id"], "expected_revision": doc["revision_no"],
                                 "content": text, "idempotency_key": f"write-{slot}"})
    assert response.status_code == 200, response.text
    return document(doc["doc_id"])


def decision_request(client, flow: dict, node: dict, slot: str, action: str = "approve", key: str = "decide-1",
                     **overrides) -> dict:
    """A decision body for the card line ``slot`` built from the current decision view (versions and context);
    ``overrides`` replace its fields."""
    view = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{node['node_key']}/documents/decisions").json()
    doc = view["documents"][slot]
    body = {"action": action, "doc_id": doc["doc_id"] if doc else "none",
            "expected_revision": doc["revision_no"] if doc else 0,
            "expected_decision_version": view["decision_version"], "expected_context": view["context"],
            "request_key": key}
    body.update(overrides)
    return body


def body_text(doc_id: str) -> str | None:
    """The stored body file of a document as text, or None when it is not readable."""
    from flowgate.infra.storage.body import body_read_state

    state, text = body_read_state(document(doc_id))
    return text if state == "readable" else None


def chat_mode(user: dict, flow: dict, mode: str) -> None:
    """The user's chat source access mode for the Flow (``read_only`` / ``execute`` / ``edit`` / ``edit_once``)."""
    from flowgate.infra.db.connection import now_iso
    from flowgate.interaction.chat.repository import user_chat_source_access

    user_chat_source_access.upsert(user["user_id"], flow["project_id"], flow["group_id"], mode, now_iso())


def chat_token(conversation: dict, user: dict, *, ai_run_id: str) -> dict:
    """A chat token of ``user`` for the conversation, bound to the AI run ``ai_run_id`` (``raw_token``, ``token_id``).

    Its source access is fixed at issue from the user's chat mode (``chat_mode``)."""
    from flowgate.account.identity.tokens import service
    from flowgate.workspace.document.repository import documents

    doc = documents.get_by_id(conversation_doc_id(conversation))
    return service.issue(project=doc["project_id"], group_id=doc["group_id"], action_scope="chat",
                         doc_ref=doc["doc_id"], issued_to=user["user_id"], ai_run_id=ai_run_id)


def conversation_doc_id(conversation: dict) -> str:
    """The CH document id of a ``seed.conversations.create_conversation`` response."""
    for key in ("doc_id", "chat_id", "id"):
        value = conversation.get(key)
        if isinstance(value, str) and value:
            return value
    for key in ("chat", "document", "conversation"):
        value = conversation.get(key)
        if isinstance(value, dict) and value.get("doc_id"):
            return value["doc_id"]
    raise AssertionError(f"no CH document id in {conversation}")


def question(doc_id: str, user: dict, body: str = "Which port serves metrics?") -> int:
    """A question ``user`` registers on ``doc_id``; returns its item id."""
    from flowgate.workspace.question import q

    result = q.add_questions(doc_id, [{"body": body}], created_by=user["user_id"])
    return result["added_item_ids"][0]


def standalone_document(flow: dict, owner: dict, *, title: str = "Standalone research",
                        body: str = "The first body.\n", type_code: str = "N") -> dict:
    """A document of ``flow`` that no card line holds: numbered and filed (front matter + ``body``) as a card
    document is, then created through the document service without any line."""
    from flowgate.flow.card.documents import repository
    from flowgate.infra.storage import paths
    from flowgate.workspace.document.core import service
    from flowgate.workspace.document.core.body_recovery import card_front_matter
    from flowgate.workspace.project.numbering import service as numbering

    flow_id, project_id = flow["group_id"], flow["project_id"]
    module = flow.get("module") or "none"
    code = numbering.reserve_document(group_id=flow_id, doc_type=type_code, module=module)
    path = paths.document_path(project_id=project_id, group_code=flow_id, doc_code=code, filename="document.md",
                               module=module, branch=repository.project_branch(project_id))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(card_front_matter(project_id, module, flow_id, type_code, code, title) + body, encoding="utf-8")
    return service.create_document({
        "doc_id": f"{flow_id}.{code}", "project_id": project_id, "module": module, "group_id": flow_id,
        "type_code": type_code, "seq": int(code.split("-", 1)[0]), "title": title, "status": "draft",
        "owner_id": owner["user_id"], "file_path": paths.to_storage_relative(path, project_id),
    }, actor_user_id=owner["user_id"])


# ── merge states of a card in a run (F144-12: ``flowgate.flow.card.merge``) ──

def merge_state(flow: dict, node_key: str, status: str, reason: str, *, files: dict | None = None) -> str:
    """Record the merge of the card's active attempt as ``status`` / ``reason`` the way the result merge records an
    outcome (its guarded move from ``none`` and its run event), for a card whose result never reached a Git worktree.
    ``files`` (``{path: kind}``) are the overlapping files of a deferred conflict (``conflict`` / ``conflict_deferred``).
    Returns the attempt id."""
    from flowgate.flow.graph.run.result import merge
    from flowgate.flow.graph.store import run_store

    run = run_store.current_run(flow["group_id"])
    attempt_id = run_store.active_attempt_id(run["run_id"], node_key) if run else None
    if attempt_id is None:
        raise AssertionError(f"card {node_key} has no active attempt")
    extra = {"files": sorted(files), "file_kinds": dict(files)} if files else None
    if not merge._set(attempt_id, status, reason, (merge.NONE,), extra):
        raise AssertionError(f"card {node_key}: the merge of {attempt_id} has already moved")
    return attempt_id
