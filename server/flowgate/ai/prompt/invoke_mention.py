"""Server-side ports of the client-only mention builders.

The in-app AI invoke must feed the worker the SAME text a human would have
copied from the matching [copy mention] button (byte-identical principle,
ai_invoke_service.start_run). These builders existed only in the browser
(useFlowGateToken.ts / mentionMessages.ts / i18n templates), so an invoke
through the generic token mention would diverge from the copy flow. Each
function here mirrors its client counterpart exactly — if you change one
side, change the other.

build_conversation_mention is no longer one of those mirrors. Its client
twin was deleted and /token/issue serves this text to the copy path, so the chat
mention now has exactly one implementation.

Copy texts that carry no token (reject template, design handoff, VR prompt)
cannot be byte-identical on their own: the invoked worker still needs
credentials to act. For those, the invoke prompt is the copy text followed by
the standard tokened mention for the underlying action scope.
"""
from __future__ import annotations
from flowgate.ai.prompt import terminal_prompt

from typing import Optional

# The chat mention moved to the module below; every name stays importable from this module.
from flowgate.ai.prompt.conversation_mention import (
    _chat_lookup_sections, _command_section, _compact_chat_mention, _conversation_reread_lines, _fold_notice,
    _group_title, _locale, _start_paragraph, build_conversation_mention,
)

# Mirrors client SECTION_SEPARATOR / MESSAGES_SEPARATOR (mentionMessages.ts).
SECTION_SEPARATOR = "\n\n"
MESSAGES_SEPARATOR = "\n\n"

# t('main.next_action_modal.mm_section_header') — shared/i18n/{ko,en,ja}.ts:1582
_MM_SECTION_HEADER = {
    "ko": "사용자 메세지",
    "en": "User message",
    "ja": "ユーザーメッセージ",
}

# t('main.main_panel.reject_mention_template') — shared/i18n/{ko,en,ja}.ts:1535
_REJECT_TEMPLATE = {
    "ko": "## 반려\n{docName} 가 반려되었습니다.\n사유: {reason}",
    "en": "## Rejected\n{docName} has been rejected.\nReason: {reason}",
    "ja": "## 差し戻し\n{docName} が差し戻されました。\n理由: {reason}",
}

# t('main.design_handoff_dialog.mention_batch' / 'mention_single') — shared/i18n:928-929
_DESIGN_BATCH_TEMPLATE = {
    "ko": "워커님, 다음 단계는 설계 작업입니다. 다음 타입을 일괄 생성해 주세요: {types}\n대상: {docRef}",
    "en": "Worker, the next step is design-related. Please create the following types as a batch: {types}\nTarget: {docRef}",
    "ja": "ワーカーさん、次のステップは設計作業です。次のタイプを一括で作成してください: {types}\n対象: {docRef}",
}
_DESIGN_SINGLE_TEMPLATE = {
    "ko": "워커님, 다음 단계는 {label}({code})입니다. 다음 단계를 시작해 주세요.\n대상: {docRef}",
    "en": "Worker, the next step is {label}({code}). Please start the next step.\nTarget: {docRef}",
    "ja": "ワーカーさん、次のステップは{label}({code})です。次のステップを開始してください。\n対象: {docRef}",
}

