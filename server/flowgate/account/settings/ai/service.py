"""AI settings service.

Owns the ordered AI-provider list ("routing chain": array order = fallback order) in two
scopes — global and per-project tri-state (inherit / disabled / custom) — plus the
effective-settings resolution the follow-up execution module (0116 line) will consume.
Actual invocation (fallback firing, invoke) is a later group; this module only registers,
stores and interprets settings.

Secret handling: api_key is write-only. Requests may carry it
(absent/null = keep, "" = delete, value = replace); serialized responses only ever carry
api_key_set + api_key_hint. The raw value is reachable solely via get_provider_secret(),
which must never be called from an HTTP serialization path.

This layer works in PLAINTEXT throughout: at-rest encryption is the db
layer's job, which encrypts on write and decrypts on read, so the keep/replace/delete
merge and the last-4 hint keep operating on the real value.

Ownership: AI is owned by the system (administrator)
or by one user. A project owns no connection rows and, since the discussion , keeps no AI policy
either: every enabled system AI is usable everywhere, so the effective chain is the same for
every project. A user's own AI is visible and editable only through that user's routes and never
enters the effective chain here: it runs on its owner's Agent, which the execution layer adds later.
"""
from __future__ import annotations

from flowgate.ai.providers.lifecycle import synchronized
from typing import Optional

import sqlalchemy as sa

from flowgate.ai.providers.repository import ai_provider_doctype_map as _doctype_db
from flowgate.workspace.project.repository import projects as _projects_db
from flowgate.ai.providers.repository import user_ai_defaults as _user_default_db
from flowgate.delivery.verify.runs import command as _tcs
from flowgate.infra.db import tables

# Split by responsibility into ``limits`` (limits, enum values, error types), ``cli_presets`` (CLI command
# presets and the permission-skip flags) and ``rows`` (validation and the stored provider rows). Every name
# this module used to define there is re-exported here, so ``flowgate.account.settings.ai.service`` keeps
# its API. The provider repository (``_ai_db``) is imported once, in ``rows``, and taken from there.
from flowgate.account.settings.ai.limits import (  # noqa: F401
    API_BASE_URL_MAX, API_KEY_MAX, API_MODEL_MAX, CLI_COMMAND_MAX, DOCTYPE_ASSIGN_MAX, DOCTYPE_CODE_MAX, EXEC_TYPES,
    HINT_LEN, ID_PREFIX, ID_RETRY_MAX, ID_SUFFIX_LEN, KINDS_API, KINDS_CLI, MODES, MODE_DEFAULT, NAME_MAX,
    PROVIDERS_MAX, AiSettingsConflict, AiSettingsValidationError,
)
from flowgate.account.settings.ai.cli_presets import (  # noqa: F401
    CODEX_SKIP_GIT_FLAG, MODEL_NAME_MAX, _CLI_COMMAND_EXAMPLES, _CLI_EXECUTABLE_PATTERN, _CLI_EXECUTABLE_RE,
    _CLI_MODEL_CATALOG, _CLI_MODEL_PATTERNS, _CLI_MODEL_TEMPLATES, _CLI_PRESETS, _CLI_SELECTION_PATTERN,
    _CLI_SELECTION_RE, _LEADING_MODEL_FLAG_RE, _MODEL_NAME_RE, _PERMISSION_SKIP_RULES, _cli_model_pattern,
    _drop_token, _insert_after_program, _invalid_cli_selection, _token_re, _unattended_cli_examples,
    build_preset_command, compose_cli_preset, get_cli_model_catalog, has_permission_skip, is_valid_model_name,
    normalize_cli_command, parse_cli_preset, permission_skip_rule, set_permission_skip,
)
from flowgate.account.settings.ai.rows import (  # noqa: F401
    EXEC_LOCATIONS, PROJECT_ACCESS, _DEFAULT_BASE_URLS, _ID_ALPHABET, _ai_db, _issue_id, _merge_api_key,
    _merge_rows, _pick_default, _resolve_base_url, _resolve_default, _save_scope, _scope_updated_at, _to_view,
    _validate_target_agents, is_valid_api_base_url, validate_settings,
)


