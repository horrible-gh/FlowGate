"""Texts of reasons the database keeps, chosen when they are shown. Stored values never change.

Only a text a fixed code path wrote is replaced. What an AI or a person wrote, and what an older row stored without
the code or values to build it again, is shown as stored.

Lowest layer: it imports no other server package.
"""
from __future__ import annotations

from typing import Optional

from flowgate.shared import locale as request_locale

# ── why a question is a person's (``responder_error_message``) ──────────────────

# The first line of a policy hand-off starts with it. It is a stored format: readers match these characters.
POLICY_PREFIX = "[방침 항목] "
POLICY_PREFIXES = {"ko": POLICY_PREFIX, "en": "[Policy item] ", "ja": "[方針項目] "}
# The responder's escalation: its message is the AI's own text.
USER_DECISION_CODE = "user_decision_required"
# ``responder_error_code`` -> the text of a code only fixed texts are written with.
RESPONDER_MESSAGES = {
    "no_independent_responder": {
        "ko": "질문한 AI와 다른 켜진 AI가 없어 자동 답변을 맡길 수 없습니다(설정·인프라 문제: AI를 하나 더 "
              "켜거나 카드의 검수 AI를 지정하십시오). 사람의 답을 기다립니다.",
        "en": "No enabled AI other than the asking one is available, so the question cannot be answered "
              "automatically (setup or infrastructure problem: enable one more AI or set the card's review AI). "
              "Waiting for a person's answer.",
        "ja": "質問したAI以外に有効なAIがないため、自動回答を任せられません（設定・インフラの問題: AIをもう1つ"
              "有効にするか、カードのレビューAIを指定してください）。人の回答を待っています。",
    },
    "asker_unknown": {
        "ko": "질문한 AI를 알 수 없어 그와 다른 답변 AI를 고를 수 없습니다(설정·인프라 문제). 사람의 답을 기다립니다.",
        "en": "The asking AI is unknown, so a different answering AI cannot be chosen (setup or infrastructure "
              "problem). Waiting for a person's answer.",
        "ja": "質問したAIが分からないため、別の回答AIを選べません（設定・インフラの問題）。人の回答を待っています。",
    },
    "card_settings_unreadable": {
        "ko": "카드의 역할 설정을 읽지 못해 답변 AI를 고를 수 없습니다(설정·인프라 문제). 사람의 답을 기다립니다.",
        "en": "The card's role settings could not be read, so no answering AI can be chosen (setup or "
              "infrastructure problem). Waiting for a person's answer.",
        "ja": "カードの役割設定を読み込めないため、回答AIを選べません（設定・インフラの問題）。人の回答を待っています。",
    },
    "stopped_by_user": {
        "ko": "Q 답변 중에 사람이 실행을 중지해 사람 차례로 넘어왔습니다.",
        "en": "A person stopped the run while the question was being answered, so it is now a person's turn.",
        "ja": "Qの回答中に人が実行を停止したため、人の番になりました。",
    },
    "interrupted": {
        "ko": "답변 실행이 답변을 등록하기 전에 서버가 다시 시작되어 중단되었습니다. 질문의 [AI 답변 요청]으로 "
              "다시 맡기십시오.",
        "en": "The server restarted before the answering run registered an answer. Use [Ask an AI] on the question "
              "to send it again.",
        "ja": "回答の実行が回答を登録する前にサーバーが再起動したため中断されました。質問の［AI に回答を依頼］で"
              "もう一度依頼してください。",
    },
}


def responder_message(error_code: Optional[str], message: Optional[str], locale: Optional[str]) -> Optional[str]:
    """The stored hand-off ``message`` as ``locale`` shows it. An empty one stays empty."""
    if not message:
        return message
    locale = request_locale.normalize(locale)
    if error_code == USER_DECISION_CODE:
        if message.startswith(POLICY_PREFIX):
            return POLICY_PREFIXES[locale] + message[len(POLICY_PREFIX):]
        return message
    texts = RESPONDER_MESSAGES.get(error_code)
    return texts[locale] if texts else message


# ── why an AI conflict resolver or a merge check failed ─────────────────────────

