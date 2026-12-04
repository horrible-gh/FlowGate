"""The first administrator, created by the main app after the install wizard (F143 FR-5).

The install app cannot create the account: ``__SYSTEM__`` and the role seed exist only once
the migrations have run. It leaves a one-time file (password hash only, mode 0600) next to the
install result; the main app's lifespan creates the account from it and deletes it. On failure
the file stays and the next start tries again.

Module level is standard library only, so the install app may import it (FR-1-2).
"""
from __future__ import annotations

import json
import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

FILE_NAME = ".install_admin.json"
SYSTEM_PROJECT = "__SYSTEM__"


class AdminSetupError(RuntimeError):
    pass


def pending_path() -> Path:
    """Next to the install result: ``server/`` or the container's data-volume file."""
    explicit = (os.environ.get("FLOWGATE_INSTALL_ENV_FILE") or "").strip()
    base = Path(explicit).parent if explicit else Path(__file__).resolve().parent
    return base / FILE_NAME


def new_install_id() -> str:
    """The user_id the account of this install attempt gets; a retry finds the account by it."""
    return str(uuid.uuid4())


def write_pending(install_id: str, username: str, email: str, password_hash: str) -> None:
    target = pending_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps({"install_id": install_id, "username": username, "email": email,
                       "password_hash": password_hash})
    handle, temp_name = tempfile.mkstemp(prefix=target.name + ".", dir=str(target.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(body)
        os.chmod(temp_name, 0o600)
        os.replace(temp_name, target)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def setup_failed() -> bool:
    """True while a one-time file is left after the main app tried (login screen notice)."""
    return pending_path().is_file()


def create_pending() -> tuple[bool | None, str]:
    """Main app lifespan, after the migrations: create the admin and delete the file.
    Returns (None = nothing pending, True = created, False = failed and file kept; message for
    the server log, secrets removed)."""
    path = pending_path()
    if not path.is_file():
        return None, ""
    secret = ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        install_id = str(data.get("install_id") or "").strip()
        username = str(data["username"]).strip()
        email = str(data["email"]).strip()
        secret = str(data["password_hash"])
        if not (install_id and username and email and secret):
            raise AdminSetupError("one-time file is incomplete")
        _create(install_id, username, email, secret)
        path.unlink()
        return True, f"[install] administrator '{username}' created"
    except Exception as exc:  # noqa: BLE001 -- any failure keeps the file for the next start
        reason = f"{type(exc).__name__}: {exc}"
        if secret:
            reason = reason.replace(secret, "***")
        return False, f"[install] administrator not created (retried at next start): {reason}"


def _create(install_id: str, username: str, email: str, password_hash: str) -> None:
    """Create the account under ``install_id``. An account already holding that id is this
    attempt's own (a start that stopped before deleting the file). Any other account with the
    same username or email is left untouched and the attempt fails."""
    from flowgate.infra.db.connection import get_store

    store = get_store()
    if store._fetch_one("SELECT 1 AS ok FROM projects WHERE project_id = ?", [SYSTEM_PROJECT]) is None \
            or store._fetch_one("SELECT 1 AS ok FROM roles WHERE role_id = ?", ["role_admin"]) is None:
        raise AdminSetupError("database is not migrated yet (__SYSTEM__ / role_admin missing)")
    own = store._fetch_one("SELECT username, email FROM users WHERE user_id = ?", [install_id])
    if own is not None and (own["username"], own["email"]) != (username, email):
        raise AdminSetupError("the install id belongs to another account; nothing changed")
    clash = store._fetch_one(
        "SELECT user_id FROM users WHERE (username = ? OR email = ?) AND user_id <> ?",
        [username, email, install_id],
    )
    if clash is not None:
        raise AdminSetupError("username or email already belongs to an existing account; nothing changed")
    now = datetime.now(timezone.utc).isoformat()
    with store.transaction():
        if own is None:
            store._execute(
                "INSERT INTO users (user_id, username, email, password, is_active, is_admin, "
                "first_login_required, created_at, updated_at) VALUES (?, ?, ?, ?, 1, 1, 0, ?, ?)",
                [install_id, username, email, password_hash, now, now],
            )
        if store._fetch_one(
            "SELECT 1 AS ok FROM user_project_roles WHERE user_id = ? AND project_id = ? AND role_id = ?",
            [install_id, SYSTEM_PROJECT, "role_admin"],
        ) is None:
            store._execute(
                "INSERT INTO user_project_roles (user_id, project_id, role_id, granted_at) VALUES (?, ?, ?, ?)",
                [install_id, SYSTEM_PROJECT, "role_admin", now],
            )
    try:
        from flowgate.account.identity.auth import cache as auth_cache
        auth_cache.invalidate_user(install_id)
    except Exception:  # noqa: BLE001
        pass


def discard_pending() -> None:
    """Remove the one-time file (an install that failed after writing it)."""
    try:
        pending_path().unlink()
    except FileNotFoundError:
        pass