def get_catalog() -> dict:
    """Enum lists the editor renders from, plus host-OS context and per-kind
    example CLI commands so the UI can offer an OS-appropriate starting point instead of the
    static `claude -p` placeholder. `host_os`/`host_shell` describe the machine that will
    actually run cli_command via shell=True — the same values the connection test injects as
    FLOWGATE_OS / FLOWGATE_SHELL.

    `cli_permission_skip` is how the editor renders the permission-skip
    opt-in without owning a second copy of the flags: `default_enabled` is the answer to
    "what does a new provider start as" (false), `rules` drives detect/apply on the command
    string, and `examples` is `cli_examples` with the skip already applied.

    `cli_presets` is what a model_name-driven "magic tool" needs to build a
    canonical command without knowing any CLI's flags itself: default_model to prefill, and
    whether this kind has a permission-skip form at all. `custom` never appears here — it is
    the escape hatch for an arbitrary command, so it has no canonical shape to advertise.
    """
    return {
        "exec_types": list(EXEC_TYPES),
        "kinds": {"cli": list(KINDS_CLI), "api": list(KINDS_API)},
        "host_os": _tcs.current_os(),
        "host_shell": _tcs.current_shell(),
        "cli_examples": {k: dict(v) for k, v in _CLI_COMMAND_EXAMPLES.items()},
        "cli_presets": {
            kind: {
                "default_model": preset["default_model"],
                "supports_permission_skip": kind in _PERMISSION_SKIP_RULES,
            }
            for kind, preset in _CLI_PRESETS.items()
        },
        "cli_permission_skip": {
            "default_enabled": False,
            "rules": {
                kind: {
                    "skip": rule["skip"],
                    "safe": rule["safe"],
                    "markers": list(rule["markers"]),
                }
                for kind, rule in _PERMISSION_SKIP_RULES.items()
            },
            "examples": _unattended_cli_examples(),
        },
    }


def _require_project(project_id: str) -> None:
    if _projects_db.get_by_id(project_id) is None:
        raise LookupError(f"Project not found: {project_id}")


# ── Global scope (system endpoints) ────────────────────────────────────

def get_system_settings(include_catalog: bool = True) -> dict:
    rows = _ai_db.list_scope(None)
    result = {
        "ok": True,
        "providers": [_to_view(r) for r in rows],
        "default_provider_id": _ai_db.get_system_default_provider_id(),
        "updated_at": _scope_updated_at(None),
    }
    from flowgate.ai.providers import execution_policy as _exec_policy
    result["execution_policy"] = _exec_policy.execution_policy_payload()
    if include_catalog:
        result["catalog"] = get_catalog()
    return result


@synchronized
def save_system_settings(
    providers: Optional[list[dict]],
    default_provider_id: Optional[str],
    default_provider_index: Optional[int],
    updated_by: Optional[str] = None,
) -> dict:
    errors = validate_settings(providers, default_provider_id, default_provider_index, None)
    if errors:
        raise AiSettingsValidationError(errors)
    _save_scope(None, providers or [], default_provider_id, default_provider_index,
                mode=None, updated_by=updated_by)
    return get_system_settings(include_catalog=False)


def get_visible_system_ai() -> dict:
    """The system AI every signed-in user sees read-only on the AI management screen, in one list with the user's own AI.
    Name, kind and execution mode only — the
    command line, URL and key hint stay on the administrator's route."""
    hidden = ("cli_command", "api_base_url", "api_key_hint")
    return {
        "ok": True,
        "providers": [
            {k: v for k, v in _to_view(r).items() if k not in hidden}
            for r in _ai_db.list_scope(None)
        ],
        "default_provider_id": _ai_db.get_system_default_provider_id(),
    }


# ── User scope (a user's own AI) ─────────────────────────────────────────────

def get_user_settings(owner_user_id: str, include_catalog: bool = True) -> dict:
    """The caller's own AI. Only the owner's routes reach this (owner_user_id = caller)."""
    rows = _ai_db.list_user(owner_user_id)
    stamps = [r["updated_at"] for r in rows if r.get("updated_at")]
    result = {
        "ok": True,
        "providers": [_to_view(r) for r in rows],
        # The caller's default AI (None = follow the system default) and the system default it
        # falls back to.
        "default_provider_id": _user_default_db.get(owner_user_id),
        "system_default_provider_id": _ai_db.get_system_default_provider_id(),
        "updated_at": max(stamps) if stamps else None,
    }
    if include_catalog:
        result["catalog"] = get_catalog()
    return result


