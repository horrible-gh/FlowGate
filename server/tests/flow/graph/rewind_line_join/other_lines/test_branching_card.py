"""Rewind the card both lines leave from."""
from testkit.seed import flow_graph_rewind as rewinds

A, B = {"a.txt": "a\n"}, {"b.txt": "b\n"}
AGAIN = "second\n"


def test_a_branching_card_is_rewound_with_both_lines(begin, rewind, folder):
    work = begin(["r p a j s", "p b j"], p={"p.txt": "p\n"}, a=A, b=B)

    rewind(work, "p")

    assert rewinds.texts(folder) == {} and {"p", "a", "b", "j"} <= work.told("pending")
    rewinds.again(work, p={"p.txt": AGAIN}, a=A, b={"b.txt": AGAIN})
    assert rewinds.texts(folder) == {"p.txt": AGAIN, **A, "b.txt": AGAIN}
