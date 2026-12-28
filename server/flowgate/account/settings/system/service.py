"""System settings service — K/V read/write + allowlist validation."""
from __future__ import annotations

import os
import subprocess
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flowgate.account.settings.repository import system_settings as _db
from flowgate.infra.db import connection as _connection
from flowgate.account.settings.system import evidence_image_format as _evidence_image
from flowgate.account.settings.system import scratch_retention as _scratch_retention
from flowgate.ai.providers import execution_policy as _ai_execution_policy_service
from flowgate.workspace.document.attachments import upload_limit as _attach_upload_limit
from flowgate.infra.storage.paths import DEFAULT_FLOW_WORK_DIR, FLOW_WORK_DIR_KEY, get_storage_root
from flowgate.account.settings.ai import title_provider as _title_provider

_JST = timezone(timedelta(hours=9))
# server/VERSION, found from this file so the working directory does not matter.
VERSION_FILE = Path(__file__).resolve().parents[4] / "VERSION"

ALLOWLIST: set[str] = {
    "storage_root",
    "log_retention_days",
    "log_level",
    "jwt_expiry_minutes",
    "refresh_token_expiry_days",
    "mail_smtp_host",
    "mail_smtp_port",
    "mail_from",
    "file_log",
    "audit",
    "rate_limit_login",
    "rate_limit_upload",
    "cors_origin",
    "totp",
    "token_blacklist",
    "source_mode",
    "ai_repeat_count_max",
    _title_provider.KEY,
    _attach_upload_limit.SETTING_KEY,
    _evidence_image.SETTING_KEY,
    _scratch_retention.VALUE_KEY,
    _scratch_retention.UNIT_KEY,
    FLOW_WORK_DIR_KEY,
}

_VALUE_TYPES: dict[str, str] = {
    "storage_root": "string",
    "log_retention_days": "integer",
    "log_level": "string",
    "jwt_expiry_minutes": "integer",
    "refresh_token_expiry_days": "integer",
    "mail_smtp_host": "string",
    "mail_smtp_port": "integer",
    "mail_from": "string",
    "file_log": "boolean",
    "audit": "boolean",
    "rate_limit_login": "integer",
    "rate_limit_upload": "integer",
    "cors_origin": "string",
    "totp": "boolean",
    "token_blacklist": "boolean",
    "source_mode": "string",
    "ai_repeat_count_max": "integer",
    _title_provider.KEY: "string",
    _attach_upload_limit.SETTING_KEY: "integer",
    _evidence_image.SETTING_KEY: "string",
    _scratch_retention.VALUE_KEY: "integer",
    _scratch_retention.UNIT_KEY: "string",
    FLOW_WORK_DIR_KEY: "string",
}


def get_effective_storage_root() -> str:
    return str(get_storage_root())


def _apply_effective_defaults(row: dict | None) -> dict | None:
    if row is None:
        return None
    if row.get("setting_key") == "storage_root" and not (row.get("setting_value") or "").strip():
        return {**row, "setting_value": get_effective_storage_root()}
    if row.get("setting_key") == FLOW_WORK_DIR_KEY and not (row.get("setting_value") or "").strip():
        return {**row, "setting_value": DEFAULT_FLOW_WORK_DIR}
    if row.get("setting_key") == "ai_repeat_count_max" and not _ai_execution_policy_service.valid_setting_value(
        row.get("setting_value")
    ):
        return {**row, "setting_value": str(_ai_execution_policy_service.get_repeat_count_max())}
    if row.get("setting_key") == _attach_upload_limit.SETTING_KEY and not _attach_upload_limit.valid_stored_value(
        row.get("setting_value")
    ):
        return {**row, "setting_value": str(_attach_upload_limit.get_max_mb())}
    if row.get("setting_key") == _title_provider.KEY:
        return {**row, "setting_value": _title_provider.unless_deleted(
            row.get("setting_value"), _title_provider.default_provider())}
    if row.get("setting_key") == _evidence_image.SETTING_KEY and not _evidence_image.valid_format(
        row.get("setting_value")
    ):
        return {**row, "setting_value": _evidence_image.DEFAULT_FORMAT}
    return row


def _attach_upload_default_row() -> dict:
    return {
        "setting_key": _attach_upload_limit.SETTING_KEY,
        "setting_value": str(_attach_upload_limit.get_max_mb()),
        "value_type": "integer",
        "description": _attach_upload_limit.DESCRIPTION,
        "updated_at": "",
        "updated_by": None,
    }


def _test_image_default_row() -> dict:
    return {
        "setting_key": _evidence_image.SETTING_KEY,
        "setting_value": _evidence_image.DEFAULT_FORMAT,
        "value_type": "string",
        "description": _evidence_image.DESCRIPTION,
        "updated_at": "",
        "updated_by": None,
    }