@synchronized
def save_user_default(owner_user_id: str, provider_id: Optional[str]) -> dict:
    """Pick the caller's default AI: a system AI or one of the caller's own. None (or "") goes
    back to following the system default."""
    provider_id = (provider_id or "").strip() or None
    if provider_id is not None:
        allowed = ({r["provider_id"] for r in _ai_db.list_scope(None)}
                   | {r["provider_id"] for r in _ai_db.list_user(owner_user_id)})
        if provider_id not in allowed:
            raise AiSettingsValidationError([{"field": "default_provider_id", "reason": "bad_default"}])
    _user_default_db.save(owner_user_id, provider_id)
    return get_user_settings(owner_user_id, include_catalog=False)


@synchronized
def save_user_settings(owner_user_id: str, providers: Optional[list[dict]]) -> dict:
    """Full-replace the caller's own AI list. Rows of other owners are never matched: an id
    that is not one of the caller's rows is treated as a new row and gets a fresh id."""
    errors = validate_settings(providers, None, None, None)
    if errors:
        raise AiSettingsValidationError(errors)
    existing = {r["provider_id"]: r for r in _ai_db.list_user(owner_user_id)}
    rows, _id_map = _merge_rows(existing, providers or [], with_access=False, owner_user_id=owner_user_id)
    _validate_personal_api_endpoints(existing, rows)
    _ai_db.replace_user_scope(owner_user_id, rows, set(existing))
    return get_user_settings(owner_user_id, include_catalog=False)


def _validate_personal_api_endpoints(existing: dict[str, dict], rows: list[dict]) -> None:
    """This server calls a user's own local API connection at the address its owner
    typed, so a new or changed one must point to a public internet address: a loopback,
    private, link-local or other non-public host (``localhost`` included) is refused as
    ``api_base_url: private_address``. An unchanged row is not looked up again; every call
    is guarded anyway (providers.endpoint_guard). System AI is not checked."""
    from flowgate.ai.providers import endpoint_guard

    errors = []
    for index, row in enumerate(rows):
        if row["exec_type"] != "api" or (row.get("exec_location") or "local") != "local":
            continue
        old = existing.get(row["provider_id"]) or {}
        if (old.get("exec_type") == "api" and (old.get("exec_location") or "local") == "local"
                and old.get("api_base_url") == row.get("api_base_url")):
            continue
        if endpoint_guard.url_blocked(row.get("api_base_url")):
            errors.append({"index": index, "field": "api_base_url",
                           "reason": endpoint_guard.REASON_PRIVATE})
    if errors:
        raise AiSettingsValidationError(errors)


# ── Display order over system AI and my AI ────────────
#
# One list per user over every system AI and the user's own AI (local or remote, enabled or not),
# so the AI management screen can drag any card above any other. Every selection list reads it
# (admission.list_runtime_providers). For an ordinary user it is display only: the fallback
# chain keeps the system order. For an administrator the two are linked (decision of
# ): when a save changes the order of the system AI among
# themselves, the system order (= fallback order) is saved in the same transaction.

def _order_candidates(owner_user_id: str) -> tuple[list[str], list[str]]:
    """(system ids in fallback order, the user's own ids in their order)."""
    return ([r["provider_id"] for r in _ai_db.list_scope(None)],
            [r["provider_id"] for r in _ai_db.list_user(owner_user_id)])


def _effective_order(saved: list[str], default_order: list[str]) -> list[str]:
    """Saved ids that still exist first, then every id the saved list does not name, in
    default order (an AI added after the last save goes after the ordered ones)."""
    known = set(default_order)
    head = [pid for pid in dict.fromkeys(saved) if pid in known]
    placed = set(head)
    return head + [pid for pid in default_order if pid not in placed]


def _with_system_order(order: list[str], system_ids: list[str]) -> list[str]:
    """Keep every slot a system AI holds in ``order`` but fill those slots with the system AI in
    fallback order. An administrator's list always shows the fallback order this way, so a list
    saved before another administrator's reorder cannot quietly undo it on the next drag."""
    system_set = set(system_ids)
    slots = [index for index, pid in enumerate(order) if pid in system_set]
    result = list(order)
    for index, pid in zip(slots, system_ids):
        result[index] = pid
    return result


