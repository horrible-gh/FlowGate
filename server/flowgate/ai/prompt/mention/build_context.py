"""Inputs of the worker mention: reference document lines, card labels, the user policy and the card mention input.

``service`` re-exports every name defined here.
"""
from __future__ import annotations

import json
import logging
from typing import Optional

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.workspace.document.repository.document_type_labels import get_type_name
from flowgate.workspace.conversation.turns import query as conversation_query_service
from flowgate.workspace.conversation.turns.turn import turn_wire
from flowgate.workspace.conversation.repository import conversation_turns as turn_store
from flowgate.workspace.document.core import service as document_service
from flowgate.ai.prompt.mention.section_helpers import _section
from flowgate.shared import ai_run_ports
from flowgate.ai.prompt.mention.card_materials import (
    _CARD_MATERIAL_HEADERS, _card_review_materials, _first_card_names,
)

logger = logging.getLogger("flowgate.ai.prompt.mention.service")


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

    ``card_label`` (``F11-2(Task A) Instruction``, ``_legacy_card_labels``) names the card holding the document in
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
        body = str(wire.get("body") or "")
        lines.append(ai_run_ports.chat_edge_ai_body(body) if wire.get("speaker") == "ai" else body)
    return lines


# Where the Q guides send the worker for the question policy. A mention whose
# 'User policy' section carries the QA policy (build_mention, when the owner wrote one) points at it; every other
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
    """``(section, included)``: 'User policy' with the section policies a card work AI receives
    or "", and the policy sections actually in it (e.g. ``("report",)``)."""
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
    """'User policy' with the section policies a card work AI receives, or ""."""
    return _user_policy(raw_token, token_rec, group_id, doc_type, locale)[0]


def _reference_card_labels(flow_id, references, languages):
    """``locale -> {doc_id: "F112-26(card title) Report"}``: the card holding each document (card name, then the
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
    """``{doc_id: "F11-2(Task A) Instruction"}`` for the legacy (``build_mention`` / ``build_review_mention``) worker
    prompt in its display locale; never raises. Card runs still use this prompt while the card.read/card.edit
    templates are off (``mention_rollout``), so its reference lines and document information name cards too."""
    language = template_provision.normalize_locale(locale)
    try:
        return _reference_card_labels(flow_id or None, references, (language,)).get(language) or {}
    except Exception:
        logger.warning("legacy card label lookup failed", exc_info=True)
        return {}


def _card_reference_lines(flow_id, references, languages):
    """``locale -> "F112-26(card title) Report · <doc_id>, ..."``: each reference document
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
                        authoring_guide, card_node, rejection_text, current_review, qa_lines):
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
        reason, review_body, qa_body = _card_review_materials(rejection_text, current_review, qa_lines)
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
