"""A chat work card takes the next place after the preceding card."""
import pytest

from testkit.seed.chat_card_positions import named, places


@pytest.mark.parametrize("main, at, expected", [
    ("r a", {}, (520, 0)),
    ("r a b c", {"r": (0, 0), "a": (260, 0), "b": (520, 0), "c": (520, 160)}, (260, 160)),
    ("r a", {"r": (0, 0), "a": (0, 160)}, (0, 320)),
    ("r a", {"r": (0, 0), "a": (500, 300)}, (760, 300)),
], ids=["one line", "second line", "vertical", "the card before was moved"])
def test_the_card_is_drawn_right_after_the_card_before_it(begin, chat_work, main, at, expected):
    work = begin([main], at, *main.split()[1:])
    before = {alias: places(work.flow)[key] for alias, key in work.keys.items()}

    chat_work()

    assert named(work) == {**before, "chat": expected}
