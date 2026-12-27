"""The server side of the level 「강」 (high): with a step missing, the chat AI changes no source and runs no work card.

Every path on which a chat AI changes the source asks ``source_refusal`` after its own mode and permission checks; the
card runs ask ``card_guard``. Only a call whose level is high is judged, on the Flow of its token: a signed-in person,
a card worker and a reviewer pass as before. A call started with [allow this time] passes, which uses the allowance up.

Passing is no change yet: the path tells ``source_changed`` once its change is there. A command that may change files
is told when it starts (``command_starts``), since what it writes is not known.
"""
from __future__ import annotations

import logging
from typing import Optional

from flowgate.account.identity.tokens import chat_mode
from flowgate.infra.db.connection import now_iso
from flowgate.interaction.chat.edge import allowance, steps, turn_view
from flowgate.interaction.chat.repository import chat_edge_calls
from flowgate.workspace.conversation.repository import conversation_turns as turn_store

_log = logging.getLogger(__name__)

HIGH = "high"
SOURCE_CHANGE, CARD_RUN = "source_change", "card_run"
STEP_MISSING = "chat_edge_step_missing"
CHECK_FAILED = "chat_edge_check_failed"
EDIT_MODE_REQUIRED = "chat_edit_mode_required"

_STEP_NAMES = {
    "ko": {steps.REQUIREMENT: "요구사항/버그", steps.INVESTIGATION: "조사", steps.DESIGN: "설계"},
    "en": {steps.REQUIREMENT: "Requirement/Bug", steps.INVESTIGATION: "Investigation", steps.DESIGN: "Design"},
    "ja": {steps.REQUIREMENT: "要件/バグ", steps.INVESTIGATION: "調査", steps.DESIGN: "設計"},
}
_MESSAGES = {
    "ko": {
        (STEP_MISSING, SOURCE_CHANGE): "「강」에서는 빠진 단계가 있으면 소스를 고칠 수 없습니다. 빠진 단계: {steps}. "
                                       "다시 시도하지 말고, 빠진 단계와 [이번만 허용] 버튼을 사용자에게 알리세요.",
        (STEP_MISSING, CARD_RUN): "「강」에서는 빠진 단계가 있으면 작업 카드를 실행할 수 없습니다. 빠진 단계: {steps}. "
                                  "다시 시도하지 말고, 빠진 단계와 [이번만 허용] 버튼을 사용자에게 알리세요.",
        (CHECK_FAILED, SOURCE_CHANGE): "빠진 단계가 있는지 확인하지 못해 「강」에서는 소스를 고칠 수 없습니다. "
                                       "다시 시도하지 말고, 확인하지 못한 것과 [이번만 허용] 버튼을 사용자에게 알리세요.",
        (CHECK_FAILED, CARD_RUN): "빠진 단계가 있는지 확인하지 못해 「강」에서는 작업 카드를 실행할 수 없습니다. "
                                  "다시 시도하지 말고, 확인하지 못한 것과 [이번만 허용] 버튼을 사용자에게 알리세요.",
        EDIT_MODE_REQUIRED: "이 채팅은 읽기 모드라 소스를 고칠 수 없습니다.",
    },
    "en": {
        (STEP_MISSING, SOURCE_CHANGE): "At the level \"High\" the source cannot be changed while a step is missing. "
                                       "Missing: {steps}. Do not retry; tell the user which step is missing and about "
                                       "the [Allow this time] button.",
        (STEP_MISSING, CARD_RUN): "At the level \"High\" work cards cannot be run while a step is missing. "
                                  "Missing: {steps}. Do not retry; tell the user which step is missing and about "
                                  "the [Allow this time] button.",
        (CHECK_FAILED, SOURCE_CHANGE): "It could not be checked whether a step is missing, so at the level \"High\" the "
                                       "source cannot be changed. Do not retry; tell the user that the check failed "
                                       "and about the [Allow this time] button.",
        (CHECK_FAILED, CARD_RUN): "It could not be checked whether a step is missing, so at the level \"High\" work "
                                  "cards cannot be run. Do not retry; tell the user that the check failed and about "
                                  "the [Allow this time] button.",
        EDIT_MODE_REQUIRED: "This chat is in read mode, so it cannot change the source.",
    },
    "ja": {
        (STEP_MISSING, SOURCE_CHANGE): "「強」では抜けている段階があるとソースを直せません。抜けている段階: {steps}。"
                                       "再試行せず、抜けている段階と[今回だけ許可]ボタンをユーザーに伝えてください。",
        (STEP_MISSING, CARD_RUN): "「強」では抜けている段階があると作業カードを実行できません。抜けている段階: {steps}。"
                                  "再試行せず、抜けている段階と[今回だけ許可]ボタンをユーザーに伝えてください。",
        (CHECK_FAILED, SOURCE_CHANGE): "抜けている段階があるか確認できなかったため、「強」ではソースを直せません。"
                                       "再試行せず、確認できなかったことと[今回だけ許可]ボタンをユーザーに伝えてください。",
        (CHECK_FAILED, CARD_RUN): "抜けている段階があるか確認できなかったため、「強」では作業カードを実行できません。"
                                  "再試行せず、確認できなかったことと[今回だけ許可]ボタンをユーザーに伝えてください。",
        EDIT_MODE_REQUIRED: "このチャットは読み取りモードのため、ソースを直せません。",
    },
}