AI_FAILURES = {
    "not_registered": {
        "ko": "AI 실행 등록 전에 중단되었습니다",
        "en": "Stopped before the AI run was registered",
        "ja": "AI実行の登録前に中断されました",
    },
    "failed": {"ko": "AI 실행 실패: {detail}", "en": "AI run failed: {detail}", "ja": "AI実行失敗: {detail}"},
    "failed_exit": {
        "ko": "AI 실행 실패 (exit code {exit_code}): {detail}",
        "en": "AI run failed (exit code {exit_code}): {detail}",
        "ja": "AI実行失敗（exit code {exit_code}）: {detail}",
    },
    "no_detail": {"ko": "실행 실패", "en": "execution failed", "ja": "実行失敗"},
}
MERGE_CHECK_TEXTS = {
    "checker": {"ko": "검사", "en": "check", "ja": "検査"},
    "message": {"ko": "검사 실패", "en": "check failed", "ja": "検査失敗"},
    "no_failure": {"ko": "병합 검사 실패: {status}", "en": "Merge check failed: {status}",
                   "ja": "マージ検査失敗: {status}"},
}
NO_AI_REASONS = {
    "no_other_ai": {"ko": "다른 AI 없음", "en": "No other AI", "ja": "他のAIがありません"},
    "no_available_ai": {"ko": "사용 가능한 AI 없음", "en": "No AI available", "ja": "利用できるAIがありません"},
}
# The stored key that holds a failure's code and values; it never leaves the server.
FAILURE_KEY = "failure"
AI_NOT_REGISTERED = "ai_not_registered"
AI_FAILED = "ai_failed"
CHECK_FAILED = "check_failed"


def failure_text(failure: dict, locale: Optional[str]) -> Optional[str]:
    """The text of a stored failure (its code and values) in ``locale``; None for an unknown code."""
    locale = request_locale.normalize(locale)
    code = failure.get("code")
    if code == AI_NOT_REGISTERED:
        return AI_FAILURES["not_registered"][locale]
    if code == AI_FAILED:
        exit_code = failure.get("exit_code")
        form = AI_FAILURES["failed_exit" if exit_code not in (None, 0) else "failed"][locale]
        return form.format(exit_code=exit_code, detail=failure.get("detail") or AI_FAILURES["no_detail"][locale])
    if code == CHECK_FAILED:
        items = [f"{item.get('checker') or MERGE_CHECK_TEXTS['checker'][locale]} · {item.get('location')}: "
                 f"{item.get('message') or MERGE_CHECK_TEXTS['message'][locale]}"
                 for item in failure.get("failures") or []]
        return "; ".join(items) or MERGE_CHECK_TEXTS["no_failure"][locale].format(status=failure.get("status"))
    return None


def summary_line(text: str) -> str:
    """The one-line form a ``reason_summary`` has."""
    return " ".join(text.split())[:1000]


def merge_attempt(attempt: dict, locale: Optional[str]) -> dict:
    """One attempt of an automatic conflict resolution as ``locale`` shows it (a copy)."""
    locale = request_locale.normalize(locale)
    shown = {key: value for key, value in attempt.items() if key != FAILURE_KEY}
    reason = summary = None
    no_ai = NO_AI_REASONS.get(attempt.get("reason_code"))
    failure = attempt.get(FAILURE_KEY)
    if no_ai and attempt.get("result") in ("no_other_ai", "ai_error"):
        reason = summary = no_ai[locale]
    elif failure:
        text = failure_text(failure, locale)
        if text is not None:
            summary = summary_line(text)
            # A failed check keeps its diagnostic as the reason; only the summary is the server's wording.
            if failure.get("code") != CHECK_FAILED:
                reason = " ".join(text.splitlines())[:2000]
    for key, text in (("reason", reason), ("reason_summary", summary)):
        if text is not None and shown.get(key):
            shown[key] = text
    return shown


def auto_resolve(view: dict, locale: Optional[str]) -> dict:
    """An ``auto_resolve`` block with its attempts in ``locale`` (a copy)."""
    return {**view, "attempts": [merge_attempt(attempt, locale) for attempt in view.get("attempts") or []]}


def resolver_attempt(attempt: Optional[dict], locale: Optional[str]) -> Optional[dict]:
    """A conflict session's last resolver attempt as ``locale`` shows it (a copy)."""
    if not isinstance(attempt, dict):
        return attempt
    shown = {key: value for key, value in attempt.items() if key != FAILURE_KEY}
    failure = attempt.get(FAILURE_KEY)
    text = failure_text(failure, locale) if failure else None
    if text is not None and shown.get("reason_summary"):
        shown["reason_summary"] = summary_line(text)
    return shown
