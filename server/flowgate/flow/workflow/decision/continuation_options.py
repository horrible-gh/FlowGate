"""Continuous-run options of the workflow decision service: the provider view of a sequence row,
the per-step auto-approve and review selections of a continuous run, and their validation."""
from __future__ import annotations

from typing import Optional

from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.workspace.document.core.constants import INSTRUCTION_AUTO_TYPES
from flowgate.ai.providers import execution_policy as ai_execution_policy_service
from flowgate.flow.workflow.decision.service import (
    REVIEW_SERVER_ASSEMBLED_TYPES,
    _log,
    has_work_plan_instruction_document,
    is_auto_handled_step,
)


def provider_view_of(project_id: Optional[str]) -> dict:
    """Read the active provider view once; unreadable is distinct from an empty view."""
    if not project_id:
        return {"readable": False, "providers": {}}
    try:
        from flowgate.account.settings.ai import service as ai_settings_service

        effective = ai_settings_service.resolve_effective(project_id) or {}
        providers = {
            str(row.get("id")): row
            for row in (effective.get("providers") or [])
            if row.get("id")
        }
        # a step may name a user's own runnable AI; it is registered
        # (name shown, reviewer accepted) and the hop's start_run checks the requester owns it.
        try:
            personal = ai_settings_service.personal_runnable_names()
        except Exception:  # noqa: BLE001 — the system view stays readable on its own
            _log.warning("workflow sequence personal AI view failed for %s", project_id, exc_info=True)
            personal = {}
        for pid, name in personal.items():
            providers.setdefault(str(pid), {"id": pid, "name": name, "owner_scope": "user"})
        return {"readable": True, "providers": providers}
    except Exception:  # noqa: BLE001 — a transient settings failure must not mark rows unavailable
        _log.warning("workflow sequence provider view failed for %s", project_id, exc_info=True)
        return {"readable": False, "providers": {}}


def resolve_row_provider(
    provider_id: Optional[str], snapshot_name: Optional[str], view: dict
) -> dict:
    """Resolve the shared GET/pour response contract for one stored provider pair."""
    if not provider_id:
        return {
            "provider_id": None,
            "provider_display_name": None,
            "provider_registered": None,
        }
    current = (view.get("providers") or {}).get(provider_id)
    if current is not None:
        display_name = current.get("name") or snapshot_name or provider_id
        registered: Optional[bool] = True
    else:
        display_name = snapshot_name or provider_id
        registered = False if view.get("readable") is True else None
    return {
        "provider_id": provider_id,
        "provider_display_name": display_name,
        "provider_registered": registered,
    }


# ── Per-item_seq N/T auto-approve selection ──────────────────
# ai_direct normally hands EVERY N/T instruction head to the AI worker to author itself.
# This lets the user pick individual N/T STEP INSTANCES (item_seq, not type) that the
# server should still auto-generate + auto-approve, exactly like auto_approved does for
# that one step — the rest of the ai_direct chain is unaffected. TS is never eligible
# (it is excluded from INSTRUCTION_AUTO_TYPES entirely — its content is the AI's own
# deliverable, the requirement).

def normalize_continuation_auto_approve_item_seqs(raw: Optional[list]) -> list[int]:
    """Positive ints only, de-duplicated, ascending (§2). Empty/None -> [] ("no selection").

    Raises ValueError("invalid_auto_approve_item_seq_type:<repr>") for a non-integer or a
    non-positive value — the 422 case §2 calls out ("not an integer, or zero or less").
    """
    if not raw:
        return []
    seen: set[int] = set()
    for value in raw:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"invalid_auto_approve_item_seq_type:{value!r}")
        if value <= 0:
            raise ValueError(f"invalid_auto_approve_item_seq_type:{value!r}")
        seen.add(value)
    return sorted(seen)