def _flow_work_dir_default_row() -> dict:
    # Per Flow, so the default is shown as its variable form; paths.flow_work_dir() replaces the variables.
    return {
        "setting_key": FLOW_WORK_DIR_KEY,
        "setting_value": DEFAULT_FLOW_WORK_DIR,
        "value_type": "string",
        "description": "Flow work folder (variables: FLOWGATE_STORAGE_ROOT, FLOWGATE_FLOWS_BASE, FLOWGATE_GROUP, FLOWGATE_FLOW_NUMBER)",
        "updated_at": "",
        "updated_by": None,
    }



def get_all() -> list[dict]:
    rows = [
        row
        for row in (_apply_effective_defaults(row) for row in _db.list_settings())
        # command_peak_<line>: the 7-day memory record of a command line (command_limits), not a setting
        if row is not None and not str(row.get("setting_key") or "").startswith("command_peak_")
        # operator_base_seen_<user>: the origin a person last used, for request-less card starts, not a setting
        and not str(row.get("setting_key") or "").startswith("operator_base_seen_")
        # attach_read_max_mb: the retired AI read ceiling; a leftover stored row is ignored
        and row.get("setting_key") != _attach_upload_limit.RETIRED_READ_KEY
    ]
    if not any(row.get("setting_key") == "storage_root" for row in rows):
        rows.append({
            "setting_key": "storage_root",
            "setting_value": get_effective_storage_root(),
            "value_type": "string",
            "description": "Default storage root path",
            "updated_at": "",
            "updated_by": None,
        })
    if not any(row.get("setting_key") == "ai_repeat_count_max" for row in rows):
        rows.append({
            "setting_key": "ai_repeat_count_max",
            "setting_value": str(_ai_execution_policy_service.get_repeat_count_max()),
            "value_type": "integer",
            "description": "Maximum finite repeat count selectable in AI work/review",
            "updated_at": "",
            "updated_by": None,
        })
    if not any(row.get("setting_key") == _attach_upload_limit.SETTING_KEY for row in rows):
        rows.append(_attach_upload_default_row())
    if not any(row.get("setting_key") == _evidence_image.SETTING_KEY for row in rows):
        rows.append(_test_image_default_row())
    for key, value, value_type, description in (
        (_scratch_retention.VALUE_KEY, _scratch_retention.DEFAULT_VALUE, "integer", "Scratch retention amount"),
        (_scratch_retention.UNIT_KEY, _scratch_retention.DEFAULT_UNIT, "string", "Scratch retention unit"),
    ):
        if not any(row.get("setting_key") == key for row in rows):
            rows.append({
                "setting_key": key, "setting_value": value, "value_type": value_type,
                "description": description, "updated_at": "", "updated_by": None,
            })
    if not any(row.get("setting_key") == _title_provider.KEY for row in rows):
        rows.append(_title_provider.row())
    if not any(row.get("setting_key") == FLOW_WORK_DIR_KEY for row in rows):
        rows.append(_flow_work_dir_default_row())
    return rows



def get_one(key: str) -> dict | None:
    if key == _attach_upload_limit.RETIRED_READ_KEY:
        return None  # retired setting; a leftover stored row is ignored
    row = _apply_effective_defaults(_db.get(key))
    if row is None and key == _title_provider.KEY:
        return _title_provider.row()
    if row is None and key == "storage_root":
        return {
            "setting_key": "storage_root",
            "setting_value": get_effective_storage_root(),
            "value_type": "string",
            "description": "Default storage root path",
            "updated_at": "",
            "updated_by": None,
        }
    if row is None and key == "ai_repeat_count_max":
        return {
            "setting_key": "ai_repeat_count_max",
            "setting_value": str(_ai_execution_policy_service.get_repeat_count_max()),
            "value_type": "integer",
            "description": "Maximum finite repeat count selectable in AI work/review",
            "updated_at": "",
            "updated_by": None,
        }
    if row is None and key == _attach_upload_limit.SETTING_KEY:
        return _attach_upload_default_row()
    if row is None and key == _evidence_image.SETTING_KEY:
        return _test_image_default_row()
    if row is None and key == FLOW_WORK_DIR_KEY:
        return _flow_work_dir_default_row()
    if row is None and key in {_scratch_retention.VALUE_KEY, _scratch_retention.UNIT_KEY}:
        is_value = key == _scratch_retention.VALUE_KEY
        return {
            "setting_key": key,
            "setting_value": _scratch_retention.DEFAULT_VALUE if is_value else _scratch_retention.DEFAULT_UNIT,
            "value_type": "integer" if is_value else "string",
            "description": "Scratch retention amount" if is_value else "Scratch retention unit",
            "updated_at": "", "updated_by": None,
        }
    return row



