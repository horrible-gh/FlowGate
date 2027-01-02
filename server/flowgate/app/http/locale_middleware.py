"""One language per request, decided before any layer builds a ``Request``.

Order: the worker token's language, then ``X-Locale``, then ``Accept-Language``, then ko. The chosen
value replaces ``x-locale`` in the request headers as ko / en / ja, so every reader of that header
sees the same one, and it is the request's current language (``flowgate.shared.locale``).

Pure ASGI for the reason ``request_scope_middleware`` gives: the context variable set here is visible
to everything the request runs.
"""
from __future__ import annotations

import logging
from typing import Optional

import anyio.to_thread

from flowgate.shared import locale as request_locale

_log = logging.getLogger(__name__)

# Agent machine credentials are bearer values too, but no worker token.
_MACHINE_PATH_MARKER = "/api/v1/agent/"


def _header_values(scope, name: bytes) -> list[str]:
    return [value.decode("latin-1") for key, value in scope.get("headers") or [] if key.lower() == name]


def worker_bearer(scope) -> Optional[str]:
    """The raw worker token of the request: a bearer value that is not a JWT (two dots), else None."""
    authorization = next(iter(_header_values(scope, b"authorization")), "")
    if not authorization.startswith("Bearer ") or _MACHINE_PATH_MARKER in scope.get("path", ""):
        return None
    raw = authorization[7:]
    return raw if raw and raw.count(".") != 2 else None


def _token_language(raw: str) -> Optional[str]:
    """The language the worker token carries. Only the language is read: whether the token may be
    used stays with the authentication layers."""
    try:
        from flowgate.account.identity.tokens import service as token_service

        return token_service.inspect_for_replay(raw).get("continuation_locale")
    except Exception:  # noqa: BLE001 -- the headers decide the language then
        _log.debug("request language: token lookup failed", exc_info=True)
        return None


def header_language(scope) -> Optional[str]:
    """``X-Locale`` when it has a value (an unsupported one is ko), else ``Accept-Language``, else None."""
    explicit = next(iter(_header_values(scope, b"x-locale")), "")
    if explicit.strip():
        return request_locale.normalize(explicit)
    return request_locale.from_accept_language(",".join(_header_values(scope, b"accept-language")))


class LocaleMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        raw = worker_bearer(scope)
        stored = await anyio.to_thread.run_sync(_token_language, raw) if raw else None
        if stored and stored.strip():
            locale = request_locale.normalize(stored)
        else:
            locale = header_language(scope)
        # Changed in place: marks inner layers leave on the scope must stay visible outside.
        headers = [(key, value) for key, value in scope.get("headers") or [] if key.lower() != b"x-locale"]
        if locale is not None:
            headers.append((b"x-locale", locale.encode("ascii")))
        scope["headers"] = headers
        token = request_locale.set_current_locale(locale)
        try:
            await self.app(scope, receive, send)
        finally:
            request_locale.reset_current_locale(token)
