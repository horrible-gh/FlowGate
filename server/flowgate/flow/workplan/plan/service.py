"""Work plan (WP) domain service — the earlier change.

One validator, one writer, two callers. The human API (documents/routers/work_plan.py)
and the AI inbox branch (api/inbox_routes.py) both come through this module, because
makes that the whole point of the design: "the validator and the save service are
the only channel for both the human and the AI path". Two validators would drift within a release.

Contracts implemented here
  * canonical JSON schema, key order, unknown-field policy
  * ``{"code", "message", "errors": [{loc, key, code, msg}]}`` failures
  * create / read / save shapes (the routes only marshal)
  * inbox flavour: same verdicts, inbox's own failure envelope
  * every threshold; this module is the only place they are written
  * quantity → step expansion (the definition of the canonical body)
  * layered validation; a layer with errors never runs the next one

Deliberately NOT here: apply/preview/fill and the applications journal
. Those need the workflow sequence and belong to the next task set.
"""
from __future__ import annotations
from flowgate.ai.prompt import terminal_prompt
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import json
import os
import re
import secrets
import tempfile
import unicodedata
from pathlib import Path
from typing import Any, Iterable, Optional

from flowgate.workspace.document.repository import document_revisions as db_revisions
from flowgate.workspace.document.repository import templates as db_templates
from flowgate.workspace.document.core.constants import (
    STEP_NOTE_MAX_CHARS,
    WORK_PLAN_COUNTABLE_ORDER,
    WORK_PLAN_LOCKED_TYPES,
    WORK_PLAN_PAIR_MAP,
    WORK_PLAN_SHEET_TYPES,
    WORK_PLAN_STEP_TYPES,
    WORK_PLAN_TYPE,
    WORK_PLAN_TYPE_UNITS,
)

# ── the earlier implementation thresholds — single source of truth ───────────────────────────
WP_VERSION_SUPPORTED = 2
COUNT_MIN = 0
COUNT_MAX = 20
STEPS_MAX = 100
# documents.constants is the sole source of truth for the one-line note
# cap. A separate 200 written here grew into three copies with the sequence's and the screen's.
NOTE_MAX_CHARS = STEP_NOTE_MAX_CHARS
PRE_INSTRUCTION_TEXT_MAX_CHARS = 20_000
PROVIDER_CANDIDATES_MAX = 50
ERRORS_REPORTED_MAX = 50

BINDING_ADVISORY = "advisory"
LOCKED_REASON_SERVER_ASSEMBLED = "server_assembled"

# a card's identity survives renumbering and revisions. A set's
# instruction and result share one value; single cards have their own. The ``retired:``
# prefix is reserved for sequence rows whose card no longer exists (O0 backfill), so a live
# card can never carry it and can never be matched to such a row.
CARD_ID_MAX_CHARS = 64
CARD_ID_RESERVED_PREFIX = "retired:"
CARD_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_#.:-]{0,63}$")
# Fields a step may omit. ``card_id`` is optional on the wire: a new card is sent without
# one and the server assigns it (assign_card_ids), and a legacy body without any card_id is
# filled with ``card_id = key`` in memory when read.
OPTIONAL_STEP_FIELDS = frozenset({"card_id", "instruction_mode"})

from flowgate.workspace.document.core.type_code import STEP_KEY_RE as KEY_PATTERN
from flowgate.flow.workplan.plan import card_stages
PROVIDER_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
# note_forbidden_chars: C0 controls plus DEL. Newlines and tabs are
# included on purpose — a one-line note never legitimately holds them, and
# silently replacing them would tell the AI its body was stored verbatim.
CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
# Pre-instructions are multiline: CR/LF and tab are intentional, while the remaining
# C0 controls and DEL are never valid document text.
PRE_INSTRUCTION_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")

PAIR_ROLES = ("instruction", "result", "single")
ORIGINS = ("human", "ai_suggested", "system")

TOP_LEVEL_ORDER = (
    "wp_version",
    "card_stage_model",
    "binding",
    "counted_types",
    "quantities",
    "provider_candidates",
    "defaults",
    "steps",
)
STEP_FIELD_ORDER = (
    "key",
    "card_id",
    "type",
    "ordinal",
    "pair_key",
    "pair_role",
    "provider_id",
    "provider_display_name",
    "note",
    "review_count",
    "reviewer_provider_id",
    "reviewer_provider_display_name",
    "pre_instruction_text",
    "pre_instruction_attachment",
    "locked",
    "locked_reason",
    "origin",
    "instruction_mode",
)
CANDIDATE_FIELD_ORDER = ("provider_id", "display_name", "group_label")
DEFAULTS_FIELD_ORDER = ("provider_id", "note")
PRE_INSTRUCTION_ATTACHMENT_FIELD_ORDER = (
    "doc_id",
    "filename",
    "original_filename",
    "content_sha256",
)

LOCALES = ("ko", "en", "ja")
FALLBACK_LOCALE = "ko"

TITLE_TEMPLATES = {
    "ko": "작업계획 — 설계 {design_sheets}장 · 작업 {work_sets}세트",
    "en": "Work plan — {design_sheets} design sheet(s) · {work_sets} work set(s)",
    "ja": "作業計画 — 設計{design_sheets}枚 · 作業{work_sets}セット",
}
_TITLE_PREFIXES = {
    "ko": "작업계획 — ",
    "en": "Work plan — ",
    "ja": "作業計画 — ",
}

DOCUMENT_FILENAME = "document.json"
HELP_TEMPLATE_PATH = "/help/items/design_template/WP"

# locked_reason has exactly two legal values: unset, or the one reason the server ever
# assigns. A tuple (not a set) so step_contract() can publish it in a stable order.
LOCKED_REASON_VALUES = (None, LOCKED_REASON_SERVER_ASSEMBLED)


def step_contract() -> dict:
    """The canonical steps schema, as data.

    validate() and the design_template/WP help item must never carry two separately
    typed-out copies of the same field list / enums / pair map — that drift is exactly
    what the review reported. Both now read this function instead of restating the values.
    """
    return {
        "step_fields": list(STEP_FIELD_ORDER),
        "pair_roles": list(PAIR_ROLES),
        "origins": list(ORIGINS),
        "locked_reason_values": list(LOCKED_REASON_VALUES),
        "pair_map": dict(WORK_PLAN_PAIR_MAP),
        "single_types": list(WORK_PLAN_SHEET_TYPES),  # legacy v0.1 shape only
        "card_stage_model": {"value": "paired", "design_types": list(card_stages.DESIGN_TYPES),
                             "instruction_type": "DS", "instruction_key": "DS{design_type}#{ordinal}",
                             "roles": ["instruction", "result"], "shared_card_id": True,
                             "result_pre_instruction_types": list(card_stages.DESIGN_TYPES)},
        "locked_types": sorted(WORK_PLAN_LOCKED_TYPES),
        "review_count_choices": list(review_count_choices()),
        "pre_instruction_text_max_chars": PRE_INSTRUCTION_TEXT_MAX_CHARS,
        "pre_instruction_attachment_fields": list(PRE_INSTRUCTION_ATTACHMENT_FIELD_ORDER),
        "optional_step_fields": sorted(OPTIONAL_STEP_FIELDS),
        "card_id_max_chars": CARD_ID_MAX_CHARS,
        "card_id_reserved_prefix": CARD_ID_RESERVED_PREFIX,
    }


# ── Errors ───────────────────────────────────────────────────────────────────

class WorkPlanValidationError(Exception):
    """One or more rule violations. Carries every error, not just the first."""

    def __init__(self, errors: list[dict], *, action: str = "save"):
        self.errors = errors
        self.action = action
        super().__init__(f"{len(errors)} work plan validation error(s)")


class WorkPlanUnreadable(Exception):
    """The stored body cannot be opened as a table (P0009 §4.5)."""

    def __init__(self, reason: str, detail: str = "", raw: Optional[str] = None):
        self.reason = reason
        self.detail = detail
        self.raw = raw
        super().__init__(f"{reason}: {detail}")


class RevisionSnapshotError(RuntimeError):
    """A revision snapshot is missing, unsafe, corrupt, or ambiguous."""


# ── Copy (message/msg follow the request locale) ─────────────────

_ERROR_COPY: dict[str, dict[str, str]] = {
    "json_parse_failed": {
        "ko": "작업계획 본문이 JSON 객체가 아닙니다.",
        "en": "The work plan body is not a JSON object.",
        "ja": "作業計画の本文が JSON オブジェクトではありません。",
    },
    "wp_version_invalid": {
        "ko": "wp_version 은 정수여야 합니다.",
        "en": "wp_version must be an integer.",
        "ja": "wp_version は整数でなければなりません。",
    },
    "wp_version_unsupported": {
        "ko": "wp_version={value} 는 이 서버가 읽을 수 없습니다.",
        "en": "wp_version={value} cannot be read by this server.",
        "ja": "wp_version={value} はこのサーバーでは読めません。",
    },
    "missing_field": {
        "ko": "필수 항목 {field} 가 없습니다.",
        "en": "Required field {field} is missing.",
        "ja": "必須項目 {field} がありません。",
    },
    "type_invalid": {
        "ko": "{field} 의 형이 올바르지 않습니다.",
        "en": "{field} has the wrong type.",
        "ja": "{field} の型が正しくありません。",
    },
    "unknown_field": {
        "ko": "모르는 항목 {field} 입니다. 실험용 항목은 x_ 로 시작해야 보존됩니다.",
        "en": "Unknown field {field}. Experimental fields must start with x_ to be preserved.",
        "ja": "未知の項目 {field} です。実験用の項目は x_ で始めてください。",
    },
    "enum_not_allowed": {
        "ko": "{field} 에 쓸 수 없는 값입니다.",
        "en": "{field} has a value that is not allowed.",
        "ja": "{field} に使用できない値です。",
    },
    "binding_not_allowed": {
        "ko": "binding 은 항상 advisory 여야 합니다. 작업계획은 실행을 강제하지 않습니다.",
        "en": "binding must always be advisory. A work plan never forces execution.",
        "ja": "binding は常に advisory でなければなりません。作業計画は実行を強制しません。",
    },
    "empty_selection": {
        "ko": "{what} 을 하나 이상 체크해 주세요.",
        "en": "Check at least one {what}.",
        "ja": "{what} を一つ以上チェックしてください。",
    },
    "unknown_type_code": {
        "ko": "{code} 는 수량을 셀 수 있는 타입이 아닙니다.",
        "en": "{code} is not a countable document type.",
        "ja": "{code} は数量を数えられるタイプではありません。",
    },
    "duplicate_type": {
        "ko": "타입 {code} 가 두 번 나옵니다.",
        "en": "Type {code} appears twice.",
        "ja": "タイプ {code} が二回出てきます。",
    },
    "quantities_key_mismatch": {
        "ko": "quantities 의 키가 counted_types 와 다릅니다.",
        "en": "The keys of quantities differ from counted_types.",
        "ja": "quantities のキーが counted_types と異なります。",
    },
    "unit_mismatch": {
        "ko": "{code} 의 단위는 {expected} 입니다.",
        "en": "The unit of {code} is {expected}.",
        "ja": "{code} の単位は {expected} です。",
    },
    "count_not_integer": {
        "ko": "수량은 정수여야 합니다.",
        "en": "The count must be an integer.",
        "ja": "数量は整数でなければなりません。",
    },
    "count_out_of_range": {
        "ko": "수량은 {min} 이상 {max} 이하여야 합니다.",
        "en": "The count must be between {min} and {max}.",
        "ja": "数量は {min} 以上 {max} 以下でなければなりません。",
    },
    "key_format_invalid": {
        "ko": "논리 키는 <타입코드>#<회차> 서식이어야 합니다. 받은 값: {value}",
        "en": "A step key must look like <TYPE>#<ordinal>. Received: {value}",
        "ja": "論理キーは <タイプコード>#<回次> の書式です。受け取った値: {value}",
    },
    "duplicate_key": {
        "ko": "논리 키 {value} 가 두 번 나옵니다.",
        "en": "Step key {value} appears twice.",
        "ja": "論理キー {value} が二回出てきます。",
    },
    "steps_quantity_mismatch": {
        "ko": "steps 가 quantities 에서 펼쳐지는 단계 목록과 다릅니다.",
        "en": "steps does not match the list expanded from quantities.",
        "ja": "steps が quantities から展開される段階リストと異なります。",
    },
    "steps_too_many": {
        "ko": "단계는 최대 {max} 개까지입니다.",
        "en": "A work plan may hold at most {max} steps.",
        "ja": "段階は最大 {max} 個までです。",
    },
    "step_shape_mismatch": {
        "ko": "이 단계의 type·ordinal·pair_key·pair_role 이 논리 키와 맞지 않습니다.",
        "en": "This step's type/ordinal/pair_key/pair_role do not match its key.",
        "ja": "この段階の type・ordinal・pair_key・pair_role がキーと一致しません。",
    },
    # mixed-mode structure rules and card identity.
    "pair_not_adjacent": {
        "ko": "세트의 지시 단계 바로 다음에는 그 결과 단계가 와야 하며, 결과 단계는 단독으로 둘 수 없습니다.",
        "en": "A set's instruction step must be immediately followed by its result step, and a result step cannot stand alone.",
        "ja": "セットの指示段階の直後にはその結果段階が来なければならず、結果段階を単独で置くことはできません。",
    },
    "ordinal_order_invalid": {
        "ko": "같은 타입 안에서는 회차가 등장 순서대로 1부터 이어져야 합니다.",
        "en": "Within one type, ordinals must appear in order starting from 1.",
        "ja": "同じタイプ内では回次が出現順に 1 から続かなければなりません。",
    },
    "card_id_invalid": {
        "ko": "card_id 는 {max}자 이내의 영문·숫자·_#.:- 문자열이어야 하며 'retired:' 로 시작할 수 없습니다.",
        "en": "card_id must be at most {max} characters of letters, digits and _#.:-, and cannot start with 'retired:'.",
        "ja": "card_id は {max} 文字以内の英数字・_#.:- の文字列で、'retired:' で始めることはできません。",
    },
    "card_id_duplicate": {
        "ko": "서로 다른 카드가 같은 card_id({value})를 가질 수 없습니다.",
        "en": "Two different cards cannot share card_id {value}.",
        "ja": "異なるカードが同じ card_id({value})を持つことはできません。",
    },
    "card_id_pair_mismatch": {
        "ko": "세트의 지시 단계와 결과 단계는 같은 card_id 를 가져야 합니다.",
        "en": "A set's instruction and result steps must carry the same card_id.",
        "ja": "セットの指示段階と結果段階は同じ card_id を持たなければなりません。",
    },
    "card_id_missing": {
        "ko": "기존 카드의 card_id 가 빠졌습니다. 카드를 옮기거나 다시 번호를 매겨도 card_id 는 그대로 보내야 합니다.",
        "en": "An existing card is missing its card_id. Keep sending a card's card_id unchanged even after moving or renumbering it.",
        "ja": "既存カードの card_id がありません。カードを移動・再採番しても card_id はそのまま送ってください。",
    },
    "card_id_unknown": {
        "ko": "직전 본문에 없는 card_id({value})입니다. 새 카드는 card_id 없이 보내면 서버가 부여합니다.",
        "en": "card_id {value} is not in the previous body. Send a new card without card_id and the server assigns one.",
        "ja": "直前の本文にない card_id({value})です。新しいカードは card_id なしで送るとサーバーが付与します。",
    },
    "card_id_type_changed": {
        "ko": "card_id({value})의 카드 타입을 바꿀 수 없습니다.",
        "en": "The card type of card_id {value} cannot change.",
        "ja": "card_id({value})のカードタイプは変更できません。",
    },
    "instruction_mode_started": {
        "ko": "이미 실행을 시작한 카드(card_id {value})는 지시서 생략 설정을 바꿀 수 없습니다.",
        "en": "The instruction omission of card_id {value} cannot change: the card already started.",
        "ja": "実行を開始したカード(card_id {value})は指示書省略の設定を変更できません。",
    },
    "locked_flag_mismatch": {
        "ko": "잠금 표시가 타입과 다릅니다.",
        "en": "The locked flag does not match the step type.",
        "ja": "ロック表示がタイプと異なります。",
    },
    "provider_not_allowed": {
        "ko": "테스트레포트(TSR)는 서버가 자동 조립하므로 공급자를 지정할 수 없습니다.",
        "en": "TSR is assembled by the server, so it cannot take a provider.",
        "ja": "テストレポート(TSR)はサーバーが自動組立するため提供者を指定できません。",
    },
    "note_not_allowed": {
        "ko": "테스트레포트(TSR)는 서버가 자동 조립하므로 한줄 멘트를 적을 수 없습니다.",
        "en": "TSR is assembled by the server, so it cannot take a note.",
        "ja": "テストレポート(TSR)はサーバーが自動組立するため一行メモを書けません。",
    },
    "origin_not_allowed": {
        "ko": "잠긴 단계의 origin 은 system 이어야 합니다.",
        "en": "A locked step must have origin=system.",
        "ja": "ロックされた段階の origin は system でなければなりません。",
    },
    # the code name stays (screens and tests pin this code) but the wording states
    # the new rule — a candidate, or any provider registered in this project, may be chosen.
    "provider_not_candidate": {
        "ko": "{value} 는 이 작업계획의 공급자 후보도 아니고 이 프로젝트에 등록된 공급자도 아닙니다.",
        "en": "{value} is neither one of this work plan's provider candidates nor a provider registered in this project.",
        "ja": "{value} はこの作業計画の提供者候補でも、このプロジェクトに登録された提供者でもありません。",
    },
    "provider_id_format_invalid": {
        "ko": "공급자 식별자 서식이 올바르지 않습니다: {value}",
        "en": "Malformed provider id: {value}",
        "ja": "提供者識別子の書式が正しくありません: {value}",
    },
    "duplicate_provider_candidate": {
        "ko": "공급자 {value} 가 후보 목록에 두 번 있습니다.",
        "en": "Provider {value} appears twice in the candidate list.",
        "ja": "提供者 {value} が候補リストに二回あります。",
    },
    "provider_candidates_too_many": {
        "ko": "공급자 후보는 최대 {max} 개까지입니다.",
        "en": "At most {max} provider candidates are allowed.",
        "ja": "提供者候補は最大 {max} 個までです。",
    },
    "note_too_long": {
        "ko": "한줄 멘트는 {max} 자까지입니다.",
        "en": "A note may be at most {max} characters.",
        "ja": "一行メモは {max} 文字までです。",
    },
    "note_has_control_char": {
        "ko": "한줄 멘트에 개행·탭 같은 제어문자를 쓸 수 없습니다.",
        "en": "A note cannot contain control characters such as newline or tab.",
        "ja": "一行メモに改行・タブなどの制御文字は使えません。",
    },
    "provider_display_name_without_provider_id": {
        "ko": "provider_id 가 비어 있으면 provider_display_name 도 null 이어야 합니다.",
        "en": "provider_display_name must be null whenever provider_id is null.",
        "ja": "provider_id が空なら provider_display_name も null でなければなりません。",
    },
    "type_retired": {
        "ko": "{code} 카드는 더 이상 만들 수 없습니다(TR2 반영 제안은 은퇴했고 기존 TR2는 열람만 됩니다). 수량을 0으로 두십시오.",
        "en": "{code} cards can no longer be created (TR2 apply proposals are retired; existing TR2 documents are read-only). Keep the count at 0.",
        "ja": "{code} カードはもう作成できません(TR2 反映提案は廃止され、既存の TR2 は閲覧のみです)。数量を 0 にしてください。",
    },
    "review_count_invalid": {
        "ko": "검수 횟수가 현재 허용 목록에 없습니다.",
        "en": "The review count is not in the current allowed choices.",
        "ja": "レビュー回数は現在の許可リストにありません。",
    },
    "reviewer_not_allowed": {
        "ko": "검수 안 함 또는 서버 조립 단계에는 검수 담당을 지정할 수 없습니다.",
        "en": "A reviewer is not allowed when review is disabled or the step is server-assembled.",
        "ja": "レビューなし、またはサーバー組立段階にはレビュー担当を指定できません。",
    },
    "reviewer_provider_unavailable": {
        "ko": "검수 담당 provider가 현재 프로젝트에서 활성 상태가 아닙니다.",
        "en": "The reviewer provider is not currently enabled for this project.",
        "ja": "レビュー担当 provider は現在このプロジェクトで有効ではありません。",
    },
    "reviewer_display_name_without_provider_id": {
        "ko": "reviewer_provider_id가 비어 있으면 표시명도 null이어야 합니다.",
        "en": "The reviewer display name must be null when reviewer_provider_id is null.",
        "ja": "reviewer_provider_id が空なら表示名も null でなければなりません。",
    },
    "pre_instruction_too_long": {
        "ko": "사전지시 본문은 {max}자까지입니다.",
        "en": "Pre-instruction text may be at most {max} characters.",
        "ja": "事前指示本文は {max} 文字までです。",
    },
    "pre_instruction_control_char": {
        "ko": "사전지시 본문에 허용되지 않는 제어문자가 있습니다.",
        "en": "Pre-instruction text contains a forbidden control character.",
        "ja": "事前指示本文に許可されていない制御文字があります。",
    },
    "pre_instruction_not_allowed": {
        "ko": "결과 또는 서버 조립 단계에는 사전지시를 넣을 수 없습니다.",
        "en": "Pre-instructions are not allowed on result or server-assembled steps.",
        "ja": "結果またはサーバー組立段階には事前指示を設定できません。",
    },
    "pre_instruction_attachment_digest_invalid": {
        "ko": "첨부 SHA-256은 소문자 64자리 16진수여야 합니다.",
        "en": "The attachment SHA-256 must be 64 lowercase hexadecimal characters.",
        "ja": "添付 SHA-256 は小文字64桁の16進数でなければなりません。",
    },
    "pre_instruction_attachment_ai_forbidden": {
        "ko": "AI 작성 경로에서는 사전지시 첨부 참조를 만들 수 없습니다.",
        "en": "AI-authored work plans cannot create pre-instruction attachment references.",
        "ja": "AI作成経路では事前指示添付参照を作成できません。",
    },
    "pre_instruction_attachment_doc_mismatch": {
        "ko": "첨부 참조가 현재 작업계획 문서를 가리키지 않습니다.",
        "en": "The attachment reference does not belong to this work plan.",
        "ja": "添付参照が現在の作業計画文書を指していません。",
    },
    "pre_instruction_attachment_reserved_name_required": {
        "ko": "사전지시 첨부는 서버가 만든 예약 이름이어야 합니다.",
        "en": "A pre-instruction attachment must use a server-generated reserved name.",
        "ja": "事前指示添付はサーバー生成の予約名でなければなりません。",
    },
    "pre_instruction_attachment_registry_missing": {
        "ko": "사전지시 첨부 registry 행이 없습니다.",
        "en": "The pre-instruction attachment registry row is missing.",
        "ja": "事前指示添付の registry 行がありません。",
    },
    "pre_instruction_attachment_file_missing": {
        "ko": "사전지시 첨부 파일이 없습니다.",
        "en": "The pre-instruction attachment file is missing.",
        "ja": "事前指示添付ファイルがありません。",
    },
    "pre_instruction_attachment_original_name_mismatch": {
        "ko": "사전지시 첨부의 원래 파일명이 registry와 다릅니다.",
        "en": "The attachment original filename differs from the registry.",
        "ja": "添付の元ファイル名が registry と異なります。",
    },
    "pre_instruction_attachment_digest_mismatch": {
        "ko": "사전지시 첨부의 내용 지문이 다릅니다.",
        "en": "The pre-instruction attachment content digest does not match.",
        "ja": "事前指示添付の内容ダイジェストが一致しません。",
    },
    "pre_instruction_attachment_outside_storage": {
        "ko": "사전지시 첨부 경로가 저장소 경계를 벗어납니다.",
        "en": "The pre-instruction attachment path is outside the storage boundary.",
        "ja": "事前指示添付パスが保存領域の境界外です。",
    },
}

