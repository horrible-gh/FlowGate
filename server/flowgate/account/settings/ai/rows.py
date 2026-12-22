"""AI settings: validating a provider list and merging it into the stored provider rows of one scope.

Split out of ``service``; ``service`` re-exports every name defined here.
"""
from __future__ import annotations

import secrets
from typing import Optional
from urllib.parse import urlsplit

from flowgate.ai.providers.repository import ai_providers as _ai_db
from flowgate.account.settings.ai.limits import (
    API_BASE_URL_MAX, API_KEY_MAX, API_MODEL_MAX, CLI_COMMAND_MAX, EXEC_TYPES, HINT_LEN, ID_PREFIX, ID_RETRY_MAX,
    ID_SUFFIX_LEN, KINDS_API, KINDS_CLI, MODES, NAME_MAX, PROVIDERS_MAX, AiSettingsValidationError,
)

PROJECT_ACCESS = _ai_db.PROJECT_ACCESS
EXEC_LOCATIONS = _ai_db.EXEC_LOCATIONS

_ID_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyz"

_DEFAULT_BASE_URLS = {
    "claude": "https://api.anthropic.com",
    "openai": "https://api.openai.com/v1",
}


# ── Validation ──────────────────────────────────────────────────

def is_valid_api_base_url(value: Optional[str]) -> bool:
    """`http(s)://host[...]` with no whitespace, user info, query or fragment: the transport
    appends `/v1/messages` or `/chat/completions` to it, so anything else can never work."""
    text = (value or "").strip()
    if not text or any(ch.isspace() for ch in text):
        return False
    try:
        parts = urlsplit(text)
        parts.port  # noqa: B018 - raises ValueError on a malformed port
    except ValueError:
        return False
    return (parts.scheme in ("http", "https") and bool(parts.hostname)
            and "@" not in parts.netloc and not parts.query and not parts.fragment)


def validate_settings(
    providers: Optional[list[dict]],
    default_provider_id: Optional[str],
    default_provider_index: Optional[int],
    mode: Optional[str],
) -> list[dict]:
    """Collect ALL errors (no early stop on the first one)."""
    errors: list[dict] = []

    if mode is not None and mode not in MODES:
        errors.append({"field": "mode", "reason": "unknown_mode"})

    # inherit/disabled do not validate providers (null allowed).
    if mode in ("inherit", "disabled"):
        return errors

    if providers is None:
        errors.append({"field": "providers", "reason": "required"})
        return errors

    if len(providers) > PROVIDERS_MAX:
        errors.append({"field": "providers", "reason": "too_many"})

    names_seen: set[str] = set()
    for index, p in enumerate(providers):
        name = (p.get("name") or "").strip()
        if name == "":
            errors.append({"index": index, "field": "name", "reason": "required"})
        elif len(name) > NAME_MAX:
            errors.append({"index": index, "field": "name", "reason": "too_long"})
        elif name.lower() in names_seen:
            errors.append({"index": index, "field": "name", "reason": "duplicate_name"})
        else:
            names_seen.add(name.lower())

        access = p.get("project_access")
        if access is not None and access not in PROJECT_ACCESS:
            errors.append({"index": index, "field": "project_access", "reason": "unknown_project_access"})

        location = p.get("exec_location")
        if location is not None and location not in EXEC_LOCATIONS:
            errors.append({"index": index, "field": "exec_location", "reason": "unknown_exec_location"})

        exec_type = p.get("exec_type")
        if exec_type not in EXEC_TYPES:
            errors.append({"index": index, "field": "exec_type", "reason": "unknown_exec_type"})
        elif exec_type == "cli":
            if p.get("kind") not in KINDS_CLI:
                errors.append({"index": index, "field": "kind", "reason": "unknown_kind"})
            cli_command = p.get("cli_command") or ""
            if cli_command.strip() == "":
                errors.append({"index": index, "field": "cli_command", "reason": "required_for_cli"})
            elif len(cli_command) > CLI_COMMAND_MAX:
                errors.append({"index": index, "field": "cli_command", "reason": "too_long"})
        else:  # exec_type == "api"
            if p.get("kind") not in KINDS_API:
                errors.append({"index": index, "field": "kind", "reason": "unknown_kind"})
            api_model = p.get("api_model") or ""
            if api_model.strip() == "":
                errors.append({"index": index, "field": "api_model", "reason": "required_for_api"})
            elif len(api_model) > API_MODEL_MAX:
                errors.append({"index": index, "field": "api_model", "reason": "too_long"})
            api_base_url = p.get("api_base_url")
            if api_base_url is not None and len(api_base_url) > API_BASE_URL_MAX:
                errors.append({"index": index, "field": "api_base_url", "reason": "too_long"})
            elif (api_base_url or "").strip() and not is_valid_api_base_url(api_base_url):
                errors.append({"index": index, "field": "api_base_url", "reason": "invalid_url"})
            api_key = p.get("api_key")
            if api_key is not None and len(api_key) > API_KEY_MAX:
                errors.append({"index": index, "field": "api_key", "reason": "too_long"})
            # Blank api_base_url falls back to the per-kind default URL — not an error.

    # Default selection: id wins over index; both null = auto-pick at save.
    if default_provider_id is not None:
        payload_ids = [p.get("id") for p in providers if p.get("id") is not None]
        if default_provider_id not in payload_ids:
            errors.append({"field": "default_provider_id", "reason": "bad_default"})
    elif default_provider_index is not None:
        if default_provider_index < 0 or default_provider_index >= len(providers):
            errors.append({"field": "default_provider_index", "reason": "bad_default"})

    return errors


