"""The cards of chat work and of pulls run again after they were taken back: work that does not fit any
more waits for its conflict to be resolved."""
from testkit.seed import flow_graph_rewind as rewinds

A, B = {"a.txt": "a\n"}, {"b.txt": "b\n"}
ONE, TWO, THREE, OTHER = ({f"{name}.txt": f"{name}\n"} for name in ("one", "two", "three", "other"))
CHAT = {**TWO, **THREE}


def test_chat_work_that_does_not_fit_any_more_waits_for_its_conflict_window(begin, rewind):
    line = begin()
    line.chat(TWO, {"shared.txt": "chat\n"}, THREE)
    work, shared = line.work, line.folder / "shared.txt"
    rewind(line, "chat")
    rewinds.chat_commit(line.folder, {"shared.txt": "changed\n"})
    before = rewinds.head(line.folder)

    work.start("full")

    assert shared.read_text(encoding="utf-8") == "changed\n"
    assert (work.states()["chat"], work.states()["b"]) == ("open", "pending")
    rewinds.give_up(work.flow_id)
    assert work.states()["chat"] == "pending" and line.texts() == {**A, "shared.txt": "changed\n"}
    assert rewinds.head(line.folder) == before
    work.start("full")
    rewinds.resolve(work.flow_id, {"shared.txt": "changed\nchat\n"})
    assert (work.states()["chat"], work.states()["b"]) == ("done", "open")
    assert line.texts() == {**A, **CHAT, "shared.txt": "changed\nchat\n"}

    rewind(line, "chat")
    assert line.texts() == {**A, "shared.txt": "changed\n"}


def test_a_pull_that_conflicts_is_done_only_once_it_is_resolved(begin, rewind):
    line = begin(first={"shared.txt": "flow\n"})
    line.upstream("one.txt", "one\n")
    line.pull()
    work, cards = line.work, line.cards
    rewind(line, "pull")
    line.upstream("shared.txt", "upstream\n")

    work.start("full")

    assert (work.states()["pull"], work.states()["b"]) == ("open", "pending")
    line.resolve_pull({"shared.txt": "flow\nupstream\n"})
    assert (work.states()["pull"], work.states()["b"]) == ("done", "open")
    assert line.texts() == {**ONE, "shared.txt": "flow\nupstream\n"} and line.cards == cards
    rewind(line, "pull")
    assert line.texts() == {"shared.txt": "flow\n"}