_HEADLINE = {
    "save": {
        "ko": "작업계획을 저장하지 못했습니다. {n}개 항목이 규칙에 맞지 않습니다.",
        "en": "The work plan was not saved. {n} item(s) break the rules.",
        "ja": "作業計画を保存できませんでした。{n}件の項目が規則に合いません。",
    },
    "create": {
        "ko": "작업계획을 만들지 못했습니다. {n}개 항목이 규칙에 맞지 않습니다.",
        "en": "The work plan was not created. {n} item(s) break the rules.",
        "ja": "作業計画を作成できませんでした。{n}件の項目が規則に合いません。",
    },
}

_EMPTY_SELECTION_WHAT = {
    "counted_types": {
        "ko": "수량을 확인할 타입", "en": "document type to count", "ja": "数量を確認するタイプ",
    },
    "provider_candidates": {
        "ko": "투입할 공급자", "en": "provider to use", "ja": "投入する提供者",
    },
}

_INBOX_PREFIX = {
    "ko": "작업계획을 저장할 수 없습니다.",
    "en": "The work plan cannot be saved.",
    "ja": "作業計画を保存できません。",
}

_INBOX_NOT_JSON = {
    "ko": ("작업계획(WP)의 본문은 JSON 이어야 합니다. Markdown 표로 보낼 수 없습니다. "
           "{where} 서식은 도움말 항목 design_template/WP 를 보세요."),
    "en": ("The body of a work plan (WP) must be JSON, not Markdown. "
           "{where} See the help item design_template/WP for the format."),
    "ja": ("作業計画(WP)の本文は JSON でなければなりません。Markdown の表では送れません。"
           "{where} 書式はヘルプ項目 design_template/WP を参照してください。"),
}

_INBOX_NOT_JSON_WHERE = {
    "ko": "{line}행 {col}열에서 '{{' 가 아닌 '{char}' 을 만났습니다.",
    "en": "At line {line}, column {col} the parser found '{char}' instead of '{{'.",
    "ja": "{line}行{col}列で '{{' ではなく '{char}' に出会いました。",
}


def normalize_locale(value: Optional[str]) -> str:
    raw = (value or "").strip().lower()
    if not raw:
        return FALLBACK_LOCALE
    head = raw.split(",")[0].split("-")[0].split("_")[0]
    return head if head in LOCALES else FALLBACK_LOCALE


def _meta_object(value: object) -> dict:
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return {}
        if isinstance(parsed, dict):
            return parsed
    return {}


def resolve_title_locale(
    meta: object = None,
    *,
    current_title: Optional[str] = None,
    creation_locale: Optional[str] = None,
) -> str:
    """Return the immutable title locale for a work-plan document.

    New documents freeze their normalized creation locale. Legacy rows first infer one
    of the server-owned title prefixes, then deterministically fall back to Korean.
    """
    work_plan_meta = _meta_object(meta).get("work_plan") or {}
    stored = work_plan_meta.get("title_locale") if isinstance(work_plan_meta, dict) else None
    if stored in LOCALES:
        return stored
    if creation_locale is not None:
        return normalize_locale(creation_locale)
    title = str(current_title or "")
    for locale, prefix in _TITLE_PREFIXES.items():
        if title.startswith(prefix):
            return locale
    return FALLBACK_LOCALE


def metadata_with_title_locale(meta: object, locale: str) -> dict:
    result = _meta_object(meta)
    work_plan_meta = result.get("work_plan")
    if not isinstance(work_plan_meta, dict):
        work_plan_meta = {}
    else:
        work_plan_meta = dict(work_plan_meta)
    work_plan_meta["title_locale"] = normalize_locale(locale)
    result["work_plan"] = work_plan_meta
    return result


def _copy(table: dict, locale: str, key: str) -> str:
    entry = table.get(key) or {}
    return entry.get(locale) or entry.get(FALLBACK_LOCALE) or key


def _error(code: str, loc: str, key: Optional[str] = None, /, **params) -> dict:
    # Positional-only: messages such as unknown_type_code/unit_mismatch take a ``code`` param (the
    # document type), which must land in ``params`` rather than collide with the error code.
    return {"loc": loc, "key": key, "code": code, "params": params}


def _is_retired_type(code: Any) -> bool:
    """F99-5: a T2 (→ TR2) card is retired; see ``delivery.report.tr2.retirement``."""
    from flowgate.delivery.report.tr2 import retirement  # noqa: PLC0415
    return retirement.is_retired_type(code)


def empty_selection_error(field: str) -> dict:
    """"Nothing was chosen at all" for a create request that skipped the dialog."""
    return _error("empty_selection", field, what_key=field)


def render_errors(errors: list[dict], locale: str) -> list[dict]:
    """Attach the localized ``msg`` and keep the substituted ``params`` alongside it.

    ``params`` is kept locale-independent: a ``what_key`` (see ``_EMPTY_SELECTION_WHAT``)
    is carried through as-is rather than resolved to a word in this request's locale, so a
    client can re-render the same error under a *different* locale from ``code``+``params``
    alone, without a new request. Only ``msg`` (this request's locale) resolves it.
    """
    locale = normalize_locale(locale)
    rendered = []
    for err in errors[:ERRORS_REPORTED_MAX]:
        template = _copy(_ERROR_COPY, locale, err["code"])
        params = dict(err.get("params") or {})
        # The "please tick one" phrasing needs a localized noun, so the error carries the noun's key
        # rather than a pre-rendered word — the error is built before the locale is known.
        format_params = dict(params)
        what_key = params.get("what_key")
        if what_key:
            format_params["what"] = _copy(_EMPTY_SELECTION_WHAT, locale, what_key)
        try:
            msg = template.format(**format_params)
        except (KeyError, IndexError, ValueError):
            msg = template
        rendered.append({
            "loc": err.get("loc", ""),
            "key": err.get("key"),
            "code": err["code"],
            "params": params,
            "msg": msg,
        })
    return rendered


def error_response(exc: WorkPlanValidationError, locale: str) -> dict:
    """body for the human routes."""
    locale = normalize_locale(locale)
    rendered = render_errors(exc.errors, locale)
    payload = {
        "code": "wp_validation_failed",
        "message": _copy(_HEADLINE, locale, exc.action).format(n=len(exc.errors)),
        "errors": rendered,
    }
    if len(exc.errors) > ERRORS_REPORTED_MAX:
        payload["error_total"] = len(exc.errors)
    return payload


def inbox_error_message(exc: WorkPlanValidationError, locale: str) -> str:
    """the same verdicts, flattened into the inbox's one-line envelope."""
    locale = normalize_locale(locale)
    parts = []
    for index, err in enumerate(render_errors(exc.errors, locale), start=1):
        where = err["loc"] or "body"
        if err.get("key"):
            where = f"{where} ({err['key']})"
        parts.append(f"({index}) {where}: {err['msg']}")
    prefix = _INBOX_PREFIX.get(locale, _INBOX_PREFIX[FALLBACK_LOCALE])
    return " ".join([prefix] + parts)


def inbox_not_json_message(raw: str, exc: Optional[Exception], locale: str) -> str:
    """say where it broke, so an unattended worker can fix it."""
    locale = normalize_locale(locale)
    where = ""
    line = getattr(exc, "lineno", None)
    col = getattr(exc, "colno", None)
    if line and col:
        lines = (raw or "").splitlines() or [""]
        text = lines[line - 1] if 0 < line <= len(lines) else ""
        char = text[col - 1] if 0 < col <= len(text) else ""
        if char:
            where = _INBOX_NOT_JSON_WHERE.get(
                locale, _INBOX_NOT_JSON_WHERE[FALLBACK_LOCALE]
            ).format(line=line, col=col, char=char)
    template = _INBOX_NOT_JSON.get(locale, _INBOX_NOT_JSON[FALLBACK_LOCALE])
    return template.format(where=(where + " ") if where else "").strip()


# ── Type registry (decision 2: order comes from the table) ────────

def _best_rows_by_code(rows: Iterable[dict]) -> dict[str, dict]:
    """One row per countable code within a single project/global scope.

    'L' exists twice (design "logic" / general "log"). Only the design one is a
    countable design sheet; the series filter below drops the log row, and this guard
    also covers a future duplicate design/instruction row sharing a code.
    """
    best: dict[str, dict] = {}
    for row in rows:
        code = str(row.get("type_code") or "").upper()
        if code not in WORK_PLAN_TYPE_UNITS:
            continue
        series = str(row.get("series") or "")
        if series not in ("design", "instruction"):
            continue
        if code in best and best[code].get("series") == "design":
            continue
        best[code] = row
    return best


