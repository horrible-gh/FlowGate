"""Existing Agent reads compose their content and document revision from one snapshot."""
from flowgate.flow.card.document_edit import target
from flowgate.flow.card.document_edit.read import _snapshot_parts
from flowgate.flow.card.document_edit.agent.binding import missing


def read(doc):
    classification = target.classify_card_slot(doc)
    if classification == target.UNAVAILABLE:
        raise RuntimeError("card_edit_unavailable")
    if classification == target.NON_CARD:
        from flowgate.workspace.document.core import v1_routes as document_routes
        content = document_routes._resolve_live_content(doc)
        return doc, content, document_routes._content_state(doc, content)
    fresh, body = _snapshot_parts(doc["doc_id"])
    return {**fresh, "_snapshot_content_state": body.state}, body.text if body.state == "readable" else None, body.state


def mention(doc):
    if target.classify_card_slot(doc) == target.NON_CARD:
        return doc, None
    fresh, content, state = read(doc)
    return {**fresh, "content": content, "content_state": state}, state