# ── the previous-run handoff block ────────────────────────────
# Added to a rework prompt ONLY when the run right before it on the same document was
# stopped by the clock. Everything here is a label around data the server already
# stored; the diagnosis sentence itself comes from the `ai_invoke_runs` row and, like
# its neighbour `stop_reason`, is written in English (a row has no locale).
_PREV_RUN_HEADING = {
    "ko": "직전 AI 실행",
    "en": "Previous AI run",
    "ja": "直前のAI実行",
}
_PREV_RUN_TIMED_OUT = {
    "ko": "직전 실행({runId})이 제한시간에 걸려 중단되었습니다. 아래는 그 실행이 남긴 상태입니다.",
    "en": "The previous run on this document ({runId}) was stopped by its time limit. What it left behind is below.",
    "ja": "直前の実行（{runId}）は制限時間により中断されました。以下はその実行が残した状態です。",
}
_PREV_RUN_DIAGNOSIS = {
    "ko": "중단 진단",
    "en": "Stop diagnosis",
    "ja": "中断診断",
}
_PREV_RUN_SOURCE = {
    "ko": "소스 상태",
    "en": "Source state",
    "ja": "ソース状態",
}
_PREV_RUN_SOURCE_DIRTY = {
    "ko": "그 실행이 시작된 뒤 생긴 변경 {count}건이 작업 폴더에 남아 있습니다.",
    "en": "{count} change(s) made after that run started were left in the working tree.",
    "ja": "その実行の開始後に生じた変更が{count}件、作業フォルダに残っています。",
}
_PREV_RUN_SOURCE_DIRTY_NO_LIST = {
    "ko": "작업 폴더에 남은 변경이 있지만 파일 목록은 기록되지 않았습니다. 직접 확인하십시오.",
    "en": "Changes were left in the working tree, but no file list was recorded. Check it yourself.",
    "ja": "作業フォルダに残った変更がありますが、ファイル一覧は記録されていません。ご自身で確認してください。",
}
_PREV_RUN_SOURCE_CLEAN = {
    "ko": "그 실행이 남긴 변경은 없습니다.",
    "en": "That run left no change behind.",
    "ja": "その実行が残した変更はありません。",
}
_PREV_RUN_SOURCE_UNKNOWN = {
    "ko": "작업 폴더 상태를 확인하지 못했습니다. 남은 변경이 있는지는 알 수 없습니다.",
    "en": "The working-tree state could not be read, so whether anything was left behind is unknown.",
    "ja": "作業フォルダの状態を確認できなかったため、変更が残っているかは不明です。",
}
_PREV_RUN_GUIDE = {
    "ko": "이 파일들은 이전 세션의 미완 변경일 수 있습니다. 이어서 고치기 전에 각 파일의 현재 내용을 먼저 읽어 검증하십시오.",
    "en": "These files may be an unfinished edit from that earlier session. Read and verify each file's current content before continuing to change it.",
    "ja": "これらのファイルは前のセッションの未完了の変更である可能性があります。続けて修正する前に、各ファイルの現在の内容を読んで検証してください。",
}
# The server stores at most this many paths (ai_invoke_service.SOURCE_DIRTY_FILES_LIMIT).
# Restated rather than imported: this module is the mention side and must not start
# depending on the run service, but it must not print more than what was stored either.
_PREV_RUN_FILES_LIMIT = 20


# The turn contract and the probe paragraph are prompt blocks.
from flowgate.ai.prompt.blocks.blocks.conversation import (  # noqa: E402
    conversation_turn_submission_lines,
    encoding_probe_paragraph as _encoding_probe_paragraph,
)


def _single_line(value: Optional[str]) -> str:
    """Collapse stored text to one safe line for a bullet.

    Both the diagnosis sentence and the spilled paths are DATA. `git status` will report a
    path containing a newline or a backtick without complaint, and either one, printed
    verbatim, ends the line (or the code span) early and lets the remainder read as prompt
    text of its own.
    """
    text = str(value or "").replace("\r", " ").replace("\n", " ").replace("`", "'")
    return " ".join(text.split()).strip()


