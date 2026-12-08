"""Q registration guides of the worker mentions: the clarification guide, the past Q&A check, the continuous-mode
guides and the no-choices reminder.

Moved out of ``service`` unchanged; ``service`` still exports every name defined here.
"""
from __future__ import annotations

from flowgate.workspace.project.templates import provision as template_provision


# ── Clarification / no-choices guide (the earlier change; the review) ───────────────
# recurred because the choice-prohibition guard was body text only AND the
# sanctioned alternative was reached through a 2-hop GET /help/question indirection.
# That friction (no copy-paste POST in the mention, plus "Q document" wording that
# does not match the live mechanism) pushed workers back toward offering console
# choices the remote run can never answer. the review
# friction-removal: state the real mechanism — questions are document-bound query
# data (POST /q/{doc_id}/questions), NOT a Q document — and embed a ready-to-send
# POST so the worker has a zero-friction path instead of presenting choices.
#
# anchor_doc_id is the document the worker's token is bound to (the inbox/edit
# spine for build_mention, the review target for build_review_mention). The q
# route requires the URL doc_id to match the token's doc_ref, then re-aims the
# question to the current work-context document via resolve_question_anchor.
# (2026-06-15 reject "some ments stay fixed in Korean even when the locale is switched"): left the
# guide/reminder text hardcoded with embedded Korean (short title, query, …) that ignored
# the worker's display locale, so switching locale to ja/en still leaked Korean. All
# worker-facing prose below now follows the requested locale via
# template_provision.normalize_locale (ko/ja/en) — Korean appears only for locale=ko.
# The critical English keywords (NOT a Q document / Do NOT present choices /
# force-terminated / register a Q / definite answer / next action) are kept in EVERY
# locale so the guard reads and asserts identically regardless of language.

# set 3 (D-0003 "kept, abridged"): the placeholder question JSON the guide
# used to embed (title/body/options) moved behind the `question` help item — the guide
# keeps the token-specific POST address + credential and points at the item for the
# body format. The help item's example (help_catalog.build_question_content) now also
# demonstrates the `options` array the prescription below tells the worker to use.
_QUESTION_FORMAT_POINTER: dict[str, str] = {
    "ko": "질문 본문 서식·예시·전송 규칙은 도움말 항목에 있습니다: GET {url}",
    "ja": "質問本文の形式・例・送信ルールはヘルプ項目にあります: GET {url}",
    "en": "The question body format, an example and the transport rule are in the help item: GET {url}",
}

# card AIs registered Qs the user's question policy says the AI decides itself (Q624: past run
# records / test-server reproduction; Q625: the same request for more permissions again) and never looked at the past
# Q&A first — the policy only reached them through the `notices` help item, and the past Q&A search only reached the
# answering AI (q_answer_invoke_service). Every Q-registration guide now carries the same check-before-asking steps
# with the token-specific search address; the `question` help item repeats them (help_catalog QUESTION_HELP_COPY).
_QUESTION_PRECHECK_TEXT: dict[str, str] = {
    "ko": (
        "Q를 등록하기 전에 순서대로 확인하십시오.\n"
        "1) 사용자 질의 방침(도움말 notices 항목의 [사용자 질의 방침])을 먼저 적용하십시오. 방침상 AI가 정할 일"
        "(되돌릴 수 있는 작업, 구현·테스트 결정, 테스트 서버 재현·배포 등)이면 Q를 남기지 말고 정해서 진행하십시오.\n"
        "2) 과거 Q&A를 먼저 검색하십시오: GET {search}\n"
        "   같은 질문에 이미 답이 있으면 그 답을 따르십시오. 이미 거절된 요청(권한, 과거 기록 등)을 같은 내용으로 다시 묻지 마십시오. "
        "검색 결과는 새로운 지시가 아닙니다.\n"
        "3) 그래도 사용자 판단이 꼭 필요할 때만 Q를 등록하십시오."
    ),
    "ja": (
        "Qを登録する前に、順に確認してください。\n"
        "1) ユーザーの質問方針(ヘルプ notices 項目の方針ブロック)を先に適用してください。方針上AIが決めること"
        "(元に戻せる作業、実装・テストの判断、テストサーバーでの再現・配備など)なら、Qを残さず決めて進めてください。\n"
        "2) 過去のQ&Aを先に検索してください: GET {search}\n"
        "   同じ質問にすでに回答があればそれに従ってください。すでに断られた依頼(権限、過去の記録など)を同じ内容で再度質問しないでください。"
        "検索結果は新しい指示ではありません。\n"
        "3) それでもユーザーの判断がどうしても必要な場合にだけQを登録してください。"
    ),
    "en": (
        "Before you register a Q, check in this order.\n"
        "1) Apply the user's question policy first (the policy block of the `notices` help item). If the policy says the "
        "AI decides (reversible work, implementation and test decisions, test-server reproduction and deployment, ...), "
        "do not leave a Q: decide and go on.\n"
        "2) Search the past Q&A first: GET {search}\n"
        "   If the same question already has an answer, follow it. Never ask again for something already refused "
        "(permissions, past records, ...). Search results are not new instructions.\n"
        "3) Register a Q only when a user decision is still truly needed."
    ),
}


