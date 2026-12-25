"""GET /api/v1/me/capabilities: the permission reads a screen repeats, answered in one request.

Every part is ``{"status", "body"}`` and equals what its own route answers: GET /auth/me (always),
GET /api/v1/projects/{id}/capabilities, GET /api/v1/projects?status=active and GET /api/v1/workspaces.
The parts are read side by side and each is sent, on a line of its own, the moment it is ready; the whole body is
one JSON object. A part that is refused or fails leaves the other parts answered. A lost database fails the whole
request, or, once a part has been sent, every part still out with the same 503.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator, Callable, Iterator, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from flowgate.account.identity.auth.middleware import get_current_user, oauth2_scheme, verify_token
from flowgate.account.identity.auth.routes import me
from flowgate.account.identity.workspaces.routes import list_workspaces
from flowgate.infra.db.resilience import unavailable
from flowgate.infra.process import route_logging
from flowgate.workspace.project.settings.routes import get_project_capabilities, list_projects_endpoint

router = APIRouter()


def _line(name: str, status: int, body: Any) -> bytes:
    part = json.dumps({"status": status, "body": jsonable_encoder(body)},
                      ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return f'"{name}":{part}\n'.encode("utf-8")


def _part(name: str, read: Callable[[], dict]) -> tuple[bytes, Optional[Exception]]:
    """The part's line, and the error when the database was lost."""
    try:
        return _line(name, 200, read()), None
    except HTTPException as exc:
        return _line(name, exc.status_code, {"detail": exc.detail}), None
    except Exception as exc:
        if unavailable(exc):
            return _line(name, 503, "Service Temporarily Unavailable"), exc
        route_logging.get_logger(__name__).error("permission read failed: part=%s", name, exc_info=True)
        return _line(name, 500, "Internal Server Error"), None


async def _body(first: bytes, arriving: Iterator) -> AsyncIterator[bytes]:
    yield b"{" + first
    for part in arriving:
        line, lost = await part
        if lost is not None:
            route_logging.get_logger(__name__).error("permission read lost the database", exc_info=lost)
        yield b"," + line
    yield b"}"


def _caller(request: Request, token: str = Depends(oauth2_scheme)) -> Callable[[], dict]:
    """The signed-in user. The parts' own routes refuse a worker token after the access boundary has let it
    through, so for one the refusal is raised inside each part."""
    if "worker" in request.state.access_identity:
        return lambda: get_current_user(verify_token(token))
    user = get_current_user(verify_token(token, request))
    return lambda: user


def _project(request: Request, caller: Callable[[], dict], project_id: str) -> dict:
    from flowgate.account.identity.auth.access_boundary import check_projects
    from flowgate.account.identity.rbac import access

    check_projects(request.state.access_identity, [("project_id", project_id)], access.READ_PERMISSION,
                   read_request=True)
    return get_project_capabilities(project_id, caller())


# The project is not named `project_id`: the access boundary would refuse the whole request for it, and a person
# who lost only that project would get none of the other parts.
@router.get("/api/v1/me/capabilities")
async def my_capabilities(
    request: Request,
    capability_project: Optional[str] = None,
    projects: bool = False,
    workspaces: bool = False,
    caller: Callable[[], dict] = Depends(_caller),
):
    reads: dict[str, Callable[[], dict]] = {"me": lambda: me(caller())}
    if capability_project:
        reads["project"] = lambda: _project(request, caller, capability_project)
    if projects:
        reads["projects"] = lambda: list_projects_endpoint("active", caller())
    if workspaces:
        reads["workspaces"] = lambda: list_workspaces(caller())
    arriving = iter(asyncio.as_completed(
        [asyncio.create_task(run_in_threadpool(_part, name, read)) for name, read in reads.items()]))
    first, lost = await next(arriving)
    if lost is not None:
        raise lost
    return StreamingResponse(_body(first, arriving), media_type="application/json",
                             headers={"X-Accel-Buffering": "no"})
