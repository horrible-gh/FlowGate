"""The review gate (`review.py`).

Its own subsystem, as §19 says: reviewer/executor selection, the review and rework hop
launch, verdict handling, automatic rejection with the findings text, the loop breakers
that make an unbounded `-1` round budget safe, and the document-scoped review loop's
checkpoint/restore.

Nothing about a review round is stored: rounds used, which stage is
running, whether a rejection already happened are all re-derived from `document_reviews`
plus the document's `revision_no` / `doc_review_status` on every read, which is what
makes a restart, a cold resume and an in-flight hop boundary agree for free.

Import direction (§18/§28): this module must not import `chain`. The handoff primitives
it needs back are reached through the `ai_invoke_service` seam.
"""

from __future__ import annotations
from flowgate.ai.prompt import terminal_prompt

import json
from datetime import datetime, timedelta, timezone
from typing import Optional

from flowgate.workspace.document.repository import document_reviews as db_reviews
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.ai.providers import execution_policy as ai_execution_policy_service
from flowgate.account.settings.ai import service as ai_settings_service

from flowgate.ai.invoke.engine import oracle
from flowgate.ai.invoke.engine.runtime import (
    HOP_HANDOFF_FAILED_STOP_CODE,
    HOP_TIMEOUT_SEC,
    QUESTION_ANSWER_UNVERIFIED_STOP_CODE,
    REVIEW_COUNT_DEFAULT,
    REVIEW_HOP_KIND,
    REVIEW_NO_VERDICT_STOP_CODE,
    REVIEW_REASON_MAX_CHARS,
    REVIEW_REASON_MAX_FINDINGS,
    REVIEW_REJECT_DENIED_STOP_CODE,
    REVIEW_REJECT_FAILED_STOP_CODE,
    REVIEW_ROUNDS_NO_LIMIT,
    REVIEW_STALLED_STOP_CODE,
    REVIEW_STALL_ROUNDS,
    REVIEW_VERDICT_HOLD_STOP_CODE,
    REWORK_HOP_KIND,
    REWORKER_UNAVAILABLE_STOP_CODE,
    WORK_HOP_KIND,
    _http_error,
    _known_run_prompts,
    _known_run_raw_tokens,
    _redact_secrets,
    _svc,
    excerpt,
    logger,
)
from flowgate.ai.invoke.engine.oracle import map_lookup as _map_lookup, normalize_ws as _normalize_ws, review_findings as _review_findings, review_key as _review_key


def _review_no_verdict_excerpt(run: Optional[dict]) -> Optional[str]:
    """A10-3: the excerpt a human uses to judge WHY a review hop recorded no
    verdict, and it must show both the provider/attempt/exit context AND the actual failure
    core (a usage-limit message, stderr, stdout or a timeout diagnosis) together — neither
    alone is enough to act on.

    Returning "the first non-empty source" (the earlier shape of this function) is wrong
    here: `run["fallback_history"]` always has a truthy `detail` for every attempt this hop
    already retried past (`_no_output_detail` unconditionally constructs a generic "worker
    exited ... without registering a document" sentence, even with no message), so it would
    win over the CURRENT — final — attempt's own `stderr_tail`/`stdout_tail`, which is
    exactly where the incident's real usage-limit text lives. The core below is therefore
    picked from the LATEST attempt's own signals first, the archived (earlier-attempt)
    detail only as a last resort before the fully-generic sentence, and it is always
    composed onto the provider/attempt/exit head rather than substituted for it.

    `last_message`/`stderr_tail`/`stdout_tail` can all carry raw, unfiltered process output
    (§3.2.3): `_recover_cli_last_message` sets `last_message` to the CLI's full trimmed
    stdout for a `claude`-kind attempt, not just a parsed "final answer" field, so a provider
    that echoes its own outgoing `Authorization: Bearer ...` call on failure lands that value
    in `last_message` exactly as readily as in `stderr_tail`/`stdout_tail`. All three are
    routed through `_redact_secrets` before `excerpt()`. The archived-attempt fallback below
    reads the SAME `last_message` back out — `_no_output_detail` embeds it verbatim into the
    `fallback_history[-1]["detail"]` sentence (§2.6) — so that value is redacted too;
    `timeout_diagnosis` is a watchdog-composed sentence (`_resolve_timeout_diagnostics`, pure
    f-strings over counters) that never carries process output, so it is left as-is.

    rev4: `_redact_secrets`'s two regexes only strip a token wearing an `Authorization:`/
    `Bearer ` label. The run's own raw task token rides to the provider process unlabeled
    (the `FLOWGATE_TOKEN` env var), so every core source below also gets the run's own known
    raw token(s) — this attempt's current one and every earlier attempt's, tracked by
    `_note_issued_raw_token` — for literal-value redaction, independent of any label.

    rev5: every prompt text this run has written to a provider's stdin — this attempt's
    current `run["mention"]` and every earlier (possibly already-rotated) attempt's, from
    `_note_issued_prompt` — redacts every core source below, plus the archived-attempt
    fallback (an earlier attempt's OWN prompt could just as easily be echoed into ITS
    archived detail), exactly like `known_tokens`.
    """
    run = run or {}
    known_tokens = _known_run_raw_tokens(run)
    known_prompts = _known_run_prompts(run)
    core = (
        excerpt(_redact_secrets(run.get("last_message"), known_tokens, known_prompts))
        or excerpt(_redact_secrets(run.get("stderr_tail"), known_tokens, known_prompts))
        or excerpt(_redact_secrets(run.get("stdout_tail"), known_tokens, known_prompts))
        or excerpt(run.get("timeout_diagnosis"))
    )
    if not core:
        history = run.get("fallback_history") or []
        if history:
            core = excerpt(_redact_secrets((history[-1] or {}).get("detail"),
                                           known_tokens, known_prompts))
    # `continuation_selected_provider_name` is the CHAIN HEAD picked before this
    # attempt ran and is never updated afterward. When an override-less review
    # hop's startup fell back past that head, `_execute_provider_chain` moved
    # `run["provider"]`/`run["provider_id"]` to whichever provider actually started
    # — that is the provider whose exit_code/attempts_used this sentence
    # describes, so it must win. The two only diverge on a startup fallback; with no
    # fallback `run["provider"]` is chain[0] too, so this reorder is a no-op
    # for every other shape.
    provider_name = (
        (run.get("provider") or {}).get("name")
        or run.get("continuation_selected_provider_name")
        or run.get("continuation_selected_provider_id")
        or "the reviewer"
    )
    # Never empty: even with no message, tail or diagnosis anywhere, the provider/attempt/
    # exit-code sentence the earlier implementation requires is always constructible.
    head = (
        f'"{provider_name}" exited {run.get("exit_code")} on attempt '
        f'{int(run.get("attempts_used") or 0)} without recording a review verdict.'
    )
    if core and core not in head:
        return excerpt(f"{head} {core}")
    return excerpt(head)


# ── 0414 L0008: the [검수] gate ───────────────────────────────────────────────────────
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


# doc_review_status values that mean "this output is not through the gate yet".
REVIEW_PENDING_DOC_STATUSES = frozenset({"pending_review", "revised", "rejected"})


def _pending_review_slot(doc_ref: Optional[str]) -> Optional[dict]:
    """The slot waiting on the gate — at most one per group.

    One running chain has one hop, which fills one document, so the search is simply "the
    most recently FILLED slot": if its document is still unapproved it is the waiting slot,
    and if it is already approved there is nothing waiting. Slots with no result document
    yet are skipped rather than ending the scan — an ai_direct N/T head can sit empty ahead
    of the report slot that was actually just filled.
    """
    if not doc_ref:
        return None
    try:
        seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
        if seq is None:
            return None
        items = db_wfseq.get_sequence_items(seq["id"]) or []
    except Exception:  # noqa: BLE001 — an unreadable sequence falls back to the old flow
        logger.warning("review gate slot lookup failed for %s", doc_ref, exc_info=True)
        return None
    for item in sorted(items, key=lambda i: i.get("item_seq") or 0, reverse=True):
        result_doc_id = item.get("result_doc_id")
        if not result_doc_id:
            continue
        doc = db_docs.get_by_id(result_doc_id) or {}
        status = doc.get("doc_review_status") or ""
        if status not in REVIEW_PENDING_DOC_STATUSES:
            return None          # the newest filled slot is already approved → nothing waits
        return {
            "item_seq": item.get("item_seq"),
            "doc_id": doc.get("doc_id") or result_doc_id,
            "doc_type": (doc.get("type_code") or item.get("type") or "").upper(),
            "revision_no": int(doc.get("revision_no") or 0),
            "review_status": status,
            # 2.1.1: the accumulated FACT of which review rows were already turned
            # into an automatic rejection. `review_status` above is a momentary value a
            # landed rework overwrites (`rejected + submit -> revised`); this one only
            # grows, so it survives that transition and lets the gate tell "already
            # rejected once" from "not in rejected status right now".
            "rejection_history": _parse_rejection_history(doc.get("rejection_history")),
        }
    return None


def _parse_rejection_history(raw) -> list:
    """documents.rejection_history as a list of dict items.

    The column is free-form JSON text. Absent, unparseable, or not-a-list all mean the
    SAME thing here: an empty history. A malformed column degrades the review_id guard
    back to "nothing recorded yet" -- it must never break the gate.
    """
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if isinstance(raw, (str, bytes, bytearray)):
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return []
        if isinstance(parsed, list):
            return [item for item in parsed if isinstance(item, dict)]
    return []


def _check_expected_progress(
    bundle: dict, slot: dict, reviews: list[dict]
) -> Optional[str]:
    """Did the hop that just ran leave what it was supposed to leave?

    Without this the gate re-reads `rounds_used == 0` after a review hop that recorded
    nothing and launches another review hop — forever. This is the only thing standing
    between the gate and that loop.

    Skipped entirely on a COLD start (`last_stage` absent): a human pressing [이어서 진행]
    after a restart has no previous hop to hold to account, and the DB derivation alone is
    already correct for them.
    """
    last_stage = bundle.get("last_stage")
    if not last_stage:
        return None
    if bundle.get("last_stop_code") == "question_pending":
        return "question_pending"          # waiting on a human answer — do not spin the loop
    if last_stage == REVIEW_HOP_KIND and len(reviews) <= int(bundle.get("rounds_before") or 0):
        return REVIEW_NO_VERDICT_STOP_CODE
    if last_stage == REWORK_HOP_KIND and int(slot.get("revision_no") or 0) <= int(
        bundle.get("revision_before") or 0
    ):
        return REVIEW_STALLED_STOP_CODE
    if (
        len(reviews) >= REVIEW_STALL_ROUNDS
        and (reviews[0].get("verdict") or "").lower() == "issues"
        and oracle.review_finding_digest(reviews[0]) == oracle.review_finding_digest(reviews[1])
    ):
        return REVIEW_STALLED_STOP_CODE
    return None


def _log_review_annotation_failure(kind: str, slot: dict, bundle: dict, error) -> None:
    """Best-effort durable signal; observability must not replace the original outcome."""
    try:
        from flowgate.flow.workflow.pipeline import event_logger

        doc = db_docs.get_by_id(slot["doc_id"]) or {}
        group_id = bundle.get("group_id") or doc.get("group_id")
        project_id = doc.get("project_id") or (str(group_id).split(".", 1)[0] if group_id else "__SYSTEM__")
        event_logger.log_review_annotation_failed(
            kind=kind, project_id=project_id,
            actor_user_id=bundle.get("issued_to") or "u-system", group_id=group_id,
            document_id=doc.get("id"), doc_id=slot["doc_id"], error=error,
        )
    except Exception:  # noqa: BLE001
        logger.warning("review gate could not persist annotation %s failure", kind, exc_info=True)


def resolve_review_gate(bundle: dict) -> dict:
    """What happens next for the slot this chain is standing on.

    `_derive_review_gate` is the gate as it always was. the earlier implementation: every approval it decides
    -- a step that is not reviewed, a `pass`, a finite budget whose last rework landed --
    goes through `_answer_check_gate` first, so a document is never approved while an answer
    to a question about it is newer than every review it has had.
    """
    gate = _derive_review_gate(bundle)
    if (
        gate.get("stage") != WORK_HOP_KIND
        or not gate.get("approve_first")
        or gate.get("slot") is None
    ):
        return gate
    return _answer_check_gate(gate, bundle)


