"""Design template of the work plan: the contract example, the rules text and the capability findings."""
from __future__ import annotations

from typing import Optional

from flowgate.workspace.document.core.constants import (
    WORK_PLAN_COUNTABLE_ORDER,
    WORK_PLAN_PAIR_MAP,
    WORK_PLAN_SHEET_TYPES,
    WORK_PLAN_TYPE,
    WORK_PLAN_TYPE_UNITS,
)
from flowgate.flow.workplan.plan.plan_canonical import canonicalize, dumps
from flowgate.flow.workplan.plan.plan_constants import (
    BINDING_ADVISORY, FALLBACK_LOCALE, LOCKED_REASON_VALUES, NOTE_MAX_CHARS, OPTIONAL_STEP_FIELDS, ORIGINS,
    PAIR_ROLES, PRE_INSTRUCTION_TEXT_MAX_CHARS, STEP_FIELD_ORDER, WP_VERSION_SUPPORTED, step_contract,
)
from flowgate.flow.workplan.plan.plan_errors import normalize_locale
from flowgate.flow.workplan.plan.plan_providers import _effective_chain, snapshot_candidates
from flowgate.flow.workplan.plan.plan_types import expand_steps, initial_body, make_step, type_order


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
