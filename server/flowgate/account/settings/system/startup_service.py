"""What the System > Server start settings screen reads and saves (and the SQL log switch of
System > Connection and logs, which is read when the database connection is made).

A save writes the system environment file (``startup_env``); the running server keeps its
values until it restarts. ``describe`` therefore answers, per value, what applies now and --
when it differs -- what was saved for the next start.
"""
from __future__ import annotations

import base64
import ipaddress
import os
import re
import secrets as _secrets
import signal
import socket
import threading
from pathlib import Path

import startup_env

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_NODE_ID = re.compile(r"^[A-Za-z0-9._-]{0,64}$")
_HOST_NAME = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
PIN_POLICIES = ("warn", "fail", "off")
SERVICE_MANAGED_ENV = "FLOWGATE_SERVICE_MANAGED"


class StartupError(ValueError):
    """A value the screen may not save. ``code`` is what the client shows a message for."""

    def __init__(self, key: str, code: str, status: int = 422):
        super().__init__(f"{key}: {code}")
        self.key, self.code, self.status = key, code, status


# key -> (environment variable, kind). Kinds: port, host, node, dir, names, policy, bool
ITEMS: dict[str, tuple[str, str]] = {
    "port": ("FLOWGATE_PORT", "port"),
    "bind_host": ("FLOWGATE_BIND_HOST", "host"),
    "node_id": ("FLOWGATE_NODE_ID", "node"),
    "storage_dir": ("FLOWGATE_STORAGE_DIR", "dir"),
    "voice_dir": ("FLOWGATE_VOICE_DIR", "dir"),
    "design_reopen_dir": ("FLOWGATE_DESIGN_REOPEN_DIR", "dir"),
    "cli_env_passthrough": ("FLOWGATE_CLI_ENV_PASSTHROUGH", "names"),
    "dependency_pin_policy": ("FLOWGATE_DEPENDENCY_PIN_POLICY", "policy"),
    "db_log": ("DB_LOG", "bool"),
}
# What applies when nothing is set: the value the screen's reset button goes back to. The data
# folder has none here -- with nothing set it follows the storage setting of System > General,
# and saving a fixed folder over that would point the server at another place.
DEFAULTS: dict[str, str] = {
    "port": "8089",
    "bind_host": "0.0.0.0",
    "node_id": "",
    "voice_dir": "",
    "design_reopen_dir": "",
    "cli_env_passthrough": "",
    "dependency_pin_policy": "warn",
    "db_log": "false",
}
# The container listens on the image's fixed port and keeps its data on the mounted volume.
_FIXED_IN_CONTAINER = frozenset({"port", "bind_host", "storage_dir"})
# A folder that may be saved empty (= the built-in place).
_OPTIONAL_DIRS = frozenset({"voice_dir", "design_reopen_dir"})

# Keys. encrypt = base64 32-byte AES key whose previous value stays readable through *_PREV.
SECRETS: dict[str, str] = {
    "agent_pepper": "pepper",
    "token_pepper": "token_pepper",
    "ai_encrypt_key": "encrypt",
    "git_encrypt_key": "encrypt",
    "totp_encrypt_key": "encrypt",
    # base64 32-byte key; fixed once evaluations were signed with it (ai/evaluation/fingerprint.py)
    "ai_evaluation_hmac_key": "signing",
}
_SECRET_ENV = {
    "agent_pepper": "FLOWGATE_AGENT_PEPPER",
    "ai_encrypt_key": "FLOWGATE_AI_ENCRYPT_KEY",
    "git_encrypt_key": "FLOWGATE_GIT_ENCRYPT_KEY",
    "totp_encrypt_key": "FLOWGATE_TOTP_ENCRYPT_KEY",
    "ai_evaluation_hmac_key": "FLOWGATE_AI_EVALUATION_HMAC_KEY",
}
_TOKEN_ACTIVE = "FLOWGATE_TOKEN_PEPPER_ACTIVE_ID"
_TOKEN_PREFIX = "FLOWGATE_TOKEN_PEPPER_"


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def _visible(key: str) -> bool:
    return not (startup_env.in_container() and key in _FIXED_IN_CONTAINER)


