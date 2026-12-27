"""The text of a chat call's edge level at the very end of its prompt.

Every path that hands a chat prompt to an AI (a CLI provider, an API provider, the copied mention) calls
``with_section`` last, after everything else has settled the text: the prompt of a call with a level is the prompt
without one, a blank line, the heading with the name kept in the settings, and the numbered lines. A call without a
level gets its text back as it is.
"""
from __future__ import annotations

import logging
from typing import Optional

from flowgate.interaction.chat.edge import calls, steps
from flowgate.interaction.chat.repository import chat_edge_calls, chat_edge_lines
from flowgate.interaction.chat.runtime import settings

_log = logging.getLogger(__name__)

LANGUAGES = ("ko", "en", "ja")
KEPT = "_chat_edge_section"      # the call's own copy: a second provider of one run gets the text the first one got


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
    try:
        level = (chat_edge_calls.get(token_id) or {}).get("level")
        if level not in settings.EDGE_LEVEL_DOMAIN or level == settings.EDGE_LEVEL_DEFAULT:
            return ""
        lines = _lines(level, flow_id)
    except Exception:  # noqa: BLE001 -- a setting must never stop a chat
        _log.warning("chat edge lines unavailable; the call has no level (token_id=%s)", token_id, exc_info=True)
        calls.fell_back(token_id)
        return ""
    if not lines:
        return ""
    numbered = [f"{number}. {line['text_' + language].strip()}" for number, line in enumerate(lines, start=1)]
    return "\n".join([f"## {settings.edge_context_name()}", *numbered])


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
