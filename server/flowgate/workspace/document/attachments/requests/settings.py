"""Limits of AI attachment upload requests: system defaults, per-project overrides, hard caps.

final design. Resolution of one key::

    effective = clamp(project override ?? system value ?? DEFAULT, MIN, HARD_MAX)

* The system value is one JSON object in ``system_settings`` (key ``attachment_request_policy``).
  Only the keys an administrator saved are in it.
* A project override (``project_attachment_request_settings``) stores only the keys that project
  sets; a key it does not set inherits the system value. Clearing a key returns it to inheritance.
* ``HARD_MAX`` is the server's safety ceiling and is never exceeded, whatever is stored. A stored
  value that is not usable (corrupt JSON, wrong type, out of range) falls back to the next level
  instead of failing a request.

These limits apply to AI requests only. The per-document ceiling here can never go above the
fixed constant in ``constants.py``, and ``max_file_bytes`` can never go above the person's upload
ceiling (system setting ``attach_upload_max_mb``, ``upload_limit.py``), because an approval
registers the file through the same attachment registry. That ceiling is read per call, so both
the HARD_MAX and the DEFAULT of ``max_file_bytes`` follow the setting without a restart; a stored
``max_file_bytes`` above the current ceiling is applied as the ceiling (it does not fall back).
"""
from __future__ import annotations

import json
from typing import Any, Optional

from flowgate.workspace.document.attachments.constants import ATTACH_MAX_COUNT_PER_DOC, ATTACH_MAX_FILENAME_BYTES
from flowgate.workspace.document.attachments import upload_limit

SYSTEM_KEY = "attachment_request_policy"

MIB = 1024 * 1024

FILE_BYTES_KEY = "max_file_bytes"

# key -> (default, minimum, hard maximum). max_file_bytes is resolved per call (int_limits()):
# its default and hard maximum are the upload ceiling (system setting attach_upload_max_mb).
_INT_LIMITS: dict[str, tuple[int | None, int, int | None]] = {
    FILE_BYTES_KEY: (None, 1, None),
    "max_attachments_per_doc": (ATTACH_MAX_COUNT_PER_DOC, 1, ATTACH_MAX_COUNT_PER_DOC),
    "max_pending_per_target": (10, 1, 50),
    "max_requests_per_run": (20, 1, 100),
    "max_pending_bytes_per_project": (100 * MIB, 1 * MIB, 1024 * MIB),
    "max_filename_bytes": (ATTACH_MAX_FILENAME_BYTES, 16, ATTACH_MAX_FILENAME_BYTES),
    "request_retention_days": (7, 1, 30),
    "backup_retention_days": (7, 1, 30),
    "max_test_evidence_per_card": (200, 1, 1000),
}
LIST_KEY = "blocked_extensions"
LIST_MAX_ENTRIES = 100
LIST_ENTRY_MAX_CHARS = 32

KEYS = tuple(_INT_LIMITS) + (LIST_KEY,)


def _int_limit(key: str) -> tuple[int, int, int]:
    """(default, minimum, hard maximum) of one integer key, as of now. Only max_file_bytes
    reads the upload ceiling setting."""
    if key == FILE_BYTES_KEY:
        ceiling = upload_limit.get_max_bytes()
        return ceiling, _INT_LIMITS[key][1], ceiling
    return _INT_LIMITS[key]  # type: ignore[return-value]


def int_limits() -> dict[str, tuple[int, int, int]]:
    """Every integer key -> (default, minimum, hard maximum), as of now."""
    return {key: _int_limit(key) for key in _INT_LIMITS}


class SettingsError(ValueError):
    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field
        self.message = message


def defaults() -> dict:
    out: dict[str, Any] = {key: spec[0] for key, spec in int_limits().items()}
    out[LIST_KEY] = []
    return out


def bounds() -> dict:
    """What a settings screen shows next to each input."""
    out: dict[str, Any] = {key: {"default": d, "min": lo, "max": hi} for key, (d, lo, hi) in int_limits().items()}
    out[LIST_KEY] = {"default": [], "max_entries": LIST_MAX_ENTRIES}
    return out


