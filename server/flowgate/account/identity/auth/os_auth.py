"""Optional host authentication. Never persist or log supplied credentials.

python-pam performs both pam_authenticate and pam_acct_mgmt. Windows uses
NETWORK logon (never NEW_CREDENTIALS), and closes the token immediately.
"""
from __future__ import annotations

import importlib
import platform
import socket
from pathlib import Path


class Unavailable(Exception):
    pass


def normalize_username(value: str) -> str:
    name = (value or "").strip()
    if not name or len(name) > 100 or any(ord(c) < 32 for c in name):
        raise ValueError("invalid_os_username")
    if platform.system() == "Windows":
        parts = name.split("\\")
        if len(parts) > 2 or any(not p for p in parts) or "@" in name or "/" in name:
            raise ValueError("invalid_os_username")
        domain, account = parts if len(parts) == 2 else (".", name)
        if domain == ".":
            domain = socket.gethostname()
        name = (domain + "\\" + account).casefold()
    elif name.startswith("-") or any(c.isspace() or c in "/\\:@" for c in name):
        raise ValueError("invalid_os_username")
    if len(name) > 100:
        raise ValueError("invalid_os_username")
    return name


def _backend():
    try:
        if platform.system() == "Linux":
            if not Path("/etc/pam.d/login").is_file():
                raise Unavailable()
            backend = importlib.import_module("pam").pam()
            if not callable(getattr(backend, "authenticate", None)) or not callable(getattr(backend, "pam_acct_mgmt", None)):
                raise Unavailable()
            return backend
        if platform.system() == "Windows":
            backend = importlib.import_module("win32security")
            if not callable(getattr(backend, "LogonUser", None)):
                raise Unavailable()
            return backend
    except Exception:
        raise Unavailable() from None
    raise Unavailable()


def available() -> bool:
    from flowgate.account.settings.repository import system_settings

    try:
        enabled = system_settings.get_value("security.os_login_enabled", "true")
        if str(enabled).lower() not in ("1", "true", "yes", "on"):
            return False
        _backend()
        return True
    except Exception:
        return False


def authenticate(username: str, password: str) -> bool:
    if not available():
        raise Unavailable()
    try:
        name = normalize_username(username)
    except ValueError:
        return False
    if not password or len(password) > 1024 or "\x00" in password:
        return False
    backend = _backend()
    if platform.system() == "Linux":
        try:
            # A fresh instance per request: PAM handles are not shared between threads.
            accepted = backend.authenticate(name, password, service="login", resetcreds=False)
        except Exception:
            raise Unavailable() from None
        if not accepted and getattr(backend, "code", None) in (1, 2, 3, 4):
            raise Unavailable()
        return bool(accepted)
    domain, account = name.split("\\", 1)
    try:
        token = backend.LogonUser(account, domain, password, 3, 0)
    except Exception as exc:
        # Infrastructure failures must not be counted as a bad password.
        if getattr(exc, "winerror", None) in (126, 127, 1314, 1355, 1722):
            raise Unavailable() from None
        return False
    try:
        return bool(token)
    finally:
        token.Close()
