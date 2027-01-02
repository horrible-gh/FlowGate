"""Last ``build_mention`` stages: order the sections and render the card or the ordinary mention."""
from __future__ import annotations

from typing import Optional

from flowgate.ai.prompt.blocks.compose import compose
from flowgate.ai.prompt.mention.section_helpers import _help_index_section, _section
from flowgate.ai.prompt.mention.question_guides import _continuous_guide_body, _continuous_review_reminder
from flowgate.ai.prompt.mention.build_context import _card_mention_input
from flowgate.ai.prompt.mention.build_mode import MentionMode


def _assemble_sections(
    *,
    mode: MentionMode,
    s1_body: str,
    s2_header: str,
    s2_body: str,
    s3_body: str,
    s5_body: str,
    s6_body: str,
    s8_header: str,
    s8_body: str,
    policy_section: str,
    source_crud_section: str,
    snapshot_policy_section: str,
    scope_section: str,
    nt_authoring_section: str,
    ts_authoring_section: str,
    template_section: str,
    human_rejection_section: str,
    review_section: str,
    qa_lines: list[str],
    prev_doc_id_value: str,
    continuous_mode: bool,
    first_write: bool,
    spec_rewrite: bool,
    edit_reason: str,
    action_scope: str,
    group_id: str,
    raw_token: str,
    locale: str,
) -> tuple[list, str]:
    """Return the sections in prompt order and the task kind."""
    base, is_edit, redo = mode.base, mode.is_edit, mode.redo
    first_work, review_continuous = mode.first_work, mode.review_continuous
    # ── Assembly ──────────────────────────────────────────────────────────────
    sections = [
        _section("Document information", s1_body),
        # the clarification guide is hoisted directly under the
        # document-identity header (was last → ignored). The no-choices guard lives
        # inside s8_body so workers stop offering options the remote run can't answer.
        # In continuous mode the header/body swap to the unmanned work block (s8_header).
        _section(s8_header, s8_body),
        # The user's section policies (qa, report, test for this document type) in
        # their own words, right under the guide that tells the worker how to ask -- no help link to follow.
        policy_section,
        # The central help-index block sits once per
        # mention, directly below the identity + guide blocks and above everything the
        # index can answer in depth.
        _help_index_section(base, raw_token, locale, kind="review" if review_continuous else "edit" if is_edit else "new"),
    ]
    # D-5: the tool section moves up to the highest slot it is allowed to take —
    # under the identity header and the continuous/clarification block (which tell the worker
    # who it is and how to ask), above the instruction/scope/authoring sections it used to
    # sit below. It was previously buried after the template and authoring blocks, which is
    # where long mentions stop being read.
    if source_crud_section:
        sections.append(source_crud_section)
    if snapshot_policy_section:
        sections.append(snapshot_policy_section)
    sections.append(_section(s2_header, s2_body))
    if scope_section and not review_continuous:
        sections.append(scope_section)
    if nt_authoring_section and not review_continuous:
        sections.append(nt_authoring_section)
    if ts_authoring_section and not review_continuous:
        sections.append(ts_authoring_section)
        # The verified-commands list lives in the `test_commands`
        # help item, auto-visible in the index whenever a TS is being authored, so no pointer
        # line is needed here either (same "absorbed into the index" rule as recent_documents).
        # The engine-recipe block rides along: help_catalog._content_test_commands now carries it as
        # `engine_recipes`, so the registry is still taught on the first help call
        # without this mention inlining it.
    if template_section and not review_continuous:
        sections.append(template_section)
    sections.append(_section("Reference documents", s3_body))
    if qa_lines:
        sections.append("\n".join(qa_lines).strip())
    # Document lookup guidance lives in the `document_access` help item; do not duplicate it inline.
    if human_rejection_section:
        sections.append(human_rejection_section)
    if review_section:
        sections.append(review_section)
    # Review phase suppresses the action:new artifact POST section: the worker must
    # register Qs, not create the next document. The Q POST is embedded in s8_body instead.
    if not review_continuous:
        sections.append(_section("Artifact registration", s5_body))
    sections.append(_section("Scratch directory", s6_body))
    # The document-type guide is available through the help index.
    # recency: repeat the no-choices guard at the very bottom so a long
    # prompt does not bury it; recency weighting keeps it in the worker's view.
    # Continuous mode repeats the unmanned directive instead (no Q-registration guard);
    # review phase repeats the "register a Q, do not create a document, wait for go" line.
    if review_continuous:
        sections.append(_section("Reminder", _continuous_review_reminder(base, prev_doc_id_value, locale)))
    elif continuous_mode:
        sections.append(_section("Reminder", _continuous_guide_body(locale, review_mode=False)))
    else:
        sections.append(_section("Reminder", "Register necessary questions through Q; do not ask interactive questions. "
                                 f"Read GET {base}/help/items/question/register before registering."))

    task_kind = (
        "first_work" if first_work else
        "first_write" if is_edit and first_write and not spec_rewrite else
        "rework" if is_edit and edit_reason == "rejected" else
        "redo" if redo else
        "edit" if is_edit else "preflight" if review_continuous else "new"
    )
    from flowgate.flow.graph.ports import first_names_hooks
    title_request = first_names_hooks.title_request(
        group_id, locale, "preflight" if review_continuous else action_scope)
    if title_request:
        heading = {"ko": "작업 이름", "ja": "作業名", "en": "Task names"}.get(locale, "작업 이름")
        sections.append(_section(heading, title_request))
    return sections, task_kind