def validate_continuation_auto_approve_item_seqs(
    item_seqs: list[int],
    doc_id: str,
    target_seq: Optional[int],
    *,
    reject_already_done: bool = True,
) -> None:
    """422-worthy semantic validation against doc_id's decided sequence (§2 validation).

    Rejects (ValueError, message prefix distinguishes the reason):
      - an item_seq that does not exist in the sequence at all
      - an item_seq whose type is not N or T (TS/NR/TR/TSR/AC/...)
      - an item_seq beyond ``target_seq`` (the chain's own stop point)
      - an item_seq whose step already finished (status == 'done')

    ``reject_already_done=False`` (the internal reuse path — advance_workflow calls back
    into this on every hop of an ONGOING chain) skips the last check: an item_seq the set
    named at selection time is expected to read back as 'done' once the server has already
    auto-completed it earlier in the same run, and that must not retroactively invalidate
    the rest of the chain. The true "already done at selection time" 422 is enforced by the
    route layer, which calls this with the default (True) on every fresh client request.
    """
    if not item_seqs:
        return
    seq = db_wfseq.get_sequence_for_member_doc(doc_id)
    items = db_wfseq.get_sequence_items(seq["id"]) if seq is not None else []
    by_seq = {item.get("item_seq"): item for item in items}
    for item_seq in item_seqs:
        item = by_seq.get(item_seq)
        if item is None:
            raise ValueError(f"unknown_auto_approve_item_seq:{item_seq}")
        if (item.get("type") or "").upper() not in INSTRUCTION_AUTO_TYPES:
            raise ValueError(f"ineligible_auto_approve_item_seq:{item_seq}")
        if target_seq is not None and item_seq > target_seq:
            raise ValueError(f"out_of_range_auto_approve_item_seq:{item_seq}")
        if reject_already_done and item.get("status") == "done":
            raise ValueError(f"already_done_auto_approve_item_seq:{item_seq}")


def _review_item_seq_key(key) -> int:
    """A map key is an item_seq: a positive int, or its decimal string ("4" and 4 both).

    Rejects a work-plan step key ("TR#1") and anything <= 0 — the same "both spellings
    accepted" rule _resolve_continuation_hop_override already applies when READING these
    maps, enforced once here at the door.
    """
    if isinstance(key, bool):
        raise ValueError(
            f"invalid_review_item_seq_key:{key!r} — key must be a positive item_seq")
    if isinstance(key, int):
        value = key
    elif isinstance(key, str):
        try:
            value = int(key.strip(), 10)
        except (TypeError, ValueError):
            raise ValueError(
                f"invalid_review_item_seq_key:{key!r} — key must be a positive item_seq")
    else:
        raise ValueError(
            f"invalid_review_item_seq_key:{key!r} — key must be a positive item_seq")
    if value <= 0:
        raise ValueError(
            f"invalid_review_item_seq_key:{key!r} — key must be a positive item_seq")
    return value


def normalize_continuation_review_count_overrides(raw, user_id=None) -> Optional[dict]:
    """normalization rules 1·2·4 for the per-step review COUNT map.

    Keys unify to strings and explicit 0 is preserved. Absence means "use the durable
    sequence baseline"; 0 means "disable review for this run", so collapsing them would
    resurrect a non-zero WorkPlan baseline. An empty result folds to None.

    bool is rejected explicitly for the same reason
    normalize_continuation_auto_approve_item_seqs rejects it: in Python ``True == 1``, so an
    unguarded ``true`` would sail through as "review once" — a value nobody asked for.
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(
            f"invalid_review_count_map:{raw!r} — must be an object keyed by item_seq")
    normalized: dict[str, int] = {}
    choices = ai_execution_policy_service.repeat_count_choices(allow_zero=True, user_id=user_id)
    for key, value in raw.items():
        item_seq = _review_item_seq_key(key)
        if isinstance(value, bool) or not isinstance(value, int) or value not in choices:
            raise ValueError(
                f"invalid_review_count_value:{value!r} — must be one of "
                f"{', '.join(str(v) for v in choices)}")
        normalized[str(item_seq)] = value
    return normalized or None


# Run-level reviewer default. A workflow_decide start has no item_seq yet, so the reviewer the
# person picked rides under this key and resolve_reviewer applies it to every step of the
# freshly decided sequence that has no reviewer of its own.
REVIEWER_DEFAULT_KEY = "*"


def normalize_continuation_reviewer_overrides(
    raw, review_count_overrides: Optional[dict] = None, *, allow_default: bool = False
) -> Optional[dict]:
    """normalization rules 1·3·4 for the per-step REVIEWER map.

    Values are validated independently of the runtime count map. A reviewer-only override
    is meaningful when the sequence baseline enables review, so it must survive even when the
    request omits a count. A count=0 override simply makes the reviewer dormant for this run.
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(
            f"invalid_reviewer_map:{raw!r} — must be an object keyed by item_seq")
    normalized: dict[str, str] = {}
    for key, value in raw.items():
        is_default = allow_default and key == REVIEWER_DEFAULT_KEY
        item_seq = None if is_default else _review_item_seq_key(key)
        if isinstance(value, bool) or not isinstance(value, str) or not value.strip():
            raise ValueError(f"invalid_reviewer_provider_id:{value!r}")
        normalized[REVIEWER_DEFAULT_KEY if is_default else str(item_seq)] = value.strip()
    return normalized or None


