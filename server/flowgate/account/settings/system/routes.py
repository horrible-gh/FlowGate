"""System settings API router.

GET   /api/v1/system/settings  — retrieve all K/V settings
GET   /api/v1/system/settings/storage-root — configured/effective storage root contract
PATCH /api/v1/system/settings  — update multiple K/V settings
GET   /api/v1/system/info      — retrieve version and DB status
GET   /api/v1/system/version   — version and build ID, for every signed-in user
GET   /api/v1/system/help      — address of the help site, for every signed-in user
GET   /api/v1/system/help/download — the built help site as a zip
GET   /api/v1/system/storage-root — stored vs effective storage root
GET   /api/v1/system/first-run-checklist — what is left to set up after the first login
PATCH /api/v1/system/first-run-checklist — dismiss / skip / acknowledge / permission-prompt answer
GET   /api/v1/system/command-limits — command execution limits
PATCH /api/v1/system/command-limits — save command execution limits
GET   /api/v1/system/command-limits/status — running / waiting / 7-day peak per line
POST  /api/v1/system/command-limits/queue/{line}/{request_id}/force-end — end one listed request now
"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.account.identity.rbac.decorators import require_permission
from flowgate.account.settings.system.service import (
    get_all, get_app_version, get_system_info, get_version, set_values,
)
from flowgate.account.settings.system import first_run_checklist, help_build, help_site, runtime_service, startup_service
from flowgate.infra.storage.paths import describe_storage_root, get_storage_root_info

router = APIRouter(prefix="/system", tags=["SystemSettings"])


class SettingsPatch(BaseModel):
    updates: dict[str, str | None] = Field(
        ...,
        description=(
            "Setting key-value pairs. Allowed keys: "
            "storage_root, log_retention_days, log_level, jwt_expiry_minutes, "
            "refresh_token_expiry_days, mail_smtp_host, mail_smtp_port, mail_from, "
            "ai_repeat_count_max, attach_upload_max_mb, scratch_ttl_value, scratch_ttl_unit. "
            "attach_upload_max_mb is never refused: it is stored as a whole MB within 1..100 "
            "(above 100 -> 100, not an integer or 0 and below -> 1)"
        )
    )


class StorageRootConfigured(BaseModel):
    system: str | None
    project: str | None


class StorageRootOverrides(BaseModel):
    environment: bool
    project: bool


class StorageRootInfo(BaseModel):
    project_id: str | None
    configured: StorageRootConfigured
    effective: str
    source: Literal["environment", "project", "system", "default"]
    overrides: StorageRootOverrides


@router.get("/settings")
def list_settings(user=Depends(require_permission("system.settings.manage"))):
    return {"settings": get_all()}


@router.get("/settings/storage-root", response_model=StorageRootInfo)
def storage_root_info(
    project_id: str | None = None,
    user=Depends(require_permission("system.settings.manage")),
):
    """Return configured values separately from the effective storage root."""
    return get_storage_root_info(project_id)


@router.patch("/settings")
def update_settings(body: SettingsPatch, user=Depends(require_permission("system.settings.manage"))):
    try:
        results = set_values(body.updates, updated_by=user.get("user_id"))
    except ValueError as exc:
        # Only this one setting_key gets a stable
        # code the client can key i18n off of. Other ValueError messages stay raw.
        if "ai_repeat_count_max" in body.updates and str(exc) == (
            "ai_repeat_count_max must be an integer between 1 and 30"
        ):
            raise HTTPException(
                status_code=422,
                detail={"code": "ai_repeat_count_out_of_range", "params": {"min": 1, "max": 30}},
            )
        raise HTTPException(status_code=422, detail=str(exc))
    return {"updated": results}


class FirstRunChecklistPatch(BaseModel):
    dismissed: bool | None = None
    skip: dict[str, bool] | None = Field(None, description="optional item key -> skipped")
    acknowledge: list[str] | None = None
    permission_confirm: Literal["on", "off"] | None = None


@router.get("/first-run-checklist")
def get_first_run_checklist(user=Depends(require_permission("system.settings.manage"))):
    """What is left to set up (AI connection test required), one state for the system."""
    return first_run_checklist.describe(user.get("user_id"))


@router.patch("/first-run-checklist")
def patch_first_run_checklist(
    body: FirstRunChecklistPatch, user=Depends(require_permission("system.settings.manage")),
):
    try:
        first_run_checklist.update(body.model_dump(exclude_unset=True), user.get("user_id"))
    except first_run_checklist.ChecklistError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code})
    return first_run_checklist.describe(user.get("user_id"))


class RuntimeSettingsPatch(BaseModel):
    updates: dict[str, int | bool | str | list[str] | None] = Field(
        ..., description="key -> new value; null removes the saved value (environment or default applies again). "
                         "selfcheck_unblocked takes names of the Self-check deny list: a list or 'a,b,c'")


@router.get("/runtime-settings")
def list_runtime_settings(user=Depends(require_permission("system.settings.manage"))):
    """The values of System > AI run and System > Connection and logs, as applied right now."""
    return runtime_service.describe()


@router.patch("/runtime-settings")
def update_runtime_settings(body: RuntimeSettingsPatch, user=Depends(require_permission("system.settings.manage"))):
    try:
        runtime_service.save(body.updates, updated_by=user.get("user_id"))
    except runtime_service.InvalidValue as exc:
        raise HTTPException(status_code=422, detail={
            "code": "runtime_setting_invalid", "key": exc.key, "reason": exc.code, "params": exc.params,
        })
    return runtime_service.describe()


@router.get("/command-limits")
def list_command_limits(user=Depends(require_permission("system.settings.manage"))):
    """System > Command execution: per line CPU / RAM / concurrency, the command RAM
    budget, the wait limits and the Self-check queue values, as applied right now."""
    return runtime_service.describe_command_limits()


@router.patch("/command-limits")
def update_command_limits(body: RuntimeSettingsPatch, user=Depends(require_permission("system.settings.manage"))):
    """Save command execution values (keys of ``runtime_service.COMMAND_SCREEN_KEYS``); they apply
    to the next command without a restart. null removes the saved value."""
    try:
        runtime_service.save_command_limits(body.updates, updated_by=user.get("user_id"))
    except runtime_service.InvalidValue as exc:
        raise HTTPException(status_code=422, detail={
            "code": "runtime_setting_invalid", "key": exc.key, "reason": exc.code, "params": exc.params,
        })
    return runtime_service.describe_command_limits()


@router.get("/command-limits/status")
def command_limits_status(user=Depends(require_permission("system.settings.manage"))):
    """Live state: whether RAM ceilings apply here, the budget in use, and per line the running and
    waiting commands, the 7-day memory peak and ``queue``: ``{"waiting": [...],
    "running": [...]}`` of ``{request_id, line, summary, status, enqueued_at, started_at}``."""
    from flowgate.infra.process import command_limits
    return command_limits.status()


@router.post("/command-limits/queue/{line}/{request_id}/force-end")
def force_end_command(line: str, request_id: str, user=Depends(require_permission("system.settings.manage"))):
    """[Force stop] on one row of the waiting / running list: the request ends now, whatever holds
    it (``command_queue.force_end``). Answers ``{"ended": true}``; an unknown request is 404."""
    from flowgate.infra.process import command_limits, command_queue
    if line not in command_limits.LINES:
        raise HTTPException(status_code=404, detail={"code": "command_line_not_found"})
    if command_queue.force_end(line, request_id, user.get("user_id")) is None:
        raise HTTPException(status_code=404, detail={"code": "command_request_not_found"})
    return {"ended": True}


class StartupSettingsPatch(BaseModel):
    updates: dict[str, int | bool | str | None] = Field(..., description="key -> value saved for the next start")


class StartupKeyReplace(BaseModel):
    value: str | None = Field(None, description="The new key; omit to have one generated")


def _startup_error(exc: startup_service.StartupError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={
        "code": "startup_setting_invalid", "key": exc.key, "reason": exc.code,
    })


@router.get("/startup-settings")
def list_startup_settings(user=Depends(require_permission("system.settings.manage"))):
    """System > Server start settings: what applies now and what is saved for the next start."""
    return startup_service.describe()


@router.patch("/startup-settings")
def update_startup_settings(body: StartupSettingsPatch, user=Depends(require_permission("system.settings.manage"))):
    try:
        startup_service.save(body.updates)
    except startup_service.StartupError as exc:
        raise _startup_error(exc)
    return startup_service.describe()


@router.post("/startup-settings/keys/{key}")
def replace_startup_key(key: str, body: StartupKeyReplace,
                        user=Depends(require_permission("system.settings.manage"))):
    """Save a new key for the next start. The key itself is never returned."""
    try:
        startup_service.replace_secret(key, body.value)
    except startup_service.StartupError as exc:
        raise _startup_error(exc)
    return startup_service.describe()


@router.post("/restart")
def restart_server(user=Depends(require_permission("system.settings.manage"))):
    try:
        startup_service.restart()
    except startup_service.StartupError as exc:
        raise _startup_error(exc)
    return {"restarting": True}


@router.get("/info")
def system_info(user=Depends(require_permission("system.settings.manage"))):
    return get_system_info()


@router.get("/version")
def system_version(user=Depends(get_current_user)):
    return get_version()


@router.get("/help")
def help_address(user=Depends(get_current_user)):
    return {"base_url": help_site.base_url()}


@router.get("/help/download")
def download_help(user=Depends(require_permission("system.settings.manage"))):
    if not help_site.is_built(help_site.DIST_DIR):
        raise HTTPException(status_code=404, detail=help_build.state())
    name = help_site.archive_name(get_app_version())
    return Response(help_site.archive(help_site.DIST_DIR), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/storage-root")
def storage_root_describe(user=Depends(require_permission("system.settings.manage"))):
    return describe_storage_root()
