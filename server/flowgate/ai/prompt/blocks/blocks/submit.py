"""Submit blocks: the remote CLI execution contracts appended at the provider boundary.

Moved verbatim from ``ai_invoke.worker`` (``_REMOTE_CLI_TRANSPORT`` / ``_REMOTE_CLI_CHAT_TRANSPORT``)
and ``terminal_prompt.q_transport``. The worker keeps its old names as
aliases of these dictionaries; nothing here is served by help.
"""
from __future__ import annotations

from flowgate.ai.prompt.blocks.registry import Block, register
from flowgate.shared import commit_style


_TR_COMMIT_MESSAGE: dict[str, str] = {
    "ko": (
        "TR을 edit로 제출할 때도 commit_message를 영어(ASCII) 한 줄, 200자 이내로 넣으십시오. "
        "권장 형식은 type(scope): summary이며 유효한 저장 메시지가 있을 때만 생략할 수 있습니다.\n"
    ),
    "ja": (
        "TRのedit提出にもcommit_messageを英語(ASCII)1行、200文字以内で指定してください。 "
        "推奨形式はtype(scope): summaryです。有効な保存済み値がある場合のみ省略できます。\n"
    ),
    "en": (
        "TR edit submissions also need commit_message: one English (ASCII) line, max 200 characters; "
        "recommended type(scope): summary. Omit only to retain a valid saved message.\n"
    ),
}

# The same for a person who wrote a commit message style; the style follows in its own section.
_TR_COMMIT_MESSAGE_STYLED: dict[str, str] = {
    "ko": (
        "TR을 edit로 제출할 때도 commit_message를 아래 {heading}에 맞춰 넣으십시오. "
        "유효한 저장 메시지가 있을 때만 생략할 수 있습니다.\n"
    ),
    "ja": (
        "TRのedit提出にもcommit_messageを下の{heading}に合わせて指定してください。"
        "有効な保存済み値がある場合のみ省略できます。\n"
    ),
    "en": (
        "TR edit submissions also need commit_message, written in the style under {heading} below. "
        "Omit only to retain a valid saved message.\n"
    ),
}