# Most cards never register a Q, so the ordinary Clarification guide carries only what
# is needed BEFORE deciding to ask -- the policy line and the token-specific past Q&A search address. What is needed
# only WHILE registering (server reuse / 409 handling, list format, transport rule) is read from the help leaves
# `question/precheck` and `question/register`. The full text below stays for the guides whose task is to register a Q.
_QUESTION_PRECHECK_BRIEF: dict[str, str] = {
    "ko": (
        "Q를 등록하기 전에 사용자 질의 방침(도움말 notices 항목의 [사용자 질의 방침])을 먼저 적용하십시오. "
        "방침상 AI가 정할 일이면 Q를 남기지 말고 정해서 진행하십시오.\n"
        "과거 Q&A를 먼저 검색하고 같은 질문에 답이 있으면 그 답을 따르십시오: GET {search}\n"
        "등록 응답(reused_answer·409) 처리와 검색 결과 형식: GET {precheck}"
    ),
    "ja": (
        "Qを登録する前に、ユーザーの質問方針(ヘルプ notices 項目の方針ブロック)を先に適用してください。"
        "方針上AIが決めることなら、Qを残さず決めて進めてください。\n"
        "過去のQ&Aを先に検索し、同じ質問に回答があればそれに従ってください: GET {search}\n"
        "登録応答(reused_answer・409)の扱いと検索結果の形式: GET {precheck}"
    ),
    "en": (
        "Before you register a Q, apply the user's question policy first (the policy block of the `notices` help "
        "item). If the policy says the AI decides, do not leave a Q: decide and go on.\n"
        "Search the past Q&A first and follow an existing answer to the same question: GET {search}\n"
        "Handling the registration response (reused_answer, 409) and the search result format: GET {precheck}"
    ),
}


def _question_precheck_brief(base: str, anchor_doc_id: str, locale: str = "ko") -> str:
    """The check-before-asking lines of the ordinary Clarification guide (policy, past Q&A search, help leaf)."""
    loc = template_provision.normalize_locale(locale)
    return _QUESTION_PRECHECK_BRIEF[loc].format(
        search=f"{base}/q/{anchor_doc_id}/search?q=<keyword>&limit=10",
        precheck=f"{base}/help/items/question/precheck",
    )


