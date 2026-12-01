"""FlowGate environment settings API (system scope, administrators only).

GET    /api/v1/env-vars
GET    /api/v1/env-vars/{var_id}/value
POST   /api/v1/env-vars
PUT    /api/v1/env-vars/{var_id}
DELETE /api/v1/env-vars/{var_id}

GET    /api/v1/system-paths
POST   /api/v1/system-paths
PUT    /api/v1/system-paths/order
DELETE /api/v1/system-paths/{path_id}

GET    /api/v1/commands
POST   /api/v1/commands
PUT    /api/v1/commands/{command_id}
DELETE /api/v1/commands/{command_id}
POST   /api/v1/commands/{command_id}/resolve
POST   /api/v1/commands/{command_id}/execute

Every route (reads included) is for `user.is_admin` only; anyone else gets 403.
There are no per-user variables: new rows are always kind='system', a request's
`kind` / `include_system` is accepted and ignored, and a name already used by a row
of any kind is a 409. Secret variable values are never in the list; an admin reads one
through GET /env-vars/{var_id}/value.

The (kind, name) UNIQUE constraints do not cover a name shared across kinds, so every
name check runs with its insert or rename under the table's settings lock
(repository/env_vars.settings_locked); PATH append, delete and reorder are serialized the same way.
"""
from __future__ import annotations

import locale
import os
import platform
import re
import subprocess
from datetime import datetime, timezone
from typing import Dict, Optional

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, field_validator

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.infra.db.connection import is_unique_violation
from flowgate.workspace.project.repository import env_vars as _ev_db
from flowgate.workspace.project.repository import system_paths as _sp_db
from flowgate.flow.workflow.repository import commands as _cmd_db
from flowgate.workspace.project.settings.command_template import resolve_template
from flowgate.workspace.project.settings.env_names import BUILTIN_NAMES, is_reserved_env_name
from flowgate.infra.process import process_runner

router = APIRouter(tags=["EnvVarsCommands"])

_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_COMMAND_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
_OS_NATIVE_ENCODING = locale.getpreferredencoding(False) if platform.system() == 'Windows' else 'utf-8'


def _safe_decode(data: bytes) -> str:
    """Decode bytes trying UTF-8 → OS native encoding → UTF-8 replace in order."""
    if not data:
        return ''
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        pass
    try:
        return data.decode(_OS_NATIVE_ENCODING)
    except UnicodeDecodeError:
        pass
    return data.decode('utf-8', errors='replace')


def _require_admin(user=Depends(get_current_user)):
    """These settings have no project and act on every run's environment, so they are
    administrator-only for reads and writes alike."""
    if not (user or {}).get("is_admin"):
        raise HTTPException(status_code=403, detail="Forbidden")
    return user


def _validate_env_name(v: str) -> str:
    v = v.strip()
    if not v:
        raise ValueError("name must not be empty.")
    if not _NAME_RE.match(v):
        raise ValueError("name may only contain letters, digits, and underscores (first character must be a letter or underscore).")
    return v


def _validate_command_name(v: str) -> str:
    v = v.strip()
    if not v:
        raise ValueError("name must not be empty.")
    if not _COMMAND_NAME_RE.match(v):
        raise ValueError("name may only contain letters, digits, underscores, and hyphens (first character must be a letter or underscore).")
    return v


def _reject_reserved_name(name: str) -> None:
    if is_reserved_env_name(name):
        raise HTTPException(
            status_code=422,
            detail={"code": "env_var_name_reserved", "name": name},
        )


# ── Environment variables ─────────────────────────────────────────────────────

class EnvVarCreate(BaseModel):
    # Accepted for old clients and ignored: every new row is kind='system'.
    kind: Optional[str] = None
    name: str
    value: str | None = None
    is_secret: bool = False

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        return _validate_env_name(v)


class EnvVarUpdate(BaseModel):
    name: str | None = None
    value: str | None = None
    is_secret: bool | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str | None) -> str | None:
        if v is None:
            return v
        return _validate_env_name(v)


