"""Workflow mentions: the workflow decision and the sequence edit mention.

Moved out of ``service`` unchanged; ``service`` still exports every name defined here.
"""
from __future__ import annotations
from flowgate.ai.prompt.blocks.compose import compose

import json
from typing import Optional

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.workspace.document.repository.document_type_labels import get_type_name
from flowgate.ai.prompt.mention.section_helpers import (
    _api_base, _help_index_section, _include_remote_source_crud, _remote_source_crud_section, _section,
)
from flowgate.ai.prompt.mention.question_guides import (
    _clarification_guide_body, _continuous_guide_body, _no_choices_reminder,
)
from flowgate.ai.prompt.mention.submit_copy import (
    _SEQUENCE_EDIT_ITEM_ID_COPY, _SEQUENCE_EDIT_METADATA_COPY, _SUBMIT_BODY_POINTER_TEXT,
)


# ── Workflow-decision mention builder ────────────────────────────────────────

def build_workflow_decision_mention(
    *,
    token_rec: dict,
    target_doc: dict,
    api_base_url: str,
    raw_token: str,
    group_recent_docs: Optional[list] = None,
    locale: str = "ko",
    continuous: bool = False,
    continuous_review_mode: bool = False,
) -> str:
    """Build instructions for an AI worker to decide an R workflow.

    Continuous (unmanned) work: when ``continuous`` is set, this
    decision step is the FIRST link of an unmanned chain that starts *before* the
    workflow is decided ("starting from the workflow decision"). The Clarification guide + bottom Reminder
    swap to the delegation/unmanned/no-stop/autonomous block (same one build_mention
    uses), and the worker is told the run continues automatically after the decision is
    saved — so it must decide and submit rather than stopping to ask. The server kicks
    off the next step from the decide response (workflow_decision_service
    .continuation_kickoff_after_decide).
    """
    project = token_rec.get("project", "")
    group_id = token_rec.get("group_id", "")
    parts = group_id.split(".", 2) if group_id else []
    if len(parts) == 3:
        _project, module, group = parts
    else:
        module = target_doc.get("module", "none")
        group = group_id

    doc_id = target_doc.get("doc_id", "")
    doc_type = target_doc.get("type_code", "")
    seq = target_doc.get("seq", 0)
    short_id = f"{doc_type}{seq:04d}" if seq else doc_id
    title = target_doc.get("title", "")
    base = _api_base(api_base_url)

    s1_body = (
        f"project: {project}\n"
        f"module: {module}\n"
        f"group: {group}\n"
        f"type: {doc_type}\n"
        f"type_detail: {get_type_name(doc_type, locale)}\n"
        f"doc_number: {short_id}\n"
        f"title: {title}"
    )
    s2_body = (
        f"Read and analyze the workflow-root document {doc_id}.\n"
        "Choose the workflow sequence needed to address it, then submit the\n"
        "decision through the workflow decision API below. Do not edit the root document and\n"
        "do not create a report document. Report steps (NR/TR/TSR) are attached\n"
        "automatically to each N/T/TS step, so submit only the instruction and design\n"
        f"steps. Valid type codes: GET {base}/help/items/documents/doc_type"
    )
    if continuous and not continuous_review_mode:
        # The decision is the first step of an unmanned chain: after it is saved the
        # server mints the next step's token/mention and encloses it in the decide
        # response (continuation_kickoff_after_decide). The worker must continue from
        # there without stopping.
        s2_body += (
            "\n\nThis is an UNMANNED continuous run started before the workflow was "
            "decided. After you submit the decision, the response will enclose the next "
            "step's token + mention — continue straight to it and keep progressing through "
            "the requested scope. Make routine, reversible decisions independently; pause or "
            "raise a question only under the limited boundary conditions in the Continuous "
            "work guide."
        )
    elif continuous and continuous_review_mode:
        # PRE-FLIGHT REVIEW phase: review mode is "not go
        # yet". Deciding the workflow is allowed (the sequence must exist before it can be
        # reviewed), but the worker must NOT auto-run the deliverables — the decide response
        # encloses the first step's REVIEW mention, which it reviews and answers with a Q.
        # rev4 still appended the non-review "keep going until done, do NOT stop" line here,
        # contradicting review mode; rev5 replaces it with the review-phase instruction.
        s2_body += (
            "\n\nThis is the PRE-FLIGHT REVIEW phase of an UNMANNED run (AI review mode ON) — "
            "it is NOT 'go' yet. Decide the workflow first so the sequence exists to review. "
            "After you submit the decision, the response encloses the FIRST step's review "
            "mention — review that step and register any blocking question as a Q (or, if you "
            "have none, a 'review complete — no blockers — confirm to proceed' Q). Do NOT "
            "create the step's deliverable and do NOT auto-run the chain: it waits for the "
            "human's explicit go (review mode off → the non-review auto-run takes over)."
        )
    s3_body = (
        f"Note: All GET requests require an Authorization: Bearer {raw_token} header\n\n"
        f"{doc_id}: GET {base}/document/{doc_id}"
    )

    # clarification/no-choices guide hoisted directly under the
    # document-identity header (was last → ignored).
    # Group the regression/the review: the non-continuous branch previously used inline text
    # that ONLY told the worker to "explain what context is missing", with neither the
    # embedded Q-registration POST nor the "register a Q" guidance the other worker
    # mentions (build_mention/build_review_mention) carry via _clarification_guide_body.
    # That left this mention with the no-choices warning but no non-interactive way to
    # actually get an answer (internal contradiction) and leaked English in ko/ja. We now
    # use the shared, locale-aware helper here too, anchoring the Q on the R-root doc_id —
    # the same doc_ref the workflow_decide token is minted with, which the Q endpoint
    # accepts.
    # Continuous: this is the first link of an unmanned chain, so the guide
    # is REPLACED by the delegation/unmanned block — the worker decides autonomously and
    # never stops to ask (consistent with build_mention's continuous branch).
    if continuous:
        clarification_body = _continuous_guide_body(locale, review_mode=continuous_review_mode)
    else:
        clarification_body = _clarification_guide_body(base, doc_id, raw_token, locale)
    sections = [
        _section("Document information", s1_body),
        _section("Clarification guide", clarification_body),
        # set 3 (L-0005): central help-index block, same slot as
        # build_mention — once, right below the identity + guide blocks.
        _help_index_section(base, raw_token, locale, kind="workflow"),
    ]
    # D-3: a workflow_decide token already resolves to ["read", "grep"] server
    # side, but this mention never said so — the worker deciding a sequence could not read
    # the source it was deciding about, and would not have known it was allowed to.
    if _include_remote_source_crud(project):
        decision_tools = _remote_source_crud_section(
            base, raw_token, doc_type, action_scope="workflow_decide", locale=locale
        )
        if decision_tools:
            sections.append(decision_tools)
    sections.extend([
        _section("Workflow decision instructions", s2_body),
        _section("Reference documents", s3_body),
        # Document lookup guidance lives in the `document_access` help item, not inline.
    ])

    # Recent documents in group — REMOVED, see build_mention's
    # Section 4 comment. group_recent_docs stays accepted for caller compatibility.

    # Keep the address and credential inline;
    # the request body format/example lives behind the `submit` help item, which the
    # help catalog builds per action_scope (workflow_decide included).
    loc = template_provision.normalize_locale(locale)
    s5_body = (
        f"Submit the workflow decision: POST {base}/workflow/decide\n"
        f"Authorization: Bearer {raw_token}\n"
        f"\n"
        f"{_SUBMIT_BODY_POINTER_TEXT[loc].format(url=f'{base}/help/items/submit/format')}"
    )
    sections.append(_section("Workflow decision submission", s5_body))
    # doc_type guide section — REMOVED: absorbed into the help index.
    if continuous:
        sections.append(_section("Reminder", _continuous_guide_body(locale, review_mode=continuous_review_mode)))
    else:
        # Group the regression/the review: recency repeat of the no-choices / Q-registration guard
        # at the bottom of this (long) prompt, matching build_mention/build_review_mention.
        sections.append(_section("Reminder", _no_choices_reminder(base, doc_id, locale)))
    return compose(sections, kind='workflow', locale=locale)