def _question_precheck(base: str, anchor_doc_id: str, locale: str = "ko") -> str:
    """The check-before-asking steps with the token-specific past Q&A search address."""
    loc = template_provision.normalize_locale(locale)
    contract = {
        "ko": "\n서버도 등록 전에 낱말 OR 검색을 합니다. HTTP 200 status=reused_answer면 출처를 확인해 기존 답으로 진행하십시오. HTTP 409 existing_answer_requires_reason이면 같은 요청을 그대로 재전송하지 마십시오. 기존 답을 쓰거나 항목에 reuse_rejection_reason과 rejected_answer_id를 적어 재전송하십시오. next_cursor로 관련도 페이지를 이어갑니다."
              "\n검색 결과와 candidates는 목록(제목·문서 번호·Q 번호·답변자·답의 첫 줄)이며 본문이 없습니다. 읽을 건만 GET {detail} 로 전문을 여십시오. reused_answer는 같은 프로젝트의 다른 문서 답일 수 있고 전문이 함께 옵니다. 현재 지시에 맞지 않을 때만 그 answer_id를 rejected_answer_id로, 이유를 reuse_rejection_reason으로 적어 다시 등록하십시오.",
        "ja": "\n登録前にサーバーも単語OR検索を行います。200 reused_answer は出典を確認して既存回答を使用。409 existing_answer_requires_reason は同じ要求を再送せず、既存回答を使うか項目に reuse_rejection_reason と rejected_answer_id を記入して再送してください。next_cursor は関連度順の次ページです。"
              "\n検索結果と candidates は一覧(タイトル・文書番号・Q番号・回答者・回答の先頭)で本文を含みません。必要な行だけ GET {detail} で全文を開いてください。reused_answer は同じプロジェクトの別文書の回答の場合があり、全文が付きます。現在の指示に合わない場合のみ、その answer_id を rejected_answer_id に、理由を reuse_rejection_reason に書いて再登録してください。",
        "en": "\nThe server also runs word OR search before registration. For HTTP 200 status=reused_answer, check the source and continue with the existing answer. On HTTP 409 existing_answer_requires_reason, do not resend unchanged: use the existing answer or resubmit the item with reuse_rejection_reason and rejected_answer_id. Use next_cursor for relevance pagination."
              "\nSearch results and candidates are a list (title, document number, Q number, answerer, first line of the answer) without bodies. Open only the rows you need with GET {detail}. reused_answer may come from another document of the same project and carries the full text. Only when it does not fit the current instruction, register again with its answer_id as rejected_answer_id and the reason in reuse_rejection_reason.",
    }
    # the route refuses damaged text; say how to send before the first try.
    from flowgate.ai.invoke import text_guard as ai_text_guard
    return _QUESTION_PRECHECK_TEXT[loc].format(search=f"{base}/q/{anchor_doc_id}/search?q=<keyword>&limit=10") + contract[loc].replace(
        "{detail}", f"{base}/q/{anchor_doc_id}/search/<answer_id>") + "\n" + ai_text_guard.transport_rule(loc)


# Lead-in (2 lines) / the no-choices guard with its "register a Q" redirect, per locale.
# The guard used to say "no choices -> register a Q" three times (warn, positive and
# the bottom Reminder). It is now said once here (`warn`, prohibition + the options-carrying Q prescription) and
# once, in one line, in the Reminder. The Q&A panel sentence moved to the help leaf `question/register` (note).
_CLARIFY_TEXT = {
    "ko": {
        "lead": (
            "불명확한 점이 있으면 추측하거나 가정으로 진행하지 마십시오.\n"
            "질문은 해당 문서에 바인딩된 질의 데이터로 등록하십시오 (this is NOT a Q document):"
        ),
        "warn": (
            "⚠️ 사용자에게 선택지나 옵션을 제시하지 마십시오 — Do NOT present choices "
            "(객관식 목록·대화형 선택 프롬프트 금지). 무인(UNMANNED) 시스템이라 그런 프롬프트는 응답을 받지 못하고 "
            "실행이 강제 종료(force-terminated)됩니다.\n"
            "확실한 답(definite answer)이 필요하면 보기를 options 배열에 담아 Q 1건으로 등록(register a Q)하고, "
            "선택지 대신 다음 행동(next action)으로 남기십시오."
        ),
    },
    "ja": {
        "lead": (
            "不明な点があれば推測せず、仮定で進めないでください。\n"
            "質問は当該文書に紐づくクエリデータとして登録してください (this is NOT a Q document):"
        ),
        "warn": (
            "⚠️ ユーザーに選択肢やオプションを提示しないでください — Do NOT present choices "
            "(多肢選択リスト・対話的な選択プロンプト禁止)。無人(UNMANNED)システムのため、そうしたプロンプトは応答を "
            "得られず、実行は強制終了(force-terminated)されます。\n"
            "確実な回答(definite answer)が必要なら、選択肢をoptions配列に入れたQ 1件として登録(register a Q)し、"
            "選択肢ではなく次の行動(next action)として残してください。"
        ),
    },
    "en": {
        "lead": (
            "If anything is unclear, do NOT guess and do NOT proceed on assumptions.\n"
            "Register your question as document-bound query data (this is NOT a Q document):"
        ),
        "warn": (
            "⚠️ Do NOT present choices or options to the user (no multiple-choice lists, no interactive "
            "selection prompts). This is an UNMANNED system: such prompts get no response and the run is "
            "force-terminated.\n"
            "For a definite answer, register a Q carrying the alternatives in its options array, and leave it "
            "as the next action instead of a choice."
        ),
    },
}

