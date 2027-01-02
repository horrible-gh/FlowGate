"""``build_mention``: the ordered worker prompt sections of a card token.

``service`` re-exports ``build_mention``.
"""
from __future__ import annotations

from typing import Optional

from flowgate.ai.prompt.mention.build_mode import _resolve_mode
from flowgate.ai.prompt.mention.build_identity import _document_information, _human_rejection
from flowgate.ai.prompt.mention.build_task import _scope_and_authoring, _task_instructions
from flowgate.ai.prompt.mention.build_materials import _automated_review, _reference_materials
from flowgate.ai.prompt.mention.build_submit import _artifact_registration
from flowgate.ai.prompt.mention.build_guides import _guides_and_policy, _template_and_tools
from flowgate.ai.prompt.mention.build_assembly import _assemble_sections, _compose_mention


def build_mention(
    *,
    # Parent document information
    project: str,
    module: str,
    group: str,
    parent_type: str,
    parent_doc_number: str,
    parent_title: str,
    parent_doc_id: str,
    # Head sequence item
    head_type: str,
    head_status: str,
    # Token/scratch
    scratch_dir: str,
    raw_token: str,
    # API
    api_base_url: str,
    parent_canonical_doc_id: str = "",
    # Recent documents (legacy argument; no longer rendered)
    # Item format: {"doc_id": <canonical>, "doc_type": str, "seq": int, "title": str, "status": str}
    group_recent_docs: Optional[list] = None,
    # Canonical group identifier
    group_id: str = "",
    # Canonical ID list of additional reference documents (multiple supported)
    ref_doc_ids: Optional[list] = None,
    # action_scope: decides the action value in the section 5 POST body ("new" | "edit")
    action_scope: str = "new",
    # Latest AI review for the document's current revision (edit mentions only).
    current_review: Optional[dict] = None,
    # Latest rejection_history item. None preserves direct-caller compatibility; the
    # token-record path always supplies a dict (possibly empty) and is authoritative.
    rejection_target: Optional[dict] = None,
    parent_revision_no: int = 0,
    parent_content_state: Optional[str] = None,
    self_check_notice: Optional[str] = None,
    edit_reason: str = "user_comment",
    # an edit that writes the FIRST content into an existing empty
    # document (a Graph card's instruction stage writing into its line's empty document,
    # ``node_dispatch._instruction_job``). It is no revision: Section 2 says so, names no
    # review feedback and tells the worker to keep the document's existing header. Only
    # read with action_scope="edit"; every other mention is byte-identical without it.
    # When the empty document is a work report (TR), the card's work comes first: Section 2 and the task block tell
    # the worker to do the instruction's work in the source and to write the report from its result.
    first_write: bool = False,
    # With ``first_write``, the target is a test card's scenario (TS) that already holds a body which is no
    # specification with cases (a description, or a legacy scenario an earlier attempt left). Section 2 then says the
    # body is there and must be rewritten as a specification, and that declaring the contract in the header is
    # required -- "no body yet / keep the header as it is" made the writer keep the legacy form.
    spec_rewrite: bool = False,
    # An edit of a report whose work a rewind took out of the source: Section 2 and the task block tell the worker to
    # do the instruction's work in the source again and to write the report anew. ``first_write`` and a rejection
    # keep their own text.
    redo: bool = False,
    # Display locale for human-readable doc-type names (ko/ja/en). Codes stay bare
    # for machine round-trip; the localized name is emitted alongside as *_detail.
    locale: str = "ko",
    # Section 1 ('## Document information') override. In the advance/new
    # hand-off, parent_* describes the workflow-sequence-owning R (the spine, used for
    # target_id / prev_doc_id / token doc_ref). The head document the worker actually
    # builds upon is its predecessor — for an NR step the N, for a TR step the T. When
    # these are supplied (and not an edit), Section 1 reflects the predecessor instead
    # of the spine R; the threading fields (Section 2 target_id, Section 5 prev_doc_id)
    # keep using parent_*, unchanged.
    head_doc_type: Optional[str] = None,
    head_doc_number: Optional[str] = None,
    head_doc_title: Optional[str] = None,
    # The head document's stored id: names the card holding it in Section 1 (the ``card:`` line).
    head_canonical_doc_id: Optional[str] = None,
    # Continuous (unmanned) work. When True (and not an
    # edit), the Clarification guide and the bottom Reminder are replaced by the
    # delegation/unmanned/no-stop/autonomous block instead of the Q-registration guard.
    continuous: bool = False,
    # Continuous AI-review mode (AI review mode). When True (with
    # ``continuous``), the replacement block is the review variant that keeps the Q
    # latitude (scrutinise → Q-if-blocked → else proceed) instead of "never stop, never ask".
    continuous_review_mode: bool = False,
    card_token_rec: Optional[dict] = None,
    card_locale: Optional[str] = None,
    card_node: Optional[str] = None,
) -> Optional[str]:
    """Return the assembled worker prompt.

    Insert a placeholder into next_type based on the head state:
      - no head_type                → <Sequence undecided>
      - head_type with in_progress  → <In progress: {head_type}>
      - head_type with pending      → {head_type} (normal)

    When ref_doc_ids is provided, add multiple reference documents to section 3
    ('## Reference documents'). If ref_doc_ids contains the same slash-path as
    the head, remove the duplicate before output.
    """
    mode = _resolve_mode(
        head_type=head_type, head_status=head_status, api_base_url=api_base_url, action_scope=action_scope,
        redo=redo, first_write=first_write, spec_rewrite=spec_rewrite, edit_reason=edit_reason,
        parent_type=parent_type, continuous=continuous, continuous_review_mode=continuous_review_mode,
        current_review=current_review, parent_canonical_doc_id=parent_canonical_doc_id, parent_doc_id=parent_doc_id,
        parent_revision_no=parent_revision_no, parent_content_state=parent_content_state,
    )
    s1_body, s1_type, s1_title = _document_information(
        mode=mode, head_doc_type=head_doc_type, head_doc_number=head_doc_number, head_doc_title=head_doc_title,
        head_canonical_doc_id=head_canonical_doc_id, parent_type=parent_type, parent_doc_number=parent_doc_number,
        parent_title=parent_title, parent_canonical_doc_id=parent_canonical_doc_id, project=project, module=module,
        group=group, group_id=group_id, locale=locale,
    )
    human_rejection_section, rejection_text = _human_rejection(
        mode=mode, edit_reason=edit_reason, rejection_target=rejection_target,
    )
    s2_header, s2_body = _task_instructions(
        mode=mode, first_write=first_write, spec_rewrite=spec_rewrite,
        parent_canonical_doc_id=parent_canonical_doc_id, parent_doc_id=parent_doc_id,
        parent_revision_no=parent_revision_no, head_type=head_type, project=project, module=module, group=group,
        locale=locale, human_rejection_section=human_rejection_section,
    )
    scope_section, ts_authoring_section, nt_authoring_section = _scope_and_authoring(mode=mode, locale=locale)
    target_doc_id, effective_ref_ids, qa_lines, s3_body = _reference_materials(
        mode=mode, ref_doc_ids=ref_doc_ids, parent_canonical_doc_id=parent_canonical_doc_id,
        parent_doc_id=parent_doc_id, group_id=group_id, raw_token=raw_token, locale=locale,
    )
    review_section = _automated_review(mode=mode, parent_revision_no=parent_revision_no, target_doc_id=target_doc_id)
    s5_body, post_body, prev_doc_id_value = _artifact_registration(
        mode=mode, project=project, module=module, group=group, group_id=group_id, parent_type=parent_type,
        parent_canonical_doc_id=parent_canonical_doc_id, parent_doc_id=parent_doc_id,
        parent_revision_no=parent_revision_no, parent_content_state=parent_content_state, head_type=head_type,
        edit_reason=edit_reason, rejection_target=rejection_target, raw_token=raw_token, locale=locale,
    )
    s6_body, continuous_mode, s8_header, s8_body, policy_section = _guides_and_policy(
        mode=mode, continuous=continuous, prev_doc_id_value=prev_doc_id_value, raw_token=raw_token,
        card_token_rec=card_token_rec, group_id=group_id, locale=locale,
    )
    template_section, source_crud_section, snapshot_policy_section = _template_and_tools(
        mode=mode, parent_type=parent_type, head_type=head_type, project=project, raw_token=raw_token,
        action_scope=action_scope, self_check_notice=self_check_notice, locale=locale,
    )
    sections, task_kind = _assemble_sections(
        mode=mode, s1_body=s1_body, s2_header=s2_header, s2_body=s2_body, s3_body=s3_body, s5_body=s5_body,
        s6_body=s6_body, s8_header=s8_header, s8_body=s8_body, policy_section=policy_section,
        source_crud_section=source_crud_section, snapshot_policy_section=snapshot_policy_section,
        scope_section=scope_section, nt_authoring_section=nt_authoring_section,
        ts_authoring_section=ts_authoring_section, template_section=template_section,
        human_rejection_section=human_rejection_section, review_section=review_section, qa_lines=qa_lines,
        prev_doc_id_value=prev_doc_id_value, continuous_mode=continuous_mode, first_write=first_write,
        spec_rewrite=spec_rewrite, edit_reason=edit_reason, action_scope=action_scope, group_id=group_id,
        raw_token=raw_token, locale=locale,
    )
    return _compose_mention(
        mode=mode, sections=sections, task_kind=task_kind, card_token_rec=card_token_rec, raw_token=raw_token,
        card_locale=card_locale, locale=locale, card_node=card_node, action_scope=action_scope, continuous=continuous,
        project=project, module=module, group=group, parent_doc_id=parent_doc_id,
        parent_revision_no=parent_revision_no, edit_reason=edit_reason, s1_type=s1_type, s1_title=s1_title,
        target_doc_id=target_doc_id, effective_ref_ids=effective_ref_ids, post_body=post_body,
        template_section=template_section, nt_authoring_section=nt_authoring_section, rejection_text=rejection_text,
        qa_lines=qa_lines,
    )