def get_user_ai_order(owner_user_id: str, *, link_system_order: bool = False) -> dict:
    """The caller's effective display order (every system AI and own AI exactly once)."""
    from flowgate.ai.providers.repository import user_ai_order as _order_db

    system_ids, user_ids = _order_candidates(owner_user_id)
    saved = _order_db.list_ids(owner_user_id)
    order = _effective_order(saved, system_ids + user_ids)
    if link_system_order:
        order = _with_system_order(order, system_ids)
    return {
        "ok": True,
        "order": order,
        "customized": bool(saved),
        "linked_to_fallback": link_system_order,
    }


def apply_user_order(user_id: Optional[str], providers: list[dict]) -> list[dict]:
    """Sort chain entries / views (dicts with "id") by the user's display order. Without a saved
    order (or on any read failure) the list is returned unchanged -- system AI first, then own AI."""
    if not user_id or not providers:
        return providers
    try:
        from flowgate.ai.providers.repository import user_ai_order as _order_db
        saved = _order_db.list_ids(user_id)
    except Exception:  # noqa: BLE001 -- an order must never stop a selection list
        return providers
    if not saved:
        return providers
    rank = {pid: index for index, pid in enumerate(saved)}
    tail = len(rank)
    return [p for _, p in sorted(enumerate(providers), key=lambda pair: (rank.get(pair[1].get("id"), tail), pair[0]))]


@synchronized
def save_user_ai_order(owner_user_id: str, order: Optional[list], *, link_system_order: bool = False) -> dict:
    """Save the caller's display order. ``order`` names system AI and the caller's own AI; an
    id that is neither is a 422. Ids it leaves out keep their default place after the named ones.

    ``link_system_order`` (administrators): the system AI's relative order in ``order`` becomes the
    system order (= fallback order) in the same transaction, only when it actually changed.
    """
    from flowgate.ai.providers.repository import user_ai_order as _order_db

    if not isinstance(order, list) or not all(isinstance(pid, str) for pid in order):
        raise AiSettingsValidationError([{"field": "order", "reason": "not_a_list"}])
    if len(order) > PROVIDERS_MAX * 2:
        raise AiSettingsValidationError([{"field": "order", "reason": "too_many", "max": PROVIDERS_MAX * 2}])
    if len(set(order)) != len(order):
        raise AiSettingsValidationError([{"field": "order", "reason": "duplicate_id"}])
    system_ids, user_ids = _order_candidates(owner_user_id)
    allowed = set(system_ids) | set(user_ids)
    for index, pid in enumerate(order):
        if pid not in allowed:
            raise AiSettingsValidationError([{"index": index, "field": "order", "reason": "unknown_provider"}])

    full = _effective_order(order, system_ids + user_ids)
    system_set = set(system_ids)
    new_system = [pid for pid in full if pid in system_set]
    system_changed = link_system_order and new_system != system_ids
    store = _ai_db.get_store()
    with store.transaction() as s:
        _order_db.replace(s, owner_user_id, full)
        if system_changed:
            _ai_db.reorder_system(s, new_system)
    result = get_user_ai_order(owner_user_id, link_system_order=link_system_order)
    result["system_order_changed"] = system_changed
    return result


# ── Pre-rev7 project routes (v0.1 screens) ────────────────────────────────────

def get_project_settings(project_id: str, include_catalog: bool = True) -> dict:
    """Pre-rev7 read shape for existing callers (v0.1 screens). A project has no AI settings of
    its own any more, so `mode` is always "inherit" and `providers` is the system list."""
    _require_project(project_id)
    result = {
        "ok": True,
        "mode": MODE_DEFAULT,
        "providers": [_to_view(r) for r in _ai_db.list_scope(None)],
        "default_provider_id": None,
        "updated_at": _scope_updated_at(None),
        "effective": _effective_view(),
    }
    if include_catalog:
        result["catalog"] = get_catalog()
    return result