def list_countable_types(project_id: Optional[str] = None, locale: str = "ko") -> list[dict]:
    """Countable types in the order a work plan lists them.

    The set of countable codes and their units are facts about the workflow and live
    in documents.constants; the ORDER is read from document_types so that adding a
    design type does not require editing this file (decision 2).

    Ordering rule: sheets before sets; within sheets the design *instruction* (DS)
    leads the design series; within each group, the table's own sort_order decides.
    That reproduces DS · D · P · L · DB · N · T · TS from the current table without
    naming any of them here.

    project_id is no longer discarded. A project row overrides the global
    row for the same code (display name, sort_order, active flag) — including turning it
    off: an inactive project override drops the code from the registry rather than
    falling back to the still-active global row. A code that is merely missing or
    inactive after a successful DB read stays out of the registry; the
    WORK_PLAN_COUNTABLE_ORDER fallback below only fires when the DB read itself failed,
    so a plan can still be opened and read.
    """
    db_ok = True
    try:
        rows = db_templates.list_document_types(project_id=project_id, locale=locale)
    except Exception:  # noqa: BLE001 — a registry outage must not crash the reader
        rows = []
        db_ok = False

    global_best = _best_rows_by_code(row for row in rows if row.get("project_id") is None)
    project_best = (
        _best_rows_by_code(row for row in rows if row.get("project_id") is not None)
        if project_id else {}
    )

    by_code: dict[str, dict] = {}
    for code in set(global_best) | set(project_best):
        row = project_best.get(code) or global_best[code]
        if not row.get("is_active", 1):
            continue
        by_code[code] = {
            "code": code,
            "name": row.get("type_name") or code,
            "series": str(row.get("series") or ""),
            "sort_order": row.get("sort_order") or 0,
        }

    entries = list(by_code.values())
    if not db_ok:
        for code in WORK_PLAN_COUNTABLE_ORDER:
            if code not in by_code:
                entries.append({
                    "code": code,
                    "name": code,
                    "series": "design" if code in WORK_PLAN_SHEET_TYPES else "instruction",
                    "sort_order": WORK_PLAN_COUNTABLE_ORDER.index(code),
                })

    def _rank(entry: dict) -> tuple:
        unit = WORK_PLAN_TYPE_UNITS[entry["code"]]
        return (
            0 if unit == "sheet" else 1,
            0 if entry["series"] == "instruction" and unit == "sheet" else 1,
            entry["sort_order"],
            entry["code"],
        )

    ordered = sorted(entries, key=_rank)
    result = []
    for entry in ordered:
        code = entry["code"]
        item = {
            "code": code,
            "name": entry["name"],
            "series": entry["series"],
            "unit": WORK_PLAN_TYPE_UNITS[code],
            "countable": True,
        }
        pair = WORK_PLAN_PAIR_MAP.get(code)
        if pair:
            item["pair_code"] = pair
            item["pair_name"] = _type_name(rows, pair, locale, project_id) or pair
        result.append(item)
    return result


def _type_name(
    rows: Iterable[dict], code: str, locale: str, project_id: Optional[str] = None,
) -> Optional[str]:
    project_match: Optional[str] = None
    global_match: Optional[str] = None
    for row in rows:
        if str(row.get("type_code") or "").upper() != code:
            continue
        if project_id and row.get("project_id") == project_id:
            project_match = row.get("type_name")
        elif row.get("project_id") is None:
            global_match = row.get("type_name")
    return project_match or global_match


def annotate_types(rows: list[dict]) -> list[dict]:
    """Add ``unit``/``countable``/``pair_code`` to a document-type list response.

    without this the create dialog would have to hardcode the type codes
    and would need editing every time a type is added. Purely additive — existing
    keys are untouched.
    """
    names = {
        str(row.get("type_code") or "").upper(): row.get("type_name")
        for row in rows
        if row.get("type_name")
    }
    annotated = []
    for row in rows:
        item = dict(row)
        code = str(row.get("type_code") or "").upper()
        series = str(row.get("series") or "")
        countable = code in WORK_PLAN_TYPE_UNITS and series in ("design", "instruction")
        item["countable"] = countable
        item["unit"] = WORK_PLAN_TYPE_UNITS[code] if countable else None
        pair = WORK_PLAN_PAIR_MAP.get(code) if countable else None
        if pair:
            item["pair_code"] = pair
            # : the create dialog shows the pair's name too ("3 sets of work
            # instructions, work reports included"). It reuses names from the same response, so
            # the locale matches automatically, and when the pair type is absent from the list no
            # entry is built — better absent than showing a type code dressed up as a name.
            pair_name = names.get(pair)
            if pair_name:
                item["pair_name"] = pair_name
        annotated.append(item)
    return annotated


def _order_codes(project_id: Optional[str] = None) -> list[str]:
    return [entry["code"] for entry in list_countable_types(project_id)]


def type_order(counted_types: Iterable[str], project_id: Optional[str] = None) -> list[str]:
    """type_order: registry order first, then anything else by code.

    a stored plan can carry a code the active registry no longer lists (a
    since-deactivated project override, say). That code still needs a deterministic
    slot so read/save order never wobbles — WORK_PLAN_COUNTABLE_ORDER is the fallback
    rank, the same table list_countable_types falls back to on a DB outage.
    """
    wanted = list(counted_types)
    ordered = [code for code in _order_codes(project_id) if code in wanted]
    remainder = sorted(
        set(wanted) - set(ordered),
        key=lambda code: (
            WORK_PLAN_COUNTABLE_ORDER.index(code) if code in WORK_PLAN_COUNTABLE_ORDER
            else len(WORK_PLAN_COUNTABLE_ORDER),
            code,
        ),
    )
    return ordered + remainder


# ── Expansion ───────────────────────────────────────────────────

def make_key(type_code: str, ordinal: int) -> str:
    return f"{type_code}#{ordinal}"


def legacy_card_id(key: str, pair_key: Optional[str], pair_role: Optional[str]) -> str:
    """The card id a body without stored card ids implies: the instruction/single key.

    this value tells cards apart *inside one body* only. It does not
    claim that the same key in another revision is the same card (§3.8) — linking across
    revisions is O0's continuity check, not this function.
    """
    if pair_role == "result" and pair_key:
        return pair_key
    return key


def make_step(
    type_code: str,
    ordinal: int,
    pair_key: Optional[str],
    pair_role: str,
    card_id: Optional[str] = None,
) -> dict:
    locked = type_code in WORK_PLAN_LOCKED_TYPES
    key = make_key(type_code, ordinal)
    return {
        "key": key,
        # a freshly expanded body is deterministic — card_id = the card's key.
        "card_id": card_id or legacy_card_id(key, pair_key, pair_role),
        "type": type_code,
        "ordinal": ordinal,
        "pair_key": pair_key,
        "pair_role": pair_role,
        "provider_id": None,
        "provider_display_name": None,
        "note": None,
        "review_count": 0,
        "reviewer_provider_id": None,
        "reviewer_provider_display_name": None,
        "pre_instruction_text": None,
        "pre_instruction_attachment": None,
        "locked": locked,
        "locked_reason": LOCKED_REASON_SERVER_ASSEMBLED if locked else None,
        "origin": "system" if locked else "human",
    }


def expand_steps(
    counted_types: Iterable[str],
    quantities: dict,
    project_id: Optional[str] = None,
) -> list[dict]:
    steps: list[dict] = []
    for code in type_order(counted_types, project_id):
        quantity = quantities.get(code) or {}
        count = quantity.get("count")
        if not isinstance(count, int) or isinstance(count, bool) or count <= 0:
            continue
        if WORK_PLAN_TYPE_UNITS.get(code) == "set":
            result_code = WORK_PLAN_PAIR_MAP[code]
            for ordinal in range(1, count + 1):
                steps.append(make_step(code, ordinal, make_key(result_code, ordinal), "instruction"))
                steps.append(make_step(result_code, ordinal, make_key(code, ordinal), "result"))
        else:
            for ordinal in range(1, count + 1):
                steps.append(make_step(code, ordinal, None, "single"))
    return steps


def initial_body(
    counted_types: list[str],
    provider_candidates: list[dict],
    project_id: Optional[str] = None,
    *,
    quantities: Optional[dict[str, int]] = None,
    defaults: Optional[dict] = None,
    type_providers: Optional[dict[str, str]] = None,
) -> dict:
    """Build a creation-time plan. Types absent from ``quantities`` fall back to count 0
    — never guessed as 1. Callers that have a
    workflow_type_counts-derived value should merge it into ``quantities`` themselves
    before calling this, so an explicit request value still wins over the derivation.
    """
    ordered = type_order(counted_types, project_id)
    requested_quantities = quantities or {}
    canonical_quantities = {
        code: {
            "unit": WORK_PLAN_TYPE_UNITS.get(code, "sheet"),
            "count": requested_quantities.get(code, 0),
        }
        for code in ordered
    }
    requested_defaults = defaults or {}
    canonical_defaults = {
        "provider_id": requested_defaults.get("provider_id"),
        "note": requested_defaults.get("note", ""),
    }
    assignments = type_providers or {}
    provider_by_type: dict[str, Optional[str]] = {}
    for code in ordered:
        provider_id = assignments.get(code, canonical_defaults["provider_id"])
        provider_by_type[code] = provider_id
        if WORK_PLAN_TYPE_UNITS.get(code) == "set":
            paired = WORK_PLAN_PAIR_MAP.get(code)
            if paired:
                provider_by_type[paired] = provider_id

    display_names = {
        candidate.get("provider_id"): candidate.get("display_name")
        for candidate in provider_candidates
    }
    steps = expand_steps(ordered, canonical_quantities, project_id)
    for step in steps:
        if step.get("locked"):
            continue
        provider_id = provider_by_type.get(step.get("type"))
        step["provider_id"] = provider_id
        step["provider_display_name"] = display_names.get(provider_id) if provider_id else None
        step["origin"] = "human"

    return {
        "wp_version": WP_VERSION_SUPPORTED,
        "binding": BINDING_ADVISORY,
        "counted_types": ordered,
        "quantities": canonical_quantities,
        "provider_candidates": list(provider_candidates),
        "defaults": canonical_defaults,
        "steps": steps,
    }


def empty_recovery_body(project_id: Optional[str] = None) -> dict:
    """A valid but undecided plan, for recovering a work plan whose file is missing.

    Every countable type is on the table at 0 — "the plan exists, nothing is decided
    yet". The alternative (a Markdown stub, which is what generic recovery writes) would
    produce a canonical file the reader cannot open at all, and the alternative of
    guessing counts would put numbers nobody chose in front of a reviewer.
    """
    ordered = [entry["code"] for entry in list_countable_types(project_id)]
    quantities = {
        code: {"unit": WORK_PLAN_TYPE_UNITS.get(code, "sheet"), "count": 0}
        for code in ordered
    }
    return {
        "wp_version": WP_VERSION_SUPPORTED,
        "binding": BINDING_ADVISORY,
        "counted_types": ordered,
        "quantities": quantities,
        "provider_candidates": [],
        "defaults": {"provider_id": None, "note": ""},
        "steps": [],
    }


# ── Plans created outside the create dialog ──────────────
#
# The create dialog is not the only way a work-plan document appears. When the workflow head
# slot is WP, "make an empty document" creates one too, and that path takes only a title and
# writes a Markdown frontmatter skeleton. This module's reader cannot open that file, so
# opening the document shows only a JSON parse error instead of a table — the reported symptom.
#
# That path has no user-chosen quantities or providers. So no numbers are invented; they are
# read from where they are already settled: quantities from this group's workflow sequence
# (the design-document count and work-set count currently held), and providers from the
# project's run chain and per-doc-type assignment table (the very values a continuous run
# would pick for that step). So a freshly opened plan holds "what this group is set to do right now", with no unset cells.

def workflow_type_counts(items: Optional[Iterable[dict]]) -> dict[str, int]:
    """Convert workflow sequence slots into work-plan quantities.

    A paired report slot (NR/TR/TSR) belongs to the same set as its instruction slot. Even
    with only the report slot left and no instruction slot, that set must still count, so the larger of the two is used.
    """
    direct: dict[str, int] = {}
    paired: dict[str, int] = {}
    result_to_instruction = {
        result: instruction for instruction, result in WORK_PLAN_PAIR_MAP.items()
    }
    for item in items or []:
        code = str((item or {}).get("type") or "").strip().upper()
        if code in WORK_PLAN_TYPE_UNITS:
            direct[code] = direct.get(code, 0) + 1
        elif code in result_to_instruction:
            instruction = result_to_instruction[code]
            paired[instruction] = paired.get(instruction, 0) + 1
    return {
        code: min(max(direct.get(code, 0), paired.get(code, 0)), COUNT_MAX)
        for code in set(direct) | set(paired)
    }


def _effective_chain(project_id: Optional[str]) -> dict:
    """The project's run chain; an empty chain when unreadable — plan creation must not die."""
    if not project_id:
        return {}
    try:
        from flowgate.account.settings.ai import service as ai_settings_service

        return ai_settings_service.resolve_effective(project_id) or {}
    except Exception:  # noqa: BLE001 — an unreadable provider list is not a failure here
        return {}


def _registered_providers(project_id: Optional[str]) -> list[dict]:
    """The providers currently registered in this project; an empty list when unreadable."""
    return [
        provider for provider in (_effective_chain(project_id).get("providers") or [])
        if provider.get("id")
    ]


def _registered_provider_ids(project_id: Optional[str]) -> set[str]:
    """("each provider should be changeable from the full provider list").

    What a human may pick by hand is not the provider_candidates frozen into the plan but
    "candidates ∪ providers currently registered in this project". provider_candidates keeps
    only its original role (the AI-delegation range plus a display-name snapshot) — a split of roles, not a removal.

    With an unknown project_id or unreadable settings the set is empty and the rule narrows
    back to the old one (candidates only). Unreadable settings never loosen a save.
    """
    return {str(provider["id"]) for provider in _registered_providers(project_id)}


def _assigned_provider(project_id: Optional[str], type_code: str) -> Optional[str]:
    """The provider the per-doc-type assignment table sets for this type, or None."""
    if not project_id:
        return None
    try:
        from flowgate.account.settings.ai import service as ai_settings_service

        return ai_settings_service.resolve_doctype_provider(project_id, type_code)
    except Exception:  # noqa: BLE001 — degrade to the plan default
        return None


def auto_plan_body(
    project_id: Optional[str] = None,
    workflow_items: Optional[Iterable[dict]] = None,
) -> dict:
    """The first body of a work plan that skipped the create dialog — it opens already filled.

    Quantities come from the workflow sequence; provider candidates, defaults and per-type
    assignments from project settings. Nothing is invented, since no human chose it: a type
    absent from the sequence stays 0 for the editor to raise, and a project with no providers is left unassigned.
    """
    counts = workflow_type_counts(workflow_items)
    ordered = [entry["code"] for entry in list_countable_types(project_id)]
    # F99-5: a retired T2 (→ TR2) slot of the sequence is not carried into a new plan.
    quantities = {code: (0 if _is_retired_type(code) else counts.get(code, 0)) for code in ordered}

    chain = _effective_chain(project_id)
    providers = [p for p in (chain.get("providers") or []) if p.get("id")]
    provider_ids = [p["id"] for p in providers]
    default_provider_id = chain.get("default_provider_id")
    if default_provider_id not in provider_ids:
        default_provider_id = provider_ids[0] if provider_ids else None

    type_providers: dict[str, str] = {}
    for code in ordered:
        if quantities.get(code, 0) <= 0:
            continue
        assigned = _assigned_provider(project_id, code)
        if assigned in provider_ids:
            type_providers[code] = assigned

    body = initial_body(
        ordered,
        snapshot_candidates(provider_ids, providers),
        project_id,
        quantities=quantities,
        defaults={"provider_id": default_provider_id, "note": ""},
        type_providers=type_providers,
    )
    try:
        return validate(body, project_id=project_id, action="create")
    except WorkPlanValidationError:
        # A table with nothing decided beats no plan at all. Not leaving behind an unopenable
        # file is the entire reason this function exists.
        return empty_recovery_body(project_id)


