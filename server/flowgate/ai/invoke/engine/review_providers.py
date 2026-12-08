"""Reviewer, step-executor and question-responder resolution for the review gate:
the effective provider chain, the per-item policy stored on a work sequence, review
counts and round limits.
"""

from __future__ import annotations

from typing import Optional

from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.ai.providers import execution_policy as ai_execution_policy_service
from flowgate.account.settings.ai import service as ai_settings_service
from flowgate.ai.invoke.engine import oracle

from flowgate.ai.invoke.engine.runtime import (
    REVIEW_COUNT_DEFAULT,
    REVIEW_ROUNDS_NO_LIMIT,
    logger,
)
from flowgate.ai.invoke.engine.oracle import map_lookup as _map_lookup


# ── the review gate ───────────────────────────────────────────────────────────
#
# Three entry points call resolve_review_gate and they all get the same answer, because the
# answer is DERIVED, never stored (§2.1/§2.3):
#   1. the inbox self-chain boundary (_continuation_self_chain) — "is this slot reviewed?"
#   2. the engine hop settlement (_maybe_auto_resume_hop) — "review / rework / approve / stop?"
#   3. the human resume (resume_chain) — the same question after a restart, with no memory
#
# invariant R1: a step whose review count is not 0 never advances with
# a reviewer's complaint left unanswered. It passed, or every round it was given was reviewed
# AND reworked, or the chain stopped. There is no fourth path.
# The earlier form of R1 — "never advances without a `pass`" — ended a spent budget by parking
# the chain, which left the LAST round's findings recorded and never fixed. That is exactly
# what the earlier implementation refused ("two reviews with findings must naturally yield two reworks"), so a finite count is now a
# budget of review+rework PAIRS: N reviews, rework after each finding, then the next step after the final rework.

def _enabled_provider_chain(project_id: Optional[str]) -> list[dict]:
    """The project's effective provider chain, or [] when it cannot be read."""
    if not project_id:
        return []
    try:
        return (ai_settings_service.resolve_effective(project_id) or {}).get("providers") or []
    except Exception:  # noqa: BLE001 — start_run re-resolves and reports the real failure
        logger.warning("review gate provider chain lookup failed for %s", project_id,
                       exc_info=True)
        return []


def _provider_enabled(project_id: Optional[str], provider_id: Optional[str]) -> bool:
    """An explicit pick that can still run. the earlier change the discussion: a user's own runnable AI
    counts too -- the hop's start_run (requester = issued_to) refuses it unless the requester
    owns it, so it is never silently replaced by the project default here."""
    if not provider_id or not project_id:
        return False
    try:
        return ai_settings_service.provider_selectable_any_owner(project_id, provider_id)
    except Exception:  # noqa: BLE001 — start_run re-resolves and reports the real failure
        logger.warning("review gate provider check failed for %s", project_id, exc_info=True)
        return False


def _first_enabled_provider_id(project_id: Optional[str]) -> Optional[str]:
    """The project default — first entry of the effective chain."""
    chain = _enabled_provider_chain(project_id)
    return chain[0].get("id") if chain else None


def _provider_name_of(project_id: Optional[str], provider_id: Optional[str]) -> Optional[str]:
    """Display name for a resolved provider id; the id itself when the name is unknown."""
    if not provider_id:
        return None
    for provider in _enabled_provider_chain(project_id):
        if provider.get("id") == provider_id:
            return provider.get("name") or provider_id
    from flowgate.ai.providers.repository import ai_providers
    return ai_providers.get_name_any(provider_id) or provider_id


def _map_contains(mapping: Optional[dict], item_seq: Optional[int]) -> bool:
    if not isinstance(mapping, dict) or item_seq is None:
        return False
    return item_seq in mapping or str(item_seq) in mapping