# ── Internal helpers ─────────────────────────────────────────────────────────

def _issue_id(taken_ids: set[str]) -> str:
    for _ in range(ID_RETRY_MAX):
        candidate = ID_PREFIX + "".join(
            secrets.choice(_ID_ALPHABET) for _ in range(ID_SUFFIX_LEN)
        )
        if candidate not in taken_ids:
            return candidate
    raise RuntimeError("id_collision_exhausted")  # 36^6 space — practically unreachable


def _resolve_base_url(p: dict) -> Optional[str]:
    if p.get("exec_type") == "cli":
        return None
    base_url = (p.get("api_base_url") or "").strip()
    if base_url:
        return p["api_base_url"]
    return _DEFAULT_BASE_URLS.get(p.get("kind"))


def _merge_api_key(old_row: Optional[dict], incoming: Optional[str]):
    """absent/null = keep, "" = delete, value = replace.

    "Keep" on a row whose stored key no longer decrypts (0371) has no plaintext to
    carry over, so it returns the db layer's keep-stored sentinel instead of None —
    a request that never mentioned api_key must not delete one.
    """
    if incoming is None:
        if old_row is None:
            return None
        if old_row.get("api_key_unreadable"):
            return _ai_db.KEEP_STORED_SECRET
        return old_row.get("api_key")
    if incoming == "":
        return None
    return incoming


def _to_view(row: dict) -> dict:
    api_key = row.get("api_key")
    # rows arrive decrypted, so the hint is still the real last 4 characters.
    # `unreadable` is the one case where a key IS stored but its plaintext is gone
    # (master key changed/lost) — reporting api_key_set=False there would read as
    # "no key configured" and hide the loss behind an ordinary-looking screen.
    unreadable = bool(row.get("api_key_unreadable"))
    view = {
        "id": row["provider_id"],
        "name": row["name"],
        "exec_type": row["exec_type"],
        "kind": row["kind"],
        "enabled": bool(row["enabled"]),
        "cli_command": row.get("cli_command"),
        "api_base_url": row.get("api_base_url"),
        "api_model": row.get("api_model"),
        "api_key_set": api_key is not None or unreadable,
        "api_key_hint": api_key[-HINT_LEN:] if api_key else None,
        "owner_scope": row.get("owner_scope") or _ai_db.OWNER_SYSTEM,
        "exec_location": row.get("exec_location") or "local",
        "target_agent_id": row.get("target_agent_id"),
    }
    if unreadable:
        view["api_key_unreadable"] = True
    return view


def _resolve_default(
    default_provider_id: Optional[str],
    default_provider_index: Optional[int],
    saved_rows: list[dict],
    id_map: dict[str, str],
) -> Optional[str]:
    """Settle the default at save time. id_map translates a payload id
    that was re-issued (unknown/foreign id treated as new row) to its saved id."""
    saved_ids = [r["provider_id"] for r in saved_rows]
    if default_provider_id is not None:
        mapped = id_map.get(default_provider_id, default_provider_id)
        if mapped in saved_ids:
            return mapped
    elif default_provider_index is not None:
        return saved_rows[default_provider_index]["provider_id"]
    for r in saved_rows:
        if r["enabled"]:
            return r["provider_id"]
    if saved_rows:
        return saved_rows[0]["provider_id"]
    return None


def _pick_default(default_id: Optional[str], chain: list[dict]) -> Optional[str]:
    """Settle the default at read time: a stale/disabled selection falls
    back to the chain head without rewriting the stored value."""
    if not chain:
        return None
    if default_id is not None and any(p["id"] == default_id for p in chain):
        return default_id
    return chain[0]["id"]