def set_values(updates: dict[str, str | None], updated_by: str | None = None) -> list[dict]:
    """Update multiple K/V pairs. Raises ValueError if any key is not in the allowlist."""
    invalid = set(updates.keys()) - ALLOWLIST
    if invalid:
        raise ValueError(f"Disallowed setting key(s): {', '.join(sorted(invalid))}")
    if _title_provider.KEY in updates:
        _title_provider.validate(updates[_title_provider.KEY])
    mode = updates.get("source_mode")
    if mode is not None and mode not in {"local", "remote"}:
        raise ValueError("mode must be one of: local, remote")
    if "ai_repeat_count_max" in updates and not _ai_execution_policy_service.valid_setting_value(
        updates["ai_repeat_count_max"]
    ):
        raise ValueError("ai_repeat_count_max must be an integer between 1 and 30")
    if _evidence_image.SETTING_KEY in updates and not _evidence_image.valid_format(
        updates[_evidence_image.SETTING_KEY]
    ):
        raise ValueError(f"{_evidence_image.SETTING_KEY} must be one of: {', '.join(_evidence_image.FORMATS)}")
    if _attach_upload_limit.SETTING_KEY in updates:
        # Never refused: above 100 -> 100, not an integer / 0 and below -> 1, and stored
        # canonical ("08" -> "8") so the screen's save check compares like with like.
        updates = {
            **updates,
            _attach_upload_limit.SETTING_KEY: _attach_upload_limit.normalize_setting_value(
                updates[_attach_upload_limit.SETTING_KEY]
            ),
        }

    if _scratch_retention.VALUE_KEY in updates or _scratch_retention.UNIT_KEY in updates:
        value = updates.get(_scratch_retention.VALUE_KEY)
        unit = updates.get(_scratch_retention.UNIT_KEY)
        if _scratch_retention.VALUE_KEY not in updates:
            value = _db.get_value(_scratch_retention.VALUE_KEY, _scratch_retention.DEFAULT_VALUE)
        if _scratch_retention.UNIT_KEY not in updates:
            unit = _db.get_value(_scratch_retention.UNIT_KEY, _scratch_retention.DEFAULT_UNIT)
        _scratch_retention.parse(value, unit)

    # The value/unit pair commits together; unrelated single-key settings keep
    # their established write path.
    transaction = None
    if _scratch_retention.VALUE_KEY in updates or _scratch_retention.UNIT_KEY in updates:
        transaction = getattr(_connection.get_store(), "transaction", None)
    results = []
    with transaction() if transaction is not None else nullcontext():
        for key, val in updates.items():
            vtype = _VALUE_TYPES.get(key, "string")
            results.append(
                _db.set_value(key, str(val) if val is not None else "", vtype, updated_by=updated_by)
            )
    return results



def read_version_file(path: Path = VERSION_FILE) -> str:
    """The version written in ``path``; ``dev`` when the file is missing, blank or unreadable."""
    try:
        return path.read_text(encoding="utf-8").strip() or "dev"
    except (OSError, ValueError):
        return "dev"


def get_app_version() -> str:
    """A blank environment value counts as unset."""
    return os.environ.get("APP_VERSION", "").strip() or read_version_file()


def _runtime_build() -> tuple[str, str]:
    """(version, build id). A blank environment value counts as unset."""
    app_version = get_app_version()
    build_id = os.environ.get("APP_BUILD_ID", "").strip()
    if build_id:
        return app_version, build_id
    build_id = "(unknown)"
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=3,
        )
        if result.returncode == 0:
            build_id = result.stdout.strip()
    except Exception:
        pass
    return app_version, build_id


def record_deployment_started() -> dict:
    """Persist this process deployment identity once from the startup hook."""
    from flowgate.flow.workflow.pipeline import event_logger

    app_version, build_id = _runtime_build()
    started_at = datetime.now(_JST).isoformat(timespec="seconds")
    return event_logger.log_event(
        event_type=event_logger.EVT_DEPLOYMENT_STARTED,
        project_id="__SYSTEM__", actor_user_id="u-system",
        metadata={"app_version": app_version, "build_id": build_id, "started_at": started_at},
    )


def get_version() -> dict:
    """Version and build ID only: every signed-in user may read this."""
    app_version, build_id = _runtime_build()
    return {"app_version": app_version, "build_id": build_id}


def get_system_info() -> dict:
    """Return app version, build ID, DB status, server time, and annotation counters."""
    app_version, build_id = _runtime_build()

    try:
        from config import settings as _cfg

        db_path = _cfg.DB_PATH or "(N/A)"
    except Exception:
        db_path = "(N/A)"

    db_ok = False
    try:
        _db.list_settings()
        db_ok = True
    except Exception:
        pass

    return {
        "app_version": app_version,
        "build_id": build_id,
        "db_path": db_path,
        "db_status": "ok" if db_ok else "error",
        "server_time": datetime.now(_JST).isoformat(timespec="seconds"),
        "annotation_failures": _annotation_failure_counts(),
    }


def _annotation_failure_counts() -> dict:
    try:
        from flowgate.flow.workflow.pipeline.event_logger import count_review_annotation_failures
        return count_review_annotation_failures()
    except Exception:
        return {"read_failed": 0, "write_failed": 0, "total": 0, "since": None}
