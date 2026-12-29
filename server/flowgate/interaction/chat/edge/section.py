"""The text of a chat call's edge level at the very end of its prompt.

Every path that hands a chat prompt to an AI (a CLI provider, an API provider, the copied mention) calls
``with_section`` last, after everything else has settled the text: the prompt of a call with a level is the prompt
without one, a blank line, the heading with the name kept in the settings, and the numbered lines. At the level high
the lines are followed by the marker to leave on a blocked answer; it is kept here, not with the lines in the database,
so that no edit of them takes the button away. A call started with [allow this time] is told last what is allowed. A
call with neither a level nor an allowance gets its text back as it is.
"""
from __future__ import annotations

import logging
from typing import Optional

from flowgate.interaction.chat.edge import calls, steps
from flowgate.interaction.chat.repository import chat_edge_allowances, chat_edge_calls, chat_edge_lines
from flowgate.interaction.chat.runtime import settings
from flowgate.workspace.conversation.repository import conversation_turns as turn_store

_log = logging.getLogger(__name__)

LANGUAGES = ("ko", "en", "ja")
KEPT = "_chat_edge_section"      # the call's own copy: a second provider of one run gets the text the first one got

HIGH = "high"
MARKER_GUIDE = {
    "ko": ("위 규칙 때문에 사용자가 시킨 일을 하지 않았으면, 무엇이 빠졌는지 말하고 답 끝에 다음 표시를 한 줄로 남긴다. "
           "다른 FlowGate 표시가 있으면 그 앞줄에 둔다. `<!--fg-edge-allow: 허용받을 일-->` 「허용받을 일」 자리에는 "
           "「조사 없이 저장 버튼 수정」처럼 짧게 적는다. 서버가 `chat_edge_step_missing`이나 `chat_edge_check_failed`로 "
           "거부하면 같은 요청이나 다른 길로 다시 시도하지 말고 똑같이 한다. 버튼은 FlowGate가 보여 준다."),
    "en": ("If you did not do what the user asked because of the rules above, say what is missing and leave this marker on "
           "one line at the end of your answer, before any other FlowGate marker: `<!--fg-edge-allow: work to allow-->` "
           "Replace \"work to allow\" with a short phrase such as \"Edit the save button without investigation\". If the "
           "server refuses with `chat_edge_step_missing` or `chat_edge_check_failed`, do not retry the request or try "
           "another path; do the same. FlowGate shows the button."),
    "ja": ("上の規則のためにユーザーが頼んだことを行わなかった場合は、何が抜けているかを伝え、回答の最後に次の目印を"
           "一行で残す。ほかのFlowGateの目印があれば、その前の行に置く。`<!--fg-edge-allow: 許可してもらうこと-->` "
           "「許可してもらうこと」には「調査なしで保存ボタンを修正」のように短く書く。サーバーが`chat_edge_step_missing`か"
           "`chat_edge_check_failed`で拒否したら、同じ要求や別の経路で再試行せず、同じようにする。ボタンはFlowGateが"
           "表示する。"),
}
# What a call started with [allow this time] is told: at the level high, at any other level, and the work itself with
# and without the user message ({n}) the blocked answer ({s}) answered.
ALLOWED_HIGH = {
    "ko": ("이 호출은 사용자가 {s}번 답의 [이번만 허용]을 눌러 시작했다. {work}을 이번 한 번은 한다. 빠진 단계가 있거나, "
           "요구사항/버그가 비어 있거나, 요구사항/버그에 없는 일이어도 한다. 그 일을 막은 위 규칙은 이번 한 번 그 일에 "
           "적용하지 않으므로, 다시 거절하거나 허용 표시를 남기지 않는다. 모드의 권한은 그대로이니, 지금 모드로 할 수 "
           "없으면 그렇게 말한다. 그 밖의 일에는 위 규칙을 지킨다."),
    "en": ("The user started this call by pressing [Allow this time] on answer {s}. Do {work} this one time, even if a step "
           "is missing, the Requirement/Bug is empty, or the work is not in the Requirement/Bug. The rules above that "
           "blocked this work do not apply to it this one time, so do not refuse it again or leave the allow marker. What "
           "the mode permits is unchanged; if the current mode does not permit the work, say so. Follow the rules above "
           "for everything else."),
    "ja": ("この呼び出しはユーザーが{s}番の回答の[今回だけ許可]を押して始まった。{work}を今回に限り行う。抜けている段階が"
           "あっても、要件/バグが空でも、要件/バグにないことでも行う。それを止めた上の規則は今回に限りこの作業には"
           "適用しないので、もう一度断ったり許可の目印を残したりしない。モードの権限は変わらないため、今のモードで"
           "できなければそう伝える。それ以外は上の規則を守る。"),
}
ALLOWED = {
    "ko": ("이 호출은 사용자가 {s}번 답의 [이번만 허용]을 눌러 시작했다. 사용자가 허용했으므로 다시 묻지 않고 {work}을 "
           "이어서 한다."),
    "en": ("The user started this call by pressing [Allow this time] on answer {s}. The user has allowed it, so continue "
           "with {work} without asking again."),
    "ja": ("この呼び出しはユーザーが{s}番の回答の[今回だけ許可]を押して始まった。ユーザーが許可したので、聞き直さずに"
           "{work}を続けて行う。"),
}
WORK = {
    "ko": "{n}번 메시지에서 시킨 일 가운데 {s}번 답에서 하지 않은 일",
    "en": "the work that message {n} asked for and answer {s} did not do",
    "ja": "{n}番のメッセージで頼まれたことのうち{s}番の回答で行わなかったこと",
}
WORK_WITHOUT_MESSAGE = {
    "ko": "{s}번 답에서 하지 않은 일",
    "en": "the work that answer {s} did not do",
    "ja": "{s}番の回答で行わなかったこと",
}