def save_project_settings(
    project_id: str,
    mode: str,
    providers: Optional[list[dict]],
    default_provider_id: Optional[str],
    default_provider_index: Optional[int],
    updated_by: Optional[str] = None,
) -> dict:
    """Pre-rev7 write. Only "inherit" is accepted, and it changes nothing: a project can neither
    own AI nor switch AI off (the project AI policy is retired, the discussion )."""
    _require_project(project_id)
    if mode not in MODES:
        raise AiSettingsValidationError([{"field": "mode", "reason": "unknown_mode"}])
    if mode != MODE_DEFAULT:
        raise AiSettingsConflict("project_ai_policy_retired")
    return get_project_settings(project_id, include_catalog=False)


def build_preset_command_for_project(
    project_id: str,
    kind: Optional[str],
    model_name: Optional[str],
    *,
    skip_permissions: bool = False,
) -> Optional[str]:
    """build_preset_command(), gated behind the same project-exists contract every other
    project route enforces. Raises LookupError for an
    unknown project so the router can answer 404 the same way it already does elsewhere."""
    _require_project(project_id)
    return build_preset_command(kind, model_name, skip_permissions=skip_permissions)


# ── Effective resolution ────────────────────────────────────────

def is_personal_runnable(row: Optional[dict]) -> bool:
    """A user's own AI that a run can execute (enabled): a remote CLI or a remote API assigned
    to an Agent (that Agent makes the API calls), or a local API, which this
    server calls for its owner, toward public addresses only (providers.personal_api). A
    personal local CLI would run a program and a shell on this server, so it stays out
    exactly as before (it never appears in a selection list or a run)."""
    if not (row and (row.get("owner_scope") or _ai_db.OWNER_SYSTEM) == _ai_db.OWNER_USER
            and row.get("enabled")):
        return False
    exec_type = row.get("exec_type") or "cli"
    if exec_type == "api" and (row.get("exec_location") or "local") == "local":
        return True
    return bool(exec_type in ("cli", "api") and row.get("exec_location") == "remote"
                and row.get("target_agent_id"))


def _chain_entry(row: dict) -> dict:
    from flowgate.ai.providers.provider_capability import provider_capabilities
    view = _to_view(row)
    return {**view, "capabilities": provider_capabilities(view)}


def personal_selectable(user_id: Optional[str]) -> list[dict]:
    """The caller's own runnable AI as chain entries, in their order.

    Selection lists and explicit choices append these after the effective (system) chain. They
    are never part of resolve_effective / resolve_global, so every fallback chain, default and
    name lookup that reads those stays system AI only, exactly as before. The workspace
    allowlist governs shared AI; a list built for the owner exempts the owner's own AI from it
    (approved (A)) -- project access and Agent ownership are still checked at run start."""
    if not user_id:
        return []
    return [_chain_entry(r) for r in _ai_db.list_user(user_id) if is_personal_runnable(r)]


def personal_default_id(user_id: Optional[str], personal: list[dict]) -> Optional[str]:
    """The user's default AI when it is one of their own runnable AI, else None."""
    default_id = _user_default_db.get(user_id) if user_id else None
    return default_id if default_id in {p["id"] for p in personal} else None


def _effective_view(user_id: Optional[str] = None) -> dict:
    """Every enabled system AI, in system order. No project narrows it (the discussion )."""
    rows = _ai_db.list_scope(None)

    chain = [_chain_entry(r) for r in rows if r["enabled"]]
    # Default: the user's pick when the chain has it, otherwise
    # the system default, otherwise the chain head (_pick_default).
    default_id = _user_default_db.get(user_id) if user_id else None
    if default_id not in {p["id"] for p in chain}:
        default_id = _ai_db.get_system_default_provider_id()
    return {
        "source": "system",
        "providers": chain,
        "default_provider_id": _pick_default(default_id, chain),
        # rows BEFORE the enabled filter. An empty chain has two very
        # different causes — "nothing was ever registered" (a fresh install that
        # skipped the provider seed) and "everything registered is switched off" —
        # and the caller cannot tell them apart from `providers` alone. Callers that
        # only need the chain can keep ignoring this key.
        "registered_count": len(rows),
    }


def resolve_global(user_id: Optional[str] = None) -> dict:
    """Effective chain without a project (AI evaluation, AI groups). providers order = fallback
    order; disabled rows are excluded; api_key never appears (use get_provider_secret).
    With user_id, default_provider_id is that user's default when the chain has it."""
    return {"ok": True, **_effective_view(user_id)}