def build_previous_run_section(handoff: Optional[dict], locale: Optional[str]) -> str:
    """The previous-run handoff block for a rework prompt.

    `handoff` is exactly what `ai_invoke_service.previous_timeout_handoff()` returned, so
    it has ALREADY been narrowed to "the newest finished run on this document ended on the
    clock". Anything falsy returns "" and the caller then adds nothing at all — that empty
    string is what keeps every other rework prompt byte-identical.

    Two things are deliberately absent. The stored stdout/stderr tails are
    post-mortem material for a person reading the run card, not an instruction to a worker.
    And the previous run's scratch directory is gone as far as this worker is concerned —
    every run gets its own — so naming it would be handing over something unopenable.
    """
    if not handoff:
        return ""
    loc = _locale(locale)
    lines = [
        f"## {_PREV_RUN_HEADING[loc]}",
        "---",
        _PREV_RUN_TIMED_OUT[loc].replace("{runId}", _single_line(handoff.get("run_id")) or "?"),
    ]
    diagnosis = _single_line(handoff.get("timeout_diagnosis"))
    if diagnosis:
        # Absent on a legacy row, or on a timeout the watchdog never marked. The block still
        # reports the timeout itself — that fact does not depend on the sentence.
        lines.append(f"- {_PREV_RUN_DIAGNOSIS[loc]}: {diagnosis}")

    dirty = handoff.get("source_dirty")
    files = [p for p in (_single_line(p) for p in (handoff.get("source_dirty_files") or [])) if p]
    files = files[:_PREV_RUN_FILES_LIMIT]
    if dirty is None:
        lines.append(f"- {_PREV_RUN_SOURCE[loc]}: {_PREV_RUN_SOURCE_UNKNOWN[loc]}")
    elif not dirty:
        lines.append(f"- {_PREV_RUN_SOURCE[loc]}: {_PREV_RUN_SOURCE_CLEAN[loc]}")
    elif files:
        lines.append(
            f"- {_PREV_RUN_SOURCE[loc]}: "
            + _PREV_RUN_SOURCE_DIRTY[loc].replace("{count}", str(len(files)))
        )
        lines += [f"  - `{path}`" for path in files]
        lines.append(_PREV_RUN_GUIDE[loc])
    else:
        # Dirty is still dirty with an empty list (the paths were capped away, or the row
        # predates the column). Say that rather than invent file names for it.
        lines.append(f"- {_PREV_RUN_SOURCE[loc]}: {_PREV_RUN_SOURCE_DIRTY_NO_LIST[loc]}")
    lines.append("")
    return "\n".join(lines)


def build_rejection_section(history: list[dict], last: Optional[str]) -> str:
    """Port of buildRejectionSection (useFlowGateToken.ts).

    history items: rejection_history entries. The final entry is the one `last` gives
    (blank when the mention gives it elsewhere), so only the PRIOR entries are listed.
    """
    from flowgate.ai.prompt.mention.review_rows import rejection_rules

    prior = history[:-1]
    if not last and not prior:
        return ""
    parts: list[str] = [
        "## Revision Request",
        "---",
        "Requesting document revisions for the reason(s) below. Apply the latest rejection first; prior history (if any) is listed for context.",
    ]
    if last:
        parts += ["", "### Last rejection reason (apply first on rework)", last]
    if prior:
        parts.append("")
        unit = "item" if len(prior) == 1 else "items"
        parts.append(f"### Prior rejection history ({len(prior)} {unit}, chronological)")
        for i, item in enumerate(prior):
            parts.append(f"{i + 1}. [{item.get('rejected_at', '')}] {rejection_rules().rejection_reason(item)}")
    parts.append("")
    return "\n".join(parts)


def _rejection_history(doc: dict) -> list:
    from flowgate.ai.prompt.mention.review_rows import rejection_rules

    return rejection_rules().parse_rejection_history(doc.get("rejection_history"))


