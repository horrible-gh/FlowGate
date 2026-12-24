"""Registering a CLI or API command as an AI provider of the system.

Shared by ``seed_ai_provider.py`` (the installers) and the start of the server. Nothing here prints:
the caller gets a ``Registration`` and says it in its own words. ``svc`` is
``flowgate.account.settings.ai.service``, passed in because importing it opens the database.
"""
from __future__ import annotations

from typing import NamedTuple

# Friendly labels. Kinds not listed fall back to the kind itself.
KIND_LABELS = {
    "claude": "Claude Code",
    "codex":  "Codex",
    "copilot": "GitHub Copilot",
    "gemini": "Gemini",
    "openai": "OpenAI",
    "custom": "Custom",
}


class Registration(NamedTuple):
    """Exactly one field is filled: the new row, the row that made it unnecessary, or why it was refused."""
    saved: "dict | None" = None
    duplicate: "dict | None" = None
    errors: tuple = ()


def default_cli_command(svc, kind: str) -> str:
    """The catalog example for this kind on THIS host OS ("nt" / "posix")."""
    from flowgate.delivery.verify.runs import command as tcs
    return svc._CLI_COMMAND_EXAMPLES.get(kind, {}).get(tcs.current_os(), "")


def default_name(svc, exec_type: str, kind: str, taken: set[str]) -> str:
    """A unique display name: names are unique per scope."""
    base = f"{KIND_LABELS.get(kind, kind)} ({exec_type.upper()})"
    name, n = base, 2
    while name.lower() in taken:
        name, n = f"{base} {n}", n + 1
    return name[:svc.NAME_MAX]


def find_duplicate(existing: list[dict], row: dict) -> "dict | None":
    """An already-registered provider that would make this one a no-op.

    Same exec_type + kind, and the same command (CLI) or the same model (API). Name is
    deliberately not part of the match: renaming a provider must not make the installer
    seed a second copy of it.
    """
    for p in existing:
        if p.get("exec_type") != row["exec_type"] or p.get("kind") != row["kind"]:
            continue
        if row["exec_type"] == "cli":
            if (p.get("cli_command") or "").strip() == row["cli_command"].strip():
                return p
        else:
            if (p.get("api_model") or "").strip() == (row.get("api_model") or "").strip():
                return p
    return None


def register(svc, row: dict) -> Registration:
    """Append ``row`` to the GLOBAL provider chain, unless the same provider is there already.

    The whole list is re-submitted because save_system_settings() is a full replace.
    Existing rows go back verbatim; their api_key is preserved because an absent
    ``api_key`` key means "keep" in the merge rules, and the views we read back never
    carry the raw secret.
    """
    current = svc.get_system_settings(include_catalog=False)
    existing = current["providers"]

    duplicate = find_duplicate(existing, row)
    if duplicate is not None:
        return Registration(duplicate=duplicate)

    row = dict(row)
    row["name"] = row.get("name") or default_name(
        svc, row["exec_type"], row["kind"], {p["name"].lower() for p in existing},
    )
    try:
        saved = svc.save_system_settings(
            providers=existing + [row],
            default_provider_id=current.get("default_provider_id"),
            default_provider_index=None,
            updated_by=None,            # refers to a user, and no user did this
        )
    except svc.AiSettingsValidationError as exc:
        return Registration(errors=tuple(exc.errors))

    # save_system_settings returns the whole chain; ours is the one we appended.
    return Registration(saved=saved["providers"][-1])