def selectable_provider(project_id: Optional[str], provider_id: Optional[str],
                        requester_user_id: Optional[str]) -> Optional[dict]:
    """The chain entry an EXPLICIT choice of requester_user_id names, or None
. A system AI must be in the project's effective chain; a user's
    own AI must be runnable and owned by the requester (no requester = never a user's AI)."""
    if not provider_id:
        return None
    effective = resolve_effective(project_id) if project_id else resolve_global()
    hit = next((p for p in effective.get("providers") or [] if p.get("id") == provider_id), None)
    if hit is not None or not requester_user_id:
        return hit
    row = _ai_db.get_user_row(provider_id)
    if not is_personal_runnable(row) or row.get("owner_user_id") != requester_user_id:
        return None
    return _chain_entry(row)


def provider_selectable_any_owner(project_id: Optional[str], provider_id: Optional[str]) -> bool:
    """Is provider_id an AI some requester could still run? For checks that run without a
    requester (resume / review-gate re-checks): a user's own runnable AI counts, and the
    run start that follows (admission.start_run, requester = issued_to) refuses it with
    provider_unavailable unless the requester owns it -- it is never swapped for another AI."""
    if not provider_id:
        return False
    effective = resolve_effective(project_id) if project_id else resolve_global()
    if any(p.get("id") == provider_id for p in effective.get("providers") or []):
        return True
    return is_personal_runnable(_ai_db.get_user_row(provider_id))


# ── A card's AI: the AI's owner + project RBAC, not the run starter ──
#
# A card run's requester (issued_to) is whoever started the Flow run, but several people place cards in one
# Flow (project RBAC). A card may therefore run the personal AI its settings name even when the run starter
# is someone else, as long as that AI's OWNER may work in the project -- the same rule the Agent Job layer
# applies (agents.jobs._requester_allowed). It still executes on the owner's own Agent, and only the owner can
# put their AI on a card (availability.ACCOUNT at every card AI write). Chat, Q&A and every other explicit
# choice keep the owner-only rule (selectable_provider / get_runnable_row), and no fallback chain reads this.

CARD_ORIGIN_KINDS = frozenset(("card_assigned", "card_legacy_attempt", "card_qa"))


def is_card_run(graph_exec_id: Optional[str], invocation_origin: Optional[dict]) -> bool:
    """A run a card started for its own configured AI. Both values are server-internal (no route passes
    invocation_origin), so a client cannot claim this."""
    return bool(graph_exec_id) and (invocation_origin or {}).get("origin_kind") in CARD_ORIGIN_KINDS


def run_is_card(run: Optional[dict]) -> bool:
    return bool(run) and is_card_run(run.get("graph_exec_id"), run.get("invocation_origin"))


def personal_owner_refusal(owner_user_id: Optional[str], project_id: Optional[str]) -> Optional[str]:
    """Why a personal AI's owner may not run it in project_id, or None. Mirrors
    agents.jobs.AgentJobService._requester_allowed: an active account, an active project and
    project.document.read (or an administrator). Unreadable = refused (fail closed)."""
    if not owner_user_id:
        return "owner_missing"
    try:
        from flowgate.infra.db.connection import get_store
        store = get_store()
        user = store._fetch_one(sa.select(tables.users.c.is_active, tables.users.c.is_admin)
                                .where(tables.users.c.user_id == owner_user_id))
        if not user or not user["is_active"]:
            return "owner_inactive"
        if not project_id:
            return None
        project = store._fetch_one(sa.select(tables.projects.c.is_active)
                                   .where(tables.projects.c.project_id == project_id))
        if not project or not project["is_active"]:
            return "project_inactive"
        from flowgate.account.identity.rbac.permission import has_permission
        if user["is_admin"] or has_permission(owner_user_id, project_id, "project.document.read"):
            return None
        return "owner_no_project_access"
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning("ai-settings: personal AI owner check failed", exc_info=True)
        return "owner_check_unreadable"


