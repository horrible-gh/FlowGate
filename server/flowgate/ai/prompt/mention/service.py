"""R018 enhancement: prompt service with richer worker context.

After the R018 §2-1 enhancement, prompts are generated as ordered sections.

Section layout (D027, P005). the requirement/the earlier implementation hoisted the Q guide from the
bottom to right below Document information so workers actually read it, and the
"don't offer choices" guard now lives inside it. the regression (the earlier change) / the review
further aligned the guide with the real mechanism — questions are document-bound
query data (POST /q/{doc_id}/questions), NOT a Q document — and embedded a
ready-to-send POST so there is a zero-friction alternative to offering choices.
The guard is also repeated once at the very bottom (recency) so a long prompt
does not bury it:
  1. Document information
  2. Clarification guide      (query-registration POST address + no-choices guard; the
                               ready-to-send body example moved to the `question` help
                               item — the earlier change D-0003 "kept, abridged")
  3. Help                     (central help-index block, L-0005 §2-10 — once per worker
                               mention, right below the identity + guide blocks)
  4. Instruction to include the next document header
  5. Reference documents      (one line each for head + selected: {slash-path}: GET {url})
  6. Recent documents in the group — REMOVED (D-0003 "dropped"); the
                                       `group_documents` help item covers it
  7. Artifact registration    (edit: complete POST example, unchanged; new: address +
                                a pointer to the `submit` help item — D-0003 §3-2/§3-5)
  8. Scratch directory        (token-owned path for doc_path files)
  9. doc_type guide           — REMOVED (D-0003 §3-2 "dropped"); it was already a one-line
                               help URL and is absorbed into the always-visible
                               `doc_type` entry of the help index
 10. Reminder                 (the no-choices guard repeated for recency)

Insert a placeholder into next_type based on the head state:
  - no head            → <Sequence undecided>
  - head in_progress   → <In progress: {head_type}>
  - head pending       → {head_type} (normal)
"""
from __future__ import annotations
from flowgate.ai.prompt import terminal_prompt
from flowgate.ai.prompt.blocks.compose import compose

import json
import logging
from typing import Optional

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.workspace.document.repository.document_type_labels import get_type_name
from flowgate.workspace.document.core.constants import STEP_NOTE_MAX_CHARS
from flowgate.account.settings.system import source_mode as source_mode_service
from flowgate.delivery.verify.runs import command as test_command_service
from flowgate.ai.source.tools import registry as tool_registry
from flowgate.delivery.report.commit import scope as tr_scope_service
from flowgate.workspace.conversation.turns import query as conversation_query_service
from flowgate.workspace.conversation.turns.turn import turn_wire
from flowgate.workspace.conversation.repository import conversation_turns as turn_store
from flowgate.workspace.document.core import service as document_service
from flowgate.ai.prompt.blocks.blocks import documents as _documents_block
from flowgate.ai.prompt.blocks.blocks import source_tools as _source_tools_block
# The mention pieces moved to the modules below; every name stays importable from this module.
from flowgate.ai.prompt.mention.section_helpers import (
    BODY_UNREADABLE_ANSWER_REFERENCE, BODY_UNREADABLE_RULES, _DRYRUN_HINT, _HELP_INDEX_HEADER, _HELP_INDEX_TEXT,
    _INVESTIGATION_ONLY_TYPES, _api_base, _document_lookup_lines, _help_index_section, _include_remote_source_crud,
    _remote_source_crud_lines, _remote_source_crud_section, _section,
)
from flowgate.ai.prompt.mention.question_guides import (
    _CLARIFY_TEXT, _CONTINUOUS_REVIEW_REMINDER, _CONTINUOUS_REVIEW_TEXT, _CONTINUOUS_TEXT, _EDIT_TURN_END_TEXT,
    _QUESTION_FORMAT_POINTER, _QUESTION_PRECHECK_BRIEF, _QUESTION_PRECHECK_TEXT, _REMINDER_TEXT,
    _clarification_guide_body, _continuous_guide_body, _continuous_review_guide_body, _continuous_review_reminder,
    _no_choices_reminder, _question_precheck, _question_precheck_brief,
)
from flowgate.ai.prompt.mention.submit_copy import (
    _AUTHORING_GUIDE_POINTER_TEXT, _CHANGED_FILES_REQUIRED_TEXT, _PREDECESSOR_IDENTITY_WARNING_TEXT,
    _REJECTION_RESPONSE_PLACEHOLDER, _REJECTION_RESPONSE_REQUIRED_NOTICE, _REVIEW_FILE_SUBMIT_TEXT,
    _SEQUENCE_EDIT_ITEM_ID_COPY, _SEQUENCE_EDIT_METADATA_COPY, _SUBMIT_BODY_POINTER_TEXT, _SUBMIT_POINTER_TEXT,
    _WORK_INSTRUCTION_LABEL, _authoring_guide_pointer_section,
)
from flowgate.ai.prompt.mention.work_plan_scope import (
    _WORK_PLAN_SCOPE_COPY, _WORK_PLAN_SCOPE_HEAD_TYPE, _work_plan_provider_names, _work_plan_scope_lines,
    _work_plan_scope_section, _work_plan_type_counts,
)
from flowgate.ai.prompt.mention.authoring_guides import (
    _NT_AUTHORING_TEXT, _NT_AUTHORING_TYPES, _TS_AUTHORING_TEXT, _TS_AUTHORING_TYPES, _TS_POSIX_SHELL_GUIDANCE,
    _TS_SPEC_AUTHORING_TEXT, _TS_WINDOWS_SHELL_GUIDANCE, _nt_authoring_section, _ts_authoring_section,
    _ts_host_shell_guidance,
)
from flowgate.ai.prompt.mention.review_rows import (
    _parse_review_findings, identifiable_review_row_id, resolve_current_review_and_row_id,
)
from flowgate.ai.prompt.mention.card_materials import (
    _CARD_MATERIAL_HEADERS, _card_review_materials, _first_card_names, add_card_materials,
)
from flowgate.ai.prompt.mention.workflow_mentions import (
    build_sequence_edit_mention, build_work_plan_fill_mention, build_workflow_decision_mention,
)
# AUTO_REPORT_MAP is imported lazily at its use site to avoid a service import cycle.

