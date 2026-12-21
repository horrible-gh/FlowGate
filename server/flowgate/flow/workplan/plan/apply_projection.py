"""Work-plan apply: thresholds and copy, the workflow tag, and the projection of plan steps onto rows.

Moved out of ``apply`` unchanged; ``apply`` imports every name back, so callers keep importing from there.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from flowgate.flow.workflow.repository.workflow_sequences import is_started_row
from flowgate.flow.workflow.decision.service import (
    AUTO_REPORT_MAP,
    INSTRUCTION_AUTO_TYPES,
)

# apply-only thresholds, defined once.
WORKFLOW_TAG_DIGEST_MOD = 100_000
APPLICATIONS_DEFAULT_LIMIT = 20
APPLICATIONS_MAX_LIMIT = 100
INSTRUCTION_MODES = {"auto_approved", "ai_direct"}

WARNING_CODES = (
    "workflow_not_decided", "steps_added", "extra_workflow_steps",
    "steps_already_done", "done_rows_skipped", "type_not_placeable", "order_differs",
    "provider_unset", "provider_not_registered", "provider_renamed",
    "note_empty", "nothing_to_fill", "locked_step_has_value",
    "instructions_folded", "wp_not_approved", "unmatched_plan_steps",
    # started legacy rows whose card cannot be proven (apply is
    # refused until acknowledged), and started rows of a deleted card (shown only).
    "legacy_card_unresolved", "retired_plan_rows",
    # rows of this plan that serve no card any more, started cards
    # the plan no longer leads with (or removed / retyped), and foreign pending rows inside
    # this plan's block.
    "orphan_plan_rows", "order_conflicts_started", "started_card_removed",
    "card_identity_mismatch", "foreign_rows_interleaved",
)
# these refuse the apply in the mode(s) the preview names in apply_blockers.
BLOCKER_CODES = frozenset({
    "order_conflicts_started", "started_card_removed", "card_identity_mismatch",
    "foreign_rows_interleaved",
})
WARNING_SEVERITY = {
    code: ("blocker" if code in BLOCKER_CODES else "warning" if code in {
        "type_not_placeable", "provider_unset", "provider_not_registered",
        "nothing_to_fill", "locked_step_has_value", "unmatched_plan_steps",
        "legacy_card_unresolved",
        # not info. The person picked a cell and the values land on a
        # different one, so this has to be as visible as the other placement warnings.
        "done_rows_skipped",
        # keeping the workflow would fix an order other than the
        # plan's, so these are no longer information.
        "order_differs", "orphan_plan_rows",
    } else "info")
    for code in WARNING_CODES
}
_COPY = {
    "ko": {
        "workflow_not_decided": "이 그룹의 워크플로가 아직 없습니다.",
        "steps_added": "계획에 맞추면 워크플로 단계 {count}개가 더해집니다.",
        "extra_workflow_steps": "계획보다 많은 워크플로 단계 {count}개는 지우지 않습니다.",
        "steps_already_done": "이미 시작했거나 끝난 단계 {count}개는 건드리지 않습니다.",
        "done_rows_skipped": "이미 시작했거나 끝난 단계 {count}개는 순번 계산에서 건너뛰었습니다.",
        "type_not_placeable": "워크플로에 놓을 수 없는 계획 단계가 {count}개 있습니다.",
        "order_differs": "계획과 워크플로의 단계 순서가 다릅니다. 워크플로를 바꿔 적용하면 계획 순서대로 다시 정렬됩니다.",
        "provider_unset": "공급자를 정하지 않은 단계 {count}개는 기본 공급자를 따릅니다.",
        "provider_not_registered": "등록되어 있지 않거나 꺼진 공급자의 단계가 {count}개 있습니다.",
        "provider_renamed": "계획 작성 뒤 공급자 이름이 바뀐 단계가 {count}개 있습니다.",
        "note_empty": "한줄 멘트가 빈 단계 {count}개는 공통 멘트를 따릅니다.",
        "nothing_to_fill": "채울 공급자나 한줄 멘트가 없습니다.",
        "locked_step_has_value": "서버 자동조립 단계의 값 {count}개는 입력하지 않습니다.",
        "instructions_folded": "자동승인 지시 단계 {count}개가 뒤의 레포트 단계로 합쳐집니다.",
        "wp_not_approved": "아직 검수 중인 작업계획으로 채웁니다.",
        "unmatched_plan_steps": "워크플로를 그대로 두어 이어질 자리가 없는 단계가 {count}개 있습니다.",
        "legacy_card_unresolved": "어느 카드의 실행인지 확인할 수 없는 시작된 단계가 {count}개 있습니다. 확인하면 이전 실행 이력으로 분리되고, 해당 카드는 다시 부어질 수 있습니다.",
        "retired_plan_rows": "삭제된 이전 카드의 실행 이력 {count}개는 제자리에 그대로 둡니다.",
        "orphan_plan_rows": "계획에 없는 카드의 대기 단계 {count}개가 있습니다. 워크플로를 바꿔 적용하면 지워집니다.",
        "order_conflicts_started": "이미 시작한 카드 {count}개가 계획의 맨 앞에 시작한 순서대로 있어야 합니다.",
        "started_card_removed": "이미 시작한 카드 {count}개가 계획에서 빠졌습니다.",
        "card_identity_mismatch": "이미 시작한 카드 {count}개의 유형이 실행된 단계와 다릅니다.",
        "foreign_rows_interleaved": "이 계획의 단계 사이에 다른 단계 {count}개가 끼어 있습니다. 붓기 편집창에서 정리하세요.",
        "plan_order_violation": "저장 결과가 계획의 카드 순서와 달라 되돌렸습니다.",
    },
    "en": {
        "workflow_not_decided": "This group has no decided workflow yet.",
        "steps_added": "{count} workflow steps will be appended to match the plan.",
        "extra_workflow_steps": "{count} workflow steps exceed the plan and will not be deleted.",
        "steps_already_done": "{count} started or completed steps will not be changed.",
        "done_rows_skipped": "{count} started or completed steps were left out of the position count.",
        "type_not_placeable": "{count} plan steps cannot be placed in this workflow.",
        "order_differs": "Plan and workflow order differ; applying with a workflow change reorders the steps to the plan.",
        "provider_unset": "{count} steps have no provider and will use the default.",
        "provider_not_registered": "{count} steps name an unavailable provider.",
        "provider_renamed": "{count} provider names changed since the plan was written.",
        "note_empty": "{count} steps have no note and will use the common message.",
        "nothing_to_fill": "There are no provider or note values to fill.",
        "locked_step_has_value": "{count} server-assembled step values will be ignored.",
        "instructions_folded": "{count} auto-approved instruction steps fold into report steps.",
        "wp_not_approved": "This work plan is still under review.",
        "unmatched_plan_steps": "{count} plan steps have no slot because the workflow is unchanged.",
        "legacy_card_unresolved": "{count} started steps cannot be traced to a card. If you confirm, they are kept as earlier run history and their card may be poured again.",
        "retired_plan_rows": "{count} run history rows of deleted cards stay where they are.",
        "orphan_plan_rows": "{count} pending steps belong to no card of the plan; applying with a workflow change deletes them.",
        "order_conflicts_started": "{count} started cards must lead the plan in the order they started.",
        "started_card_removed": "{count} started cards were removed from the plan.",
        "card_identity_mismatch": "{count} started cards no longer have the type of the step that ran.",
        "foreign_rows_interleaved": "{count} other steps sit between this plan's steps; sort them out in the pour dialog.",
        "plan_order_violation": "The saved rows did not follow the plan's card order, so the save was rolled back.",
    },
    "ja": {
        "workflow_not_decided": "このグループのワークフローはまだ決定されていません。",
        "steps_added": "計画に合わせてワークフロー段階を{count}件追加します。",
        "extra_workflow_steps": "計画より多いワークフロー段階{count}件は削除しません。",
        "steps_already_done": "開始済みまたは完了済みの{count}段階は変更しません。",
        "done_rows_skipped": "開始済みまたは完了済みの{count}段階は順番の計算から除外しました。",
        "type_not_placeable": "ワークフローに配置できない計画段階が{count}件あります。",
        "order_differs": "計画とワークフローの順序が異なります。ワークフローを変更して適用すると計画の順序に並べ直します。",
        "provider_unset": "プロバイダー未指定の{count}段階はデフォルトを使用します。",
        "provider_not_registered": "利用できないプロバイダーの段階が{count}件あります。",
        "provider_renamed": "計画作成後にプロバイダー名が変わった段階が{count}件あります。",
        "note_empty": "メモが空の{count}段階は共通メッセージを使用します。",
        "nothing_to_fill": "入力するプロバイダーまたはメモがありません。",
        "locked_step_has_value": "サーバー自動組立段階の値{count}件は入力しません。",
        "instructions_folded": "自動承認の指示段階{count}件をレポート段階に統合します。",
        "wp_not_approved": "まだレビュー中の作業計画を使用します。",
        "unmatched_plan_steps": "ワークフローを変更しないため、対応先のない段階が{count}件あります。",
        "legacy_card_unresolved": "どのカードの実行か確認できない開始済み段階が{count}件あります。確認すると以前の実行履歴として分離され、該当カードは再度投入される場合があります。",
        "retired_plan_rows": "削除された以前のカードの実行履歴{count}件はその位置のまま残します。",
        "orphan_plan_rows": "計画にないカードの待機段階が{count}件あります。ワークフローを変更して適用すると削除されます。",
        "order_conflicts_started": "開始済みのカード{count}件は計画の先頭に開始した順で置く必要があります。",
        "started_card_removed": "開始済みのカード{count}件が計画から外れました。",
        "card_identity_mismatch": "開始済みのカード{count}件の種類が実行された段階と異なります。",
        "foreign_rows_interleaved": "この計画の段階の間に他の段階が{count}件あります。投入編集画面で整理してください。",
        "plan_order_violation": "保存結果が計画のカード順序と異なるため元に戻しました。",
    },
}


@dataclass
class ApplyConflict(Exception):
    code: str
    payload: dict


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _ordered(items: Iterable[dict]) -> list[dict]:
    return sorted((dict(x) for x in (items or [])), key=lambda x: _int(x.get("item_seq")))


def _progress(item: dict) -> str:
    # "started" has one predicate — a result document is
    # attached. ``status`` is derived from that column by get_sequence_items and only tells
    # done from in_progress here.
    if not is_started_row(item):
        return "pending"
    return "done" if item.get("status") == "done" else "in_progress"


def build_workflow_tag(sequence: Optional[dict], items: Iterable[dict]) -> str:
    if not sequence:
        return "none"
    lines = []
    ordered = _ordered(items)
    for item in ordered:
        lines.append(":".join([
            str(item.get("item_seq") or ""),
            str(item.get("type") or "").upper(),
            str(item.get("status") or ""),
            str(item.get("sort_order") if item.get("sort_order") is not None else ""),
            "1" if item.get("result_doc_id") is not None else "0",
            str(item.get("label") or ""),
        ]))
    canonical = "\n".join([
        str(sequence.get("id") or ""),
        str(sequence.get("head_advanced_at") or ""),
        *lines,
    ])
    digest = int.from_bytes(hashlib.sha256(canonical.encode("utf-8")).digest()[:8], "big")
    return f"seq{sequence.get('id')}-r{digest % WORKFLOW_TAG_DIGEST_MOD}-i{len(ordered)}"


def _poured_block(items: Iterable[dict], plan_doc_id: Optional[str]) -> Optional[list[dict]]:
    """The rows this very plan put in the sequence, reports included.

    re-rejection 3: the earlier implementation counts "the Nth row of type X" over the WHOLE sequence,
    which predates the provenance columns 0399 added. A sequence that already finished an
    N/NR pair before the plan poured its own therefore matched the plan's N#1 onto the old
    finished row, and the plan's mention for that step reached nothing. A row poured by this
    plan says so (``source_doc_id``); its automatic report row follows it and says nothing,
    so it is taken along. Returns None when this plan has never been poured here — then the
    positional rule below is all there is to go on, and it stays exactly as it was.
    """
    if not plan_doc_id:
        return None
    report_types = set(AUTO_REPORT_MAP.values())
    block: list[dict] = []
    inside = False
    for item in _ordered(items):
        own = str(item.get("source_doc_id") or "") == str(plan_doc_id)
        attached = inside and str(item.get("type") or "").upper() in report_types
        if own or attached:
            block.append(item)
            inside = True
        else:
            inside = False
    return block or None


def _slot_pool(items: Iterable[dict],
               plan_doc_id: Optional[str]) -> tuple[list[dict], list[int]]:
    """The rows this plan may fill, and the rows left out of the count.

    The contract, in one sentence:

        A sequence cell this plan may fill is either (a) a row that is still ``pending`` or
        (b) a row this very plan poured. A row somebody else already started or finished
        drops out of the ordinal count and out of the candidate set.

    Half (b) is what ``_poured_block`` already does, and it is why re-applying the same plan
    still maps its own finished rows to their own places and reports ``already_started``
    instead of duplicating them. Half (a) is the fix: the positional fallback used to hand a
    new plan's N#1 to a finished N row an earlier plan had left behind, and ``project`` then
    classified that row ``already_started`` and threw the provider and the note away while the
    genuinely new pending row sat untouched.

    Returns (candidate rows, ``item_seq`` of the rows that were skipped). The second element
    is what ``done_rows_skipped`` reports, so the skip is never silent.
    """
    poured = _poured_block(items, plan_doc_id)
    if poured is not None:
        return poured, []
    ordered = _ordered(items)
    candidates = [item for item in ordered if _progress(item) == "pending"]
    skipped = [_int(item.get("item_seq")) for item in ordered if _progress(item) != "pending"]
    return candidates, skipped


def build_step_map(plan_steps: Iterable[dict], items: Iterable[dict],
                   plan_doc_id: Optional[str] = None) -> list[dict]:
    slots: dict[tuple[str, int], dict] = {}
    seen: dict[str, int] = {}
    pool, _skipped = _slot_pool(items, plan_doc_id)
    for item in pool:
        code = str(item.get("type") or "").upper()
        seen[code] = seen.get(code, 0) + 1
        slots[(code, seen[code])] = item
    result = []
    for step in plan_steps or []:
        code, ordinal = str(step.get("type") or "").upper(), _int(step.get("ordinal"))
        item = slots.get((code, ordinal))
        result.append({
            "key": step.get("key"), "type": code, "ordinal": ordinal,
            "matched": item is not None,
            "item_seq": _int(item.get("item_seq")) if item else None,
            "status": _progress(item) if item else "unmatched",
            **({"label": item.get("label") or ""} if item else {}),
        })
    return result


def _registry(value: Any) -> dict[str, dict]:
    if isinstance(value, dict):
        rows = value.get("providers")
        if rows is None:
            rows = [
                ({**v, "id": k} if isinstance(v, dict) else {"id": k, "name": str(v)})
                for k, v in value.items()
            ]
    else:
        rows = value or []
    return {
        str(row.get("id") or row.get("provider_id")): row for row in rows
        if row.get("id") or row.get("provider_id")
    }


def _usable_provider(step: dict, registry: dict[str, dict]) -> Optional[str]:
    provider_id = step.get("provider_id")
    row = registry.get(str(provider_id)) if provider_id else None
    if not row or row.get("enabled", True) is False or row.get("is_enabled", True) is False:
        return None
    return str(provider_id)


def _usable_note(step: dict) -> Optional[str]:
    note = step.get("note")
    return str(note).strip() if note is not None and str(note).strip() else None


def _first_pair_after(items: Iterable[dict], source_seq: int, pair_type: str) -> Optional[dict]:
    return next((
        item for item in _ordered(items)
        if _int(item.get("item_seq")) > source_seq
        and str(item.get("type") or "").upper() == pair_type
    ), None)


def project(plan_steps: Iterable[dict], step_map: Iterable[dict], items: Iterable[dict],
            instruction_mode: str, provider_registry: Any, *,
            work_plan_backed: bool = False) -> dict:
    """Project every execution setting through the same logical-step mapping.

    Every execution setting follows the effective worker target.  For an auto-assembled
    instruction, the WorkPlan instruction step remains the canonical owner while its
    pre-instruction is snapshotted onto the paired result row that the worker actually fills.
    A server-assembled instruction with no paired worker target remains explicitly unapplied.
    """
    mode = instruction_mode if instruction_mode in INSTRUCTION_MODES else "auto_approved"
    rows = list(step_map or [])
    mapping = {str(row.get("key")): row for row in rows}
    registry = _registry(provider_registry)
    own, tucked, folded, unfilled = [], [], [], []
    for step in plan_steps or []:
        key = str(step.get("key") or "")
        mapped = mapping.get(key) or {"matched": False}
        if not mapped.get("matched"):
            unfilled.append({"key": key, "reason": "unmatched"})
            continue
        if step.get("locked") or str(step.get("type") or "").upper() == "TSR":
            unfilled.append({"key": key, "reason": "locked", "item_seq": mapped.get("item_seq")})
            continue
        if mapped.get("status") != "pending":
            unfilled.append({"key": key, "reason": "already_started", "item_seq": mapped.get("item_seq")})
            continue
        source_seq = _int(mapped.get("item_seq"))
        target_seq, is_folded = source_seq, False
        allow_pre_instruction = True
        code = str(step.get("type") or "").upper()
        # WorkPlan N/T always has an authoring worker. auto_approved is the
        # approval policy after that worker creates the canonical Markdown, not permission
        # to fold the authoring hop into NR/TR.
        if mode == "auto_approved" and code in INSTRUCTION_AUTO_TYPES and not work_plan_backed:
            target = _first_pair_after(items, source_seq, AUTO_REPORT_MAP.get(code, ""))
            if target:
                target_seq, is_folded = _int(target.get("item_seq")), True
                to_map = next((row for row in rows if row.get("item_seq") == target_seq), {})
                folded.append({
                    "from_key": key, "to_key": to_map.get("key"),
                    "to_item_seq": target_seq, "reason": "auto_approved_instruction",
                })
            else:
                allow_pre_instruction = False
                if step.get("pre_instruction_text") or step.get("pre_instruction_attachment"):
                    unfilled.append({
                        "key": key,
                        "field": "pre_instruction",
                        "item_seq": source_seq,
                        "reason": "instruction_step_is_server_assembled_no_worker_target",
                    })
        (tucked if is_folded else own).append(
            (step, target_seq, source_seq, allow_pre_instruction)
        )

    provider_out: dict[str, str] = {}
    note_out: dict[str, str] = {}
    review_count_out: dict[str, int] = {}
    reviewer_out: dict[str, str] = {}
    reviewer_name_out: dict[str, str] = {}
    pre_instruction_text_out: dict[str, str] = {}
    pre_instruction_attachment_out: dict[str, dict] = {}
    execution_item_seqs: set[int] = set()

    def put(step: dict, target_seq: int, absent_only: bool, *, allow_pre_instruction: bool) -> None:
        target = str(target_seq)
        provider, note = _usable_provider(step, registry), _usable_note(step)
        if provider is not None and (not absent_only or target not in provider_out):
            provider_out[target] = provider
        if note is not None and (not absent_only or target not in note_out):
            note_out[target] = note
        if provider is None:
            reason = "provider_unset" if not step.get("provider_id") else "provider_not_registered"
            entry = {"key": step.get("key"), "reason": reason}
            if step.get("provider_id"):
                entry["provider_id"] = step.get("provider_id")
            unfilled.append(entry)
        if note is None:
            unfilled.append({"key": step.get("key"), "reason": "note_empty"})

        execution_item_seqs.add(int(target_seq))
        count = _int(step.get("review_count"), 0)
        # A WorkPlan's canonical 0 is its empty/default policy.  It must not mask a folded,
        # enabled instruction policy on the same effective result row.
        if count != 0 and (not absent_only or target not in review_count_out):
            review_count_out[target] = count
            reviewer_id = step.get("reviewer_provider_id")
            if reviewer_id:
                reviewer_out[target] = str(reviewer_id)
                reviewer_row = registry.get(str(reviewer_id)) or {}
                reviewer_name_out[target] = str(
                    reviewer_row.get("display_name")
                    or reviewer_row.get("name")
                    or step.get("reviewer_provider_display_name")
                    or reviewer_id
                )
        if allow_pre_instruction:
            text = step.get("pre_instruction_text")
            attachment = step.get("pre_instruction_attachment")
            if text is not None and str(text) and (not absent_only or target not in pre_instruction_text_out):
                pre_instruction_text_out[target] = str(text)
            if isinstance(attachment, dict) and (not absent_only or target not in pre_instruction_attachment_out):
                pre_instruction_attachment_out[target] = dict(attachment)

    for step, target, _source, allow_pre_instruction in own:  # own values win
        put(step, target, False, allow_pre_instruction=allow_pre_instruction)
    for step, target, source, _allow_pre_instruction in sorted(
        tucked, key=lambda row: row[2], reverse=True
    ):
        # Clear any stale baseline on the server-assembled instruction slot.  Every setting,
        # including pre-instruction, is carried by the paired row the worker actually fills.
        execution_item_seqs.add(int(source))
        put(step, target, True, allow_pre_instruction=True)

    filled = sorted(
        {int(x) for x in provider_out}
        | {int(x) for x in note_out}
        | {int(x) for x in review_count_out}
        | {int(x) for x in pre_instruction_text_out}
        | {int(x) for x in pre_instruction_attachment_out}
    )
    return {
        "provider_overrides": provider_out,
        "note_overrides": note_out,
        "review_count_overrides": review_count_out,
        "reviewer_overrides": reviewer_out,
        "reviewer_display_names": reviewer_name_out,
        "pre_instruction_texts": pre_instruction_text_out,
        "pre_instruction_attachments": pre_instruction_attachment_out,
        "execution_item_seqs": sorted(execution_item_seqs),
        "filled_item_seqs": filled,
        "folded": folded,
        "unfilled": unfilled,
    }


def suggest_target_seq(plan_steps: Iterable[dict], step_map: Iterable[dict],
                       folded: Iterable[dict], provider_registry: Any) -> Optional[int]:
    rows = list(step_map or [])
    mapping = {str(row.get("key")): row for row in rows}
    folded_keys = {str(row.get("from_key")) for row in folded or []}
    registry, candidates = _registry(provider_registry), []
    for step in plan_steps or []:
        key, mapped = str(step.get("key") or ""), mapping.get(str(step.get("key") or ""))
        if not mapped or not mapped.get("matched") or mapped.get("status") != "pending":
            continue
        if step.get("locked") or str(step.get("type") or "").upper() == "TSR" or key in folded_keys:
            continue
        if step.get("provider_id") and _usable_provider(step, registry) is None:
            continue
        candidates.append(_int(mapped.get("item_seq")))
    if candidates:
        return max(candidates)
    pending = [_int(row.get("item_seq")) for row in rows
               if row.get("matched") and row.get("status") == "pending"]
    return max(pending) if pending else None
