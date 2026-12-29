"""``POST /runs/{run_id}/nodes/{node_key}/time-machine`` on a card that holds a pull of the upstream branch: a line that
left after it goes back too, its resolved conflict goes with it, and a server stop does not leave it half done."""
import pytest

from flowgate.flow.graph.time_machine import operation
from testkit import git
from testkit.seed import flow_graph_rewind as rewinds

A, B, C = {"a.txt": "a\n"}, {"b.txt": "b\n"}, {"c.txt": "c\n"}
ONE, TWO, THREE, OTHER = ({f"{name}.txt": f"{name}\n"} for name in ("one", "two", "three", "other"))


def test_a_line_that_left_after_the_pull_goes_back_too_and_joins_again(begin, rewind, pulls):
    work = begin(["r t a j s", "t b j"], pulls=["t"])
    one = pulls.upstream("one.txt", "one\n")
    with pulls.card(work, "t"):
        pulls.button()
    work.finish("b", B)
    assert rewinds.texts(rewinds.line_folder(pulls.folder)) == {**ONE, **B}

    rewind(work, "t")

    assert {"t", "a", "b"} <= work.told("pending") and rewinds.texts(pulls.folder) == {}
    holding = git.run(["branch", "--contains", one, "--format=%(refname:short)"], pulls.folder).split()
    assert [name for name in holding if name.startswith("fg/")] == []
    rewinds.again(work)
    work.finish("a", A)
    work.finish("b", B)
    assert work.states()["j"] == "done" and rewinds.texts(pulls.folder) == {**ONE, **A, **B}


def test_a_pull_whose_conflict_was_resolved_goes_with_its_resolution(begin, rewind, pulls):
    work = begin(["r a t s"], pulls=["t"])
    work.finish("a", {"shared.txt": "flow\n"})
    pulls.upstream("shared.txt", "upstream\n")
    with pulls.card(work, "t", resolved=True):
        pulls.button("conflict")
        pulls.resolve({"shared.txt": "flow\nupstream\n"})
    rewinds.chat_commit(pulls.folder, OTHER)

    rewind(work, "t")

    assert rewinds.texts(pulls.folder) == {"shared.txt": "flow\n", **OTHER} and pulls.recorded() is None


@pytest.mark.parametrize("phase", ["lay_again", "record"])
def test_a_pull_taken_back_is_finished_after_a_server_stop(begin, pulls, move_crash, phase):
    work = begin(["r t s"], pulls=["t"])
    pulls.upstream("one.txt", "one\n")
    with pulls.card(work, "t"):
        pulls.button()
    rewinds.chat_commit(pulls.folder, OTHER)

    with move_crash.after(phase):
        rewinds.begin_directly(work, "t")
    operation.recover()

    assert rewinds.statuses(work)[-1] == "completed" and work.states()["t"] == "pending"
    assert rewinds.texts(pulls.folder) == OTHER and pulls.recorded() is None
