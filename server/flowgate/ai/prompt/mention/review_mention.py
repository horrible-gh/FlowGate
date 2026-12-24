"""The review mention: the reviewer-facing scope manifest and ``build_review_mention``.

Moved out of ``service`` unchanged. It calls reference helpers defined in ``service``, so it imports ``service``
and ``service`` exports its names on first access (``service.__getattr__``) instead of importing them.
"""
from __future__ import annotations
from flowgate.ai.prompt.blocks.compose import compose

from typing import Optional

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.workspace.document.repository.document_type_labels import get_type_name
from flowgate.delivery.report.commit import scope as tr_scope_service
from flowgate.ai.prompt.mention.section_helpers import (
    _api_base, _help_index_section, _include_remote_source_crud, _remote_source_crud_section, _section,
)
from flowgate.ai.prompt.mention.question_guides import _clarification_guide_body, _no_choices_reminder
from flowgate.ai.prompt.mention.submit_copy import _REVIEW_FILE_SUBMIT_TEXT, _SUBMIT_POINTER_TEXT
from flowgate.ai.prompt.mention.service import _legacy_card_labels, _reference_doc_lines


# ── Review-request mention builder ────────────────────────────────────────────
# Distinct genre from build_mention: build_mention hands off CREATING the next
# document (action:new + next_type); this asks a worker to REVIEW an existing
# document and submit a verdict (inbox action:review). No sequence/next_type is
# resolved — the target IS the document, so this works for any non-R doc.

def _scope_context_section(target_doc: dict) -> Optional[str]:
    """the reviewer-facing actual-vs-reported scope manifest.

    Reads the frozen tr_scope verdict off ``target_doc['meta']`` -- the same value
    tr_scope_service.evaluate() computed and inbox_routes._tr_scope_meta() stored at the
    reviewed document's own submission time. Deliberately does NOT recompute against the
    live worktree here: meta['tr_scope'] is a point-in-time record (see
    tr_scope_service.unevaluated_verdict's docstring), and recomputing at review time
    would let the reviewer prompt drift from what the document detail page and the
    submission-time verdict itself show for the exact same document.

    Returns None when the document carries no stored verdict (non-mutating types, or a
    document submitted before tr_scope existed) -- there is nothing authoritative to add.
    """
    verdict = tr_scope_service.verdict_from_meta(target_doc.get("meta"))
    if not verdict:
        return None

    manifest = ((verdict.get("file_manifest") or {}).get("items")
                if isinstance(verdict.get("file_manifest"), dict)
                else verdict.get("file_manifest")) or []
    codes = verdict.get("codes") or []
    # a Graph attempt token's work lives in its attempt worktree until approval;
    # the reviewer must know which tree (and from which commit) the manifest measured.
    # A verdict stored before scope_source existed was always measured on the group.
    scope_source = verdict.get("scope_source") or tr_scope_service.SCOPE_SOURCE_GROUP
    attempt_based = scope_source == tr_scope_service.SCOPE_SOURCE_GRAPH_ATTEMPT
    measured_on = (
        "the Graph attempt worktree this TR's token worked in (not yet merged into the "
        "group branch)" if attempt_based else "the actual group worktree"
    )
    lines = [
        f"This manifest is computed by the server from {measured_on} at "
        "submission time -- it replaces the TR body's self-reported changed-files list "
        "as the source of truth for what to review. Do not treat the body's own list as "
        "authoritative.",
        "",
        f"scope verdict: {verdict.get('verdict') or 'n/a'}"
        f"  codes: {', '.join(codes) if codes else '(none)'}",
        f"scope source: {scope_source}"
        f"  attempt_id: {verdict.get('attempt_id') or '(none)'}"
        f"  input_commit: {verdict.get('input_commit') or '(none)'}",
    ]
    attempt_error = verdict.get("attempt_error")
    if attempt_based and attempt_error:
        lines.append(
            f"The Graph attempt could not be resolved ({attempt_error.get('code') or 'unknown'}"
            f"{', ' + attempt_error['reason'] if attempt_error.get('reason') else ''}) -- TRV-006. "
            "The group worktree was NOT measured in its place, so an empty manifest here "
            "is no evidence that nothing changed."
        )
    lines += [
        "",
        "Actual worktree changes (path [status] [<- renamed from] -- reporting_state):",
    ]
    if manifest:
        for entry in manifest:
            status = entry.get("actual_status") or "?"
            old_path = entry.get("old_path")
            rename_note = f" <- renamed from {old_path}" if old_path else ""
            lines.append(
                f"  - {entry.get('path')} [{status}]{rename_note}"
                f" -- {entry.get('reporting_state')}"
            )
    else:
        lines.append("  (no actual changes detected in the assigned worktree)")

    # #1: inbox_routes._tr_scope_meta stores "unconfirmed" as
    # {"count", "items"} (same shape as "file_manifest" above, unwrapped a few lines
    # up) -- not a bare list. A dict is truthy even when count==0, so reading it
    # directly here made an empty result iterate as its own KEYS ("count", "items"),
    # printed below as if they were reported file paths.
    unconfirmed_field = verdict.get("unconfirmed") or []
    unconfirmed = (
        unconfirmed_field.get("items") or []
        if isinstance(unconfirmed_field, dict) else unconfirmed_field
    )
    lines.append("")
    lines.append(
        "Reported by this TR but NOT found in the worktree (unconfirmed -- may mean the "
        "wrong location was edited, the change was not saved, or the path is wrong):"
    )
    if unconfirmed:
        lines.extend(f"  - {path}" for path in unconfirmed)
    else:
        lines.append("  (none)")

    unreported = [
        entry.get("path") for entry in manifest
        if entry.get("reporting_state") == "unreported"
    ]
    lines.append("")
    if unreported:
        lines.append(
            "Unreported changes -- present in the worktree but missing from the report "
            "(TRV-004). Investigate EACH one with the source read/diff tools before "
            "approving:"
        )
        lines.extend(f"  - {path}" for path in unreported)
        lines.append(
            "For each: if it is a legitimate output of this task, treat the omission as "
            "a reporting defect the author must fix. If it is unnecessary or accidental "
            "output, flag it for removal. If you cannot tell which, do not approve -- "
            "record it as a blocking finding instead."
        )
    else:
        lines.append("Unreported changes: (none)")

    return "\n".join(lines)


