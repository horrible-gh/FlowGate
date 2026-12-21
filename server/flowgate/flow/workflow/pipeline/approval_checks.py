"""Checks a document must pass before its review transition approves it.

The workflow head and pending commit cancel guard, the non-blank body rule, the file-less final approval
structure and the test gate.
"""
from __future__ import annotations

import logging

from flowgate.workspace.document.repository import documents as db_docs
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.workspace.document.core.constants import (
    AUTO_COMPLETE_TYPES,
    FILELESS_APPROVABLE_TYPES,
)
from flowgate.workspace.document.core.lookup.content_search import _strip_frontmatter
from flowgate.infra.storage import paths as storage_paths
from flowgate.flow.workflow.pipeline.errors import TransitionError

# Records keep the logger name of the service module this code came from.
_log = logging.getLogger("flowgate.flow.workflow.pipeline.service")


_EMPTY_BODY_APPROVAL_MESSAGES = {
    "ko": "본문이 비어 있어 승인할 수 없습니다. 문서 내용을 채운 뒤 다시 승인하십시오.",
    "en": "The body is empty and cannot be approved. Fill in the document content, then approve again.",
    "ja": "本文が空のため承認できません。文書の内容を入力してから、もう一度承認してください。",
}
_FILELESS_APPROVAL_STRUCTURE_MESSAGES = {
    "ko": "최종 승인이 현재 워크플로 헤드가 아니어서 승인할 수 없습니다.",
    "en": "This final approval is not the current workflow head, so it cannot be approved.",
    "ja": "この最終承認は現在のワークフローヘッドではないため承認できません。",
}
_NOT_WORKFLOW_HEAD_APPROVAL_MESSAGES = {
    "ko": "이 문서는 현재 워크플로 단계(헤드)가 아니어서 승인할 수 없습니다. 앞선 단계 문서를 먼저 승인하십시오.",
    "en": "This document is not the current workflow step (head), so it cannot be approved. Approve the earlier step first.",
    "ja": "この文書は現在のワークフロー段階(ヘッド)ではないため承認できません。先の段階の文書を先に承認してください。",
}
_WORKFLOW_HEAD_UNAVAILABLE_MESSAGES = {
    "ko": "현재 워크플로 단계(헤드)를 확인할 수 없어 승인하지 않았습니다. 잠시 후 다시 시도하십시오.",
    "en": "The current workflow step (head) could not be read, so nothing was approved. Try again shortly.",
    "ja": "現在のワークフロー段階(ヘッド)を確認できないため承認しませんでした。しばらくしてから再試行してください。",
}
_WORKFLOW_REVERT_PENDING_MESSAGES = {
    "ko": "Time Machine 되돌리기의 승인 커밋 취소가 끝나지 않아 이 그룹의 워크플로를 진행할 수 없습니다. 반영안(TR2) 화면의 [커밋 취소 다시 시도]로 커밋 취소를 먼저 마치십시오.",
    "en": "A Time Machine rewind has not finished canceling an approved commit, so this group's workflow cannot advance. Finish the commit cancel with [Retry commit cancel] on the proposal (TR2) first.",
    "ja": "Time Machine の巻き戻しで承認コミットの取り消しが終わっていないため、このグループのワークフローは進められません。反映案(TR2)画面の[コミット取消を再試行]でコミット取り消しを先に完了してください。",
}
_APPROVED_REVIEW_STATUSES = {"approved", "wf_done"}
_WORKFLOW_ROOT_TYPES = {"R", "B"}


class WorkflowHeadMismatchError(TransitionError):
    """Approval of a workflow step that is not the sequence's effective head.

    A ``TransitionError`` so every approve surface already answers it with 409.
    """

    code = "workflow_not_head"


class WorkflowHeadUnavailableError(TransitionError):
    """The authoritative head of a slot document's sequence could not be read.

    The head guard fails closed. Without a readable head there is no
    way to tell an in-order approval from an out-of-order one, so nothing is approved.
    """

    code = "workflow_head_unavailable"


class WorkflowRevertPendingError(TransitionError):
    """A group whose Time Machine commit cancel is still pending cannot advance (RC3)."""

    code = "workflow_revert_pending"