logger = logging.getLogger(__name__)


# ── CH reference documents: inline turns instead of a bare GET link ──────
# work item 2. A '## Reference documents' entry naming a CH (chat)
# document used to be the same bare `{doc_id}: GET {url}` line as every other
# type. Fetching that URL returns only frontmatter — a CH document's real
# content lives in the conversation_turns table, not the documents.content
# column (0344), and the dedicated turn route (`GET /conversation/{doc_id}/
# turns`) 403s for every token whose action_scope is not exactly "chat" bound
# to that document. A continuous-hop worker (edit/new/review scope) therefore
# had no way to ever see the chat content a mention pointed it at. The server
# process itself is not scope-bound, so it reads the turns at mention-assembly
# time and inlines them here instead of leaving the worker a link it cannot
# follow. Non-CH references are unaffected — they keep the historical
# single-line GET-link format.
_CH_NO_TURNS_TEXT: dict[str, str] = {
    "ko": "(이 CH 문서에는 아직 턴이 없습니다)",
    "ja": "（このCH文書にはまだターンがありません）",
    "en": "(this CH document has no turns yet)",
}


def _reference_doc_lines(doc_dot_dash_path: str, base: str, locale: str = "ko",
                         card_label: Optional[str] = None) -> list[str]:
    """Lines for one '## Reference documents' entry.

    Every non-CH type keeps the single-line `{doc_id}: GET {url}` format
    unchanged. A CH-typed reference instead gets that same link line followed
    by its conversation turns (or a "no turns yet" line), inlined so a worker
    whose token scope cannot open `/conversation/{doc_id}/turns` still sees
    the actual chat content.

    ``card_label`` (``F11-2(작업 A) 지시서``, ``_legacy_card_labels``) names the card holding the document in
    front of its doc_id: `{card_label} · {doc_id}: GET {url}`. Without it the line is unchanged.
    """
    doc_url = f"{base}/document/{doc_dot_dash_path}"
    link_line = f"{doc_dot_dash_path}: GET {doc_url}"
    if card_label:
        link_line = f"{card_label} · {link_line}"
    try:
        doc = document_service.get_document(doc_dot_dash_path)
    except Exception:
        logger.exception("reference doc lookup failed for %s", doc_dot_dash_path)
        return [link_line]
    if doc is None or (doc.get("type_code") or "").upper() != "CH":
        return [link_line]

    try:
        conversation_query_service._ensure_readable_rows(doc_dot_dash_path)
        turns = turn_store.list_turns(doc_dot_dash_path)
    except Exception:
        logger.exception(
            "CH turn inline failed for %s; falling back to GET link", doc_dot_dash_path
        )
        return [link_line]

    lines = [link_line]
    if not turns:
        loc = template_provision.normalize_locale(locale)
        lines.append(_CH_NO_TURNS_TEXT.get(loc, _CH_NO_TURNS_TEXT["ko"]))
        return lines
    for row in turns:
        if row.get("deleted_at"):
            continue
        wire = turn_wire(row)
        speaker = wire.get("display_name") or wire.get("speaker") or "?"
        lines.append(f"--- turn {wire['seq']} [{speaker}] {wire.get('created_at') or ''} ---")
        lines.append(str(wire.get("body") or ""))
    return lines


# flowgate.v02test.0057 F57-4: where the Q guides send the worker for the question policy. A mention whose
# '## 사용자 방침' section carries the QA policy (build_mention, when the owner wrote one) points at it; every other
# mention keeps the help item pointer (the notices item still carries the question policy).
_POLICY_POINTER = {
    "ko": ("(도움말 notices 항목의 [사용자 질의 방침])", "(이 지시문 '사용자 방침' 절의 [사용자 질의 방침])"),
    "ja": ("(ヘルプ notices 項目の方針ブロック)", "(この指示文の「ユーザー方針」節)"),
    "en": ("(the policy block of the `notices` help item)", "(the 'User policy' section of this instruction)"),
}


def _point_at_inline_policy(text: str, locale: str = "ko") -> str:
    old, new = _POLICY_POINTER[template_provision.normalize_locale(locale)]
    return text.replace(old, new)


def _user_policy(raw_token, token_rec, group_id, doc_type, locale="ko"):
    """``(section, included)``: '## 사용자 방침' with the section policies a card work AI receives
    (flowgate.v02test.0057 F57-4), or "", and the policy sections actually in it (e.g. ``("report",)``)."""
    from flowgate.workspace.question import policy as question_policy
    try:
        rec = token_rec or {}
        if not rec.get("issued_to") and raw_token:
            from flowgate.account.identity.tokens import service as token_service
            rec = token_service._find_token_by_raw(raw_token) or {}
        body, included = question_policy.prompt_parts(
            rec.get("issued_to"), group_id or rec.get("group_id"), card=True, doc_type=doc_type,
            locale=template_provision.normalize_locale(locale))
    except Exception:  # the policy is guidance; it never aborts a mention
        logger.warning("user policy section failed", exc_info=True)
        return "", ()
    if not body:
        return "", ()
    return _section(question_policy.heading(template_provision.normalize_locale(locale)), body), included


