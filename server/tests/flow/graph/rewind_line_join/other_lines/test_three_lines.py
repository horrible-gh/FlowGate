"""Rewind one of three lines without rerunning the other two."""
from testkit.seed import flow_graph_rewind as rewinds

THREE = ["r a j s", "r b j", "r c j"]
A, B, C = {"a.txt": "a\n"}, {"b.txt": "b\n"}, {"c.txt": "c\n"}
AGAIN = "second\n"


def test_one_of_three_lines_is_rewound_and_the_other_two_stay_done(begin, rewind, folder):
    work = begin(THREE, a=A, b=B, c=C)
    assert rewinds.texts(folder) == {**A, **B, **C}

    rewind(work, "b")

    assert {"a", "c"} <= work.told("done") and rewinds.texts(folder) == A
    rewinds.again(work, b={"b.txt": AGAIN})
    assert work.states()["j"] == "done" and rewinds.texts(folder) == {**A, "b.txt": AGAIN, **C}