def build_review_mention(
    *,
    token_rec: dict,
    target_doc: dict,
    api_base_url: str,
    raw_token: str = "",
    group_recent_docs: Optional[list] = None,
    ref_doc_ids: Optional[list] = None,
    locale: str = "ko",
    review_round: Optional[dict] = None,
) -> Optional[str]:
    """Build a "please review this document" mention.

    token_rec fields: project, group_id, scratch_dir
    target_doc fields: doc_id, type_code, seq, title, module, project_id

    The token must be bound to doc_ref=target_doc.doc_id so inbox _handle_review
    accepts the verdict submission.

    review_round: where a test card's review stands in its review count (``review.review_round``); its request says
    whether cases can still be registered.
    """
    project = token_rec.get("project", "")
    group_id_full = token_rec.get("group_id", "")

    parts = group_id_full.split(".", 2) if group_id_full else []
    if len(parts) == 3:
        _proj, module, group = parts
    else:
        module = target_doc.get("module", "none")
        group = group_id_full

    doc_type = target_doc.get("type_code", "")
    seq = target_doc.get("seq", 0)
    short_id = f"{doc_type}{seq:04d}" if seq else target_doc.get("doc_id", "")
    canonical_id = target_doc.get("doc_id", "")
    title = target_doc.get("title", "")

    base = _api_base(api_base_url)

    # Cards holding the reviewed document and the references, named next to their doc ids (one lookup).
    review_refs = [canonical_id] + [d for d in (ref_doc_ids or []) if d and d != canonical_id]
    card_labels = _legacy_card_labels(group_id_full, review_refs, locale)

    # ── Section 1: document information (the doc under review) ────────────────
    s1_card_label = card_labels.get(canonical_id)
    s1_body = (
        f"project: {project}\n"
        f"module: {module}\n"
        f"group: {group}\n"
        f"type: {doc_type}\n"
        f"type_detail: {get_type_name(doc_type, locale)}\n"
        f"doc_number: {short_id}\n"
        + (f"card: {s1_card_label}\n" if s1_card_label else "")
        + f"title: {title}"
    )

    # ── Section 2: review instructions ───────────────────────────────────────
    s2_body = (
        f"Review the target document ({canonical_id}). Read it, evaluate it against its\n"
        "requirements and pass criteria, then submit a verdict (see below).\n"
        "Do NOT modify the document — a review is a child record attached to it; the\n"
        "approve/reject decision is made by a human afterward."
    )

    # ── Section 3: reference documents (target first, then extras) ───────────
    s3_lines = list(_reference_doc_lines(canonical_id, base, locale, card_labels.get(canonical_id)))
    if ref_doc_ids:
        for d in ref_doc_ids:
            if d == canonical_id:
                continue
            s3_lines.extend(_reference_doc_lines(d, base, locale, card_labels.get(d)))
    s3_body = (
        f"Note: All GET requests require an Authorization: Bearer {raw_token} header\n\n"
        + "\n".join(s3_lines)
    )

    # ── Section 4: recent documents in the group — REMOVED ──
    # See build_mention's Section 4 comment; group_recent_docs stays accepted for
    # caller compatibility but is no longer rendered.

    # ── Section 5: review submission (inbox action:review) ────────────────────
    # Keep the address and credential inline.
    # The action:review body format/example (verdict enum, findings shape) lives behind
    # the `submit` help item, which builds the review contract for review tokens; the
    # Verdict guide section below keeps the verdict semantics inline.
    loc = template_provision.normalize_locale(locale)
    s5_body = (
        f"Submit your review: POST {base}/inbox\n"
        f"Authorization: Bearer {raw_token}\n"
        "\n"
        f"{_SUBMIT_POINTER_TEXT[loc].format(url=f'{base}/help/items/submit/format')}\n"
        f"{_REVIEW_FILE_SUBMIT_TEXT[loc]}"
    )

    # ── Section 6: scratch directory ─────────────────────────────────────────
    # Review workers share the FlowGate group-worktree filesystem as well. Keep
    # the same {SCRATCH} terminology used by task/test worker instructions.
    s6_body = (
        "`{SCRATCH}` means this token's scratch directory. Write every non-source artifact, "
        "review dump, JSON, cache, and note inside this token's scratch directory only; do not "
        "leave them in the source tree, server cwd, or OS temp. The current working directory "
        "is a per-run temporary folder that may be deleted when the run ends."
    )

    # ── Section 7: verdict guide (inline — no help endpoint for verdicts) ────
    s7_body = (
        "verdict values:\n"
        "- pass   : meets requirements, no blocking issues\n"
        "- issues : defects found; list each one in findings (locus + note)\n"
        "- hold   : cannot decide yet (missing context / blocked)\n"
        "\n"
        "findings is a list of {locus, note}. The server counts them — do not write counts yourself.\n"
        "\n"
        "A finding whose only reason is a question (one you asked in this review, or an answered "
        "question you were given) and no defect of its own may add \"cause\": \"question\" and "
        "names that question (Q<seq> or item <id>) in its locus. Never put \"cause\" on a finding "
        "that reports a defect, even when it also names a question: report the defect as a finding "
        "without \"cause\"."
    )

    # ── Clarification guide (embedded query POST + no-choices guard; hoisted to top in assembly) ──
    # The review token is bound to the target document, so anchor the embedded query
    # POST at canonical_id. See _clarification_guide_body.
    s8_body = _clarification_guide_body(base, canonical_id, raw_token, locale)

    sections = [
        _section("Document information", s1_body),
        # hoist the clarification guide (with the no-choices guard)
        # directly under the document-identity header so it is actually read.
        _section("Clarification guide", s8_body),
        # set 3 (L-0005): central help-index block, same slot as
        # build_mention.
        _help_index_section(base, raw_token, locale, kind="review"),
    ]
    # D-3: a review token resolves to ["read", "grep"] server side. Reviewing a
    # TR against the source it claims to have changed needs exactly that, and the mention
    # withholding it made the reviewer take the report's word for it.
    if _include_remote_source_crud(project):
        review_tools = _remote_source_crud_section(
            base, raw_token, doc_type, action_scope="review", locale=locale
        )
        if review_tools:
            sections.append(review_tools)
    kind, s7_title = "review", "Verdict guide"
    case_results = None
    if str(doc_type).upper() == "TS":
        # a test card's scenario: the reviewer writes each case's result before its verdict (``test_cycle``)
        from flowgate.delivery.verify.runs import direct_mention  # noqa: PLC0415
        case_results = _section("Case results", direct_mention.case_review_body(base, canonical_id, review_round))
        ends = direct_mention.scenario_review_text(canonical_id, review_round)
        if ends is not None:
            # kept by the scenario API: the reviewer tells the end and the server decides by the cases
            kind, s7_title = "review_cases", "End of the review"
            s2_body, s7_body = ends["instructions"], ends["end"]
            s5_body = s5_body.replace(_REVIEW_FILE_SUBMIT_TEXT[loc], ends["submission"])
    sections.append(_section("Review instructions", s2_body))
    if case_results:
        sections.append(case_results)
    scope_context_body = _scope_context_section(target_doc)
    if scope_context_body:
        sections.append(_section("Actual changed-files manifest (server-computed)", scope_context_body))
    sections.extend([
        _section("Reference documents", s3_body),
        # Document lookup guidance lives in the `document_access` help item, not inline.
    ])
    sections.append(_section("Review submission", s5_body))
    sections.append(_section("Scratch directory", s6_body))
    sections.append(_section(s7_title, s7_body))
    # recency: repeat the no-choices guard at the very bottom (see build_mention).
    sections.append(_section("Reminder", _no_choices_reminder(base, canonical_id, locale)))

    return compose(sections, kind=kind, locale=locale)