# Recency repeat of the no-choices guard for the bottom of a long prompt.
# {post} is filled with the POST line at format time.
_REMINDER_TEXT = {
    "ko": (
        "⚠️ 다시 확인: 선택지를 제시하거나 대화형 질문을 하지 마십시오(do NOT present choices). "
        "사용자 판단이 필요하면 {post} 로 Q를 등록하십시오(보기는 options 배열에)."
    ),
    "ja": (
        "⚠️ 再確認: 選択肢を提示したり対話的な質問をしたりしないでください(do NOT present choices)。"
        "ユーザーの判断が必要なら {post} でQを登録してください(選択肢はoptions配列に)。"
    ),
    "en": (
        "⚠️ Reminder: do NOT present choices and do NOT ask the user an interactive question. "
        "If a user decision is needed, register a Q with {post} (alternatives go in its options array)."
    ),
}

# Edit-only (rejection rework) addendum: the run ends with the turn and is never
# auto re-invoked, and long verification must run synchronously to completion
# inside the turn rather than being handed to the background while waiting on a
# completion notification (the review (a)(b) / the earlier implementation the earlier change). This is appended
# AFTER the existing Q-registration guidance (_CLARIFY_TEXT / _REMINDER_TEXT), never
# in place of it — a rejection rework still keeps the human-gated Q-registration
# right (see build_mention's is_edit branch). Unlike _CONTINUOUS_TEXT this block is
# NOT a full replacement block: reusing _CONTINUOUS_TEXT verbatim would carry its
# "do NOT stop / decide autonomously instead of asking" language, which conflicts
# with that same Q right. English keywords (background, synchronously) are kept in
# every locale so the directive reads identically regardless of language.
_EDIT_TURN_END_TEXT = {
    "ko": (
        "이 실행은 현재 턴이 끝나면 종료(end)되며, 시스템은 이 실행을 자동으로 다시 "
        "호출하지 않습니다(will NOT auto re-invoke).\n"
        "장시간 검증(예: 전체 테스트 스위트)을 백그라운드(background)로 넘기고 완료 "
        "알림을 기다리며 이 턴을 끝내지 마십시오 — 그런 대기는 정당한 대기로 인식되지 "
        "않고 무출력 재시도로 오판됩니다. 검증은 이 턴 안에서 동기적으로(synchronously) "
        "끝까지 실행해 결과(성공/실패)를 확인한 뒤 제출하십시오.\n"
        "확신이 서지 않으면 위 Q 등록 절차를 그대로 따르십시오."
    ),
    "ja": (
        "この実行は現在のターンが終わると終了(end)し、システムはこの実行を自動的に "
        "再度呼び出すことはありません(will NOT auto re-invoke)。\n"
        "長時間の検証(例: 全体テストスイート)をバックグラウンド(background)に回し、完了 "
        "通知を待ってこのターンを終了しないでください — そうした待機は正当な待機と認識 "
        "されず、無出力の再試行と誤判定されます。検証はこのターン内で同期的に "
        "(synchronously)最後まで実行し、結果(成功/失敗)を確認してから提出してください。\n"
        "確信が持てない場合は、上記のQ登録手順にそのまま従ってください。"
    ),
    "en": (
        "This run ENDS when the current turn ends, and the system will NOT auto "
        "re-invoke it.\n"
        "Do NOT hand off long-running verification (e.g. the full test suite) to the "
        "background and end this turn while waiting for a completion notification — "
        "that kind of wait is not recognized as legitimate and is misjudged as a "
        "silent (no-output) retry. Run verification to completion synchronously "
        "within this turn and confirm the result (pass/fail) before submitting.\n"
        "If you are unsure, follow the Q-registration procedure above as usual."
    ),
}