def is_unwritten_plan(raw: Optional[str]) -> bool:
    """Has a plan never been written to this file (empty file / Markdown frontmatter skeleton)?

    Reviving is permitted only here. A file with content that is merely broken is for a human
    to inspect at source, not for the server to overwrite.
    """
    text = (raw or "").strip()
    if not text:
        return True
    if not text.startswith("---"):
        return False
    rest = text[3:]
    closing = rest.find("\n---")
    if closing < 0:
        return False
    return rest[closing + 4:].strip() == ""


# ── Validation ──────────────────────────────────────────────────

def review_count_choices() -> tuple[int, ...]:
    """Current selectable review counts, in the UI/API display order."""

    from flowgate.ai.providers import execution_policy as ai_execution_policy_service

    values = ai_execution_policy_service.repeat_count_choices(allow_zero=True)
    return tuple(value for value in values if value != -1) + ((-1,) if -1 in values else ())


def review_count_absolute_max() -> int:
    from flowgate.ai.providers import execution_policy as ai_execution_policy_service

    return ai_execution_policy_service.REPEAT_COUNT_HARD_MAX


def upgrade_v1_to_v2(body: dict) -> dict:
    """Return a non-mutating v2 view of a stored/imported v1 plan."""

    if body.get("wp_version") != 1:
        return body
    upgraded = dict(body)
    upgraded["wp_version"] = 2
    upgraded_steps = []
    for raw_step in body.get("steps") or []:
        if not isinstance(raw_step, dict):
            upgraded_steps.append(raw_step)
            continue
        step = dict(raw_step)
        step.setdefault("review_count", 0)
        step.setdefault("reviewer_provider_id", None)
        step.setdefault("reviewer_provider_display_name", None)
        step.setdefault("pre_instruction_text", None)
        step.setdefault("pre_instruction_attachment", None)
        upgraded_steps.append(step)
    upgraded["steps"] = upgraded_steps
    return upgraded


def _pre_instruction_text_errors(value: Any, loc: str, key: Optional[str]) -> list[dict]:
    if value is None or value == "":
        return []
    if not isinstance(value, str):
        return [_error("type_invalid", loc, key, field=loc)]
    if PRE_INSTRUCTION_CONTROL_CHARS.search(value):
        return [_error("pre_instruction_control_char", loc, key)]
    if len(unicodedata.normalize("NFC", value)) > PRE_INSTRUCTION_TEXT_MAX_CHARS:
        return [_error(
            "pre_instruction_too_long", loc, key, max=PRE_INSTRUCTION_TEXT_MAX_CHARS,
        )]
    return []


def _pre_instruction_attachment_shape_errors(
    value: Any, loc: str, key: Optional[str],
) -> list[dict]:
    if value is None:
        return []
    if not isinstance(value, dict):
        return [_error("type_invalid", loc, key, field=loc)]
    errors = _unknown_fields(value, PRE_INSTRUCTION_ATTACHMENT_FIELD_ORDER, loc)
    for field in PRE_INSTRUCTION_ATTACHMENT_FIELD_ORDER:
        field_loc = f"{loc}.{field}"
        if field not in value:
            errors.append(_error("missing_field", field_loc, key, field=field_loc))
        elif not isinstance(value.get(field), str) or not value.get(field):
            errors.append(_error("type_invalid", field_loc, key, field=field_loc))
    digest = value.get("content_sha256")
    if isinstance(digest, str) and not SHA256_PATTERN.fullmatch(digest):
        errors.append(_error("pre_instruction_attachment_digest_invalid",
                             f"{loc}.content_sha256", key))
    return errors


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _unknown_fields(obj: dict, known: Iterable[str], prefix: str) -> list[dict]:
    known_set = set(known)
    errors = []
    for name in obj:
        if name in known_set or str(name).startswith("x_"):
            continue
        loc = f"{prefix}.{name}" if prefix else str(name)
        errors.append(_error("unknown_field", loc, field=loc))
    return errors


def _note_errors(note: Any, loc: str, key: Optional[str]) -> list[dict]:
    if note is None:
        return []
    if not isinstance(note, str):
        return [_error("type_invalid", loc, key, field=loc)]
    if CONTROL_CHARS.search(note):
        return [_error("note_has_control_char", loc, key)]
    if len(unicodedata.normalize("NFC", note)) > NOTE_MAX_CHARS:
        return [_error("note_too_long", loc, key, max=NOTE_MAX_CHARS)]
    return []


def _check_provider_candidates(candidates: Any) -> list[dict]:
    errors: list[dict] = []
    if not isinstance(candidates, list):
        return [_error("type_invalid", "provider_candidates", field="provider_candidates")]
    if len(candidates) > PROVIDER_CANDIDATES_MAX:
        errors.append(_error("provider_candidates_too_many", "provider_candidates",
                             max=PROVIDER_CANDIDATES_MAX))
    seen: set[str] = set()
    for index, entry in enumerate(candidates):
        loc = f"provider_candidates[{index}]"
        if not isinstance(entry, dict):
            errors.append(_error("type_invalid", loc, field=loc))
            continue
        errors.extend(_unknown_fields(entry, CANDIDATE_FIELD_ORDER, loc))
        provider_id = entry.get("provider_id")
        if not isinstance(provider_id, str) or not PROVIDER_ID_PATTERN.match(provider_id):
            errors.append(_error("provider_id_format_invalid", f"{loc}.provider_id",
                                 value=provider_id))
            continue
        if provider_id in seen:
            errors.append(_error("duplicate_provider_candidate", loc, value=provider_id))
        seen.add(provider_id)
        for name in ("display_name", "group_label"):
            value = entry.get(name)
            if value is not None and not isinstance(value, str):
                errors.append(_error("type_invalid", f"{loc}.{name}", field=f"{loc}.{name}"))
    return errors


def _candidate_ids(candidates: Any) -> set[str]:
    if not isinstance(candidates, list):
        return set()
    return {
        entry.get("provider_id")
        for entry in candidates
        if isinstance(entry, dict) and isinstance(entry.get("provider_id"), str)
    }


def _check_defaults(
    defaults: Any,
    candidates: Any,
    registered_ids: Optional[set[str]] = None,
    enforce_scope: bool = True,
) -> list[dict]:
    if not isinstance(defaults, dict):
        return [_error("type_invalid", "defaults", field="defaults")]
    errors = _unknown_fields(defaults, DEFAULTS_FIELD_ORDER, "defaults")
    provider_id = defaults.get("provider_id")
    if provider_id is not None:
        # a candidate, or any currently registered provider, is enough (option B).
        allowed_ids = _candidate_ids(candidates) | (registered_ids or set())
        if not isinstance(provider_id, str) or not PROVIDER_ID_PATTERN.match(provider_id):
            errors.append(_error("provider_id_format_invalid", "defaults.provider_id",
                                 value=provider_id))
        elif enforce_scope and provider_id not in allowed_ids:
            errors.append(_error("provider_not_candidate", "defaults.provider_id",
                                 value=provider_id))
    note = defaults.get("note", "")
    errors.extend(_note_errors(note, "defaults.note", None))
    return errors


def card_id_is_valid(value: Any) -> bool:
    """Format rule for a live card id: non-empty, bounded, not reserved."""
    return (
        isinstance(value, str)
        and len(value) <= CARD_ID_MAX_CHARS
        and not value.startswith(CARD_ID_RESERVED_PREFIX)
        and CARD_ID_PATTERN.match(value) is not None
    )


def _check_step_shape(step: Any, loc: str) -> list[dict]:
    if not isinstance(step, dict):
        return [_error("type_invalid", loc, field=loc)]
    errors = _unknown_fields(step, STEP_FIELD_ORDER, loc)
    key = step.get("key")
    if not isinstance(key, str) or not KEY_PATTERN.match(key):
        errors.append(_error("key_format_invalid", f"{loc}.key", value=key))
        key = None
    for field in STEP_FIELD_ORDER:
        if field in OPTIONAL_STEP_FIELDS:
            continue
        if field not in step:
            errors.append(_error("missing_field", f"{loc}.{field}", key, field=f"{loc}.{field}"))
    card_id = step.get("card_id")
    if card_id is not None and not card_id_is_valid(card_id):
        errors.append(_error(
            "card_id_invalid", f"{loc}.card_id", key, value=card_id, max=CARD_ID_MAX_CHARS,
        ))
    mode = step.get("instruction_mode")
    if mode is not None and (mode not in ("use", "omit") or not instruction_mode_allowed(step)):
        errors.append(_error("enum_not_allowed", f"{loc}.instruction_mode", key,
                             field=f"{loc}.instruction_mode"))
    type_code = step.get("type")
    if type_code not in WORK_PLAN_STEP_TYPES:
        errors.append(_error("enum_not_allowed", f"{loc}.type", key, field=f"{loc}.type"))
    if not _is_int(step.get("ordinal")):
        errors.append(_error("type_invalid", f"{loc}.ordinal", key, field=f"{loc}.ordinal"))
    pair_key = step.get("pair_key")
    if pair_key is not None and (not isinstance(pair_key, str) or not KEY_PATTERN.match(pair_key)):
        errors.append(_error("key_format_invalid", f"{loc}.pair_key", key, value=pair_key))
    if step.get("pair_role") not in PAIR_ROLES:
        errors.append(_error("enum_not_allowed", f"{loc}.pair_role", key, field=f"{loc}.pair_role"))
    if step.get("origin") not in ORIGINS:
        errors.append(_error("enum_not_allowed", f"{loc}.origin", key, field=f"{loc}.origin"))
    if not isinstance(step.get("locked"), bool):
        errors.append(_error("type_invalid", f"{loc}.locked", key, field=f"{loc}.locked"))
    locked_reason = step.get("locked_reason")
    if locked_reason is not None and locked_reason != LOCKED_REASON_SERVER_ASSEMBLED:
        errors.append(_error("enum_not_allowed", f"{loc}.locked_reason", key,
                             field=f"{loc}.locked_reason"))
    provider_id = step.get("provider_id")
    if provider_id is not None and (
        not isinstance(provider_id, str) or not PROVIDER_ID_PATTERN.match(provider_id)
    ):
        errors.append(_error("provider_id_format_invalid", f"{loc}.provider_id", key,
                             value=provider_id))
    display = step.get("provider_display_name")
    if display is not None and not isinstance(display, str):
        errors.append(_error("type_invalid", f"{loc}.provider_display_name", key,
                             field=f"{loc}.provider_display_name"))
    elif provider_id is None and display is not None:
        # provider-unspecified is the pair (provider_id=null,
        # provider_display_name=null) — never id=null with a leftover display name.
        errors.append(_error("provider_display_name_without_provider_id",
                             f"{loc}.provider_display_name", key))
    errors.extend(_note_errors(step.get("note"), f"{loc}.note", key))
    if "review_count" in step:
        review_count = step.get("review_count")
        if (
            not _is_int(review_count)
            or review_count < -1
            or review_count > review_count_absolute_max()
        ):
            errors.append(_error("review_count_invalid", f"{loc}.review_count", key))
    reviewer_id = step.get("reviewer_provider_id")
    if "reviewer_provider_id" in step and reviewer_id is not None and (
        not isinstance(reviewer_id, str) or not PROVIDER_ID_PATTERN.match(reviewer_id)
    ):
        errors.append(_error(
            "provider_id_format_invalid", f"{loc}.reviewer_provider_id", key,
            value=reviewer_id,
        ))
    reviewer_display = step.get("reviewer_provider_display_name")
    if "reviewer_provider_display_name" in step:
        if reviewer_display is not None and not isinstance(reviewer_display, str):
            errors.append(_error(
                "type_invalid", f"{loc}.reviewer_provider_display_name", key,
                field=f"{loc}.reviewer_provider_display_name",
            ))
        elif reviewer_id is None and reviewer_display is not None:
            errors.append(_error(
                "reviewer_display_name_without_provider_id",
                f"{loc}.reviewer_provider_display_name", key,
            ))
    if "pre_instruction_text" in step:
        errors.extend(_pre_instruction_text_errors(
            step.get("pre_instruction_text"), f"{loc}.pre_instruction_text", key,
        ))
    if "pre_instruction_attachment" in step:
        errors.extend(_pre_instruction_attachment_shape_errors(
            step.get("pre_instruction_attachment"),
            f"{loc}.pre_instruction_attachment",
            key,
        ))
    return errors


def _structure_errors(steps: list[dict], expected_by_key: dict[str, dict]) -> list[dict]:
    """Layer 6 structure rules for a mixed-order body (rules 2-3 and card ids).

    Roles are read from the expected step of the same key, not from the submitted step, so
    a step that lies about its own pair_role is reported once — by layer 7 as
    step_shape_mismatch — instead of also derailing the adjacency walk here.
    """
    errors: list[dict] = []
    seen_ordinals: dict[str, int] = {}
    for index, step in enumerate(steps):
        expected = expected_by_key[step["key"]]
        code = expected["key"].split("#")[0]
        ordinal = expected["ordinal"]
        if ordinal != seen_ordinals.get(code, 0) + 1:
            errors.append(_error("ordinal_order_invalid", f"steps[{index}]", step["key"]))
        seen_ordinals[code] = max(seen_ordinals.get(code, 0), ordinal)

    card_owner: dict[str, int] = {}
    for index, step in enumerate(steps):
        expected = expected_by_key[step["key"]]
        role = expected["pair_role"]
        loc = f"steps[{index}]"
        if role == "instruction":
            nxt = steps[index + 1] if index + 1 < len(steps) else None
            if nxt is None or nxt.get("key") != expected["pair_key"]:
                errors.append(_error("pair_not_adjacent", loc, step["key"]))
            elif nxt.get("card_id") != step.get("card_id"):
                errors.append(_error(
                    "card_id_pair_mismatch", f"steps[{index + 1}].card_id", nxt.get("key"),
                ))
        elif role == "result":
            prev = steps[index - 1] if index > 0 else None
            if prev is None or prev.get("key") != expected["pair_key"]:
                errors.append(_error("pair_not_adjacent", loc, step["key"]))
            continue
        card_id = step.get("card_id")
        if card_id in card_owner:
            errors.append(_error(
                "card_id_duplicate", f"{loc}.card_id", step["key"], value=card_id,
            ))
        else:
            card_owner[card_id] = index
    return errors


