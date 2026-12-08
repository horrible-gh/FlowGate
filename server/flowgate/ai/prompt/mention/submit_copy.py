"""Localized submission copy of the worker mentions: rejection responses, submit pointers, sequence edit
metadata, review file submission and the changed files requirement.

Moved out of ``service`` unchanged; ``service`` still exports every name defined here.
"""
from __future__ import annotations

from flowgate.workspace.project.templates import provision as template_provision
from flowgate.ai.prompt.mention.section_helpers import _section


# Other worker-facing strings that used to be Korean-fixed regardless of locale
#. The "work instruction" doc-type gloss in the investigation-scope
# guard and the rejection_response placeholder in the artifact POST now follow
# the worker locale too.
_WORK_INSTRUCTION_LABEL = {
    "ko": "작업지시 / work instruction",
    "ja": "作業指示 / work instruction",
    "en": "work instruction",
}

_REJECTION_RESPONSE_PLACEHOLDER = {
    "ko": "<반려 사유에 대한 대응 내용: 각 반려 사유를 어떻게 반영했는지 기술>",
    "ja": "<却下理由への対応内容: 各却下理由をどのように反映したか記述>",
    "en": "<response to each rejection reason: describe how each one was addressed>",
}

# emphasize `rejection_response` as a required field separate from `content`,
# inlined right above the artifact POST example (not only at the top of a long mention).
# Structural keys (`rejection_response`/`rejection_id`/`review_id`) are never translated;
# only this prose follows the worker locale.
_REJECTION_RESPONSE_REQUIRED_NOTICE: dict[str, str] = {
    "ko": (
        "`rejection_response`는 `content`와 별개의 필수 문자열입니다 — 최신 반려 사유를 어떻게 "
        "반영했는지 설명하십시오. `content` 안에 섞어 쓰거나 생략하지 마십시오: 공백만 있어도 "
        "비어 있는 것으로 보아 서버가 422로 거절합니다. 서버가 제공한 `rejection_id`/`review_id`는 "
        "그대로 유지하고 임의로 바꾸지 마십시오."
    ),
    "ja": (
        "`rejection_response` は `content` とは別の必須文字列です — 最新の却下理由にどう対応した"
        "か記述してください。`content` に混ぜたり省略したりしないでください: 空白のみでも空とみな"
        "され、サーバーが422で拒否します。サーバーが提供した `rejection_id`/`review_id` はそのまま"
        "保持し、勝手に変更しないでください。"
    ),
    "en": (
        "`rejection_response` is a required string separate from `content` — describe how you "
        "addressed the latest rejection reason. Do not merge it into `content` or omit it: a "
        "whitespace-only value counts as empty and is rejected with 422. Keep the "
        "`rejection_id`/`review_id` the server provided exactly as given; do not alter them."
    ),
}


# ── Authoring guide / submission pointers (set 3 — D-0003) ───────────
# The full "how to write it" content (TS/N/T grammar, the POST body format+example, the
# changed-files section format) now lives behind help items. The mention keeps only what
# D-0003 §3-1 says must stay: values unique to this token, and facts that break the run
# if unread. _ts_authoring_section / _nt_authoring_section below still build the FULL
# body, unchanged — they remain the sole content the `authoring_guide` help item serves
# (help_catalog._authoring_guide_body imports them); only the mention stops inlining it.
_AUTHORING_GUIDE_POINTER_TEXT: dict[str, str] = {
    "ko": "이 문서 타입을 작성하는 방법은 도움말 항목에 있습니다: GET {url}",
    "ja": "この文書タイプの作成方法はヘルプ項目にあります: GET {url}",
    "en": "How to write this document type is in the help item: GET {url}",
}


def _authoring_guide_pointer_section(header: str, type_code: str, locale: str, base: str) -> str:
    """One-line pointer replacing the full TS/N/T authoring body (D-0003 §3-2 "dropped")."""
    loc = template_provision.normalize_locale(locale)
    url = f"{base}/help/items/authoring_guide/{type_code}"
    return _section(header, _AUTHORING_GUIDE_POINTER_TEXT[loc].format(url=url))


_PREDECESSOR_IDENTITY_WARNING_TEXT: dict[str, str] = {
    "ko": (
        "이 정보는 앞 문서(참고용)이며 지금 작성할 문서의 신원이 아닙니다. "
        "실제로 제출할 문서 타입은 아래 next_type을 따르십시오."
    ),
    "ja": (
        "この情報は前の文書（参照用）のものであり、現在作成する文書の識別情報ではありません。"
        "実際に提出する文書タイプは、下の next_type に従ってください。"
    ),
    "en": (
        "This information identifies the preceding document for reference; it is not the "
        "identity of the document you are writing now. Follow next_type below for the "
        "document type to submit."
    ),
}


_SUBMIT_POINTER_TEXT: dict[str, str] = {
    "ko": "요청 서식과 예시, dry-run 사용법은 도움말 항목에 있습니다: GET {url}",
    "ja": "リクエストの書式と例、dry-runの使い方はヘルプ項目にあります: GET {url}",
    "en": "The request format, an example, and how to dry-run are in the help item: GET {url}",
}

# Same pointer for the two submissions that have no dry-run (workflow decide /
# sequence edit) — naming dry-run there would promise a switch those routes reject.
_SUBMIT_BODY_POINTER_TEXT: dict[str, str] = {
    "ko": "요청 본문 서식과 예시는 도움말 항목에 있습니다: GET {url}",
    "ja": "リクエスト本文の形式と例はヘルプ項目にあります: GET {url}",
    "en": "The request body format and an example are in the help item: GET {url}",
}

