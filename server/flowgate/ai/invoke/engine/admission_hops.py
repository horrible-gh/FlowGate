"""Per-hop policy for admission: the continuation docs target, instruction mode, timeout,
deadline, issue builder call, hop notes, the hop's provider/override/note and the chat start state.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Callable, Optional
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.infra.db.connection import now_iso
from flowgate.ai.prompt import invoke_mention as invoke_mention_service
from flowgate.flow.workplan.plan import attachment as work_plan_attachment_service
from flowgate.account.settings.ai import service as ai_settings_service

from flowgate.ai.invoke.engine import review
from flowgate.ai.invoke.engine.runtime import (
    CHAIN_MEMBER_HOP_KINDS,
    HOP_TIMEOUT_SEC,
    PROVIDER_UNAVAILABLE_CODE,
    PROVIDER_UNAVAILABLE_MESSAGE,
    STEP_TIMEOUT_MAX_SEC,
    STEP_TIMEOUT_MIN_SEC,
    WORK_HOP_KIND,
    _http_error,
    _svc,
    logger,
    prompt_digest,
)


def _continuation_docs_target(
    doc_ref: str,
    target_item_seq: Optional[int],
    *,
    pending_only: bool = True,
    continuation_instruction_mode: Optional[str] = None,
    # only the N/T item_seqs the ai_direct chain selected for server
    # auto-handling are excluded from the worker's document count — an unselected ai_direct
    # N/T is still a real worker document and must stay counted.
    continuation_auto_approve_item_seqs: Optional[list] = None,
    _sequence: Optional[dict] = None,
    _items: Optional[list[dict]] = None,
) -> Optional[int]:
    """docs_target in the workflow item_seq coordinate system.

    ``continuation_target_seq`` lives in the workflow-sequence item_seq space, which is
    unrelated to the group document seq space (item_seq turns sparse after
    edit_workflow_pending renumbers the pending tail past max_item_seq). The former
    ``target - get_group_max_seq()`` subtraction mixed the two spaces, yielding
    arbitrary targets (the reported 0/9 and 4/3). Count instead the sequence items up
    to the target that will land as worker-visible documents. In ``auto_approved``, N/T
    instruction heads are server-created drafts and remain excluded; in ``ai_direct``
    they are independent worker documents and are counted UNLESS the chain selected that
    exact item_seq for server auto-handling.

    ``pending_only=True`` counts only unrealized slots (start-of-run admission).
    The to-end resolution paths pass False: the whole freshly-decided sequence is the
    run's scope regardless of what has been realized by the time of the query.
    ``target_item_seq=None`` means "no upper bound" (to-end).
    Returns None when the doc has no decided workflow sequence.
    """
    from flowgate.flow.workflow.decision.service import (
        has_work_plan_instruction_document,
        is_auto_handled_step,
    )

    # Internal request-scope callers may pass the sequence snapshot they already
    # read. None remains the default sentinel, so ordinary calls always read
    # current DB truth and no state crosses a request boundary.
    seq = _sequence if _sequence is not None else db_wfseq.get_sequence_for_member_doc(doc_ref)
    if seq is None:
        return None
    items = _items if _items is not None else db_wfseq.get_sequence_items(seq["id"]) or []
    count = 0
    for item in items:
        item_seq = item.get("item_seq")
        if (
            target_item_seq is not None
            and item_seq is not None
            and int(item_seq) > int(target_item_seq)
        ):
            continue
        if pending_only and item.get("result_doc_id") is not None:
            continue
        if is_auto_handled_step(
            head_type=item.get("type"),
            item_seq=item_seq,
            instruction_mode=continuation_instruction_mode,
            auto_approve_item_seqs=continuation_auto_approve_item_seqs,
            source_doc_id=item.get("source_doc_id"),
            has_instruction_document=has_work_plan_instruction_document(item),
        ):
            continue
        count += 1
    return count


def _normalized_instruction_mode(mode: Optional[str]) -> str:
    from flowgate.flow.workflow.decision.service import (
        normalize_continuation_instruction_mode,
    )

    return normalize_continuation_instruction_mode(mode)


def _instruction_mode_fallback_applied(mode: Optional[str]) -> bool:
    from flowgate.flow.workflow.decision.service import (
        instruction_mode_fallback_applied,
    )

    return instruction_mode_fallback_applied(mode)


# ── the earlier implementation: hop budget, run identity, prompt reuse ───────────────────────

def _resolve_timeout_sec(
    mode: str,
    docs_target: int,
    target_to_end: bool,
    continuation_step_timeout_sec: Optional[int] = None,
    hop_kind: str = WORK_HOP_KIND,
) -> int:
    """The run's time budget ([hop budget]).

    A continuous run IS one hop (re-spawns a worker per step), so scaling its
    budget by how many slots are still ahead — the old min(3600 × slots_left, 14400) — handed
    the LAST hop the SMALLEST budget, which is backwards. the review cleared this of causing
    the reported incident (that hop had 2h and used 2m25s) but kept it as a live hazard: TR
    hops of 74 minutes were measured. Fixed per hop now.

    that fixed per-hop budget became a user pick (30-240 minutes,
    ContinuousWorkDialog duration section) instead of always HOP_TIMEOUT_SEC.

    (R5) / the earlier implementation: the pick is no longer continuous-only. The single-run
    formula min(RUN_TIMEOUT_BASE_SEC × max(1, docs_target), RUN_TIMEOUT_CAP_SEC) bottoms out
    at exactly 3600 for a rejection rework — its docs_target is 1 and the max(1, …) floor
    pins it there — so every rework got precisely one hour and no screen could ask for more
    (264/264 measured runs had timeout_sec=3600; NR §2 lost two of them at the 3603s boundary
    and a third quit at 59.6 minutes). So the explicit pick is read FIRST, above the mode
    branch:

        an in-range explicit pick is this run's budget, whatever the mode;
        otherwise the previous order stands — continuous ⇒ HOP_TIMEOUT_SEC,
        target_to_end ⇒ RUN_TIMEOUT_CAP_SEC, else the per-document formula.

    The bounds stay STEP_TIMEOUT_MIN_SEC..STEP_TIMEOUT_MAX_SEC — the same pair
    ai_invoke_routes validates against (422) and the same list both dialogs offer — so the
    screen, the route and the engine cannot drift apart. The no-pick default is deliberately
    untouched: 3600 was never the defect, "cannot choose" was.
    """
    # an explicit in-range pick outranks the mode branch below,
    # whatever the mode — a single rejection rework otherwise bottoms out at exactly
    # 3600 and no screen can ask for more.
    if (
        continuation_step_timeout_sec is not None
        and STEP_TIMEOUT_MIN_SEC <= continuation_step_timeout_sec <= STEP_TIMEOUT_MAX_SEC
    ):
        return int(continuation_step_timeout_sec)
    # a review/rework hop is mode="single" but belongs to the chain, so it
    # takes the chain's per-hop budget rather than the single-run formula.
    if mode == "continuous" or hop_kind in CHAIN_MEMBER_HOP_KINDS:
        return HOP_TIMEOUT_SEC
    if target_to_end:
        return _svc().RUN_TIMEOUT_CAP_SEC
    return min(_svc().RUN_TIMEOUT_BASE_SEC * max(1, docs_target), _svc().RUN_TIMEOUT_CAP_SEC)


def _deadline_iso(started_at: str, timeout_sec: int) -> Optional[str]:
    """started_at + timeout_sec, in the same ISO/timezone shape now_iso() produces."""
    try:
        return (
            datetime.fromisoformat(started_at) + timedelta(seconds=int(timeout_sec))
        ).isoformat(timespec="seconds")
    except Exception:
        return None


def _call_issue_builder(issue_builder: Callable, run_id: str) -> dict:
    """Call a token issuer, handing it the run identity when it can take one.

    The contract gained `ai_run_id`, but four of the five builders in the codebase mint a
    single-shot token that has no run worth pointing at, and existing tests call them bare.
    So inspect rather than force: a builder that declares the keyword gets it, the rest are
    called exactly as before.
    """
    try:
        import inspect

        params = inspect.signature(issue_builder).parameters
        accepts = "ai_run_id" in params or any(
            p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
    except (TypeError, ValueError):
        accepts = False
    return issue_builder(ai_run_id=run_id) if accepts else issue_builder()


def _hop_item_seq_or_none(doc_ref: str) -> Optional[int]:
    """Which workflow slot this hop is filling — best effort.

    None when the sequence is not decided yet (a workflow_decide run). The null rides through
    to the record, the event and the notification rather than suppressing any of them."""
    try:
        return _svc()._next_incomplete_item_seq(doc_ref)
    except Exception:
        logger.warning("ai-invoke hop item_seq lookup failed for %s", doc_ref, exc_info=True)
        return None


def _inject_hop_notes(
    mention: Optional[str],
    doc_ref: str,
    *,
    default_note: Optional[str],
    note_overrides: Optional[dict],
    instruction_mode: Optional[str],
    locale: Optional[str],
    auto_approve_item_seqs: Optional[list] = None,
    fold_worker_item_seq: bool = True,
    audit: Optional[dict] = None,
) -> Optional[str]:
    """Prepend the common note plus the effective step note for continuous and single runs.

    The note is read from the row the AI worker actually fills, and from that row ONLY.
    re-rejection ("why is the TR/NR mention using T/N's?"): a pair fallback made an
    auto-approved NR hop speak the sentence written for N. Each row carries its own note now
    (work_plan_sequence_service.attach_auto_rows), so the fold picks the row and the row picks
    the note. A present override key wins even when its value normalizes to empty: that empty
    string is the user's tombstone and suppresses the stored note. Only an absent key falls
    back to the note stored on the row. Continuous hops use the mode-aware N/T -> NR/TR fold;
    a single new hop writes the current head directly and therefore does not fold.

    pass ``audit`` and it reports whether this hop's user message
    resolved from (a) a step override, (b) the common default, (c) the stored sequence
    note fallback, or (d) nothing — plus that string's length and sha256. This is exactly
    the structural gap the review pinned down: a session-scoped handoff note is persisted
    nowhere, so what the user remembers typing could be neither proved nor disproved.
    """
    if not mention:
        return mention

    notes: list[str] = []
    common_applied = bool(default_note and default_note.strip())
    if common_applied:
        notes.append(default_note.strip())

    hop_note: Optional[str] = None
    hop_source: Optional[str] = None
    item_seq: Optional[int] = None
    # rej_01M338WJ83A3JTZJ finding 1: this used to be one try/except shared with the note
    # fallback below, so a sequence/head lookup exception collapsed item_seq to None — the
    # exact same value a workflow_decide run (genuinely no sequence yet) produces without
    # ever raising. §5's fail-closed pre-instruction check below could not tell "nothing to
    # check" from "we don't know", and a note-only failure contract ("must not stall the
    # hop") got applied to a safety check it was never meant to cover. Split so only THIS
    # lookup's failure is tracked — the note fallback right after stays exactly as
    # permissive as before.
    item_seq_lookup_failed = False
    try:
        seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
        head = db_wfseq.get_effective_head(seq["id"]) if seq is not None else None
        if head:
            item_seq = (
                _hop_worker_item_seq(
                    seq["id"],
                    head,
                    continuation_instruction_mode=instruction_mode,
                    continuation_auto_approve_item_seqs=auto_approve_item_seqs,
                )
                if fold_worker_item_seq
                else head.get("item_seq")
            )
    except Exception:  # noqa: BLE001 — captured; §5 fail-closed check below acts on this
        logger.warning(
            "continuation hop item_seq resolution failed for %s", doc_ref, exc_info=True
        )
        item_seq_lookup_failed = True

    try:
        override_present = False
        override_value = None
        if item_seq is not None and isinstance(note_overrides, dict):
            if str(item_seq) in note_overrides:
                override_present = True
                override_value = note_overrides[str(item_seq)]
            elif item_seq in note_overrides:
                override_present = True
                override_value = note_overrides[item_seq]

        if override_present:
            from flowgate.flow.workplan.plan.sequence import normalize_note

            hop_note = normalize_note(override_value) or None
            hop_source = "override"
        elif item_seq is not None:
            hop_note = resolve_stored_step_note(doc_ref, item_seq)
            hop_source = "stored_note" if hop_note else None
    except Exception:  # noqa: BLE001 — a note lookup failure must not stall the hop
        logger.warning("continuation hop note resolution failed for %s", doc_ref, exc_info=True)

    if hop_note:
        notes.append(hop_note)
    elif hop_source == "override":
        # An empty override is the user's tombstone: it means "wipe the stored note", so
        # it is recorded as "an override applied" but contributes no text.
        hop_source = "override_tombstone"
    try:
        if notes:
            mention = invoke_mention_service.prepend_messages_section(mention, notes, locale)
    except Exception:  # noqa: BLE001 — a note failure must not stall the hop
        logger.warning("continuation hop note injection failed for %s", doc_ref, exc_info=True)
    # pre-instruction is resolved from the SAME row the note came from
    # (item_seq above), but — unlike the note — a stored attachment reference that fails
    # validation is not swallowed here: PreInstructionAttachmentError propagates out of this
    # function so the hop stops before the AI is invoked ('s fail-closed contract).
    if item_seq_lookup_failed:
        # rej_01M338WJ83A3JTZJ finding 1: we could not determine which sequence row this hop
        # fills, so we cannot tell "this row has no pre-instruction" from "it might have one
        # and we failed to read it". A stable, dedicated code reuses the exact same
        # token-revoke + lease-release + 409 cleanup every other PreInstructionAttachmentError
        # already gets at both call sites (admission.start_run, worker._prepare_retry_token) —
        # see the "except PreInstructionAttachmentError" blocks that wrap calls into this
        # function.
        raise work_plan_attachment_service.PreInstructionAttachmentError(
            "pre_instruction_sequence_lookup_failed", None
        )
    if item_seq is not None:
        try:
            item = _sequence_item_by_seq(doc_ref, item_seq)
        except work_plan_attachment_service.PreInstructionAttachmentError:
            raise
        except Exception as exc:  # noqa: BLE001 — re-raised below as a stable fail-closed code
            logger.warning(
                "sequence item re-lookup failed for %s item_seq=%s", doc_ref, item_seq,
                exc_info=True,
            )
            raise work_plan_attachment_service.PreInstructionAttachmentError(
                "pre_instruction_sequence_lookup_failed", None
            ) from exc
        pre = work_plan_attachment_service.resolve_pre_instruction(item)
        if pre:
            mention = invoke_mention_service.prepend_pre_instruction_section(
                mention, text=pre.get("text"), attachment=pre.get("attachment"), locale=locale,
            )
    if audit is not None:
        sources = []
        if hop_source:
            sources.append(hop_source)
        if common_applied:
            sources.append("common_default")
        applied = "\n\n".join(notes)
        length, digest = prompt_digest(applied)
        audit.update({
            "prompt_message_source": "+".join(sources) or "none",
            "prompt_common_default_applied": common_applied,
            "prompt_user_message_length": length,
            "prompt_user_message_sha256": digest,
        })
    return mention


def _sequence_item_by_seq(doc_ref: str, item_seq: int) -> Optional[dict]:
    """Return one sequence-row by item_seq — None means "no such row", nothing else.

    rej_01M338WJ83A3JTZJ finding 1: this used to degrade a DB lookup exception to the same
    None a genuinely absent row returns, so its one caller (the §5 fail-closed pre-instruction
    check in :func:`_inject_hop_notes`) could not distinguish "this row has no pre-instruction"
    from "we could not read the row that might have one" — the former is safe to proceed on,
    the latter is exactly what §5 requires stopping the hop for. Exceptions now propagate; the
    caller is responsible for turning them into a stable fail-closed error.
    """
    seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
    if seq is None:
        return None
    for item in db_wfseq.get_sequence_items(seq["id"]) or []:
        if item.get("item_seq") == item_seq:
            return item
    return None


def resolve_stored_step_note(doc_ref: str, item_seq: int) -> Optional[str]:
    """Return one normalized sequence-row note; lookup failures degrade to no note."""
    try:
        seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
        if seq is None:
            return None
        for item in db_wfseq.get_sequence_items(seq["id"]) or []:
            if item.get("item_seq") == item_seq:
                from flowgate.flow.workplan.plan.sequence import normalize_note

                return normalize_note(item.get("note")) or None
    except Exception:  # noqa: BLE001 — prompt enrichment must never stop execution
        logger.warning("stored step note resolution failed for %s", doc_ref, exc_info=True)
    return None


def _resolve_continuation_hop_provider(
    project_id: str,
    doc_ref: str,
    *,
    continuation_instruction_mode: Optional[str] = None,
    continuation_auto_approve_item_seqs: Optional[list] = None,
) -> Optional[str]:
    """Return the doc-type-assigned provider for the worker hop, or the default-chain tier.

    A head only folds to its paired report type when it is server auto-handled — either
    every N/T under ``auto_approved``, or the specific item_seqs selected under ``ai_direct``
