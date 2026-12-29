"""``POST /runs/{run_id}/nodes/{node_key}/time-machine`` on a card that holds a pull of the upstream branch: the files and
the recorded upstream commit are those from before the pull, the upstream keeps the work of others when the Flow is merged,
and the next pull brings everything in again."""
from testkit import git
from testkit.seed import flow_graph_rewind as rewinds

A, B, C = {"a.txt": "a\n"}, {"b.txt": "b\n"}, {"c.txt": "c\n"}
ONE, TWO, THREE, OTHER = ({f"{name}.txt": f"{name}\n"} for name in ("one", "two", "three", "other"))
BASE = {"shared.txt": "base\n"}


def test_a_pull_by_button_is_taken_back_and_can_be_made_again(begin, rewind, pulls):
    work = begin(["r a t c s"], pulls=["t"])
    work.finish("a", A)
    before = rewinds.head(pulls.folder)
    one = pulls.upstream("one.txt", "one\n")
    with pulls.card(work, "t"):
        pulls.button()
    work.finish("c", C)
    assert pulls.recorded() == one and rewinds.texts(pulls.folder) == {**A, **ONE, **C}

    assert rewind(work, "t")["reverts"] == []

    assert work.states()["a"] == "done" and {"t", "c"} <= work.told("pending")
    assert rewinds.head(pulls.folder) == before and rewinds.texts(pulls.folder) == A and pulls.recorded() is None
    assert pulls.merged() == {**BASE, **A, **ONE}                   # the work of others stays in the upstream branch
    rewinds.again(work)
    assert rewinds.texts(pulls.folder) == {**A, **ONE} and pulls.recorded() == one


def test_the_middle_one_of_several_pulls_is_taken_back(begin, rewind, pulls):
    work = begin(["r a t1 t2 s"], pulls=["t1", "t2"])
    work.finish("a", A)
    one = pulls.upstream("one.txt", "one\n")
    with pulls.card(work, "t1"):
        pulls.button()
    first = rewinds.head(pulls.folder)
    pulls.upstream("one.txt", "one more\n")
    two = pulls.upstream("two.txt", "two\n")
    with pulls.card(work, "t2"):
        pulls.button()

    rewind(work, "t2")

    assert rewinds.head(pulls.folder) == first and rewinds.texts(pulls.folder) == {**A, **ONE}
    assert pulls.recorded() == one
    rewinds.again(work)
    assert pulls.recorded() == two
    three = pulls.upstream("three.txt", "three\n")
    pulls.button()                                                  # a pull from before pulls had cards

    rewind(work, "t2")

    # the same upstream commit is merged again, with all it holds
    assert rewinds.texts(pulls.folder) == {**A, "one.txt": "one more\n", **TWO, **THREE}
    assert git.run(["rev-parse", "HEAD^1", "HEAD^2"], pulls.folder).split() == [first, three]
    assert pulls.recorded() == three and pulls.merged() == {**BASE, **rewinds.texts(pulls.folder)}


def test_a_later_pull_without_a_card_keeps_its_upstream_commit_and_its_resolution(begin, rewind, pulls):
    work = begin(["r t s"], pulls=["t"])
    before = rewinds.head(pulls.folder)
    pulls.upstream("one.txt", "one\n")
    with pulls.card(work, "t", forward=True):
        pulls.chat(forward=True)
    rewinds.chat_commit(pulls.folder, {"shared.txt": "flow\n"})
    shared = pulls.upstream("shared.txt", "upstream\n")
    pulls.button("conflict")
    pulls.resolve({"shared.txt": "flow\nupstream\n"})

    rewind(work, "t")

    assert rewinds.texts(pulls.folder) == {**ONE, "shared.txt": "flow\nupstream\n"}
    assert git.run(["rev-parse", "HEAD^1^", "HEAD^2"], pulls.folder).split() == [before, shared]
    assert pulls.recorded() == shared
