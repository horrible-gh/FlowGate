"""Work plan error types, the localized error copy and the renderers built on it."""
from __future__ import annotations

import json
from typing import Any, Optional

from flowgate.flow.workplan.plan.plan_constants import (
    ERRORS_REPORTED_MAX, FALLBACK_LOCALE, LOCALES, _TITLE_PREFIXES,
)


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