def source_refusal(auth: Optional[dict], needs_write: bool = False) -> Optional[dict]:
    """Why the chat AI behind the token ``auth`` may not change the source now, or None:
    ``{"status", "code", "message", "missing_steps"}``.

    ``needs_write``: the path does not look at the chat's mode itself, so past a missing step it also takes a token that
    may write the source; without one the allowance stays unused."""
    call = high_call(auth)
    if call is None:
        return None
    code, missing = judge(call["group_id"])
    if code is not None:
        if needs_write and chat_mode.source_access(auth) != "read_write":
            return {"status": 403, "code": EDIT_MODE_REQUIRED, "missing_steps": missing,
                    "message": _texts(call["doc_id"])[1][EDIT_MODE_REQUIRED]}
        if not call["allowance_id"]:
            return refused(call, SOURCE_CHANGE, code, missing)
        allowance.use_of(call)
    return None


def high_call(auth: Optional[dict]) -> Optional[dict]:
    """The record of the chat call behind the token when its level is high; None for everyone else."""
    if not auth or auth.get("_is_user_jwt") or auth.get("action_scope") != "chat" or not auth.get("token_id"):
        return None
    call = chat_edge_calls.get(auth["token_id"])
    return call if call is not None and call["level"] == HIGH else None


def judge(flow_id: Optional[str]) -> tuple[Optional[str], list[str]]:
    """``(code, missing steps)`` of the Flow; the code is None when no step is missing."""
    try:
        missing = steps.missing_steps(flow_id)
    except steps.StepsUndecided as exc:
        _log.warning("missing steps of flow %s are undecided; a chat of the level high is refused: %s", flow_id, exc)
        return CHECK_FAILED, []
    return (STEP_MISSING if missing else None), missing


def refused(call: dict, action: str, code: str, missing: list[str]) -> dict:
    """The refusal of ``action``, recorded on the call so that its answer gets the button."""
    chat_edge_calls.update(call["token_id"], now_iso(), blocked_action=action, missing_steps=",".join(missing) or None)
    if call["turn_seq"]:
        turn_view.announce(call["doc_id"], int(call["turn_seq"]))
    names, messages = _texts(call["doc_id"])
    return {"status": 409, "code": code, "missing_steps": missing,
            "message": messages[code, action].format(steps=", ".join(names[step] for step in missing))}


def source_changed(auth: Optional[dict]) -> None:
    """The chat AI behind the token ``auth`` changed the source through the server. Told once the change is there: a
    request that failed, or that left the source as it was, changed nothing. Never raises, since the change stands; one
    that is not recorded is taken for a change made around the server."""
    try:
        call = high_call(auth)
        if call is not None:
            _record_change(call)
    except Exception:  # noqa: BLE001
        _log.warning("a source change of chat token %s was not recorded", (auth or {}).get("token_id"), exc_info=True)


def _record_change(call: dict) -> None:
    if not call["changed_source"]:
        chat_edge_calls.update(call["token_id"], now_iso(), changed_source=1)


def command_starts(token_id: Optional[str]) -> None:
    """A command that may change files starts for the chat token ``token_id``."""
    call = chat_edge_calls.get(token_id) if token_id else None
    if call is not None and call["level"] == HIGH:
        _record_change(call)


def commit_refusal(token_id: Optional[str]) -> Optional[str]:
    """Why the end of the call may not commit what is left in the work folder, or None: its level is high, it had no
    allowance, it changed nothing through the server, and a step is still missing (or that cannot be told)."""
    call = chat_edge_calls.get(token_id) if token_id else None
    if call is None or call["level"] != HIGH or call["allowance_id"] or call["changed_source"]:
        return None
    return STEP_MISSING if judge(call["group_id"])[0] else None


def _texts(doc_id: Optional[str]) -> tuple[dict, dict]:
    language = turn_store.latest_user_locale(doc_id) if doc_id else None
    language = language if language in _MESSAGES else "ko"
    return _STEP_NAMES[language], _MESSAGES[language]