def validate(
    body: Any,
    *,
    project_id: Optional[str] = None,
    doc_id: Optional[str] = None,
    action: str = "save",
    enforce_provider_scope: bool = True,
    allow_pre_instruction_attachments: bool = True,
) -> dict:
    """Run every layer of the earlier implementation and return the canonical body.

    Raises WorkPlanValidationError carrying all errors of the first failing layer.
    Layers are not merged on purpose (decision 5): reporting "the count is out
    of range" together with "the steps do not match the counts" would show two places
    to fix where there is only one.

    enforce_provider_scope=False is used only when reading a plan *already on
    disk* (load_body). A plan that passed validation when written must not become entirely
    unopenable just because a provider was later deleted from the project — the editor already
    handles a vanished provider as a greyed name (unavailable_provider). Format checks still run.
    """
    def fail(errors: list[dict]):
        raise WorkPlanValidationError(errors, action=action)

    # ── layer 1: can it be read at all ──────────────────────────────────────
    if not isinstance(body, dict):
        fail([_error("json_parse_failed", "")])
    version = body.get("wp_version")
    if not _is_int(version):
        fail([_error("wp_version_invalid", "wp_version")])
    if version > WP_VERSION_SUPPORTED:
        fail([_error("wp_version_unsupported", "wp_version", value=version)])
    # v1 is promoted only in memory. Reads never rewrite the file or bump a revision;
    # the next successful canonical save is the persistence boundary.
    body = upgrade_v1_to_v2(body)

    # ── layer 2: top-level fields ───────────────────────────────────────────
    errors: list[dict] = []
    expected_types = {
        "binding": str,
        "counted_types": list,
        "quantities": dict,
        "provider_candidates": list,
        "defaults": dict,
        "steps": list,
    }
    for field, expected in expected_types.items():
        if field not in body:
            errors.append(_error("missing_field", field, field=field))
        elif not isinstance(body[field], expected):
            errors.append(_error("type_invalid", field, field=field))
    errors.extend(_unknown_fields(body, TOP_LEVEL_ORDER, ""))
    if "card_stage_model" in body and body["card_stage_model"] != card_stages.MODEL:
        errors.append(_error("enum_not_allowed", "card_stage_model", field="card_stage_model"))
    if body.get("binding") != BINDING_ADVISORY:
        errors.append(_error("binding_not_allowed", "binding"))
    if errors:
        fail(errors)

    counted_types = body["counted_types"]
    quantities = body["quantities"]

    # ── layer 3: the quantity boxes ─────────────────────────────────────────
    if not counted_types:
        errors.append(_error("empty_selection", "counted_types", what_key="counted_types"))
    known_codes = set(WORK_PLAN_TYPE_UNITS)
    seen_codes: set[str] = set()
    for index, code in enumerate(counted_types):
        if not isinstance(code, str) or code not in known_codes:
            errors.append(_error("unknown_type_code", f"counted_types[{index}]", code=code))
            continue
        if code in seen_codes:
            errors.append(_error("duplicate_type", f"counted_types[{index}]", code=code))
        seen_codes.add(code)
    if set(quantities) != {c for c in counted_types if isinstance(c, str)}:
        errors.append(_error("quantities_key_mismatch", "quantities"))
    for code, quantity in quantities.items():
        loc = f"quantities.{code}"
        if not isinstance(quantity, dict):
            errors.append(_error("type_invalid", loc, field=loc))
            continue
        errors.extend(_unknown_fields(quantity, ("unit", "count"), loc))
        expected_unit = WORK_PLAN_TYPE_UNITS.get(code)
        if expected_unit and quantity.get("unit") != expected_unit:
            errors.append(_error("unit_mismatch", f"{loc}.unit", code=code, expected=expected_unit))
        count = quantity.get("count")
        if not _is_int(count):
            errors.append(_error("count_not_integer", f"{loc}.count"))
        elif count < COUNT_MIN or count > COUNT_MAX:
            errors.append(_error("count_out_of_range", f"{loc}.count",
                                 min=COUNT_MIN, max=COUNT_MAX))
        elif count > 0 and enforce_provider_scope and _is_retired_type(code):
            # F99-5: a write (create / save / inbox) never expands a new T2 (→ TR2) card.
            # A plan already on disk (load_body, enforce_provider_scope=False) still opens.
            errors.append(_error("type_retired", f"{loc}.count", code=code))
    if errors:
        fail(errors)

    # ── layer 4: providers ──────────────────────────────────────────────────
    # the registered list is read once per validation. The candidate list itself is
    # not widened here — candidates are "the AI-delegation range", the registered list is "what a human may pick".
    registered_providers = (
        _registered_providers(project_id) if enforce_provider_scope else []
    )
    registered_ids = {
        str(provider["id"]) for provider in registered_providers if provider.get("id")
    }
    errors.extend(_check_provider_candidates(body["provider_candidates"]))
    errors.extend(_check_defaults(
        body["defaults"], body["provider_candidates"], registered_ids, enforce_provider_scope,
    ))
    if errors:
        fail(errors)

    # ── layer 5: one step at a time ─────────────────────────────────────────
    steps = body["steps"]
    for index, step in enumerate(steps):
        errors.extend(_check_step_shape(step, f"steps[{index}]"))
    seen_keys: set[str] = set()
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            continue
        key = step.get("key")
        if not isinstance(key, str):
            continue
        if key in seen_keys:
            errors.append(_error("duplicate_key", f"steps[{index}].key", key, value=key))
        seen_keys.add(key)
    # a body with no card_id anywhere is a legacy body — fill
    # card_id = key in memory. A body where only some steps carry one is not a legacy body
    # and not a complete one either; the save path assigns ids before this runs
    # (assign_card_ids), so a partial body here is refused rather than guessed at.
    with_card_id = [
        step for step in steps
        if isinstance(step, dict) and step.get("card_id") is not None
    ]
    if not with_card_id:
        steps = [
            {**step, "card_id": legacy_card_id(
                step.get("key"), step.get("pair_key"), step.get("pair_role"),
            )} if isinstance(step, dict) else step
            for step in steps
        ]
        body = {**body, "steps": steps}
    else:
        for index, step in enumerate(steps):
            if isinstance(step, dict) and step.get("card_id") is None:
                errors.append(_error(
                    "card_id_missing", f"steps[{index}].card_id", step.get("key"),
                ))
    if errors:
        fail(errors)

    # ── layer 6: do the steps match the counts and the card structure ──────
    # (mixed mode): the array order IS the plan order, so the steps
    # are no longer compared with expand_steps() position by position. What is fixed is the
    # set of keys a quantity box expands to, and two structural invariants:
    #   (a) an instruction is immediately followed by its result, and a result never stands
    #       alone — a set card moves as one unit;
    #   (b) inside one type, ordinals appear in order 1..n.
    expected_steps = expand_steps(counted_types, quantities, project_id)
    if body.get("card_stage_model") == card_stages.MODEL:
        expected_steps = card_stages.upgrade({"steps": expected_steps})["steps"]
    expected_by_key = {step["key"]: step for step in expected_steps}
    if {s["key"] for s in steps} != set(expected_by_key) or len(steps) != len(expected_steps):
        errors.append(_error("steps_quantity_mismatch", "steps"))
    if len(steps) > STEPS_MAX:
        errors.append(_error("steps_too_many", "steps", max=STEPS_MAX))
    if errors:
        fail(errors)
    errors.extend(_structure_errors(steps, expected_by_key))
    if errors:
        fail(errors)

    # ── layer 7: what the values mean ───────────────────────────────────────
    # an unlocked step's provider need only be a candidate or currently registered.
    selectable_ids = _candidate_ids(body["provider_candidates"]) | registered_ids
    reviewer_names = {
        str(provider["id"]): provider.get("name")
        for provider in registered_providers
        if provider.get("id")
    }
    allowed_review_counts = set(review_count_choices())
    for index, step in enumerate(steps):
        loc = f"steps[{index}]"
        key = step.get("key")
        expected = expected_by_key[key]
        if (
            step.get("type") != expected["type"]
            or step.get("ordinal") != expected["ordinal"]
            or step.get("pair_key") != expected["pair_key"]
            or step.get("pair_role") != expected["pair_role"]
        ):
            errors.append(_error("step_shape_mismatch", loc, key))
        if (
            step.get("locked") != expected["locked"]
            or step.get("locked_reason") != expected["locked_reason"]
        ):
            errors.append(_error("locked_flag_mismatch", f"{loc}.locked", key))

        review_count = step.get("review_count")
        reviewer_id = step.get("reviewer_provider_id")
        reviewer_display = step.get("reviewer_provider_display_name")
        pre_text = step.get("pre_instruction_text")
        pre_attachment = step.get("pre_instruction_attachment")

        if enforce_provider_scope and review_count not in allowed_review_counts:
            errors.append(_error("review_count_invalid", f"{loc}.review_count", key))
        if review_count == 0 and (reviewer_id is not None or reviewer_display is not None):
            errors.append(_error("reviewer_not_allowed", f"{loc}.reviewer_provider_id", key))
        elif reviewer_id is not None and enforce_provider_scope:
            if reviewer_id not in reviewer_names:
                errors.append(_error(
                    "reviewer_provider_unavailable",
                    f"{loc}.reviewer_provider_id", key,
                ))
            else:
                # The saved display name is a server snapshot, never trusted request copy.
                step["reviewer_provider_display_name"] = reviewer_names[reviewer_id]

        if expected["locked"]:
            if step.get("provider_id") is not None:
                errors.append(_error("provider_not_allowed", f"{loc}.provider_id", key))
            if (step.get("note") or "").strip():
                errors.append(_error("note_not_allowed", f"{loc}.note", key))
            if review_count != 0 or reviewer_id is not None or reviewer_display is not None:
                errors.append(_error("reviewer_not_allowed", f"{loc}.review_count", key))
            if pre_text not in (None, "") or pre_attachment is not None:
                errors.append(_error("pre_instruction_not_allowed",
                                     f"{loc}.pre_instruction_text", key))
            if step.get("origin") != "system":
                errors.append(_error("origin_not_allowed", f"{loc}.origin", key))
        else:
            if step.get("provider_id") is not None:
                if enforce_provider_scope and step["provider_id"] not in selectable_ids:
                    errors.append(_error(
                        "provider_not_candidate", f"{loc}.provider_id", key,
                        value=step["provider_id"],
                    ))
            if step.get("pair_role") == "result" and not (
                body.get("card_stage_model") == card_stages.MODEL and step.get("type") in card_stages.DESIGN_TYPES
            ) and (
                pre_text not in (None, "") or pre_attachment is not None
            ):
                errors.append(_error(
                    "pre_instruction_not_allowed", f"{loc}.pre_instruction_text", key,
                ))

        if pre_attachment is not None:
            if not allow_pre_instruction_attachments:
                errors.append(_error(
                    "pre_instruction_attachment_ai_forbidden",
                    f"{loc}.pre_instruction_attachment", key,
                ))
            elif enforce_provider_scope:
                from flowgate.flow.workplan.plan import attachment as wp_attach

                ref_code = wp_attach.validate_reference(doc_id, pre_attachment)
                if ref_code:
                    errors.append(_error(
                        ref_code, f"{loc}.pre_instruction_attachment", key,
                    ))
    if errors:
        fail(errors)

    return canonicalize(body)


# ── Canonical form (decisions 3 and 4) ────────────────────────────

def _canonical_step_value(step: dict, field: str) -> Any:
    value = step.get(field)
    if field == "pre_instruction_text" and value == "":
        return None
    if field == "pre_instruction_attachment" and isinstance(value, dict):
        return {
            name: value.get(name)
            for name in PRE_INSTRUCTION_ATTACHMENT_FIELD_ORDER
        }
    return value


def canonicalize(body: dict) -> dict:
    """Fixed key order, `x_` extras preserved at the end of their own object."""
    out: dict[str, Any] = {}
    out["wp_version"] = WP_VERSION_SUPPORTED
    if body.get("card_stage_model") == card_stages.MODEL:
        out["card_stage_model"] = card_stages.MODEL
    out["binding"] = BINDING_ADVISORY
    out["counted_types"] = list(body.get("counted_types") or [])
    quantities = body.get("quantities") or {}
    out["quantities"] = {
        code: {
            "unit": quantities[code].get("unit"),
            "count": quantities[code].get("count"),
            **{k: v for k, v in quantities[code].items() if str(k).startswith("x_")},
        }
        for code in out["counted_types"]
        if code in quantities
    }
    out["provider_candidates"] = [
        {
            "provider_id": entry.get("provider_id"),
            "display_name": entry.get("display_name"),
            "group_label": entry.get("group_label"),
            **{k: v for k, v in entry.items() if str(k).startswith("x_")},
        }
        for entry in (body.get("provider_candidates") or [])
    ]
    defaults = body.get("defaults") or {}
    out["defaults"] = {
        "provider_id": defaults.get("provider_id"),
        "note": defaults.get("note", ""),
        **{k: v for k, v in defaults.items() if str(k).startswith("x_")},
    }
    out["steps"] = [
        {
            **{
                field: _canonical_step_value(step, field)
                for field in STEP_FIELD_ORDER
                if field != "instruction_mode" or field in step
            },
            **{k: v for k, v in step.items() if str(k).startswith("x_")},
        }
        for step in (body.get("steps") or [])
    ]
    for name, value in body.items():
        if str(name).startswith("x_"):
            out[name] = value
    return out


def dumps(body: dict) -> str:
    """UTF-8 JSON, 2-space indent, fixed key order, one trailing newline."""
    return json.dumps(body, ensure_ascii=False, indent=2, sort_keys=False) + "\n"


# ── Where a plan's canonical file lives ──────────────────────────────────────

def canonical_path_for_doc(doc: dict):
    """Where this document's canonical file SHOULD be, not where the document record points."""
    from flowgate.infra.storage import paths as storage_paths

    group_id = doc.get("group_id") or ""
    doc_id = doc.get("doc_id") or ""
    doc_code = doc_id[len(group_id) + 1:] if doc_id.startswith(group_id + ".") else doc_id
    return storage_paths.document_path(
        project_id=doc.get("project_id"),
        group_code=group_id,
        doc_code=doc_code,
        filename=DOCUMENT_FILENAME,
        module=doc.get("module") or "none",
        branch=(doc.get("branch") or "main") or "main",
    )


def plan_path_for_doc(doc: dict):
    """Path of the canonical JSON file one work-plan document reads and writes.

    if the place that reads a plan (the document route) and the place that
    records applications (the sequence save) each computed the path, they would eventually point at different files. It is computed here only.
    """
    from flowgate.infra.storage import paths as storage_paths

    stored = (doc.get("file_path") or "").strip()
    branch = (doc.get("branch") or "main").strip() or "main"
    if stored:
        resolved = storage_paths.resolve_storage_path(stored, doc.get("project_id"), branch=branch)
        if resolved is not None:
            return resolved
        # The file may not exist yet (a reverted tree). Instead of answering "this is not a work
        # plan", it falls back to where the canonical file should be.
        loose = storage_paths.resolve_storage_dir(stored, doc.get("project_id"))
        if loose is not None:
            return loose
    return canonical_path_for_doc(doc)


# ── Reading a stored plan ────────────────────────────────

def load_body(
    path,
    project_id: Optional[str] = None,
    doc_id: Optional[str] = None,
) -> dict:
    """Read + validate a canonical file. Raises WorkPlanUnreadable, never a 500.

    project_id now reaches validate so a project's own countable-type
    registry (order, overrides) decides layer 6/7, not just the global one — every
    caller of this function passes the document's own project_id.
    """
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise WorkPlanUnreadable("file_missing", str(exc)) from exc
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as exc:
        raise WorkPlanUnreadable("not_json", str(exc), raw=raw) from exc
    if not isinstance(parsed, dict):
        raise WorkPlanUnreadable("not_json", "top level is not an object", raw=raw)
    version = parsed.get("wp_version")
    if _is_int(version) and version > WP_VERSION_SUPPORTED:
        raise WorkPlanUnreadable(
            "wp_version_unsupported", f"wp_version={version}", raw=raw
        )
    try:
        # reads do not re-ask about provider scope. The save already did, and if a
        # deleted provider blocked the plan from opening, the "vanished provider" marker could never be seen.
        return validate(
            parsed,
            project_id=project_id,
            doc_id=doc_id,
            enforce_provider_scope=False,
        )
    except WorkPlanValidationError as exc:
        first = render_errors(exc.errors, FALLBACK_LOCALE)[0]
        raise WorkPlanUnreadable(
            "schema_invalid", f"{first['loc']}: {first['msg']}", raw=raw
        ) from exc


def load_previous_body(doc: Optional[dict]) -> Optional[dict]:
    """The body a save is about to replace, or None when there is nothing readable.

    the card-id save checks compare against this. A missing or
    unreadable file has no cards to protect, so the checks fall back to creation rules.
    """
    if not doc:
        return None
    try:
        path = Path(str(plan_path_for_doc(doc)))
    except Exception:  # noqa: BLE001 — a path that cannot be resolved has no body behind it
        return None
    if not path.is_file():
        return None
    try:
        return load_body(path, project_id=doc.get("project_id"), doc_id=doc.get("doc_id"))
    except WorkPlanUnreadable:
        return None


def body_stores_card_ids(parsed: Any) -> bool:
    """Whether a body *as stored* (not as read) carries card ids.

    load_body() fills ``card_id = key`` for a legacy body, so after reading the two are
    indistinguishable. O0's continuity check needs the difference: it is the boundary between
    revisions whose keys are only legacy ids and revisions whose ids the server assigned.
    """
    if not isinstance(parsed, dict) or not isinstance(parsed.get("steps"), list):
        return False
    return any(
        isinstance(step, dict) and step.get("card_id") is not None
        for step in parsed["steps"]
    )


_BASE36 = "0123456789abcdefghijklmnopqrstuvwxyz"


def new_card_id(taken: Iterable[str] = ()) -> str:
    """A server-assigned card id that was never used before.

    ``c_`` + 12 base36 digits of randomness: never the ``<TYPE>#<n>`` shape a legacy id has,
    and never the reserved ``retired:`` prefix, so a re-added card can never collide with a
    deleted card's key-shaped legacy id.
    """
    taken_set = set(taken)
    while True:
        number = secrets.randbits(62)
        digits = []
        for _ in range(12):
            number, rest = divmod(number, 36)
            digits.append(_BASE36[rest])
        value = "c_" + "".join(digits)
        if value not in taken_set:
            return value


