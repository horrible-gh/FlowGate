"""Rewind a card on the second line before its join."""
from testkit.seed import flow_graph_rewind as rewinds

JOINED = ["r a j c s", "r b j"]
A, B = {"a.txt": "a\n"}, {"b.txt": "b\n"}
AGAIN = "second\n"


def test_a_card_of_the_second_line_is_rewound_before_the_join(begin, rewind, folder):
    work = begin(JOINED, b=B)

    assert len(rewind(work, "b")["reverts"]) == 1

    rewinds.again(work, b={"b2.txt": AGAIN}, a=A)
    assert work.states()["j"] == "done" and rewinds.texts(folder) == {**A, "b2.txt": AGAIN}