def _require_no_revert_pending_for_approval(doc: dict, locale: str = "ko") -> None:
    """Refuse every approval in a group while a reopened TR2's commit is still live.

    (RC3, approach B): a blocked cancel leaves the group in an explicit
    pending state in which only the cancel retry may run. The pending TR2 itself is
    refused by its own rule (``tr2_revert_pending``); this closes the rest of the group,
    so no other step can be approved on top of a source that still carries the commit.
    Called for the workflow approvals only (slot results and the AC final approval), from
    :func:`_require_workflow_head_for_approval`; an unreadable ledger fails closed.
    """
    group_id = doc.get("group_id")
    if not group_id:
        return
    from flowgate.delivery.report.tr2 import service as tr2_service
    lang = locale if locale in _WORKFLOW_REVERT_PENDING_MESSAGES else "ko"
    try:
        pending = tr2_service.group_revert_pending(group_id)
    except Exception as exc:  # noqa: BLE001 — an unreadable ledger is not "nothing pending"
        _log.warning("[approval] revert-pending lookup failed for %s: %s", group_id, exc)
        raise WorkflowHeadUnavailableError(
            _WORKFLOW_HEAD_UNAVAILABLE_MESSAGES.get(lang) or _WORKFLOW_HEAD_UNAVAILABLE_MESSAGES["ko"]
        ) from exc
    if not pending or pending == [doc.get("doc_id")]:
        return
    raise WorkflowRevertPendingError(_WORKFLOW_REVERT_PENDING_MESSAGES[lang])


def _require_workflow_head_for_approval(doc: dict, locale: str = "ko") -> None:
    """Refuse to approve a slot result that sits after the authoritative workflow head.

    (S3): a Time Machine reopen re-pends every step from the target onward.
    The effective head is then the EARLIEST of them, yet nothing stopped a later N/NR/T
    from being approved first — out of order, ahead of the step the rewind returned to.
    Only documents that occupy a workflow slot are checked; non-slot documents (root,
    Q, AC, auto-complete M) keep their own rules — except that the AC final approval, like
    every slot result, is refused while the group's commit cancel is pending (RC3).
    """
    doc_id = doc.get("doc_id")
    if not doc_id or str(doc.get("type_code") or "").upper() in AUTO_COMPLETE_TYPES:
        return
    # An approved step is no longer anybody's head; approving it again is either an
    # idempotent replay (TR2 request_key) or refused by the review rules themselves.
    if doc.get("doc_review_status") in _APPROVED_REVIEW_STATUSES:
        return
    lang = locale if locale in _NOT_WORKFLOW_HEAD_APPROVAL_MESSAGES else "ko"
    # Fail closed: an unreadable sequence, or a slot whose sequence names no head, is
    # refused with its own code instead of being waved through as "probably the head".
    try:
        item = db_wfseq.get_item_by_result_doc_id(doc_id)
        if item is None:
            if str(doc.get("type_code") or "").upper() == "AC":
                _require_no_revert_pending_for_approval(doc, locale)
            return
        if item.get("sequence_id") is None:
            raise LookupError(f"workflow slot {item.get('id')} has no sequence")
        head = db_wfseq.get_effective_head(item["sequence_id"])
    except TransitionError:
        raise
    except Exception as exc:  # noqa: BLE001 — an unreadable sequence is not a head verdict
        _log.warning("[approval] workflow head lookup failed for %s: %s", doc_id, exc)
        raise WorkflowHeadUnavailableError(_WORKFLOW_HEAD_UNAVAILABLE_MESSAGES[lang]) from exc
    _require_no_revert_pending_for_approval(doc, locale)
    if head is None:
        _log.warning("[approval] workflow sequence %s has no effective head for %s",
                     item.get("sequence_id"), doc_id)
        raise WorkflowHeadUnavailableError(_WORKFLOW_HEAD_UNAVAILABLE_MESSAGES[lang])
    if head.get("id") == item.get("id"):
        return
    raise WorkflowHeadMismatchError(_NOT_WORKFLOW_HEAD_APPROVAL_MESSAGES[lang])