def card_type_of_step(step: dict) -> Optional[str]:
    """The type that names a card: the instruction (or single) step's type."""
    code = step.get("type")
    if card_stages.is_instruction(step):
        return card_stages.card_type(step)
    if step.get("pair_role") == "result":
        for instruction, result in WORK_PLAN_PAIR_MAP.items():
            if result == code:
                return instruction
    return code


def _fixed_order_keys(body: dict, project_id: Optional[str]) -> Optional[list[str]]:
    try:
        return [
            step["key"]
            for step in expand_steps(
                body.get("counted_types") or [], body.get("quantities") or {}, project_id,
            )
        ]
    except Exception:  # noqa: BLE001 — a malformed body is validate()'s to report
        return None


def assign_card_ids(
    body: Any,
    previous: Optional[dict],
    *,
    project_id: Optional[str] = None,
    action: str = "save",
) -> Any:
    """Apply the card-id save contract against the body being replaced.

    validate() only sees one body, so the rules that need the previous one live here and
    run before it, on every save path (PUT work-plan, inbox WP new/edit):

    * a sent ``card_id`` must exist in the previous body (``card_id_unknown``) and keep its
      card type (``card_id_type_changed``) — a client cannot invent an id or revive a
      deleted card's id and so get linked to that card's sequence rows;
    * a step without ``card_id`` is a new card only if its key is new; the server gives it a
      fresh id. A step whose key existed but which lost its id is refused
      (``card_id_missing``) — after renumbering, the old key may belong to another card.
      the one exception is a key reused by renumbering while every previous card
      of that card type is still sent with its id — then no previous card can be the one
      that lost its id, so the step is a new card (the editor moved a new card ahead of an
      existing one of the same type);
    * a body with no card_id at all whose steps are in the fixed expand_steps() order (an
      old import or an old AI answer) inherits the ids of the same keys.

    With no previous body (creation), sent ids are kept and missing ones are assigned.
    Revision restore deliberately does not come through here: it brings back a snapshot's
    own ids. A malformed body is returned untouched for validate() to report.
    """
    if not isinstance(body, dict) or not isinstance(body.get("steps"), list):
        return body
    if (previous or {}).get("card_stage_model") == card_stages.MODEL:
        body = card_stages.upgrade(body)
    steps = body["steps"]
    if any(not isinstance(step, dict) for step in steps):
        return body
    sent_any = any(step.get("card_id") is not None for step in steps)
    prev_steps = (
        [step for step in previous.get("steps") or [] if isinstance(step, dict)]
        if isinstance(previous, dict) else None
    )
    if prev_steps is None and not sent_any:
        return body  # creation of a legacy-shaped body: validate() fills card_id = key

    prev_card_types: dict[str, Optional[str]] = {}
    prev_card_by_key: dict[str, str] = {}
    prev_ids_by_type: dict[Optional[str], set] = {}
    prev_keys: set = set()
    for step in prev_steps or []:
        prev_keys.add(step.get("key"))
        card_id = step.get("card_id")
        if card_id is None or step.get("pair_role") == "result":
            continue
        prev_card_types[card_id] = card_type_of_step(step)
        prev_card_by_key[step.get("key")] = card_id
        prev_ids_by_type.setdefault(card_type_of_step(step), set()).add(card_id)

    out = [dict(step) for step in steps]
    taken = set(prev_card_types) | {
        step["card_id"] for step in out if isinstance(step.get("card_id"), str)
    }
    errors: list[dict] = []

    if prev_steps is not None and not sent_any:
        fixed = _fixed_order_keys(body, project_id)
        if fixed is None or [step.get("key") for step in out] != fixed:
            for index, step in enumerate(out):
                if step.get("key") in prev_keys:
                    errors.append(_error(
                        "card_id_missing", f"steps[{index}].card_id", step.get("key"),
                    ))
            if errors:
                raise WorkPlanValidationError(errors, action=action)
        inherited: dict[str, str] = {}
        for step in out:
            card_key = legacy_card_id(step.get("key"), step.get("pair_key"), step.get("pair_role"))
            if card_key not in inherited:
                card_id = prev_card_by_key.get(card_key)
                if card_id is None or prev_card_types.get(card_id) != card_type_of_step(step):
                    card_id = new_card_id(taken)
                    taken.add(card_id)
                inherited[card_key] = card_id
            step["card_id"] = inherited[card_key]
        return {**body, "steps": out}

    if prev_steps is not None:
        for index, step in enumerate(out):
            card_id = step.get("card_id")
            if card_id is None:
                continue
            if card_id not in prev_card_types:
                errors.append(_error(
                    "card_id_unknown", f"steps[{index}].card_id", step.get("key"), value=card_id,
                ))
            elif prev_card_types[card_id] != card_type_of_step(step):
                errors.append(_error(
                    "card_id_type_changed", f"steps[{index}].card_id", step.get("key"),
                    value=card_id,
                ))

    sent_ids = {step["card_id"] for step in out if isinstance(step.get("card_id"), str)}

    def _lost_previous_id(step: dict) -> bool:
        # A reused key is a lost id unless every previous card of this card type is accounted
        # for by id in the sent body (a new card renumbered onto an old key).
        if step.get("key") not in prev_keys:
            return False
        return not prev_ids_by_type.get(card_type_of_step(step), set()) <= sent_ids

    # Instruction/single steps first, so a new result step can take its own instruction's id.
    for index, step in enumerate(out):
        if step.get("card_id") is not None or step.get("pair_role") == "result":
            continue
        if _lost_previous_id(step):
            errors.append(_error("card_id_missing", f"steps[{index}].card_id", step.get("key")))
            continue
        step["card_id"] = new_card_id(taken)
        taken.add(step["card_id"])
    by_key = {step.get("key"): step for step in out}
    for index, step in enumerate(out):
        if step.get("card_id") is not None or step.get("pair_role") != "result":
            continue
        if _lost_previous_id(step):
            errors.append(_error("card_id_missing", f"steps[{index}].card_id", step.get("key")))
            continue
        partner = by_key.get(step.get("pair_key"))
        if partner is not None and partner.get("card_id") is not None:
            step["card_id"] = partner["card_id"]
        else:
            step["card_id"] = new_card_id(taken)
            taken.add(step["card_id"])
    if errors:
        raise WorkPlanValidationError(errors, action=action)
    return {**body, "steps": out}