REMOTE_CLI_TRANSPORT: dict[str, str] = {
    "ko": (
        "## 원격 CLI 실행 규약\n---\n"
        + _TR_COMMIT_MESSAGE["ko"] +
        "이 작업은 원격 Agent에서 실행됩니다. FLOWGATE_TOKEN·FLOWGATE_SCRATCH·FLOWGATE_API_BASE "
        "환경 변수는 없으므로 이 프롬프트에 적힌 주소를 쓰십시오. 토큰은 프롬프트에 없고, 인증 헤더 "
        "한 줄이 현재 작업 디렉터리의 `.flowgate-auth-header` 파일에 있습니다. Authorization "
        "헤더가 필요한 요청은 `curl -H @.flowgate-auth-header`처럼 그 파일을 그대로 보내고, 파일 "
        "내용을 출력하거나 명령줄·로그·본문에 옮겨 적지 마십시오. `{SCRATCH}`와 scratch "
        "디렉터리는 현재 작업 디렉터리를 뜻합니다. 제출할 본문(리뷰 JSON 포함)은 현재 작업 "
        "디렉터리에 UTF-8 파일로 작성하고, 그 파일 내용을 POST /inbox 요청 본문의 content로 "
        "보내십시오(명령줄 문자열에 직접 넣지 않음). body_chars와 body_sha256을 함께 보내고 "
        "doc_path는 쓰지 마십시오. 이 규약은 위의 doc_path 제출 안내보다 우선합니다."
    ),
    "ja": (
        "## リモートCLI実行規約\n---\n"
        + _TR_COMMIT_MESSAGE["ja"] +
        "この作業はリモートAgentで実行されます。FLOWGATE_TOKEN・FLOWGATE_SCRATCH・FLOWGATE_API_BASE "
        "環境変数はないため、このプロンプトに記載されたアドレスを使ってください。トークンはプロンプトに"
        "なく、認証ヘッダー1行が現在の作業ディレクトリの`.flowgate-auth-header`ファイルにあります。"
        "Authorizationヘッダーが必要なリクエストでは`curl -H @.flowgate-auth-header`のようにその"
        "ファイルをそのまま送り、内容を出力したりコマンドライン・ログ・本文に書き写したりしないでください。"
        "`{SCRATCH}`とscratchディレクトリは現在の作業ディレクトリを指します。提出する本文"
        "(レビューJSONを含む)は現在の作業ディレクトリにUTF-8ファイルとして作成し、そのファイルの"
        "内容をPOST /inboxリクエスト本文のcontentとして送ってください(コマンドライン文字列に直接"
        "入れない)。body_charsとbody_sha256も送り、doc_pathは使わないでください。この規約は上記の"
        "doc_path提出案内より優先されます。"
    ),
    "en": (
        "## Remote CLI execution contract\n---\n"
        + _TR_COMMIT_MESSAGE["en"] +
        "This work runs on a remote Agent. There are no FLOWGATE_TOKEN, FLOWGATE_SCRATCH or "
        "FLOWGATE_API_BASE variables; use the address written in this prompt. There is no token "
        "in this prompt: one Authorization header line is in the file `.flowgate-auth-header` in "
        "the current working directory. Send that file as-is wherever an Authorization header is "
        "required (`curl -H @.flowgate-auth-header`); never print it or copy its contents onto a "
        "command line, into a log or into a body. "
        "`{SCRATCH}` and the scratch directory mean the current working directory. Write every "
        "body you submit (review JSON included) as a UTF-8 file in the current working directory "
        "and send that file's content as `content` in the POST /inbox request body (never inline "
        "on a command line), together with body_chars and body_sha256; do not use doc_path. This "
        "contract overrides the doc_path submission guidance above."
    ),
}


REMOTE_CLI_CHAT_TRANSPORT: dict[str, str] = {
    "ko": (
        "## 원격 CLI 실행 규약\n---\n"
        "이 작업은 원격 Agent에서 실행됩니다. FLOWGATE_TOKEN·FLOWGATE_SCRATCH·FLOWGATE_API_BASE "
        "환경 변수는 없으므로 이 프롬프트에 적힌 주소를 쓰십시오. 토큰은 프롬프트에 없고, 인증 헤더 "
        "한 줄이 현재 작업 디렉터리의 `.flowgate-auth-header` 파일에 있습니다. Authorization "
        "헤더가 필요한 요청은 `curl -H @.flowgate-auth-header`처럼 그 파일을 그대로 보내고, 파일 "
        "내용을 출력하거나 명령줄·로그·본문에 옮겨 적지 마십시오. `{SCRATCH}`와 scratch "
        "디렉터리는 현재 작업 디렉터리를 뜻합니다. 제출할 본문은 현재 작업 디렉터리에 UTF-8 "
        "파일로 작성하고, 위의 대화 턴 제출 안내에 따라 보내십시오(명령줄 문자열에 직접 넣지 않음)."
    ),
    "ja": (
        "## リモートCLI実行規約\n---\n"
        "この作業はリモートAgentで実行されます。FLOWGATE_TOKEN・FLOWGATE_SCRATCH・FLOWGATE_API_BASE "
        "環境変数はないため、このプロンプトに記載されたアドレスを使ってください。トークンはプロンプトに"
        "なく、認証ヘッダー1行が現在の作業ディレクトリの`.flowgate-auth-header`ファイルにあります。"
        "Authorizationヘッダーが必要なリクエストでは`curl -H @.flowgate-auth-header`のようにその"
        "ファイルをそのまま送り、内容を出力したりコマンドライン・ログ・本文に書き写したりしないでください。"
        "`{SCRATCH}`とscratchディレクトリは現在の作業ディレクトリを指します。提出する本文は"
        "現在の作業ディレクトリにUTF-8ファイルとして作成し、上記の会話ターン提出案内に従って"
        "送ってください(コマンドライン文字列に直接入れない)。"
    ),
    "en": (
        "## Remote CLI execution contract\n---\n"
        "This work runs on a remote Agent. There are no FLOWGATE_TOKEN, FLOWGATE_SCRATCH or "
        "FLOWGATE_API_BASE variables; use the address written in this prompt. There is no token "
        "in this prompt: one Authorization header line is in the file `.flowgate-auth-header` in "
        "the current working directory. Send that file as-is wherever an Authorization header is "
        "required (`curl -H @.flowgate-auth-header`); never print it or copy its contents onto a "
        "command line, into a log or into a body. "
        "`{SCRATCH}` and the scratch directory mean the current working directory. Write the "
        "body you submit as a UTF-8 file in the current working directory and submit it "
        "following the conversation turn instructions above (never inline on a command line)."
    ),
}