def _empty_body_approval_message(locale: str = "ko") -> str:
    return _EMPTY_BODY_APPROVAL_MESSAGES.get(locale) or _EMPTY_BODY_APPROVAL_MESSAGES["ko"]


def _fileless_approval_structure_message(locale: str = "ko") -> str:
    return (
        _FILELESS_APPROVAL_STRUCTURE_MESSAGES.get(locale)
        or _FILELESS_APPROVAL_STRUCTURE_MESSAGES["ko"]
    )


def _require_fileless_approval_structure(doc: dict, locale: str = "ko") -> None:
    """Require a file-less AC to be the structurally valid current group head."""
    type_code = str(doc.get("type_code") or "").upper()
    project_id = doc.get("project_id")
    group_id = doc.get("group_id")
    target_id = doc.get("target_id")
    if type_code != "AC" or not project_id or not group_id or not target_id:
        raise TransitionError(_fileless_approval_structure_message(locale))

    try:
        group_docs = db_docs.list_documents(
            project_id=project_id, group_id=group_id, limit=200
        ) or []
        root = next(
            (
                item
                for item in group_docs
                if item.get("doc_id") == target_id
                and str(item.get("type_code") or "").upper() in _WORKFLOW_ROOT_TYPES
            ),
            None,
        )
        sequence = db_wfseq.get_sequence_by_doc_id(target_id) if root else None
        effective_head = (
            db_wfseq.get_effective_head(sequence["id"])
            if sequence and sequence.get("id") is not None
            else None
        )
    except Exception as exc:
        raise TransitionError(_fileless_approval_structure_message(locale)) from exc

    if root is None or sequence is None or effective_head is not None:
        raise TransitionError(_fileless_approval_structure_message(locale))
    if root.get("doc_review_status") == "wf_done":
        raise TransitionError(_fileless_approval_structure_message(locale))
    if any(
        item.get("doc_id") != doc.get("doc_id")
        and str(item.get("type_code") or "").upper() == "AC"
        and item.get("status") != "archived"
        and item.get("doc_review_status") in _APPROVED_REVIEW_STATUSES
        for item in group_docs
    ):
        raise TransitionError(_fileless_approval_structure_message(locale))

    non_head_types = _WORKFLOW_ROOT_TYPES | {"Q"} | AUTO_COMPLETE_TYPES
    current_heads = [
        item
        for item in group_docs
        if str(item.get("type_code") or "").upper() not in non_head_types
        and item.get("status") != "archived"
        and item.get("doc_review_status") not in _APPROVED_REVIEW_STATUSES
    ]
    current_heads.sort(key=lambda item: (item.get("seq") or 0, item.get("doc_id") or ""))
    if not current_heads or current_heads[0].get("doc_id") != doc.get("doc_id"):
        raise TransitionError(_fileless_approval_structure_message(locale))


def approvable_text(doc: dict, content: str) -> bool:
    """Apply the existing non-blank body rule to text that was already read."""
    return bool(_strip_frontmatter(content).strip())


def _require_document_body_for_approval(doc: dict, locale: str = "ko") -> None:
    """Reject approval when a reviewable document has no readable, non-blank body."""
    type_code = str(doc.get("type_code") or "").upper()
    if type_code in FILELESS_APPROVABLE_TYPES:
        _require_fileless_approval_structure(doc, locale)
        return
    if type_code in AUTO_COMPLETE_TYPES:
        return

    stored_path = (doc.get("file_path") or "").strip()
    if not stored_path:
        raise TransitionError(_empty_body_approval_message(locale))

    branch = (doc.get("branch") or "main").strip() or "main"
    resolved = storage_paths.resolve_storage_path(
        stored_path,
        doc.get("project_id"),
        branch=branch,
    )
    if resolved is None or not resolved.is_file():
        raise TransitionError(_empty_body_approval_message(locale))

    try:
        content = resolved.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise TransitionError(_empty_body_approval_message(locale)) from exc

    if not approvable_text(doc, content):
        raise TransitionError(_empty_body_approval_message(locale))