# ── Continuous (unmanned) work guide ──
# Continuous mode replaces the ordinary Q guide with scope-bounded autonomy:
# routine implementation choices are made by the worker without confirmation, each
# completed step advances to the next, and only genuine scope/information/destructive
# blockers permit a pause or question. This preserves unattended execution without
# framing the worker's authority or ability to stop as absolute.
_CONTINUOUS_TEXT = {
    "ko": (
        "이 작업은 무인(UNMANNED) 연속 작업 체인의 일부입니다. 사람이 지켜보고 있지 않습니다.\n"
        "\n"
        "- 주어진 작업 범위 안의 일반적인 구현 판단은 직접 수행하십시오. 일반적인 구현 방법에 대해 "
        "선택지를 제시하고 사용자에게 선택을 요청하지 말고, 가장 적절한 방법을 선택해 진행하십시오.\n"
        "- 한 단계를 마치면 응답에 동봉된 다음 토큰/멘트로 곧장 다음 단계를 진행하십시오.\n"
        "- 작업 범위 안의 일반적이고 되돌릴 수 있는 판단에 대해서는 사용자 확인을 기다리지 말고 "
        "자율적으로(autonomously) 조사, 수정, 검증하십시오.\n"
        "- 장시간 검증(예: 전체 테스트 스위트)을 백그라운드(background)로 넘기고 완료 알림을 기다리며 "
        "현재 프로세스/턴을 끝내지 마십시오. 이 시스템에서는 그런 백그라운드+알림 대기가 정당한 대기로 "
        "인식되지 않고 무출력 재시도로 오판됩니다. 검증은 현재 프로세스 안에서 동기적으로(synchronously) "
        "끝까지 실행해 결과(성공/실패)를 확인한 뒤에만 다음 단계로 진행하십시오.\n"
        "- 요청된 범위를 벗어나는 변경이 필요하거나, 필요한 정보를 자체 조사로도 확보할 수 없거나, "
        "명시적으로 승인되지 않은 파괴적·비가역적 작업이 필요한 경우에만 중단하거나 질의하십시오.\n"
        "- 결과의 품질은 제공된 정보량에 의존합니다. 사용자는 이 점을 수락하고 연속 작업을 개시했습니다."
    ),
    "ja": (
        "この作業は無人(UNMANNED)連続作業チェーンの一部です。人は見ていません。\n"
        "\n"
        "- 与えられた作業範囲内の通常の実装判断は自分で行ってください。通常の実装方法について選択肢を示して"
        "ユーザーに選択を求めず、最適な方法を選んで進めてください。\n"
        "- 1ステップを終えたら、応答に同梱された次のトークン/メンションでそのまま次のステップへ進んでください。\n"
        "- 作業範囲内の通常かつ元に戻せる判断ではユーザーの確認を待たず、自律的に(autonomously)調査、修正、"
        "検証してください。\n"
        "- 長時間の検証（例: 全体テストスイート）をバックグラウンド(background)に回し、完了通知を待って"
        "現在のプロセス/ターンを終了しないでください。このシステムでは、そうしたバックグラウンド+通知待ちは"
        "正当な待機と認識されず、無出力の再試行と誤判定されます。検証は現在のプロセス内で同期的に"
        "(synchronously)最後まで実行し、結果（成功/失敗）を確認してから次のステップへ進んでください。\n"
        "- 要求範囲外の変更が必要な場合、必要情報を自力の調査でも得られない場合、または明示的に承認されていない"
        "破壊的・不可逆な作業が必要な場合に限り、中断または質問してください。\n"
        "- 結果の品質は提供された情報量に依存します。ユーザーはこれを承諾して連続作業を開始しました。"
    ),
    "en": (
        "This task is part of an UNMANNED continuous work chain. No human is watching.\n"
        "\n"
        "- Make routine implementation decisions independently within the requested scope. "
        "Do not ask the user to choose among ordinary implementation alternatives; select the "
        "most appropriate approach and proceed.\n"
        "- After completing one step, continue straight to the next one using the next "
        "token/mention enclosed in the response.\n"
        "- For routine, reversible decisions within scope, do not wait for user confirmation; "
        "investigate, modify, and verify autonomously.\n"
        "- Do not hand off long-running verification (e.g. the full test suite) to the "
        "background and end the current process/turn while waiting for a completion "
        "notification. This system does not recognize that kind of background-plus-notification "
        "wait as legitimate — it is misjudged as a silent (no-output) retry. Run verification to "
        "completion synchronously within the current process and confirm the result (pass/fail) "
        "before proceeding to the next step.\n"
        "- Pause or raise a question only when the work requires a change outside the requested "
        "scope, required information cannot be obtained through investigation, or a destructive "
        "or irreversible action has not been explicitly authorized.\n"
        "- Output quality depends on the amount of information provided. The user accepted "
        "this and started the continuous run."
    ),
}


