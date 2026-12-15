"""Chat AI evidence delete requests. Mounted under ``/api/v1``.

AI side (Bearer = the live chat run's own token, every chat mode):

    POST /evidence-delete-requests                          {"items": [{"ts_doc_id", "key"}], "note"}

User side (session; read ``project.document.read``, decide ``project.document.update``):

    GET  /evidence-delete-requests?chat_doc_id=             a chat's requests, grouped by run, anchored
    GET  /evidence-delete-requests/{request_id}/preview     the evidence preview of the file
    GET  /evidence-delete-requests/{request_id}/content     download
    POST /evidence-delete-requests/{request_id}/decision    {"decision": "delete"|"reject"}
    POST /evidence-delete-requests/decisions                {"decision", "items": [{"request_id"}]} -> 202 {bulk}

The request and the decisions are exempt from the group AI-run lease (``mutation_policy``). All handlers are plain
``def``.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, Query, Request
from fastapi.responses import FileResponse, JSONResponse

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.delivery.verify.runs import delete_requests as svc
from flowgate.interaction.chat.session import activity

router = APIRouter(tags=["EvidenceDeleteRequests"])


def _error(exc: svc.DeleteRequestError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content=exc.body())


def _graph_error(exc: Exception) -> svc.DeleteRequestError:
    status = int(getattr(exc, "status", 403) or 403)
    code = str(getattr(exc, "code", "") or "forbidden")
    if code in ("run_finished", "chat_run_finished"):
        return svc.DeleteRequestError(409, "evidence_delete_request_run_finished",
                                      "this chat run has already finished; requests come from a live run")
    if code in ("run_cancelled", "chat_run_cancelled", "chat_document_run_cancelled"):
        return svc.DeleteRequestError(409, "evidence_delete_request_run_cancelled", "this chat run is being cancelled")
    if status == 401 or code == "unauthorized":
        return svc.DeleteRequestError(401, "evidence_delete_request_unauthorized", "a live chat run token is required")
    return svc.DeleteRequestError(403, "evidence_delete_request_forbidden", "this chat run token may not ask")


def _provider_name(run: dict) -> Optional[str]:
    provider = run.get("provider")
    if isinstance(provider, dict):
        provider = provider.get("name") or provider.get("id")
    value = provider or run.get("provider_name") or run.get("provider_id")
    return str(value)[:200] if value else None


def _chat_requester(request: Request) -> dict:
    from flowgate.flow.card.document_edit.chat import authz as chat_authz
    from flowgate.flow.graph.engine.errors import GraphApiError
    from flowgate.flow.graph.read import authz as graph_authz

    header = request.headers.get("Authorization", "")
    raw = header[7:].strip() if header.startswith("Bearer ") else ""
    if not raw:
        raise svc.DeleteRequestError(401, "evidence_delete_request_unauthorized", "a live chat run token is required")
    try:
        if graph_authz.verify(raw).get("action_scope") != "chat":
            raise svc.DeleteRequestError(403, "evidence_delete_request_chat_only", "only a chat AI run may ask")
        run, token = chat_authz.authorize_chat_run(chat_authz.CLI, raw, None)
    except GraphApiError as exc:
        raise _graph_error(exc) from exc
    return requester_of(run, token)


def run_requester(run: dict) -> dict:
    """API transport: the worker hands over its own live chat run record (in-process tool)."""
    from flowgate.flow.card.document_edit.chat import authz as chat_authz
    from flowgate.flow.graph.engine.errors import GraphApiError

    try:
        run, token = chat_authz.authorize_chat_run(chat_authz.API, None, run)
    except GraphApiError as exc:
        raise _graph_error(exc) from exc
    return requester_of(run, token)


def requester_of(run: dict, token: dict) -> dict:
    return {
        "project_id": str(run.get("project_id") or token.get("project") or ""),
        "flow_id": token.get("group_id") or run.get("group_id"), "source_doc_id": run.get("doc_ref") or token.get("doc_ref"),
        "ai_run_id": run.get("run_id"), "token_id": token.get("token_id"),
        "requested_by": token.get("issued_to") or run.get("issued_to"), "provider_name": _provider_name(run),
        "run_start_seq": run.get("chat_start_seq"),
    }


def _card_name(doc: dict) -> Optional[str]:
    from flowgate.flow.card.identity import document_cards

    try:
        return (document_cards.document_card(doc["doc_id"], doc.get("group_id")) or {}).get("card_name")
    except Exception:  # noqa: BLE001 -- the request is kept without the card's name
        return None


def _retention_days(project_id: str) -> int:
    from flowgate.workspace.document.attachments.requests import settings as request_settings

    return int(request_settings.effective(project_id)["request_retention_days"])


def create_request(requester: dict, body: Any) -> dict:
    return svc.create(requester, body, retention_days=_retention_days(requester["project_id"]), card_name=_card_name)


@router.post("/evidence-delete-requests", status_code=201)
def post_evidence_delete_request(request: Request, body: Any = Body(default=None)):
    try:
        requester = _chat_requester(request)
        result = create_request(requester, body)
    except svc.DeleteRequestError as exc:
        return _error(exc)
    return JSONResponse(status_code=201, content=result)


def _readable_chat(doc_id: str, user: dict) -> None:
    from flowgate.workspace.document.repository import documents as db_documents

    doc = db_documents.get_by_id(doc_id)
    if not doc or str(doc.get("type_code") or "").upper() != "CH":
        raise svc.DeleteRequestError(404, "chat_document_not_found", "chat document not found")
    svc.require_permission(user, svc.READ, doc.get("project_id"))


@router.get("/evidence-delete-requests")
def list_evidence_delete_requests(chat_doc_id: str = Query(...), user: dict = Depends(get_current_user)):
    try:
        _readable_chat(chat_doc_id, user)
        return {"ok": True, "doc_id": chat_doc_id, "groups": svc.chat_groups(chat_doc_id, activity.run_anchor)}
    except svc.DeleteRequestError as exc:
        return _error(exc)


@router.get("/evidence-delete-requests/{request_id}/preview")
def preview_evidence_delete_request(request_id: str, user: dict = Depends(get_current_user)):
    try:
        return svc.preview(request_id, user)
    except svc.DeleteRequestError as exc:
        return _error(exc)


@router.get("/evidence-delete-requests/{request_id}/content")
def download_evidence_delete_request(request_id: str, user: dict = Depends(get_current_user)):
    try:
        path, meta = svc.content(request_id, user)
    except svc.DeleteRequestError as exc:
        return _error(exc)
    return FileResponse(path, media_type=meta["media_type"], headers=meta["headers"])


@router.post("/evidence-delete-requests/decisions")
def decide_evidence_delete_requests(body: Any = Body(default=None), user: dict = Depends(get_current_user)):
    try:
        return JSONResponse(status_code=202, content=svc.decide_many(user, body))
    except svc.DeleteRequestError as exc:
        return _error(exc)


@router.post("/evidence-delete-requests/{request_id}/decision")
def decide_evidence_delete_request(request_id: str, body: Any = Body(default=None),
                                   user: dict = Depends(get_current_user)):
    try:
        updated = svc.decide(request_id, user, body)
        return {"ok": True, "request": svc.public(updated)}
    except svc.DeleteRequestError as exc:
        return _error(exc)