def normalize_review_count(raw) -> int:
    """Normalize a raw stored ``review_count`` value into a valid budget.

    The single source of truth for "is this step reviewed at all" — used by the sequence
    baseline lookup below AND by the WP pre-gate materializer (the earlier implementation human
    rejection): review necessity is this normalized count being non-zero, never
    ``reviewer_provider_id`` presence. A row can validly carry ``review_count > 0`` with
    ``reviewer_provider_id = null`` — "use the project default reviewer" — which
    :func:`resolve_reviewer` already honours by falling back to the project default.
    """
    choices = ai_execution_policy_service.stored_repeat_count_choices(allow_zero=True)
    if isinstance(raw, bool) or not isinstance(raw, int) or raw not in choices:
        return REVIEW_COUNT_DEFAULT
    return raw


def _stored_review_policy_for_item_seq(
    doc_ref: Optional[str], item_seq: Optional[int],
) -> tuple[int, Optional[str]]:
    """Return the durable sequence baseline; malformed legacy values degrade safely."""
    if not doc_ref or item_seq is None:
        return REVIEW_COUNT_DEFAULT, None
    try:
        seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
        if seq is None:
            return REVIEW_COUNT_DEFAULT, None
        row = next((
            item for item in (db_wfseq.get_sequence_items(seq["id"]) or [])
            if item.get("item_seq") == item_seq
        ), None)
        if row is None:
            return REVIEW_COUNT_DEFAULT, None
        return normalize_review_count(row.get("review_count")), row.get("reviewer_provider_id")
    except Exception:  # noqa: BLE001 — a damaged baseline must not stall a running chain
        logger.warning("review gate sequence baseline lookup failed for %s", doc_ref,
                       exc_info=True)
        return REVIEW_COUNT_DEFAULT, None


def resolve_review_count(
    review_count_overrides: Optional[dict],
    item_seq: Optional[int],
    doc_ref: Optional[str] = None,
) -> int:
    """Resolve runtime explicit override (including 0), then sequence baseline, then 0."""
    if _map_contains(review_count_overrides, item_seq):
        raw = _map_lookup(review_count_overrides, item_seq)
    else:
        raw, _reviewer = _stored_review_policy_for_item_seq(doc_ref, item_seq)
    if isinstance(raw, bool) or not isinstance(raw, int):
        return REVIEW_COUNT_DEFAULT
    if raw not in ai_execution_policy_service.stored_repeat_count_choices(allow_zero=True):
        logger.warning("review gate: ignoring out-of-range review count %r for item_seq %s",
                       raw, item_seq)
        return REVIEW_COUNT_DEFAULT
    return raw


def resolve_round_limit(count: int) -> int:
    """How many review+rework rounds this step gets; REVIEW_ROUNDS_NO_LIMIT = no ceiling.

    -1 is the user asking for "until it passes", and it is taken literally (the earlier implementation
    rejection): there is no round number at which the chain gives up and calls a human.
    Only a `pass`, a `hold`, or a loop breaker ends it.
    """
    return oracle.resolve_round_limit(count, REVIEW_ROUNDS_NO_LIMIT)


def review_rounds_remain(rounds_used: int, limit: int) -> bool:
    """Is another review round allowed? An unbounded budget always says yes."""
    return oracle.review_rounds_remain(rounds_used, limit, REVIEW_ROUNDS_NO_LIMIT)


def resolve_reviewer(
    reviewer_overrides: Optional[dict],
    item_seq: Optional[int],
    project_id: Optional[str],
    doc_ref: Optional[str] = None,
) -> Optional[str]:
    """Resolve runtime reviewer, then sequence baseline, then project default."""
    if _map_contains(reviewer_overrides, item_seq):
        provider_id = _map_lookup(reviewer_overrides, item_seq)
    elif isinstance(reviewer_overrides, dict) and reviewer_overrides.get("*"):
        # Run-level default a workflow_decide start carried before any item_seq existed.
        provider_id = reviewer_overrides["*"]
    else:
        _count, provider_id = _stored_review_policy_for_item_seq(doc_ref, item_seq)
    if provider_id and _provider_enabled(project_id, provider_id):
        return provider_id
    if provider_id:
        logger.warning(
            "review gate: reviewer %s is no longer enabled for %s — "
            "falling back to the project default reviewer for item_seq %s",
            provider_id, project_id, item_seq,
        )
    return _first_enabled_provider_id(project_id)