. Every other N/T, and TS in either mode, is worker-authored and resolves
    its own head type. Never raises: lookup gaps fall
    through.
    """
    try:
        seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
        if seq is None:
            return None
        head = db_wfseq.get_effective_head(seq["id"])
        if not head:
            return None
        head_type = (head.get("type") or "").upper()
        from flowgate.flow.workflow.decision.service import (
            AUTO_REPORT_MAP,
            has_work_plan_instruction_document,
            is_auto_handled_step,
        )

        fold_to_report = is_auto_handled_step(
            head_type=head_type,
            item_seq=head.get("item_seq"),
            instruction_mode=continuation_instruction_mode,
            auto_approve_item_seqs=continuation_auto_approve_item_seqs,
            source_doc_id=head.get("source_doc_id"),
            has_instruction_document=has_work_plan_instruction_document(head),
        )
        worker_type = AUTO_REPORT_MAP.get(head_type, head_type) if fold_to_report else head_type
        # Preserve the legacy auto-approved preference: report assignment first, raw N/T
        # assignment second. Non-folded heads resolve only their own worker-authored type.
        assigned = ai_settings_service.resolve_doctype_provider(project_id, worker_type)
        if assigned is None and fold_to_report and worker_type != head_type:
            assigned = ai_settings_service.resolve_doctype_provider(project_id, head_type)
        return assigned
    except Exception:  # noqa: BLE001 — a resolution failure must not stall the hop
        logger.warning("continuation hop provider resolution failed for %s", doc_ref,
                       exc_info=True)
        return None


def _paired_report_row(items: list[dict], head: dict) -> Optional[dict]:
    """Return the first paired worker report after an N/T head.

    TSR is server-assembled and never has a provider, so TS intentionally has no provider
    fallback candidate here.
    """
    from flowgate.flow.workflow.decision.service import AUTO_REPORT_MAP

    head_item_seq = head.get("item_seq")
    report_type = AUTO_REPORT_MAP.get((head.get("type") or "").upper())
    if head_item_seq is None or not report_type or report_type == "TSR":
        return None
    return next(
        (
            item
            for item in sorted(items or [], key=lambda i: i.get("item_seq") or 0)
            if (item.get("item_seq") or -1) > head_item_seq
            and (item.get("type") or "").upper() == report_type
        ),
        None,
    )


def _hop_worker_item_seq(
    seq_id: int,
    head: dict,
    *,
    continuation_instruction_mode: Optional[str] = None,
    continuation_auto_approve_item_seqs: Optional[list] = None,
) -> Optional[int]:
    """Return the item_seq of the slot this worker fills.

    A server auto-handled N/T head — every one under ``auto_approved``, or the specific
    item_seqs selected under ``ai_direct`` — folds to the paired NR/TR slot.
    Every other N/T head, and TS in both modes, is an independent worker hop and retains its
    own item_seq. Missing or unknown modes normalize
    to the legacy ``auto_approved`` behavior.
    """
    head_item_seq = head.get("item_seq")
    head_type = (head.get("type") or "").upper()
    from flowgate.flow.workflow.decision.service import (
        AUTO_REPORT_MAP,
        has_work_plan_instruction_document,
        is_auto_handled_step,
    )

    fold_to_report = is_auto_handled_step(
        head_type=head_type,
        item_seq=head_item_seq,
        instruction_mode=continuation_instruction_mode,
        auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        source_doc_id=head.get("source_doc_id"),
        has_instruction_document=has_work_plan_instruction_document(head),
    )
    if not fold_to_report or head_item_seq is None:
        return head_item_seq
    report = _paired_report_row(db_wfseq.get_sequence_items(seq_id) or [], head)
    return report.get("item_seq") if report is not None else head_item_seq


def _hop_worker_rows(
    seq_id: int,
    head: dict,
    *,
    continuation_instruction_mode: Optional[str] = None,
    continuation_auto_approve_item_seqs: Optional[list] = None,
) -> list[dict]:
    """Return provider/note candidates in worker-row then paired-row priority order."""
    worker_item_seq = _hop_worker_item_seq(
        seq_id,
        head,
        continuation_instruction_mode=continuation_instruction_mode,
        continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
    )
    rows = db_wfseq.get_sequence_items(seq_id) or []
    worker = next((row for row in rows if row.get("item_seq") == worker_item_seq), None)
    candidates = [worker] if worker is not None else []
    if head.get("item_seq") != worker_item_seq:
        candidates.append(head)
    else:
        report = _paired_report_row(rows, head)
        if report is not None:
            candidates.append(report)
    return candidates


def continuation_hop_item_seq(
    doc_ref: str,
    *,
    continuation_instruction_mode: Optional[str] = None,
    continuation_auto_approve_item_seqs: Optional[list] = None,
) -> Optional[int]:
    """Resolve the mode-aware sequence slot used by every per-step bundle lookup."""
    try:
        seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
        if seq is None:
            return None
        head = db_wfseq.get_effective_head(seq["id"])
        if not head:
            return None
        return _hop_worker_item_seq(
            seq["id"],
            head,
            continuation_instruction_mode=continuation_instruction_mode,
            continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        )
    except Exception:  # noqa: BLE001 — caller decides whether a missing binding is fatal
        logger.warning("continuation hop item_seq resolution failed for %s", doc_ref,
                       exc_info=True)
        return None


def stored_hop_provider(
    doc_ref: str,
    *,
    continuation_instruction_mode: Optional[str] = None,
    continuation_auto_approve_item_seqs: Optional[list] = None,
) -> tuple[Optional[str], Optional[str], Optional[int]]:
    """Return the provider stored on the worker row, falling back to the head row."""
    try:
        seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
        if seq is None:
            return None, None, None
        head = db_wfseq.get_effective_head(seq["id"])
        if not head:
            return None, None, None
        candidates = _hop_worker_rows(
            seq["id"],
            head,
            continuation_instruction_mode=continuation_instruction_mode,
            continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        )
        for row in candidates:
            if row and row.get("provider_id"):
                return (
                    row.get("provider_id"),
                    row.get("provider_display_name"),
                    row.get("item_seq"),
                )
        return None, None, None
    except Exception:  # noqa: BLE001 — stored preference resolution must never stall a hop
        logger.warning("stored continuation hop provider resolution failed for %s", doc_ref,
                       exc_info=True)
        return None, None, None


def _resolve_continuation_hop_override(
    doc_ref: str,
    overrides: dict,
    chain: list[dict],
    *,
    continuation_instruction_mode: Optional[str] = None,
    continuation_auto_approve_item_seqs: Optional[list] = None,
) -> Optional[str]:
    """Return the explicit provider override for this mode-aware worker item_seq.

    String JSON keys and integer keys are both accepted. Once an entry binds to this hop it
    is an explicit user choice: an unavailable provider or an unresolvable binding fails
    visibly and must never fall through to a stored or project-default provider.

    A `workflow_decide` pre-decision hop has no sequence yet — `continuation_provider_overrides`
    describing later steps arrives ahead of the slots it targets, since the client sends this
    field regardless of `preDecision` state. That is not a binding failure: there is no hop to
    bind to yet, so the override is inapplicable here and simply applies once its slot exists
    on a later hop. Only a sequence that already exists but still fails to resolve an item_seq
    is a genuine binding failure worth failing visibly for.
    """
    if db_wfseq.get_sequence_for_member_doc(doc_ref) is None:
        return None
    item_seq = continuation_hop_item_seq(
        doc_ref,
        continuation_instruction_mode=continuation_instruction_mode,
        continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
    )
    if item_seq is None:
        raise _http_error(
            409, "provider_override_binding_failed",
            "Could not bind per-step provider overrides to the current workflow hop.",
        )
    provider_id = overrides.get(str(item_seq), overrides.get(item_seq))
    if not provider_id:
        return None
    if not any(p.get("id") == provider_id for p in chain):
        raise _http_error(
            422, PROVIDER_UNAVAILABLE_CODE,
            PROVIDER_UNAVAILABLE_MESSAGE,
        )
    return provider_id


def _resolve_continuation_hop_note(
    doc_ref: str,
    overrides: dict,
    *,
    continuation_instruction_mode: Optional[str] = None,
    continuation_auto_approve_item_seqs: Optional[list] = None,
) -> Optional[str]:
    """Return the individual note for the same mode-aware item_seq as the provider override.

    Keeping both resolvers on `_hop_worker_item_seq` preserves the the design constraint that a
    visible row's provider and note always address the same hop. Failures degrade to no note.
    """
    try:
        seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
        if seq is None:
            return None
        head = db_wfseq.get_effective_head(seq["id"])
        if not head:
            return None
        item_seq = _hop_worker_item_seq(
            seq["id"],
            head,
            continuation_instruction_mode=continuation_instruction_mode,
            continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        )
        if item_seq is None:
            return None
        note = overrides.get(str(item_seq), overrides.get(item_seq))
        if not note or not str(note).strip():
            return None
        return str(note).strip()
    except Exception:  # noqa: BLE001 — a resolution failure must not stall the hop
        logger.warning("continuation hop note resolution failed for %s", doc_ref, exc_info=True)
        return None


def _chat_start_seq(action_scope: Optional[str], doc_ref: Optional[str]) -> Optional[int]:
    """conversation head seq at chat run admission; never raises."""
    if action_scope != "chat":
        return None
    from flowgate.interaction.chat.runtime import activity_anchor as chat_activity_anchor_service

    return chat_activity_anchor_service.run_start_seq(doc_ref)


def _chat_start_tree(action_scope: Optional[str], source_root) -> Optional[str]:
    """start-tree snapshot for chat runs only; never raises.

    called from the worker (worker._prepare_chat_start_tree) when no
    chat prepare port is registered -- never from admission any more."""
    if action_scope != "chat":
        return None
    try:
        from flowgate.interaction.chat.runtime import run_changes as chat_run_changes_service

        return chat_run_changes_service.start_snapshot(action_scope, source_root)
    except Exception:
        logger.warning("chat run start-tree snapshot failed", exc_info=True)
        return None
