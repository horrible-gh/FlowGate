"""Graph definition routes and the card title save.
Thin: no judgement lives here."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Request

from flowgate.flow.graph.model.draft_request import parse_draft, parse_version, sort_errors
from flowgate.flow.graph.canvas import canvas as canvas_service, node_title
from flowgate.flow.graph.canvas import flow_archive  # imported at start: its archive job settle hook is installed then
from flowgate.flow.graph.engine.nodes import confirm as confirm_service
from flowgate.flow.graph.engine import graph_service, subflow_edit

from flowgate.flow.graph.http import envelope
from flowgate.flow.graph.http.graph_messages import fill_issue_messages

router = APIRouter(prefix="/api/v1", tags=["GraphDefinition"])


@router.get("/flows/{flow_id}/archive")
def get_flow_archive(flow_id: str, request: Request):
    return envelope.run(request, lambda: flow_archive.read(
        flow_id, envelope.authenticate(request), envelope.authorize))


@router.post("/flows/{flow_id}/archive")
def archive_flow(flow_id: str, request: Request):
    return envelope.run(request, lambda: flow_archive.change(
        flow_id, envelope.authenticate(request), True, envelope.authorize))


@router.post("/flows/{flow_id}/restore")
def restore_flow(flow_id: str, request: Request):
    return envelope.run(request, lambda: flow_archive.change(
        flow_id, envelope.authenticate(request), False, envelope.authorize))


@router.get("/projects/{project_id}/archived-flow-folders")
def get_archived_flow_folders(project_id: str, request: Request):
    """Archived Flows whose folders were left behind, with what would go. Read only."""
    def handle() -> dict:
        from flowgate.flow.graph.canvas import archived_flow_folders
        envelope.authorize_project(envelope.authenticate(request), project_id, "read")
        return archived_flow_folders.scan(project_id)
    return envelope.run(request, handle)


@router.post("/projects/{project_id}/archived-flow-folders/cleanup")
def clean_archived_flow_folders(project_id: str, request: Request, body: Any = Body(default=None)):
    """The explicit cleanup (``confirm: true``) of the listed archived Flows' folders."""
    def handle() -> dict:
        from flowgate.flow.graph.canvas import archived_flow_folders
        user_id = envelope.authenticate(request)
        envelope.authorize_project(user_id, project_id, "write")
        flow_ids, errors = archived_flow_folders.parse_cleanup(body)
        if errors:
            raise envelope.invalid(request, errors)
        return archived_flow_folders.clean(project_id, user_id, flow_ids)
    return envelope.run(request, handle)


@router.get("/flows/{flow_id}/nodes/{node_key}/ai-invocations")
def get_ai_invocations(flow_id: str, node_key: str, request: Request):
    def handle():
        from flowgate.ai.roles import invocation_view
        user_id = envelope.authenticate(request)
        envelope.authorize(user_id, canvas_service.load_flow(flow_id), "read")
        values, errors = invocation_view.query(request.query_params)
        if errors:
            raise envelope.invalid(request, errors)
        return invocation_view.payload(flow_id, node_key, **values)
    return envelope.run(request, handle)


@router.get("/flows/{flow_id}/graph")
def get_flow_graph(flow_id: str, request: Request):
    def handle() -> dict:
        user_id = envelope.authenticate(request)
        envelope.client_id_of(request)
        envelope.authorize(user_id, canvas_service.load_flow(flow_id), "read")
        return graph_service.graph_payload(flow_id)

    return envelope.run(request, handle)


@router.get("/flows/{flow_id}/graph/revisions/{revision_no}")
def get_flow_graph_revision(flow_id: str, revision_no: str, request: Request):
    def handle() -> dict:
        user_id = envelope.authenticate(request)
        envelope.client_id_of(request)
        if not (revision_no.isascii() and revision_no.isdigit()) or int(revision_no) < 1:
            raise envelope.invalid(request, [{"field": "revision_no", "reason": "not_positive_integer"}])
        group = canvas_service.load_flow(flow_id)
        envelope.authorize(user_id, group, "read")
        return graph_service.revision_payload(flow_id, int(revision_no))

    return envelope.run(request, handle)


@router.put("/flows/{flow_id}/graph/draft")
def put_flow_graph_draft(flow_id: str, request: Request, body: Any = Body(default=None)):
    def handle() -> dict:
        user_id = envelope.authenticate(request)
        client_id = envelope.client_id_of(request)
        req = parse_draft(body)
        if req.draft_version is None:
            raise envelope.invalid(request, sort_errors(req.errors))
        group = canvas_service.load_flow(flow_id)
        envelope.authorize(user_id, group, "write")
        # A person's Canvas save is a placement: a new arrow that feeds a plain card from two lines is refused.
        return graph_service.save_draft(group, user_id, req, client_id, envelope.locale_of(request), join_rule=True)

    return envelope.run(request, handle)