def _derive_review_gate(bundle: dict) -> dict:
    """The review gate's own derivation, before the the earlier implementation answer check.

    Returns {stage: work|review|rework|stop, ...}. Every fact it reads is re-derived here
    and now — rounds used is `len(document_reviews)`, "a rework landed" is
    `document.revision_no > the last review's revision_no`, "already rejected" is
    `doc_review_status`. Nothing about the loop's position is persisted, which is what makes
    a restart, an auto-handoff and a manual resume converge on one answer.
    """
    slot = _pending_review_slot(bundle.get("doc_ref"))
    if slot is None:
        return {"stage": WORK_HOP_KIND}                      # nothing to review — old flow

    count = resolve_review_count(
        bundle.get("review_count_overrides"), slot["item_seq"], bundle.get("doc_ref")
    )
    if count == 0:
        return {"stage": WORK_HOP_KIND, "approve_first": True, "slot": slot, "count": 0}

    limit = resolve_round_limit(count)
    try:
        reviews = db_reviews.list_by_doc(slot["doc_id"]) or []      # newest first
    except Exception as exc:  # noqa: BLE001
        logger.warning("review gate could not read reviews for %s", slot["doc_id"],
                       exc_info=True)
        _svc()._log_review_annotation_failure("read", slot, bundle, exc)
        return {"stage": "stop", "stop_code": REVIEW_HISTORY_UNREADABLE_STOP_CODE,
                "slot": slot, "count": count, "limit": limit, "detail": str(exc)}
    rounds_used = len(reviews)
    latest = reviews[0] if rounds_used else None
    common = {"slot": slot, "count": count, "limit": limit, "rounds_used": rounds_used}

    blocked = _check_expected_progress(bundle, slot, reviews)
    if blocked is not None:
        return {"stage": "stop", "stop_code": blocked, **common}

    if rounds_used == 0:
        return {"stage": REVIEW_HOP_KIND, "round_no": 1, **common}

    verdict = (latest.get("verdict") or "").lower()
    if verdict == "pass":
        return {"stage": WORK_HOP_KIND, "approve_first": True, **common}
    if verdict == "hold":
        return {"stage": "stop", "stop_code": REVIEW_VERDICT_HOLD_STOP_CODE, **common}

    # verdict == "issues" from here, and THREE facts gate the rejection. Two of them ask
    # the same idempotency question at different resolutions:
    #
    #   * the document is in `rejected` right now — by a human, or by an earlier pass of
    #     this gate — so there is nothing left to reject;
    #   * this exact review row is already in the rejection history. The status alone was
    #     not enough (I3): `rejected` still means "not again", but `revised` does NOT mean
    #     "not yet", because that is precisely the value a landed rework leaves behind.
    #
    # The third is revision match — the review's second defect. The complaint has to be
    # about the revision standing there NOW. `reject_first` used to read the status alone,
    # so a rework that had already landed (revision_no past the review's, status `revised`)
    # was pushed back to `rejected` just before the NEXT review round started. That round
    # then passed, and the pass tried to approve a `rejected` document — a combination
    # transition_rules deliberately does not list — so settle_completed_step returned
    # approve_failed BEFORE its target check and the chain parked one approval short of
    # `completed`. An old verdict does not reject a new revision, and `rejected + approve`
    # stays absent from the transition table.
    latest_revision = int(latest.get("revision_no") or 0)
    slot_revision = int(slot["revision_no"])
    # 2.1.4: a THIRD condition joins status and revision-match by AND — this exact
    # review row must not already have produced a rejection. Status alone is not enough
    # (I3: `rejected` still means "not again", but a landed rework leaves `revised` behind,
    # which does NOT mean "not yet" — that value is precisely what a fixed complaint looks
    # like right before the NEXT review round starts). Without this third term, a human
    # mark_revised back to `pending_review` at the SAME revision (A6) would pass both
    # existing checks and re-reject a review row already recorded in rejection_history.
    reject_first = (
        slot["review_status"] != "rejected"
        and slot_revision == latest_revision
        and not _review_already_rejected(latest, slot, bundle.get("api_base_url"))
    )

    if slot_revision > latest_revision:
        # The rework for this complaint already landed (I2). Reaching here IS the proof that
        # the complaint was rejected and then fixed, so this branch decides the NEXT round
        # only and carries no reject_first at all (option A). Carrying it was
        # what re-rejected the already-fixed review, drove `revised -> rejected`, and made
        # the following `pass` fail its own approval: the fresh revision keeps its `revised`
        # status into the next round, which is what lets a later `pass` settle through the
        # ordinary `revised + approve -> approved` transition and reach `completed`.
        if review_rounds_remain(rounds_used, limit):
            # -1 never leaves this branch: "until it passes" reviews the fresh revision
            # too, round after round, for as long as the reviewer keeps finding issues.
            return {"stage": REVIEW_HOP_KIND, "round_no": rounds_used + 1, **common}
        # a finite count is a budget of review+rework PAIRS, and the
        # last pair has just closed — every complaint this step produced was reworked, so
        # the step is done. The reworked revision is approved and the chain moves on.
        logger.info(
            "review gate: item_seq %s advances after %s review+rework round(s); the finite "
            "budget is spent and every finding was reworked",
            slot["item_seq"], rounds_used,
        )
        return {"stage": WORK_HOP_KIND, "approve_first": True, **common}

    # No rework has landed for this complaint yet. EVERY `issues` verdict earns its rework
    # hop, the LAST round's included — the earlier implementation "two reviews with findings require two reworks": a complaint
    # that is only recorded and never fixed is not a review. So count=1 runs
    # review → rework → advance, and count=2 runs review → rework → review → rework → advance.
    return {"stage": REWORK_HOP_KIND, "round_no": rounds_used,
            "reject_first": reject_first, **common}


# ── the earlier implementation: an answer that landed after the document it was asked about ────────────────
#
# holds a hop that submitted its document while a question of its own was open, and
# the answer resumes the gate that hand-off held. The document, though, was written on the
# assumption the question stated, and whether the answer contradicts it is a judgement. The
# chain already has exactly one judge of a document -- the review hop: its `issues` becomes
# the automatic rejection and the author's rework, its `pass` approves and lets
# the chain move on, its `hold` stops the chain for a human. So no new verdict is invented
# here. The gate only refuses to APPROVE a slot while a question about it is open or its
# answer has not been put in front of a review that then judged the slot
# (`_answer_check_gate`), and the review / rework mentions carry the questions with their
# answers (`_append_answered_questions`).
#
# "Put in front of a review" is never inferred from times. Every answer a review or rework
# hop's mention carries is written to a durable ledger while that mention is built
# (`ANSWER_DELIVERY_EVENT`, keyed by the hop's run and the answer ids); a review round
# checked an answer only when ITS run's ledger entry names that answer id and the round's
# verdict row exists. An answer that lands while a round is already running -- after its
# mention was built, before its verdict -- is therefore not checked by that round, whatever
# the verdict's time says. Everything is read from durable records -- question items,
# answers, runs, review rows, the ledger -- so a restart, a cold resume and a warm hand-off
# reach the same decision.

# The gate's own "cannot read the records it decides from" stop (`_derive_review_gate`). The
# answer check reuses it: a record it cannot read is never taken as checked, so the slot is
# held instead of approved.
REVIEW_HISTORY_UNREADABLE_STOP_CODE = "review_history_unreadable"

# One review round beyond a finite budget checks answers no review has checked. Its findings
# still get their rework (every `issues` does); a further answer after that is held for a
# human rather than buying another round, so Q/rework cannot loop.
ANSWER_CHECK_EXTRA_ROUNDS = 1

# A question or answer quoted into a mention is clipped; the full text is one GET away.
ANSWERED_QUESTION_TEXT_MAX = 1500


class AnswerRecordsUnreadable(RuntimeError):
    """The question / answer / run / ledger records an answer decision needs cannot be read,
    or a hop's answer delivery cannot be recorded. Nothing is decided without them: the gate
    holds on ``review_history_unreadable`` and a review / rework hop is not launched."""


