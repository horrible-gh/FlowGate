"""The cards of chat work and of pulls run again after they were taken back: a card cut off by a server
stop goes on and puts nothing in twice."""
import pytest

from flowgate.flow.graph.run.result import merge as result_merge
from testkit import git

A, B = {"a.txt": "a\n"}, {"b.txt": "b\n"}
ONE, TWO, THREE, OTHER = ({f"{name}.txt": f"{name}\n"} for name in ("one", "two", "three", "other"))
CHAT = {**TWO, **THREE}


@pytest.mark.parametrize("alias, left, made", [("chat", A, 4), ("pull", {**A, **CHAT}, 2)], ids=["chat", "pull"])
def test_a_card_cut_off_by_a_server_stop_goes_on_and_puts_nothing_in_twice(full_line, rewind, source_card_crash, alias, left,
                                                                           made):
    line, work = full_line, full_line.work
    rewind(line, alias)

    with source_card_crash.before_the_record():
        work.start("full")
    assert work.states()[alias] == "open"
    result_merge.recover()

    assert work.states()["b"] == "open" and line.texts() == {**A, **CHAT, **ONE} and len(line.cards) == 2
    subjects = git.run(["log", "--first-parent", "--format=%s"], line.folder).splitlines()
    # the first two were undone by commits of their own: they stay in the history
    assert subjects.count("chat work") == made and len([name for name in subjects if name.startswith("Merge base")]) == 1
    rewind(line, alias)
    assert line.texts() == left