def write_body_atomically(path, body: dict) -> None:
    """Write through a temp file in the same directory, then replace.

    A half-written canonical file would make the document unopenable, and the
    review pipeline reads this very file to decide whether the document has a body.
    """
    with document_write_ports.write_paths([path]):
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, tmp_name = tempfile.mkstemp(
            dir=str(path.parent), prefix=path.name + ".", suffix=".tmp"
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(dumps(body))
            os.replace(tmp_name, str(path))
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


def resolve_revision_snapshot(
    row: dict,
    *,
    project_id: Optional[str],
    doc_id: Optional[str] = None,
) -> Path:
    """Resolve and validate one stored WP recovery source, or fail closed."""
    from flowgate.infra.storage import paths as storage_paths

    if doc_id is not None and row.get("doc_id") != doc_id:
        raise RevisionSnapshotError("revision snapshot belongs to another document")
    stored = str(row.get("backup_path") or "").strip()
    resolved = storage_paths.resolve_storage_path(stored, project_id)
    if resolved is None:
        raise RevisionSnapshotError("revision snapshot path is missing or outside storage")
    try:
        load_body(resolved, project_id=project_id, doc_id=doc_id)
    except WorkPlanUnreadable as exc:
        raise RevisionSnapshotError(
            f"revision snapshot is not a readable work plan: {exc.reason}"
        ) from exc
    return resolved


def ensure_revision_snapshot(
    doc: dict,
    canonical_path,
    *,
    created_by: str,
    revision_no: int = 0,
    edit_reason: str = "user_comment",
) -> dict:
    """Preserve the exact canonical WP bytes as one durable revision snapshot.

    Repeated calls return the existing row after validating its path and body. They
    never rewrite its file, even when the live canonical has since changed. An
    unexplained file at the deterministic destination is not adopted as a baseline.
    """
    from flowgate.infra.storage import paths as storage_paths

    doc_id = str(doc.get("doc_id") or "")
    project_id = doc.get("project_id")
    canonical = Path(canonical_path).resolve(strict=False)
    if (
        not doc_id
        or not canonical.is_file()
        or not storage_paths.within_allowed_roots(canonical, project_id)
    ):
        raise RevisionSnapshotError("canonical work plan path is missing or outside storage")

    try:
        existing = db_revisions.get_single_by_doc_revision(doc_id, int(revision_no))
    except db_revisions.RevisionAmbiguityError as exc:
        raise RevisionSnapshotError(str(exc)) from exc
    if existing is not None:
        resolve_revision_snapshot(existing, project_id=project_id, doc_id=doc_id)
        return existing

    suffix = canonical.suffix or ".json"
    revisions_dir = canonical.parent / "revisions"
    destination = revisions_dir / f"{doc_id}.r{int(revision_no)}{suffix}"
    if not storage_paths.within_allowed_roots(destination, project_id):
        raise RevisionSnapshotError("revision snapshot destination is outside storage")

    try:
        source_bytes = canonical.read_bytes()
        revisions_dir.mkdir(parents=True, exist_ok=True)
        destination = destination.resolve(strict=False)
        if not storage_paths.within_allowed_roots(destination, project_id):
            raise RevisionSnapshotError("revision snapshot destination is outside storage")
        with document_write_ports.write_paths([destination]), destination.open("xb") as fh:
            fh.write(source_bytes)
            fh.flush()
            os.fsync(fh.fileno())
    except FileExistsError as exc:
        raise RevisionSnapshotError(
            "revision snapshot file exists without an unambiguous database row"
        ) from exc
    except RevisionSnapshotError:
        raise
    except (OSError, UnicodeError) as exc:
        raise RevisionSnapshotError(f"revision snapshot write failed: {exc}") from exc

    try:
        # Validate the bytes that were actually made durable, not a regenerated body.
        try:
            load_body(destination, project_id=project_id, doc_id=doc_id)
        except WorkPlanUnreadable as exc:
            raise RevisionSnapshotError(
                f"revision snapshot is not a readable work plan: {exc.reason}"
            ) from exc
        row, created = db_revisions.create_once({
            "doc_id": doc_id,
            "revision_no": int(revision_no),
            "backup_path": storage_paths.to_storage_relative(destination, project_id),
            "edit_reason": edit_reason,
            "linked_doc_id": None,
            "created_by": created_by,
        })
        if not created:
            # A competing process won the DB identity. Its source is authoritative;
            # this call's unreferenced file must not become a second candidate.
            winner = resolve_revision_snapshot(
                row, project_id=project_id, doc_id=doc_id,
            )
            if winner.resolve(strict=False) != destination:
                try:
                    destination.unlink()
                except OSError:
                    pass
        return row
    except BaseException:
        try:
            destination.unlink()
        except OSError:
            pass
        raise


# ── Derived views (computed on read, never stored) ───────────────

INSTRUCTION_MODE_PAIR_TYPES = ("N", "T")
INSTRUCTION_MODE_DESIGN_TYPES = ("D", "P", "L", "DB")


def instruction_mode_allowed(step: dict) -> bool:
    """The step carries its card's instruction choice (``instruction_mode``): an N/T instruction step, or a
    D/P/L/DB design step, whose own pre-instruction is the card's 설계 지시 (DS) line (T0017 rework)."""
    return (card_stages.is_instruction(step) or (step.get("type") in INSTRUCTION_MODE_PAIR_TYPES and step.get("pair_role") == "instruction")
            or (step.get("type") in INSTRUCTION_MODE_DESIGN_TYPES and step.get("pair_role") == "single"))


def instruction_omitted(step: dict) -> bool:
    """A stored N/T instruction remains intact but contributes no execution stage. An omitted design card's step
    is not this: it is the card's 설계서 and still runs; only the card's 설계 지시 stage goes."""
    return (instruction_mode_allowed(step) and step.get("pair_role") == "instruction"
            and step.get("instruction_mode") == "omit")


def _carries_instruction_mode(step: Any) -> bool:
    return isinstance(step, dict) and instruction_mode_allowed(step) and isinstance(step.get("card_id"), str)


def instruction_mode_changes(previous: Optional[dict], plan: dict) -> list[tuple[int, dict]]:
    """``(index, step)`` of the plan's steps carrying an instruction choice (N/T instruction, D/P/L/DB design)
    whose card had another instruction choice in ``previous`` (the body the save replaces; no field counts as
    ``use``). A card the previous body did not have is new and has no run, so it is never listed (the earlier implementation: a started
    card's choice is locked on save)."""
    before = {
        step["card_id"]: step.get("instruction_mode") or "use"
        for step in ((previous or {}).get("steps") or []) if _carries_instruction_mode(step)
    }
    return [
        (index, step) for index, step in enumerate(plan.get("steps") or [])
        if _carries_instruction_mode(step) and step["card_id"] in before
        and before[step["card_id"]] != (step.get("instruction_mode") or "use")
    ]


def instruction_mode_defaults(previous: Optional[dict], plan: dict) -> dict:
    """``plan`` with ``instruction_mode: "use"`` written on each step carrying an instruction choice that has none
    (no field or null) while its card had an explicit choice in ``previous`` (the body the save replaces).

    No field reads as ``use`` wherever a plan is shown or counted, but the deploy leaves a card's setting alone on no
    field (a legacy plan never chose). Once a plan has chosen for a card, a body that drops the field (a JSON import,
    an AI edit, an older revision restored) withdraws that choice: it is stored as ``use``, so the read, the counts
    and the deploy agree. The field is the step's last canonical field, before its ``x_`` fields."""
    if (previous or {}).get("card_stage_model") == card_stages.MODEL:
        plan = card_stages.upgrade(plan)
    chosen = {
        step["card_id"] for step in ((previous or {}).get("steps") or [])
        if _carries_instruction_mode(step) and step.get("instruction_mode") in ("use", "omit")
    }
    if not chosen:
        return plan
    steps, changed = [], False
    for step in plan.get("steps") or []:
        if (_carries_instruction_mode(step) and step["card_id"] in chosen
                and step.get("instruction_mode") is None):
            fields = {k: v for k, v in step.items() if k != "instruction_mode" and not str(k).startswith("x_")}
            extensions = {k: v for k, v in step.items() if str(k).startswith("x_")}
            step = {**fields, "instruction_mode": "use", **extensions}
            changed = True
        steps.append(step)
    return {**plan, "steps": steps} if changed else plan


def instruction_mode_started_errors(changes: list[tuple[int, dict]], locked: set) -> list[dict]:
    """The field errors (``instruction_mode_started``) of the changed steps whose card is in ``locked``."""
    return [
        _error("instruction_mode_started", f"steps[{index}].instruction_mode", step.get("key"),
               value=step["card_id"], field=f"steps[{index}].instruction_mode")
        for index, step in changes if step["card_id"] in locked
    ]


def totals(body: dict) -> dict:
    quantities = body.get("quantities") or {}
    design_sheets = sum(
        q.get("count") or 0
        for code, q in quantities.items()
        if WORK_PLAN_TYPE_UNITS.get(code) == "sheet"
    )
    work_sets = sum(
        q.get("count") or 0
        for code, q in quantities.items()
        if WORK_PLAN_TYPE_UNITS.get(code) == "set"
    )
    return {
        "design_sheets": design_sheets,
        "work_sets": work_sets,
        "steps": sum(1 for step in (body.get("steps") or []) if not instruction_omitted(step)),
    }


def derived_title(body: dict, locale: str) -> str:
    """Build the server-owned title from validated canonical totals only."""
    locale = normalize_locale(locale)
    summary = totals(body)
    return TITLE_TEMPLATES[locale].format(
        design_sheets=summary["design_sheets"],
        work_sets=summary["work_sets"],
    )


def unassigned_step_count(body: dict) -> int:
    return sum(
        1
        for step in (body.get("steps") or [])
        if not step.get("locked") and not step.get("provider_id") and not instruction_omitted(step)
    )


def assignment_summary(body: dict, providers: Optional[list[dict]] = None) -> list[dict]:
    """Per-provider step counts, named with the CURRENT display name when known.

    a non-candidate (merely registered) provider can now be assigned to a step.
    Name resolution runs registered list → candidate snapshot → id, so such a provider is
    counted under its current name rather than a raw id — this function has always counted steps, not the candidate list.
    """
    current = {p["id"]: p.get("name") for p in (providers or [])}
    snapshot = {
        entry.get("provider_id"): entry.get("display_name")
        for entry in (body.get("provider_candidates") or [])
    }
    counts: dict[str, int] = {}
    order: list[str] = []
    for step in body.get("steps") or []:
        if instruction_omitted(step):
            continue
        provider_id = step.get("provider_id")
        if not provider_id:
            continue
        if provider_id not in counts:
            order.append(provider_id)
        counts[provider_id] = counts.get(provider_id, 0) + 1
    return [
        {
            "provider_id": provider_id,
            "display_name": current.get(provider_id) or snapshot.get(provider_id) or provider_id,
            "step_count": counts[provider_id],
        }
        for provider_id in order
    ]


def _used_provider_ids(body: dict) -> list[str]:
    """Provider ids the body actually uses — the default first, then step order, deduplicated."""
    used: list[str] = []
    seen: set[str] = set()
    candidates = [(body.get("defaults") or {}).get("provider_id")]
    candidates += [step.get("provider_id") for step in (body.get("steps") or [])]
    for provider_id in candidates:
        if not isinstance(provider_id, str) or not provider_id or provider_id in seen:
            continue
        seen.add(provider_id)
        used.append(provider_id)
    return used


def provider_status(body: dict, providers: Optional[list[dict]] = None) -> list[dict]:
    """is each candidate still registered, and did its name change.

    a step provider may now sit outside the candidates — merely registered
    in this project. The editor asks this list whether a provider "is still registered", so an
    id the body actually uses gets a row even when it is not a candidate. Without that, a
    perfectly registered provider gets labelled "unavailable provider". A non-candidate row has
    no snapshot name (none was ever frozen), so name_changed is always false for it.
    """
    current = {p["id"]: p.get("name") for p in (providers or [])}

    def row(provider_id: Any, snapshot_name: Any) -> dict:
        registered = provider_id in current
        current_name = current.get(provider_id)
        return {
            "provider_id": provider_id,
            "registered": registered,
            "current_name": current_name,
            "snapshot_name": snapshot_name,
            "name_changed": bool(registered and snapshot_name and current_name != snapshot_name),
        }

    status = []
    seen: set[Any] = set()
    for entry in body.get("provider_candidates") or []:
        provider_id = entry.get("provider_id")
        seen.add(provider_id)
        status.append(row(provider_id, entry.get("display_name")))
    for provider_id in _used_provider_ids(body):
        if provider_id in seen:
            continue
        seen.add(provider_id)
        status.append(row(provider_id, None))
    return status


def provider_group_label(provider: dict) -> str:
    """"Claude · CLI" from the effective-settings row (kind + exec_type)."""
    kind = str(provider.get("kind") or "").strip()
    exec_type = str(provider.get("exec_type") or "").strip()
    if kind and exec_type:
        return f"{kind.capitalize()} · {exec_type.upper()}"
    return kind.capitalize() or exec_type.upper() or ""


def snapshot_candidates(provider_ids: list[str], providers: list[dict]) -> list[dict]:
    """Freeze display names at the moment of choosing (DS0006 §7)."""
    by_id = {p["id"]: p for p in providers}
    snapshots = []
    for provider_id in provider_ids:
        provider = by_id.get(provider_id)
        snapshots.append({
            "provider_id": provider_id,
            "display_name": (provider or {}).get("name"),
            "group_label": provider_group_label(provider or {}),
        })
    return snapshots


# ── Change summary (decision 10 / decision 11) ───────────────

_QUANTITY_SET_TEMPLATES = {
    "ko": "{code} {count}세트",
    "en": "{code} {count} sets",
    "ja": "{code} {count}セット",
}
_NOTE_CHANGED_TEMPLATES = {
    "ko": "steps[{key}].note 변경",
    "en": "steps[{key}].note changed",
    "ja": "steps[{key}].note 変更",
}


def _quantities_line(body: dict, locale: str = "ko") -> str:
    template = _QUANTITY_SET_TEMPLATES.get(locale) or _QUANTITY_SET_TEMPLATES["ko"]
    parts = []
    for code in body.get("counted_types") or []:
        quantity = (body.get("quantities") or {}).get(code) or {}
        count = quantity.get("count")
        if WORK_PLAN_TYPE_UNITS.get(code) == "set":
            parts.append(template.format(code=code, count=count))
        else:
            parts.append(f"{code} {count}")
    return " · ".join(parts)


def change_summary(after: dict, before: Optional[dict] = None, locale: str = "ko") -> dict:
    """The work-plan flavour of the inbox change summary.

    A prose document is summarized by "how many lines landed in which section"; a
    work plan has neither. What an unattended worker needs to know is whether the
    counts and assignments it sent are the ones now stored — and, on an edit,
    whether it overwrote someone else's values.
    """
    steps = after.get("steps") or []
    # Both examples in the plan and satisfy assigned_steps + unassigned_steps == steps.
    # "Unassigned" counts only cells a human has not chosen yet (a locked TSR cannot be chosen,
    # so it is not unassigned), and "assigned" is the remainder. Putting locked cells in
    # neither would make the two sum to less than the step count, leaving an unmanned worker
    # unable to verify by arithmetic that everything it sent was saved.
    unassigned = unassigned_step_count(after)
    summary: dict[str, Any] = {
        "kind": "work_plan",
        "quantities": _quantities_line(after, locale),
        "steps": len(steps),
        "assigned_steps": len(steps) - unassigned,
        "unassigned_steps": unassigned,
    }
    if before is None:
        summary["sections"] = ["quantities", "provider_candidates", "defaults", "steps"]
        return summary

    note_changed_template = _NOTE_CHANGED_TEMPLATES.get(locale) or _NOTE_CHANGED_TEMPLATES["ko"]
    changed: list[str] = []
    before_q = before.get("quantities") or {}
    after_q = after.get("quantities") or {}
    for code in sorted(set(before_q) | set(after_q)):
        old = (before_q.get(code) or {}).get("count")
        new = (after_q.get(code) or {}).get("count")
        if old != new:
            changed.append(f"quantities.{code}.count {old} → {new}")
    if len(before.get("steps") or []) != len(steps):
        changed.append(f"steps {len(before.get('steps') or [])} → {len(steps)}")
    before_steps = {s.get("key"): s for s in (before.get("steps") or [])}
    for step in steps:
        old = before_steps.get(step.get("key"))
        if old is None:
            continue
        if old.get("provider_id") != step.get("provider_id"):
            changed.append(
                f"steps[{step.get('key')}].provider_id "
                f"{old.get('provider_id')} → {step.get('provider_id')}"
            )
        if (old.get("note") or "") != (step.get("note") or ""):
            changed.append(note_changed_template.format(key=step.get("key")))
    summary["changed"] = changed
    return summary


# ── Template served to AI workers ─────────────────────────────────

def template_body(project_id: Optional[str] = None) -> str:
    """A minimal valid body with the project's real provider candidates.

    All countable types render at count 0 here — this is a JSON *format* example, not a
    recommended quantity. The worker still has to
    derive real counts from evidence per TEMPLATE_RULES; do not copy these zeros either.
    """
    providers = [
        provider for provider in (_effective_chain(project_id).get("providers") or [])
        if provider.get("id")
    ]
    candidates = snapshot_candidates([provider["id"] for provider in providers], providers)
    body = initial_body(list(WORK_PLAN_COUNTABLE_ORDER), candidates, project_id)
    return dumps(body)


def canonical_step_examples() -> dict[str, dict]:
    """Filled steps[] field-value examples for the design_template/WP help child
. Every value comes from make_step itself — never
    hand-authored JSON — so this cannot drift from what expand_steps() actually produces;
    see the drift-guard assertions in test_work_plan_0395.py.
    """
    return {
        "single": make_step("D", 1, None, "single"),
        "paired_instruction": make_step("T", 1, "TR#1", "instruction"),
        "paired_result": make_step("TR", 1, "T#1", "result"),
        "locked": make_step("TSR", 1, "TS#1", "result"),
    }


def contract_example(project_id: Optional[str] = None) -> dict:
    """A worked WP body -- T x2, TS x2, D x1 -- built with expand_steps()/canonicalize().

    the cards are laid out in a mixed order (the earlier implementation, the earlier implementation, TS#1, the earlier implementation,
    TS#2) so the example itself shows that the array order is the plan order, that a set
    stays adjacent, and that every step carries its card_id.

    the help item must show a canonical example that actually passes
    validate() unchanged, so it is built from the very functions validate() itself
    calls instead of a second hand-written JSON blob that could silently drift from
    them. Every non-locked step keeps provider_id/provider_display_name at null (the
    provider-unspecified case, always valid regardless of project/candidate state) and
    is marked origin="ai_suggested"; every TSR step keeps make_step()'s server-assembled
    values untouched.
    """
    counted_types = ["D", "T", "TS"]
    quantities = {
        "D": {"unit": WORK_PLAN_TYPE_UNITS["D"], "count": 1},
        "T": {"unit": WORK_PLAN_TYPE_UNITS["T"], "count": 2},
        "TS": {"unit": WORK_PLAN_TYPE_UNITS["TS"], "count": 2},
    }
    expanded = {step["key"]: step for step in expand_steps(counted_types, quantities, project_id)}
    mixed_order = (
        "T#1", "TR#1", "D#1", "TS#1", "TSR#1", "T#2", "TR#2", "TS#2", "TSR#2",
    )
    steps = [expanded[key] for key in mixed_order]
    for step in steps:
        if not step["locked"]:
            step["origin"] = "ai_suggested"
    body = {
        "wp_version": WP_VERSION_SUPPORTED,
        "binding": BINDING_ADVISORY,
        "counted_types": type_order(counted_types, project_id),
        "quantities": quantities,
        "provider_candidates": [],
        "defaults": {"provider_id": None, "note": ""},
        "steps": steps,
    }
    return canonicalize(body)


TEMPLATE_RULES = {
    "ko": [
        "본문은 Markdown 이 아니라 UTF-8 JSON 입니다.",
        "제목과 연결 대상은 인박스 요청의 title / prev_doc_id 를 쓰고 본문에 적지 않습니다.",
        "steps 의 key 는 <타입코드>#<회차> 서식이며 문서 안에서 유일해야 합니다.",
        "steps 의 key 집합은 quantities 에서 펼쳐지는 목록과 같아야 하지만, 배열 순서는 자유입니다. steps 배열 순서가 곧 실행 순서이며 서로 다른 타입을 섞어 둘 수 있습니다.",
        "세트 타입(N/T/T2/TS)은 instruction 바로 다음에 그 result 가 와야 하고(카드 하나), result 를 따로 두거나 앞에 둘 수 없습니다. 같은 타입 안의 회차(ordinal)는 등장 순서대로 1, 2, 3… 이어야 합니다.",
        "steps[].card_id 는 카드의 정체성입니다. 세트의 instruction·result 는 같은 값을 가집니다. 카드를 옮기거나 회차를 다시 매겨도 기존 card_id 는 그대로 두고 새로 만들거나 바꾸지 않습니다. 새 카드는 card_id 를 빼고 보내면 서버가 부여합니다.",
        f"steps[].note 는 그 단계를 맡을 AI에게 줄 한 줄 지시입니다. TSR 외 단계는 null이어도 되지만, 값을 채우면 한 줄로 {NOTE_MAX_CHARS}자 이내여야 하며 줄바꿈과 탭은 쓰지 않습니다.",
        "수량은 근거(부모 R/B, workflow_type_counts, documents/group_list)에서 산정하고, 근거가 없으면 counted_types/quantities에 키를 남긴 채 0으로 둡니다. 1을 기본값으로 추측하지 않습니다.",
        "defaults.note 는 모든 단계에 공통으로 붙일 한 줄입니다. 요청 멘트의 '작업계획 맡길 범위' 절에 '전달 멘트'가 있으면 그것을 입력 삼아 이 한 줄을 새로 작성합니다(그대로 옮겨 적지 않습니다).",
        "steps[].provider_id 는 provider_candidates 안의 값이거나 이 프로젝트에 등록된 공급자여야 하며, 고를 것이 없으면 비워 둡니다.",
        "공급자를 지정하지 않는다는 뜻은 steps[].provider_id 와 steps[].provider_display_name 을 둘 다 null 로 두는 것입니다. provider_id 가 null 인데 provider_display_name 만 채우는 것은 허용되지 않습니다(validate() 가 거부합니다).",
        "defaults.provider_id 는 provider_candidates 안의 값이거나 null 입니다. 요청 멘트의 '실행 프로바이더'는 그 멘트를 실행 중인 공급자일 뿐이므로 여기에 옮겨 적지 않습니다.",
        "TSR 단계에는 공급자·멘트·검수 설정·사전지시를 적지 않습니다.",
        "review_count 는 0, 현재 유한 선택지, -1 중 하나이며 0이면 reviewer 두 필드는 null 입니다.",
        f"pre_instruction_text 는 instruction/single 단계에만 쓰며 여러 줄·탭을 허용하고 NFC 기준 {PRE_INSTRUCTION_TEXT_MAX_CHARS}자까지입니다.",
        "AI 작성 경로에서는 pre_instruction_attachment 를 항상 null 로 둡니다.",
        "item_seq(실제 단계 번호)는 적지 않습니다.",
        "binding 은 항상 advisory 입니다.",
        "steps[].pair_role 은 instruction/result/single 중 하나입니다. N/T/TS 같은 세트형 타입은 instruction·result 한 쌍을 이루고, DS/D/P/L/DB 같은 시트형 타입은 single 하나입니다.",
        "steps[].origin 은 human/ai_suggested/system 중 하나입니다. 잠기지 않은 단계는 human 이고, WORK_PLAN_LOCKED_TYPES(TSR)에 속한 단계는 서버가 채우므로 system 입니다.",
        "이 응답의 examples 필드에 single/paired instruction/paired result/locked 필드값 예시가 채워져 있습니다. 그대로 참고하되 key/provider_id/note 값은 실제 상황에 맞게 바꿉니다.",
    ],
    "en": [
        "The body is UTF-8 JSON, not Markdown.",
        "Title and parent come from the inbox request (title / prev_doc_id); never write them in the body.",
        "Each steps[].key is <TYPE>#<ordinal> and must be unique in the document.",
        "The set of steps keys must equal the list expanded from quantities, but the array order is free. The steps array order is the execution order, and different types may be mixed.",
        "A set type (N/T/T2/TS) must have its result immediately after its instruction (one card); a result can never stand alone or come first. Within one type, ordinals appear in order 1, 2, 3...",
        "steps[].card_id is the card's identity; a set's instruction and result share one value. When moving or renumbering cards keep every existing card_id unchanged — never invent or change one. Send a new card without card_id and the server assigns it.",
        f"steps[].note is a one-line instruction for the AI assigned to that step; non-TSR steps may leave it null, but a non-null note must be one line, within {NOTE_MAX_CHARS} characters, and without newlines or tabs.",
        "Quantities are derived from evidence (the parent R/B, workflow_type_counts, documents/group_list); when there is no basis, keep the key in counted_types/quantities with count 0. Never guess 1 as a default.",
        "defaults.note is the one-line instruction shared by every step; when the request mention carries a Delivery note in its work-plan scope section, use it as input to write this one line fresh (never copy it verbatim).",
        "steps[].provider_id must be one of provider_candidates or a provider registered in this project; leave it empty when there is nothing to choose.",
        "Provider-unspecified means BOTH steps[].provider_id and steps[].provider_display_name are null. Leaving provider_id null while still filling provider_display_name is rejected by validate().",
        "defaults.provider_id is one of provider_candidates or null. The mention's Execution provider is merely the provider running that mention, so never copy it here.",
        "A TSR step carries no provider, note, review setting, or pre-instruction.",
        "review_count is 0, a current finite choice, or -1; when it is 0 both reviewer fields are null.",
        f"pre_instruction_text is allowed only on instruction/single steps, permits multiline text and tabs, and is limited to {PRE_INSTRUCTION_TEXT_MAX_CHARS} NFC characters.",
        "AI-authored plans always set pre_instruction_attachment to null.",
        "Never write item_seq (the real workflow step number).",
        "binding is always advisory.",
        "steps[].pair_role is one of instruction/result/single. Set types like N/T/TS form an instruction+result pair; sheet types like DS/D/P/L/DB use single.",
        "steps[].origin is one of human/ai_suggested/system. An unlocked step is human; a step whose type is in WORK_PLAN_LOCKED_TYPES (TSR) is filled by the server, so it is system.",
        "This response's examples field carries filled single/paired-instruction/paired-result/locked field-value samples. Use them as a reference, but replace key/provider_id/note with values that fit the actual case.",
    ],
    "ja": [
        "本文は Markdown ではなく UTF-8 の JSON です。",
        "タイトルと連結対象はインボックス要求の title / prev_doc_id を使い、本文には書きません。",
        "steps の key は <タイプコード>#<回次> の書式で、文書内で一意でなければなりません。",
        "steps の key の集合は quantities から展開されるリストと一致しなければなりませんが、配列の順序は自由です。steps 配列の順序がそのまま実行順序であり、異なるタイプを混在できます。",
        "セット型(N/T/T2/TS)は instruction の直後にその result を置き(一枚のカード)、result を単独や先頭に置くことはできません。同じタイプ内の回次(ordinal)は出現順に 1, 2, 3… と続けます。",
        "steps[].card_id はカードの同一性です。セットの instruction・result は同じ値を持ちます。カードを移動・再採番しても既存の card_id はそのまま残し、新たに作ったり変えたりしません。新しいカードは card_id を省いて送るとサーバーが付与します。",
        f"steps[].note はその段階を担当するAIへの一行指示です。TSR以外の段階は null でも構いませんが、値を入れる場合は一行・{NOTE_MAX_CHARS}文字以内、改行・タブなしとします。",
        "数量は根拠(親 R/B、workflow_type_counts、documents/group_list)から算定し、根拠がなければ counted_types/quantities にキーを残したまま 0 とします。1 を既定値として推測しません。",
        "defaults.note は全段階に共通する一行指示です。要求メモの「作業計画を任せる範囲」節に「伝達メモ」があれば、それを入力としてこの一行を新たに書きます(そのまま書き写しません)。",
        "steps[].provider_id は provider_candidates 内の値、またはこのプロジェクトに登録された提供者でなければならず、選べるものが無ければ空欄にします。",
        "提供者を指定しないとは steps[].provider_id と steps[].provider_display_name の両方を null にすることです。provider_id が null なのに provider_display_name だけ値を入れることは validate() が拒否します。",
        "defaults.provider_id は provider_candidates 内の値または null です。要求メモの「実行プロバイダー」はそのメモを実行中の提供者にすぎないため、ここに書き写しません。",
        "TSR 段階には提供者・一行メモ・レビュー設定・事前指示を書きません。",
        "review_count は 0、現在の有限選択肢、-1 のいずれかで、0 の場合 reviewer の2項目は null です。",
        f"pre_instruction_text は instruction/single 段階のみで、複数行とタブを許可し、NFC 基準 {PRE_INSTRUCTION_TEXT_MAX_CHARS} 文字までです。",
        "AI作成経路では pre_instruction_attachment を常に null にします。",
        "item_seq(実際の段階番号)は書きません。",
        "binding は常に advisory です。",
        "steps[].pair_role は instruction/result/single のいずれかです。N/T/TS のようなセット型は instruction・result の一対を成し、DS/D/P/L/DB のようなシート型は single 一つです。",
        "steps[].origin は human/ai_suggested/system のいずれかです。ロックされていない段階は human で、WORK_PLAN_LOCKED_TYPES(TSR)に属する段階はサーバーが埋めるため system です。",
        "この応答の examples フィールドに single/paired instruction/paired result/locked のフィールド値例が入っています。参考にしつつ、key/provider_id/note は実際の状況に合わせて書き換えてください。",
    ],
}

TEMPLATE_HEADING = {
    "ko": "## 다음 문서 템플릿 (WP / ko)",
    "en": "## Next document template (WP / en)",
    "ja": "## 次の文書テンプレート (WP / ja)",
}


def _contract_rule_lines(locale: str) -> list[str]:
    """Rules generated FROM step_contract's data, not retyped.

    A hand-written sentence naming '11 fields' would itself rot the moment a twelfth
    field were added. Building the sentence from STEP_FIELD_ORDER/PAIR_ROLES/ORIGINS/
    WORK_PLAN_PAIR_MAP means it can only ever describe what validate() enforces today.
    """
    required_fields = [field for field in STEP_FIELD_ORDER if field not in OPTIONAL_STEP_FIELDS]
    fields = ", ".join(required_fields)
    pair_roles = " | ".join(PAIR_ROLES)
    origins = " | ".join(ORIGINS)
    locked_reasons = " | ".join("null" if v is None else v for v in LOCKED_REASON_VALUES)
    pairs = ", ".join(f"{code}\u2194{pair}" for code, pair in WORK_PLAN_PAIR_MAP.items())
    single_types = ", ".join(WORK_PLAN_SHEET_TYPES)
    if locale == "en":
        return [
            f"Every steps[] entry must carry exactly these {len(required_fields)} required fields, in any JSON key order: {fields}. Never omit a key just because its value is null. Extra fields are rejected unless their name starts with x_, which is preserved as an optional extension.",
            "card_id and instruction_mode are optional fields. instruction_mode is use/omit on an N/T instruction or a D/P/L/DB design step (omit drops the card's instruction / design instruction stage); it preserves every step. Removing the field (or null) from a card that had a choice saves it as use. For card_id, keep the value an existing card already has (also when the card moves), and omit it only on a brand-new card so the server can assign one.",
            f"pair_role allowed values: {pair_roles}. origin allowed values: {origins}. locked_reason allowed values: {locked_reasons}.",
            f"A set type's instruction/result steps pair with each other: {pairs}. The instruction step has pair_role=instruction and pair_key = the result step's key; the result step has pair_role=result and pair_key = the instruction step's key.",
            f"Sheet types ({single_types}) are unpaired single steps (pair_role=single, pair_key=null) in a body without card_stage_model. With card_stage_model=paired each design card is two steps sharing its card_id: its design instruction (type DS, key DS{{type}}#{{n}}, pair_role=instruction, pair_key = the result key) then the design result (pair_role=result, pair_key = the instruction key); each step has its own provider, review, note and pre-instruction, and instruction_mode sits on the DS instruction step.",
            "A non-locked step with no provider chosen represents that with BOTH fields null: provider_id=null AND provider_display_name=null. provider_id=null with a non-null provider_display_name is invalid and validate() rejects it.",
            "TSR is assembled by the server from a finished test run, never written by a human or an AI: provider_id=null, provider_display_name=null, note=null, locked=true, locked_reason=server_assembled, origin=system.",
            "This same schema is also published as data in this item's `contract` field; `example` is a whole minimal body that passes validate() unchanged, while `examples` carries one filled sample step per pair_role.",
        ]
    if locale == "ja":
        return [
            f"steps[] の各項目は必ず次の{len(required_fields)}個の必須フィールドを持ちます(JSON内の順序は問いません): {fields}。値が null でもキー自体を省略しません。x_ で始まる名前の追加フィールドは任意の拡張として許可され、それ以外の未知のフィールドは拒否されます。",
            "card_id と instruction_mode は任意フィールドです。instruction_mode は N/T の指示段階または D/P/L/DB の設計段階で use/omit を取り(omit はカードの指示・設計指示の段階を省きます)、すべての段階を保存します。選択のあったカードからこのフィールドを外す(または null にする)と use として保存します。既存の card_id はカードを移動しても保持し、新しいカードでだけ省略してサーバーに付与させます。",
            f"pair_role の許容値: {pair_roles}。origin の許容値: {origins}。locked_reason の許容値: {locked_reasons}。",
            f"セット型の instruction/result 段階は互いに対になります: {pairs}。instruction 段階は pair_role=instruction、pair_key=result 段階の key。result 段階は pair_role=result、pair_key=instruction 段階の key です。",
            f"card_stage_model のない本文ではシート型({single_types})は対のない単独段階です(pair_role=single, pair_key=null)。card_stage_model=paired では各設計カードが card_id を共有する2段階です: 設計指示(type DS, key DS{{type}}#{{n}}, pair_role=instruction, pair_key=結果の key)と設計結果(pair_role=result, pair_key=指示の key)。各段階は提供者・検収・メモ・事前指示を個別に持ち、instruction_mode は DS 指示段階に置きます。",
            "提供者を選ばない非ロック段階は provider_id=null と provider_display_name=null の両方で表します。provider_id が null なのに provider_display_name だけ値がある状態は無効で、validate() が拒否します。",
            "TSR はサーバーが完了したテスト実行から組み立てる段階で、人間もAIも書きません: provider_id=null, provider_display_name=null, note=null, locked=true, locked_reason=server_assembled, origin=system。",
            "同じ契約はこの項目の `contract` フィールドにもデータとして載っており、`example` は validate() をそのまま通る最小の本文全体、`examples` は pair_role ごとに値を埋めた単一段階の見本です。",
        ]
    return [
        f"steps[] 각 항목은 JSON 키 순서와 무관하게 반드시 다음 {len(required_fields)}개 필수 필드를 가져야 합니다: {fields}. 값이 null이어도 키 자체를 생략하지 않습니다. x_ 로 시작하는 이름의 추가 필드는 선택적 확장으로 허용되며, 그 외 알 수 없는 필드는 거부됩니다.",
        "card_id와 instruction_mode는 선택 필드입니다. instruction_mode는 N/T 지시 단계 또는 D/P/L/DB 설계 단계의 use/omit 설정이며(omit은 카드의 지시·설계 지시 단계를 생략), 단계 데이터는 모두 보존합니다. 설정이 있던 카드에서 이 필드를 빼거나 null로 보내면 use로 저장합니다. 기존 card_id는 카드를 옮겨도 그대로 두고, 새 카드에서만 생략해 서버가 부여하게 합니다.",
        f"pair_role 허용값: {pair_roles}. origin 허용값: {origins}. locked_reason 허용값: {locked_reasons}.",
        f"set 타입의 instruction/result 단계는 서로 짝입니다: {pairs}. instruction 단계는 pair_role=instruction, pair_key=result 단계의 key이고, result 단계는 pair_role=result, pair_key=instruction 단계의 key입니다.",
        f"card_stage_model이 없는 본문에서 sheet 타입({single_types})은 짝이 없는 단일 단계입니다(pair_role=single, pair_key=null). card_stage_model=paired에서는 각 설계 카드가 card_id를 공유하는 두 단계입니다: 설계 지시(type DS, key DS{{type}}#{{n}}, pair_role=instruction, pair_key=결과 key) 다음에 설계 결과(pair_role=result, pair_key=지시 key). 각 단계는 공급자·검수·한줄 멘트·사전 지시를 따로 가지며, instruction_mode는 DS 지시 단계에 둡니다.",
        "공급자를 고르지 않은 non-locked 단계는 provider_id=null 과 provider_display_name=null 둘 다로 표시합니다. provider_id 가 null인데 provider_display_name 만 값이 있는 상태는 무효이며 validate() 가 거부합니다.",
        "TSR은 서버가 완료된 test run에서 조립하는 단계이며 사람도 AI도 작성하지 않습니다: provider_id=null, provider_display_name=null, note=null, locked=true, locked_reason=server_assembled, origin=system.",
        "같은 계약이 이 항목의 `contract` 필드에도 데이터로 실려 있고, `example`은 validate()를 그대로 통과하는 최소 본문 전체이며, `examples`는 pair_role 별로 값을 채운 단일 단계 견본입니다.",
    ]


def template_payload(locale: str, project_id: Optional[str] = None) -> dict:
    locale = normalize_locale(locale)
    rules = TEMPLATE_RULES.get(locale, TEMPLATE_RULES[FALLBACK_LOCALE])
    return {
        "type_code": WORK_PLAN_TYPE,
        "requested_locale": locale,
        "resolved_locale": locale,
        "body_format": "json",
        "heading": TEMPLATE_HEADING.get(locale, TEMPLATE_HEADING[FALLBACK_LOCALE]),
        "body": template_body(project_id),
        "rules": [*rules, *_contract_rule_lines(locale)],
        "contract": step_contract(),
        "example": contract_example(project_id),
        "examples": canonical_step_examples(),
    }

def request_work_plan_fill(
    doc_id: str,
    issued_to: str,
    api_base_url: str,
    scope: dict,
    locale: str = "ko",
    ai_run_id: Optional[str] = None,
) -> dict:
    """Issue an edit token and bounded canonical-JSON prompt for a WP document."""
    from flowgate.workspace.document.repository import documents as db_documents
    from flowgate.ai.prompt.mention import service as mention_service
    from flowgate.account.identity.tokens import service as token_service
    from flowgate.infra.storage import paths as storage_paths

    doc = db_documents.get_by_id(doc_id)
    if doc is None:
        raise LookupError(f"doc_not_found:{doc_id}")
    if str(doc.get("type_code") or "").upper() != WORK_PLAN_TYPE:
        raise ValueError(f"work_plan_required:{doc_id}")
    group_id = doc.get("group_id")
    if not group_id:
        raise ValueError(f"group_not_found:{doc_id}")
    stored = str(doc.get("file_path") or "").strip()
    path = storage_paths.resolve_storage_path(
        stored, doc.get("project_id"), branch=(doc.get("branch") or "main")
    )
    if path is None:
        raise ValueError(f"work_plan_body_not_found:{doc_id}")
    body = load_body(
        path,
        project_id=doc.get("project_id"),
        doc_id=doc.get("doc_id"),
    )
    issued = token_service.issue(
        project=doc.get("project_id") or "",
        group_id=group_id,
        action_scope="edit",
        doc_ref=doc_id,
        issued_to=issued_to,
        ai_run_id=ai_run_id,
    )
    mention = mention_service.build_work_plan_fill_mention(
        token_rec={
            "project": doc.get("project_id") or "",
            "group_id": group_id,
            "scratch_dir": issued["scratch_dir"],
        },
        target_doc=doc,
        body=body,
        scope=scope,
        api_base_url=api_base_url,
        raw_token=issued["raw_token"],
        locale=locale,
    )
    return {
        "raw_token": issued["raw_token"],
        "token_id": issued["token_id"],
        "expires_at": issued["expires_at"],
        "scratch_dir": issued["scratch_dir"],
        "mention": terminal_prompt.finalize(mention),
    }


# server-authoritative T/TR assignment gate. The caller supplies only
# acknowledgement keys; provider capabilities always come from effective settings.
def capability_warning_findings(body: dict, project_id: str) -> list[dict]:
    from flowgate.account.settings.ai import service as ai_settings_service
    from flowgate.ai.providers.provider_capability import capability_finding
    try:
        providers = {p.get("id"): p for p in (ai_settings_service.resolve_effective(project_id).get("providers") or [])}
    except Exception:
        providers = {}
    raw: list[dict] = []
    for step in body.get("steps") or []:
        provider_id = step.get("provider_id")
        if not provider_id:
            continue
        finding = capability_finding(step.get("key"), step.get("type"), providers.get(provider_id))
        if finding:
            finding["pair_key"] = step.get("pair_key")
            raw.append(finding)
    # A matching T/TR pair asks once through the T representative. Differing assignments
    # remain independent, so acknowledging one never silently covers another.
    result: list[dict] = []
    seen: set[tuple] = set()
    for finding in raw:
        pair = finding.get("pair_key")
        # pair_key points at the *sibling's* key, so the earlier implementation and TR#1 disagree on it; a
        # symmetric identity is needed or the two sides of one pair never collide.
        pair_identity = frozenset((finding["step_key"], pair)) if pair else None
        signature = (pair_identity, finding["provider_id"], tuple(finding["missing_capabilities"]))
        if pair and signature in seen:
            continue
        seen.add(signature)
        if pair:
            representative = next((f for f in raw if f.get("pair_key") and frozenset((f["step_key"], f["pair_key"])) == pair_identity and f["step_type"] == "T" and (f["provider_id"], tuple(f["missing_capabilities"])) == signature[1:]), finding)
            finding = dict(representative)
        finding.pop("pair_key", None)
        result.append(finding)
    return result