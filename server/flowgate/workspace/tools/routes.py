"""Tool installation API of the settings screen (administrators only).

GET    /api/v1/system/tools                 state of every tool, its AI provider, failed start steps
POST   /api/v1/system/tools/installs        start an install
GET    /api/v1/system/tools/installs/{id}   state of an install
DELETE /api/v1/system/tools/installs/{id}   cancel an install
DELETE /api/v1/system/tools/{tool}          remove a tool FlowGate installed

Answers have the shape of the install app: the installer's own fields plus ``ok: true``, or
``{"ok": false, "error": <code>}``. The data folder is always the server's own.
"""
from functools import wraps

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from flowgate.account.identity.rbac.decorators import require_permission
from flowgate.workspace.tools import service
from tools_install import ToolsError

router = APIRouter(prefix="/system/tools", tags=["SystemTools"])


def answer(handler):
    @wraps(handler)
    def wrapped(*args, **kwargs):
        try:
            return {"ok": True, **(handler(*args, **kwargs) or {})}
        except ToolsError as exc:
            return JSONResponse(status_code=exc.status, content={"ok": False, "error": exc.code})
    return wrapped


class InstallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tools: list[str] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)
    reinstall: StrictBool = False


@router.get("")
@answer
def get_tools(user=Depends(require_permission("system.settings.manage"))):
    return service.snapshot()


@router.post("/installs")
@answer
def start_install(body: InstallRequest, user=Depends(require_permission("system.settings.manage"))):
    return service.start_install(body.tools, body.skipped, body.reinstall)


@router.get("/installs/{install_id}")
@answer
def get_install(install_id: str, user=Depends(require_permission("system.settings.manage"))):
    return service.get_install(install_id)


@router.delete("/installs/{install_id}")
@answer
def cancel_install(install_id: str, user=Depends(require_permission("system.settings.manage"))):
    return service.cancel_install(install_id)


@router.delete("/{tool}")
@answer
def remove_tool(tool: str, user=Depends(require_permission("system.settings.manage"))):
    return service.remove_tool(tool)
