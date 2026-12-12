"""The work plan scope section of a worker mention.

Moved out of ``service`` unchanged; ``service`` still exports every name defined here.
"""
from __future__ import annotations

import logging

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.workspace.document.repository.document_type_labels import get_type_name
from flowgate.ai.prompt.mention.section_helpers import _section

# Log records keep the logger name they had in ``service``.
logger = logging.getLogger("flowgate.ai.prompt.mention.service")


# ── the plan [mention body] — work-plan (WP) proposal scope section ────────────
# When the next action is a work plan, this is the ONLY channel carrying the scope a human
# picked in the proposal dialog to the worker, exactly as the plan's "what this mention must guarantee" requires.
#   - It appears only when the head type is WP and a work_plan_scope was given; every
#     other mention is unchanged down to the byte.
#   - Its position is right after '## Instruction to include next document header' and
#     right before '## Document template' — the worker reads "what" then "in what format".
#   - When both arrays are empty the section is kept and the line reads "none". If the whole
#     section disappeared, "there is no scope" could not be told from "no scope section arrived".
#   - the earlier implementation (rejected: "steps to delegate??? why is this even here"): the field
#     letting a human pick steps was removed, so this section writes no such line either —
#     step allocation is always the authoring worker's job, as the tail line below states.
_WORK_PLAN_SCOPE_HEAD_TYPE = "WP"

