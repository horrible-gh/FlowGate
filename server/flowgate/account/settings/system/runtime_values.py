"""Runtime values an administrator changes on the System screens (System > AI run,
System > Connection and logs, System > Command execution).

Each value is one ``system_settings`` row. A consumer asks for the stored value and, when
there is none, keeps reading what it read before (its environment variable, then its
default) -- so a deployment that tuned a value through the environment keeps it until
someone saves the screen. A saved value wins over the environment.

The rows are read at most once per ``_TTL_SEC`` per process, so a hot path (every request,
every lock poll) costs a dictionary lookup. A save on this server drops the cache at once;
another server of the same deployment follows within ``_TTL_SEC``.

Under ``TESTING=1`` the store is not read (tests drive the values through the environment
as before and count queries); a test of this module switches the read on with
``use_store_in_tests``.
"""
from __future__ import annotations

import ipaddress
import os
import re
import threading
import time
import unicodedata
from dataclasses import dataclass
from urllib.parse import SplitResult, unquote, urlsplit

from flowgate.account.settings.repository import system_settings as _db

MIB = 1024 * 1024
_TTL_SEC = 5.0


@dataclass(frozen=True)
class Spec:
    key: str
    kind: str                    # "int" | "bool" | "origin" | "names" | "choice" | "url"
    default: object
    low: int | None = None
    high: int | None = None
    choices: tuple[str, ...] = ()


SPECS: dict[str, Spec] = {spec.key: spec for spec in (
    # Self-check
    # Kept for the screens and clients that still send it: the Self-check processor pool. It is no
    # longer stored on its own -- saving it sets command_selfcheck_concurrency (runtime_service.save);
    # reading it returns the pool defined by the Self-check line's CPU x concurrency.
    Spec("selfcheck_host_limit", "int", 4, 1, 1024),       # the screen caps it at this server's processors
    Spec("selfcheck_serial_reserve", "int", 1, 0, 1023),
    Spec("selfcheck_queue_wait_sec", "int", 1800, 1, 86400),
    # Names of the Self-check deny list unblocked on this deployment: "a,b,c", sorted. '' = none.
    Spec("selfcheck_unblocked", "names", ""),
    # Command execution limits: per line -- where the command was started -- the CPU
    # count, the RAM ceiling (MiB) and the concurrency (0 = refused, 1 = one at a time) of one
    # command; the server's command RAM budget (MiB, 0 = automatic) and how long an AI or card
    # command waits for room (infra.process.command_limits).
    Spec("command_selfcheck_cpu", "int", 2, 1, 1024),
    Spec("command_selfcheck_ram_mb", "int", 3072, 64, 1024 * 1024),
    Spec("command_selfcheck_concurrency", "int", 2, 0, 64),
    Spec("command_ai_cpu", "int", 2, 1, 1024),
    Spec("command_ai_ram_mb", "int", 3072, 64, 1024 * 1024),
    Spec("command_ai_concurrency", "int", 2, 0, 64),
    Spec("command_card_cpu", "int", 1, 1, 1024),
    Spec("command_card_ram_mb", "int", 2048, 64, 1024 * 1024),
    Spec("command_card_concurrency", "int", 2, 0, 64),
    Spec("command_test_cpu", "int", 2, 1, 1024),            # test cards
    Spec("command_test_ram_mb", "int", 3072, 64, 1024 * 1024),
    Spec("command_test_concurrency", "int", 1, 0, 64),
    Spec("command_ram_budget_mb", "int", 0, 0, 1024 * 1024),
    Spec("command_wait_sec", "int", 1800, 1, 86400),
    # Job handling
    Spec("job_workers_per_instance", "int", 2, 1, 8),
    Spec("retry_max_attempts", "int", 8, 1, 50),
    Spec("retry_max_delay_sec", "int", 300, 5, 3600),
    # Documents an AI submits
    Spec("inbox_content_max_bytes", "int", 10 * MIB, 1 * MIB, 1024 * MIB),
    Spec("inbox_dryrun_max", "int", 5, 1, 100),
    # How many times the policy layer rejects one result per section before marking the policy unmet
    Spec("policy_reject_limit", "int", 2, 1, 10),
    # Source check limits
    Spec("source_max_files", "int", 20000, 1, 10_000_000),
    Spec("source_max_total_bytes", "int", 500 * MIB, 1 * MIB, 1024 * 1024 * MIB),
    Spec("source_measure_seconds", "int", 120, 1, 3600),
    # Advanced
    Spec("reconcile_auto_window_sec", "int", 86400, 3600, 604800),
    Spec("pin_awaiting_cleanup_alert_sec", "int", 86400, 3600, 604800),
    # Connection
    Spec("agent_api_base", "origin", ""),
    # Help site: shown by this server, or on another web server at help_url ('' = this server after all)
    Spec("help_location", "choice", "internal", choices=("internal", "external")),
    Spec("help_url", "url", ""),
    # Logs
    Spec("query_log", "bool", False),
    Spec("request_cache", "bool", True),
)}

