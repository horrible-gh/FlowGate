"""The commit message style of a person, and messages written in it.

    commit_styles.write(user)                    # the person writes STYLE in their chat settings
    commit_styles.write(user, mode="default")    # the text is kept, the default format counts again
    commit_styles.default_words(text)            # the words of the default format that are left in a prompt
"""
from __future__ import annotations

import re

STYLE = "[시작] 처럼 대괄호로 시작하고 한국어로 쓴다.\n본문은 목록으로 쓴다."
SUBJECT = "[시작] 폴더 정리 전에 문서 쓰기 게이트 등록"
# Spaces at the end of a line and two blank lines that follow each other: Git drops and joins them unless it is told to
# keep the message as it is.
BODY = "- 게이트를 먼저 등록한다  \n\n\n- 폴더는 다음에\t\n  옮긴다"
MESSAGE = f"{SUBJECT}\n\n{BODY}"

_DEFAULT_WORDS = re.compile(r"type\(scope\)|English \(ASCII\)|English line|English, |영어\(ASCII\)|英語\(ASCII\)|one-line commit")


def write(user: dict, style: str = STYLE, mode: str = "custom") -> None:
    from flowgate.interaction.chat.repository import user_chat_commit_style

    user_chat_commit_style.upsert(user["user_id"], mode, style, "2026-01-01T00:00:00Z")


def default_words(text: str) -> list[str]:
    return _DEFAULT_WORDS.findall(text)
