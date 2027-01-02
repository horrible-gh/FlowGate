"""The language of a request: value cleanup, ``Accept-Language`` and the current request's value.

Lowest layer: it imports no other server package.
"""
from __future__ import annotations

import re
from contextvars import ContextVar, Token
from typing import Optional

SUPPORTED_LOCALES = ("ko", "en", "ja")
DEFAULT_LOCALE = "ko"

_SUBTAG_END = re.compile(r"[,;_-]")
_LANGUAGE_TAG = re.compile(r"[a-z]{1,8}(-[a-z0-9]{1,8})*")
_WEIGHT = re.compile(r"q=(0(\.[0-9]{0,3})?|1(\.0{0,3})?)")

_current: ContextVar[str] = ContextVar("flowgate_request_locale", default=DEFAULT_LOCALE)


def normalize(value: Optional[str]) -> str:
    """``value`` as ko / en / ja by its primary language (``en-US`` is en); anything else is ko."""
    primary = _SUBTAG_END.split((value or "").strip().lower(), maxsplit=1)[0].strip()
    return primary if primary in SUPPORTED_LOCALES else DEFAULT_LOCALE


def normalize_stored(value: Optional[str]) -> Optional[str]:
    """``normalize`` for a value read from storage: a missing or blank one stays as it is."""
    if value is None or not value.strip():
        return value
    return normalize(value)


def from_accept_language(header: Optional[str]) -> Optional[str]:
    """The supported language an ``Accept-Language`` value prefers, or None.

    The highest weight wins and equal weights keep the written order. ``q=0``, ``*`` and
    malformed entries are ignored.
    """
    best, best_weight = None, 0.0
    for entry in (header or "").split(","):
        tag, *params = [part.strip().lower() for part in entry.split(";")]
        if not _LANGUAGE_TAG.fullmatch(tag):
            continue
        weight = 1.0
        if params:
            match = _WEIGHT.fullmatch(params[0].replace(" ", "")) if len(params) == 1 else None
            if match is None:
                continue
            weight = float(match.group(1))
        primary = tag.split("-", 1)[0]
        if primary in SUPPORTED_LOCALES and weight > best_weight:
            best, best_weight = primary, weight
    return best


def current_locale() -> str:
    """The language of the request being served; ko outside a request."""
    return _current.get()


def set_current_locale(value: Optional[str]) -> Token:
    return _current.set(normalize(value))


def reset_current_locale(token: Token) -> None:
    _current.reset(token)