def validate_continuation_review_item_seqs(
    review_count_overrides: Optional[dict],
    doc_id: str,
    target_seq: Optional[int],
    *,
    instruction_mode: Optional[str] = None,
    auto_approve_item_seqs: Optional[list] = None,
    reject_already_done: bool = True,
) -> None:
    """422-worthy semantic validation against doc_id's decided sequence (failure scenarios).

    Rejects, in ascending item_seq order, stopping at the FIRST violation:
      - a step that has no worker output to review — absent from the sequence, a server
        auto-handled N/T under the request's own mode, or a server-assembled TSR
        (``ineligible_review_item_seq``)
      - a step beyond ``target_seq`` (``out_of_range_review_item_seq``)
      - a step that already finished (``already_done_review_item_seq``)

    Eligibility reads the REQUEST's ``instruction_mode`` + ``auto_approve_item_seqs``
    through is_auto_handled_step, so the same map is valid under ai_direct and invalid
    under auto_approved — that difference is the point, not a bug.

    ``reject_already_done=False`` mirrors validate_continuation_auto_approve_item_seqs: an
    ONGOING chain re-reading its own selection must not be invalidated by the steps it has
    already finished itself. Only a fresh client request runs with the default (True).
    """
    if not review_count_overrides:
        return
    seq = db_wfseq.get_sequence_for_member_doc(doc_id)
    items = db_wfseq.get_sequence_items(seq["id"]) if seq is not None else []
    by_seq = {item.get("item_seq"): item for item in items}
    for item_seq in sorted(int(key) for key in review_count_overrides):
        item = by_seq.get(item_seq)
        if item is None:
            raise ValueError(
                f"ineligible_review_item_seq:{item_seq} — this step has no worker output to review")
        item_type = (item.get("type") or "").upper()
        if item_type in REVIEW_SERVER_ASSEMBLED_TYPES or is_auto_handled_step(
            head_type=item_type,
            item_seq=item_seq,
            instruction_mode=instruction_mode,
            auto_approve_item_seqs=auto_approve_item_seqs,
            source_doc_id=item.get("source_doc_id"),
            has_instruction_document=has_work_plan_instruction_document(item),
        ):
            raise ValueError(
                f"ineligible_review_item_seq:{item_seq} — this step has no worker output to review")
        if target_seq is not None and item_seq > target_seq:
            raise ValueError(
                f"out_of_range_review_item_seq:{item_seq} — beyond continuation_target_seq "
                f"{target_seq}")
        if reject_already_done and item.get("status") == "done":
            raise ValueError(
                f"already_done_review_item_seq:{item_seq} — pick a remaining step")


def unavailable_reviewer_provider_ids(
    project_id: Optional[str], reviewer_overrides: Optional[dict]
) -> list[str]:
    """Reviewer ids the project's effective chain does not contain (reviewer_unavailable).

    A NEW request fails visibly on these instead of silently switching reviewer: the user
    picked a reviewer to get their output read by SOMEONE ELSE, and a quiet substitution can
    land on self-review — a result nobody ordered. Resume is deliberately the opposite
    (resolve_reviewer drops the dead pick and keeps reviewing); a chain a person
    parked must never become an un-resumable card.

    An unreadable provider view yields [] — a transient settings failure must not turn a
    valid start into a 422 (same fail-open stance as provider_view_of's callers).
    """
    if not reviewer_overrides:
        return []
    view = provider_view_of(project_id)
    if not view.get("readable"):
        return []
    known = view.get("providers") or {}
    missing: list[str] = []
    for provider_id in reviewer_overrides.values():
        if provider_id not in known and provider_id not in missing:
            missing.append(provider_id)
    return missing


# ── Continuous-work "run to the end" sentinel ────────────────────
# A continuous run started BEFORE the workflow is decided ("starting from the workflow decision") cannot name
# a concrete target item_seq — the sequence does not exist yet. The workflow_decide token
# carries this sentinel as its continuation_target_seq; once the decision is saved the
# sentinel is resolved to the last item_seq of the freshly-decided sequence and a normal
# continuation chain (concrete target) takes over from the first step. Negative so it can
# never collide with a real item_seq (which start at 1).
CONTINUATION_TO_END = -1