def _user_policy_section(raw_token, token_rec, group_id, doc_type, locale="ko") -> str:
    """'## 사용자 방침' with the section policies a card work AI receives (flowgate.v02test.0057 F57-4), or ""."""
    return _user_policy(raw_token, token_rec, group_id, doc_type, locale)[0]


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
    # Recent documents in the group (R018 §2-3, P005 §3-3) — up to 5, seq DESC
    # Item format: {"doc_id": <canonical>, "doc_type": str, "seq": int, "title": str, "status": str}
    group_recent_docs: Optional[list] = None,
    # group_id (canonical) — used for the section 4 navigation URL
    group_id: str = "",
    # T358: canonical ID list of additional reference documents (multiple supported)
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
    first_write: bool = False,
    # F134: with ``first_write``, the target is a test card's scenario (TS) that already holds a body which is no
    # specification with cases (a description, or a legacy scenario an earlier attempt left). Section 2 then says the
    # body is there and must be rewritten as a specification, and that declaring the contract in the header is
    # required -- "no body yet / keep the header as it is" made the writer keep the legacy form.
    spec_rewrite: bool = False,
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
    # edit), the Clarification guide §2 and the bottom Reminder §9 are replaced by the
    # delegation/unmanned/no-stop/autonomous block instead of the Q-registration guard.
    continuous: bool = False,
    # Continuous AI-review mode (AI review mode). When True (with
    # ``continuous``), the replacement block is the review variant that keeps the Q
    # latitude (scrutinise → Q-if-blocked → else proceed) instead of "never stop, never ask".
    continuous_review_mode: bool = False,
    # the work-plan proposal scope a person chose on screen
    # ({quantity_type_codes, step_keys, provider_ids}). Read ONLY when the head type is
    # WP and this is not an edit; every other mention is byte-identical without it.
    work_plan_scope: Optional[dict] = None,
    card_token_rec: Optional[dict] = None,
    card_locale: Optional[str] = None,
    card_node: Optional[str] = None,
) -> Optional[str]:
    """Return an R018-enhanced prompt string.

    Insert a placeholder into next_type based on the head state:
      - no head_type                → <Sequence undecided>
      - head_type with in_progress  → <In progress: {head_type}>
      - head_type with pending      → {head_type} (normal)

    When ref_doc_ids is provided, add multiple reference documents to section 3
    ('## Reference documents'). If ref_doc_ids contains the same slash-path as
    the head, remove the duplicate before output.
    """
    if not head_type:
        next_type_value = "<Sequence undecided>"
    elif head_status != "pending":
        next_type_value = f"<In progress: {head_type}>"
    else:
        next_type_value = head_type

    base = _api_base(api_base_url)

    is_edit = action_scope == "edit"
    # Review phase: a continuous run with AI review mode
    # ON is the pre-flight Q-registration phase, not "go". All "create the next document"
    # guidance (the new-document section) is removed so the worker only registers Qs.
    review_continuous = continuous and continuous_review_mode and not is_edit

    # Pair what this mention PRINTS about the current review with the row id it answers, from
    # ONE query — before the printing block below, so both that
    # block and the artifact template's review_id use the same resolved content. Only for the
    # rejection-rework path: a normal edit answers no rejection and must not even look.
    review_row_id = None
    if is_edit and edit_reason == "rejected" and current_review:
        resolved_review, review_row_id = resolve_current_review_and_row_id(
            current_review, parent_canonical_doc_id or parent_doc_id, parent_revision_no
        )
        if resolved_review is not None:
            current_review = resolved_review

    if is_edit and parent_content_state is not None:
        snapshot_identity = (f"doc_id={parent_canonical_doc_id or parent_doc_id}, "
                             f"revision_no={parent_revision_no}, content_state={parent_content_state}")
    else:
        snapshot_identity = None

    # ── Section 1: document information ──────────────────────────────────────
    # Anchor at the step's predecessor (head_doc_*) when supplied for a new hand-off;
    # otherwise fall back to the sequence-owning parent (also the correct value for
    # the first step and for in-place edits). See the head_doc_* param docs above.
    if head_doc_type and not is_edit:
        s1_type = head_doc_type
        s1_doc_number = head_doc_number or parent_doc_number
        s1_title = head_doc_title if head_doc_title is not None else parent_title
    else:
        s1_type = parent_type
        s1_doc_number = parent_doc_number
        s1_title = parent_title
    if head_doc_type and not is_edit:
        s1_canonical_doc_id = head_canonical_doc_id or ""
    else:
        s1_canonical_doc_id = parent_canonical_doc_id or ""
    # The card holding this document, next to its doc_number, so the worker calls it by card (F11-2(작업 A)
    # 지시서), not by the document number. No line when no numbered card holds it.
    s1_card_label = _legacy_card_labels(group_id, [s1_canonical_doc_id], locale).get(s1_canonical_doc_id)
    s1_body = (
        f"project: {project}\n"
        f"module: {module}\n"
        f"group: {group}\n"
        f"type: {s1_type}\n"
        f"type_detail: {get_type_name(s1_type, locale)}\n"
        f"doc_number: {s1_doc_number}\n"
        + (f"card: {s1_card_label}\n" if s1_card_label else "")
        + f"title: {s1_title}"
    )
    # workflow_decision_service imports mention_service, so importing its constant at
    # module load time creates a cycle before AUTO_REPORT_MAP has been defined.
    from flowgate.flow.workflow.decision.service import AUTO_REPORT_MAP

    if head_doc_type and not is_edit and s1_type.upper() in AUTO_REPORT_MAP.values():
        loc = template_provision.normalize_locale(locale)
        s1_body += f"\n{_PREDECESSOR_IDENTITY_WARNING_TEXT[loc]}"

    # ── Edit-only human rejection feedback ──────────────────────
    # Rendered only for a rejection rework (action_scope="edit", edit_reason="rejected"),
    # from the SAME rejection_target object that fills the POST's rejection_id/review_id
    # below — the display here and the answered target can never name different
    # rejections. Malformed/absent history already surfaces as an empty
    # rejection_target (build_mention_from_token_rec), so no reason means no section,
    # never a failed mention.
    human_rejection_section = ""
    if is_edit and edit_reason == "rejected" and rejection_target:
        human_reason = rejection_target.get("reason")
        if isinstance(human_reason, str) and human_reason.strip():
            human_rejection_lines = [human_reason]
            human_rejection_id = rejection_target.get("rejection_id")
            if isinstance(human_rejection_id, str) and human_rejection_id.strip():
                human_rejection_lines.extend(["", f"rejection_id: {human_rejection_id.strip()}"])
            human_rejection_section = _section(
                "Human rejection (latest)", "\n".join(human_rejection_lines)
            )

    # ── Section 2: creation or in-place revision instructions ────────────────
    if is_edit and first_write and spec_rewrite:
        target_doc_id = parent_canonical_doc_id or parent_doc_id
        s2_header = "Writing instructions"
        s2_body = (
            f"Rewrite the content of the existing document {target_doc_id} in place.\n"
            "This document already has a body, but it is not a test specification this card can approve and run "
            "(a description, or a scenario in the legacy executable form). Read it, then replace the whole body: "
            "this is not a revision and there is no review feedback.\n"
            "Write it as a specification TS: declare `test_contract_version: 2` in the header (front matter) -- add "
            "it when it is missing; this is required and is not a header change to avoid -- and keep the other "
            "header fields as they are. Write the specification section with one or more `### TC-001: <title>` "
            "cases as the TS authoring guide describes.\n"
            "A body in the legacy grammar (a `## Test Cases` section with `cmd` lines, no "
            "`test_contract_version: 2`) is refused for a test card's scenario.\n"
            "Submit the complete document content."
        )
    elif is_edit and first_write:
        target_doc_id = parent_canonical_doc_id or parent_doc_id
        s2_header = "Writing instructions"
        s2_body = (
            f"Write the content of the existing document {target_doc_id} in place.\n"
            "This document has no body yet: this is its first write, not a revision, "
            "and there is no review feedback.\n"
            "Keep the document's existing header (front matter) as it is; there is no "
            "next-document header to add.\n"
            "Submit the complete document content."
        )
    elif is_edit:
        target_doc_id = parent_canonical_doc_id or parent_doc_id
        s2_header = "Revision instructions"
        s2_body = (
            f"Revise the existing document {target_doc_id} in place.\n"
            f"Current revision: {parent_revision_no}\n"
            + ("Read the target document and the review feedback below before editing.\n"
               if current_review or human_rejection_section else "Read the target document before editing.\n")
            + "Preserve the document identity and submit the complete revised content."
        )
    elif review_continuous:
        # Review phase: show WHICH step would be produced (so the worker can scrutinise it)
        # but make clear it must NOT be created yet — this is Q-gathering, not creation.
        s2_header = "Step under review (do NOT create it yet)"
        next_type_detail = f"next_type_detail: {get_type_name(head_type, locale)}\n" if head_type else ""
        s2_body = (
            "The next step that the unmanned run WOULD produce after the go is shown below. "
            "In this review phase, do NOT create it — only review it and register any Q.\n"
            "\n"
            f"next_type: {next_type_value}\n"
            f"{next_type_detail}"
            f"target_id: {parent_doc_id}"
        )
    else:
        s2_header = "Instruction to include next document header"
        next_type_detail = f"next_type_detail: {get_type_name(head_type, locale)}\n" if head_type else ""
        # task 2.5: fence the 7-field block so downstream Markdown viewers
        # (MdViewer and any other renderer of this mention) preserve its line
        # breaks as-is instead of collapsing them as soft line breaks inside a
        # normal paragraph (the the earlier change display bug the requirement reported). Only
        # the wrapper is new -- the inner LF-per-field values are unchanged.
        s2_body = (
            "```text\n"
            f"next_type: {next_type_value}\n"
            f"{next_type_detail}"
            f"project: {project}\n"
            f"module: {module}\n"
            f"group: {group}\n"
            "title: <Title here>\n"
            f"target_id: {parent_doc_id}\n"
            "```"
        )

    # ── Work scope guard ──────────────
    # When the worker is asked to produce (or revise) an investigation document
    # (N investigation-instruction / NR investigation-report), state that the task is investigation-only.
    # This prevents workers from implementing code while writing a report —
    # implementation is carried out separately in a T (work-instruction) document.
    scope_type = parent_type if is_edit else head_type
    scope_section = ""
    if scope_type in _INVESTIGATION_ONLY_TYPES:
        scope_section = _section(
            "Work scope",
            f"This is an investigation document ({scope_type}). Investigate and report "
            "findings ONLY.\n"
            "Do NOT modify, create, or implement any source code or files. Implementation "
            "is performed\n"
            "separately in a T "
            f"({_WORK_INSTRUCTION_LABEL[template_provision.normalize_locale(locale)]}) "
            "document.",
        )

    # ── TS authoring guidance ────────────────────────────────────────────────
    # A worker whose head/target is a TS must be told to fetch the 3-section case-block
    # grammar before writing one. Group 0372 set 3 (D-0003 §3-2): the mention now carries
    # only the pointer — the full grammar lives behind the authoring_guide help item.
    ts_authoring_section = ""
    if scope_type in _TS_AUTHORING_TYPES:
        ts_authoring_section = _authoring_guide_pointer_section(
            "Test scenario authoring (TS)", "TS", locale, base
        )

    # ── N/T instruction authoring guidance ────
    # Only reached when the run chose ai_direct: in auto_approved mode N/T are
    # auto-completed server-side and never arrive here as a worker mention.
    # Group 0372 set 3 (D-0003 §3-2): pointer only, same reduction as TS above.
    nt_authoring_section = ""
    if scope_type in _NT_AUTHORING_TYPES:
        nt_authoring_section = _authoring_guide_pointer_section(
            f"Instruction authoring ({scope_type})", scope_type, locale, base
        )

    if snapshot_identity is not None:
        s2_body += "\n" + snapshot_identity + "\nUse this document revision as expected_revision; read again if the body is unreadable."

    # ── Section 3: reference documents ───────────────────────────────────────
    # Format: {dot-dash-path}: GET {url}  (use only the new format)
    s3_lines = []
    effective_ref_ids = list(ref_doc_ids or [])
    target_doc_id = parent_canonical_doc_id or parent_doc_id
    qa_lines: list[str] = []
    if is_edit and target_doc_id:
        effective_ref_ids.insert(0, target_doc_id)
        from flowgate.workspace.question import q as q_service
        from flowgate.flow.workflow.pipeline.prompt_copy import _append_qa_block

        try:
            effective_ref_ids.extend(q_service.qa_context_doc_ids(target_doc_id))
        except Exception:
            logger.warning("edit Q&A reference lookup failed for %s", target_doc_id, exc_info=True)
        _append_qa_block(qa_lines, target_doc_id, include_context=True)
    seen_ref_ids: set[str] = set()
    ref_card_labels = _legacy_card_labels(group_id, effective_ref_ids, locale)
    for doc_dot_dash_path in effective_ref_ids:
        if not doc_dot_dash_path or doc_dot_dash_path in seen_ref_ids:
            continue
        seen_ref_ids.add(doc_dot_dash_path)
        s3_lines.extend(_reference_doc_lines(doc_dot_dash_path, base, locale,
                                             ref_card_labels.get(doc_dot_dash_path)))
    s3_body = f"Note: All GET requests require an Authorization: Bearer {raw_token} header\n\n" + "\n".join(s3_lines)

    # ── Edit-only automated review feedback for the current document revision ──
    # Renamed from "Review feedback": header and lead line now say
    # AUTOMATED so a worker cannot mistake this for the human rejection section
    # above — the two feedback sources render as separate, adjacent sections and are
    # never merged into one body.
    review_section = ""
    if is_edit and current_review:
        findings = current_review.get("findings")
        if not isinstance(findings, list):
            findings = []
        review_lines = [
            "Automated AI review of this revision (not a human rejection):",
            f"Target revision: {current_review.get('revision_no', parent_revision_no)}",
            f"Verdict: {current_review.get('verdict', '')}",
        ]
        comment = current_review.get("comment")
        if comment:
            review_lines.extend(["", f"Overall comment: {comment}"])
        if findings:
            review_lines.extend(["", "Findings to address:"])
            for finding in findings:
                if not isinstance(finding, dict):
                    continue
                locus = str(finding.get("locus") or "Unspecified location")
                note = str(finding.get("note") or "")
                review_lines.append(f"- {locus}: {note}")
        if target_doc_id:
            review_lines.extend([
                "",
                f"Full review history: GET {base}/document/{target_doc_id}/reviews",
            ])
        review_section = _section("Automated review feedback", "\n".join(review_lines))

    # ── Section 4: recent documents in the group — REMOVED (D-0003 §3-2, dropped) ──
    # The list is now the `group_documents` help item, always visible in the index — a
    # worker never needs a pointer line for it (D-0003 §3-2: "folded into one line of the help
    # index"). group_recent_docs stays accepted for caller compatibility but is no
    # longer rendered.

    # ── Section 5: artifact registration ──────────────────────────────────────
    group_name_value = group_id or f"{project}.{module}.{group}"
    prev_doc_id_value = parent_canonical_doc_id or parent_doc_id
    if is_edit:
        post_body: dict = {
            "action": "edit",
            "project": project,
            "module": module,
            "group_name": group_name_value,
            "doc_id": prev_doc_id_value,
            "edit_reason": edit_reason,
            "content": "<Complete revised document content>",
            **({"expected_revision": parent_revision_no} if parent_content_state is not None else {}),
            # optional body fingerprint (proposal 4) + bypass door.
            "body_sha256": "<optional: sha256 hex of content, UTF-8 bytes>",
            "body_chars": "<optional: character count of content>",
            "force_encoding_reason": "<optional: only if a genuinely-flagged content must go through anyway>",
        }
        # Rejection rework: the resubmission must carry the worker's
        # response to the rejection as a field SEPARATE from `content`. The JSON
        # placeholder below is no longer the only prompt for it —
        # `_REJECTION_RESPONSE_REQUIRED_NOTICE`, inlined right above the POST example
        # via `rejection_required_notice`, states in worker-facing prose that the field
        # is required, distinct from `content`, and rejected with 422 when blank.
        # The server (inbox_routes pre-validation → pipeline_service
        # .resolve_rejection_target, folded into the Step 6/7 revision CAS — 0468
        # ) then records the answer against the same rejection_history
        # item this mention names below; an unresolvable target is rejected with 409
        # before anything is saved.
        rejection_required_notice = ""
        if edit_reason == "rejected":
            post_body["rejection_response"] = _REJECTION_RESPONSE_PLACEHOLDER[
                template_provision.normalize_locale(locale)
            ]
            # name the rejection this response
            # answers with the SAME priority the server's resolve_rejection_target uses —
            # an explicit `rejection_id` first, the legacy `review_id` when that is
            # absent, and the latest `rejection_history` item when neither identifier is
            # given. `rejection_target` is the single source for both what the "## Human
            # rejection (latest)" section above prints and what is sent here, so display
            # and answer can never name different rejections. `review_row_id` was
            # resolved above, from the SAME query that produced the `current_review` this
            # mention prints in "## Automated review feedback" — it is used only as a
            # compatibility fallback for low-level callers that supply no
            # `rejection_target` at all. Unidentifiable → the field is omitted rather than
            # invented, and the server keeps its legacy latest-item fallback instead of
            # matching against a made-up identifier.
            if rejection_target is not None:
                rejection_id = rejection_target.get("rejection_id")
                if isinstance(rejection_id, str) and rejection_id.strip():
                    post_body["rejection_id"] = rejection_id.strip()
                if "review_id" in rejection_target:
                    post_body["review_id"] = rejection_target.get("review_id")
            elif review_row_id is not None:
                # Compatibility for low-level callers that have not supplied parent history.
                post_body["review_id"] = review_row_id
            rejection_required_notice = (
                "\n" + _REJECTION_RESPONSE_REQUIRED_NOTICE[
                    template_provision.normalize_locale(locale)
                ] + "\n"
            )
        loc = template_provision.normalize_locale(locale)
        registration_context = {key: value for key, value in post_body.items()
                                if key not in {"content", "body_sha256", "body_chars", "force_encoding_reason"}}
        s5_body = (
            f"Artifact registration: POST {base}/inbox\n"
            f"Authorization: Bearer {raw_token}\n"
            + _SUBMIT_POINTER_TEXT[loc].format(url=f"{base}/help/items/submit/format") + "\n"
            + "Submission context (send complete document content):\n"
            + json.dumps(registration_context, ensure_ascii=False, indent=2)
            + rejection_required_notice
            + "\nInspect change_summary after a successful save; report refusals honestly."
        )
        if str(parent_type or "").upper() in tool_registry.MUTATING_STEP_TYPES:
            s5_body += "\n" + _CHANGED_FILES_REQUIRED_TEXT[loc].format(url=f"{base}/help/items/submit/changed_files")
    else:
        # set 3 (D-0003): the request format, the field-by-field
        # example and the dry-run guide now live behind the `submit` help item, which
        # already builds this exact body (including the TR content/commit_message
        # placeholders) for every action_scope. The mention keeps only what D-0003 §3-1
        # says cannot move: the address, the credential, and — §3-5's named exception —
        # the FACT (not the format) that a TR submission must carry a changed-files
        # section.
        doc_type_value = head_type if head_type else "<Sequence undecided>"
        loc = template_provision.normalize_locale(locale)
        s5_body = (
            f"Artifact registration: POST {base}/inbox\n"
            f"Authorization: Bearer {raw_token}\n"
            f"\n"
            f"{_SUBMIT_POINTER_TEXT[loc].format(url=f'{base}/help/items/submit/format')}"
        )
        if str(doc_type_value).upper() in tool_registry.MUTATING_STEP_TYPES:
            s5_body += "\n" + _CHANGED_FILES_REQUIRED_TEXT[loc].format(
                url=f"{base}/help/items/submit/changed_files"
            )
        # (merge): what the response CONTAINS is not a request format, so
        # D-0003 §3-1 keeps it inline — a worker cannot inspect a field it was never
        # told it receives.
        s5_body += (
            "\nA successful new/edit response includes `change_summary`. Inspect it "
            "before continuing to confirm the saved lines and sections match your intent."
        )

    # ── Section 6: scratch directory ──────────────────────────────────────────
    # Workers and FlowGate run against the same group-worktree filesystem. Expose
    # the token-owned directory so file submissions satisfy the server boundary.
    s6_body = (
        "Keep every non-source artifact in this token's scratch directory (FLOWGATE_SCRATCH), "
        "never in the source tree, server cwd, or OS temp."
    )
    if not review_continuous:
        s6_body += f" Submission file details: GET {base}/help/items/submit/format"

    # ── Section 7: doc_type guide — REMOVED (set 3, D-0003 "dropped") ──
    # It was already a bare one-line help URL; the always-visible `doc_type` entry of
    # the help index (taught by the central Help block below) absorbs it.

    # ── Clarification guide (embedded query POST + no-choices guard; hoisted to top in assembly) ──
    # Anchor the embedded POST at the document the worker's token is bound to (the
    # inbox/edit spine = prev_doc_id_value); the q route re-aims it to the current
    # work-context document. See _clarification_guide_body.
    #
    # Continuous (unmanned) mode: the Q-registration guard is
    # replaced — not removed — by the delegation/unmanned/no-stop/autonomous block.
    # Edits never run continuously (a rejection rework is a human-gated step), so the
    # branch is guarded by `not is_edit`.
    continuous_mode = continuous and not is_edit
    # Review phase (review_continuous, computed above): the Clarification section becomes the
    # Q-registration guide and the action:new "Artifact registration" section is
    # suppressed below — the worker registers Qs, it does not create the next document.
    if review_continuous:
        s8_header = "Review phase (pre-flight Q registration)"
        s8_body = _continuous_review_guide_body(base, prev_doc_id_value, raw_token, locale)
    elif continuous_mode:
        s8_header = "Continuous work"
        # an unmanned card may still raise a question; it checks the policy and past Q&A first.
        s8_body = (_continuous_guide_body(locale, review_mode=False) + "\n\n"
                   + _question_precheck(base, prev_doc_id_value, locale))
    else:
        s8_header = "Clarification guide"
        s8_body = _clarification_guide_body(base, prev_doc_id_value, raw_token, locale, is_edit=is_edit)

    policy_section, policy_sections = _user_policy(raw_token, card_token_rec, group_id, scope_type, locale)
    # The Q guides point at the inline [사용자 질의 방침] only when that block is really in the section; a section that
    # carries only the report or test policy leaves the pointer at the help item (which still has the QA policy).
    if "qa" in policy_sections:
        s8_body = _point_at_inline_policy(s8_body, locale)

    # ── Document template (set 2): one help pointer, never the body ──
    # The full D/P/L/DB template now lives behind the worker-authenticated help item.
    # New hand-offs point at head_type; edits point at the design document being revised.
    template_section = ""
    tmpl_type = parent_type if is_edit else head_type
    if tmpl_type:
        try:
            if template_provision.has_body_template(tmpl_type):
                template_section = _section(
                    "Document template",
                    template_provision.render_help_pointer(tmpl_type, locale, base),
                )
        except Exception:  # a help pointer must never abort mention generation
            logger.warning(
                "design-template help pointer failed for type=%s",
                tmpl_type, exc_info=True,
            )
            template_section = ""

    source_crud_section = ""
    snapshot_policy_section = ""
    if _include_remote_source_crud(project):
        source_crud_section = _remote_source_crud_section(
            base, raw_token, scope_type,
            action_scope="review" if review_continuous else action_scope, locale=locale
        )
        if not review_continuous and source_crud_section and str(scope_type or "").upper() == "TR":
            from flowgate.delivery.report.self_check import quota as quota
            snapshot_policy_section = self_check_notice or quota.notice(
                {"run_timeout_sec": quota.default_limits().run_timeout_sec}, quota.default_limits().max_runs, locale)

    # ── Assembly ──────────────────────────────────────────────────────────────
    sections = [
        _section("Document information", s1_body),
        # the clarification guide is hoisted directly under the
        # document-identity header (was last → ignored). The no-choices guard lives
        # inside s8_body so workers stop offering options the remote run can't answer.
        # In continuous mode the header/body swap to the unmanned work block (s8_header).
        _section(s8_header, s8_body),
        # flowgate.v02test.0057 F57-4: the user's section policies (qa, report, test for this document type) in
        # their own words, right under the guide that tells the worker how to ask -- no help link to follow.
        policy_section,
        # set 3 (L-0005): the central help-index block sits once per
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
    # [mention body]: right after '## Instruction to include next document header'
    # and right before '## Document template'. With a non-WP head, or no scope received, nothing
    # is appended, so existing mentions are unchanged.
    if (
        work_plan_scope is not None
        and not is_edit
        and str(head_type or "").upper() == _WORK_PLAN_SCOPE_HEAD_TYPE
    ):
        try:
            sections.append(_work_plan_scope_section(work_plan_scope, project, locale, parent_doc_id))
        except Exception:  # a scope section must never abort mention generation
            logger.warning("work-plan scope section failed", exc_info=True)
    if scope_section and not review_continuous:
        sections.append(scope_section)
    if nt_authoring_section and not review_continuous:
        sections.append(nt_authoring_section)
    if ts_authoring_section and not review_continuous:
        sections.append(ts_authoring_section)
        # set 3: the verified-commands list used to be
        # inlined here (D-0003 §3-2, "verified test commands: dropped") — it is now the `test_commands`
        # help item, auto-visible in the index whenever a TS is being authored, so no pointer
        # line is needed here either (same "absorbed into the index" rule as recent_documents).
        # 's engine-recipe block ("prepare the execution environment" — same D-0003 row)
        # rides along: help_catalog._content_test_commands now carries it as
        # `engine_recipes`, so the registry is still taught on the first help call
        # (L §2-7) without this mention inlining it.
    if template_section and not review_continuous:
        sections.append(template_section)
    sections.append(_section("Reference documents", s3_body))
    if qa_lines:
        sections.append("\n".join(qa_lines).strip())
    # MERGE NOTE (branch base 241f00d predates the earlier change on main): main inserts an
    # inline "Efficient document lookup" section right here. Group 0372 absorbed that
    # guidance into the `document_access` help item (D-0003 §3-2, "reference documents: drop the
    # lookup-method explanation" + the earlier implementation), so the inline section must NOT come back when this branch
    # merges — resolve any conflict here by keeping NO inline lookup section.
    if human_rejection_section:
        sections.append(human_rejection_section)
    if review_section:
        sections.append(review_section)
    # Review phase suppresses the action:new artifact POST section: the worker must
    # register Qs, not create the next document. The Q POST is embedded in s8_body instead.
    if not review_continuous:
        sections.append(_section("Artifact registration", s5_body))
    sections.append(_section("Scratch directory", s6_body))
    # doc_type guide section — REMOVED (see the Section 7 comment above).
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
        "first_write" if is_edit and first_write and not spec_rewrite else
        "rework" if is_edit and edit_reason == "rejected" else
        "edit" if is_edit else "preflight" if review_continuous else "new"
    )
    from flowgate.flow.graph.ports import first_names_hooks
    title_request = first_names_hooks.title_request(
        group_id, locale, "preflight" if review_continuous else action_scope)
    if title_request:
        heading = {"ko": "작업 이름", "ja": "作業名", "en": "Task names"}.get(locale, "작업 이름")
        sections.append(_section(heading, title_request))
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
            rejection_target, current_review, qa_lines,
        )
    legacy = compose(sections, kind=task_kind, locale=locale)
    if mention is None:
        return legacy
    from flowgate.ai.prompt.blocks.mention import render_mention
    return render_mention(legacy, locale=card_locale or locale, **mention).text


