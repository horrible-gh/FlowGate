"""P#1 user-JWT transport, mounted under /flowgate by the composition root."""
import json
from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool
from flowgate.flow.card.documents import document_access as legacy
from flowgate.flow.card.document_edit.contracts import Actor, Origin, ReviseRequest, PROJECTION_FAILED
from flowgate.flow.card.document_edit.write.revise import revise
from flowgate.flow.card.document_edit.read import read_card
from flowgate.flow.card.document_edit.rules.validation import parse_body
from flowgate.flow.card.document_edit.errors import invalid, internal_error
from flowgate.flow.card.document_edit.write import contacts
from flowgate.flow.card.document_edit.rules import structured_ts_adapter as ts_adapter
from flowgate.flow.card.document_edit import user_documents
from flowgate.flow.card.document_edit.rules.structured_identity import INPUT_TS_BRIEF, INPUT_TS_SPEC

router = APIRouter(prefix="/api/v2", tags=["CardDocumentEdit"])
BASE = "/flows/{flow_id}/nodes/{node_key}/slots/{slot}/document"

from flowgate.flow.card.document_edit.chat.routes import router as chat_router
router.include_router(chat_router)


@router.get(BASE)
def get_document(flow_id: str, node_key: str, slot: str, request: Request):
    def handle():
        actor = Actor(legacy.authenticate(request))
        return read_card(flow_id, node_key, slot, actor, Origin())
    return legacy.run(request, handle)


@router.post(BASE + "/revisions")
async def post_revision(flow_id: str, node_key: str, slot: str, request: Request):
    raw = await request.body()
    def handle():
        actor = Actor(legacy.authenticate(request))  # authenticate before JSON/object validation
        try:
            body = json.loads(raw)
        except (ValueError, UnicodeError):
            raise invalid("invalid_request", "body", "invalid_format")
        body = parse_body(body)
        req = ReviseRequest(flow_id, node_key, slot, body.get("expected_doc_id"),
                            body.get("expected_revision"), body.get("content"), actor,
                            idempotency_key=body.get("idempotency_key"), locale=legacy.locale_of(request))
        outcome = revise(user_documents.keep_card_frontmatter(req))
        if outcome.contacts == "NORMAL":
            contacts.run(outcome.plan)
        elif outcome.contacts == "REPLAY":
            contacts.run_replay(outcome.plan)
        else:
            raise internal_error()
        if outcome.line is PROJECTION_FAILED:
            raise internal_error()
        return {**outcome.result, "line": outcome.line}
    return await run_in_threadpool(legacy.run, request, handle)


def _read_structured(kind, flow_id, node_key, slot, request):
    def handle():
        actor = Actor(legacy.authenticate(request))
        snapshot = read_card(flow_id, node_key, slot, actor, Origin())
        return {**snapshot, "projection": ts_adapter.projection(kind, snapshot)}
    return legacy.run(request, handle)


@router.get(BASE + "/test-spec")
def get_test_spec(flow_id: str, node_key: str, slot: str, request: Request):
    return _read_structured(INPUT_TS_SPEC, flow_id, node_key, slot, request)


@router.get(BASE + "/test-brief")
def get_test_brief(flow_id: str, node_key: str, slot: str, request: Request):
    return _read_structured(INPUT_TS_BRIEF, flow_id, node_key, slot, request)


async def _post_structured(kind, flow_id, node_key, slot, request):
    raw = await request.body()
    def handle():
        actor = Actor(legacy.authenticate(request))  # user JWT only, before any body validation
        try:
            body = json.loads(raw)
        except (ValueError, UnicodeError):
            raise invalid("invalid_request", "body", "invalid_format")
        body = ts_adapter.parse_structured_body(kind, body)
        command = ts_adapter.command_of(kind, body)
        req = ReviseRequest(flow_id, node_key, slot, body.get("expected_doc_id"),
                            body.get("expected_revision"), "", actor,
                            idempotency_key=body.get("idempotency_key"), locale=legacy.locale_of(request),
                            structured=command, skip_unchanged=True)
        outcome = revise(req)
        if outcome.contacts == "NORMAL":
            contacts.run(outcome.plan)
        elif outcome.contacts == "REPLAY":
            contacts.run_replay(outcome.plan)
        elif outcome.kind != "UNCHANGED":
            # an unchanged save stored nothing, so nobody is told of a change.
            raise internal_error()
        if outcome.line is PROJECTION_FAILED:
            raise internal_error()
        return {**outcome.result, "line": outcome.line}
    return await run_in_threadpool(legacy.run, request, handle)


@router.post(BASE + "/test-spec/revisions")
async def post_test_spec_revision(flow_id: str, node_key: str, slot: str, request: Request):
    return await _post_structured(INPUT_TS_SPEC, flow_id, node_key, slot, request)


@router.post(BASE + "/test-brief/revisions")
async def post_test_brief_revision(flow_id: str, node_key: str, slot: str, request: Request):
    return await _post_structured(INPUT_TS_BRIEF, flow_id, node_key, slot, request)


# a standalone (certain non-card) document, by doc_id. User JWT only; a card-bound
# document keeps the coordinate routes above (its revision POST here is refused, its read says edit_path=card).
DOC_BASE = "/documents/{doc_id}"


@router.get(DOC_BASE)
def get_standalone_document(doc_id: str, request: Request):
    def handle():
        actor = Actor(legacy.authenticate(request))
        return user_documents.user_read_document(actor, doc_id)
    return legacy.run(request, handle)


@router.post(DOC_BASE + "/revisions")
async def post_standalone_revision(doc_id: str, request: Request):
    raw = await request.body()
    def handle():
        actor = Actor(legacy.authenticate(request))  # authenticate before JSON/object validation
        try:
            body = json.loads(raw)
        except (ValueError, UnicodeError):
            raise invalid("invalid_request", "body", "invalid_format")
        return user_documents.user_revise_document(actor, doc_id, body, legacy.locale_of(request))
    return await run_in_threadpool(legacy.run, request, handle)