_local = threading.local()
_cache: dict[str, str] = {}
_expires = 0.0
_tests_read_store = False


class InvalidValue(ValueError):
    """A value the screen may not save. ``code`` is what the client shows a message for."""

    def __init__(self, key: str, code: str, params: dict | None = None):
        super().__init__(f"{key}: {code}")
        self.key, self.code, self.params = key, code, params or {}


def use_store_in_tests(enabled: bool) -> None:
    global _tests_read_store
    _tests_read_store = enabled
    invalidate()


def invalidate() -> None:
    global _expires
    _expires = 0.0


def _rows() -> dict[str, str]:
    global _cache, _expires
    if os.environ.get("TESTING") == "1" and not _tests_read_store:
        return {}
    now = time.monotonic()
    if now < _expires or getattr(_local, "loading", False):
        return _cache
    _local.loading = True
    # Push the deadline first: the read below goes through the same hot paths that ask for
    # these values, and another thread must not start a second read meanwhile.
    _expires = now + _TTL_SEC
    try:
        loaded = {}
        for row in _db.list_settings():
            key = row.get("setting_key")
            if key in SPECS and row.get("setting_value") is not None:
                loaded[key] = str(row["setting_value"])
        _cache = loaded
    except Exception:  # noqa: BLE001 -- a value lookup must never fail its caller
        pass
    finally:
        _local.loading = False
    return _cache


def _parse_int(spec: Spec, raw: object) -> int | None:
    if isinstance(raw, bool):
        return None
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return value


def _parse_bool(raw: object) -> bool | None:
    if isinstance(raw, bool):
        return raw
    text = str(raw).strip().lower()
    if text in ("1", "true", "on", "yes"):
        return True
    if text in ("0", "false", "off", "no"):
        return False
    return None


def origin_error(value: str) -> bool:
    """True when ``value`` is not ``http(s)://host[:port]``."""
    try:
        parts = urlsplit(value)
        parts.port  # noqa: B018 -- raises on a bad port
    except ValueError:
        return True
    return bool(parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None
                or parts.password is not None or parts.path not in ("", "/") or parts.query or parts.fragment)


# Characters a saved web address may not hold: urlsplit drops some of them silently, and browsers read
# a backslash as a slash. "?" and "#" would swallow the page path that is added behind the address.
_NOT_IN_URL = re.compile(r"[\s\x00-\x1f\x7f\\?#]")
# Characters browsers refuse in a host name once its %XX parts are decoded. A "%" still there was no
# valid %XX part (or was encoded twice).
_NOT_IN_HOST = re.compile(r"[\s\x00-\x1f\x7f-\x9f%#/:<>?@\[\\\]^|]")