def compose_rework_mention(base: str, doc: dict, reject_reason: Optional[str], *, handoff: str = "") -> str:
    """The one rework composition: rejection section, then the previous-run handoff, then ``base``.

    ``build_rework_mention`` here and the route's
    ``ai_invoke_routes.build_rework_mention`` each carried their own copy of this assembly. Both now
    call this. Empty leading chunks are dropped, and when both are empty ``base`` comes back as is.
    Both chunks already end in a blank line, so joining on "\n" leaves exactly one blank line
    between every pair.

    A rejection made from a review gives that review's text once: none here when ``base`` already prints
    that review, by the row id ``build_mention`` recorded for it. A person's reason and an unsaved
    ``reject_reason`` are given as they are.
    """
    from flowgate.ai.prompt import terminal_prompt
    from flowgate.ai.prompt.mention import review_rows
    from flowgate.ai.prompt.mention import service as mention_service
    _, task = terminal_prompt.split(base)
    compact = bool(task and "mention" in task)
    history = _rejection_history(doc)
    last = history[-1] if history else {}
    saved = doc.get("rejection_reason") or ""
    printed = (task or {}).get("printed_review_id")
    from_review = review_rows.identifiable_review_row_id(last.get("review_id")) is not None
    stored = review_rows.rejection_rules().rejection_reason(last) if from_review else saved
    unsaved = reject_reason if reject_reason and reject_reason.strip() not in (saved.strip(), stored.strip()) else ""
    reason = unsaved or ("" if review_rows.review_printed(last, printed) else stored)
    prior = [item for item in history[:-1] if not review_rows.review_printed(item, printed)]
    if compact:
        loc = task["locale"]
        heading = {"ko": "반려 사유", "en": "Rejection reason", "ja": "差し戻し理由"}[loc]
        history_heading = {"ko": "이전 반려 이력", "en": "Prior rejection history", "ja": "以前の差し戻し履歴"}[loc]
        values = task["mention"]["values"]
        old_section = f"## {heading}\n---\n{stored}"
        materials = values.get("materials") or ""
        # An unsaved reason replaces a person's stored one, but never a review's findings.
        if stored and not (unsaved and from_review) and materials.startswith(old_section):
            materials = materials[len(old_section):].lstrip("\n")
        values["materials"] = materials
        chunks = [f"## {heading}\n---\n{reason}"] if reason else []
        if prior:
            chunks.append(f"## {history_heading}\n---\n" + "\n".join(
                f"- [{item.get('rejected_at', '')}] {review_rows.rejection_rules().rejection_reason(item)}"
                for item in prior))
        if handoff:
            chunks.append(handoff)
        return mention_service.add_card_materials(task, "\n\n".join(chunks))
    if from_review and not unsaved and reason and f"## Human rejection (latest)\n---\n{reason}\n\n" in base:
        reason = ""
    section = build_rejection_section([*prior, *history[-1:]], reason)
    leading = [chunk for chunk in (section, handoff) if chunk]
    return "\n".join(leading) + "\n" + base if leading else base


def build_rework_mention(
    *,
    doc_id: str,
    group_id: str,
    project_id: str,
    scratch_dir: str,
    raw_token: str,
    api_base_url: str,
    locale: str = "ko",
    reject_reason: Optional[str] = None,
    continuous: bool = False,
    continuous_review_mode: bool = False,
) -> Optional[str]:
    """The AI rework prompt: rejection history section + the standard edit mention.

    The human rework button and the engine's automatic rework hop share one assembly
    to prevent prompt drift.

    The edit mention it wraps is the ordinary one, which matters: it reads
    doc_review_status == "rejected" and therefore offers edit_reason="rejected", and THAT is
    what makes the submission fire the rejected -> revised transition. Without that
    transition revision_no still climbs but the approval transition stays blocked. The same
    mention also carries the current revision's review as a "Review feedback" section — and
    right after an automatic rejection the revision has not moved, so it is always there.

    ``reject_reason`` is the live, possibly-unsaved reason from the human reject dialog; the
    engine passes none and the stored rejection is used instead: a person's reason, or the review
    the automatic rejection was made from.
    """
    from flowgate.account.identity.tokens import routes as _token_routes
    from flowgate.workspace.document.repository import documents as db_documents

    doc = db_documents.get_by_id(doc_id) or {}
    base = _token_routes._build_mention_for_token(
        doc_ref=doc_id,
        group_id=group_id,
        project_id=project_id,
        scratch_dir=scratch_dir,
        raw_token=raw_token,
        action_scope="edit",
        locale=locale,
        continuous=continuous,
        continuous_review_mode=continuous_review_mode,
        api_base_url=api_base_url,
    )
    if not base:
        return None
    mention = compose_rework_mention(base, doc, reject_reason)
    # re-applies the same item's WorkPlan pre-instruction — the
    # reviewer never sees this (its own prompt is a different assembly, review_mention.py),
    # only the worker being asked to fix the document does. May raise
    # PreInstructionAttachmentError (fail-closed); the caller decides cleanup.
    pre = _resolve_rework_pre_instruction(doc_id)
    if pre:
        mention = prepend_pre_instruction_section(
            mention, text=pre.get("text"), attachment=pre.get("attachment"), locale=locale,
        )
    return mention