class LinesUnreadable(Exception):
    """The level has no line to send, or one of its lines is blank in a language."""


def with_section(prompt: str, call: dict, locale: Optional[str]) -> str:
    """``prompt`` with the section of the chat call ``call`` (its ``token_id`` and ``group_id``) at its end."""
    token_id = call.get("token_id")
    if not prompt or not token_id:
        return prompt
    kept = call.get(KEPT)
    if kept is None or kept[0] != token_id:
        language = locale if locale in LANGUAGES else LANGUAGES[0]
        kept = call[KEPT] = (token_id, _section(token_id, call.get("group_id"), language))
    if not kept[1]:
        return prompt
    ending = len(prompt) - len(prompt.rstrip("\n"))
    return prompt + "\n" * max(0, 2 - ending) + kept[1]


def _section(token_id: str, flow_id: Optional[str], language: str) -> str:
    call = None
    lines: list[str] = []
    try:
        call = chat_edge_calls.get(token_id)
        level = (call or {}).get("level")
        if level in settings.EDGE_LEVEL_DOMAIN and level != settings.EDGE_LEVEL_DEFAULT:
            lines = _level_text(level, flow_id, language)
    except Exception:  # noqa: BLE001 -- a setting must never stop a chat
        _log.warning("chat edge lines unavailable; the call has no level (token_id=%s)", token_id, exc_info=True)
        calls.fell_back(token_id)
        call = {**call, "level": settings.EDGE_LEVEL_DEFAULT} if call else None
    allowed = _allowed(call, language)
    return "\n\n".join(part for part in ("\n".join(lines), allowed) if part)


def _level_text(level: str, flow_id: Optional[str], language: str) -> list[str]:
    lines = _lines(level, flow_id)
    if not lines:
        return []
    numbered = [f"{number}. {line['text_' + language].strip()}" for number, line in enumerate(lines, start=1)]
    return [f"## {settings.edge_context_name()}", *numbered, *(["", MARKER_GUIDE[language]] if level == HIGH else [])]


def _allowed(call: Optional[dict], language: str) -> str:
    """What a call started with [allow this time] is told; empty for every other call. The numbers alone name the work:
    the words the AI asked with never go into a prompt."""
    if not call or not call.get("allowance_id"):
        return ""
    try:
        allowed = chat_edge_allowances.get(call["allowance_id"])
        blocked = chat_edge_calls.get(allowed["blocked_token_id"])
        message = _live_message(allowed["doc_id"], int(blocked["request_seq"] or 0))
    except Exception:  # noqa: BLE001 -- a setting must never stop a chat
        _log.warning("the allowance of chat token %s was not told", call.get("token_id"), exc_info=True)
        return ""
    numbers = {"s": int(allowed["turn_seq"]), "n": message}
    work = (WORK if message else WORK_WITHOUT_MESSAGE)[language].format(**numbers)
    return (ALLOWED_HIGH if call["level"] == HIGH else ALLOWED)[language].format(work=work, **numbers)


def _live_message(doc_id: str, seq: int) -> int:
    """``seq`` while the user has not deleted that message, else 0."""
    turn = turn_store.get_turn(doc_id, seq) if seq > 0 else None
    return seq if turn is not None and not turn.get("deleted_at") else 0


def _lines(level: str, flow_id: Optional[str]) -> list[dict]:
    """The lines of ``level`` to send now. A line that is sent only when a step is missing stays out unless one is
    known to be missing; that is no failure, a missing or blank line is one."""
    rows = chat_edge_lines.of_level(level)
    if not rows or any(not str(row["text_" + language] or "").strip() for row in rows for language in LANGUAGES):
        raise LinesUnreadable(level)
    if any(row["only_when_step_missing"] for row in rows) and not _step_missing(flow_id):
        return [row for row in rows if not row["only_when_step_missing"]]
    return rows


def _step_missing(flow_id: Optional[str]) -> bool:
    try:
        return bool(steps.missing_steps(flow_id))
    except steps.StepsUndecided as exc:
        _log.warning("missing steps of flow %s are undecided; the order line is left out: %s", flow_id, exc)
        return False
