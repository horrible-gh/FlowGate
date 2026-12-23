"""System setting ``test_image_format``: how a test evidence image is stored (System > General screen).

Saved through PATCH /system/settings and read on every upload, so a change applies to the next image without a
restart. What each format does is in ``workspace/document/attachments/evidence_image.py``.
"""
from __future__ import annotations

from flowgate.account.settings.repository import system_settings as _system_settings

SETTING_KEY = "test_image_format"
PNG256_WEBP, WEBP, PNG256, ORIGINAL = "png256_webp", "webp", "png256", "original"
FORMATS = (PNG256_WEBP, WEBP, PNG256, ORIGINAL)
DEFAULT_FORMAT = PNG256_WEBP
DESCRIPTION = "How a test evidence image is stored"


def valid_format(value: object) -> bool:
    return value in FORMATS


def get_format() -> str:
    """The format in effect. Never raises: a missing row, a bad stored value or a store failure mean the default."""
    try:
        value = _system_settings.get_value(SETTING_KEY)
    except Exception:  # noqa: BLE001 -- an upload must never fail because of this lookup
        return DEFAULT_FORMAT
    return value if valid_format(value) else DEFAULT_FORMAT
