"""Designer terminal API.

Paths (under ``/flowgate/api/v1/terminal``), fixed with the screen card:

* ``GET /status?flow_id=`` -- anyone signed in; the screen hides its button from it.
* ``GET /sessions`` -- administrators only: the caller's own live shells.
* ``POST /sessions`` -- administrators only (no on/off setting); returns a one-time
  30-second ticket for the WebSocket so the login token never appears in a URL:
  200 for the shell the caller already has in this Flow, 201 for a new one.
* ``WS /ws?ticket=`` -- the terminal stream.
* ``DELETE /sessions/{session_id}`` -- ends the session and its whole process tree.

Handlers are plain ``def`` (FastAPI's worker pool) except the WebSocket, whose blocking
steps run through ``anyio.to_thread`` inside ``terminal_sessions.serve_websocket``.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, WebSocket
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.workspace.terminal import sessions as terminal_sessions
from flowgate.workspace.terminal.sessions import TerminalError

router = APIRouter(prefix="/api/v1/terminal", tags=["Terminal"])


class CreateSessionBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    flow_id: str = Field(min_length=1, max_length=255)
    cols: int = Field(default=80, ge=1, le=terminal_sessions.MAX_DIMENSION)
    rows: int = Field(default=24, ge=1, le=terminal_sessions.MAX_DIMENSION)
    client_id: Optional[str] = Field(default=None, max_length=64)
    take_over: bool = True
    session_id: Optional[str] = Field(default=None, max_length=255)


def _refused(exc: TerminalError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content=exc.body())


@router.get("/status")
def terminal_status(flow_id: Optional[str] = Query(default=None, max_length=255),
                    user: dict = Depends(get_current_user)):
    return terminal_sessions.manager.status(user, flow_id)


@router.get("/sessions")
def list_terminal_sessions(user: dict = Depends(get_current_user)):
    try:
        return terminal_sessions.manager.sessions(user)
    except TerminalError as exc:
        return _refused(exc)


@router.post("/sessions", status_code=201)
def create_terminal_session(body: CreateSessionBody, user: dict = Depends(get_current_user)):
    try:
        created = terminal_sessions.manager.create(user, body.flow_id, body.cols, body.rows,
                                                   client_id=body.client_id or None, take_over=body.take_over,
                                                   session_id=body.session_id or None)
    except TerminalError as exc:
        return _refused(exc)
    return JSONResponse(status_code=200 if created["resumed"] else 201, content=created)


@router.delete("/sessions/{session_id}", status_code=204)
def delete_terminal_session(session_id: str, user: dict = Depends(get_current_user)):
    try:
        terminal_sessions.manager.close(user, session_id)
    except TerminalError as exc:
        return _refused(exc)
    return Response(status_code=204)


@router.websocket("/ws")
async def terminal_socket(websocket: WebSocket, ticket: str = Query(default="", max_length=128)):
    await terminal_sessions.serve_websocket(websocket, ticket)

