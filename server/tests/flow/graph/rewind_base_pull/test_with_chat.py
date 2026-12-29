"""``POST /runs/{run_id}/nodes/{node_key}/time-machine`` on a card that holds a pull of the upstream branch, made by a
chat with Git or followed by chat work."""
import pytest

from testkit import git
from testkit.seed import flow_graph_rewind as rewinds
from testkit.seed.flow_graph_pull import published

A, B, C = {"a.txt": "a\n"}, {"b.txt": "b\n"}, {"c.txt": "c\n"}
ONE, TWO, THREE, OTHER = ({f"{name}.txt": f"{name}\n"} for name in ("one", "two", "three", "other"))
BASE = {"shared.txt": "base\n"}


@pytest.mark.parametrize("forward", [False, True], ids=["merged", "moved-forward"])
def test_a_pull_a_chat_made_with_git_is_taken_back_under_later_work(client, begin, rewind, pulls, forward):
    work = begin(["r t c s"], pulls=["t"])
    before = rewinds.head(pulls.folder)
    one = pulls.upstream("one.txt", "one\n")
    with pulls.card(work, "t", forward=forward):
        pulls.chat(forward=forward)
    rewinds.chat_commit(pulls.folder, OTHER)
    work.finish("c", C)
    assert pulls.recorded() is None and published(client, work) == set()

    rewind(work, "t")

    assert rewinds.texts(pulls.folder) == OTHER and pulls.recorded() is None
    assert git.run(["rev-parse", "HEAD^"], pulls.folder) == before
    assert pulls.merged() == {**BASE, **ONE, **OTHER}
    pulls.button()
    assert rewinds.texts(pulls.folder) == {**ONE, **OTHER} and pulls.recorded() == one


def test_the_chat_work_after_a_pull_is_undone_alone_or_goes_with_the_pull(begin, rewind, pulls):
    work = begin(["r a t1 t2 s"], pulls=["t1"], chats=["t2"])
    work.finish("a", A)
    pulls.upstream("one.txt", "one\n")
    with pulls.card(work, "t1"):
        pulls.button()
    with pulls.card(work, "t2", chat=True):
        rewinds.chat_commit(pulls.folder, TWO)
        rewinds.chat_commit(pulls.folder, {**TWO, **THREE})

    assert len(rewind(work, "t2")["reverts"]) == 2
    assert rewinds.texts(pulls.folder) == {**A, **ONE}

    rewinds.again(work)
    assert rewinds.texts(pulls.folder) == {**A, **ONE, **TWO, **THREE}
    rewind(work, "t1")
    assert rewinds.texts(pulls.folder) == A and {"t1", "t2"} <= work.told("pending")
