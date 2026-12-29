"""The commit message every report submission carries: one ASCII line of at most 200 characters, or a message in the
project's own style."""
import pytest

from flowgate.delivery.report.commit import commit_message
from flowgate.shared import commit_style
from testkit.seed.commit_styles import MESSAGE, STYLE, default_words


@pytest.mark.parametrize("raw, expected", [
    ("fix(git): use fix/feat", "fix(git): use fix/feat"),
    ("  fix:   spaced \t words  ", "fix: spaced words"),
    ("x" * 200, "x" * 200),
])
def test_a_one_line_ascii_message_is_kept_with_its_spaces_folded(raw, expected):
    assert commit_message.validate(raw) == expected


@pytest.mark.parametrize("raw", [None, "", "   ", "한글 메시지", "first\nsecond", "first\rsecond", "x" * 201])
def test_a_message_that_is_empty_not_ascii_multi_line_or_too_long_is_refused(raw):
    with pytest.raises(ValueError, match="commit_message is required"):
        commit_message.validate(raw)


@pytest.mark.parametrize("raw", [MESSAGE, "fix(git): use fix/feat", "wip", "가" * 200])
def test_a_message_in_the_projects_style_is_taken_as_it_was_written(raw):
    assert commit_message.validate_styled(raw) == raw


@pytest.mark.parametrize("raw, words", [
    (None, "is required"), (" \n ", "is required"), ("가" * 201, "longer than 200"),
    ("가\n\n" + "나" * 5001, "longer than 5000"), ("bell \x07", "control character"),
    ("가\n\n나\v", "control character")])
def test_a_styled_message_is_refused_for_its_size_or_its_characters_and_told_the_style(raw, words):
    with pytest.raises(ValueError, match=words) as refused:
        commit_message.validate_styled(raw)

    told = commit_message.refusal_message(STYLE, refused.value, "ko")
    assert words in told and told.endswith(commit_style.section(STYLE, "ko")) and default_words(told) == []


def test_without_a_style_the_refusal_is_the_default_one():
    assert commit_message.refusal_message("", ValueError("anything"), "ko") == commit_message.ERROR_MESSAGE