_TEST_GATE_MESSAGES = {
    "tsr": {
        "ko": "시험 gate를 통과하지 못한 시험성적서(TSR)는 승인할 수 없습니다. 서버 판정: {overall} (필수 Case 기준).",
        "en": "A test report (TSR) that has not passed the test gate cannot be approved. Server verdict: {overall} (required cases).",
        "ja": "試験ゲートを通過していない試験成績書(TSR)は承認できません。サーバー判定: {overall} (必須Case基準)。",
    },
    "ts": {
        "ko": "시험사양서(TS) 구조 검증 오류가 있어 승인할 수 없습니다: {errors}",
        "en": "The test specification (TS) has validation errors and cannot be approved: {errors}",
        "ja": "試験仕様書(TS)に構造検証エラーがあるため承認できません: {errors}",
    },
    # (step 4): which Case, which file -- checked for existence only.
    "ts_asset": {
        "ko": "자동 실행 Case {case_id}의 시험 파일 {path}을(를) 작업 공간에서 확인할 수 없어 승인할 수 없습니다 ({code}).",
        "en": "Automated Case {case_id}: its test file {path} cannot be confirmed in the workspace, so the TS cannot be approved ({code}).",
        "ja": "自動実行Case {case_id} の試験ファイル {path} を作業領域で確認できないため承認できません ({code})。",
    },
    "ts_run": {
        "ko": "이 TS의 시험 run {run_id}이(가) 아직 정리되지 않아 승인할 수 없습니다 ({error}).",
        "en": "Test run {run_id} of this TS is not settled yet, so the TS cannot be approved ({error}).",
        "ja": "このTSの試験run {run_id} がまだ整理されていないため承認できません ({error})。",
    },
}


def _spec_asset_refusal(raw: str, lang: str) -> str:
    """``check_automation_assets`` raises "<code>: <case_id>: <path>"."""
    code, _, rest = raw.partition(": ")
    case_id, _, path = rest.partition(": ")
    return _TEST_GATE_MESSAGES["ts_asset"][lang].format(
        code=code or raw, case_id=case_id or "-", path=path or "-")


def _require_test_gate_for_approval(doc: dict, locale: str = "ko") -> None:
    """approval is where the test gate becomes a workflow gate.

    * TSR — "the report exists" is not "the gate passed". A report whose newest result
      record is a specification result with a server-computed overall other than PASS is
      refused, whoever asks (a human, the chain, the review loop). The verdict is read from
      the server record, never from the report text, so an overall written into the body by
      anyone does not open the gate. Legacy executable TSRs are only assembled on all-green
      and keep their approval semantics.
    * TS — a specification TS (test_contract_version: 2) must validate before it can become
      the approved test basis.
    """
    type_code = str(doc.get("type_code") or "").upper()
    lang = locale if locale in ("ko", "en", "ja") else "ko"
    if type_code == "TSR":
        from flowgate.delivery.verify.runs import service as test_run_service

        gate = test_run_service.tsr_gate_state(doc)
        if gate.get("applies") and not gate.get("passed"):
            raise TransitionError(
                _TEST_GATE_MESSAGES["tsr"][lang].format(overall=gate.get("overall") or "NOT_RUN")
            )
    elif type_code == "TS":
        from flowgate.delivery.verify.repository import scenario_store
        from flowgate.delivery.verify.runs import (
            service as test_run_service,
            spec as test_spec_service,
        )

        scenario = scenario_store.scenario_of_anchor(doc)
        if scenario is not None:
            # a test card's scenario anchor: its cases are not in the body (the card's approval judges them)
            if not scenario_store.list_cases(scenario["scenario_id"]):
                raise TransitionError("scenario_no_cases")
            return
        content = test_run_service._read_doc_content_or_empty(doc)
        parsed = test_spec_service.parse_spec(content)
        if not parsed["cases"]:
            raise TransitionError("scenario_no_cases")
        if parsed["errors"]:
            raise TransitionError(
                _TEST_GATE_MESSAGES["ts"][lang].format(
                    errors="; ".join(err["message"] for err in parsed["errors"][:5])
                )
            )
