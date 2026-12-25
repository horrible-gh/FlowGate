"""Run routes. Thin: no judgement lives here.

``GET /runs/{run_id}/command-result[?command_seq=N]`` — the result of one step / full command
(``flowgate.flow.graph.run.command_result``, a read only): 200 ``{"command_result": …}``, 404 ``command_not_found``, 422 for a
``command_seq`` that is not a positive integer."""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Body, Request

from flowgate.flow.graph.model.run_request import (
    parse_command_request_id, parse_command_seq, parse_gate_decision, parse_gate_intent, parse_mode, parse_page, parse_reason, parse_start,
    parse_subflow,
)
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.canvas import canvas as canvas_service
from flowgate.flow.graph.engine.nodes import gate as gate_service
from flowgate.flow.graph.engine.run import service as run_service

from flowgate.flow.graph.http import envelope

router = APIRouter(prefix="/api/v1", tags=["GraphRun"])


@router.post("/flows/{flow_id}/runs")
def post_flow_run(flow_id: str, request: Request, body: Any = Body(default=None)):
    def handle() -> dict:
        user_id = envelope.authenticate(request)
        envelope.client_id_of(request)
        revision_no, errors = parse_start(body)
        mode, mode_errors = parse_mode(body)                    # step / full
        subflow, subflow_errors = parse_subflow(body)           # only the cards inside this subflow
        command_request_id, cid_errors = parse_command_request_id(body)
        errors = errors or mode_errors or subflow_errors  # Preserve legacy validation precedence without an ID.
        errors = errors + [e for e in cid_errors if e not in errors]
        if errors:
            raise envelope.invalid(request, errors)
        group = canvas_service.load_flow(flow_id)
        envelope.authorize(user_id, group, "write")
        result = run_service.start_run(group, user_id, revision_no, mode, command_request_id, subflow=subflow)
        try:
            from flowgate.flow.graph.ports import first_names_hooks
            first_names_hooks.schedule(flow_id, user_id, result["run"]["revision_no"])
        except Exception:
            pass  # Optional naming cannot turn an accepted run into an error.
        return result

    return envelope.run(request, handle, status=201)


def _command_access(flow_id: str, cid: str, request: Request, permission: str):
    user_id = envelope.authenticate(request)
    envelope.client_id_of(request)
    normalized, errors = parse_command_request_id({"command_request_id": cid})
    if errors:
        raise envelope.invalid(request, errors)
    group = canvas_service.load_flow(flow_id)
    envelope.authorize(user_id, group, permission)
    return user_id, normalized


@router.get("/flows/{flow_id}/runs/commands/{command_request_id}")
def get_flow_command(flow_id: str, command_request_id: str, request: Request):
    def handle() -> dict:
        _, cid = _command_access(flow_id, command_request_id, request, "read")
        return run_service.command_lookup(flow_id, cid)
    return envelope.run(request, handle)


@router.post("/flows/{flow_id}/runs/commands/{command_request_id}/void")
def post_flow_command_void(flow_id: str, command_request_id: str, request: Request):
    def handle() -> dict:
        user_id, cid = _command_access(flow_id, command_request_id, request, "write")
        return run_service.void_command(flow_id, cid, user_id)
    return envelope.run(request, handle)


@router.get("/flows/{flow_id}/runs/revision-adoption")
def get_flow_revision_adoption(flow_id: str, request: Request):
    """Read-only pre-confirm assessment; refusals keep the command's error code and params."""
    def handle() -> dict:
        from flowgate.flow.graph.run.revision import check_draft_adoption
        user_id = envelope.authenticate(request)
        envelope.client_id_of(request)
        group = canvas_service.load_flow(flow_id)
        envelope.authorize(user_id, group, "read")
        try:
            return check_draft_adoption(group)
        except GraphApiError as exc:
            return {"adoptable": False, "error": {
                "code": exc.code, "params": exc.params, "status": exc.status,
                "message": exc.message or envelope.message(exc.message_key or exc.code, request)}}

    return envelope.run(request, handle)


@router.get("/flows/{flow_id}/runs/current")
def get_flow_current_run(flow_id: str, request: Request):
    def handle() -> dict:
        user_id = envelope.authenticate(request)
        envelope.client_id_of(request)
        group = canvas_service.load_flow(flow_id)
        envelope.authorize(user_id, group, "read")
        return run_service.current_run(group)

    return envelope.run(request, handle)


