"""The commit message every report submission carries: one ASCII line of at most 200 characters."""
import pytest

from flowgate.delivery.report.commit import commit_message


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
