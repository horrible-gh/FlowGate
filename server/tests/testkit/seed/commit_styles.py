"""The commit message style of a project, and messages written in it.

    commit_styles.write(project)                    # STYLE in the settings of the project
    commit_styles.write(project, mode="default")    # the text is kept, the default format counts again
    commit_styles.default_words(text)               # the words of the default format that are left in a prompt

``project`` is any row that names its project: a project, a Flow, a document.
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


def write(project: dict, style: str = STYLE, mode: str = "custom") -> None:
    from flowgate.workspace.project.repository import projects

    projects.save_commit_message(project["project_id"], {"commit_message_mode": mode, "commit_message_style": style})


def default_words(text: str) -> list[str]:
    return _DEFAULT_WORDS.findall(text)