def _reference_card_labels(flow_id, references, languages):
    """``locale -> {doc_id: "F112-26(card title) 레포트"}``: the card holding each document (card name, then the
    line's slot name in that locale). A document no numbered card holds is left out; a failed lookup leaves every
    document out. Cards are looked up per Flow (``document_cards.group_document_cards``): the bound Flow first,
    then a document's own group for one the bound Flow does not hold -- never one lookup per document."""
    from flowgate.flow.card.documents import slots as card_slots
    from flowgate.flow.card.identity import document_cards

    references = [ref for ref in references or () if ref]
    cards = {}
    if references:
        try:
            if flow_id:
                cards.update(document_cards.group_document_cards(flow_id, references))
            groups = {}
            for ref in references:
                group_id = ref.rsplit(".", 1)[0]
                if ref not in cards and group_id != flow_id:
                    groups.setdefault(group_id, []).append(ref)
            for group_id, doc_ids in groups.items():
                cards.update(document_cards.group_document_cards(group_id, doc_ids))
        except Exception:
            cards = {}
    out = {}
    for language in languages:
        labels = {}
        for ref in references:
            card = cards.get(ref) or {}
            name = card.get("card_name")
            if not name:
                continue
            try:
                slot = card_slots.slot_title(card.get("slot"), language, ref.rsplit("-", 1)[-1])
            except (KeyError, TypeError):
                slot = ""
            labels[ref] = " ".join(filter(None, (name, slot)))
        out[language] = labels
    return out