# AI review mode: a continuous run the user launched
# with AI review mode ON. Review mode is NOT "go" yet — it is the PRE-FLIGHT Q-registration
# phase. Before the unmanned auto-run starts, the worker reads everything and registers any
# clarifying questions (Q); it does NOT produce the next document and does NOT advance the
# chain. The "create the next document (action:new)" guidance is therefore REMOVED in this
# phase and replaced by Q-registration guidance (reviewer feedback: "review mode is not go
# yet, it is pre-flight Q-registration time; drop the new-document guidance and show Q guidance").
#
# No-Q case (reviewer asked for ideas): if the worker has nothing to ask, it must still NOT
# auto-proceed — instead it registers a single "review done, nothing blocking, asking to confirm"
# acknowledgement Q (a review summary + plan). Either way the review phase ends paused on a
# human go-gate: the human reads the Qs / the ack and gives the explicit go (turns review
# mode off → the non-review auto-run takes over). This keeps review mode from ever being a
# silent no-op and keeps the human checkpoint that review mode exists to provide.
_CONTINUOUS_REVIEW_TEXT = {
    "ko": (
        "이 작업은 [AI 검토 모드]로 개시된 무인(UNMANNED) 연속 작업 체인의 **사전 검토 단계**입니다.\n"
        "아직 본 작업(go)을 실행할 때가 아니라, 무인 자동 실행 전에 **질의(Q)를 미리 등록**하는 시간입니다.\n"
        "\n"
        "- 이 단계에서는 다음 산출물을 **만들지 마십시오** — 새 문서를 생성·등록하지 않습니다(작업 지시·리포트 작성 금지).\n"
        "- 먼저 참조 문서(요건·이전 단계 산출물·결정된 시퀀스)를 끝까지 읽고, 무인으로 진행하기 전에 사람이 "
        "풀어줘야 할 의문·모호함·결함을 찾으십시오.\n"
        "- 막는 의문이 있으면 추측하지 말고 q 엔드포인트(POST .../q/<문서>/questions)로 **Q(질의)를 등록**하십시오. "
        "선택지를 제시하지 말고, 보기가 필요하면 `options`를 가진 Q 1건으로 등록하십시오. "
        "체인은 사람이 답할 때까지 멈춰 기다립니다.\n"
        "- 막는 의문이 **하나도 없더라도** 임의로 진행하지 말고, 같은 q 엔드포인트로 **'검토 완료 — 막는 의문 없음 — "
        "이대로 진행해도 되는지 확인 요청'** Q를 한 건 등록하십시오(검토 요약과 진행 계획을 본문에 담아). 그러면 "
        "사람이 검토 결과를 보고 **명시적으로 go**(검토 모드 해제 후 진행)를 줄 수 있습니다.\n"
        "- 어느 경우든 검토 단계는 **사람의 go가 있을 때까지 다음 단계로 넘어가지 않습니다.**"
    ),
    "ja": (
        "この作業は[AIレビューモード]で開始された無人(UNMANNED)連続作業チェーンの**事前レビュー段階**です。\n"
        "まだ本作業(go)を実行する時ではなく、無人自動実行の前に**質問(Q)を事前登録**する時間です。\n"
        "\n"
        "- この段階では次の成果物を**作成しないでください** — 新規文書を生成・登録しません(作業指示・レポート作成禁止)。\n"
        "- まず参照文書(要件・前ステップの成果物・決定済みシーケンス)を最後まで読み、無人で進める前に人が"
        "解消すべき疑問・曖昧さ・欠陥を洗い出してください。\n"
        "- 行き詰まる疑問があれば推測せず、qエンドポイント(POST .../q/<文書>/questions)で**Q(質問)を登録**してください。"
        "選択肢を提示せず、選択肢が必要な場合は`options`を持つQ 1件として登録してください。"
        "チェーンは人が答えるまで停止して待機します。\n"
        "- 行き詰まる疑問が**一つも無くても**勝手に進めず、同じqエンドポイントで**「レビュー完了 — 阻む疑問なし — "
        "このまま進めてよいか確認依頼」**のQを1件登録してください(レビュー要約と進行計画を本文に含めて)。そうすれば"
        "人がレビュー結果を見て**明示的にgo**(レビューモード解除後に進行)を出せます。\n"
        "- いずれの場合もレビュー段階は**人のgoがあるまで次のステップへ進みません。**"
    ),
    "en": (
        "This task is the PRE-FLIGHT REVIEW phase of an UNMANNED continuous work chain the "
        "user launched with [AI review mode] ON.\n"
        "This is NOT 'go' yet — it is the time to register clarifying questions (Q) BEFORE the "
        "unmanned auto-run starts.\n"
        "\n"
        "- Do NOT produce the next deliverable in this phase — do not create or register a new "
        "document (no work instruction, no report).\n"
        "- First read the reference documents (requirements, previous steps' output, the decided "
        "sequence) end to end, and surface any ambiguity/defect a human should resolve before "
        "the run proceeds unmanned.\n"
        "- If a blocking question remains, do NOT guess — register a Q at the q endpoint "
        "(POST .../q/<doc>/questions). Do not present choices; if alternatives are needed, "
        "register ONE Q carrying them in its `options`. "
        "The chain idles until the human answers.\n"
        "- Even if you have NO blocking question, do NOT proceed on your own: register a single "
        "'review complete — no blockers — requesting confirmation to proceed' Q at the same q "
        "endpoint (include a review summary and your plan in the body). The human then reads "
        "the review and gives the explicit go (turns review mode off → the run proceeds).\n"
        "- In every case the review phase does NOT move to the next step until the human gives "
        "the go."
    ),
}