def _resolve_rework_pre_instruction(doc_id: str) -> Optional[dict]:
    """The pre-instruction stored on the sequence slot ``doc_id`` itself occupies.

    A rework hop's ``doc_id`` is always a result document already sitting in a slot
    (``result_doc_id``), never the sequence root — so the reverse lookup used by note
    resolution's fold is unnecessary here: the slot IS the row to read.
    """
    from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
    from flowgate.flow.workplan.plan import attachment as work_plan_attachment_service

    item = db_wfseq.get_item_by_result_doc_id(doc_id)
    return work_plan_attachment_service.resolve_pre_instruction(item)


def issue_rework_request(
    *,
    doc_id: str,
    issued_to: str,
    api_base_url: str,
    locale: str = "ko",
    ai_run_id: Optional[str] = None,
    reject_reason: Optional[str] = None,
) -> dict:
    """Mint an edit token bound to doc_id and build its rework mention.

    The issue_builder contract start_run expects, so the engine's rework hop launches through
    exactly the same path every other scope does. ``ai_run_id`` is not optional in practice:
    a token that cannot name its own run is refused by the group lease that run is holding
    , which would make the rework hop fail against itself.

    Raises
    ------
    LookupError  "doc_not_found:{doc_id}"
    ValueError   "group_not_found:{doc_id}"
    """
    from flowgate.workspace.document.repository import documents as db_documents
    from flowgate.account.identity.tokens import service as token_service

    doc = db_documents.get_by_id(doc_id)
    if doc is None:
        raise LookupError(f"doc_not_found:{doc_id}")
    group_id: Optional[str] = doc.get("group_id")
    if not group_id:
        raise ValueError(f"group_not_found:{doc_id}")
    project_id: str = doc.get("project_id") or ""

    issued = token_service.issue(
        project=project_id,
        group_id=group_id,
        action_scope="edit",
        doc_ref=doc_id,
        issued_to=issued_to,
        ai_run_id=ai_run_id,
    )
    try:
        mention = build_rework_mention(
            doc_id=doc_id,
            group_id=group_id,
            project_id=project_id,
            scratch_dir=issued["scratch_dir"],
            raw_token=issued["raw_token"],
            api_base_url=api_base_url,
            locale=locale,
            reject_reason=reject_reason,
        )
        if str(doc.get("type_code") or "").upper() == "TS" and mention:
            # a test card's scenario: its failed cases run again before the edit (``test_cycle``); a scenario kept by
            # the scenario API is reworked there, with no edit
            from flowgate.ai.prompt.mention import review_rows  # noqa: PLC0415
            from flowgate.delivery.verify.runs import direct_mention  # noqa: PLC0415
            mention = (direct_mention.scenario_rework_mention(
                doc, api_base_url, issued["raw_token"], reject_reason or review_rows.scenario_return_reason(doc), locale)
                       or direct_mention.rework_section(api_base_url, doc) + SECTION_SEPARATOR + mention)
    except Exception:
        # fail-closed means the token this call already minted must not be
        # left behind unrevoked — the caller (admission.start_run) only learns of this
        # failure through the exception, never through a token id it could clean up itself.
        try:
            token_service.revoke(issued["token_id"], reason="ai_invoke_pre_instruction_attachment_invalid")
        except Exception:  # noqa: BLE001 — revocation must not mask the original failure
            pass
        raise
    return {
        "raw_token": issued["raw_token"],
        "token_id": issued["token_id"],
        "scratch_dir": issued["scratch_dir"],
        "mention": mention or "",
    }


def prepend_messages_section(mention_text: str, messages: list[str], locale: Optional[str]) -> str:
    """Port of prependMessagesSection (mentionMessages.ts) with the localized header."""
    body = MESSAGES_SEPARATOR.join(m.strip() for m in messages if m and m.strip())
    if not body:
        return mention_text
    header = _MM_SECTION_HEADER[_locale(locale)]
    section = f"## {header}\n---\n{body}"
    if not mention_text:
        return section
    return section + SECTION_SEPARATOR + mention_text


_BRIEF_SECTION_HEADER = {"ko": "지시서", "en": "Brief", "ja": "指示書"}


