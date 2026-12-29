"""``POST /runs/{run_id}/nodes/{node_key}/time-machine`` on a card of one of two lines that have joined, and what the
source holds once the cards are done again: the work of every card shown as done, nothing of the one taken back."""
from testkit.seed import flow_graph_rewind as rewinds

JOINED = ["r a j c s", "r b j"]             # a on the first line, b on the second, c after their join
A, B, C = {"a.txt": "a\n"}, {"b.txt": "b\n"}, {"c.txt": "c\n"}
AGAIN = "second\n"


def test_only_the_first_line_is_rewound_and_the_second_comes_back_with_the_join(begin, rewind, folder):
    work = begin(JOINED, a=A, b=B, c=C)
    before = rewinds.branches(folder)

    rewind(work, "a")

    assert {"a", "j", "c"} <= work.told("pending") and work.states()["b"] == "done"
    assert rewinds.texts(folder) == {}
    assert before[rewinds.git.run(["branch", "--show-current"], folder)] in rewinds.backups(folder)

    rewinds.again(work, a={"a.txt": AGAIN}, c=C)

    assert {"a", "b", "j", "c"} <= work.told("done")
    assert rewinds.texts(folder) == {"a.txt": AGAIN, **B, **C}


def test_only_the_second_line_is_rewound_and_the_first_stays(begin, rewind, folder):
    work = begin(JOINED, a=A, b={**B, "old.txt": "old\n"}, c=C)

    rewind(work, "b")

    assert {"b", "j", "c"} <= work.told("pending") and work.states()["a"] == "done"
    assert rewinds.texts(folder) == A

    rewinds.again(work, b={"b.txt": AGAIN}, c=C)

    assert rewinds.texts(folder) == {**A, "b.txt": AGAIN, **C}