def card_personal_refusal(project_id: Optional[str], provider_id: Optional[str]) -> Optional[str]:
    """Why a card run may not execute the personal AI provider_id, or None when it may."""
    row = _ai_db.get_user_row(provider_id) if provider_id else None
    if row is None:
        return "not_a_personal_ai"
    if not row.get("enabled"):
        return "ai_disabled"
    if not is_personal_runnable(row):
        return "personal_not_runnable"
    return personal_owner_refusal(row.get("owner_user_id"), project_id)


def card_personal_row(project_id: Optional[str], provider_id: Optional[str]) -> Optional[dict]:
    """The stored row of a personal AI a card run may execute (whoever started the run), else None."""
    if card_personal_refusal(project_id, provider_id) is not None:
        return None
    return _ai_db.get_user_row(provider_id)


def card_personal_provider(project_id: Optional[str], provider_id: Optional[str]) -> Optional[dict]:
    """card_personal_row() as a chain entry."""
    row = card_personal_row(project_id, provider_id)
    return _chain_entry(row) if row is not None else None


def run_selectable_provider(run: dict, provider_id: Optional[str]) -> Optional[dict]:
    """selectable_provider() for a running run's next hop / retry: the requester's explicit choice, or -- for
    a card run -- the card's personal AI judged by its owner."""
    hit = selectable_provider(run.get("project_id"), provider_id, run.get("issued_to"))
    if hit is None and run_is_card(run):
        hit = card_personal_provider(run.get("project_id"), provider_id)
    return hit


def run_runnable_row(run: dict, provider_id: str) -> Optional[dict]:
    """ai_providers.get_runnable_row() for a run, with the same card rule as run_selectable_provider()."""
    row = _ai_db.get_runnable_row(provider_id, run.get("issued_to"))
    if row is None and run_is_card(run):
        row = card_personal_row(run.get("project_id"), provider_id)
    return row


def personal_runnable_names() -> dict[str, str]:
    """id -> name of every user's runnable own AI. Display lookups only (no owner check)."""
    from flowgate.infra.db.connection import get_store
    p = tables.ai_providers.c
    rows = get_store()._fetch_all(
        sa.select(p.provider_id, p.name, p.owner_scope, p.enabled, p.exec_type, p.exec_location, p.target_agent_id)
        .where(p.project_id.is_(None), p.owner_scope == "user", p.deleted_at.is_(None)))
    return {r["provider_id"]: r["name"] for r in rows if is_personal_runnable(r)}


def resolve_effective(project_id: str, user_id: Optional[str] = None) -> dict:
    """resolve_global() behind the project-exists check the project routes and the run path
    rely on (LookupError for an unknown project).

    Under the workspace allowed-AI policy, when the project's workspace
    allows only selected AI, the chain keeps just the approved ones. Every run start, provider
    pin and runtime provider list reads this chain, so a revoked AI cannot start a new run in
    that workspace; a run already started is not stopped."""
    _require_project(project_id)
    result = resolve_global(user_id)
    from flowgate.account.identity.workspaces import service as workspace_service

    allowed = workspace_service.allowed_resource_ids(project_id, "provider")
    if allowed is None:
        return result
    chain = [p for p in result.get("providers") or [] if p["id"] in allowed]
    default_id = result.get("default_provider_id")
    return {
        **result,
        "providers": chain,
        "default_provider_id": _pick_default(default_id, chain),
        "workspace_policy": "allowlist",
    }


def get_provider_secret(project_id: Optional[str], provider_id: str) -> Optional[str]:
    """Raw api_key for internal execution use. NEVER route this into an HTTP response,
    and never log the value (length-only logging allowed; the earlier implementation).

    Raises api_key_crypto.ApiKeyCryptoError when the stored value is encrypted but the
    master key cannot read it — fail-closed, never "no key configured".
    """
    return _ai_db.get_secret(project_id, provider_id)


def get_user_provider_secret(owner_user_id: str, provider_id: str) -> Optional[str]:
    """Raw api_key of a user's own API AI: for the Job input of that owner's Agent
    (remote API), or for this server's call of their local API (personal_api). Same rules as
    get_provider_secret: never into a response or a log."""
    return _ai_db.get_user_secret(owner_user_id, provider_id)


# ── Per-document-type provider assignment ─────────
#
# The continuous chain's hop-provider resolver: a project-scoped "document type -> provider"
# map the chain consults at each step boundary. An empty map reproduces today's
# single-provider behavior (every doc type resolves to the effective default), so the
# feature is additive and fully backward-compatible (backward compatibility).