def prepend_brief_section(mention_text: str, brief: str, locale: Optional[str]) -> str:
    """A test card's brief (its free markdown) as a section of its own, before the mention."""
    body = (brief or "").strip()
    if not body:
        return mention_text
    section = f"## {_BRIEF_SECTION_HEADER[_locale(locale)]}\n---\n{body}"
    return section + SECTION_SEPARATOR + mention_text if mention_text else section


# the WorkPlan pre-instruction section header — deliberately its own
# constant, not _MM_SECTION_HEADER, so this section can never merge with the step note
# (a different provenance per the design) into one indistinguishable block.
_PRE_INSTRUCTION_SECTION_HEADER = {
    "ko": "WorkPlan 사전지시",
    "en": "WorkPlan pre-instruction",
    "ja": "WorkPlan 事前指示",
}

_PRE_INSTRUCTION_ATTACHMENT_LINES = {
    "ko": (
        "이 단계에는 WorkPlan 사전지시 첨부 파일이 1개 있습니다.\n"
        "- 원래 파일명: {original}\n"
        "- 읽어야 할 대상: 문서 {doc_id}의 첨부 \"{filename}\""
        " (도움말 attachments/read의 읽기 경로로 읽으세요)"
    ),
    "en": (
        "This step has one WorkPlan pre-instruction attachment.\n"
        "- Original filename: {original}\n"
        "- Read target: attachment \"{filename}\" on document {doc_id}"
        " (use the read path from the attachments/read help leaf)"
    ),
    "ja": (
        "このステップには WorkPlan 事前指示の添付ファイルが1つあります。\n"
        "- 元のファイル名: {original}\n"
        "- 読み取り対象: 文書 {doc_id} の添付 \"{filename}\""
        " (attachments/read のヘルプ項目の読み取り経路を使用してください)"
    ),
}


def prepend_pre_instruction_section(
    mention_text: str,
    *,
    text: Optional[str],
    attachment: Optional[dict],
    locale: Optional[str],
) -> str:
    """Prepend the WorkPlan pre-instruction as its own section.

    ``attachment`` must already be a validated reference — callers resolve it through
    :func:`flowgate.flow.workplan.plan.attachment.resolve_pre_instruction`,
    which raises rather than returning an invalid one. This function only formats.
    """
    from flowgate.ai.prompt import terminal_prompt
    from flowgate.ai.prompt.mention import service as mention_service
    _, task = terminal_prompt.split(mention_text)
    compact = bool(task and "mention" in task)
    loc = task["locale"] if compact else _locale(locale)
    parts: list[str] = []
    if text and text.strip():
        parts.append(text.strip())
    if attachment:
        parts.append(_PRE_INSTRUCTION_ATTACHMENT_LINES[loc].format(
            original=attachment.get("original_filename"),
            doc_id=attachment.get("doc_id"),
            filename=attachment.get("filename"),
        ))
    body = "\n\n".join(parts)
    if not body:
        return mention_text
    section = f"## {_PRE_INSTRUCTION_SECTION_HEADER[loc]}\n---\n{body}"
    if compact:
        return mention_service.add_card_materials(task, section)
    if not mention_text:
        return section
    return section + SECTION_SEPARATOR + mention_text


def build_reject_context(doc_name: str, reason: str, locale: Optional[str]) -> str:
    """Port of t('main.main_panel.reject_mention_template', {docName, reason})."""
    return _REJECT_TEMPLATE[_locale(locale)].replace("{docName}", doc_name).replace("{reason}", reason)


def build_design_handoff_context(
    *,
    types: list[str],
    mode: str,
    doc_ref: str,
    locale: Optional[str],
    first_label: Optional[str] = None,
) -> str:
    """Port of DesignHandoffDialog.mentionText (mention_batch / mention_single)."""
    loc = _locale(locale)
    if mode == "batch":
        return (
            _DESIGN_BATCH_TEMPLATE[loc]
            .replace("{types}", " / ".join(types))
            .replace("{docRef}", doc_ref)
        )
    first = types[0] if types else ""
    return (
        _DESIGN_SINGLE_TEMPLATE[loc]
        .replace("{label}", first_label or first)
        .replace("{code}", first)
        .replace("{docRef}", doc_ref)
    )