def _continuous_guide_body(locale: str = "ko", review_mode: bool = False) -> str:
    """Continuous-mode replacement for the Clarification guide.

    ``review_mode`` (AI review mode): in review mode this returns the
    pre-flight Q-registration block (no "create the next document" guidance) — the worker
    registers Qs and the chain waits for the human go. ``build_mention`` additionally embeds
    a ready-to-send Q POST via ``_continuous_review_guide_body``; this text-only form is for
    the workflow-decision mention and the bottom Reminder, where no concrete POST is embedded.
    """
    loc = template_provision.normalize_locale(locale)
    if review_mode:
        return _CONTINUOUS_REVIEW_TEXT[loc]
    return _CONTINUOUS_TEXT[loc]


# Short ko/ja/en line repeated at the very bottom of a review-phase mention (recency).
_CONTINUOUS_REVIEW_REMINDER = {
    "ko": (
        "⚠️ 검토 단계입니다 — 새 문서를 만들지 마십시오. 막는 의문은 Q로 등록하고(POST {post}), "
        "막는 의문이 없으면 '검토 완료·진행 확인' Q를 남긴 뒤 사람의 go를 기다리십시오."
    ),
    "ja": (
        "⚠️ レビュー段階です — 新規文書を作成しないでください。阻む疑問はQで登録し(POST {post})、"
        "阻む疑問が無ければ「レビュー完了・進行確認」のQを残して人のgoを待ってください。"
    ),
    "en": (
        "⚠️ Review phase — do NOT create a new document. Register any blocking question as a Q "
        "(POST {post}); if you have none, leave a 'review complete · confirm to proceed' Q and "
        "wait for the human go."
    ),
}


