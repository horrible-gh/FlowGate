"""First-run checklist: what is left to set up after the first administrator login.

One state for the whole system (not per administrator). Every value is its own row in
``system_settings`` (``first_run_checklist_*``) so two requests that change different values
(an AI connection test and a checklist change) never overwrite each other's data: each request
writes only the rows it changes. Rows: the dismissal, the time an AI connection test last
passed, the time one last answered ``login_required``, the permission-confirmation answer, and
one row per skipped / acknowledged optional item.
Item status is ``done`` / ``needed`` / ``skipped``; AI is required and cannot be skipped. An AI
item that is not done carries ``reason = login_required`` when the last connection test said so.
"""
from __future__ import annotations

import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import sqlalchemy as sa

from flowgate.account.settings.repository import system_settings as _settings
from flowgate.infra.db import tables
from flowgate.infra.process.process_runner import user_service_linger

logger = logging.getLogger(__name__)

PREFIX = "first_run_checklist_"
K_DISMISSED = PREFIX + "dismissed_at"
K_AI_PASSED = PREFIX + "ai_passed_at"
K_AI_LOGIN = PREFIX + "ai_login_required_at"
K_PERMISSION = PREFIX + "permission_confirm"
K_SKIP = PREFIX + "skip_"      # + item key
K_ACK = PREFIX + "ack_"        # + item key
SERVER_DIR = Path(__file__).resolve().parents[4]
SERVICE_MODE_FILE = SERVER_DIR / ".service_mode"

# key -> level. AI is the only required item; the install check always comes last.
ITEMS = (
    ("ai", "required"),
    ("permission", "recommended"),
    ("agent", "optional"),
    ("totp", "recommended"),
    ("voice", "optional"),
    ("check", "last"),
)
SKIPPABLE = frozenset({"permission", "agent", "totp", "voice"})
ACKNOWLEDGEABLE = frozenset({"voice"})
PERMISSION_CHOICES = ("on", "off")
# Docker restart policies that bring the container back after a host / daemon restart.
RESTART_POLICIES_OK = frozenset({"always", "unless-stopped"})


class ChecklistError(ValueError):
    def __init__(self, code: str, status: int = 422):
        super().__init__(code)
        self.code, self.status = code, status


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _put(key: str, value: str, user_id: str | None) -> None:
    _settings.set_value(key, value, "string", "First-run checklist state", user_id)


def _del(key: str) -> None:
    _settings.delete(key)


def _load() -> dict:
    values = {}
    for row in _settings.list_settings():
        key = str(row.get("setting_key") or "")
        value = str(row.get("setting_value") or "")
        if key.startswith(PREFIX) and value:
            values[key] = value
    return {
        "dismissed_at": values.get(K_DISMISSED),
        "ai_test_passed_at": values.get(K_AI_PASSED),
        "ai_login_required_at": values.get(K_AI_LOGIN),
        "permission_confirm": values.get(K_PERMISSION),
        "skipped": sorted(k for k in SKIPPABLE if K_SKIP + k in values),
        "acknowledged": sorted(k for k in ACKNOWLEDGEABLE if K_ACK + k in values),
    }


def record_ai_test(result: dict, user_id: str | None) -> None:
    """Remember an AI connection test answer. Never raises.

    Two things are kept apart. "Passed once": only a confirmed pass (``ok``: the CLI exited 0 and
    printed the model answer, or the API answered) writes ``ai_passed_at``; ``launched`` (still
    running when the probe stopped it, which is also what a CLI waiting for a login looks like),
    a failed command and an exit 0 without an answer do not. "Latest test": ``ai_login_required_at``
    exists only while the most recent test (a skipped one is not a test) answered
    ``login_required``; any other tested result removes it, so a later plain failure is not
    described as a login problem and an earlier pass does not hide a new login error."""
    try:
        status = (result or {}).get("status")
        if status == "ok":
            _put(K_AI_PASSED, _now(), user_id)
            _del(K_AI_LOGIN)
        elif status == "login_required":
            _put(K_AI_LOGIN, _now(), user_id)
        elif status in ("launched", "command_failed", "api_failed"):
            _del(K_AI_LOGIN)
    except Exception:  # noqa: BLE001 — the connection test answer must not depend on this
        logger.warning("first-run checklist: could not record the AI test", exc_info=True)


