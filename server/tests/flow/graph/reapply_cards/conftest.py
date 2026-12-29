"""A line of work, chat work and a pull in a project connected to a repository, and its rewind."""
import pytest

from testkit.seed import flow_graph_rewind as rewinds, flow_source_line, source_cards

A, B = {"a.txt": "a\n"}, {"b.txt": "b\n"}
ONE, TWO, THREE, OTHER = ({f"{name}.txt": f"{name}\n"} for name in ("one", "two", "three", "other"))
CHAT = {**TWO, **THREE}


@pytest.fixture
def begin(client, project, flow, admin_user, git_remote):
    def go(first=A, **line):
        remote = git_remote("main")
        return flow_source_line.begin(client, flow, admin_user, rewinds.connected(project, flow, remote), remote,
                                      first=first, **line)

    return go


@pytest.fixture
def rewind(client):
    def go(line, alias) -> None:
        assert rewinds.told(rewinds.ask(client, line.work, alias))["operation_status"] == "completed"
        assert line.work.states()[alias] == "pending"

    return go


@pytest.fixture
def full_line(begin):
    """Work, chat work and a pull are done, the last work card is open."""
    line = begin()
    line.chat(TWO, THREE)
    line.upstream("one.txt", "one\n")
    line.pull()
    line.work.start("full")
    assert line.work.states()["b"] == "open" and line.texts() == {**A, **CHAT, **ONE}
    return line


@pytest.fixture
def taken_back_and_run_again(full_line, rewind, ai_starts):
    """``go(alias, rounds, left, finished)``: the full line taken back at ``alias`` and run again, once per round; every
    card has its work in the source each time, and no AI is started for the chat work and the pull."""
    def go(alias, rounds, left, finished) -> None:
        line, work = full_line, full_line.work
        work.finish("b", B)
        cards, held = line.cards, line.texts()
        assert [card["status"] for card in cards] == ["done", "done"]
        del ai_starts.jobs[:]

        for more in rounds:
            rewind(line, alias)
            assert line.texts() == left
            for name, text in more.items():
                line.upstream(name, text)               # the pull brings in what the upstream has by then
            held |= more
            rewinds.again(work, **finished)
            assert line.texts() == held and work.states()["b"] == "done"

        assert line.cards == cards and source_cards.unfinished(work.flow) == 0
        assert not {work.keys["chat"], work.keys["pull"]} & set(ai_starts.node_keys)

    return go
