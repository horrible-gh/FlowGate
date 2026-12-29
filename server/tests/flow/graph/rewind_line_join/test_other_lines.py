"""``POST /runs/{run_id}/nodes/{node_key}/time-machine`` on a line before its join, one of three lines and the card
the lines leave from, and what the source holds once the cards are done again."""
from testkit.seed import flow_graph_rewind as rewinds

JOINED = ["r a j c s", "r b j"]             # a on the first line, b on the second, c after their join
THREE = ["r a j s", "r b j", "r c j"]
A, B, C = {"a.txt": "a\n"}, {"b.txt": "b\n"}, {"c.txt": "c\n"}
AGAIN = "second\n"


def test_a_card_of_the_second_line_is_rewound_before_the_join(begin, rewind, folder):
    work = begin(JOINED, b=B)

    assert len(rewind(work, "b")["reverts"]) == 1

    rewinds.again(work, b={"b2.txt": AGAIN}, a=A)
    assert work.states()["j"] == "done" and rewinds.texts(folder) == {**A, "b2.txt": AGAIN}


def test_one_of_three_lines_is_rewound_and_the_other_two_stay_done(begin, rewind, folder):
    work = begin(THREE, a=A, b=B, c=C)
    assert rewinds.texts(folder) == {**A, **B, **C}

    rewind(work, "b")

    assert {"a", "c"} <= work.told("done") and rewinds.texts(folder) == A
    rewinds.again(work, b={"b.txt": AGAIN})
    assert work.states()["j"] == "done" and rewinds.texts(folder) == {**A, "b.txt": AGAIN, **C}


def test_a_branching_card_is_rewound_with_both_lines(begin, rewind, folder):
    work = begin(["r p a j s", "p b j"], p={"p.txt": "p\n"}, a=A, b=B)

    rewind(work, "p")

    assert rewinds.texts(folder) == {} and {"p", "a", "b", "j"} <= work.told("pending")
    rewinds.again(work, p={"p.txt": AGAIN}, a=A, b={"b.txt": AGAIN})
    assert rewinds.texts(folder) == {"p.txt": AGAIN, **A, "b.txt": AGAIN}
