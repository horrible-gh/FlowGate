"""Provider lookups of a project and the provider summaries of a work plan body."""
from __future__ import annotations

from typing import Any, Optional


def _effective_chain(project_id: Optional[str]) -> dict:
    """The project's run chain; an empty chain when unreadable — plan creation must not die."""
    if not project_id:
        return {}
    try:
        from flowgate.account.settings.ai import service as ai_settings_service

        return ai_settings_service.resolve_effective(project_id) or {}
    except Exception:  # noqa: BLE001 — an unreadable provider list is not a failure here
        return {}


def _registered_providers(project_id: Optional[str]) -> list[dict]:
    """The providers currently registered in this project; an empty list when unreadable."""
    return [
        provider for provider in (_effective_chain(project_id).get("providers") or [])
        if provider.get("id")
    ]


def _registered_provider_ids(project_id: Optional[str]) -> set[str]:
    """("each provider should be changeable from the full provider list").

    What a human may pick by hand is not the provider_candidates frozen into the plan but
    "candidates ∪ providers currently registered in this project". provider_candidates keeps
    only its original role (the AI-delegation range plus a display-name snapshot) — a split of roles, not a removal.

    With an unknown project_id or unreadable settings the set is empty and the rule narrows
    back to the old one (candidates only). Unreadable settings never loosen a save.
    """
    return {str(provider["id"]) for provider in _registered_providers(project_id)}


def _assigned_provider(project_id: Optional[str], type_code: str) -> Optional[str]:
    """The provider the per-doc-type assignment table sets for this type, or None."""
    if not project_id:
        return None
    try:
        from flowgate.account.settings.ai import service as ai_settings_service

        return ai_settings_service.resolve_doctype_provider(project_id, type_code)
    except Exception:  # noqa: BLE001 — degrade to the plan default
        return None


def _used_provider_ids(body: dict) -> list[str]:
    """Provider ids the body actually uses — the default first, then step order, deduplicated."""
    used: list[str] = []
    seen: set[str] = set()
    candidates = [(body.get("defaults") or {}).get("provider_id")]
    candidates += [step.get("provider_id") for step in (body.get("steps") or [])]
    for provider_id in candidates:
        if not isinstance(provider_id, str) or not provider_id or provider_id in seen:
            continue
        seen.add(provider_id)
        used.append(provider_id)
    return used


def provider_status(body: dict, providers: Optional[list[dict]] = None) -> list[dict]:
    """is each candidate still registered, and did its name change.

    a step provider may now sit outside the candidates — merely registered
    in this project. The editor asks this list whether a provider "is still registered", so an
    id the body actually uses gets a row even when it is not a candidate. Without that, a
    perfectly registered provider gets labelled "unavailable provider". A non-candidate row has
    no snapshot name (none was ever frozen), so name_changed is always false for it.
    """
    current = {p["id"]: p.get("name") for p in (providers or [])}

    def row(provider_id: Any, snapshot_name: Any) -> dict:
        registered = provider_id in current
        current_name = current.get(provider_id)
        return {
            "provider_id": provider_id,
            "registered": registered,
            "current_name": current_name,
            "snapshot_name": snapshot_name,
            "name_changed": bool(registered and snapshot_name and current_name != snapshot_name),
        }

    status = []
    seen: set[Any] = set()
    for entry in body.get("provider_candidates") or []:
        provider_id = entry.get("provider_id")
        seen.add(provider_id)
        status.append(row(provider_id, entry.get("display_name")))
    for provider_id in _used_provider_ids(body):
        if provider_id in seen:
            continue
        seen.add(provider_id)
        status.append(row(provider_id, None))
    return status


def provider_group_label(provider: dict) -> str:
    """"Claude · CLI" from the effective-settings row (kind + exec_type)."""
    kind = str(provider.get("kind") or "").strip()
    exec_type = str(provider.get("exec_type") or "").strip()
    if kind and exec_type:
        return f"{kind.capitalize()} · {exec_type.upper()}"
    return kind.capitalize() or exec_type.upper() or ""


def snapshot_candidates(provider_ids: list[str], providers: list[dict]) -> list[dict]:
    """Freeze display names at the moment of choosing (DS0006 §7)."""
    by_id = {p["id"]: p for p in providers}
    snapshots = []
    for provider_id in provider_ids:
        provider = by_id.get(provider_id)
        snapshots.append({
            "provider_id": provider_id,
            "display_name": (provider or {}).get("name"),
            "group_label": provider_group_label(provider or {}),
        })
    return snapshots