def _normalize_extension(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    ext = value.strip().lstrip(".").lower()
    if not ext or len(ext) > LIST_ENTRY_MAX_CHARS or any(ch in ext for ch in "/\\ \t\r\n"):
        return None
    return ext


def _usable_int(key: str, value: Any, *, stored: bool = False) -> Optional[int]:
    """``stored``: a value read back from storage. A stored max_file_bytes above the current
    upload ceiling (the setting was lowered after it was saved) is applied as the ceiling."""
    _default, lo, hi = _int_limit(key)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if stored and key == FILE_BYTES_KEY and value > hi:
        return hi
    if value < lo or value > hi:
        return None
    return int(value)


def _usable_list(value: Any) -> Optional[list[str]]:
    if not isinstance(value, list) or len(value) > LIST_MAX_ENTRIES:
        return None
    out: list[str] = []
    for item in value:
        ext = _normalize_extension(item)
        if ext is None:
            return None
        if ext not in out:
            out.append(ext)
    return out


def _usable(key: str, value: Any, *, stored: bool = False):
    return _usable_list(value) if key == LIST_KEY else _usable_int(key, value, stored=stored)


def validate(values: Any, *, allow_null: bool) -> dict:
    """Strictly validate a PUT body. ``allow_null`` (project override) lets ``null`` mean
    "inherit"; nulls are dropped from the returned dict. Unknown keys are refused."""
    if not isinstance(values, dict):
        raise SettingsError("values", "settings must be an object")
    unknown = sorted(set(values) - set(KEYS))
    if unknown:
        raise SettingsError(unknown[0], f"unknown setting: {unknown[0]}")
    out: dict[str, Any] = {}
    for key, value in values.items():
        if value is None:
            if allow_null:
                continue
            raise SettingsError(key, f"{key} is required")
        usable = _usable(key, value)
        if usable is None:
            if key == LIST_KEY:
                raise SettingsError(key, f"{key} must be a list of at most {LIST_MAX_ENTRIES} extensions")
            _d, lo, hi = _int_limit(key)
            raise SettingsError(key, f"{key} must be an integer between {lo} and {hi}")
        out[key] = usable
    return out


def _parse(raw: Optional[str]) -> dict:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _clean(stored: dict) -> dict:
    """The usable keys of a stored object; anything corrupt is dropped (inherits)."""
    out: dict[str, Any] = {}
    for key in KEYS:
        if key in stored:
            usable = _usable(key, stored[key], stored=True)
            if usable is not None:
                out[key] = usable
    return out


def system_values() -> dict:
    """The keys an administrator saved at system level (cleaned)."""
    from flowgate.account.settings.repository import system_settings as _db

    try:
        return _clean(_parse(_db.get_value(SYSTEM_KEY, None)))
    except Exception:
        return {}


def project_values(project_id: Optional[str]) -> dict:
    if not project_id:
        return {}
    from flowgate.workspace.document.attachments.repository import attachment_upload_requests as db

    try:
        row = db.get_project_settings(project_id)
    except Exception:
        return {}
    return _clean((row or {}).get("values") or {})


def effective(project_id: Optional[str] = None) -> dict:
    """Every key, resolved: project ?? system ?? default, inside [min, hard max]."""
    out = defaults()
    out.update(system_values())
    out.update(project_values(project_id))
    return out


def effective_with_sources(project_id: Optional[str] = None) -> dict:
    system = system_values()
    project = project_values(project_id)
    values = effective(project_id)
    sources = {
        key: ("project" if key in project else "system" if key in system else "default")
        for key in KEYS
    }
    return {"values": values, "sources": sources}


def save_system(values: Any, updated_by: Optional[str]) -> dict:
    from flowgate.account.settings.repository import system_settings as _db

    cleaned = validate(values, allow_null=True)
    _db.set_value(SYSTEM_KEY, json.dumps(cleaned, ensure_ascii=False, sort_keys=True), "string",
                  updated_by=updated_by)
    return cleaned


def save_project(project_id: str, values: Any, updated_by: Optional[str]) -> dict:
    from flowgate.workspace.document.attachments.repository import attachment_upload_requests as db

    cleaned = validate(values, allow_null=True)
    db.set_project_settings(project_id, cleaned, updated_by)
    return cleaned


def system_view() -> dict:
    stored = system_values()
    return {"values": {**defaults(), **stored}, "stored": stored, "defaults": defaults(), "bounds": bounds()}


def project_view(project_id: str) -> dict:
    stored = project_values(project_id)
    inherited = {**defaults(), **system_values()}
    data = effective_with_sources(project_id)
    return {
        "project_id": project_id,
        "overrides": stored,
        "inherited": inherited,
        "effective": data["values"],
        "sources": data["sources"],
        "bounds": bounds(),
    }