def _host_error(parts: SplitResult) -> bool:
    """True when a browser cannot read the host of ``parts``. Raises ValueError for some of them."""
    host = parts.hostname or ""
    if parts.netloc.startswith("["):
        ipaddress.IPv6Address(host)
        return "%" in host  # a zone ("%eth0") is not allowed in a web address
    # Browsers decode the host and fold look-alike characters (a full-width slash is a slash) before reading it.
    name = unicodedata.normalize("NFKC", unquote(host, errors="strict"))
    return bool(_NOT_IN_HOST.search(name)) or not any(char.isalnum() for char in name)


def url_error(value: str) -> bool:
    """True when ``value`` is not ``http(s)://host[:port][/path]``."""
    try:
        parts = urlsplit(value)
        parts.port  # noqa: B018 -- raises on a bad port
        bad_host = _host_error(parts)
    except ValueError:
        return True
    return bool(bad_host or _NOT_IN_URL.search(value) or parts.scheme not in ("http", "https")
                or parts.username is not None or parts.password is not None)


def stored_int(key: str) -> int | None:
    """The saved value clamped to the key's range, or None when nothing usable is saved."""
    spec = SPECS[key]
    raw = _rows().get(key)
    if raw is None:
        return None
    value = _parse_int(spec, raw)
    if value is None:
        return None
    return max(spec.low, min(spec.high, value))


def stored_bool(key: str) -> bool | None:
    raw = _rows().get(key)
    return None if raw is None else _parse_bool(raw)


def stored_text(key: str) -> str | None:
    """The saved text ('' = saved as empty), or None when the key was never saved."""
    raw = _rows().get(key)
    return None if raw is None else raw.strip()


def canonical(key: str, value: object, low: int | None = None, high: int | None = None) -> str:
    """``value`` as the text stored for ``key``. Raises InvalidValue. ``low``/``high`` narrow
    the key's own range (this server's processor count, a value tied to another one)."""
    spec = SPECS[key]
    if spec.kind == "int":
        number = None if isinstance(value, float) and not value.is_integer() else _parse_int(
            spec, int(value) if isinstance(value, float) else value)
        low = spec.low if low is None else max(spec.low, low)
        high = spec.high if high is None else min(spec.high, high)
        if number is None:
            raise InvalidValue(key, "not_integer")
        if number < low:
            raise InvalidValue(key, "below_min", {"min": low})
        if number > high:
            raise InvalidValue(key, "above_max", {"max": high})
        return str(number)
    if spec.kind == "bool":
        flag = _parse_bool(value)
        if flag is None:
            raise InvalidValue(key, "not_boolean")
        return "true" if flag else "false"
    if spec.kind == "names":
        return _names_text(key, value)
    if spec.kind == "choice":
        if value not in spec.choices:
            raise InvalidValue(key, "not_choice")
        return str(value)
    if spec.kind == "url":
        address = "" if value is None else str(value).strip()
        if address and url_error(address):
            raise InvalidValue(key, "not_http_url")
        return address.rstrip("/") + "/" if address else ""
    text = "" if value is None else str(value).strip().rstrip("/")
    if text and origin_error(text):
        raise InvalidValue(key, "not_origin")
    return text


def _names_text(key: str, value: object) -> str:
    """Names of the Self-check deny list to unblock, as the stored text. A name that is not on
    the list (nothing to unblock: it is not refused) or that is locked is refused."""
    from flowgate.delivery.report.self_check import policy
    if isinstance(value, (list, tuple, set, frozenset)):
        parts = list(value)
    elif value is None or isinstance(value, str):
        parts = (value or "").split(",")
    else:
        raise InvalidValue(key, "not_names")
    names = set()
    for part in parts:
        if not isinstance(part, str):
            raise InvalidValue(key, "not_names")
        name = part.strip().lower()
        if not name:
            continue
        if name in policy.LOCKED:
            raise InvalidValue(key, "name_locked", {"name": name})
        if name not in policy.DENIED:
            raise InvalidValue(key, "name_not_blocked", {"name": name[:64]})
        names.add(name)
    return ",".join(sorted(names))


def value_type(key: str) -> str:
    return {"int": "integer", "bool": "boolean"}.get(SPECS[key].kind, "string")
