"""Attachment upload ceiling — a system setting (System > General screen).

One file a person uploads may be at most ``attach_upload_max_mb`` MB (whole MB, 1..100,
default 20). The value is saved through PATCH /system/settings and read on every call, so a
change on the screen applies at once without a restart. It applies to:

* document attachments (``attachments/service.py``),
* Flow attachments (``attachments/flow.py``),
* work plan pre-instruction attachments (``flow/workplan/plan/attachment.py``),
* the ceiling and default of the AI upload request ``max_file_bytes`` (``requests/settings.py``),
* the AI/worker attachment READ ceiling — an AI reads up to the upload ceiling (the former
  ``attach_read_max_mb`` setting is gone; a leftover row of it is ignored).

Saving never refuses a value: above 100 is stored as 100, and anything that is not an integer
(or is 0 or below) is stored as 1. A missing row, a bad stored value or a store failure all mean
the 20 MB default.
"""
from __future__ import annotations

import re

from flowgate.account.settings.repository import system_settings as _system_settings

SETTING_KEY = "attach_upload_max_mb"
DEFAULT_MB = 20
MIN_MB = 1
MAX_MB = 100
BYTES_PER_MB = 1048576
DESCRIPTION = "Largest attachment file a person may upload (MB)"

# The former AI read ceiling setting. Not a setting any more; its stored row is ignored.
RETIRED_READ_KEY = "attach_read_max_mb"


# A decimal integer string: ASCII digits with an optional sign. int() alone also accepts
# "1_0" and non-ASCII digits, and refuses very long digit strings, so the form is checked first.
_DECIMAL_TEXT = re.compile(r"[+-]?[0-9]+")


def _to_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if _DECIMAL_TEXT.fullmatch(text) is None:
            return None
        sign = -1 if text[0] == "-" else 1
        digits = text.lstrip("+-").lstrip("0") or "0"
        if len(digits) > len(str(MAX_MB)):
            # More digits than the largest valid value: only its sign matters, so the digits
            # are never handed to int() (which refuses very long strings).
            return sign * (MAX_MB + 1)
        return sign * int(digits)
    return None


def _parse_stored(value: object) -> int | None:
    candidate = _to_int(value)
    return candidate if candidate is not None and MIN_MB <= candidate <= MAX_MB else None


def valid_stored_value(value: object) -> bool:
    """Is `value` a usable stored attach_upload_max_mb (whole MB within 1..100)?"""
    return _parse_stored(value) is not None


def normalize_setting_value(value: object) -> str:
    """The value a save stores: above 100 -> "100"; not an integer, or 0 and below -> "1";
    otherwise the canonical integer text ("08" -> "8")."""
    candidate = _to_int(value)
    if candidate is None or candidate < MIN_MB:
        return str(MIN_MB)
    if candidate > MAX_MB:
        return str(MAX_MB)
    return str(candidate)


def get_max_mb() -> int:
    """The effective ceiling in MB. Never raises: a missing row, a bad stored value or a
    store failure all mean the 20 MB default."""
    try:
        value = _parse_stored(_system_settings.get_value(SETTING_KEY))
    except Exception:  # noqa: BLE001 — an upload must never fail because of this lookup
        return DEFAULT_MB
    return DEFAULT_MB if value is None else value


def get_max_bytes() -> int:
    return get_max_mb() * BYTES_PER_MB