def update(changes: dict, user_id: str | None) -> None:
    skip = changes.get("skip") or {}
    acknowledge = list(changes.get("acknowledge") or [])
    choice = changes.get("permission_confirm")
    # Validate everything first so a refused request writes nothing.
    for key in skip:
        if key == "ai":
            raise ChecklistError("ai_required")
        if key not in SKIPPABLE:
            raise ChecklistError("unknown_item")
    for key in acknowledge:
        if key not in ACKNOWLEDGEABLE:
            raise ChecklistError("unknown_item")
    if choice is not None and choice not in PERMISSION_CHOICES:
        raise ChecklistError("invalid_permission_confirm")
    # Then write only the rows this request changes.
    if "dismissed" in changes and changes["dismissed"] is not None:
        if changes["dismissed"]:
            _put(K_DISMISSED, _now(), user_id)
        else:
            _del(K_DISMISSED)
    for key, value in skip.items():
        if value:
            _put(K_SKIP + key, "1", user_id)
        else:
            _del(K_SKIP + key)
    for key in acknowledge:
        _put(K_ACK + key, "1", user_id)
    if choice is not None:
        _put(K_PERMISSION, choice, user_id)
        _del(K_SKIP + "permission")


# ── install check ────────────────────────────────────────────────────────────

def _check_db() -> bool | None:
    try:
        _settings.list_settings()
        return True
    except Exception:  # noqa: BLE001
        return False


def _check_migrations() -> bool | None:
    """As ``check_db_ready.py`` judges it, on the server's own connection: the one recorded version is the
    newest revision of the code, and the connection is in the configured schema. None (unknown) when the
    version or the revisions cannot be read."""
    try:
        from config import settings as _cfg
        from db_migration.revisions import read_revisions
        from db_migration.target import POSTGRES, Target, WrongTargetError, check_schema
        from flowgate.infra.db.connection import get_store
        from flowgate.infra.db.dialect import POSTGRESQL
        store = get_store()
        if store.dialect == POSTGRESQL:   # the only one with schemas
            with store._db.begin_transaction() as txn:
                try:
                    check_schema(txn.conn, Target(POSTGRES, schema=_cfg.DB_SCHEMA))
                except WrongTargetError:
                    return False
        rows = store._fetch_all(sa.select(tables.alembic_version.c.version_num))
        heads = read_revisions().heads
        return len(heads) == 1 and tuple(row["version_num"] for row in rows) == heads
    except Exception:  # noqa: BLE001
        return None


def _check_storage() -> bool | None:
    try:
        from flowgate.infra.storage.paths import get_storage_root
        folder = Path(get_storage_root())
        # A file of its own per request (created exclusively with a random name, removed on
        # close), so two overlapping checks never share or delete each other's file.
        with tempfile.NamedTemporaryFile(dir=folder, prefix=".flowgate-write-test-", delete=True) as probe:
            probe.write(b"x")
            probe.flush()
        return True
    except OSError:
        return False
    except Exception:  # noqa: BLE001
        return None


def _read_service_mode() -> dict:
    """``server/.service_mode`` (one ``key=value`` per line, ``kind=system|user|none`` and
    ``linger=yes|no``), or {} when it is missing or cannot be read (including bad UTF-8)."""
    try:
        text = SERVICE_MODE_FILE.read_text(encoding="utf-8")
    except (OSError, ValueError):   # missing, unreadable, or not UTF-8: fall back to the runtime guess
        return {}
    out = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and not line.lstrip().startswith("#"):
            out[key.strip().lower()] = value.strip().strip("'\"").lower()
    return out


def _restart_policy(mode: dict) -> str | None:
    """The container's restart policy as it was told to us: ``restart`` / ``restart_policy`` in
    ``.service_mode``, or the ``FLOWGATE_RESTART_POLICY`` environment value (docker-compose.yml
    sets it next to ``restart:``). A process inside a container cannot read its own policy, so
    None when nobody told us."""
    raw = mode.get("restart_policy") or mode.get("restart") or os.environ.get("FLOWGATE_RESTART_POLICY") or ""
    return raw.strip().strip("'\"").lower() or None