def _compose_mention(
    *,
    mode: MentionMode,
    sections: list,
    task_kind: str,
    card_token_rec: Optional[dict],
    raw_token: str,
    card_locale: Optional[str],
    locale: str,
    card_node: Optional[str],
    action_scope: str,
    continuous: bool,
    project: str,
    module: str,
    group: str,
    parent_doc_id: str,
    parent_revision_no: int,
    edit_reason: str,
    s1_type: str,
    s1_title: str,
    target_doc_id: str,
    effective_ref_ids: list,
    post_body: Optional[dict],
    template_section: str,
    nt_authoring_section: str,
    rejection_text: str,
    qa_lines: list[str],
) -> str:
    """Return the card mention when a card token selects one, otherwise the ordinary mention."""
    base, is_edit, scope_type = mode.base, mode.is_edit, mode.scope_type
    next_type_value = mode.next_type_value
    current_review, review_row_id = mode.current_review, mode.review_row_id
    mention = None
    if (card_token_rec is not None and action_scope in ("new", "edit")
            and not continuous and str(scope_type or "").upper() not in {"WP", "TS", "TSR"}):
        references = list(dict.fromkeys(ref for ref in effective_ref_ids if ref and ref != target_doc_id))
        rejection_ref = None
        if is_edit and edit_reason == "rejected":
            rejection_ref = ", ".join(
                f"{key}={post_body[key]}" for key in ("rejection_id", "review_id")
                if post_body.get(key) is not None
            )
        mention = _card_mention_input(
            card_token_rec, raw_token, base, card_locale or locale, task_kind,
            scope_type, target_doc_id, s1_type, s1_title, action_scope, references,
            parent_revision_no if is_edit else None, edit_reason if is_edit else None,
            rejection_ref, None if is_edit else {
                "next_type": next_type_value, "project": project, "module": module,
                "group": group, "target_id": parent_doc_id,
            },
            bool(template_section), bool(nt_authoring_section), card_node,
            rejection_text, current_review, qa_lines,
        )
    legacy = compose(sections, kind=task_kind, locale=locale)
    if review_row_id is not None:
        from flowgate.ai.prompt import terminal_prompt
        legacy = terminal_prompt.with_printed_review(legacy, review_row_id)
    if mention is None:
        return legacy
    from flowgate.ai.prompt.blocks.mention import render_mention
    return render_mention(legacy, locale=card_locale or locale, **mention).text