_SEQUENCE_EDIT_METADATA_COPY: dict[str, dict[str, str]] = {
    "ko": {
        "json_intro": "아래 JSON 배열은 PATCH items에 그대로 넣을 수 있는 대기 행입니다.",
        "rules": (
            "손대지 않은 지시/일반 행은 받은 note/source_doc_id/source_revision_no/provider_id/provider_display_name을 글자 그대로 되돌리십시오. 타입을 바꾸거나 새로 넣은 행은 다섯 값을 비우고, 지우는 행은 보내지 마십시오. "
            "provider_id·provider_display_name 키를 통째로 빼고 보내면 서버가 저장돼 있던 공급자를 그대로 지킵니다. 공급자를 정말로 비우려면 provider_id를 null로 명시해 보내십시오. "
            "NR/TR/TSR 레포트 행은 보내지 마십시오. 서버가 바로 앞 지시 행의 값을 자동으로 이어 붙이므로 되돌릴 필요가 없습니다."
        ),
    },
    "ja": {
        "json_intro": "次の JSON 配列は PATCH の items にそのまま入れられる保留行です。",
        "rules": (
            "変更しない指示行と通常行は受け取った note/source_doc_id/source_revision_no/"
            "provider_id/provider_display_name を文字どおり返してください。タイプを変えた行と "
            "新規行では5値を空にし、削除行は送らないでください。provider_id・"
            "provider_display_name のキーごと省いて送ると、サーバーは保存済みの供給者をその "
            "まま保持します。供給者を本当に空にするには provider_id を null と明示して送って "
            "ください。NR/TR/TSR レポート行は送らないでください。直前の指示行の値はサーバーが "
            "自動的に引き継ぐため、返す必要はありません。"
        ),
    },
    "en": {
        "json_intro": "The JSON array below can be returned unchanged as PATCH items.",
        "rules": (
            "Return note/source_doc_id/source_revision_no/provider_id/provider_display_name "
            "byte-for-byte for untouched instruction and ordinary rows. Clear all five for "
            "retyped or newly inserted rows, and omit deleted rows. Omitting the provider_id "
            "and provider_display_name keys entirely keeps the provider already stored on that "
            "row; to genuinely empty it, send provider_id as an explicit null. Omit NR/TR/TSR "
            "report rows. The server carries every one of these values forward from the "
            "preceding instruction row, so report-row values do not need to be returned."
        ),
    },
}


# rows are recognised by id only. Always shown, because a protected
# row exists in exactly the situations where an id-less echo is refused.
_SEQUENCE_EDIT_ITEM_ID_COPY: dict[str, str] = {
    "ko": (
        "기존 행을 되돌려 보낼 때는 받은 item_id 를 그대로 붙이고, 새로 넣는 행에는 item_id 를 넣지 마십시오. "
        "Locked 목록의 행(protected)은 바꾸거나 빼지 않습니다 — 보내지 않아도 서버가 그대로 지키며, 보낸다면 item_id 와 함께 값을 바꾸지 않고 보내야 합니다. "
        "item_id 없이 앞에 지시 행이 없는 NR/TR/TSR 행을 보내면, 같은 타입의 보호 행이 있을 때 protected_row_echo_ambiguous(409)로 거부됩니다. "
        "현재 시퀀스에 없는 item_id 는 sequence_item_stale(409)이니 시퀀스를 다시 읽으십시오."
    ),
    "ja": (
        "既存の行を返すときは受け取った item_id をそのまま付け、新しく入れる行には item_id を付けないでください。"
        "Locked 一覧の行(protected)は変更も削除もしません — 送らなくてもサーバーがそのまま守り、送る場合は item_id と共に値を変えずに送ります。"
        "item_id がなく直前に指示行のない NR/TR/TSR 行を送ると、同じタイプの保護行がある場合 protected_row_echo_ambiguous(409)で拒否されます。"
        "現在のシーケンスにない item_id は sequence_item_stale(409)なので、シーケンスを読み直してください。"
    ),
    "en": (
        "When you send an existing row back, keep the item_id you received; never put an item_id on a new row. "
        "Rows in the Locked list (protected) are never changed or removed — the server keeps them even if you omit them, "
        "and if you do send one it must carry its item_id and unchanged values. "
        "An NR/TR/TSR row with no item_id and no instruction right before it is refused with protected_row_echo_ambiguous (409) "
        "while a protected row of that type exists. An item_id the sequence no longer has is sequence_item_stale (409): re-read the sequence."
    ),
}


# the review submission's file form. Kept to one sentence so the
# "address + pointer" shape of the section (0372 set 3) is preserved.
_REVIEW_FILE_SUBMIT_TEXT: dict[str, str] = {
    "ko": (
        "판정을 파일로 낼 수도 있습니다: 이 토큰의 스크래치 디렉터리 안에 "
        "verdict/findings/comment 를 담은 JSON 파일을 만들고, content 대신 doc_path 에 "
        "그 절대 경로를 보내십시오."
    ),
    "ja": (
        "判定をファイルで提出することもできます: このトークンのスクラッチディレクトリ内に "
        "verdict/findings/comment を含む JSON ファイルを作成し、content の代わりに doc_path に "
        "その絶対パスを送ってください。"
    ),
    "en": (
        "The verdict may also be submitted as a file: write a JSON file holding "
        "verdict/findings/comment inside this token's scratch directory and send its "
        "absolute path as doc_path instead of content."
    ),
}

_CHANGED_FILES_REQUIRED_TEXT: dict[str, str] = {
    "ko": "제출 본문에는 변경 파일 절이 반드시 있어야 합니다 — 서식은 GET {url} 에 있습니다.",
    "ja": "提出本文には変更ファイル節が必須です — 書式は GET {url} にあります。",
    "en": "The submitted content must include a changed-files section — its format is at GET {url}.",
}
