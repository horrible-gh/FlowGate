"""QA service — A registration + Q state transition + new token issuance.

Handles the business logic for the A registration endpoint (qa_routes.py).
"""
from __future__ import annotations
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import json
import pathlib
from typing import Optional

import sqlalchemy as sa
from fastapi import HTTPException

from flowgate.workspace.document.repository import documents as db_docs
from flowgate.flow.workflow.repository import workflow_events as db_events
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.workspace.project.numbering import service as numbering_service
from flowgate.workspace.project.numbering.id_formatter import parse_doc_code
from flowgate.account.identity.tokens import service as token_service
from flowgate.infra.storage.paths import document_path


# ── Q state validation ────────────────────────────────────────────────────────

def get_q_for_answer(q_id: str) -> dict:
    """Fetch a Q document + validate its state.

    Returns:
        q_doc dict

    Raises:
        HTTPException 404 — Q document does not exist
        HTTPException 409 — already in closed state
    """
    q_doc = db_docs.get_by_id(q_id)
    if q_doc is None:
        raise HTTPException(status_code=404, detail=f"Q document {q_id} does not exist")
    if q_doc.get("type_code", "").upper() != "Q":
        raise HTTPException(status_code=404, detail=f"Document {q_id} is not of type Q")
    if q_doc.get("status") == "closed":
        raise HTTPException(status_code=409, detail="This Q is already closed; no more answers can be added.")
    if q_doc.get("status") != "open":
        raise HTTPException(status_code=409, detail="This Q is not open; it cannot be answered.")
    return q_doc


# ── A document creation ───────────────────────────────────────────────────────

def create_answer_doc(
    q_doc: dict,
    answer_body: str,
    actor_user_id: str,
    module: str = "none",
) -> tuple[str, str]:
    """Reserve an ID for an A document, store it, and register it in the DB.

    Args:
        q_doc: Q document record (dict)
        answer_body: A body markdown text
        actor_user_id: registrant user_id
        module: module identifier

    Returns:
        (a_doc_id, stored_path_str)
    """
    group_id: str = q_doc["group_id"]
    project_id: str = q_doc["project_id"]

    # Reserve an ID
    try:
        doc_code = numbering_service.reserve_document(
            group_id=group_id,
            doc_type="A",
            module=module,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=f"Document numbering lock exceeded. Please retry shortly: {exc}")

    a_doc_id = f"{group_id}.{doc_code}"
    _, seq = parse_doc_code(doc_code)

    # Storage path
    stored_path: pathlib.Path = document_path(
        project_id=project_id,
        group_code=group_id,
        doc_code=doc_code,
        filename="document.md",
        module=module,
    )

    try:
        stored_path.parent.mkdir(parents=True, exist_ok=True)
        document_write_ports.write_gate("paths", [stored_path], lambda: stored_path.write_text(answer_body, encoding="utf-8"))
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"An error occurred while processing storage: {exc}")

    # Q claim, A row and review transition commit or roll back together.
    now = now_iso()
    try:
        from flowgate.flow.workflow.pipeline.service import transition_document_review
        with get_store().transaction():
            claim_q_for_answer(q_doc["doc_id"])
            db_docs.create({
                "doc_id": a_doc_id,
                "project_id": project_id,
                "module": module,
                "group_id": group_id,
                "type_code": "A",
                "seq": seq,
                "title": a_doc_id,
                "file_path": str(stored_path),
                "status": "open",
                "owner_id": actor_user_id,
                "triggered_by": q_doc["doc_id"],
                "revision_no": 0,
                "created_at": now,
                "updated_at": now,
            })
            # Transition A doc to pending_review immediately after creation (no NULL doc_review_status).
            transition_document_review(
                doc_id=a_doc_id,
                action="submit",
                actor_user_id=actor_user_id,
                user_permissions={"document.update"},
            )
    except Exception as exc:
        try:
            document_write_ports.write_gate("paths", [stored_path], lambda: stored_path.unlink(missing_ok=True))
        except OSError as unlink_exc:
            raise HTTPException(
                status_code=500,
                detail=f"Registration failed and the stored file {stored_path} could not be removed: {unlink_exc}",
            ) from exc
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(status_code=500, detail=f"An error occurred while registering the A document: {exc}")

    return a_doc_id, str(stored_path)