# What the plan's [DEFERRED] row handed to this instruction: the plan fixed the ko copy, and the
# en and ja wordings are decided here.
_WORK_PLAN_SCOPE_COPY: dict[str, dict[str, str]] = {
    "ko": {
        "header": "작업계획 맡길 범위",
        "lead": "아래 범위는 사람이 화면에서 고른 것입니다. 이 범위대로 작업계획을 작성하십시오.",
        "quantities": "장수를 셀 타입",
        # fills the gap where the tail wording
        # tells the worker to prefer a supplied workflow_type_counts value, without the
        # mention ever showing that value.
        "type_counts": "workflow_type_counts 제시값",
        # The running provider is distinct from the step-assignment candidates.
        "default_provider": "실행 프로바이더",
        "providers": "후보 공급자",
        # ("so there is no way to pass any note to the planner?"): the planner
        # note typed on screen is written as its own labelled line. It is the same value that
        # must be preserved verbatim as the plan's defaults.note (work_plan_service.py's rule).
        "note": "전달 멘트",
        "none": "(없음)",
        "tail": (
            "선택된 타입은 수량을 결정해도 되는 범위이지 수량 1이라는 뜻이 아닙니다. 먼저 Reference documents의 부모 R/B와 선택 문서 본문을 읽고, 도움말의 documents/group_list 및 제공된 워크플로 시퀀스를 확인하십시오. 명시된 산출물 수와 독립 작업 단위를 타입별 수량으로 환산하고, 서버가 제시한 workflow_type_counts 값이 있으면 이를 우선 근거로 사용하십시오. 사용하지 않는 타입은 counted_types와 quantities에 남겨 count 0으로 표시하고 steps에는 펼치지 마십시오. 근거가 없는 수량을 1로 추측하지 말고 0으로 두며, 수량 근거를 각 단계 note 또는 제출 요약에서 짧게 밝히십시오. 후보에 없는 공급자를 steps[].provider_id 에 "
            "적지 마십시오.\n"
            "단계 배분은 당신에게 맡깁니다 — 위 타입과 수량대로 단계를 펼치십시오."
        ),
        "tail_no_providers": (
            "선택된 타입은 수량을 결정해도 되는 범위이지 수량 1이라는 뜻이 아닙니다. 먼저 Reference documents의 부모 R/B와 선택 문서 본문을 읽고, 도움말의 documents/group_list 및 제공된 워크플로 시퀀스를 확인하십시오. 명시된 산출물 수와 독립 작업 단위를 타입별 수량으로 환산하고, 서버가 제시한 workflow_type_counts 값이 있으면 이를 우선 근거로 사용하십시오. 사용하지 않는 타입은 counted_types와 quantities에 남겨 count 0으로 표시하고 steps에는 펼치지 마십시오. 근거가 없는 수량을 1로 추측하지 말고 0으로 두며, 수량 근거를 각 단계 note 또는 제출 요약에서 짧게 밝히십시오. 이 프로젝트에는 등록된 AI 공급자가 없으므로 "
            "steps[].provider_id 는 비워 두십시오.\n"
            "단계 배분은 당신에게 맡깁니다 — 위 타입과 수량대로 단계를 펼치십시오."
        ),
        # Only candidates may be assigned to newly created steps.
        "default_provider_rule": (
            "'실행 프로바이더'는 이 멘트를 받아 지금 실행 중인 공급자이며 단계 배정 후보가 "
            "아닙니다 — steps[].provider_id 와 defaults.provider_id 에는 위 '후보 공급자'에 "
            "있는 값만 적으십시오."
        ),
        # Explain how the supplied note informs the plan.
        "note_rule": (
            "위 '전달 멘트'는 작업계획을 쓸 때 참고할 입력 요구사항입니다. 참조 문서와 함께 "
            "읽고, 모든 단계에 공통으로 붙는 defaults.note 와 각 단계의 steps[].note 를 새로 "
            "작성하십시오. (없음)이면 참고할 전달 멘트가 없다는 뜻이므로, 범위와 참조 문서만으로 "
            "공통 멘트를 작성하십시오."
        ),
    },
    "en": {
        "header": "Work plan scope to delegate",
        "lead": "A person chose the scope below on screen. Write the work plan to this scope.",
        "quantities": "Types to count",
        # fills the gap where the tail wording
        # tells the worker to prefer a supplied workflow_type_counts value, without the
        # mention ever showing that value.
        "type_counts": "Supplied workflow_type_counts",
        # the provider the person picked for this run,
        # distinct from the candidate multi-select (providers).
        "default_provider": "Execution provider",
        "providers": "Candidate providers",
        "note": "Delivery note",
        "none": "(none)",
        "tail": (
            "Selected types are the scope whose quantities may be decided; they do not imply a quantity of 1. Read the parent R/B and selected documents under Reference documents, then inspect documents/group_list and any supplied workflow sequence. Convert explicit deliverable counts and independent work units into quantities by type, preferring a supplied workflow_type_counts value when available. Keep unused types in counted_types and quantities with count 0 and do not expand them into steps. Do not guess 1 when there is no basis; leave the count at 0 and briefly state the basis for each non-zero quantity in the step note or submission summary. Do not write a provider outside these "
            "candidates into steps[].provider_id.\n"
            "Laying the steps out is delegated to you — expand them from the types and "
            "quantities above."
        ),
        "tail_no_providers": (
            "Selected types are the scope whose quantities may be decided; they do not imply a quantity of 1. Read the parent R/B and selected documents under Reference documents, then inspect documents/group_list and any supplied workflow sequence. Convert explicit deliverable counts and independent work units into quantities by type, preferring a supplied workflow_type_counts value when available. Keep unused types in counted_types and quantities with count 0 and do not expand them into steps. Do not guess 1 when there is no basis; leave the count at 0 and briefly state the basis for each non-zero quantity in the step note or submission summary. This project has no registered AI "
            "provider, so leave steps[].provider_id empty.\n"
            "Laying the steps out is delegated to you — expand them from the types and "
            "quantities above."
        ),
        "default_provider_rule": (
            "The Execution provider is the provider running this mention right now, not a "
            "step-assignment candidate — write only values listed under Candidate providers "
            "into steps[].provider_id and defaults.provider_id."
        ),
        "note_rule": (
            "The Delivery note above is an input requirement to consult while writing the work "
            "plan. Read it together with the reference documents and author new text for "
            "defaults.note (the instruction common to every step) and each step's steps[].note. "
            "When it reads (none), there is no delivery note to consult -- author the common "
            "note from the scope and reference documents alone."
        ),
    },
    "ja": {
        "header": "作業計画を任せる範囲",
        "lead": "以下の範囲は人が画面で選んだものです。この範囲どおりに作業計画を作成してください。",
        "quantities": "枚数を数えるタイプ",
        # の tail 文言が workflow_type_counts の
        # 提示値を優先根拠にせよと言いながら、その値自体を示していなかった間隙を埋める。
        "type_counts": "提示された workflow_type_counts",
        # 画面で選んだ今回実行のプロバイダー。候補複数選択
        # (providers)とは別の値。
        "default_provider": "実行プロバイダー",
        "providers": "候補プロバイダー",
        "note": "伝達メモ",
        "none": "(なし)",
        "tail": (
            "選択されたタイプは数量を決めてもよい範囲であり、数量 1 を意味しません。まず Reference documents の親 R/B と選択文書の本文を読み、documents/group_list と提示されたワークフローシーケンスを確認してください。明示された成果物数と独立した作業単位をタイプ別数量に換算し、workflow_type_counts の提示値があれば優先根拠として使用してください。使用しないタイプは counted_types と quantities に残して count 0 とし、steps には展開しないでください。根拠がない数量を 1 と推測せず 0 のままにし、0 より大きい各数量の根拠を step note または提出要約に短く記してください。候補にないプロバイダーを "
            "steps[].provider_id に書かないでください。\n"
            "段階の割り当てはあなたに任せます — 上のタイプと数量どおりに展開してください。"
        ),
        "tail_no_providers": (
            "選択されたタイプは数量を決めてもよい範囲であり、数量 1 を意味しません。まず Reference documents の親 R/B と選択文書の本文を読み、documents/group_list と提示されたワークフローシーケンスを確認してください。明示された成果物数と独立した作業単位をタイプ別数量に換算し、workflow_type_counts の提示値があれば優先根拠として使用してください。使用しないタイプは counted_types と quantities に残して count 0 とし、steps には展開しないでください。根拠がない数量を 1 と推測せず 0 のままにし、0 より大きい各数量の根拠を step note または提出要約に短く記してください。このプロジェクトには登録済みの AI "
            "プロバイダーがないため、steps[].provider_id は空欄にしてください。\n"
            "段階の割り当てはあなたに任せます — 上のタイプと数量どおりに展開してください。"
        ),
        "default_provider_rule": (
            "「実行プロバイダー」はこのメモを受け取って今実行しているプロバイダーであり、"
            "段階割り当ての候補ではありません — steps[].provider_id と defaults.provider_id "
            "には上の「候補プロバイダー」にある値だけを書いてください。"
        ),
        "note_rule": (
            "上の「伝達メモ」は作業計画を書く際に参考にする入力要件です。参照文書と合わせて読み、"
            "全ての段階に共通で付く defaults.note と各段階の steps[].note を新しく書いてください。"
            "(なし)の場合は参考にする伝達メモがないという意味なので、範囲と参照文書だけで共通メモを"
            "書いてください。"
        ),
    },
}