def _record_moment(value) -> Optional[datetime]:
    """A stored timestamp as an aware datetime, or None when it cannot be read.

    Rows are stamped by different writers -- `now_iso()` (JST with offset) and DB defaults
    (UTC, sometimes with a trailing Z) -- so they are compared as instants, never as
    strings. A naive value is UTC: `connection.to_now_iso_tz`'s rule.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value).strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _asked_about_slot(asker: dict, slot_doc_id: Optional[str], slot_item_seq) -> bool:
    """Was ``asker`` a hop OF this slot? Its review/rework hop works on the slot's document;
    the chain's work hop for the slot's step is the continuous hop whose ``hop_item_seq`` it
    is. A responder run never registers a question (q_tapi_routes.post_add_questions)."""
    if not asker:
        return False
    if slot_doc_id and asker.get("doc_ref") == slot_doc_id:
        return True
    if asker.get("mode") != "continuous" or slot_item_seq is None:
        return False
    try:
        return int(asker.get("hop_item_seq")) == int(slot_item_seq)
    except (TypeError, ValueError):
        return False


def _asked_before_the_sequence(row: dict, sequence: Optional[dict]) -> bool:
    """Does the item provably predate every hop of ``sequence``?

    A hop of one of the sequence's slots runs only after the sequence exists, so an item
    registered before the sequence row was created cannot be one of theirs -- even when its
    run record is gone (ai_invoke_runs keeps 90 days). Both stamps must be readable; anything
    less proves nothing.
    """
    if sequence is None:
        return False
    asked = _record_moment(row.get("created_at"))
    started = _record_moment(sequence.get("created_at"))
    return asked is not None and started is not None and asked < started


def questions_on_slot(doc_ref: Optional[str], slot: dict) -> list[dict]:
    """Every AI question a hop of ``slot`` raised, answered or not, oldest first.

    The asking hop is read off its durable run record (`_asked_about_slot`). The question
    itself sits on whichever container `q_service.resolve_question_anchor` chose when it was
    asked -- the spine or one of the sequence's result documents -- so those containers are
    the ones read. Each row carries the item, the anchor document, whether the asking hop
    completed (``asker_completed``: it submitted while the question was open), whether it is
    answered, every answer id and the LATEST answer (id, body, author kind, ``answered_at``).

    Raises on a read failure. Raises `AnswerRecordsUnreadable` when an AI item's asking run
    has no record (purged after 90 days, or never persisted) and the item does not provably
    predate the sequence (`_asked_before_the_sequence`): whether it was asked about this slot
    cannot be told, so it is never taken as "not ours". The same for an answered item whose
    answer rows are missing or carry no id. The caller decides what that means.
    """
    from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs
    from flowgate.workspace.question.repository import answers as db_answers
    from flowgate.workspace.question.repository import question_items as db_question_items
    from flowgate.workspace.question.repository import questions as db_questions

    slot_doc_id = slot.get("doc_id")
    containers: list[str] = []
    sequence = db_wfseq.get_sequence_for_member_doc(doc_ref) if doc_ref else None
    items = db_wfseq.get_sequence_items(sequence["id"]) if sequence is not None else []
    ordered = sorted(items or (), key=lambda item: item.get("item_seq") or 0)
    for candidate in (doc_ref, *(item.get("result_doc_id") for item in ordered), slot_doc_id):
        if candidate and candidate not in containers:
            containers.append(candidate)

    askers: dict[str, Optional[dict]] = {}

    def _asker(run_id: str) -> Optional[dict]:
        if run_id not in askers:
            record = db_runs.get(run_id)
            if record is None:
                record = _svc().get_run_record(run_id)
            askers[run_id] = record or None
        return askers[run_id]

    found: list[dict] = []
    for doc_id in containers:
        container = db_questions.get_container_by_doc(doc_id)
        if container is None:
            continue
        for row in db_question_items.list_by_question(container["id"]) or []:
            run_id = row.get("asker_ai_run_id")
            if (row.get("asker_kind") or "") != "ai" or not run_id:
                continue
            asker = _asker(run_id)
            if asker is None:
                if _asked_before_the_sequence(row, sequence):
                    continue
                raise AnswerRecordsUnreadable(
                    f"question item {row.get('id')}: asking run {run_id} has no record")
            if not _asked_about_slot(asker, slot_doc_id, slot.get("item_seq")):
                continue
            answered = int(row.get("answer_count") or 0) >= 1
            answers = (db_answers.list_by_question_item(row["id"]) or []) if answered else []
            if answered and (not answers or any(a.get("id") is None for a in answers)):
                raise AnswerRecordsUnreadable(
                    f"question item {row.get('id')}: answer rows missing or without an id")
            latest = answers[-1] if answers else {}
            found.append({
                "id": row["id"],
                "seq": row.get("seq"),
                "title": row.get("title"),
                "body": row.get("body"),
                "anchor_doc_id": doc_id,
                "asker_ai_run_id": run_id,
                "asker_completed": asker.get("outcome") == "complete",
                "answered": answered,
                "answer_ids": [answer["id"] for answer in answers],
                "answer_id": latest.get("id"),
                "answer_body": latest.get("body"),
                "answer_author_kind": latest.get("author_kind"),
                "answered_at": latest.get("created_at"),
            })
    found.sort(key=lambda row: int(row.get("id") or 0))
    return found


def answered_questions_on_slot(doc_ref: Optional[str], slot: dict) -> list[dict]:
    """The answered rows of `questions_on_slot` -- what a review / rework mention quotes."""
    return [item for item in questions_on_slot(doc_ref, slot) if item["answered"]]


def _questions_on_assumption(bundle: dict, slot: dict) -> list[dict]:
    """The questions ``slot``'s document may rest on the wrong side of.

    Only a question whose asking hop COMPLETED counts: that hop submitted the document (or
    its verdict) on the assumption the question stated. A Q-only hop stopped without
    submitting, so the document after it was written with the answer.
    """
    return [item for item in questions_on_slot(bundle.get("doc_ref"), slot)
            if item["asker_completed"]]


def _answer_deliveries(slot: dict) -> dict[str, set]:
    """The answer ids each hop's mention carried for the slot's document, by run id.

    Read from the ledger `_record_answer_delivery` writes. A row for another document, or
    one that cannot be decoded, proves nothing and is skipped. Raises when the ledger itself
    cannot be read.
    """
    from flowgate.flow.workflow.pipeline import event_logger

    delivered: dict[str, set] = {}
    for meta in event_logger.list_answer_deliveries(slot["doc_id"]):
        run_id = meta.get("run_id")
        if meta.get("doc_id") != slot["doc_id"] or not run_id:
            continue
        ids = delivered.setdefault(str(run_id), set())
        for entry in meta.get("items") or []:
            if isinstance(entry, dict) and entry.get("answer_id") is not None:
                ids.add(entry["answer_id"])
    return delivered


def _answers_checked_by_reviews(slot: dict, reviews: list[dict]) -> list[set]:
    """Per review round of the slot (oldest first), the answer ids it was given to check.

    A round checked an answer only when its verdict row names its run (``review_run_id``)
    and that run's mention carried the answer (`_answer_deliveries`). A review with no run
    -- a person's, a copied mention's -- or a run whose mention carried nothing checked no
    answer: nothing proves it saw one.
    """
    delivered = _answer_deliveries(slot) if reviews else {}
    return [set(delivered.get(str(row.get("review_run_id")), set()))
            if row.get("review_run_id") else set()
            for row in reversed(reviews)]


def _answer_checks_spent(questions: list[dict], checked: list[set]) -> int:
    """How many of the slot's review rounds were given an answer about it to check.

    Any answer the slot's assumption questions ever had counts -- not only each item's
    latest -- so a second answer to the same item cannot erase the round that checked the
    first. Whatever the round's verdict, and whether the gate asked for it as an answer
    check or it was the ordinary next round of a -1 loop.
    """
    every_answer = {answer_id for item in questions for answer_id in item["answer_ids"]}
    return sum(1 for ids in checked if ids & every_answer)


def _answer_check_gate(gate: dict, bundle: dict) -> dict:
    """Refuse an approval while a question about the slot is open or its answer unchecked.

    ``gate`` is an approval `_derive_review_gate` decided. For the questions a hop of this
    slot raised before submitting (`_questions_on_assumption`):

      * one is still unanswered: the document rests on an assumption nobody answered --
        held on ``question_answer_unverified``. the earlier implementation parks the hop that asked; this is the
        approval-side guard for every other way of reaching the gate (a hand-off probe that
        could not read the questions, a person's [이어서 진행] over an escalated item);
      * an answer no review round was given to check (`_answers_checked_by_reviews`) and the
        step is reviewed (count != 0) with its answer-check round still available:
        ``ANSWER_CHECK_EXTRA_ROUNDS`` past a finite budget, and for -1 as long as fewer than
        ``ANSWER_CHECK_EXTRA_ROUNDS`` of the slot's rounds were given an answer to check
        (`_answer_checks_spent`) -- the -1 budget has no extra round to spend, so that count
        is what keeps pass -> question -> answer -> check, with or without an `issues` ->
        rework in between, from repeating forever. One more REVIEW round, flagged
        ``answer_check``: its verdict is the comparison -- `pass` approves and the original
        hand-off continues exactly once, `issues` is rejected and reworked through the
        existing path, `hold` stops for a human;
      * otherwise (count == 0, or that round is spent): nothing automatic can compare, so it
        stops on ``question_answer_unverified`` -- the same human hold a reviewer's 'hold'
        leaves -- instead of approving on an assumption.

    No such question: ``gate`` unchanged. A record that cannot be read -- the reviews, the
    questions, their runs or answers, the delivery ledger -- proves nothing was checked, so
    it stops on ``review_history_unreadable`` like the gate's own unreadable history: never
    an approval and never a next hop on records the gate could not see.
    """
    slot = gate["slot"]
    count = int(gate.get("count") or 0)
    limit = gate.get("limit")
    if count != 0 and limit is None:
        limit = resolve_round_limit(count)
    base = {"slot": slot, "count": count}
    if count != 0:
        base["limit"] = limit
    try:
        reviews = db_reviews.list_by_doc(slot["doc_id"]) or []
        questions = _questions_on_assumption(bundle, slot)
        checked = _answers_checked_by_reviews(slot, reviews) if questions else []
    except Exception as exc:  # noqa: BLE001
        logger.warning("review gate answer check could not read its records for %s; held",
                       slot.get("doc_id"), exc_info=True)
        _svc()._log_review_annotation_failure("read", slot, bundle, exc)
        return {"stage": "stop", "stop_code": REVIEW_HISTORY_UNREADABLE_STOP_CODE,
                "detail": f"answer check records unreadable: {exc}", **base}
    if not questions:
        return gate
    rounds_used = len(reviews)
    unanswered = [item["id"] for item in questions if not item["answered"]]
    if unanswered:
        logger.info(
            "review gate: %s revision %s rests on unanswered question(s) %s -- held for a "
            "human", slot["doc_id"], slot.get("revision_no"), unanswered,
        )
        return {"stage": "stop", "stop_code": QUESTION_ANSWER_UNVERIFIED_STOP_CODE,
                "detail": f"question item(s) {unanswered} still unanswered",
                "answer_check_item_ids": unanswered, "rounds_used": rounds_used, **base}
    seen = set().union(*checked)
    unchecked = [item for item in questions if item["answer_id"] not in seen]
    if not unchecked:
        return gate
    item_ids = [item["id"] for item in unchecked]
    common = {**base, "rounds_used": rounds_used, "answer_check_item_ids": item_ids}
    if count != 0:
        if (
            _answer_checks_spent(questions, checked) < ANSWER_CHECK_EXTRA_ROUNDS
            if limit == REVIEW_ROUNDS_NO_LIMIT
            else rounds_used < int(limit) + ANSWER_CHECK_EXTRA_ROUNDS
        ):
            logger.info(
                "review gate: %s revision %s has answer(s) %s no review has checked -- "
                "review round %s checks them before any approval",
                slot["doc_id"], slot.get("revision_no"), item_ids, rounds_used + 1,
            )
            return {"stage": REVIEW_HOP_KIND, "round_no": rounds_used + 1,
                    "answer_check": True, **common}
    logger.info(
        "review gate: %s revision %s has answer(s) %s no review can check (count %s, %s "
        "round(s) used) -- held for a human", slot["doc_id"], slot.get("revision_no"),
        item_ids, count, rounds_used,
    )
    return {"stage": "stop", "stop_code": QUESTION_ANSWER_UNVERIFIED_STOP_CODE,
            "detail": f"unchecked answers to question item(s) {item_ids}", **common}


def _clip_answered_text(value) -> str:
    text = str(value or "").strip()
    if len(text) > ANSWERED_QUESTION_TEXT_MAX:
        return text[:ANSWERED_QUESTION_TEXT_MAX].rstrip() + " ..."
    return text


def _answered_questions_clause(items: list[dict], stage: str) -> str:
    """The questions and answers a review hop checks / a rework hop applies.

    English, like the engine's other clauses (task 4). The review hop is told how its
    verdict expresses the comparison; the rework hop is told to follow an answer over the
    assumption it replaces. Each question names its item id so a finding -- and the automatic
    rejection built from it -- traces back to the question it is about.
    """
    if not items:
        return ""
    intro = (
        "The question(s) below were raised by the AI hops that produced or revised this "
        "document, and have been answered since. A document submitted before its question was "
        "answered rests on the assumption the question stated."
    )
    if stage == REVIEW_HOP_KIND:
        lines = [
            "## Answered questions to check", "---", intro,
            "Check the document against every answer:",
            "- it contradicts an answer: return 'issues', put the question (Q<seq>, item <id>) "
            "in that finding's locus and say what has to change; when that finding reports the "
            "contradiction with the answer and nothing else, also give it \"cause\": \"question\" "
            "-- a defect of its own is a separate finding without \"cause\", even when it names "
            "a question;",
            "- it agrees with every answer: judge it on its other merits as usual -- do not ask "
            "for a change no answer requires;",
            "- reconciling them needs a human business decision the answers do not settle: "
            "return 'hold'.",
        ]
    else:
        lines = [
            "## Answered questions to apply", "---", intro,
            "Where the document follows an assumption an answer rules out, follow the answer; "
            "leave what the answers do not touch as it is.",
        ]
    for item in items:
        title = _normalize_ws(item.get("title"))
        heading = f"### Q{item.get('seq')} (item {item.get('id')}, on {item.get('anchor_doc_id')})"
        lines += ["", heading + (f" - {title}" if title else ""), "Question:"]
        lines += [f"    {line}" for line in _clip_answered_text(item.get("body")).splitlines() or [""]]
        stamp = item.get("answered_at")
        lines.append(f"Answer ({item.get('answer_author_kind') or 'unknown'}"
                     + (f", {stamp}" if stamp else "") + "):")
        lines += [f"    {line}"
                  for line in _clip_answered_text(item.get("answer_body")).splitlines() or [""]]
    return "\n\n" + "\n".join(lines)


def _record_answer_delivery(group_id: Optional[str], bundle: dict, slot: dict, stage: str,
                            run_id: Optional[str], items: list[dict]) -> None:
    """Write which answers ``run_id``'s mention carries to the durable ledger.

    The gate reads it back (`_answers_checked_by_reviews`): a review round checked an answer
    only when its own run's entry names it. A rework hop's entry is the trace of what that
    fix was told to follow (question, answer, revision, chain). Raises
    `AnswerRecordsUnreadable` when it cannot be written: a hop whose delivery is not on
    record is not launched.
    """
    from flowgate.flow.workflow.pipeline import event_logger

    try:
        event_logger.log_answer_delivery(
            project_id=(str(group_id).split(".", 1)[0] if group_id else "__SYSTEM__"),
            actor_user_id=bundle.get("issued_to") or "u-system",
            group_id=group_id,
            doc_id=slot["doc_id"],
            revision_no=slot.get("revision_no"),
            stage=stage,
            run_id=run_id,
            chain_id=bundle.get("chain_id"),
            items=[{"item_id": item["id"], "answer_id": item["answer_id"],
                    "anchor_doc_id": item.get("anchor_doc_id")} for item in items],
        )
    except Exception as exc:  # noqa: BLE001
        raise AnswerRecordsUnreadable(
            f"answer delivery for {slot['doc_id']} not recorded: {exc}") from exc


def _append_answered_questions(mention: str, bundle: dict, slot: dict, stage: str, *,
                               group_id: Optional[str] = None,
                               run_id: Optional[str] = None) -> str:
    """Add the answered questions about ``slot`` to a review / rework hop's mention.

    A review hop gets the answers no review round has been given to check yet -- the ones it
    has to check. A rework hop gets every answer about the document, which it has to honour
    while fixing it. What the mention carries is recorded under ``run_id`` before the hop is
    launched (`_record_answer_delivery`).

    Raises `AnswerRecordsUnreadable` when the questions, answers, runs or ledger cannot be
    read or the delivery cannot be recorded: a hop meant to compare or apply an answer it was
    never given would hand the gate a verdict or a fix that proves nothing, so it is not
    launched (`run_review_gate` holds on ``review_history_unreadable``; a cold resume
    restores its row).
    """
    if not mention:
        return mention
    try:
        items = answered_questions_on_slot(bundle.get("doc_ref"), slot)
        if stage == REVIEW_HOP_KIND and items:
            reviews = db_reviews.list_by_doc(slot["doc_id"]) or []
            seen = set().union(*_answers_checked_by_reviews(slot, reviews))
            items = [item for item in items if item["answer_id"] not in seen]
    except AnswerRecordsUnreadable:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("answered-question clause failed for %s", slot.get("doc_id"),
                       exc_info=True)
        raise AnswerRecordsUnreadable(
            f"answered questions for {slot.get('doc_id')} unreadable: {exc}") from exc
    if items:
        _record_answer_delivery(group_id, bundle, slot, stage, run_id, items)
    mention = mention + _answered_questions_clause(items, stage)
    if items:
        mention = terminal_prompt.with_answered_questions(mention, review=stage == REVIEW_HOP_KIND)
    return mention


# The automatic rejection text. English on purpose: the earlier implementation task 4 forbids new Korean literals
# in server modules, and build_review_mention's own review instructions are English in every
# locale, so the rejection the same reviewer's findings produce matches what it reads.
REVIEW_REJECT_HEADING = "## Automated review rejection"

REVIEW_LOCUS_UNSPECIFIED = "(locus unspecified)"


def build_auto_reject_reason(review: Optional[dict], slot: dict, api_base_url: Optional[str]) -> str:
    """The rejection text, which IS the rework instruction.

    transition_document_review refuses an empty reason, and an `issues` verdict is allowed to
    carry neither a comment nor findings — so the heading is unconditional and the reason can
    never come out blank. Over-length is trimmed from the TAIL: the heading and the first
    findings are the part a reworker needs, and the full set stays one GET away.
    """
    lines = [REVIEW_REJECT_HEADING]
    comment = (review or {}).get("comment")
    if comment and str(comment).strip():
        lines += ["", str(comment).strip()]
    findings = _review_findings(review)
    shown = findings[:REVIEW_REASON_MAX_FINDINGS]
    if shown:
        lines.append("")
        for finding in shown:
            if isinstance(finding, dict):
                locus = _normalize_ws(finding.get("locus")) or REVIEW_LOCUS_UNSPECIFIED
                note = str(finding.get("note") or "").strip()
            else:
                locus, note = REVIEW_LOCUS_UNSPECIFIED, str(finding).strip()
            lines.append(f"- {locus}: {note}")
    if len(findings) > REVIEW_REASON_MAX_FINDINGS:
        lines.append(
            f"({len(findings) - REVIEW_REASON_MAX_FINDINGS} further finding(s) omitted here.)"
        )
    lines += ["", f"GET {(api_base_url or '').rstrip('/')}/document/{slot['doc_id']}/reviews"]
    text = "\n".join(lines)
    return text[:REVIEW_REASON_MAX_CHARS] if len(text) > REVIEW_REASON_MAX_CHARS else text


def _review_already_rejected(
    review: Optional[dict], slot: dict, api_base_url: Optional[str]
) -> bool:
    """Has THIS review row already been turned into a rejection?

    The unit of a rejection is one `document_reviews` row, not the document's momentary
    status. `('rejected', 'submit') -> 'revised'` erases the status the old guard read
    alone, so every landed rework could re-open the same complaint for a second rejection.

    Two item shapes answer the question, checked per item in stored order:

    * items that CARRY the `review_id` key are matched by that id and by nothing else --
      two different review rows with byte-identical findings are two separate rejections,
      as they should be (A8). A `review_id` key present but null/blank/whitespace/invalid
      names no row: it must not fall through to the legacy reason match below (A9), or a
      LATER review row that happens to render the same text would be swallowed by it.
    * items with NO `review_id` key at all are the pre-the earlier implementation shape, matched by their exact
      `reason` against the text this review would produce. `build_auto_reject_reason` is
      pure, so the same row always renders the same string, and a human-written reason
      never equals one (every automatic reason opens with REVIEW_REJECT_HEADING).
    """
    review_key = _review_key((review or {}).get("id"))
    legacy_reason = None
    for item in slot.get("rejection_history") or []:
        if "review_id" in item:
            item_key = _review_key(item.get("review_id"))
            if review_key and item_key == review_key:
                return True
            continue        # a different (or unidentifiable) review row -- never fall through
        if legacy_reason is None:
            legacy_reason = build_auto_reject_reason(review, slot, api_base_url)
        if str(item.get("reason") or "") == legacy_reason:
            return True
    return False


def _auto_reject(slot: dict, review: Optional[dict], bundle: dict) -> dict:
    """Turn an `issues` verdict into a real rejection.

    Goes through pipeline_service.transition_document_review — the SINGLE writer of
    doc_review_status — with the chain issuer's real permissions, resolved by the same
    resolver the inbox auto-approve uses. Approval is never bypassed here and neither is
    rejection: an issuer without document.reject stops the chain instead of forcing it.
    """
    actor_user_id = bundle.get("issued_to")
    try:
        from flowgate.account.identity.repository import users as db_users
        from flowgate.flow.workflow.pipeline.routes import (
            _get_user_permissions as _resolve_user_permissions,
        )

        actor = db_users.get_by_id(actor_user_id) or {"user_id": actor_user_id, "is_admin": 0}
        permissions = _resolve_user_permissions(actor)
    except Exception as exc:  # noqa: BLE001
        logger.exception("review gate permission resolution failed for %s", actor_user_id)
        _svc()._log_review_annotation_failure("write", slot, bundle, exc)
        return {"ok": False, "stop_code": REVIEW_REJECT_DENIED_STOP_CODE, "detail": str(exc)}
    if "document.reject" not in permissions:
        detail = "issuer lacks document.reject"
        _svc()._log_review_annotation_failure("write", slot, bundle, detail)
        return {"ok": False, "stop_code": REVIEW_REJECT_DENIED_STOP_CODE,
                "detail": detail}
    reason = build_auto_reject_reason(review, slot, bundle.get("api_base_url"))
    try:
        from flowgate.flow.workflow.pipeline.service import transition_document_review

        def reject() -> None:
            transition_document_review(
                doc_id=slot["doc_id"],
                action="reject",
                actor_user_id=actor_user_id,
                user_permissions=permissions,
                comment=reason,
                # 2.1.5: the review row this rejection is FOR, so the stored history item
                # carries a `review_id` key the next gate pass can match against
                # (_review_already_rejected above). A missing review, or a row without an id,
                # passes None -- the pre-existing behaviour: the item is written without the
                # key and falls back to legacy reason matching for it.
                review_id=(review or {}).get("id"),
            )

        if (review or {}).get("actual_provider_id"):
            # (T-1): the rejection and its attribution to the reviewing AI, one transaction.
            from flowgate.infra.db.connection import get_store

            with get_store().transaction():
                reject()
                _attribute_rejection(slot["doc_id"], review, actor_user_id)
        else:
            reject()                       # no provider evidence: the item is written as before (the issuer)
    except Exception as exc:  # noqa: BLE001 — the stored document is never touched
        logger.warning("review gate auto-reject failed for %s", slot["doc_id"], exc_info=True)
        _svc()._log_review_annotation_failure("write", slot, bundle, exc)
        return {"ok": False, "stop_code": REVIEW_REJECT_FAILED_STOP_CODE, "detail": str(exc)}
    return {"ok": True}


def _attribute_rejection(doc_id: str, review: Optional[dict], issuer: Optional[str]) -> None:
    """(T-1): the automatic rejection just written names the AI provider whose review rejected it
    as ``rejected_by`` (``rejected_by_kind`` ``ai``), the chain issuer only as ``requested_by``. In the rejection's own
    transaction; a review with no provider evidence leaves the item as the transition wrote it (the issuer)."""
    provider = (review or {}).get("actual_provider_id")
    review_id = (review or {}).get("id")
    if not provider:
        return
    from flowgate.flow.workflow.pipeline.service import parse_rejection_history, rejection_review_key

    doc = db_docs.get_by_id(doc_id) or {}
    history = parse_rejection_history(doc.get("rejection_history"))
    wanted = rejection_review_key(review_id) if review_id is not None else None
    target = next((item for item in reversed(history) if isinstance(item, dict)
                   and (wanted is None or rejection_review_key(item.get("review_id")) == wanted)), None)
    if target is None:
        return
    target["rejected_by"] = str(provider)
    target["rejected_by_kind"] = "ai"
    target["requested_by"] = issuer
    db_docs.update(doc_id, {"rejection_history": json.dumps(history, ensure_ascii=False)})


def _latest_review_of(slot: dict) -> Optional[dict]:
    try:
        return db_reviews.get_latest_by_doc(slot["doc_id"])
    except Exception:  # noqa: BLE001
        logger.warning("review gate latest-review lookup failed for %s", slot["doc_id"],
                       exc_info=True)
        return None


def _user_pause_row_pending(group_id: Optional[str]) -> bool:
    """A user pause the engine must honour before it starts another hop.

    mark_user_paused cannot answer here: it needs a LIVE run tagged pause_requested, and by
    the time the gate runs the hop that carried that tag has already finished. The durable
    row is what survives, and it is the same row resume_chain consumes.
    """
    if not group_id:
        return False
    try:
        from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused

        row = db_paused.get_by_group(group_id)
    except Exception:  # noqa: BLE001 — fail open: a probe must not stall a healthy chain
        logger.warning("review gate user-pause probe failed for %s", group_id, exc_info=True)
        return False
    return row is not None and (row.get("stop_kind") or "user") == "user"


def _settle_gate_pass(group_id: str, slot: dict, bundle: dict, run: dict) -> str:
    """Everything that follows a step FINISHING — the SAME helper the inbox uses (§2.7).

    A second implementation of "approve → target reached? → user pause? → continue" would
    drift from the first, so the reviewed path and the unreviewed path share one.

    Two things bring a gated step here: a `pass` verdict, and a finite budget
    whose last review+rework pair has closed. Both mean "this step is done", so both settle
    identically — the document the second one approves is the reworked revision.
    """
    from flowgate.workspace.document.inbox import routes as _inbox

    result = _inbox.settle_completed_step(
        project=str(group_id).split(".", 1)[0],
        group_id=group_id,
        doc_id=slot["doc_id"],
        doc_type=slot.get("doc_type") or "",
        actor_user_id=bundle.get("issued_to"),
        completed_seq=slot.get("item_seq"),
        target_seq=bundle.get("target_seq"),
        # a review round can span multiple hops, so the target this gated
        # step settles against is re-checked against the current sequence right here too
        # — the same lazy re-check settle_completed_step's inbox caller does, not a second
        # implementation of it.
        to_end=bool(bundle.get("to_end")),
        user_paused_probe=lambda: _user_pause_row_pending(group_id),
    )
    outcome = result.get("outcome")
    if outcome == "continue":
        return "continue"
    stop_code = result.get("stop_code") or "approve_failed"
    if outcome == "completed":
        # The chain reached its target with the last step reviewed AND approved. No card:
        # settle_completed_step already removed the paused row, so only the lease is left.
        _svc()._clear_handoff_row(group_id, run.get("run_id"))
        try:
            db_group_ai_leases.release(group_id, run["run_id"], reason="chain_completed")
        except Exception:  # noqa: BLE001
            logger.warning("review gate lease release failed for %s", group_id, exc_info=True)
        # nothing is left to hand off or park. Without this mark the worker's
        # terminal abandon_handoff re-parked the run as hop_handoff_failed (a system row on a
        # finished chain, and a failure on its record); chain._maybe_auto_resume_hop records
        # it as chain_completed instead.
        run["_chain_completed"] = True
        return outcome
    # user_paused keeps the human's own row (_write_handoff_row refuses to overwrite it);
    # approve_denied / approve_failed get a system row so the chain is pickable again.
    #
    # ONE storage contract for every stopped outcome this gate can
    # reach — the exception string when settle_completed_step names one (`detail`), and
    # otherwise the sentence it does carry (`reason`), so a stop is never parked with the
    # reason it knows thrown away. `_stop_reason_text` reads this key back for
    # approve_failed and advance_blocked alike; settle_completed_step is also the only
    # entry point through which this gate can reach either code, so no advance path is
    # left storing nothing.
    run["review_reject_detail"] = result.get("detail") or result.get("reason")
    _svc()._park_handoff(run, bundle, stop_code)
    return outcome


def _queue_gate_bundle(group_id: str, bundle: dict) -> None:
    """Record the next hop's intent BEFORE launching it.

    _finalize_run reads this queue to decide between begin_handoff and releasing the group
    lease. Launch first and the lease is gone by the time the successor asks for it, so the
    successor dies on 409 run_in_progress.
    """
    _svc().request_auto_resume(group_id, bundle)


def _start_graph_hop(*, graph_exec_id=None, **kwargs):
    """Keep the durable request consistent if the existing admission path refuses it."""
    if graph_exec_id and not kwargs.get("invocation_origin"):
        from flowgate.flow.graph.run.execution import service as execution
        origin = execution.request_origin(graph_exec_id).get("invocation_origin")
        if origin:
            origin = dict(origin)
            if origin.get("origin_kind") == "card_legacy_attempt":
                origin["requested_ai_id"] = kwargs.get("provider_id")
            kwargs["invocation_origin"] = origin
    try:
        return _svc().start_run(graph_exec_id=graph_exec_id, **kwargs)
    except Exception as exc:
        from flowgate.flow.graph.ports import graph_execution_hooks
        graph_execution_hooks.call("start_failed", graph_exec_id, exc)
        raise


def _spawn_review_hop(group_id: str, bundle: dict, gate: dict) -> dict:
    """Launch the review hop.

    mode="single" + action_scope="review" is not cosmetic: it is the combination that gives
    the run _probe_doc_reviews as its judge ("did a review row appear?"). Anything else falls
    back to the document oracle, which a review can never satisfy.

    The token carries NO continuation_target_seq, so _continuation_self_chain does not run
    for the verdict submission at all — a review structurally cannot approve its own target
    or advance the chain.
    """
    from flowgate.flow.workflow.decision import service as workflow_decision_service

    slot = gate["slot"]
    parts = group_id.split(".")
    project_id = parts[0]
    module = parts[1] if len(parts) > 2 and parts[1] != "none" else None
    locale = bundle.get("locale") or "ko"
    api_base_url = bundle.get("api_base_url")
    issued_to = bundle.get("issued_to")
    reviewer_id = resolve_reviewer(
        bundle.get("reviewer_overrides"), slot["item_seq"], project_id,
        bundle.get("doc_ref"),
    )
    executor_id = resolve_step_executor(bundle, slot["item_seq"], project_id, bundle.get("doc_ref"))
    if reviewer_id and reviewer_id == executor_id:
        # Allowed — a person may deliberately pick it — but never silent.
        logger.warning(
            "review gate: item_seq %s is being self-reviewed (reviewer and executor are both %s)",
            slot["item_seq"], reviewer_id,
        )

    def _issue_review(ai_run_id: Optional[str] = None) -> dict:
        issued = workflow_decision_service.request_review(
            doc_id=slot["doc_id"],
            issued_to=issued_to,
            api_base_url=api_base_url,
            locale=locale,
            ai_run_id=ai_run_id,
        )
        from flowgate.flow.graph.ports import graph_execution_hooks
        graph_execution_hooks.call("map_token", graph_exec_id, issued["token_id"])
        mention = issued.get("mention") or ""
        return {
            "raw_token": issued["token"],
            "token_id": issued["token_id"],
            "scratch_dir": issued["scratch_dir"],
            # the answers this round must check the document against, recorded
            # under this run before it is launched (a failure raises: no hop).
            "mention": _append_answered_questions(
                _append_engine_review_clause(mention, gate), bundle, slot, REVIEW_HOP_KIND,
                group_id=group_id, run_id=ai_run_id),
        }

    # flowgate.default.0466 T0007 §3.3.3: resume_chain's cold [이어서 진행] path spawns this
    # same hop directly (not through run_review_gate), and its caller relays start_run's
    # own result dict back to the route the way every other start_run entry point does.
    # run_review_gate itself never reads the return value, so this is a pure addition.
    from flowgate.flow.graph.ports import graph_execution_hooks
    graph_exec_id = graph_execution_hooks.call("request_hop", group_id, bundle, gate, "review")
    return _start_graph_hop(
        graph_exec_id=graph_exec_id,
        project_id=project_id,
        module=module,
        group_id=group_id,
        doc_ref=slot["doc_id"],
        action_scope="review",
        mode="single",
        continuation_target_seq=None,
        continuation_review_mode=False,
        continuation_instruction_mode=bundle.get("instruction_mode"),
        continuation_locale=locale,
        issued_to=issued_to,
        api_base_url=api_base_url,
        mention_builder=lambda _raw, _scratch: None,
        issue_builder=_issue_review,
        provider_id=reviewer_id,
        requested_ai_group_id=bundle.get("requested_ai_group_id"),
        continuation_reworker_provider_id=bundle.get("reworker_provider_id"),
        chain_id=bundle.get("chain_id"),
        chain_docs_target=bundle.get("chain_docs_target"),
        chain_docs_reached=bundle.get("chain_docs_reached"),
        continuation_step_timeout_sec=bundle.get("step_timeout_sec"),
        continuation_restart_max_attempts=bundle.get("restart_max_attempts"),
        continuation_review_count_overrides=bundle.get("review_count_overrides"),
        continuation_reviewer_overrides=bundle.get("reviewer_overrides"),
        hop_kind=REVIEW_HOP_KIND,
    )


def _append_engine_review_clause(mention: str, gate: dict) -> str:
    """The one clause an ENGINE-driven review hop adds to build_review_mention.

    build_review_mention itself is never touched — the human [멘트복사] path shares it, and
    its body correctly tells that reader "a human decides afterward". On an unmanned chain
    that premise is false, so the reviewer has to be told the verdict wires straight into an
    automatic rejection and how many rounds are left. English, like the review instructions
    it extends (task 4: no new Korean literals in server modules).
    """
    if not mention:
        return mention
    count = gate.get("count")
    round_no = gate.get("round_no")
    limit = gate.get("limit")
    # the answer-check round past a finite budget (_answer_check_gate).
    extra_round = (
        count != -1 and isinstance(round_no, int) and isinstance(limit, int) and round_no > limit
    )
    budget = (
        "until the document passes"
        if count == -1
        else f"an extra answer-check round after the step's {limit} review round(s)"
        if extra_round
        else f"round {round_no} of {limit}"
    )
    # every round's findings are reworked, the last round's included, so the
    # clause no longer says "when a round remains". What the LAST reviewer of a finite budget
    # does need to know is that nobody reviews the fix its findings produce — the chain moves
    # on with it — so that round is told to name everything that still has to change.
    last_round = count != -1 and (round_no == limit or extra_round)
    return mention + (
        "\n\n## Automated follow-up\n---\n"
        "This review runs inside an unmanned continuous chain, so no human reads your verdict "
        "before it takes effect. 'issues' rejects the document automatically with your comment "
        "and findings as the rejection reason, and hands it back to the step's own worker to "
        f"fix — every round's findings get their fix, this round's included. This is {budget}"
        + (" — there is no round ceiling: review and fix repeat until you return "
           "'pass', so keep reviewing until the document is right."
           if count == -1 else ".")
        + (
            " This is the LAST round: after the fix your findings produce, the chain moves on "
            "to the next step without another review, so name everything that still has to "
            "change." if last_round else ""
        )
        + " 'pass' approves the document and lets the chain move on; 'hold' stops the chain "
        "for a human. Judge accordingly."
    )


def _reworker_unavailable_reason(project_id: Optional[str], provider_id: str) -> str:
    """Why the Start-time reworker cannot run now: deleted, disabled, or merely not effective."""
    try:
        from flowgate.ai.providers.repository import ai_providers
        stored = ai_providers.get_row(project_id, provider_id) or ai_providers.get_row(None, provider_id)
    except Exception:  # noqa: BLE001 - diagnostics must not mask the fail-closed stop
        return "provider_not_effective"
    if stored is None:
        return "provider_not_found"
    if not stored.get("enabled"):
        return "provider_disabled"
    return "provider_not_effective"


def _spawn_rework_hop(group_id: str, bundle: dict, gate: dict) -> dict:
    """Launch the rework hop.

    A concrete reworker selection captured at Start takes this hop, and only it: if that
    Provider was deleted, disabled or is no longer effective the hop is refused with
    reworker_unavailable (409) rather than handed to another Provider - the user chose that
    Provider on purpose. Only an unspecified reworker (null/empty) falls back to the step's
    executor. The issuer is
    invoke_mention_service.issue_rework_request, also used by the human [AI 수정] button.
    """
    from flowgate.ai.prompt import invoke_mention as invoke_mention_service

    slot = gate["slot"]
    parts = group_id.split(".")
    project_id = parts[0]
    module = parts[1] if len(parts) > 2 and parts[1] != "none" else None
    locale = bundle.get("locale") or "ko"
    api_base_url = bundle.get("api_base_url")
    issued_to = bundle.get("issued_to")
    executor_id = bundle.get("reworker_provider_id")
    if not executor_id:
        executor_id = resolve_step_executor(bundle, slot["item_seq"], project_id, bundle.get("doc_ref"))
    elif not _provider_enabled(project_id, executor_id):
        reason = _reworker_unavailable_reason(project_id, executor_id)
        logger.warning("ai-invoke reworker %s unavailable for %s (%s); refusing to substitute",
                       executor_id, group_id, reason)
        raise _http_error(
            409, REWORKER_UNAVAILABLE_STOP_CODE,
            "The reworker Provider chosen at Start is no longer available; no other Provider was substituted.",
            reworker_provider_id=executor_id, reason=reason)

    def _issue_rework(ai_run_id: Optional[str] = None) -> dict:
        issued = invoke_mention_service.issue_rework_request(
            doc_id=slot["doc_id"],
            issued_to=issued_to,
            api_base_url=api_base_url,
            locale=locale,
            ai_run_id=ai_run_id,
        )
        from flowgate.flow.graph.ports import graph_execution_hooks
        graph_execution_hooks.call("map_token", graph_exec_id, issued["token_id"])
        # the answers about this document the fix has to follow, recorded under
        # this run before it is launched (a failure raises: no hop).
        return {**issued, "mention": _append_answered_questions(
            issued.get("mention") or "", bundle, slot, REWORK_HOP_KIND,
            group_id=group_id, run_id=ai_run_id)}

    from flowgate.flow.graph.ports import graph_execution_hooks
    graph_exec_id = graph_execution_hooks.call("request_hop", group_id, bundle, gate, "rework")
    return _start_graph_hop(
        graph_exec_id=graph_exec_id,
        project_id=project_id,
        module=module,
        group_id=group_id,
        doc_ref=slot["doc_id"],
        # The TOKEN scope is what start_run receives (ai_invoke_routes maps rework->edit
        # before calling it), and it is also what picks _probe_doc_revision as the judge:
        # "did the revision number go up?" — the same fact §2.3 checks for review_stalled.
        action_scope="edit",
        mode="single",
        continuation_target_seq=None,
        continuation_review_mode=False,
        continuation_instruction_mode=bundle.get("instruction_mode"),
        continuation_locale=locale,
        issued_to=issued_to,
        api_base_url=api_base_url,
        mention_builder=lambda _raw, _scratch: None,
        issue_builder=_issue_rework,
        provider_id=executor_id,
        requested_ai_group_id=bundle.get("requested_ai_group_id"),
        continuation_reworker_provider_id=bundle.get("reworker_provider_id"),
        chain_id=bundle.get("chain_id"),
        chain_docs_target=bundle.get("chain_docs_target"),
        chain_docs_reached=bundle.get("chain_docs_reached"),
        continuation_step_timeout_sec=bundle.get("step_timeout_sec"),
        # defect1 / the earlier implementation: sibling hops (_spawn_auto_resume,
        # _write_handoff_row) already forward this; without it here every rework hop
        # silently fell back to RESTART_MAX_ATTEMPTS_DEFAULT regardless of the user's pick.
        continuation_restart_max_attempts=bundle.get("restart_max_attempts"),
        continuation_review_count_overrides=bundle.get("review_count_overrides"),
        continuation_reviewer_overrides=bundle.get("reviewer_overrides"),
        hop_kind=REWORK_HOP_KIND,
    )


def _materialize_work_plan_instruction_before_gate(bundle: dict) -> list[int]:
    """Expose a server-materialized N/T to the review gate at this handoff boundary.

    The continuous handoff used to resolve the gate first and call advance_workflow
    afterwards. A WorkPlan-backed instruction with a reviewer was therefore created as
    pending_review only after the gate had concluded that there was nothing to review;
    the subsequent advance then stopped on head_in_progress. Materializing through the
    same production helper before gate resolution makes the pending instruction the current
    slot, while no-review instructions retain their existing auto-approve behaviour.
    """
    from flowgate.flow.workflow.decision import service as workflow_decision_service

    if not bundle.get("materialize_instruction_before_gate"):
        return []
    doc_ref = bundle.get("doc_ref")
    spine_doc = db_docs.get_by_id(doc_ref) if doc_ref else None
    seq = db_wfseq.get_sequence_for_member_doc(doc_ref) if doc_ref else None
    issued_to = bundle.get("issued_to")
    if not spine_doc or not seq or not issued_to:
        return []
    head = db_wfseq.get_effective_head(seq["id"])
    if not head or (head.get("type") or "").upper() not in workflow_decision_service.INSTRUCTION_AUTO_TYPES:
        return []
    if not head.get("source_doc_id") or head.get("source_revision_no") is None:
        return []
    # A WP head whose effective review_count is 0 auto-approves in the SAME breath
    # materialize_work_plan_instruction writes it (documents.py:
    # `_approve_immediately=normalize_review_count(head.get("review_count")) == 0`), so
    # advance_workflow's own internal _auto_complete_instruction_heads loop already carries
    # it straight through to the next real step with no gate decision involved — there is
    # no head_in_progress dead end to pre-empt here, and a WP head that a resumed hop is
    # still actively producing (start_run's very first hop never runs the materializer at
    # all — only advance_workflow does) must reach that worker unmodified. Only a head
    # whose effective review_count != 0 can strand the gate on "work" the way this helper
    # exists to prevent.
    #
    # reviewer_provider_id presence is NOT that signal (human rejection):
    # a WP row can validly carry review_count > 0 with reviewer_provider_id = null — "use
    # the project default reviewer" — which resolve_reviewer() already honours downstream
    # when the review hop is actually spawned. Gating this pre-materialize step on
    # reviewer_provider_id alone skipped instruction review entirely for that
    # configuration.
    if normalize_review_count(head.get("review_count")) == 0:
        return []

    return list(workflow_decision_service._auto_complete_instruction_heads(
        spine_doc=spine_doc,
        seq=seq,
        actor_user_id=issued_to,
        locale=bundle.get("locale") or "ko",
        target_seq=bundle.get("target_seq"),
        instruction_mode=bundle.get("instruction_mode"),
        auto_approve_item_seqs=bundle.get("auto_approve_item_seqs"),
    ) or [])


# The hop-scoped progress markers the queue carries for the slot the LAST hop worked on
# (`_check_expected_progress`). They describe that slot only: judging a slot that
# appeared after it with them would read "the previous review left nothing" as this slot's
# own "review_no_verdict".
_SLOT_PROGRESS_KEYS = ("last_stage", "rounds_before", "revision_before", "last_stop_code")


def _gate_after_settled_step(bundle: dict, settled_slot: dict) -> Optional[tuple[dict, dict]]:
    """The gate for the slot the approval of ``settled_slot`` exposes.

    `_materialize_work_plan_instruction_before_gate` runs before the gate, so it only sees an
    N/T head that is ALREADY the head -- a step the inbox auto-approved (review_count 0). A
    step approved INSIDE the gate (`pass`, or a finite budget's last rework) makes the next
    WorkPlan N/T the head only after that settle, and a reviewed one is then created as
    `pending_review` by the plain path's advance_workflow, which stops on its own
    head_in_progress guard: the instruction's review hop was never decided.

    So after a settle that continues, the same materializer runs once more and the gate is
    derived again, cold (`_SLOT_PROGRESS_KEYS` belong to the settled slot). Returns
    ``(bundle, gate)`` when a DIFFERENT slot is now waiting on the gate, else None -- nothing
    new waits, and the caller's plain path is unchanged. Only a chain hand-off sets the
    materialize flag, so a direct gate call keeps its single derivation.
    """
    if not bundle.get("materialize_instruction_before_gate"):
        return None
    fresh = {key: value for key, value in bundle.items() if key not in _SLOT_PROGRESS_KEYS}
    _materialize_work_plan_instruction_before_gate(fresh)
    gate = resolve_review_gate(fresh)
    slot = gate.get("slot")
    if slot is None or slot.get("doc_id") == (settled_slot or {}).get("doc_id"):
        return None
    logger.info(
        "review gate: approving %s exposed %s (item_seq %s) to the gate as %s",
        (settled_slot or {}).get("doc_id"), slot.get("doc_id"), slot.get("item_seq"),
        gate.get("stage"),
    )
    return fresh, gate


def run_review_gate(group_id: str, bundle: dict, run: dict) -> bool:
    """Derive the gate and act on it. True when a next hop actually started.

    False means the chain was parked (a durable row + a released lease), so the caller must
    NOT clear the handoff row it wrote — that row is now the [이어서 진행] card.

    a settle that continues derives the gate once more (`_gate_after_settled_step`),
    so a reviewed WorkPlan N/T the approval made the head gets its own review hop instead of
    stranding the plain path on head_in_progress. At most two passes: the second pass never
    re-derives again.
    """
    _materialize_work_plan_instruction_before_gate(bundle)
    gate = resolve_review_gate(bundle)
    rederived = False
    while True:
        slot = gate.get("slot")

        # 10-1: the rejection happens first and independently of what comes next, so a
        # "rounds exhausted" stop still leaves the reviewer's findings attached to the document.
        if gate.get("reject_first") and slot is not None:
            result = _svc()._auto_reject(slot, _latest_review_of(slot), bundle)
            if not result.get("ok"):
                run["review_reject_detail"] = result.get("detail")
                _svc()._park_handoff(run, bundle, result["stop_code"])
                return False

        stage = gate.get("stage")
        if stage == "stop":
            _svc()._park_handoff(run, bundle, gate.get("stop_code") or HOP_HANDOFF_FAILED_STOP_CODE)
            return False

        if stage == WORK_HOP_KIND and gate.get("approve_first") and slot is not None:
            if _svc()._settle_gate_pass(group_id, slot, bundle, run) != "continue":
                return False
            if not rederived:
                rederived = True
                after = _gate_after_settled_step(bundle, slot)
                if after is not None:
                    bundle, gate = after
                    continue
        break

    if stage == WORK_HOP_KIND:
        # a TSR head waits on its TS's server run -- no hop, no token.
        from flowgate.ai.invoke.engine.chain import park_for_server_test_run
        if park_for_server_test_run(group_id, bundle, run):
            return False
        # Deliberately NOT re-queued, unlike the two branches below: _finalize_run already
        # ran begin_handoff for this boundary, and the work hop's own inbox self-chain is
        # what queues the hop after it. Queueing here instead would leave a live entry
        # behind a hop that produced nothing, and the engine would re-spawn it forever
        # rather than stopping on no_output_exhausted.
        _svc()._spawn_auto_resume(group_id, {**bundle, "last_stage": WORK_HOP_KIND})
        return True


    if stage in (REVIEW_HOP_KIND, REWORK_HOP_KIND):
        # last_stage / rounds_before / revision_before live ONLY in the memory queue, never
        # in the paused row: a cold start after a restart must reach the DB
        # derivation path, where the absence of these is exactly the right answer.
        queued = {**bundle, "last_stage": stage}
        if stage == REVIEW_HOP_KIND:
            queued["rounds_before"] = int(gate.get("rounds_used") or 0)
        else:
            queued["revision_before"] = int((slot or {}).get("revision_no") or 0)
        _queue_gate_bundle(group_id, queued)
        try:
            if stage == REVIEW_HOP_KIND:
                _svc()._spawn_review_hop(group_id, queued, gate)
            else:
                _svc()._spawn_rework_hop(group_id, queued, gate)
        except AnswerRecordsUnreadable as exc:
            # the hop could not be given the answers it exists to check / apply
            # (or the delivery could not be recorded). Launching it anyway would hand the
            # gate a verdict or a fix that proves nothing about them: held, like the gate's
            # own unreadable history, and nothing was launched.
            _svc().clear_auto_resume(group_id)
            logger.warning("review gate held %s: %s", (slot or {}).get("doc_id"), exc)
            if slot is not None:
                _svc()._log_review_annotation_failure("read", slot, bundle, exc)
            run["review_reject_detail"] = str(exc)
            _svc()._park_handoff(run, bundle, REVIEW_HISTORY_UNREADABLE_STOP_CODE)
            return False
        except Exception:
            _svc().clear_auto_resume(group_id)     # take the intent back out; the caller parks it
            raise
        return True

    return False


def active_review_selection(group_id: Optional[str]) -> tuple[Optional[dict], Optional[dict]]:
    """This group's live [검수] selection, for the inbox boundary (L0008 §2.8).

    The maps ride the RUN, not the token, so the inbox — which only ever sees a token —
    has to ask the engine. (None, None) when no engine run is driving this group, which is
    also the correct answer: a copy-mention chain has nothing to launch a review hop with.
    """
    run = _svc()._active_run_for_group(group_id)
    if run is None:
        return None, None
    return (
        run.get("continuation_review_count_overrides"),
        run.get("continuation_reviewer_overrides"),
    )


def _resumable_reviewer_overrides(
    project_id: str, reviewer_overrides: Optional[dict]
) -> Optional[dict]:
    """Drop reviewers the project no longer has, keep the rest ([edge] resume).

    The counterpart of _resumable_base_provider, and the opposite of the fresh-request rule:
    a NEW request naming a disabled reviewer is a visible 422, because the person is still
    at the screen and can pick again. A resume has nobody to ask, so it degrades that ONE
    entry to the project default reviewer and says so in the log — the review itself is
    never dropped, only the pick.
    """
    if not reviewer_overrides:
        return None
    kept = {
        item_seq: provider_id
        for item_seq, provider_id in reviewer_overrides.items()
        if _provider_enabled(project_id, provider_id)
    }
    dropped = sorted(set(reviewer_overrides) - set(kept))
    if dropped:
        logger.warning(
            "paused chain reviewer(s) %s are no longer enabled — resuming with the project "
            "default reviewer for item_seq %s",
            sorted({reviewer_overrides[k] for k in dropped}), ", ".join(dropped),
        )
    return kept or None


# Document-scoped review loop. Kept parallel to resolve_review_gate:
# the continuous workflow gate has deliberately not been changed.
DOCUMENT_NOT_SUBMITTED_CODE = "document_not_submitted"


def compute_review_baseline(doc_id: str) -> dict:
    from flowgate.workspace.document.repository import document_reviews as db_reviews
    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        raise _http_error(404, "document_not_found", "Document disappeared before review-loop start.")
    if not (doc.get("doc_review_status") or ""):
        # No review status at all: the `('', 'submit')` transition never ran, so the
        # document is not in review. A loop started here can review it, but its `issues`
        # can never become a rejection (DOC_REVIEW_TRANSITIONS has no `('', 'reject')`),
        # and nothing the loop does can submit it. Refuse the start -- every new loop
        # (the AI invoke route and the Graph card's execution.request_loop) reads this.
        raise _http_error(
            409, DOCUMENT_NOT_SUBMITTED_CODE,
            "Document has no review status (not submitted); a review loop cannot start.",
        )
    reviews = db_reviews.list_by_doc(doc_id) or []
    latest_id = max((int(item.get("id") or 0) for item in reviews), default=0)
    # The document's current review status is the single source of truth for a
    # new loop's first stage. Historical findings remain available to later
    # prompt/history construction, but must not reopen a revised document in rework.
    starts_with_rework = doc.get("doc_review_status") == "rejected"
    return {"review_baseline_id": latest_id, "starts_with_rework": starts_with_rework, "baseline_revision_no": int(doc.get("revision_no") or 0)}


# WP-4 (a person's work plan reviewed by AI, the discussion seq 8): a document review loop asked for with no
# rework AI (``rework_provider_id`` None — the Graph card stage of a work plan a person writes) is the author's to
# revise: its review never hands the document to a rework hop. Each submission of the author is its own loop with one
# review (``review_count`` 1), so the loop's own rounds are those of that submission alone. No migration (the schema is
# unchanged): the loop row keeps ``rework_provider_id`` NOT NULL, so admission stores the reviewer there — never used,
# no rework hop is ever taken — and the run carries the fact (``review_loop_author_revision``); a Graph replay asks
# again from its execution journal, which keeps the loop as it was asked. The stop on ``issues`` is told by its
# ``stop_detail`` (as ``stop_for_checkpoint_failure`` tells its cause) under the existing ``review_count_exhausted``:
# the stop_reason CHECK (migration 107) lists no new value, and the submission's one review is indeed spent.
AUTHOR_REVISION_STOP_DETAIL = "awaiting_author_revision"
AUTHOR_REVISION_STOP_REASON = "review_count_exhausted"
AUTHOR_REVISION_REWORK_START_CODE = "review_loop_rework_without_reworker"


def author_revision_loop(loop: Optional[dict]) -> bool:
    """WP-4: a loop asked for with no rework AI — its author revises."""
    return loop is not None and not loop.get("rework_provider_id")


def admit_author_revision_loop(loop: dict, initial_stage: str) -> bool:
    """WP-4, at admission: True for a loop with no rework AI, whose stored row then takes its reviewer in the
    rework column (``loop`` is admission's own copy). Its start in rework — the document is rejected
    (``compute_review_baseline`` ``starts_with_rework``) — is refused (409): with no rework AI that first hop would be
    an AI rework of the author's document."""
    if not author_revision_loop(loop):
        return False
    if initial_stage == REWORK_HOP_KIND:
        raise _http_error(409, AUTHOR_REVISION_REWORK_START_CODE,
                          "A review loop with no rework AI does not start on a rejected document.")
    loop["rework_provider_id"] = loop["reviewer_provider_id"]
    return True


def resolve_loop_provider(bundle: dict, stage: str) -> str:
    if stage == REVIEW_HOP_KIND:
        return bundle["reviewer_provider_id"]
    if stage == REWORK_HOP_KIND:
        return bundle["rework_provider_id"]
    raise ValueError(f"unknown document review-loop stage: {stage}")


def _document_loop_review_view(bundle: dict, reviews: list[dict]) -> tuple[list[dict], dict | None]:
    """Return this loop's review ROUNDS (newest first) and the newest verdict it owns.

    Ownership is the run id: a verdict written by another run -- a restart orphan's zombie
    worker, a human-triggered review -- never stands in for this loop's own round, however
    new it is. The baseline-only branch stays limited to cold restores of legacy loop
    rows/bundles that predate review provenance.

    The ROUND key is `revision_no`, never `attempt_no`. `attempt_no` cannot
    be a round key: `_execute_provider_chain` recomputes it as `len(fallback_history) + 1` on
    every provider launch, so a run whose provider starts normally snapshots the SAME
    `attempt_no = 1` onto every review row it ever writes. Collapsing by it folded every
    round into one, `rounds_used` was pinned at 1, and `review_count` 2/3 could never be
    reached -- the loop ran until the total timeout. `revision_no` IS the round: the gate
    only leaves a rework hop once `doc.revision_no` has moved past the last review's, so two
    review rows share a revision exactly when they belong to the same round (a duplicate
    delivery, or a retried hop) and differ whenever a real round boundary was crossed.

    That same-revision collapse is READ-SIDE TOLERANCE, not a licence (the earlier implementation section
    6). Writing two verdicts into one round is not normal and is no longer possible: the
    registration barrier (`db/document_review_rounds.py`) refuses the second INSERT for a
    given (review_run_id, doc_id, revision_no). What survives here is the ability to read
    a database that already contains such rows -- every deployment predating that barrier
    does, and a restart must not walk into a broken state machine over history it cannot
    change. So the collapse stays, and stays tested; it just no longer describes anything
    this server writes.
    """
    baseline = int(bundle.get("review_baseline_id") or 0)
    after_baseline = [
        review for review in reviews if int(review.get("id") or 0) > baseline
    ]
    run_id = bundle.get("review_run_id")
    legacy_shape = bool(after_baseline) and all(
        "review_run_id" not in review and "attempt_no" not in review
        for review in after_baseline
    )
    if not run_id or legacy_shape:
        history = sorted(after_baseline, key=lambda item: int(item.get("id") or 0), reverse=True)
        return history, (history[0] if history else None)

    # Only Graph replay supplies predecessor identities from its durable execution journal.
    # Ordinary loops retain their single-run provenance filter.
    owners = {run_id, *(bundle.get("graph_review_run_ids") or [])}
    owned = [review for review in after_baseline if review.get("review_run_id") in owners]
    # Newest round first. Inside one round the highest attempt (then the newest row) is the
    # verdict that round ended on, so a late verdict from an earlier attempt of the SAME
    # round can never displace it.
    owned.sort(
        key=lambda item: (
            int(item.get("revision_no") or 0),
            int(item.get("attempt_no") or 0),
            int(item.get("id") or 0),
        ),
        reverse=True,
    )
    history = []
    seen_revisions = set()
    for review in owned:
        revision = int(review.get("revision_no") or 0)
        if revision in seen_revisions:
            continue
        seen_revisions.add(revision)
        history.append(review)
    return history, (history[0] if history else None)


def _document_loop_counted_rounds(current: list[dict], excluded_review_ids) -> int:
    """How many of the loop's review ROUNDS (``_document_loop_review_view``) count against its review_count.

    (A2, R A-3 "rejections caused by questions do not count toward the review budget"): a round whose verdict
    carries an explicit question-wait cause marker (``db.review_count_exclusions``, written when that verdict's hop
    ended -- ``question_loop_wait.classify_parked_review`` / ``classify_answer_check_review``) is left out of the COUNT
    only. It stays in ``current``: it is still its round's verdict for the rejection and the rework, the stall check,
    the progress check (``check_expected_progress`` keeps ``len(current)``) and ``round_no``. No marker -- every legacy
    row, every verdict with a defect of its own -- counts exactly as before."""
    excluded = {int(i) for i in excluded_review_ids or ()}
    if not excluded:
        return len(current)
    return sum(1 for review in current if int(review.get("id") or 0) not in excluded)


def loop_question_wait_sec(loop_run_ids, now: datetime) -> int:
    """Seconds the loop carried by ``loop_run_ids`` (the run's Graph predecessors) waited for its questions -- moved out
    of its total deadline and stage timeouts. 0 when unknown (counted as before)."""
    if not loop_run_ids:
        return 0
    try:
        from flowgate.flow.card.settings.wait import question_loop as question_loop_wait

        return question_loop_wait.excluded_wait_seconds(loop_run_ids, now)
    except Exception:  # noqa: BLE001 — never a longer budget on what could not be read
        logger.warning("loop question wait time unreadable for %s", loop_run_ids, exc_info=True)
        return 0


def _loop_count_exclusions(doc_ref: Optional[str]) -> set[int]:
    """The ids of ``doc_ref``'s reviews marked question-caused; an unreadable / missing store marks nothing (every
    round counts, as before -- the loop can only stop earlier, never run past its review_count)."""
    if not doc_ref:
        return set()
    try:
        from flowgate.delivery.report.repository import review_count_exclusions as db_exclusions

        if not db_exclusions.available():
            return set()
        return db_exclusions.review_ids_by_doc(doc_ref)
    except Exception:  # noqa: BLE001
        logger.warning("review count exclusions unreadable for %s; every round counts", doc_ref, exc_info=True)
        return set()


def check_expected_progress(bundle: dict, doc: dict, reviews: list[dict]) -> bool:
    """Verify the just-finished hop, never progress left by an earlier round."""
    kind = bundle.get("last_hop_kind")
    current, latest = _document_loop_review_view(bundle, reviews)
    if kind == REVIEW_HOP_KIND:
        # This round's verdict must EXIST, and the rounds are counted rather than guessed.
        # `latest is not None` was satisfied by ANY earlier round's leftover row, so a review
        # hop that produced nothing at all still read as progress (the review F1, side
        # effect 1). One owned round per completed review round is the whole invariant.
        return len(current) >= max(1, int(bundle.get("round_no") or 1))
    if kind == REWORK_HOP_KIND:
        if not current and bundle.get("starts_with_rework") and doc.get("doc_review_status") != "rejected":
            # F57 ⓪ rule 1: the writer's answer rework (a start in rework on a document no review rejected) read the
            # answers; a document it left unchanged is its answer too — done, never the same rework again
            return True
        latest = latest or (current[0] if current else {})
        expected_revision = int(
            latest.get("revision_no") or bundle.get("baseline_revision_no") or 0
        )
        return int(doc.get("revision_no") or 0) > expected_revision
    return True


AUTO_REJECT_FAILED_STOP_DETAIL = "automatic rejection failed"


ANSWER_REWORK_DONE_DETAIL = "answer rework done (the card has no review)"     # F57 ⓪ rule 1


def _answer_rework_only(run: dict) -> bool:
    """F57 ⓪ rule 1: the loop run's Graph execution was requested as a no-review card's answer rework (the Graph's
    ``answer_rework_only``). False without a Graph execution or on a failed read (the loop then goes on as a review
    loop: never an approval without its rework)."""
    exec_id = run.get("graph_exec_id")
    if not exec_id:
        return False
    try:
        from flowgate.flow.graph.ports import graph_execution_hooks  # noqa: PLC0415

        return bool(graph_execution_hooks.call("answer_rework_only", exec_id))
    except Exception:  # noqa: BLE001
        logger.warning("answer rework flag read failed run=%s", run.get("run_id"), exc_info=True)
        return False


def resolve_document_review_loop_gate(bundle: dict) -> dict:
    """Return the next persisted stage, or a terminal stopped state."""
    now = bundle.get("now")
    reviews = list(bundle.get("reviews") or [])
    current, owned_latest = _document_loop_review_view(bundle, reviews)
    latest = owned_latest or {}
    history_latest = current[0] if current else {}
    common = {"round_no": max(1, int(bundle.get("round_no") or 1)), "stop_reason": None, "stop_detail": None}
    if latest.get("verdict") == "pass":
        return {**common, "current_stage": "stopped", "stop_reason": "review_passed"}
    # hold is a durable human stop, never an automatic rejection/rework, and it
    # must be read before every branch below that could otherwise walk a rework hop past
    # it. _checkpoint_document_review_loop_tx never rejects a hold
    # verdict, so `doc.revision_no` cannot have moved because of it either.
    if latest.get("verdict") == "hold":
        return {**common, "current_stage": "stopped", "stop_reason": REVIEW_VERDICT_HOLD_STOP_CODE, "stop_detail": "reviewer returned hold"}
    if (
        latest
        and len(current) >= REVIEW_STALL_ROUNDS
        and (current[0].get("verdict") or "").lower() == "issues"
        and (current[1].get("verdict") or "").lower() == "issues"
        and (_loop_finding_count(current[0]) or 0) > 0
        and (_loop_finding_count(current[1]) or 0) > 0
        and oracle.review_finding_digest(current[0]) == oracle.review_finding_digest(current[1])
    ):
        return {
            **common, "current_stage": "stopped",
            "stop_reason": REVIEW_STALLED_STOP_CODE,
            "stop_detail": "consecutive review rounds returned the same findings",
        }
    if bundle.get("document_missing"):
        return {**common, "current_stage": "stopped", "stop_reason": "retry_exhausted", "stop_detail": "target document no longer exists"}
    if bundle.get("transition_failed"):
        # The review hop itself succeeded; only turning its `issues` into a real rejection
        # failed (a document whose review status admits no `reject`, or an issuer without
        # document.reject). Retrying cannot fix that: the stage the retry reserves is the
        # REVIEW hop again, so the same revision is reviewed over and over while the
        # document is never rejected and no rework is ever taken. Stop here instead, the
        # same way the sibling gate parks on a failed rejection (run_review_gate), under the
        # existing `retry_exhausted` reason with the rejection failure as stop_detail (as
        # stop_for_checkpoint_failure does), so no new stop_reason / CHECK migration.
        detail = bundle.get("failure_detail") or "unknown error"
        return {
            **common, "current_stage": "stopped", "stop_reason": "retry_exhausted",
            "stop_detail": f"{AUTO_REJECT_FAILED_STOP_DETAIL}: {detail}"[:480],
            "attempts_used": int(bundle.get("attempts_used") or 0),
        }
    if bundle.get("remote_final_failure"):
        # The worker ends this run on the same signal; no worker remains to
        # execute a reserved retry. Close in the checkpoint transaction now.
        remote = bundle["remote_final_failure"]
        cause = (next((remote.get(key) for key in ("cause", "reason", "code") if remote.get(key)), None)
                 if isinstance(remote, dict) else None)
        detail = cause or bundle.get("failure_detail") or "remote final failure"
        return {
            **common, "current_stage": "stopped", "stop_reason": "retry_exhausted",
            "stop_detail": f"remote final failure: {detail}"[:480],
            "attempts_used": int(bundle.get("attempts_used") or 0),
        }
    if bundle.get("last_hop_outcome") == "failed" or bundle.get("history_lookup_failed"):
        used = int(bundle.get("attempts_used") or 0)
        maximum = int(bundle.get("failure_restart_max_attempts") or 0)
        if maximum == -1 or used <= maximum:
            return {**common, "current_stage": bundle.get("current_stage") or bundle.get("last_hop_kind") or REVIEW_HOP_KIND, "attempts_used": used}
        return {**common, "current_stage": "stopped", "stop_reason": "retry_exhausted", "stop_detail": bundle.get("failure_detail") or "stage retry budget exhausted", "attempts_used": used}
    if now is not None and bundle.get("deadline_at") is not None and now >= bundle["deadline_at"]:
        return {**common, "current_stage": "stopped", "stop_reason": "total_timeout", "stop_detail": "document review loop deadline reached"}
    rounds_used = len(current)
    # (A2): only the limit reads the counted rounds; ``rounds_used`` stays the progress
    # coordinate (round_no) below.
    rounds_counted = _document_loop_counted_rounds(current, bundle.get("count_excluded_review_ids"))
    limit = resolve_round_limit(int(bundle["review_count"]))
    doc = bundle.get("doc") or {}
    # A rework whose revision has moved past what the last-seen review (or, when nothing
    # has been reviewed under this run yet, the loop's own baseline) recorded is a
    # completed rework -- checked BEFORE the rounds_used==0 branch below so a rejected-start
    # loop's first hop (rework, with no review row posted yet) reaches review round 1
    # exactly once instead of being read as "nothing has happened" and repeating the same
    # rework forever.
    if bundle.get("answer_rework_only") and bundle.get("last_hop_kind") == REWORK_HOP_KIND \
            and bundle.get("last_hop_outcome") == "succeeded":
        # F57 ⓪ rule 1 (0057 0001-R 4.3.1, Q-1): a card with no review whose writer's questions were answered — the
        # writer reworked with the answers (its revision moved or not); the card approves next, no review round runs
        return {**common, "current_stage": "stopped", "stop_reason": "review_passed",
                "stop_detail": ANSWER_REWORK_DONE_DETAIL}
    if (
        bundle.get("last_hop_kind") == REWORK_HOP_KIND
        and bundle.get("last_hop_outcome") == "succeeded"
        and int(doc.get("revision_no") or 0) > int(history_latest.get("revision_no") or bundle.get("baseline_revision_no") or 0)
    ):
        if limit != REVIEW_ROUNDS_NO_LIMIT and rounds_counted >= limit:
            detail = f"review count {limit} exhausted"
            if rounds_counted != rounds_used:
                detail += f" ({rounds_used - rounds_counted} question-caused review(s) not counted)"
            return {**common, "current_stage": "stopped", "stop_reason": "review_count_exhausted", "stop_detail": detail}
        return {**common, "current_stage": REVIEW_HOP_KIND, "attempts_used": 0}
    if rounds_used == 0:
        if (bundle.get("starts_with_rework") and doc.get("doc_review_status") != "rejected"
                and bundle.get("last_hop_kind") == REWORK_HOP_KIND and bundle.get("last_hop_outcome") == "succeeded"):
            # F57 ⓪ rule 1: the rework that took a question's answers (a start in rework on a document no review
            # rejected) ran and changed no revision: it is done — review it, never the same rework again
            return {**common, "current_stage": REVIEW_HOP_KIND, "attempts_used": 0}
        stage = REWORK_HOP_KIND if bundle.get("starts_with_rework") else REVIEW_HOP_KIND
        return {**common, "current_stage": stage, "attempts_used": 0}
    # Only 'issues' is a real rejection here: 'pass' returned at the top of this function
    # and 'hold' returned just below it.
    if latest.get("verdict") == "issues":
        if bundle.get("author_revision"):
            # WP-4: no rework AI — the rejection above (``_auto_reject``) stands and the loop ends; its author
            # revises and submits again, which starts a loop of its own.
            return {**common, "current_stage": "stopped", "stop_reason": AUTHOR_REVISION_STOP_REASON,
                    "stop_detail": AUTHOR_REVISION_STOP_DETAIL}
        return {**common, "current_stage": REWORK_HOP_KIND, "round_no": rounds_used + 1, "attempts_used": 0}
    if int(doc.get("revision_no") or 0) > int(history_latest.get("revision_no") or bundle.get("baseline_revision_no") or 0):
        return {**common, "current_stage": REVIEW_HOP_KIND, "round_no": rounds_used + 1, "attempts_used": 0}
    return {**common, "current_stage": bundle.get("current_stage") or REVIEW_HOP_KIND, "attempts_used": int(bundle.get("attempts_used") or 0)}


def _loop_deadline(value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    return None


def loop_stage_timeout_sec(loop: dict, stage: str, now: datetime, *, question_wait_sec: int = 0) -> int:
    """This hop's real execution budget.

    `rework_timeout_sec` was stored on every document review loop row and offered on the
    UI's duration picker, but nothing downstream ever read it back: the run's actual
    `timeout_sec` / `deadline_at` were computed once, at admission, from the generic
    per-hop formula and then left untouched across every in-process stage switch the
    worker makes (`_worker` reissues the token and swaps the provider, never the clock).
    A 30-minute pick and a 2-hour pick produced the identical budget.

    The review stage keeps the engine's own HOP_TIMEOUT_SEC -- this T's contract is about
    `rework_timeout_sec` specifically, and the review side has no user-facing pick to wire
    up. Either stage's budget is clamped to whatever remains of the loop's own
    `total_timeout_sec` deadline so a generous per-hop pick can never outlive the loop
    that owns it; the floor of 1 keeps a hop the gate already allowed to start (it stops
    the loop itself once remaining reaches zero) from ever receiving a non-positive
    budget from a `now` a few milliseconds later than the gate's own read.

    ``question_wait_sec`` (A2, ``loop_question_wait_sec``): the time the loop
    spent parked for its questions moves the deadline by that much -- waiting is not execution time.
    """
    base = int(loop["rework_timeout_sec"]) if stage == REWORK_HOP_KIND else HOP_TIMEOUT_SEC
    deadline = _loop_deadline(loop.get("deadline_at"))
    if deadline is None:
        return base
    deadline += timedelta(seconds=max(0, int(question_wait_sec or 0)))
    remaining = int((deadline - now).total_seconds())
    return max(1, min(base, remaining))


def _insert_document_review_loop(run: dict) -> None:
    loop = run.get("document_review_loop")
    if not loop:
        return
    from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as db_loops
    db_loops.insert({
        **loop,
        "run_id": run["run_id"],
        "group_id": run["group_id"],
        "doc_ref": run["doc_ref"],
    })
    if run.get("graph_exec_id") and run.get("graph_review_run_ids"):
        # the run of a loop resumed after its questions takes the loop over; the parked
        # run's wait is resumed and its loop row closed as handed on (never raises).
        from flowgate.flow.card.settings.wait import question_loop as question_loop_wait
        question_loop_wait.on_successor_admitted(run)


def _restore_document_review_loop(run_id: str) -> dict | None:
    """The durable loop row for a run this process no longer holds, or None.

    Best-effort, like every other durable read `_run_detail_from_row` depends on
    (`_paused_row_stop_reason` is the same shape): a run that never carried a
    review loop, and a store this call cannot reach, both answer None. Raising
    here would turn a plain detail lookup for an ORDINARY run into a 500 just
    because the loop table could not be read.
    """
    try:
        from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as db_loops

        return db_loops.get(run_id)
    except Exception:  # noqa: BLE001 — a card is an aid, not the lookup
        logger.warning("document review-loop restore failed for %s", run_id, exc_info=True)
        return None


def _checkpoint_document_review_loop(run: dict) -> dict | None:
    """Atomically reject a non-pass review and reserve the durable successor stage."""
    with _svc().get_store().transaction():
        loop = _checkpoint_document_review_loop_tx(run)
    _classify_question_caused_review(run, loop)
    return loop


def _classify_question_caused_review(run: dict, loop: dict | None) -> None:
    """(A2): after the checkpoint committed, the first review of a run resumed from its
    rework's questions may be question-caused (``question_loop_wait.classify_answer_check_review``). Outside the
    checkpoint transaction on purpose: a marker that cannot be written leaves the verdict counted, never a failed
    checkpoint. Only Graph runs resumed from a wait have predecessors to look at; never raises."""
    if not loop or not run.get("graph_review_run_ids"):
        return
    try:
        from flowgate.flow.card.settings.wait import question_loop as question_loop_wait

        question_loop_wait.classify_answer_check_review(run, loop)
    except Exception:  # noqa: BLE001
        logger.warning("question-caused review classification failed for %s", run.get("run_id"), exc_info=True)


def recheck_review_hop_before_retry(run: dict) -> dict | None:
    """Last look for this round's verdict before a second reviewer is launched.

    The checkpoint reserves another REVIEW stage when the hop it
    just judged left no durable verdict it owns. Between that judgement and the relaunch
    a verdict can still land -- the provider's own POST /inbox commits on a different
    connection, and the checkpoint read its snapshot before that commit. Launching
    anyway spends a second token and a second provider to write a second verdict for a
    round that already has one.

    So the same question is asked once more here, on a connection opened AFTER the
    checkpoint's, using the same ownership rule the checkpoint uses
    (``_document_loop_review_view`` -> ``check_expected_progress``, keyed on
    ``review_run_id`` + ``revision_no``). This is deliberately NOT a second re-read
    inside the checkpoint's own transaction: under MySQL's REPEATABLE READ a repeated
    SELECT there returns the same snapshot and could never see the late commit.

    Returns the updated loop row when the verdict turned up -- the caller continues with
    whatever stage the gate resolved from it (rework, or a terminal stop) -- and None
    when there is still nothing, which means the retry it was about to run is genuine
    and proceeds untouched. Nothing is written in the None case.
    """
    with _svc().get_store().transaction():
        loop = _checkpoint_document_review_loop_tx(run, late_recheck=True)
    if loop is not None:
        _classify_question_caused_review(run, loop)
    return loop


CHECKPOINT_FAILURE_STOP_DETAIL = "loop checkpoint could not be written"


def force_stop_loop_after_checkpoint_failure(run: dict, error: BaseException | None = None) -> bool:
    """Close an active loop whose checkpoint refuses to be written.

    The worker calls the checkpoint without exception protection and `_finalize_run` retries
    it once; when BOTH fail, the loop row keeps `current_stage='review'` with no stop_reason
    while the group lease is released a few lines later. After that release the restart
    recovery path (`startup_recover_leases` -> `_record_orphaned_lease_run` ->
    `stop_for_restart_orphan`) has no lease to find, so the row is unreachable forever and
    only a human dismissing the card hides it -- the exact zombie the review called a FAIL,
    reappearing where the the earlier implementation recovery cannot reach it.

    So the loop is brought to a terminal state HERE, before the release, with the existing
    `retry_exhausted` reason and a stop_detail naming the cause. Whatever unexpected value a
    future gate returns, the loop still ends; the write is a compare-and-swap, so a loop that
    quietly succeeded elsewhere is never relabelled, and every failure is swallowed -- this
    is a safety net, never a new way for finalize to raise.
    """
    loop = run.get("document_review_loop")
    if not loop or loop.get("current_stage") == "stopped":
        return False
    try:
        from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as db_loops

        detail = CHECKPOINT_FAILURE_STOP_DETAIL
        if error is not None:
            detail = f"{detail}: {error}"[:480]
        stopped = db_loops.stop_for_checkpoint_failure(run["run_id"], detail=detail)
        if stopped:
            logger.warning(
                "document review-loop closed as retry_exhausted after checkpoint failure for %s",
                run["run_id"],
            )
            latest = db_loops.get(run["run_id"])
            if latest is not None:
                run["document_review_loop"] = latest
        return stopped
    except Exception:  # noqa: BLE001 — the last line of defence never raises
        logger.exception(
            "document review-loop force stop failed for %s", run.get("run_id")
        )
        return False


ABANDONED_RUN_STOP_DETAIL = "run abandoned by post-process recovery"
UNOWNED_LOOP_STOP_DETAIL = "review loop has no live run, lease or hand-off"
UNOWNED_LOOP_DEADLINE_STOP_DETAIL = "document review loop deadline reached with no live run, lease or hand-off"


def force_stop_loop_after_abandon(run: dict, *, stop_code: str | None = None) -> bool:
    """Close the loop of a run the worker's post-process recovery abandoned.

    `worker._start_post_process_recovery` finishes such a run and releases its lease, but
    nothing closed its loop row: `review_loop_active` kept answering True (card locked,
    shown as running) and, with the lease gone, restart recovery could not reach it
    either. Same safety-net shape as force_stop_loop_after_checkpoint_failure: a CAS that
    never relabels a terminal loop, and every failure is swallowed.

    Ownership comes first, exactly as terminal.cleanup checks it: when this process cannot
    confirm it still owns the run id, the row may belong to another execution and is left
    alone (cleanup then records `terminal_cleanup_errors.identity` for the operator).
    """
    loop = run.get("document_review_loop")
    if not loop or loop.get("current_stage") == "stopped":
        return False
    try:
        from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as db_loops
        from flowgate.ai.invoke.repository.ai_run_identity import assert_owner

        try:
            assert_owner(run)
        except Exception:  # noqa: BLE001 — not ours to close
            return False

        detail = ABANDONED_RUN_STOP_DETAIL
        if stop_code:
            detail = f"{detail}: {stop_code}"[:480]
        stopped = db_loops.stop_for_abandoned_run(run["run_id"], detail=detail)
        if stopped:
            logger.warning(
                "document review-loop closed as retry_exhausted after run abandon for %s",
                run["run_id"],
            )
            latest = db_loops.get(run["run_id"])
            if latest is not None:
                run["document_review_loop"] = latest
        return stopped
    except Exception:  # noqa: BLE001 — the last line of defence never raises
        logger.exception(
            "document review-loop abandon stop failed for %s", run.get("run_id")
        )
        return False


def _hop_left_open_questions(run: dict) -> bool:
    """a Graph loop's run that still has questions it asked open (the hop that just ended
    will park, ``question_loop_wait.park``). Only Graph loops park; a failed read answers False (counted as before)."""
    if not run.get("graph_exec_id") or not run.get("group_id") or not run.get("run_id"):
        return False
    try:
        from flowgate.flow.card.settings.wait import question_loop as question_loop_wait
        if not question_loop_wait.available():
            return False
        from flowgate.ai.invoke.engine.finalize import open_questions_raised_by_run
        return bool(open_questions_raised_by_run(run["group_id"], run["run_id"]))
    except Exception:  # noqa: BLE001
        logger.warning("loop checkpoint question read failed for %s", run.get("run_id"), exc_info=True)
        return False


def _checkpoint_document_review_loop_tx(run: dict, *, late_recheck: bool = False) -> dict | None:
    """Transaction body for one completed document-review-loop hop.

    ``late_recheck`` re-resolves the PREVIOUS review hop instead of a new one (0583
    entered through:func:`recheck_review_hop_before_retry`). It is not
    a hop of its own: nothing about the run changed, so no attempt is counted, and the
    only question asked is whether the verdict that hop was judged not to have produced
    has since become durable. When it still has not, the row is left exactly as the
    checkpoint wrote it and None says "the retry you were about to run is real".
    """
    loop = run.get("document_review_loop")
    if not loop or loop.get("current_stage") == "stopped":
        return loop
    from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as db_loops
    from flowgate.workspace.document.repository import document_reviews as db_reviews

    persisted = db_loops.get(run["run_id"])
    if persisted is None:
        raise RuntimeError(f"missing document review loop row for {run['run_id']}")
    doc = db_docs.get_by_id(persisted["doc_ref"])
    reviews = db_reviews.list_by_doc(persisted["doc_ref"]) or []
    stage = persisted["current_stage"]
    succeeded = run.get("outcome") == "complete"
    attempts = int(persisted.get("attempts_used") or 0) + 1
    now = datetime.now(timezone.utc)
    deadline = _loop_deadline(persisted.get("deadline_at"))
    question_wait_sec = loop_question_wait_sec(run.get("graph_review_run_ids"), now) if deadline is not None else 0
    if late_recheck:
        if (
            persisted.get("current_stage") != REVIEW_HOP_KIND
            or persisted.get("last_hop_kind") != REVIEW_HOP_KIND
            or persisted.get("last_hop_outcome") != "failed"
        ):
            # Only the "review hop produced nothing, review reserved again" shape is a
            # retry this can pre-empt. Anything else is not this function's business.
            return None
        stage = REVIEW_HOP_KIND
        succeeded = True
        attempts = int(persisted.get("attempts_used") or 0)
    bundle = {
        **persisted,
        "doc": doc or {},
        "reviews": reviews,
        "document_missing": doc is None,
        "last_hop_kind": stage,
        "last_hop_outcome": "succeeded" if succeeded else "failed",
        "attempts_used": attempts,
        "failure_detail": run.get("last_message") or run.get("end_reason"),
        "remote_final_failure": run.get("remote_final_failure"),
        "now": now,
        # (A2): the time the loop spent parked for its questions is not loop time.
        "deadline_at": (deadline + timedelta(seconds=question_wait_sec)) if deadline is not None else None,
        "question_wait_sec": question_wait_sec,
        # The review registration snapshots this exact run id into document_reviews, so
        # carrying it here makes "the rows this loop owns" the same set on both sides.
        # `attempt_no` is deliberately NOT carried any more: it never changes inside a run,
        # so it can neither name a round nor a hop.
        "review_run_id": run["run_id"],
        "graph_review_run_ids": run.get("graph_review_run_ids") or [],
        "author_revision": bool(run.get("review_loop_author_revision")),     # WP-4
        # F57 ⓪ rule 1: a no-review card's answer rework loop ends passed after its rework (``fields.answer_rework_loop``)
        "answer_rework_only": _answer_rework_only(run),
    }
    if succeeded and not check_expected_progress(bundle, doc or {}, reviews):
        if late_recheck:
            # Still nothing after a fresh read: the hop really did produce no verdict,
            # so the reserved retry stands and this call writes nothing at all.
            return None
        bundle["last_hop_outcome"] = "failed"
        bundle["failure_detail"] = f"{stage} hop produced no expected durable progress"
    if not late_recheck and bundle["last_hop_outcome"] == "failed" and _hop_left_open_questions(run):
        # a Graph hop that ended with questions it asked still open
        # and nothing else to show is a question wait, not a failed attempt: the same stage is reserved without
        # spending the stage retry budget, and the worker parks the loop before that stage starts
        # (question_loop_wait.park).
        bundle["attempts_used"] = int(persisted.get("attempts_used") or 0)
        bundle["failure_detail"] = f"{stage} hop waits for its questions"

    # A successful review with a new non-pass verdict must become a real document
    # rejection before the rework stage is made visible. Both writes share the outer
    # transaction, so a checkpoint failure rolls the rejection back as well.
    current_reviews, latest_review = _document_loop_review_view(bundle, reviews)
    slot = {
        "doc_id": persisted["doc_ref"],
        "revision_no": int((doc or {}).get("revision_no") or 0),
        "review_status": (doc or {}).get("doc_review_status") or "",
        # the sibling gate `resolve_review_gate` has always
        # ANDed the document's momentary status with THIS review row's identity, because
        # `('rejected','submit') -> 'revised'` erases the status a landed rework leaves
        # behind. The document-review loop read the status alone, so once the status had
        # moved on, the same review row was a rejection candidate all over again.
        "rejection_history": _parse_rejection_history((doc or {}).get("rejection_history")),
    }
    # only 'issues' is a real rejection. 'hold' must never reach _auto_reject --
    # it is a durable human stop, and rejecting the document out from under it would make
    # the next hop a rework nobody asked for.
    if (
        stage == REVIEW_HOP_KIND
        and bundle["last_hop_outcome"] == "succeeded"
        and latest_review is not None
        and (latest_review.get("verdict") or "").lower() == "issues"
        and slot["review_status"] != "rejected"
        and not _review_already_rejected(latest_review, slot, run.get("api_base_url"))
    ):
        rejection = _svc()._auto_reject(slot, latest_review, {
            "issued_to": run.get("issued_to"),
            "api_base_url": run.get("api_base_url"),
        })
        if not rejection.get("ok"):
            bundle["transition_failed"] = True
            bundle["last_hop_outcome"] = "failed"
            bundle["failure_detail"] = rejection.get("detail") or rejection.get("stop_code")
        else:
            doc = db_docs.get_by_id(persisted["doc_ref"])
            bundle["doc"] = doc or {}
            # the continuous-review auto-reject above writes
            # straight into documents.rejection_history via transition_document_review,
            # the SAME canonical writer the human [반려] button uses, but (unlike that
            # button's own route handler) never told any open tab. DocHeader's
            # fg:doc_review_status_changed listener is what applies a fresh
            # rejection_history onto the open document reactively (MainPanel/DocInfoPanel
            # read off that same doc object), so without this broadcast the sidebar's
            # AI review/rejection feed stayed exactly as it was until a manual refresh/reopen.
            # Queued through after_commit — this whole function runs inside the caller's
            # transaction() frame, and broadcasting before it actually commits would tell
            # an open tab about a rejection that a later failure in this same transaction
            # could still roll back.
            from flowgate.infra.db import connection as db_connection
            # this payload reaches DocHeader's fg:doc_review_status_changed
            # listener, which REPLACES the open tab's whole (already-enriched, from GET
            # /document) rejection_history array with whatever this carries -- the raw
            # parse below used to null out the just-recorded automatic rejection's own
            # provider (rejection_provider) until the next manual reload. Same enrichment
            # GET /document runs (pipeline_service.enrich_rejection_history_provenance).
            from flowgate.flow.workflow.pipeline.service import (
                enrich_rejection_history_provenance,
            )
            _reject_broadcast_payload = {
                "doc_id": persisted["doc_ref"],
                "prev_status": slot["review_status"],
                "next_status": (doc or {}).get("doc_review_status"),
                "rejection_reason": (doc or {}).get("rejection_reason"),
                "rejection_history": enrich_rejection_history_provenance(
                    _parse_rejection_history((doc or {}).get("rejection_history"))
                ),
            }

            def _broadcast_reject() -> None:
                _svc()._broadcast(run, "doc_review_status_changed", _reject_broadcast_payload)

            if not db_connection.after_commit(_broadcast_reject):
                _broadcast_reject()

    # (A2): the verdicts marked question-caused are left out of the review count only.
    bundle["count_excluded_review_ids"] = _loop_count_exclusions(persisted["doc_ref"])
    resolved = resolve_document_review_loop_gate(bundle)
    updates = {
        "round_no": resolved["round_no"],
        "current_stage": resolved["current_stage"],
        "stop_reason": resolved.get("stop_reason"),
        "stop_detail": resolved.get("stop_detail"),
        "last_hop_kind": stage,
        "last_hop_outcome": bundle["last_hop_outcome"],
        "attempts_used": int(resolved.get("attempts_used") or 0),
    }
    expected_round_no = int(persisted["round_no"])
    expected_updated_at = persisted["updated_at"]
    changed, latest = db_loops.checkpoint(
        run["run_id"],
        expected_round_no=expected_round_no,
        expected_stage=stage,
        expected_updated_at=expected_updated_at,
        **updates,
    )
    log_fields = {
        "run_id": run["run_id"],
        "expected_round_no": expected_round_no,
        "expected_stage": stage,
        "expected_updated_at": expected_updated_at,
        "latest_round_no": (latest or {}).get("round_no"),
        "latest_stage": (latest or {}).get("current_stage"),
        "latest_updated_at": (latest or {}).get("updated_at"),
    }
    if changed:
        logger.info("document review-loop checkpoint CAS hit", extra=log_fields)
    else:
        logger.warning("document review-loop checkpoint CAS miss", extra=log_fields)
    # On a miss, resolved belongs to the stale snapshot and is not authoritative.
    # Publish only the row returned by the CAS helper; if it vanished, preserve the
    # caller's existing observable state and the helper's established None return.
    if latest is not None:
        run["document_review_loop"] = latest
    return latest


def _loop_finding_count(review: dict) -> int | None:
    """How many findings that review row carried, or None when it cannot be read."""
    raw = review.get("findings")
    if isinstance(raw, list):
        return len(raw)
    if not raw:
        return 0
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return len(parsed) if isinstance(parsed, list) else None


def _loop_rework_ledger(doc: dict, baseline_revision_no: int, started_at) -> list[dict]:
    """Rejections THIS run answered, oldest first.

    documents.rejection_history is the durable ledger the rework hop writes into
    (pipeline_service.record_rejection_response), so an answered entry whose response
    landed past the run's baseline revision is proof that one rework round finished —
    and it stays proof after a restart.
    """
    raw = doc.get("rejection_history")
    try:
        history = json.loads(raw) if isinstance(raw, str) else (raw or [])
    except (TypeError, ValueError):
        return []
    if not isinstance(history, list):
        return []
    answered = []
    for entry in history:
        if not isinstance(entry, dict) or not entry.get("responded_at"):
            continue
        revision = entry.get("response_revision_no")
        if revision is not None:
            if int(revision) > baseline_revision_no:
                answered.append(entry)
        elif started_at and str(entry["responded_at"]) >= str(started_at):
            answered.append(entry)
    return answered


def build_document_review_loop_history(loop: dict, doc_ref: str | None = None) -> list[dict]:
    """Rebuild this run's round table from canonical rows (deck u3digra2 v6 screen 6).

    wants screen 6's accumulated round table, and item 7 wants the
    same card back after bootstrap/reconnect. Rows may therefore never come from state
    transitions one browser happened to watch: a refresh, a second tab or a dropped
    poll/SSE event would each produce a different table. Every row here is rebuilt from
    the same durable rows resolve_document_review_loop_gate judges the loop with, so the
    table and the judgment cannot disagree:

      * document_reviews rows newer than review_baseline_id -- this run's review rounds,
        carrying the server-counted finding count screen 6 prints beside the stage name
        (the earlier implementation: no new Korean literals in server modules, so the words themselves
        live in the client i18n bundles);
      * answered documents.rejection_history entries past baseline_revision_no -- its
        rework rounds, with document_revisions as the backstop for an edit that recorded
        no response text.

    Both are re-read on every start/status/finish payload, so a client that missed an
    event still gets the whole table on the next one.
    """
    doc_id = str(loop.get("doc_ref") or doc_ref or "")
    if not doc_id:
        return []
    baseline_review_id = int(loop.get("review_baseline_id") or 0)
    baseline_revision_no = int(loop.get("baseline_revision_no") or 0)
    try:
        reviews = sorted(
            (row for row in (db_reviews.list_by_doc(doc_id) or [])
             if int(row.get("id") or 0) > baseline_review_id),
            key=lambda row: int(row.get("id") or 0),
        )
        reworks = _loop_rework_ledger(
            db_docs.get_by_id(doc_id) or {}, baseline_revision_no, loop.get("started_at")
        )
    except Exception as exc:  # noqa: BLE001 - a card must never break a status response
        import LogAssist.log as logger
        logger.warning(f"[ai-invoke] review-loop history rebuild failed (ignored): {exc}")
        return []
    try:
        # One row per revision the document LEFT since the run started (the backup row
        # carries the revision it backed up), so a rework that landed without response
        # text still gets its line instead of silently vanishing from the table. Read
        # separately: this backstop must never cost us the ledger above.
        from flowgate.workspace.document.repository import document_revisions as db_revisions
        edits = sorted(
            (row for row in (db_revisions.list_by_doc(doc_id) or [])
             if int(row.get("revision_no") or 0) >= baseline_revision_no),
            key=lambda row: int(row.get("revision_no") or 0),
        )
    except Exception:  # noqa: BLE001 - backstop only; the ledger above already stands
        edits = []
    review_rows = [{
        "round_no": index,
        "stage": REVIEW_HOP_KIND,
        "result": "passed" if row.get("verdict") == "pass" else "issues",
        "verdict": row.get("verdict"),
        "finding_count": _loop_finding_count(row),
        "revision_no": int(row.get("revision_no") or 0),
        "at": row.get("reviewed_at") or row.get("created_at"),
    } for index, row in enumerate(reviews, start=1)]
    rework_rows = [{
        "round_no": index,
        "stage": REWORK_HOP_KIND,
        "result": "complete",
        "revision_no": entry.get("response_revision_no"),
        "rejection_id": entry.get("rejection_id"),
        "at": entry.get("responded_at"),
    } for index, entry in enumerate(reworks, start=1)]
    for index in range(len(rework_rows), len(edits)):
        edit = edits[index]
        rework_rows.append({
            "round_no": index + 1,
            "stage": REWORK_HOP_KIND,
            "result": "complete",
            "revision_no": int(edit.get("revision_no") or 0) + 1,
            "rejection_id": None,
            "at": edit.get("created_at"),
        })
    # Screen 6 reads the stages in the order the loop runs them: a run that started on an
    # unanswered rejection opens with its rework, every other run opens with the review
    # whose findings the first rework answers.
    first, second = (
        (rework_rows, review_rows) if loop.get("starts_with_rework") else (review_rows, rework_rows)
    )
    ordered: list[dict] = []
    for index in range(max(len(first), len(second))):
        if index < len(first):
            ordered.append(first[index])
        if index < len(second):
            ordered.append(second[index])
    return ordered


def document_review_loop_payload(run: dict) -> dict | None:
    loop = run.get("document_review_loop")
    if not loop:
        return None
    payload = {key: loop.get(key) for key in ("round_no", "current_stage", "stop_reason", "stop_detail")}
    # loop-scope same-stage retry count, distinct from the run-wide
    # attempts_used the diagnostics payload exposes, which counts every hop regardless of
    # stage.
    payload["attempts_used"] = int(loop.get("attempts_used") or 0)
    payload["failure_restart_max_attempts"] = int(loop.get("failure_restart_max_attempts") or 0)
    # items 7-8: the round table travels with EVERY start / status / finish
    # payload, rebuilt from canonical rows, so a card restored after F5, a reconnect or a
    # server restart shows the same rounds instead of only what this browser observed.
    payload["history"] = build_document_review_loop_history(loop, run.get("doc_ref"))
    return payload