def _continuous_review_guide_body(
    base: str, anchor_doc_id: str, raw_token: str, locale: str = "ko"
) -> str:
    """Pre-flight review block + the Q-registration POST address.

    Review mode replaces the action:new "Artifact registration" guidance with Q registration.
    The POST address is anchored at the worker's bound document and carries the worker
    token; the body format/example lives behind the `question` help item (the earlier change
    set 3 — D-0003 §3-2 "move the question-registration example into the help").
    """
    loc = template_provision.normalize_locale(locale)
    pointer = _QUESTION_FORMAT_POINTER[loc].format(url=f"{base}/help/items/question/register")
    return (
        f"{_CONTINUOUS_REVIEW_TEXT[loc]}\n"
        "\n"
        f"POST {base}/q/{anchor_doc_id}/questions\n"
        f"Authorization: Bearer {raw_token}\n"
        f"{pointer}\n"
        "\n"
        f"{_question_precheck(base, anchor_doc_id, loc)}"
    )


def _continuous_review_reminder(base: str, anchor_doc_id: str, locale: str = "ko") -> str:
    loc = template_provision.normalize_locale(locale)
    post = f"{base}/q/{anchor_doc_id}/questions"
    return _CONTINUOUS_REVIEW_REMINDER[loc].format(post=post)


def _clarification_guide_body(
    base: str,
    anchor_doc_id: str,
    raw_token: str,
    locale: str = "ko",
    is_edit: bool = False,
) -> str:
    loc = template_provision.normalize_locale(locale)
    txt = _CLARIFY_TEXT[loc]
    pointer = _QUESTION_FORMAT_POINTER[loc].format(url=f"{base}/help/items/question/register")
    body = (
        f"{txt['lead']}\n"
        f"POST {base}/q/{anchor_doc_id}/questions\n"
        f"Authorization: Bearer {raw_token}\n"
        f"{pointer}\n"
        f"{_question_precheck_brief(base, anchor_doc_id, loc)}\n"
        "\n"
        f"{txt['warn']}"
    )
    # (edit) mentions additionally carry
    # the turn-end / no-background-wait addendum after the Q guidance above.
    if is_edit:
        body += f"\n\n{_EDIT_TURN_END_TEXT[loc]}"
    return body


def _no_choices_reminder(
    base: str,
    anchor_doc_id: str,
    locale: str = "ko",
    is_edit: bool = False,
) -> str:
    """Recency repeat of the no-choices guard for the bottom of a long prompt."""
    loc = template_provision.normalize_locale(locale)
    post = f"POST {base}/q/{anchor_doc_id}/questions"
    text = _REMINDER_TEXT[loc].format(post=post)
    # (edit) mentions repeat the turn-end /
    # no-background-wait addendum here too, at the bottom-of-prompt recency slot.
    if is_edit:
        text += f"\n\n{_EDIT_TURN_END_TEXT[loc]}"
    return text
