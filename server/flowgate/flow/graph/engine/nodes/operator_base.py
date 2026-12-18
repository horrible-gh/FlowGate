"""The operator-facing API base of an AI start that has no HTTP request.

A chat or AI invoke run takes its base from the request (``token_routes._build_api_base``: the origin the
person's browser reached). A Graph AI start (``ai_node_starter``) and the card follow-ups that reuse its base
(``card_settings.runtime``: Q answers, review loops) are post-commit or recovery jobs with no request,
so they used this server's loopback. The local CLI rewrites any base to loopback itself
(``provider_api._resolve_agent_api_base``), but a remote CLI hands the base to an Agent on another PC and
refuses loopback before any Job (``provider_remote.api_base_failure`` -> ``remote_api_base_unreachable:
api_base_loopback``). So a node whose AI was a remote Agent never started, while chat on the same Agent did.

``resolve(user_id)`` answers, in order:

1. ``settings.FLOWGATE_OPERATOR_API_BASE`` -- an explicit origin (``scheme://host[:port]``) an operator set for
   request-less starts; ``CONTEXT`` + ``/api/v1`` are appended. Invalid: ignored with a warning.
2. The base of the run user's own latest signed-in request that did not come over loopback (``remember``,
   called by ``auth.middleware.verify_token`` for every console request -- chat, canvas, documents -- and by
   ``graph_workflow.api.envelope.authenticate``) -- the same origin chat would use for that person.
   Keyed by the user: a remote Agent runs only for its owner (``provider_remote`` ``requester_not_owner``), so
   only that person's own requests decide where their own Agent connects, as for chat.
3. This server's loopback, as before. A local CLI behaves as it did; a remote CLI still refuses it clearly.

The remembered base is also kept in ``system_settings`` (``operator_base_seen_<user>``, not a setting: the
System screen does not list it), written only when it changes. A card that starts on its own right after a
restart, before the person has made a request, still gets the origin they used last instead of loopback.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import threading
from typing import Optional
from urllib.parse import urlsplit

_log = logging.getLogger(__name__)

_lock = threading.Lock()
_by_user: dict[str, str] = {}

# system_settings row of a user's last seen base; not a setting (service.get_all leaves it out)
SEEN_KEY_PREFIX = "operator_base_seen_"
_tests_use_store = False


def _settings():
    from config import settings                                    # noqa: PLC0415
    return settings


def _suffix() -> str:
    return f"{_settings().CONTEXT.rstrip('/')}/api/v1"


def is_loopback(base: Optional[str]) -> bool:
    """True when ``base`` names no host, ``localhost`` or a loopback IP (``provider_remote.api_base_failure``)."""
    try:
        host = urlsplit(base or "").hostname
    except ValueError:
        return True
    if not host:
        return True
    host = host.lower()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def loopback_base() -> str:
    return f"http://127.0.0.1:{_settings().FLOWGATE_PORT}{_suffix()}"


def configured_base() -> Optional[str]:
    """``FLOWGATE_OPERATOR_API_BASE`` as an API base, or None when unset or unusable."""
    from flowgate.account.settings.system import runtime_values
    saved = runtime_values.stored_text("operator_api_base")      # System > Connection and logs
    raw = saved if saved is not None else getattr(_settings(), "FLOWGATE_OPERATOR_API_BASE", None)
    if raw is None or not str(raw).strip():
        return None
    value = str(raw).strip().rstrip("/")
    try:
        parts = urlsplit(value)
        parts.port                                                  # noqa: B018 - raises on a bad port
    except ValueError:
        parts = None
    if (parts is None or parts.scheme not in ("http", "https") or not parts.hostname or parts.username
            or parts.password or parts.path or parts.query or parts.fragment):
        _log.warning("FLOWGATE_OPERATOR_API_BASE must be an http(s) origin (scheme://host[:port]); ignored")
        return None
    return f"{value}{_suffix()}"


def base_of_request(request) -> Optional[str]:
    """The operator base of ``request`` exactly as ``token_routes._build_api_base`` builds it."""
    try:
        base = str(request.base_url).rstrip("/")
    except Exception:                                               # noqa: BLE001 - no usable request
        return None
    return f"{base}{_suffix()}" if base else None


def use_store_in_tests(enabled: bool) -> None:
    """Under ``TESTING=1`` the stored copy is neither read nor written (tests count per-request queries)
    unless a test of this module switches it on."""
    global _tests_use_store
    _tests_use_store = enabled


def _store_enabled() -> bool:
    return os.environ.get("TESTING") != "1" or _tests_use_store


def _stored(user_id: str) -> Optional[str]:
    """The base last kept for ``user_id`` in the store, or None. Never raises."""
    if not _store_enabled():
        return None
    try:
        from flowgate.account.settings.repository import system_settings  # noqa: PLC0415
        value = (system_settings.get_value(SEEN_KEY_PREFIX + user_id) or "").strip()
    except Exception:                                               # noqa: BLE001 - a lookup never fails its caller
        _log.debug("stored operator base not read", exc_info=True)
        return None
    return value if value and not is_loopback(value) else None


def _store(user_id: str, base: str) -> None:
    if not _store_enabled():
        return
    try:
        from flowgate.account.settings.repository import system_settings  # noqa: PLC0415
        system_settings.set_value(SEEN_KEY_PREFIX + user_id, base, "string",
                                  "Operator API base last seen for a request-less card start (not a setting)")
    except Exception:                                               # noqa: BLE001 - a request is never refused for this
        _log.debug("operator base not stored", exc_info=True)


def remember(user_id: Optional[str], request) -> None:
    """Keep ``user_id``'s latest non-loopback operator base, in memory and in the store. Never raises."""
    if not user_id:
        return
    try:
        uid = str(user_id)
        base = base_of_request(request)
        if base is None or is_loopback(base):
            return
        with _lock:
            previous = _by_user.get(uid)
            _by_user[uid] = base
        if previous == base:
            return
        if previous is None and _stored(uid) == base:               # first request after a restart
            return
        _store(uid, base)
    except Exception:                                               # noqa: BLE001 - a request is never refused for this
        _log.debug("operator base not remembered", exc_info=True)


def remembered(user_id: Optional[str]) -> Optional[str]:
    """``user_id``'s latest base: this process's memory, else the stored copy (survives a restart)."""
    if not user_id:
        return None
    uid = str(user_id)
    with _lock:
        base = _by_user.get(uid)
    if base:
        return base
    base = _stored(uid)
    if base:
        with _lock:
            base = _by_user.setdefault(uid, base)
    return base


def resolve(user_id: Optional[str] = None) -> str:
    """The API base a request-less AI start of ``user_id`` hands to its run (see the module docstring)."""
    return configured_base() or remembered(user_id) or loopback_base()


def _reset_for_tests() -> None:
    """Forget this process's memory (as a restart does); the stored copy stays."""
    with _lock:
        _by_user.clear()