def _work_plan_scope_lines(value) -> list:
    """Accept only a list/tuple of non-blank strings — anything else is an empty scope."""
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _work_plan_provider_names(project_id: str) -> dict:
    """provider_id → display name. A failed lookup degrades to the bare id, never to a 500."""
    try:
        from flowgate.account.settings.ai import service as ai_settings_service

        effective = ai_settings_service.resolve_effective(project_id)
        return {
            str(provider.get("id")): str(provider.get("name") or provider.get("id"))
            for provider in (effective.get("providers") or [])
            if provider.get("id")
        }
    except Exception:  # a provider lookup must never abort mention generation
        logger.warning(
            "work-plan scope: provider display names unavailable for project=%s",
            project_id, exc_info=True,
        )
        return {}


def _work_plan_type_counts(parent_doc_id: str) -> dict:
    """The workflow_type_counts value derived from this group's workflow sequence.

    Computes the very value the tail wording tells the worker to prefer as its basis. An
    unreadable sequence yields an empty dict -- mention generation must not stop over this.
    """
    if not parent_doc_id:
        return {}
    try:
        from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
        from flowgate.flow.workplan.plan import service as work_plan_service

        seq = db_wfseq.get_sequence_by_doc_id(parent_doc_id)
        if seq is None:
            return {}
        items = db_wfseq.get_sequence_items(seq["id"])
        return work_plan_service.workflow_type_counts(items)
    except Exception:  # noqa: BLE001 -- an unreadable sequence must not abort the mention
        logger.warning("work-plan scope: workflow_type_counts unavailable for parent=%s", parent_doc_id, exc_info=True)
        return {}


def _work_plan_scope_section(scope: dict, project_id: str, locale: str, parent_doc_id: str = "") -> str:
    """Render the the plan work-plan-scope section from the screen's scope payload."""
    loc = template_provision.normalize_locale(locale)
    copy = _WORK_PLAN_SCOPE_COPY[loc]
    scope = scope if isinstance(scope, dict) else {}

    type_codes = [code.upper() for code in _work_plan_scope_lines(scope.get("quantity_type_codes"))]
    provider_ids = _work_plan_scope_lines(scope.get("provider_ids"))
    type_counts = _work_plan_type_counts(parent_doc_id)
    type_counts_text = " / ".join(f"{code} {type_counts[code]}" for code in sorted(type_counts))
    # (rejected: "where did the run provider go?"): the run provider picked on the
    # screen. A different value from provider_ids (the candidates), so it gets its own line.
    default_provider_id = str(scope.get("provider_id") or "").strip()

    quantity_text = " / ".join(
        f"{code} {get_type_name(code, loc) or code}" for code in type_codes
    ) or copy["none"]

    def _block(caption: str, items: list) -> str:
        if not items:
            return f"{caption}: {copy['none']}"
        return caption + ":\n" + "\n".join(f"- {item}" for item in items)

    names = _work_plan_provider_names(project_id) if (provider_ids or default_provider_id) else {}
    default_provider_text = (
        f"{default_provider_id} · {names.get(default_provider_id, default_provider_id)}"
        if default_provider_id else copy["none"]
    )
    # with no candidates, "do not write a non-candidate provider" tells the
    # worker nothing. "There are no providers, so leave it empty" is written instead.
    tail = copy["tail"] if provider_ids else copy["tail_no_providers"]
    # the planner note typed on screen. An empty value writes "none", for the
    # same reason the section itself is never dropped. It must be preserved verbatim as the
    # plan's defaults.note — note_rule below carries that order to the worker (comments do not).
    note_text = str(scope.get("note") or "").strip()
    # (review findings 3 and 4): merely writing the value down instructs the
    # worker in nothing. The section carrying the run provider also states that the value is not
    # for step assignment, and every section carries, after the tail, the order to copy the handoff note into defaults.note.
    rules = []
    if default_provider_id:
        rules.append(copy["default_provider_rule"])
    rules.append(copy["note_rule"])
    body = "\n".join([
        copy["lead"],
        "",
        f"{copy['quantities']}: {quantity_text}",
        f"{copy['type_counts']}: {type_counts_text or copy['none']}",
        f"{copy['default_provider']}: {default_provider_text}",
        _block(copy["providers"], [f"{pid} · {names.get(pid, pid)}" for pid in provider_ids]),
        f"{copy['note']}: {note_text or copy['none']}",
        "",
        tail,
        *rules,
    ])
    return _section(copy["header"], body)
