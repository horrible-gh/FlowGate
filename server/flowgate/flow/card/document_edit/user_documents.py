"""Designer (user JWT) read / revise of a standalone document by doc_id.

A document that no card line holds (``target.NON_CARD``) has no card coordinates, so the card
transport (``routes.BASE``) cannot reach it. These two functions give the Designer the same
doc_id contract the chat path already has, without any chat run, ticket or token:

* ``user_read_document``   – consistent body/revision read plus ``edit_path`` (``card`` /
  ``non_card`` / ``unavailable``). The client starts a standalone edit session only for
  ``non_card``; it never guesses the classification itself.
* ``user_revise_document`` – full-body save of an EXISTING certain non-card document. It keeps the
  doc_id and adds one revision through ``chat_documents._revise_non_card`` -> ``legacy_store``:
  in-boundary ``require_non_card`` re-check (a document bound to a card meanwhile, or a failed
  classification, is refused), ``NonCardRule`` (terminal / final-approved / not editable /
  unsupported type / Flow lock), stale-revision conflict and idempotent replay.
  A card-bound document is refused here: its edits keep the card contract (coordinates, line,
  connection-change detection) of ``routes.post_revision``.

The actor is the authenticated user (``Actor(user_id)``, kind ``person``) and the origin the
Designer (``Origin()``), the same pair as the card user routes; the revision event records it.
"""
from __future__ import annotations

from flowgate.workspace.document.repository import documents
from flowgate.flow.card.document_edit.write import contacts
from flowgate.flow.card.document_edit.rules import guards
from flowgate.flow.card.document_edit import read, target
from flowgate.flow.card.document_edit.chat.adapter import IDENTITY_FREE_TYPES
from flowgate.flow.card.document_edit.chat.documents import (_edit_path, _expected_revision, _read_payload, _revise_non_card, _split_frontmatter,
                             with_current_frontmatter)
from flowgate.flow.card.document_edit.contracts import Actor, Origin
from flowgate.flow.card.document_edit.errors import GraphApiError, internal_error, invalid, refuse_succeeded_root
from flowgate.flow.card.document_edit.rules.validation import KEY_RE, required_text

REVISE_FIELDS = frozenset({"expected_revision", "content", "idempotency_key"})


def _document(doc_id):
    required_text(doc_id, "doc_id", "invalid_request")
    doc = documents.get_by_id(doc_id.strip())
    if doc is None:
        raise GraphApiError(404, "document_not_found", {"doc_id": doc_id})
    return doc


def _body(raw):
    if not isinstance(raw, dict):
        raise invalid("invalid_request", "body", "invalid_format")
    unknown = sorted(set(raw) - REVISE_FIELDS)
    if unknown:
        raise GraphApiError(422, "invalid_request", {"errors": [
            {"field": k, "reason": "unknown_field"} for k in unknown]})
    return raw


def _idempotency_key(value):
    # Required: without a key ``legacy_store`` skips the replay judgement and a resend would add a revision.
    required_text(value, "idempotency_key", "invalid_request")
    if not KEY_RE.fullmatch(value):
        raise invalid("invalid_request", "idempotency_key", "invalid_format")
    return value


def _kept_frontmatter(doc, content):
    """Designer saves keep the current document header, ignoring an uploaded header.

    Only the first closed front matter block is replaced; the remaining Markdown is
    kept verbatim, including any further fences. AI saves retain their identity checks.
    Empty input, identity-free types and unreadable current bodies keep existing checks.
    """
    if not isinstance(content, str) or not content.strip():
        return content
    if doc.get("type_code") in IDENTITY_FREE_TYPES:
        return content
    _current, body = read._snapshot_parts(doc["doc_id"])
    if body.state != "readable":
        return content
    uploaded_header, uploaded_body = _split_frontmatter(content)
    if uploaded_header is None:
        return with_current_frontmatter(content, body.text)
    current_header, _ = _split_frontmatter(body.text or "")
    if current_header is None:
        return _with_uploaded_contract(doc, content, uploaded_body)
    if not current_header.endswith("\n"):
        current_header += "\n"
    return _with_uploaded_contract(doc, content, current_header + uploaded_body)


def _with_uploaded_contract(doc, content, kept):
    """A TS uploaded whole as a specification (its header declaring ``test_contract_version: 2``) keeps that
    declaration in the header it is saved with. The kept header is the document's (identity), which a scenario written
    before the contract has no marker in -- so the upload was judged a legacy TS by its body and refused
    (``legacy_not_revisable``) although it held cases. Only the contract declaration is carried, only upward: every
    other uploaded header line is still ignored, and an upload without it never drops the document's own."""
    if str(doc.get("type_code") or "").upper() != "TS":
        return kept
    from flowgate.delivery.verify.runs import spec  # noqa: PLC0415 — the TS contract reader
    if not spec.is_spec_content(content) or spec.is_spec_content(kept):
        return kept
    header, rest = _split_frontmatter(kept)
    if header is None:
        header, rest = "", kept
    return spec.ensure_spec_frontmatter(header.rstrip("\r\n")) + "\n" + rest


def keep_card_frontmatter(req):
    """The card route's request with ``_kept_frontmatter`` applied. Only the request's own Flow document is read;
    ``revise`` still checks that it is the line's document, its revision, the permission and the identity."""
    from dataclasses import replace
    doc_id = req.expected_doc_id
    doc = documents.get_by_id(doc_id) if isinstance(doc_id, str) and doc_id else None
    if not doc or doc.get("group_id") != req.flow_id:
        return req
    content = _kept_frontmatter(doc, req.content)
    return req if content is req.content else replace(req, content=content)


def user_read_document(actor: Actor, doc_id: str) -> dict:
    doc = _document(doc_id)
    guards.authorize(actor, doc["project_id"], "project.document.read", flow_id=doc.get("group_id"))
    fresh, body = read._snapshot_parts(doc["doc_id"])
    return _read_payload(fresh, body, target.classify_card_slot(fresh))


def user_revise_document(actor: Actor, doc_id: str, raw_body, locale: str = "ko") -> dict:
    """``raw_body`` is the decoded JSON object (authentication already happened in the route)."""
    body = _body(raw_body)
    expected = _expected_revision(body.get("expected_revision"))
    content = body.get("content")
    required_text(content, "content", "invalid_content", nonempty=False)
    key = _idempotency_key(body.get("idempotency_key"))
    doc = _document(doc_id)
    guards.authorize(actor, doc["project_id"], "project.document.update", flow_id=doc.get("group_id"))
    refuse_succeeded_root(doc)  # before the classification: a card's old root would be ``card_binding_missing``
    classification = target.classify_card_slot(doc)
    if classification == target.CARD:
        raise invalid("card_binding_missing", "card_binding", "invalid_format", doc,
                      validation={"reason": "card_document"})
    if classification != target.NON_CARD:
        raise invalid("card_binding_missing", "card_binding", "invalid_format", doc,
                      validation={"reason": "card_edit_unavailable"})
    content = _kept_frontmatter(doc, content)
    kind, result, plan, _line = _revise_non_card(doc, expected, content, actor, Origin(), key, None, None, locale,
                                                 edit_reason=None)
    if kind == "SAVED":
        contacts.run(plan)
    elif kind == "REPLAYED":
        contacts.run_replay(plan)
    else:
        raise internal_error()
    return {**result, "edit_path": _edit_path(target.NON_CARD)}
