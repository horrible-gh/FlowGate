"""Commit messages written in a project's own style: what is kept, what is refused and how a prompt carries the style."""
import json

import pytest

from flowgate.shared import commit_style
from testkit.seed.commit_styles import BODY, MESSAGE, STYLE, SUBJECT


@pytest.mark.parametrize("raw, expected", [
    pytest.param(MESSAGE, MESSAGE, id="as-written"),
    pytest.param(f"\n \n  {SUBJECT}  \r\n{BODY}\n \n".replace("\n-", "\r\n-"), MESSAGE, id="other-line-breaks"),
    pytest.param("one\ntwo", "one\n\ntwo", id="blank-line-is-added-after-the-subject"),
    pytest.param("one\n \n\ntwo  \n \t\n  indented \t", "one\n\n\ntwo  \n \t\n  indented \t", id="body-keeps-its-lines"),
    pytest.param("  \n\t\n", "", id="blank"),
    pytest.param(None, "", id="missing"),
])
def test_a_message_keeps_its_lines_and_loses_only_the_blank_ones_around_it(raw, expected):
    assert commit_style.clean(raw) == expected
    assert commit_style.clean(expected) == expected
    subject, body = commit_style.split(expected)
    assert expected == (f"{subject}\n\n{body}" if body else subject) and "\n" not in subject


@pytest.mark.parametrize("message, problem", [
    (MESSAGE, None),
    ("가" * 200 + "\n\n" + "나" * 5000, None),
    ("", commit_style.EMPTY),
    ("가" * 201, commit_style.SUBJECT_TOO_LONG),
    ("가\n\n" + "나" * 5001, commit_style.BODY_TOO_LONG),
    ("bell \x07", commit_style.CONTROL_CHARACTER),
    ("half \ud800", commit_style.CONTROL_CHARACTER),
    # Characters that also count as space at the end of a line, or as a blank line.
    ("subject\v\n\nbody", commit_style.CONTROL_CHARACTER),
    ("subject\n\nbody\f\nmore", commit_style.CONTROL_CHARACTER),
    ("subject\n\nbody\n\x85", commit_style.CONTROL_CHARACTER),
    ("\x1c\nsubject", commit_style.CONTROL_CHARACTER),
    ("subject\r\n\r\n\tbody\t\u2028more", None),
])
def test_only_the_size_and_the_characters_of_a_message_are_judged(message, problem):
    assert commit_style.problem(message) == problem


def test_a_message_that_may_not_be_refused_is_cut_to_what_is_taken():
    fitted = commit_style.fit("가" * 300 + "\n" + "나" * 6000)

    assert commit_style.split(fitted) == ("가" * 200, "나" * 5000)
    assert commit_style.problem(fitted) is None and commit_style.fit(" \n ") == ""


@pytest.mark.parametrize("locale, title", [("ko", "[커밋 메시지 스타일]"), ("en", "[Commit message style]"),
                                           ("ja", "[コミットメッセージスタイル]"), (None, "[Commit message style]")])
def test_the_section_of_a_prompt_ends_with_the_style_as_it_was_written(locale, title):
    section = commit_style.section(STYLE, locale)

    assert commit_style.heading(locale) == title
    assert section.startswith(title + "\n") and section.endswith("\n\n" + STYLE)


@pytest.mark.parametrize("meta, marked", [
    ({commit_style.MARK: True}, True), (json.dumps({commit_style.MARK: True}), True),
    ({commit_style.MARK: "yes"}, False), ("{broken", False), (None, False)])
def test_a_document_is_marked_by_its_meta(meta, marked):
    assert commit_style.is_marked({"meta": meta}) is marked