def _merge_rows(existing: dict[str, dict], providers: list[dict],
                with_access: bool, owner_user_id: Optional[str] = None) -> tuple[list[dict], dict[str, str]]:
    """Payload -> stored rows with final ids and merged keys. Ids are global (PK), so a new id
    is checked against every owner's rows, not only this list's."""
    taken = set(existing) | _ai_db.all_provider_ids()
    rows: list[dict] = []
    id_map: dict[str, str] = {}
    for index, p in enumerate(providers):
        old = existing.get(p.get("id")) if p.get("id") else None
        if old is not None:
            provider_id = old["provider_id"]
        else:
            provider_id = _issue_id(taken)
            if p.get("id"):
                id_map[p["id"]] = provider_id
        taken.add(provider_id)
        exec_type = p["exec_type"]
        rows.append({
            "provider_id": provider_id,
            "name": (p.get("name") or "").strip(),
            "exec_type": exec_type,
            "kind": p.get("kind"),
            "enabled": 1 if p.get("enabled", True) else 0,
            "cli_command": p.get("cli_command") if exec_type == "cli" else None,
            "api_model": p.get("api_model") if exec_type == "api" else None,
            "api_base_url": _resolve_base_url(p),
            "api_key": _merge_api_key(old, p.get("api_key")),
            "sort_order": index,
            "project_access": (p.get("project_access") or (old or {}).get("project_access") or "all")
            if with_access else None,
            "exec_location": p.get("exec_location") or (old or {}).get("exec_location") or "local",
        })
    _validate_target_agents(existing, providers, rows, owner_user_id)
    return rows, id_map


def _validate_target_agents(existing: dict[str, dict], providers: list[dict],
                            rows: list[dict], owner_user_id: Optional[str]) -> None:
    """Validate the effective saved mode, preserving omitted fields and legacy NULLs.

    Ownership/existence errors deliberately share a reason. Availability is checked
    only for a new assignment; online state belongs to execution. A remote API
    connection needs a target Agent too, and a new assignment needs one that reports the
    ``ai_api`` capability (its model calls run on that Agent).
    """
    from flowgate.ai.agents.registry import AgentError, AgentService

    errors = []
    registry = AgentService(_ai_db.get_store(), owner_user_id=owner_user_id)
    for index, (incoming, row) in enumerate(zip(providers, rows)):
        old = existing.get(incoming.get("id")) or {}
        remote = row["exec_location"] == "remote" and row["exec_type"] in ("cli", "api")
        remote_api = remote and row["exec_type"] == "api"
        target = incoming.get("target_agent_id", old.get("target_agent_id"))
        target = (target or "").strip() or None
        row["target_agent_id"] = target if remote else None
        if not remote:
            continue
        unchanged = (old.get("exec_type") == row["exec_type"]
                     and old.get("exec_location") == "remote"
                     and old.get("target_agent_id") == target)
        reason = None
        if target is None:
            if not unchanged:
                reason = "required_for_remote_api" if remote_api else "required_for_remote_cli"
        else:
            try:
                agent = registry.get(target)
            except AgentError as exc:
                if exc.status != 404:
                    raise
                reason = "invalid_target_agent"
            else:
                if not unchanged and (not agent["enabled"]
                                      or agent["registration_status"] != "registered"):
                    reason = "target_agent_unavailable"
                elif (not unchanged and remote_api
                      and not (agent.get("effective_capabilities") or {}).get("ai_api")):
                    reason = "target_agent_no_api"
        if reason:
            errors.append({"index": index, "field": "target_agent_id", "reason": reason})
    if errors:
        raise AiSettingsValidationError(errors)


def _save_scope(
    project_id: Optional[str],
    providers: list[dict],
    default_provider_id: Optional[str],
    default_provider_index: Optional[int],
    mode: Optional[str],
    updated_by: Optional[str],
) -> tuple[list[dict], Optional[str]]:
    """Full-replace + key-preserving merge. Returns (saved rows, default id)."""
    existing = {r["provider_id"]: r for r in _ai_db.list_scope(project_id)}
    rows, id_map = _merge_rows(existing, providers, with_access=project_id is None)
    default_id = _resolve_default(default_provider_id, default_provider_index, rows, id_map)
    _ai_db.replace_scope(
        project_id, rows, set(existing), default_id, mode=mode, updated_by=updated_by,
    )
    return rows, default_id


def _scope_updated_at(project_id: Optional[str]) -> Optional[str]:
    rows = _ai_db.list_scope(project_id)
    stamps = [r["updated_at"] for r in rows if r.get("updated_at")]
    if project_id is not None:
        state = _ai_db.get_project_ai_state(project_id)
        if state and state.get("ai_mode") and state.get("updated_at"):
            stamps.append(state["updated_at"])
    return max(stamps) if stamps else None
