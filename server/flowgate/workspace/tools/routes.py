"""Tool installation and login API of the settings screen (administrators only).

GET    /api/v1/system/tools                 state of every tool, its AI provider, failed start steps;
                                            ``recheck=true`` repeats the version and sudo checks
POST   /api/v1/system/tools/installs        start an install
GET    /api/v1/system/tools/installs/{id}   state of an install
DELETE /api/v1/system/tools/installs/{id}   cancel an install
DELETE /api/v1/system/tools/{tool}          remove a tool FlowGate installed
POST   /api/v1/system/tools/logins          sign Claude, Codex or Gemini in
GET    /api/v1/system/tools/logins/{id}     state of a login
POST   /api/v1/system/tools/logins/{id}/code   the code Claude or Gemini asks for
DELETE /api/v1/system/tools/logins/{id}     cancel a login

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
from tools_login import LoginError

router = APIRouter(prefix="/system/tools", tags=["SystemTools"])


def answer(handler):
    @wraps(handler)
    def wrapped(*args, **kwargs):
        try:
            return {"ok": True, **(handler(*args, **kwargs) or {})}
        except (ToolsError, LoginError) as exc:
            return JSONResponse(status_code=exc.status, content={"ok": False, "error": exc.code})
    return wrapped


class InstallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tools: list[str] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)
    reinstall: StrictBool = False


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool: str


class LoginCodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str


@router.get("")
@answer
def get_tools(recheck: bool = False, user=Depends(require_permission("system.settings.manage"))):
    return service.snapshot(recheck)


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


@router.post("/logins")
@answer
def start_login(body: LoginRequest, user=Depends(require_permission("system.settings.manage"))):
    return service.start_login(body.tool)


@router.get("/logins/{login_id}")
@answer
def get_login(login_id: str, user=Depends(require_permission("system.settings.manage"))):
    return service.get_login(login_id)


@router.post("/logins/{login_id}/code")
@answer
def send_login_code(login_id: str, body: LoginCodeRequest,
                    user=Depends(require_permission("system.settings.manage"))):
    return service.send_login_code(login_id, body.code)


@router.delete("/logins/{login_id}")
@answer
def cancel_login(login_id: str, user=Depends(require_permission("system.settings.manage"))):
    return service.cancel_login(login_id)