# ── Q state transition ────────────────────────────────────────────────────────

def claim_q_for_answer(q_id: str) -> None:
    store = get_store()
    affected = store._execute_affected(
        sa.update(tables.documents)
        .where(tables.documents.c.doc_id == q_id, tables.documents.c.status == "open")
        .values(status="answered", updated_at=now_iso())
    )
    if affected != 1:
        raise HTTPException(
            status_code=409,
            detail="This Q is no longer open; it was answered or closed in the meantime.",
        )


def record_q_answered(q_id: str, a_doc_id: str, actor_user_id: str) -> None:
    q_doc = db_docs.get_by_id(q_id)
    if q_doc is None:
        return

    project_id: str = q_doc["project_id"]
    group_id: str = q_doc.get("group_id", "")

    # workflow_events: qna_answered
    db_events.create({
        "event_type": "qna_answered",
        "project_id": project_id,
        "group_id": group_id,
        "document_id": None,
        "actor_user_id": actor_user_id,
        "from_state": "open",
        "to_state": "answered",
        "metadata": json.dumps({
            "q_doc_id": q_id,
            "a_doc_id": a_doc_id,
        }),
    })


# ── New token issuance ────────────────────────────────────────────────────────

def issue_followup_token(
    q_doc: dict,
    a_doc_id: str,
    actor_user_id: str,
    dispatch_mode: str,
    ai_run_id: Optional[str] = None,
) -> dict:
    """Issue a new token after A registration.

    Context binding:
      action_scope = edit
      doc_ref = Q.prev_doc_id (parent work item)

    Returns:
        Result dict from token_service.issue() (raw_token, token_id, expires_at, scratch_dir)
    """
    project_id: str = q_doc["project_id"]
    group_id: Optional[str] = q_doc.get("group_id")
    prev_doc_id: Optional[str] = q_doc.get("triggered_by")

    result = token_service.issue(
        project=project_id,
        group_id=group_id,
        action_scope="edit",
        doc_ref=prev_doc_id,
        issued_to=actor_user_id,
        ai_run_id=ai_run_id,
    )

    # workflow_events: qna_token_reissued
    db_events.create({
        "event_type": "qna_token_reissued",
        "project_id": project_id,
        "group_id": group_id,
        "document_id": None,
        "actor_user_id": actor_user_id,
        "from_state": None,
        "to_state": None,
        "metadata": json.dumps({
            "q_doc_id": q_doc["doc_id"],
            "a_doc_id": a_doc_id,
            "token_id": result["token_id"],
            "dispatch_mode": dispatch_mode,
        }),
    })

    return result


# ── ment_copy prompt generation ───────────────────────────────────────────────

def build_ment_text(
    q_doc_id: str,
    a_doc_id: str,
    scratch_dir: str,
    prev_doc_id: Optional[str],
    api_base_url: str,
    raw_token: str = "",
) -> str:
    """Build the ment_copy mode prompt body (M020-compliant).

    Excluded by the M020 prohibited-items rules:
      - FlowGate API base URL
      - token expiration information
      - action scope line
      - body line
      - direct raw_token exposure (use the Authorization: Bearer <token> format)
    """
    base = api_base_url.rstrip("/")
    lines: list[str] = [
        "[Q/A follow-up] An answer has been posted for the Q document.",
        f"Q document ID: {q_doc_id}",
        f"A document ID: {a_doc_id}",
        "",
        "Use the information below to resume the previous work.",
        "",
    ]
    if prev_doc_id:
        doc_path = prev_doc_id.replace("-", "/", 3)
        lines += [
            f"- Referenced document: {prev_doc_id}",
            f"- Fetch referenced document: GET {base}/document/{doc_path}",
        ]
    token_str = raw_token if raw_token else "<token>"
    lines += [
        "",
        f"Submit modified deliverable: POST {base}/inbox",
        f"  Authorization: Bearer {token_str}",
    ]
    return "\n".join(lines)