def _stored_provider_for_item_seq(doc_ref: Optional[str], item_seq: Optional[int]) -> Optional[str]:
    """The provider persisted on that sequence row, if any."""
    if not doc_ref or item_seq is None:
        return None
    try:
        seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
        if seq is None:
            return None
        for row in db_wfseq.get_sequence_items(seq["id"]) or []:
            if row.get("item_seq") == item_seq:
                return row.get("provider_id")
    except Exception:  # noqa: BLE001 — a stored preference must never stall a hop
        logger.warning("review gate stored provider lookup failed for %s", doc_ref, exc_info=True)
    return None


def resolve_step_executor(
    bundle: dict, item_seq: Optional[int], project_id: Optional[str], doc_ref: Optional[str]
) -> Optional[str]:
    """Who REWORKS this step — the step's executor, not its reviewer.

    Priority order: step override → actual work-hop executor → header/base selection →
    stored sequence assignment → project default. The rework hop is mode="single", so
    start_run's own continuous tiers never run for it — this replays the intended order
    ahead of time.

    The current request/work provider wins over the stored sequence provider regardless
    of `provider_pinned`: that flag only distinguishes an explicit user pick from an
    unpinned default elsewhere, but for rework the provider that just produced the work
    being reworked must not be quietly swapped out for whatever a sequence row happens to
    hold (the earlier implementation — this is the same regression fixed once before in 0389f567 and
    877da308 and lost again in a later merge; do not reintroduce the `provider_pinned`
    gate here).

    `base_provider_id` is the run's header/
    default selection (`continuation_base_provider_id`), NOT necessarily the provider
    that actually executed the hop being reworked — a step override or a stored sequence
    provider can win the per-hop resolution in admission.start_run while the header stays
    whatever the chain was started with. `bundle["work_executor_provider_id"]` carries the
    ACTUAL executor of the just-finished work hop (`run["provider_id"]` after any startup
    fallback — see `_actual_work_executor_provider_id` in runtime.py — NOT the pre-attempt
    `continuation_selected_provider_id` chain head, which a fallback can leave pointing at
    a provider that never ran) and must be checked ahead of `base_provider_id`, or a step
    whose real author was Opus while the header default is Sonnet silently reworks on
    Sonnet after a GPT rejection. This
    does not reopen the 0494/0508 regression above: that fix is "the CURRENT selection
    outranks a stale stored-sequence row", and `work_executor_provider_id` (when present)
    IS the current selection — a more precise one than the header default ever was,
    because it reflects the tiers admission.start_run already resolved (step override →
    force-all → stored sequence → header → doc-type) for THIS hop, not just the header. A
    reviewer's own provider never reaches this bundle field: chain._handoff_bundle /
    chain._maybe_auto_resume_hop carry it forward via `_carry_work_executor_provider_id`,
    which keys "already captured" off KEY PRESENCE, not truthiness — a captured-but-empty
    value (a pre-migration paused row, or a captured provider since deleted via the FK's
    `ON DELETE SET NULL`) is preserved as `None` here rather than getting refilled from a
    later reviewer's own run (human rejection 2026-09-21, rej_01M31D24MZB58B80): `None`
    falls straight through the `if work_executor_provider_id and ...` check below to
    `base_provider_id` → stored sequence → default, exactly like "never captured" did
    before this field existed.
    """
    provider_id = _map_lookup(bundle.get("provider_overrides"), item_seq)
    if provider_id and _provider_enabled(project_id, provider_id):
        return provider_id
    work_executor_provider_id = bundle.get("work_executor_provider_id")
    if work_executor_provider_id and _provider_enabled(project_id, work_executor_provider_id):
        return work_executor_provider_id
    base_provider_id = bundle.get("base_provider_id")
    if base_provider_id and _provider_enabled(project_id, base_provider_id):
        return base_provider_id
    stored = _stored_provider_for_item_seq(doc_ref, item_seq)
    if stored and _provider_enabled(project_id, stored):
        return stored
    return _first_enabled_provider_id(project_id)


