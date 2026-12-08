"""Work plan bodies built on the validator and loader of ``service``: automatic plan, previous body, fill request."""
from __future__ import annotations

from pathlib import Path
from typing import Iterable, Optional

from flowgate.ai.prompt import terminal_prompt
from flowgate.workspace.document.core.constants import (
    WORK_PLAN_TYPE,
)
from flowgate.flow.workplan.plan.plan_canonical import plan_path_for_doc
from flowgate.flow.workplan.plan.plan_errors import (
    WorkPlanUnreadable, WorkPlanValidationError, _is_retired_type,
)
from flowgate.flow.workplan.plan.plan_providers import (
    _assigned_provider, _effective_chain, snapshot_candidates,
)
from flowgate.flow.workplan.plan.plan_types import (
    empty_recovery_body, initial_body, list_countable_types, workflow_type_counts,
)
from flowgate.flow.workplan.plan.service import load_body, validate


def auto_plan_body(
    project_id: Optional[str] = None,
    workflow_items: Optional[Iterable[dict]] = None,
) -> dict:
    """The first body of a work plan that skipped the create dialog — it opens already filled.

    Quantities come from the workflow sequence; provider candidates, defaults and per-type
    assignments from project settings. Nothing is invented, since no human chose it: a type
    absent from the sequence stays 0 for the editor to raise, and a project with no providers is left unassigned.
    """
    counts = workflow_type_counts(workflow_items)
    ordered = [entry["code"] for entry in list_countable_types(project_id)]
    # F99-5: a retired T2 (→ TR2) slot of the sequence is not carried into a new plan.
    quantities = {code: (0 if _is_retired_type(code) else counts.get(code, 0)) for code in ordered}

    chain = _effective_chain(project_id)
    providers = [p for p in (chain.get("providers") or []) if p.get("id")]
    provider_ids = [p["id"] for p in providers]
    default_provider_id = chain.get("default_provider_id")
    if default_provider_id not in provider_ids:
        default_provider_id = provider_ids[0] if provider_ids else None

    type_providers: dict[str, str] = {}
    for code in ordered:
        if quantities.get(code, 0) <= 0:
            continue
        assigned = _assigned_provider(project_id, code)
        if assigned in provider_ids:
            type_providers[code] = assigned

    body = initial_body(
        ordered,
        snapshot_candidates(provider_ids, providers),
        project_id,
        quantities=quantities,
        defaults={"provider_id": default_provider_id, "note": ""},
        type_providers=type_providers,
    )
    try:
        return validate(body, project_id=project_id, action="create")
    except WorkPlanValidationError:
        # A table with nothing decided beats no plan at all. Not leaving behind an unopenable
        # file is the entire reason this function exists.
        return empty_recovery_body(project_id)


def load_previous_body(doc: Optional[dict]) -> Optional[dict]:
    """The body a save is about to replace, or None when there is nothing readable.

    the card-id save checks compare against this. A missing or
    unreadable file has no cards to protect, so the checks fall back to creation rules.
    """
    if not doc:
        return None
    try:
        path = Path(str(plan_path_for_doc(doc)))
    except Exception:  # noqa: BLE001 — a path that cannot be resolved has no body behind it
        return None
    if not path.is_file():
        return None
    try:
        return load_body(path, project_id=doc.get("project_id"), doc_id=doc.get("doc_id"))
    except WorkPlanUnreadable:
        return None


def request_work_plan_fill(
    doc_id: str,
    issued_to: str,
    api_base_url: str,
    scope: dict,
    locale: str = "ko",
    ai_run_id: Optional[str] = None,
) -> dict:
    """Issue an edit token and bounded canonical-JSON prompt for a WP document."""
    from flowgate.workspace.document.repository import documents as db_documents
    from flowgate.ai.prompt.mention import service as mention_service
    from flowgate.account.identity.tokens import service as token_service
    from flowgate.infra.storage import paths as storage_paths

    doc = db_documents.get_by_id(doc_id)
    if doc is None:
        raise LookupError(f"doc_not_found:{doc_id}")
    if str(doc.get("type_code") or "").upper() != WORK_PLAN_TYPE:
        raise ValueError(f"work_plan_required:{doc_id}")
    group_id = doc.get("group_id")
    if not group_id:
        raise ValueError(f"group_not_found:{doc_id}")
    stored = str(doc.get("file_path") or "").strip()
    path = storage_paths.resolve_storage_path(
        stored, doc.get("project_id"), branch=(doc.get("branch") or "main")
    )
    if path is None:
        raise ValueError(f"work_plan_body_not_found:{doc_id}")
    body = load_body(
        path,
        project_id=doc.get("project_id"),
        doc_id=doc.get("doc_id"),
    )
    issued = token_service.issue(
        project=doc.get("project_id") or "",
        group_id=group_id,
        action_scope="edit",
        doc_ref=doc_id,
        issued_to=issued_to,
        ai_run_id=ai_run_id,
    )
    mention = mention_service.build_work_plan_fill_mention(
        token_rec={
            "project": doc.get("project_id") or "",
            "group_id": group_id,
            "scratch_dir": issued["scratch_dir"],
        },
        target_doc=doc,
        body=body,
        scope=scope,
        api_base_url=api_base_url,
        raw_token=issued["raw_token"],
        locale=locale,
    )
    return {
        "raw_token": issued["raw_token"],
        "token_id": issued["token_id"],
        "expires_at": issued["expires_at"],
        "scratch_dir": issued["scratch_dir"],
        "mention": terminal_prompt.finalize(mention),
    }
