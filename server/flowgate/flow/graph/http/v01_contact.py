"""The v0.1 side of the engine router (contact-point list, the plan).

The only Graph module the v0.1 routes import. Each contact adds one call after the existing v0.1
guards; refusals use the v0.1 flat error shape (``{"error", "doc_id", "group_id",
"graph_revision_no"}``, HTTP 409) because v0.1 clients already read it. For an unassigned or v0.1
Flow every call returns exactly what v0.1 would have.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from fastapi.responses import JSONResponse

from flowgate.flow.graph.engine import v01_contact as _contact

REFUSAL_STATUS = 409


def guarded_assignment(doc: Optional[dict], call: Callable[[], Any], actor: Optional[str] = None) -> Any:
    """decide / sequence save of the v0.1 document ``doc`` (as the route already read it): the
    v0.1 call's result, or a 409 JSONResponse refusal.

    On an unassigned Flow the call runs inside the Flow guard so that it and a Graph
    confirmation cannot both assign the Flow.
    """
    return _answered(_contact.guarded_v01_assignment(doc, call, actor))


def _answered(outcome: Any) -> Any:
    if isinstance(outcome, _contact.V01Rejection):
        return JSONResponse(status_code=REFUSAL_STATUS, content=outcome.body())
    return outcome


def guarded_root_conversion(doc: Optional[dict], call: Callable[[], Any], actor: Optional[str] = None,
                            origin_client_id: Optional[str] = None) -> Any:
    """R↔B root-type conversion of ``doc``: guarded like a sequence save (``guarded_assignment``), except that a Flow
    a Graph owns is not refused here. ``call`` is ``documents.root_conversion.execute_root_conversion``: it joins the
    guard of an unassigned Flow, takes the guard of a Graph Flow itself, judges inside it, and moves the card lines
    and the draft cards or the Graph's root references.
    ``origin_client_id``: the requesting tab's ``x-canvas-client-id`` as sent (or None), named by the Canvas
    event when it has the the plan format; any other value is ignored, never refused."""
    from flowgate.flow.graph.engine.root_conversion_cards import conversion_origin

    from flowgate.flow.graph.http.envelope import CLIENT_ID_RE

    origin = origin_client_id if isinstance(origin_client_id, str) and CLIENT_ID_RE.match(origin_client_id) else None

    def originated() -> Any:
        with conversion_origin(origin):
            return call()

    outcome = _contact.guarded_v01_assignment(doc, originated, actor)
    if isinstance(outcome, _contact.V01Rejection) and outcome.error == "flow_owned_by_graph":
        return originated()                 # refused before the call, also when the Flow was confirmed meanwhile
    return _answered(outcome)


def progress_refusal(doc: Optional[dict]) -> Optional[tuple[str, dict]]:
    """advance: ``(code, flat body)`` to answer with 409, or None to continue as v0.1."""
    refused = _contact.progress_refusal(doc)
    return (refused.error, refused.body()) if refused is not None else None


def time_machine_refusal(doc: Optional[dict], request=None) -> Optional[JSONResponse]:
    """v0.1 reopen/restore stop before touching Graph-owned state.

    Reuse the engine router's existing read-only ownership contact. v0.1 and
    unassigned flows pass unchanged; conflicts retain the ownership-conflict code.
    """
    from flowgate.flow.graph.http import envelope
    refused = _contact.progress_refusal(doc)
    if refused is None:
        return None
    body = refused.body()
    code = "graph_engine_owned" if refused.error == "flow_owned_by_graph" else refused.error
    body.update(error=code, code=code, message=envelope.message(code, request))
    return JSONResponse(status_code=REFUSAL_STATUS, content=body)


def after_inbox_registered(flow_id: Optional[str], doc_id: str, doc_type: str, token_id: Optional[str]) -> None:
    """inbox registration committed (Step 7.5 done). Never raises, never changes the response."""
    _contact.after_document_event("inbox_registered", flow_id,
                                  {"doc_id": doc_id, "doc_type": doc_type, "token_id": token_id})


def after_inbox_edited(flow_id: Optional[str], doc_id: str, revision_no: int, token_id: Optional[str]) -> None:
    """inbox edit committed: the document's new revision ``revision_no`` registered in place (the earlier change WP-4: a
    node's result revised in place is a new submission its card follows). Never raises, never changes the response."""
    _contact.after_document_event("inbox_edited", flow_id,
                                  {"doc_id": doc_id, "revision_no": revision_no, "token_id": token_id})


def after_review_decided(flow_id: Optional[str], doc_id: str, action: str) -> None:
    """review decision committed (approve / reject / mark_revised). Never raises."""
    _contact.after_document_event("review_decided", flow_id, {"doc_id": doc_id, "action": action})