# ── Sequence-edit mention builder ──────────────────────────
# Post-decision counterpart of build_workflow_decision_mention: the workflow is ALREADY
# decided, so instead of asking the worker to CHOOSE a sequence this shows it the current
# sequence (locked steps it must not touch + editable pending steps) and asks it to edit the
# pending tail, then submit via PATCH /workflow/sequence. Locked steps are immutable server-
# side; only the pending tail is replaced.

def build_sequence_edit_mention(
    *,
    token_rec: dict,
    target_doc: dict,
    api_base_url: str,
    raw_token: str,
    sequence_items: Optional[list] = None,
    locale: str = "ko",
) -> str:
    """Build instructions for an AI worker to EDIT a decided workflow's pending sequence.

    ``sequence_items`` is the current sequence as ``[{type, label, status}]`` (status one of
    pending / in_progress / done). The worker applies the change autonomously via PATCH
    /workflow/sequence — the same endpoint the human edit modal uses.
    """
    project = token_rec.get("project", "")
    group_id = token_rec.get("group_id", "")
    parts = group_id.split(".", 2) if group_id else []
    if len(parts) == 3:
        _project, module, group = parts
    else:
        module = target_doc.get("module", "none")
        group = group_id

    doc_id = target_doc.get("doc_id", "")
    doc_type = target_doc.get("type_code", "")
    seq = target_doc.get("seq", 0)
    short_id = f"{doc_type}{seq:04d}" if seq else doc_id
    title = target_doc.get("title", "")
    base = _api_base(api_base_url)

    s1_body = (
        f"project: {project}\n"
        f"module: {module}\n"
        f"group: {group}\n"
        f"type: {doc_type}\n"
        f"type_detail: {get_type_name(doc_type, locale)}\n"
        f"doc_number: {short_id}\n"
        f"title: {title}"
    )

    # Current sequence, split into locked (immutable) vs pending (editable).
    # "locked" is the server's ``protected`` mark when it is given — a
    # pending report row right after a started instruction is protected too. Callers that
    # predate the mark fall back to the status split.
    items = sequence_items or []

    def _is_locked(it: dict) -> bool:
        if "protected" in it:
            return bool(it.get("protected"))
        return (it.get("status") or "") != "pending"

    locked = [it for it in items if _is_locked(it)]
    pending = [it for it in items if not _is_locked(it)]
    has_pending_metadata = any(
        bool(it.get("note"))
        or it.get("source_doc_id") is not None
        or it.get("source_revision_no") is not None
        # a row whose only stored value is its provider got no JSON
        # block at all, so the worker had nowhere to return that provider from.
        or it.get("provider_id") is not None
        for it in pending
    )
    pending_json = ""
    metadata_rules = ""
    if has_pending_metadata:
        copy = _SEQUENCE_EDIT_METADATA_COPY[template_provision.normalize_locale(locale)]
        payload = [
            {
                **({"item_id": it.get("item_id")} if it.get("item_id") is not None else {}),
                "type": it.get("type", ""),
                "label": it.get("label", ""),
                "note": it.get("note") or "",
                "source_doc_id": it.get("source_doc_id"),
                "source_revision_no": it.get("source_revision_no"),
                "provider_id": it.get("provider_id"),
                "provider_display_name": it.get("provider_display_name"),
            }
            for it in pending
        ]
        pending_json = (
            f"\n\n{copy['json_intro']}\n"
            f"```json\n{json.dumps(payload, ensure_ascii=False, indent=2)}\n```"
        )
        metadata_rules = f"\n{copy['rules']}"

    def _fmt(rows: list) -> str:
        if not rows:
            return "  (none)"
        lines = []
        for i, it in enumerate(rows, start=1):
            tcode = it.get("type", "")
            label = it.get("label", "") or get_type_name(tcode, locale)
            suffix = f" (item_id={it.get('item_id')})" if it.get("item_id") is not None else ""
            lines.append(f"  {i}. [{tcode}] {label}{suffix}")
        return "\n".join(lines)

    seq_body = (
        "Locked steps — already done or in progress; you CANNOT change these, they are\n"
        "preserved server-side no matter what you submit:\n"
        f"{_fmt(locked)}\n\n"
        "Pending steps — the editable tail; your submission REPLACES exactly this list:\n"
        f"{_fmt(pending)}{pending_json}"
    )

    s2_body = (
        f"The workflow for {doc_id} is already decided. Edit ONLY the pending (not-yet-started)\n"
        "tail of its sequence — add, remove, or reorder pending steps to match what the work now\n"
        "needs. Locked steps (done / in progress) are immutable and preserved automatically.\n"
        "Submit the FULL replacement pending list (not a diff) through the PATCH below. Report\n"
        "steps (NR/TR/TSR) are attached automatically to each N/T/TS step, so submit only the\n"
        "instruction and design steps. Do NOT edit the root document. Valid type codes:\n"
        f"GET {base}/help/items/documents/doc_type\n"
        "You may not empty a decided workflow that has no locked\n"
        "step — an empty pending list in that case is rejected (invalid_sequence_empty)."
        f"{metadata_rules}"
        f"\n{_SEQUENCE_EDIT_ITEM_ID_COPY[template_provision.normalize_locale(locale)]}"
    )

    s3_body = (
        f"Note: All GET requests require an Authorization: Bearer {raw_token} header\n\n"
        f"{doc_id}: GET {base}/document/{doc_id}\n"
        f"Current sequence: GET {base}/workflow/sequence?doc_id={doc_id}"
    )

    # Keep the address and credential inline;
    # the PATCH body format lives behind the `submit` help item (workflow_sequence_edit).
    loc = template_provision.normalize_locale(locale)
    s5_body = (
        f"Submit the sequence edit: PATCH {base}/workflow/sequence\n"
        f"Authorization: Bearer {raw_token}\n"
        f"\n"
        f"{_SUBMIT_BODY_POINTER_TEXT[loc].format(url=f'{base}/help/items/submit/format')}"
    )

    sections = [
        _section("Document information", s1_body),
        _section("Clarification guide", _clarification_guide_body(base, doc_id, raw_token, locale)),
        # set 3 (L-0005): central help-index block, same slot as
        # build_mention. doc_type guide section — REMOVED (absorbed into the index).
        _help_index_section(base, raw_token, locale, kind="sequence"),
        _section("Sequence edit instructions", s2_body),
        _section("Current sequence", seq_body),
        _section("Reference documents", s3_body),
        # MERGE NOTE (branch base predates the earlier change on main): keep NO inline
        # "Efficient document lookup" section here on merge — absorbed into the
        # `document_access` help item.
        _section("Sequence edit submission", s5_body),
        _section("Reminder", _no_choices_reminder(base, doc_id, locale)),
    ]
    return compose(sections, kind='sequence', locale=locale)