# Provenance labels for the responder pick: stored on the item row at
# dispatch (question_items.responder_provider_source) so an answer can later be matched
# against WHY that provider was asked, not just WHICH one actually ran.
QUESTION_RESPONDER_SOURCE_REVIEWER_OVERRIDE = "reviewer_override"
QUESTION_RESPONDER_SOURCE_SEQUENCE_REVIEWER = "sequence_reviewer"
QUESTION_RESPONDER_SOURCE_HEADER = "header"
QUESTION_RESPONDER_SOURCE_DEFAULT = "default"


def question_responder_candidates(
    project_id: Optional[str],
    asker_provider_id: Optional[str],
    candidates: list[tuple[Optional[str], str]],
) -> list[tuple[str, str]]:
    """T-A3: the 0110 independent picks in order, each enabled provider once.

    This is also the bounded startup fallback chain; unknown asker provenance yields
    no candidates. Reviewer/header precedence and the enabled default order are unchanged.
    """
    if not asker_provider_id:
        return []
    chain = _enabled_provider_chain(project_id)
    enabled = {provider.get("id") for provider in chain}
    seen: set[str] = set()
    result: list[tuple[str, str]] = []
    for provider_id, source in [
        *candidates,
        *((provider.get("id"), QUESTION_RESPONDER_SOURCE_DEFAULT) for provider in chain),
    ]:
        if provider_id and provider_id != asker_provider_id and provider_id in enabled and provider_id not in seen:
            seen.add(provider_id)
            result.append((provider_id, source))
    return result


def independent_question_responder(
    project_id: Optional[str],
    asker_provider_id: Optional[str],
    candidates: list[tuple[Optional[str], str]],
) -> tuple[Optional[str], str]:
    """Pick an enabled reviewer/default distinct from the actual asker, else wait for a person."""
    picks = question_responder_candidates(project_id, asker_provider_id, candidates)
    return picks[0] if picks else (None, QUESTION_RESPONDER_SOURCE_DEFAULT)


def resolve_question_responder_with_source(
    reviewer_overrides: Optional[dict],
    item_seq: Optional[int],
    base_provider_id: Optional[str],
    project_id: Optional[str],
    doc_ref: Optional[str] = None,
    review_count_overrides: Optional[dict] = None,
    asker_provider_id: Optional[str] = None,
) -> tuple[Optional[str], str]:
    """Independent question responder: reviewer, selected default, then enabled defaults.

    Runtime reviewer overrides take precedence over the stored sequence reviewer. A
    stored reviewer applies only when the effective review count is non-zero. Every
    candidate, including the header/default selection, must differ from the question
    run's actual provider (not its requested provider or pre-fallback chain head).
    Disabled or same-provider candidates are skipped. No independent enabled provider,
    or unknown asker provenance, returns None for the caller to mark the item failed
    and leave it awaiting a human answer; it must not dispatch with provider_id=None.
    """
    candidate: Optional[str] = None
    source = QUESTION_RESPONDER_SOURCE_DEFAULT
    if _map_contains(reviewer_overrides, item_seq):
        candidate = _map_lookup(reviewer_overrides, item_seq)
        source = QUESTION_RESPONDER_SOURCE_REVIEWER_OVERRIDE
    else:
        _count, stored_reviewer = _stored_review_policy_for_item_seq(doc_ref, item_seq)
        if stored_reviewer and resolve_review_count(
            review_count_overrides, item_seq, doc_ref
        ) != 0:
            candidate = stored_reviewer
            source = QUESTION_RESPONDER_SOURCE_SEQUENCE_REVIEWER
    return independent_question_responder(project_id, asker_provider_id, [
        (candidate, source), (base_provider_id, QUESTION_RESPONDER_SOURCE_HEADER),
    ])


def resolve_question_responder(
    reviewer_overrides: Optional[dict],
    item_seq: Optional[int],
    base_provider_id: Optional[str],
    project_id: Optional[str],
    doc_ref: Optional[str] = None,
    review_count_overrides: Optional[dict] = None,
    asker_provider_id: Optional[str] = None,
) -> Optional[str]:
    """Return the independent responder id; None means automatic dispatch must stop."""
    provider_id, _source = resolve_question_responder_with_source(
        reviewer_overrides, item_seq, base_provider_id, project_id,
        doc_ref=doc_ref, review_count_overrides=review_count_overrides,
        asker_provider_id=asker_provider_id,
    )
    return provider_id