def _legacy_card_labels(flow_id, references, locale):
    """``{doc_id: "F11-2(작업 A) 지시서"}`` for the legacy (``build_mention`` / ``build_review_mention``) worker
    prompt in its display locale; never raises. Card runs still use this prompt while the card.read/card.edit
    templates are off (``mention_rollout``), so its reference lines and document information name cards too."""
    language = template_provision.normalize_locale(locale)
    try:
        return _reference_card_labels(flow_id or None, references, (language,)).get(language) or {}
    except Exception:
        logger.warning("legacy card label lookup failed", exc_info=True)
        return {}


def _card_reference_lines(flow_id, references, languages):
    """``locale -> "F112-26(card title) 레포트 · flowgate.v02test.0112.0057-TR, ..."``: each reference document
    named by the card holding it (``_reference_card_labels``) before its doc_id, which stays for API calls. A
    document no numbered card holds keeps its bare doc_id, as before; a failed lookup keeps every doc_id bare."""
    labels = _reference_card_labels(flow_id, references, languages)
    return {
        language: ", ".join(
            f"{labels[language][ref]} · {ref}" if ref in labels[language] else ref for ref in references
        )
        for language in languages
    }


def _card_mention_input(token_rec, raw_token, base, locale, task_kind, scope_type,
                        doc_id, display_type, doc_title, action, references, revision,
                        edit_reason, rejection_ref, next_header, design_template,
                        authoring_guide, card_node, rejection_target, current_review, qa_lines):
    from flowgate.interaction.help import loader
    from flowgate.interaction.help.visibility import decide_visibility, resolve_context
    from flowgate.ai.prompt.blocks.matrix import MentionFacts
    from flowgate.ai.prompt import display_names
    from flowgate.ai.source import encoding_probe
    from flowgate.account.identity.tokens import service as token_service
    from flowgate.delivery.report.self_check import quota as tr_self_check_quota
    from flowgate.workspace.project.repository import groups as db_groups
    from flowgate.flow.card.identity import card_ids, card_numbers

    try:
        rollout = loader.read_json("mention_rollout")
        if not any(rollout.get(mode, {}).get("enabled") for mode in ("card.read", "card.edit")):
            return None
        if not token_rec.get("token_id"):
            token_rec = token_service._find_token_by_raw(raw_token) or {}
        if (token_rec.get("action_scope") != action or token_rec.get("doc_ref") != doc_id
                or not token_rec.get("token_id")):
            return None
        context = resolve_context(token_rec, locale, base)
        mode = {"read": "card.read", "read_write": "card.edit"}.get(context["tool_kind"])
        if not mode or not rollout.get(mode, {}).get("enabled"):
            return None
        flow_id = context["group_id"]
        flow = db_groups.get_by_id(flow_id) or {}
        flow_name = display_names.flow_name(flow_id, flow.get("title") or flow.get("name"))
        card_display = None
        if card_node:
            card_no = card_numbers.numbers(flow_id).get(card_node.get("node_key"))
            card_display = display_names.card_name(card_ids.card_ref(flow_id, card_no), card_node.get("title"))
        reason, review_body, qa_body = _card_review_materials(
            rejection_target, current_review, qa_lines, edit_reason,
        )
        reference_lines = _card_reference_lines(flow_id, references, tuple(_CARD_MATERIAL_HEADERS))
        localized = {}
        for language, headings in _CARD_MATERIAL_HEADERS.items():
            title_request = _first_card_names(flow_id, language, action)
            localized[language] = {
                "doc_type": f"{display_type} ({get_type_name(display_type, language)})",
                "reference_doc_ids": reference_lines[language],
                "self_check": tr_self_check_quota.token_notice(token_rec, language)
                if mode == "card.edit" and scope_type == "TR" else None,
                "materials": "\n\n".join(filter(None, (
                    _section(headings[0], reason) if isinstance(reason, str) and reason.strip() else "",
                    _section(headings[1], review_body) if review_body else "",
                    qa_body, title_request,
                    _user_policy_section(raw_token, token_rec, flow_id, scope_type, language),
                ))),
            }
        return {
            "facts": MentionFacts(
                mode=mode, kind=task_kind, doc_type=scope_type,
                attachment_request=decide_visibility("attachments/upload_request", context).visible,
                design_template=design_template, authoring_guide=authoring_guide,
            ),
            "values": {
                "token": raw_token, "base_url": base, "flow_id": flow_id, "flow_name": flow_name,
                "doc_id": doc_id, "doc_title": doc_title, "card_ref": card_display,
                "revision_no": revision, "submit_action": action, "expected_revision": revision,
                "edit_reason": edit_reason, "rejection_ref": rejection_ref,
                "next_header": json.dumps(next_header, ensure_ascii=False) if next_header else None,
                "reference_doc_ids": ", ".join(references),
                "probe": encoding_probe.probe_for(token_rec["token_id"]),
            },
            "context": context,
            "localized_values": localized,
        }
    except Exception:
        # An optional compact path cannot interrupt the existing card start.
        return None