def _env_var_out(row: dict) -> dict:
    is_secret = bool(row.get("is_secret"))
    return {
        "var_id": row["var_id"],
        "name": row["name"],
        "value": None if is_secret else row.get("value"),
        "is_secret": is_secret,
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def _get_env_var_or_404(var_id: str) -> dict:
    existing = _ev_db.get_by_id(var_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Environment variable not found.")
    return existing


@router.get("/env-vars")
def list_env_vars(user=Depends(_require_admin)):
    rows = _ev_db.list_env_vars()
    return {"env_vars": [_env_var_out(r) for r in rows], "builtin": list(BUILTIN_NAMES)}


@router.get("/env-vars/{var_id}/value")
def get_env_var_value(var_id: str, user=Depends(_require_admin)):
    existing = _get_env_var_or_404(var_id)
    return {"value": existing.get("value")}


@router.post("/env-vars", status_code=201)
def create_env_var(body: EnvVarCreate, user=Depends(_require_admin)):
    _reject_reserved_name(body.name)
    try:
        row = _ev_db.create_unique({
            "kind": "system",
            "name": body.name,
            "value": body.value,
            "is_secret": body.is_secret,
        })
    except _ev_db.NameTakenError:
        raise HTTPException(status_code=409, detail=f"Variable name already exists: {body.name}")
    except Exception as exc:
        if is_unique_violation(exc):
            raise HTTPException(status_code=409, detail=f"Variable name already exists: {body.name}")
        raise HTTPException(status_code=400, detail=str(exc))
    return _env_var_out(row)


@router.put("/env-vars/{var_id}")
def update_env_var(var_id: str, body: EnvVarUpdate, user=Depends(_require_admin)):
    _get_env_var_or_404(var_id)
    # A field left out (or sent as null) keeps its stored value.
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if "name" in updates:
        _reject_reserved_name(updates["name"])
    try:
        row = _ev_db.update_unique(var_id, updates)
    except _ev_db.NameTakenError:
        raise HTTPException(status_code=409, detail="Variable name already exists.")
    except Exception as exc:
        if is_unique_violation(exc):
            raise HTTPException(status_code=409, detail="Variable name already exists.")
        raise HTTPException(status_code=400, detail=str(exc))
    if row is None:
        raise HTTPException(status_code=404, detail="Environment variable not found.")
    return _env_var_out(row)


@router.delete("/env-vars/{var_id}", status_code=200)
def delete_env_var(var_id: str, user=Depends(_require_admin)):
    _get_env_var_or_404(var_id)
    _ev_db.delete(var_id)
    return {"detail": "deleted"}


# ── System PATH ───────────────────────────────────────────────────────────────

class SystemPathCreate(BaseModel):
    dir: str


class SystemPathOrder(BaseModel):
    path_ids: list[str]


def _system_path_out(row: dict) -> dict:
    return {
        "path_id": row["path_id"],
        "dir": row["dir"],
        "position": row["position"],
        "exists": os.path.isdir(row["dir"]),
    }


def _server_path() -> list[str]:
    return [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]


@router.get("/system-paths")
def list_system_paths(user=Depends(_require_admin)):
    return {
        "paths": [_system_path_out(r) for r in _sp_db.list_paths()],
        "server_path": _server_path(),
    }


@router.post("/system-paths", status_code=201)
def create_system_path(body: SystemPathCreate, user=Depends(_require_admin)):
    dir_ = (body.dir or "").strip()
    if not dir_ or os.pathsep in dir_ or not os.path.isabs(dir_):
        raise HTTPException(status_code=422, detail={"code": "system_path_invalid"})
    try:
        row = _sp_db.add(dir_)
    except _sp_db.DirTakenError:
        raise HTTPException(status_code=409, detail=f"Directory already registered: {dir_}")
    except Exception as exc:
        if is_unique_violation(exc):
            raise HTTPException(status_code=409, detail=f"Directory already registered: {dir_}")
        raise HTTPException(status_code=400, detail=str(exc))
    return _system_path_out(row)


@router.put("/system-paths/order")
def reorder_system_paths(body: SystemPathOrder, user=Depends(_require_admin)):
    # The full-id check runs inside reorder(), in the same locked transaction as the update.
    try:
        rows = _sp_db.reorder(body.path_ids)
    except _sp_db.OrderMismatchError:
        raise HTTPException(status_code=422, detail={"code": "system_path_order_invalid"})
    return {"paths": [_system_path_out(r) for r in rows]}


@router.delete("/system-paths/{path_id}", status_code=200)
def delete_system_path(path_id: str, user=Depends(_require_admin)):
    if not _sp_db.delete(path_id):
        raise HTTPException(status_code=404, detail="System path not found.")
    return {"detail": "deleted"}


# ── Commands ──────────────────────────────────────────────────────────────────

class CommandCreate(BaseModel):
    # Accepted for old clients and ignored: every new row is kind='system'.
    kind: Optional[str] = None
    name: str
    template: str

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        return _validate_command_name(v)

    @field_validator("template")
    @classmethod
    def validate_template(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("template must not be empty.")
        return v


class CommandUpdate(BaseModel):
    name: str | None = None
    template: str | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str | None) -> str | None:
        if v is None:
            return v
        return _validate_command_name(v)

    @field_validator("template")
    @classmethod
    def validate_template(cls, v: str | None) -> str | None:
        if v is not None and not v.strip():
            raise ValueError("template must not be empty.")
        return v


def _command_out(row: dict) -> dict:
    return {
        "command_id": row["command_id"],
        "name": row["name"],
        "template": row["template"],
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def _command_name_taken(name: str, exclude_command_id: Optional[str] = None) -> bool:
    return any(
        r["name"] == name and r["command_id"] != exclude_command_id
        for r in _cmd_db.list_commands(include_system=True)
    )


class _CommandNameTaken(Exception):
    pass


def _get_command_or_404(command_id: str) -> dict:
    existing = _cmd_db.get_by_id(command_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Command not found.")
    return existing


@router.get("/commands")
def list_commands(user=Depends(_require_admin)):
    rows = sorted(_cmd_db.list_commands(include_system=True), key=lambda r: (r["name"], r["kind"]))
    return {"commands": [_command_out(r) for r in rows]}


@router.post("/commands", status_code=201)
def create_command(body: CommandCreate, user=Depends(_require_admin)):
    try:
        # Cross-kind name check and insert as one unit under the commands settings lock.
        with _ev_db.settings_locked(_cmd_db.get_store(), _ev_db.LOCK_COMMANDS):
            if _command_name_taken(body.name):
                raise _CommandNameTaken()
            row = _cmd_db.create({"kind": "system", "name": body.name, "template": body.template})
    except _CommandNameTaken:
        raise HTTPException(status_code=409, detail=f"Command name already exists: {body.name}")
    except Exception as exc:
        if is_unique_violation(exc):
            raise HTTPException(status_code=409, detail=f"Command name already exists: {body.name}")
        raise HTTPException(status_code=400, detail=str(exc))
    return _command_out(row)


@router.put("/commands/{command_id}")
def update_command(command_id: str, body: CommandUpdate, user=Depends(_require_admin)):
    _get_command_or_404(command_id)
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    try:
        # Cross-kind name check and rename as one unit under the commands settings lock.
        with _ev_db.settings_locked(_cmd_db.get_store(), _ev_db.LOCK_COMMANDS):
            if _cmd_db.get_by_id(command_id) is None:
                row = None
            elif "name" in updates and _command_name_taken(updates["name"], exclude_command_id=command_id):
                raise _CommandNameTaken()
            else:
                row = _cmd_db.update(command_id, updates)
    except _CommandNameTaken:
        raise HTTPException(status_code=409, detail="Command name already exists.")
    except Exception as exc:
        if is_unique_violation(exc):
            raise HTTPException(status_code=409, detail="Command name already exists.")
        raise HTTPException(status_code=400, detail=str(exc))
    if row is None:
        raise HTTPException(status_code=404, detail="Command not found.")
    return _command_out(row)


@router.delete("/commands/{command_id}", status_code=200)
def delete_command(command_id: str, user=Depends(_require_admin)):
    _get_command_or_404(command_id)
    _cmd_db.delete(command_id)
    return {"detail": "deleted"}


@router.post("/commands/{command_id}/resolve")
def resolve_command(command_id: str, user=Depends(_require_admin)):
    cmd = _cmd_db.get_by_id(command_id)
    if cmd is None:
        raise HTTPException(status_code=404, detail="Command not found.")
    from flowgate.workspace.project.settings.command_template import resolve_detail
    detail = resolve_detail(cmd["template"])
    # a substituted registered variable may be secret: the response never carries its value
    # (no_mask when no registered variable was substituted)
    resolved = detail["mask"](detail["resolved"])
    return {"resolved": resolved, "unresolved": detail["unresolved"]}


@router.post("/commands/{command_id}/execute")
def execute_command(
    command_id: str,
    body: Optional[Dict] = Body(default=None),
    user=Depends(_require_admin),
):
    cmd = _cmd_db.get_by_id(command_id)
    if cmd is None:
        raise HTTPException(status_code=404, detail="Command not found.")
    from flowgate.workspace.project.settings.command_template import resolve_detail
    result = resolve_detail(cmd["template"])
    if result["unresolved"]:
        # an unknown ${NAME}: nothing runs
        raise HTTPException(
            status_code=422,
            detail={"code": "unknown_variable", "names": list(result["unresolved"])},
        )
    resolved = result["resolved"]
    # masked only when a registered variable was substituted: a command with no FlowGate
    # variable (shell syntax such as ${VAR:-x} included) reads no secret and keeps its output.
    # The mask holds the secret values read with the substitution, so a value changed while
    # the command runs is still hidden.
    mask = result["mask"]
    shown = mask(resolved)
    executed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # Merge env_overrides (e.g. FLOWGATE_TOKEN, FLOWGATE_SCRATCH) into the subprocess env.
    # Always an explicit env under the CLI allowlist -- with or without overrides the
    # command never inherits the server's secrets (v02.0089 the earlier implementation).
    env_overrides: Optional[Dict[str, str]] = (body or {}).get("env_overrides")
    overrides = {str(k): str(v) for k, v in env_overrides.items()} if env_overrides else {}
    env = process_runner.child_env(overrides, policy=process_runner.CHILD_ENV_POLICY_CLI)

    try:
        result = subprocess.run(
            resolved,
            shell=True,
            capture_output=True,
            timeout=60,
            env=env,
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(
            status_code=504,
            detail={"detail": "command timed out after 60s", "resolved": shown},
        )
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail={"detail": mask(str(exc)), "resolved": shown},
        )
    return {
        "command_id": command_id,
        "resolved": shown,
        "stdout": mask(_safe_decode(result.stdout)),
        "stderr": mask(_safe_decode(result.stderr)),
        "return_code": result.returncode,
        "executed_at": executed_at,
    }