def _current(key: str) -> str:
    """The value in force in this process, as the text the screen shows."""
    name, kind = ITEMS[key]
    raw = _env(name)
    if key == "port":
        return raw if raw.isdigit() else "8089"
    if key == "bind_host":
        return raw or "0.0.0.0"
    if key == "storage_dir":
        try:
            from flowgate.infra.storage.paths import get_storage_root
            return str(get_storage_root())
        except Exception:  # noqa: BLE001
            return raw
    if key == "dependency_pin_policy":
        return raw.lower() if raw.lower() in PIN_POLICIES else "warn"
    if key == "db_log":
        try:
            from config import settings
            return "true" if settings.DB_LOG else "false"
        except Exception:  # noqa: BLE001
            return "false"
    if kind == "names":
        return ", ".join(part.strip() for part in raw.split(",") if part.strip())
    return raw


def _writable_dir(key: str, text: str) -> str:
    folder = Path(text)
    if not folder.is_absolute():
        raise StartupError(key, "dir_not_absolute")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / f".flowgate-write-test-{os.getpid()}"
        probe.write_text("", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        raise StartupError(key, "dir_not_writable") from exc
    return str(folder)


def _port_free(host: str, port: int) -> bool:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind((host, port))
        return True
    except OSError:
        return False


def _canonical(key: str, value: object, pending: dict[str, str]) -> str:
    name, kind = ITEMS[key]
    text = "" if value is None else str(value).strip()
    if kind == "bool":
        if isinstance(value, bool):
            return "true" if value else "false"
        if text.lower() in ("true", "false"):
            return text.lower()
        raise StartupError(key, "not_boolean")
    if kind == "port":
        if not text.isdigit() or not 1 <= int(text) <= 65535:
            raise StartupError(key, "port_out_of_range")
        port = int(text)
        host = pending.get("bind_host") or _current("bind_host")
        if str(port) != _current("port") and not _port_free(host, port):
            raise StartupError(key, "port_in_use")
        return str(port)
    if kind == "host":
        try:
            ipaddress.ip_address(text)
        except ValueError:
            if not _HOST_NAME.match(text):
                raise StartupError(key, "host_invalid") from None
        return text
    if kind == "node":
        if not _NODE_ID.match(text):
            raise StartupError(key, "node_id_invalid")
        return text
    if kind == "dir":
        if not text:
            if key in _OPTIONAL_DIRS:
                return ""
            raise StartupError(key, "dir_required")
        return _writable_dir(key, text)
    if kind == "names":
        names = [part.strip() for part in text.split(",") if part.strip()]
        if any(not _NAME.match(part) for part in names):
            raise StartupError(key, "env_name_invalid")
        return ",".join(names)
    if kind == "policy":
        if text not in PIN_POLICIES:
            raise StartupError(key, "policy_invalid")
        return text
    raise StartupError(key, "unknown_key")


def _same(key: str, saved: str, current: str) -> bool:
    if ITEMS[key][1] == "names":
        return [p.strip() for p in saved.split(",") if p.strip()] == [p.strip() for p in current.split(",") if p.strip()]
    if ITEMS[key][1] == "dir" and saved and current:
        return os.path.normcase(os.path.normpath(saved)) == os.path.normcase(os.path.normpath(current))
    return saved == current


def _display(key: str, text: str) -> str:
    if ITEMS[key][1] == "names":
        return ", ".join(part.strip() for part in text.split(",") if part.strip())
    return text


# ── keys ─────────────────────────────────────────────────────────────────────

def _key_file(key: str) -> Path | None:
    try:
        if key == "ai_encrypt_key":
            from flowgate.infra.crypto import api_key
            return api_key._key_file_path()
        if key == "git_encrypt_key":
            from flowgate.infra.git import credentials
            return credentials._key_file_path()
        if key == "ai_evaluation_hmac_key":
            from flowgate.ai.evaluation import fingerprint
            return fingerprint._root() / fingerprint.KEY_FILE
    except Exception:  # noqa: BLE001
        return None
    return None


def _current_secret(key: str) -> str:
    """The key in force ('' when none). Never leaves this module."""
    if key == "token_pepper":
        active = _env(_TOKEN_ACTIVE)
        if not active:
            return ""
        try:
            from flowgate.account.identity.tokens import service as token_service
            return token_service._pepper_env(f"{_TOKEN_PREFIX}{active}")
        except Exception:  # noqa: BLE001
            return _env(f"{_TOKEN_PREFIX}{active}")
    value = _env(_SECRET_ENV[key])
    if not value:
        try:
            from config import settings
            value = str(getattr(settings, _SECRET_ENV[key], None) or "").strip()
        except Exception:  # noqa: BLE001
            value = ""
    if not value:
        key_file = _key_file(key)
        try:
            if key_file is not None and key_file.is_file():
                value = key_file.read_text(encoding="ascii").strip()
        except OSError:
            value = ""
    return value


def _saved_secret(key: str, saved: dict[str, str]) -> str | None:
    if key == "token_pepper":
        active = saved.get(_TOKEN_ACTIVE)
        return None if not active else saved.get(f"{_TOKEN_PREFIX}{active}")
    return saved.get(_SECRET_ENV[key])


def _agent_count() -> int | None:
    try:
        from flowgate.infra.db.connection import get_store
        row = get_store()._fetch_one("SELECT COUNT(*) AS n FROM agent_credentials", [])
        return int((row or {}).get("n") or 0)
    except Exception:  # noqa: BLE001
        return None


def _signing_key_used() -> bool:
    try:
        from flowgate.ai.evaluation import fingerprint
        return (fingerprint._root() / fingerprint.MARKER_FILE).exists() or fingerprint._history_exists()
    except Exception:  # noqa: BLE001 -- when it cannot be told, do not risk the stored fingerprints
        return True


def _valid_aes_key(text: str) -> bool:
    try:
        return len(base64.b64decode(text, validate=True)) == 32
    except Exception:  # noqa: BLE001
        return False


def replace_secret(key: str, value: str | None) -> None:
    """Save a new key for the next start. ``value`` None/'' = generate one."""
    kind = SECRETS.get(key)
    if kind is None:
        raise StartupError(key, "unknown_key")
    typed = (value or "").strip()
    if "\n" in typed or "\r" in typed:
        raise StartupError(key, "key_invalid")
    saved = startup_env.read()
    changes: dict[str, str | None] = {}
    if kind == "encrypt":
        name = _SECRET_ENV[key]
        if typed and not _valid_aes_key(typed):
            raise StartupError(key, "key_not_base64_32")
        current = _current_secret(key)
        # One earlier key stays readable (*_PREV). While data may still be under that earlier
        # key, a second replacement would make it unreadable -- refuse instead.
        earlier = _env(name + "_PREV")
        if earlier and earlier != current:
            raise StartupError(key, "previous_key_in_use", 409)
        # (Replaced again before the restart: the key really in force stays the previous one.)
        new = typed or base64.b64encode(os.urandom(32)).decode("ascii")
        if new == current:
            raise StartupError(key, "key_unchanged")
        changes[name] = new
        if current:
            changes[name + "_PREV"] = current
    elif kind == "token_pepper":
        if typed and len(typed) < 16:
            raise StartupError(key, "key_too_short")
        # A new pepper gets a new id; the old ids stay, so tokens issued under them still verify.
        try:
            from config import settings
            declared = [f for f in getattr(type(settings), "model_fields", {}) if f.startswith(_TOKEN_PREFIX)]
        except Exception:  # noqa: BLE001
            declared = []
        used = {name[len(_TOKEN_PREFIX):].upper() for name in [*os.environ, *saved, *declared]
                if name.upper().startswith(_TOKEN_PREFIX)}
        number = 1
        while f"R{number}" in used:
            number += 1
        active = _env(_TOKEN_ACTIVE)
        current = _current_secret(key)
        if active and current and not _env(f"{_TOKEN_PREFIX}{active}"):
            # the pepper in force came from .env only: carry it, so its tokens verify after the
            # restart even where the launcher does not read .env into the environment
            changes[f"{_TOKEN_PREFIX}{active}"] = current
        for name in [n for n in saved if n.startswith(_TOKEN_PREFIX) and n != _TOKEN_ACTIVE
                     and n[len(_TOKEN_PREFIX):] == saved.get(_TOKEN_ACTIVE) and not _env(n)]:
            changes[name] = None            # a replacement saved earlier and never started with
        changes[f"{_TOKEN_PREFIX}R{number}"] = typed or _secrets.token_hex(32)
        changes[_TOKEN_ACTIVE] = f"R{number}"
    elif kind == "signing":
        if typed and not _valid_aes_key(typed):
            raise StartupError(key, "key_not_base64_32")
        if _current_secret(key) and _signing_key_used():
            # Stored evaluation fingerprints were made with this key; the server refuses to
            # compare them under another one.
            raise StartupError(key, "key_in_use", 409)
        changes[_SECRET_ENV[key]] = typed or base64.b64encode(os.urandom(32)).decode("ascii")
    else:
        if typed and len(typed) < 16:
            raise StartupError(key, "key_too_short")
        changes[_SECRET_ENV[key]] = typed or _secrets.token_hex(32)
    try:
        startup_env.update(changes)
    except OSError as exc:
        raise StartupError(key, "file_not_writable", 500) from exc


# ── screen ───────────────────────────────────────────────────────────────────

def restart_supported() -> bool:
    """True when something starts the server again after it exits: systemd (it sets
    INVOCATION_ID), a container with a restart policy, or a supervisor the operator declared."""
    if os.name == "nt" and not _env(SERVICE_MANAGED_ENV):
        return False
    return bool(_env("INVOCATION_ID") or startup_env.in_container()
                or _env(SERVICE_MANAGED_ENV).lower() in ("1", "true", "yes", "on"))


def _interrupted() -> dict:
    """What a restart cuts off right now (None = could not be counted)."""
    counts: dict[str, int | None] = {"ai_runs": None, "self_checks": None}
    try:
        from flowgate.infra.db.connection import get_store
        store = get_store()
        row = store._fetch_one("SELECT COUNT(*) AS n FROM ai_invoke_runs WHERE status = 'running'", [])
        counts["ai_runs"] = int((row or {}).get("n") or 0)
        row = store._fetch_one(
            "SELECT COUNT(*) AS n FROM tr_self_check_runs WHERE status IN ('pending', 'running')", [])
        counts["self_checks"] = int((row or {}).get("n") or 0)
    except Exception:  # noqa: BLE001
        pass
    return counts


def describe() -> dict:
    saved = startup_env.read()
    items, pending = [], 0
    for key, (name, kind) in ITEMS.items():
        if not _visible(key):
            continue
        current = _current(key)
        waiting = name in saved and not _same(key, saved[name], current)
        pending += 1 if waiting else 0
        items.append({
            "key": key, "kind": kind, "applied": current,
            "value": _display(key, saved[name]) if waiting else current, "pending": waiting,
            "default": DEFAULTS.get(key),
        })
    keys = []
    for key in SECRETS:
        current = _current_secret(key)
        next_value = _saved_secret(key, saved)
        waiting = bool(next_value) and next_value != current
        pending += 1 if waiting else 0
        keys.append({"key": key, "set": bool(current) or waiting, "pending": waiting})
    return {
        "items": items, "keys": keys, "pending_count": pending,
        "restart_supported": restart_supported(), "interrupted": _interrupted(),
        "agent_count": _agent_count(),
    }


def save(updates: dict[str, object]) -> None:
    """Validate every value, then write them together."""
    for key in updates:
        if key not in ITEMS or not _visible(key):
            raise StartupError(key, "unknown_key")
    texts: dict[str, str] = {}
    ordered = sorted(updates, key=lambda k: k != "bind_host")       # the port check uses the new host
    for key in ordered:
        texts[key] = _canonical(key, updates[key], texts)
    try:
        startup_env.update({ITEMS[key][0]: text for key, text in texts.items()})
    except OSError as exc:
        raise StartupError(next(iter(updates), ""), "file_not_writable", 500) from exc


def restart() -> None:
    """Stop this server shortly after the answer is sent; the service manager starts it again."""
    if not restart_supported():
        raise StartupError("restart", "restart_not_supported", 409)

    def _stop() -> None:
        os.kill(os.getpid(), signal.SIGTERM)

    timer = threading.Timer(0.7, _stop)
    timer.daemon = True
    timer.start()