@router.post("/flows/{flow_id}/graph/draft/move")
def post_flow_graph_move(flow_id: str, request: Request, body: Any = Body(default=None)):
    """Cards into a subflow, or out of it: ``{"draft_version", "cards": [node_key], "subflow": node_key | null}``."""
    def handle() -> dict:
        user_id, client_id = envelope.authenticate(request), envelope.client_id_of(request)
        version, cards, subflow_key, errors = subflow_edit.parse_move(body)
        if errors:
            raise envelope.invalid(request, errors)
        group = canvas_service.load_flow(flow_id)
        envelope.authorize(user_id, group, "write")
        return subflow_edit.move_cards(group, user_id, version, cards, subflow_key, client_id,
                                       envelope.locale_of(request))

    return envelope.run(request, handle)


@router.delete("/flows/{flow_id}/graph/subflows/{node_key}")
def delete_flow_graph_subflow(flow_id: str, node_key: str, request: Request):
    """A subflow card with every card inside (``?draft_version=``)."""
    def handle() -> dict:
        user_id, client_id = envelope.authenticate(request), envelope.client_id_of(request)
        version, errors = subflow_edit.parse_query_version(request.query_params.get("draft_version"))
        if errors:
            raise envelope.invalid(request, errors)
        group = canvas_service.load_flow(flow_id)
        envelope.authorize(user_id, group, "write")
        return subflow_edit.remove_subflow(group, user_id, version, node_key, client_id, envelope.locale_of(request))

    return envelope.run(request, handle)


@router.put("/flows/{flow_id}/graph/lines/mainline")
def put_flow_graph_line_mainline(flow_id: str, request: Request, body: Any = Body(default=None)):
    """Which arrow of a branch card continues its line (``{"source", "target" | null}``); the branch menu edits it."""
    def handle() -> dict:
        from flowgate.flow.graph.engine import line_service
        user_id = envelope.authenticate(request)
        envelope.client_id_of(request)
        source, target, errors = line_service.parse_mainline(body)
        if errors:
            raise envelope.invalid(request, errors)
        group = canvas_service.load_flow(flow_id)
        envelope.authorize(user_id, group, "write")
        return line_service.set_mainline(group, user_id, source, target)

    return envelope.run(request, handle)


@router.post("/flows/{flow_id}/graph/draft/validate")
def post_flow_graph_validate(flow_id: str, request: Request, body: Any = Body(default=None)):
    def handle() -> dict:
        user_id = envelope.authenticate(request)
        envelope.client_id_of(request)
        version, errors = parse_version(body, minimum=1)
        if errors:
            raise envelope.invalid(request, errors)
        group = canvas_service.load_flow(flow_id)
        envelope.authorize(user_id, group, "write")
        result = graph_service.validate_draft(group, user_id, version)
        return {**result, "issues": fill_issue_messages(result["issues"], envelope.locale_of(request))}

    return envelope.run(request, handle)


@router.post("/flows/{flow_id}/graph/revisions")
def post_flow_graph_revision(flow_id: str, request: Request, body: Any = Body(default=None)):
    def handle() -> dict:
        user_id, client_id = envelope.authenticate(request), envelope.client_id_of(request)
        version, errors = parse_version(body, minimum=1)
        base = body.get("base_revision_no") if isinstance(body, dict) else None
        if base is not None and (not isinstance(base, int) or isinstance(base, bool) or base < 1):
            errors.append({"field": "base_revision_no", "reason": "not_positive_integer_or_null"})
        if errors:
            raise envelope.invalid(request, errors)
        group = canvas_service.load_flow(flow_id)
        envelope.authorize(user_id, group, "write")
        return confirm_service.confirm_revision(group, user_id, version, base, client_id)

    return envelope.run(request, handle, status=201)


def _title_of(body: Any) -> tuple[Any, list[dict]]:
    """The ``title`` of a title save body; anything else in it (a state version too) is ignored."""
    if not isinstance(body, dict):
        return None, [{"field": "body", "reason": "not_an_object"}]
    if "title" not in body:
        return None, [{"field": "title", "reason": "required"}]
    if not isinstance(body["title"], str):
        return None, [{"field": "title", "reason": "not_a_string"}]
    return body["title"], []


@router.put("/flows/{flow_id}/graph/nodes/{node_key}/title")
def put_flow_graph_node_title(flow_id: str, node_key: str, request: Request, body: Any = Body(default=None)):
    def handle() -> dict:
        user_id = envelope.authenticate(request)
        client_id = envelope.client_id_of(request)
        group = canvas_service.load_flow(flow_id)
        envelope.authorize(user_id, group, "write")
        title, errors = _title_of(body)
        if errors:
            raise envelope.invalid(request, errors)
        return node_title.save_human_title(group, node_key, title, user_id, client_id)

    return envelope.run(request, handle)