def autostart() -> dict:
    """How the server is started again: ``kind`` system | user | container | manual | unknown,
    ``linger`` for a user service (True / False / None = unknown), ``restart_policy`` for a
    container (None = not told), ``source`` file | runtime."""
    mode = _read_service_mode()
    kind = next((mode[k] for k in ("service_mode", "mode", "kind", "service") if k in mode), "")
    kind = {"admin": "system", "systemd": "system", "root": "system", "user-service": "user",
            "systemd-user": "user", "script": "manual", "none": "manual"}.get(kind, kind)
    source = "file"
    if kind not in ("system", "user", "container", "manual"):
        source = "runtime"
        try:
            import startup_env
            if startup_env.in_container():
                kind = "container"
            elif os.environ.get("INVOCATION_ID"):
                cgroup = Path("/proc/self/cgroup").read_text(encoding="utf-8")
                kind = "user" if "user@" in cgroup else "system"
            elif os.name == "posix":
                kind = "manual"
            else:
                kind = "unknown"
        except Exception:  # noqa: BLE001
            kind = "unknown"
    linger = None
    if kind == "user":
        raw = mode.get("linger", "")
        linger = True if raw in ("yes", "true", "1", "on") else False if raw in ("no", "false", "0", "off") else user_service_linger()
    policy = _restart_policy(mode) if kind == "container" else None
    return {"kind": kind, "linger": linger, "restart_policy": policy, "source": source}


def _autostart_ok(auto: dict) -> bool | None:
    """True / False, or None (shown as "unknown") when it cannot be told. A container is fine only
    with a restart policy that survives a host restart; no policy given is unknown, not fine."""
    kind = auto["kind"]
    if kind == "system":
        return True
    if kind == "user":
        return auto["linger"]
    if kind == "container":
        policy = auto["restart_policy"]
        if policy is None:
            return None
        if policy in RESTART_POLICIES_OK:
            return True
        return False if policy == "no" else None   # on-failure etc.: not sure it survives a reboot
    if kind == "manual":
        return False
    return None


def _ai_done(state: dict) -> bool:
    """Passed once AND the latest test did not say login_required. A new login error after an
    earlier pass takes the item back to "needed" (with the login hint) until a test passes again."""
    return bool(state.get("ai_test_passed_at")) and not state.get("ai_login_required_at")


def _checks(state: dict) -> list[dict]:
    auto = autostart()
    return [
        {"key": "db", "ok": _check_db()},
        {"key": "migrations", "ok": _check_migrations()},
        {"key": "ai", "ok": _ai_done(state), "at": state.get("ai_test_passed_at"),
         "login_required": bool(state.get("ai_login_required_at"))},
        {"key": "storage", "ok": _check_storage()},
        {"key": "autostart", "ok": _autostart_ok(auto), "kind": auto["kind"], "linger": auto["linger"],
         "restart_policy": auto["restart_policy"], "source": auto["source"]},
    ]


# ── item status ──────────────────────────────────────────────────────────────

def _agent_count() -> int | None:
    """System-owned Agents only: the same set the button opens (``/settings/system/agents`` lists
    ``AgentService(owner_user_id=None)``), so a personal Agent never completes this item."""
    try:
        from flowgate.infra.db.connection import get_store
        agents = tables.agents.c
        row = get_store()._fetch_one(sa.select(sa.func.count().label("n"))
                                     .where(agents.deleted_at.is_(None), agents.owner_user_id.is_(None)))
        return int((row or {}).get("n") or 0)
    except Exception:  # noqa: BLE001
        return None


def _has_totp(user_id: str | None) -> bool:
    try:
        from flowgate.infra.db.connection import get_store
        users = tables.users.c
        held = sa.null() if user_id is None else users.user_id == user_id    # ``== None`` would be IS NULL
        row = get_store()._fetch_one(sa.select(users.totp_secret).where(held))
        return bool((row or {}).get("totp_secret"))
    except Exception:  # noqa: BLE001
        return False


def describe(user_id: str | None) -> dict:
    state = _load()
    skipped = set(state["skipped"])
    acknowledged = set(state["acknowledged"])
    checks = _checks(state)
    done = {
        "ai": _ai_done(state),
        "permission": state.get("permission_confirm") in PERMISSION_CHOICES,
        "agent": bool(_agent_count()),
        "totp": _has_totp(user_id),
        "voice": "voice" in acknowledged,
        "check": all(c["ok"] is True for c in checks),
    }
    items = []
    for key, level in ITEMS:
        status = "done" if done[key] else "skipped" if key in skipped else "needed"
        item = {"key": key, "level": level, "status": status}
        if key == "ai" and state.get("ai_login_required_at"):
            item["reason"] = "login_required"
        items.append(item)
    return {
        "items": items,
        "checks": checks,
        "permission_confirm": state.get("permission_confirm"),
        "dismissed": bool(state.get("dismissed_at")),
        "ai_required_done": done["ai"],
        # Show by itself on the administrator's login until someone closes it.
        "show_on_login": not state.get("dismissed_at"),
    }
