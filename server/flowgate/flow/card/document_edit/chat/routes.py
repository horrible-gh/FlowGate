"""CLI chat HTTP transport. Manual body parsing keeps authentication ahead of 422."""
from fastapi import APIRouter, Depends, Request
from starlette.concurrency import run_in_threadpool
from flowgate.flow.card.documents import document_access as legacy
from flowgate.flow.card.document_edit.chat import (
    adapter as chat_adapter,
    authz as chat_authz,
    documents as chat_documents,
    questions as chat_questions,
)

router = APIRouter(prefix="/chat", tags=["ChatCardDocumentEdit"])
BASE = "/flows/{flow_id}/nodes/{node_key}/slots/{slot}/document"
# F91: the card-addressed routes (a card's slot document, card questions) are absent for a mobile-screen chat
# token (plain 404). The doc_id routes below stay: that chat still reads and edits documents directly.
from flowgate.account.identity.tokens import client_device  # noqa: E402
CARD_ONLY = [Depends(client_device.guard)]


def _bearer(request):
    raw = request.headers.get("Authorization", "")
    return raw[7:].strip() if raw.startswith("Bearer ") else None


@router.get(BASE, dependencies=CARD_ONLY)
def get_document(flow_id: str, node_key: str, slot: str, request: Request):
    return legacy.run(request, lambda: chat_adapter.chat_read(
        chat_authz.CLI, token_raw=_bearer(request),
        coords={"flow_id": flow_id, "node_key": node_key, "slot": slot}))


@router.post(BASE + "/revisions", dependencies=CARD_ONLY)
async def post_revision(flow_id: str, node_key: str, slot: str, request: Request):
    raw = await request.body()
    return await run_in_threadpool(legacy.run, request, lambda: chat_adapter.chat_edit(
        chat_authz.CLI, token_raw=_bearer(request), request_body=raw,
        coords={"flow_id": flow_id, "node_key": node_key, "slot": slot}, locale=legacy.locale_of(request)))


# doc_id routes. The server resolves card bindings; creation is a separate route.
@router.get("/documents/{doc_id}")
def get_document_by_id(doc_id: str, request: Request):
    return legacy.run(request, lambda: chat_documents.chat_read_document(
        chat_authz.CLI, token_raw=_bearer(request), doc_id=doc_id))


@router.post("/documents/{doc_id}/revisions")
async def post_document_revision(doc_id: str, request: Request):
    raw = await request.body()
    return await run_in_threadpool(legacy.run, request, lambda: chat_documents.chat_revise_document(
        chat_authz.CLI, token_raw=_bearer(request), doc_id=doc_id, request_body=raw,
        locale=legacy.locale_of(request)))


@router.post("/documents")
async def post_document(request: Request):
    raw = await request.body()
    return await run_in_threadpool(legacy.run, request, lambda: chat_documents.chat_create_document(
        chat_authz.CLI, token_raw=_bearer(request), request_body=raw, locale=legacy.locale_of(request)))


# card questions (Q) of the chat's Flow — list, and answer on the user's behalf.
@router.get("/questions", dependencies=CARD_ONLY)
def get_questions(request: Request):
    return legacy.run(request, lambda: chat_questions.chat_list_questions(
        chat_authz.CLI, token_raw=_bearer(request), query=dict(request.query_params)))


@router.post("/questions/{doc_id}/items/{item_id}/answers", dependencies=CARD_ONLY)
async def post_question_answer(doc_id: str, item_id: str, request: Request):
    raw = await request.body()
    return await run_in_threadpool(legacy.run, request, lambda: chat_questions.chat_answer_question(
        chat_authz.CLI, token_raw=_bearer(request), doc_id=doc_id, item_id=item_id, request_body=raw,
        locale=legacy.locale_of(request)))