REMOTE_CLI_Q_ANSWER_TRANSPORT: dict[str, str] = {
    'ko': '## 원격 CLI Q 답변 규약\nFLOWGATE_TOKEN·FLOWGATE_SCRATCH·FLOWGATE_API_BASE 환경 변수는 없으므로 위 주소를 쓰고, 인증은 현재 작업 디렉터리의 `.flowgate-auth-header` 파일을 `curl -H @.flowgate-auth-header`처럼 그대로 보낸다(내용 출력·복사 금지). 현재 작업 디렉터리의 UTF-8 파일로 요청 JSON을 준비한다. 위 answers 또는 허용된 escalate 엔드포인트에 보내고 성공 응답을 확인한다.',
    'en': '## Remote CLI Q answer transport\nFLOWGATE_TOKEN, FLOWGATE_SCRATCH and FLOWGATE_API_BASE are unavailable; use the URL above, and authenticate by sending the file `.flowgate-auth-header` in the current working directory as-is (`curl -H @.flowgate-auth-header`; never print or copy it). Prepare request JSON in a UTF-8 file in the current working directory. Send it to the answers or permitted escalate endpoint above and verify success.',
    'ja': '## リモートCLI Q回答規約\nFLOWGATE_TOKEN・FLOWGATE_SCRATCH・FLOWGATE_API_BASE環境変数はないため、上記URLを使い、認証は現在の作業ディレクトリの`.flowgate-auth-header`ファイルを`curl -H @.flowgate-auth-header`のようにそのまま送る(内容の出力・複写禁止)。現在の作業ディレクトリのUTF-8ファイルで要求JSONを用意する。上記answersまたは許可されたescalateエンドポイントに送信し、成功を確認する。',
}


def tr_commit_style(style: str, locale: str = "ko") -> str:
    """The TR commit message rule of a person who wrote a style, with the style."""
    rule = _TR_COMMIT_MESSAGE_STYLED[locale].format(heading=commit_style.heading(locale))
    return f"{rule}\n{commit_style.section(style, locale)}"


def _transport(locale: str = "ko", style: str = "") -> str:
    text = REMOTE_CLI_TRANSPORT[locale]
    return f"{text.replace(_TR_COMMIT_MESSAGE[locale], '')}\n\n{tr_commit_style(style, locale)}" if style else text


def _chat_transport(locale: str = "ko") -> str:
    return REMOTE_CLI_CHAT_TRANSPORT[locale]


def _q_answer_transport(locale: str = "ko") -> str:
    return REMOTE_CLI_Q_ANSWER_TRANSPORT[locale]


register(Block("submit.remote_cli", brief=_transport, detail=_transport))
register(Block("submit.remote_cli_chat", brief=_chat_transport, detail=_chat_transport))
register(Block("submit.remote_cli_q_answer", brief=_q_answer_transport, detail=_q_answer_transport))
