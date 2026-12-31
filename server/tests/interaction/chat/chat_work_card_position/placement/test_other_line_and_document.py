"""Placing chat work passes over other lines and standalone documents."""
from testkit.seed.chat_card_positions import named, places


def test_a_card_of_another_line_and_a_document_are_passed_over(begin, chat_work, papers):
    work = begin(["r a b", "a x"], {"r": (0, 0), "a": (260, 0), "b": (520, 0), "x": (780, 0)}, "a")
    paper = papers([(1040, 0)])

    chat_work()

    assert named(work) == {"r": (0, 0), "a": (260, 0), "chat": (520, 0), "x": (780, 0), "b": (1300, 0)}
    assert paper.items() <= places(work.flow).items()