@router.get("/flows/{flow_id}/runs")
def get_flow_runs(flow_id: str, request: Request, limit: Optional[str] = None, offset: Optional[str] = None):
    def handle() -> dict:
        user_id = envelope.authenticate(request)
        envelope.client_id_of(request)
        (lim, off), errors = parse_page(limit, offset)
        if errors:
            raise envelope.invalid(request, errors)
        group = canvas_service.load_flow(flow_id)
        envelope.authorize(user_id, group, "read")
        return run_service.list_runs(group, lim, off)

    return envelope.run(request, handle)


@router.get("/runs/{run_id}")
def get_run(run_id: str, request: Request):
    def handle() -> dict:
        user_id = envelope.authenticate(request)
        envelope.client_id_of(request)
        group = canvas_service.load_flow(run_service.run_flow_id(run_id))
        envelope.authorize(user_id, group, "read")
        return run_service.get_run(run_id)

    return envelope.run(request, handle)


@router.get("/runs/{run_id}/command-result")
def get_run_command_result(run_id: str, request: Request, command_seq: Optional[str] = None):
    def handle() -> dict:
        from flowgate.flow.graph.run import command_result
        user_id = envelope.authenticate(request)
        envelope.client_id_of(request)
        seq, errors = parse_command_seq(command_seq)
        if errors:
            raise envelope.invalid(request, errors)
        group = canvas_service.load_flow(run_service.run_flow_id(run_id))
        envelope.authorize(user_id, group, "read")
        try:
            return command_result.payload(run_id, seq)
        except command_result.CommandNotFound:
            raise GraphApiError(404, "command_not_found", {"run_id": run_id, "command_seq": seq})

    return envelope.run(request, handle)


def _control(request: Request, run_id: str, body: Any, action, with_mode: bool = False) -> dict:
    user_id = envelope.authenticate(request)
    envelope.client_id_of(request)
    reason, errors = parse_reason(body)
    mode, mode_errors = parse_mode(body) if with_mode else (None, [])
    subflow, subflow_errors = parse_subflow(body) if with_mode else (None, [])
    errors = errors or mode_errors or subflow_errors
    if errors:
        raise envelope.invalid(request, errors)
    group = canvas_service.load_flow(run_service.run_flow_id(run_id))
    envelope.authorize(user_id, group, "write")
    if with_mode:
        return action(group, run_id, reason, user_id, mode, subflow)
    return action(group, run_id, reason, user_id)


@router.post("/runs/{run_id}/pause")
def post_run_pause(run_id: str, request: Request, body: Any = Body(default=None)):
    """Pause (running -> paused), independently of Stop."""
    return envelope.run(request, lambda: _control(request, run_id, body, run_service.pause_run))


@router.post("/runs/{run_id}/stop")
def post_run_stop(run_id: str, request: Request, body: Any = Body(default=None)):
    """Stop: stopping, the AI processes ended, then idle (stopped)."""
    return envelope.run(request, lambda: _control(request, run_id, body, run_service.stop_run))


@router.post("/runs/{run_id}/resume")
def post_run_resume(run_id: str, request: Request, body: Any = Body(default=None)):
    """A paused / idle run goes on; ``mode`` (step / full) makes it a new command, and so does ``subflow`` (the
    command is then for the cards inside that subflow only)."""
    return envelope.run(request, lambda: _control(request, run_id, body, run_service.resume_run, with_mode=True))


@router.post("/runs/{run_id}/nodes/{node_key}/gate-decision")
def post_gate_decision(run_id: str, node_key: str, request: Request, body: Any = Body(default=None)):
    """A new client also sends ``request_id``, ``expected_attempt_id`` and
    ``expected_settings_version``; the answer is 200 (rejected / confirmed at once) or 202 (the confirm's Git apply or
    archive accepted as a job). The actor is the authenticated user, never a body field."""
    def handle() -> dict:
        user_id = envelope.authenticate(request)
        envelope.client_id_of(request)
        (decision, comment), errors = parse_gate_decision(body)
        intent, intent_errors = parse_gate_intent(body)
        errors = errors + intent_errors
        if errors:
            raise envelope.invalid(request, errors)
        group = canvas_service.load_flow(run_service.run_flow_id(run_id))
        envelope.authorize(user_id, group, "write")
        return gate_service.decide_gate(group, run_id, node_key, decision, comment, user_id, intent)

    return envelope.run(request, handle)