# ``token_mention`` and ``review_mention`` call functions of this module and import it, so importing them here
# would be an import cycle. Their names are exported on first access instead.
def __getattr__(name: str):
    if name == "build_mention_from_token_rec":
        from flowgate.ai.prompt.mention import token_mention
        return token_mention.build_mention_from_token_rec
    if name in ("_scope_context_section", "build_review_mention"):
        from flowgate.ai.prompt.mention import review_mention
        return getattr(review_mention, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ``from flowgate.ai.prompt.mention.service import *`` exports the public names the module had before the split,
# including the two names ``__getattr__`` resolves on first access.
__all__ = [
    "BODY_UNREADABLE_ANSWER_REFERENCE", "BODY_UNREADABLE_RULES", "Optional", "STEP_NOTE_MAX_CHARS",
    "add_card_materials", "annotations", "build_mention", "build_mention_from_token_rec", "build_review_mention",
    "build_sequence_edit_mention", "build_work_plan_fill_mention", "build_workflow_decision_mention", "compose",
    "conversation_query_service", "document_service", "get_type_name", "identifiable_review_row_id", "json",
    "logger", "logging", "resolve_current_review_and_row_id", "source_mode_service", "template_provision",
    "terminal_prompt", "test_command_service", "tool_registry", "tr_scope_service", "turn_store", "turn_wire",
]