def _norm_doctype(code: Optional[str]) -> str:
    return (code or "").strip().upper()


def validate_doctype_assignments(
    project_id: str, assignments: Optional[list[dict]],
) -> list[dict]:
    """Collect ALL assignment errors (no early stop), mirroring validate_settings.

    A valid assignment names a non-empty doc_type (unique in the payload) and a provider_id
    that is in this project's EFFECTIVE enabled chain — the same set the run engine can
    actually launch, so the UI cannot pin a provider a hop could never use.
    """
    errors: list[dict] = []
    if not assignments:
        return errors
    if len(assignments) > DOCTYPE_ASSIGN_MAX:
        errors.append({"field": "assignments", "reason": "too_many"})

    enabled_ids = {p["id"] for p in (_effective_view().get("providers") or [])}
    seen: set[str] = set()
    for index, a in enumerate(assignments):
        doc_type = _norm_doctype(a.get("doc_type"))
        if doc_type == "":
            errors.append({"index": index, "field": "doc_type", "reason": "required"})
        elif len(doc_type) > DOCTYPE_CODE_MAX:
            errors.append({"index": index, "field": "doc_type", "reason": "too_long"})
        elif doc_type in seen:
            errors.append({"index": index, "field": "doc_type", "reason": "duplicate_doc_type"})
        else:
            seen.add(doc_type)

        provider_id = (a.get("provider_id") or "").strip()
        if provider_id == "":
            errors.append({"index": index, "field": "provider_id", "reason": "required"})
        elif provider_id not in enabled_ids:
            # Not in the effective enabled chain (disabled, deleted, or foreign scope).
            errors.append({"index": index, "field": "provider_id", "reason": "unknown_provider"})
    return errors


def _doctype_view(project_id: str) -> dict:
    """Serialized assignment map + the effective provider list the UI renders options from."""
    effective = _effective_view()
    return {
        "ok": True,
        "project": project_id,
        "assignments": [
            {"doc_type": r["doc_type"], "provider_id": r["provider_id"]}
            for r in _doctype_db.list_for_project(project_id)
        ],
        "providers": [
            {"id": p["id"], "name": p["name"], "exec_type": p["exec_type"], "kind": p["kind"], "capabilities": p["capabilities"]}
            for p in (effective.get("providers") or [])
        ],
        "default_provider_id": effective.get("default_provider_id"),
    }


def get_doctype_providers(project_id: str) -> dict:
    """Current assignment map for a project (404 via LookupError if the project is unknown)."""
    _require_project(project_id)
    return _doctype_view(project_id)


def save_doctype_providers(
    project_id: str,
    assignments: Optional[list[dict]],
    updated_by: Optional[str] = None,
) -> dict:
    """Full-replace the project's assignment map. Raises AiSettingsValidationError (422)
    on any invalid row; an empty/None list clears the map."""
    _require_project(project_id)
    errors = validate_doctype_assignments(project_id, assignments)
    if errors:
        raise AiSettingsValidationError(errors)
    rows = [
        {"doc_type": _norm_doctype(a.get("doc_type")), "provider_id": (a.get("provider_id") or "").strip()}
        for a in (assignments or [])
    ]
    _doctype_db.replace_for_project(project_id, rows)
    return _doctype_view(project_id)


def resolve_doctype_provider(project_id: str, doc_type: str) -> Optional[str]:
    """The hop provider decider: the provider_id assigned to *doc_type*, or None
    when there is no rule OR the assigned provider is not in the effective enabled chain.

    None means "use the default/fallback" — so an unmapped type, a disabled assignment, or
    any lookup hiccup all degrade to today's behavior. Never raises: a resolution failure in
    the continuous hot path must not stall an otherwise-healthy chain (fallback)."""
    normalized = _norm_doctype(doc_type)
    if not normalized:
        return None
    try:
        provider_id = _doctype_db.get_provider_for_type(project_id, normalized)
        if not provider_id:
            return None
        chain = _effective_view().get("providers") or []
        if any(p.get("id") == provider_id for p in chain):
            return provider_id
    except Exception:  # noqa: BLE001 — degrade to default, never break the hop
        return None
    return None
