"""The cards of chat work and of pulls run again after they were taken back: the server puts their work into the source
again without an AI, and a card that reads as done has its work in the source."""
import threading

import pytest

from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.run.result import merge as result_merge
from testkit import git, wait
from testkit.seed import ai_invoke, flow_graph_rewind as rewinds, flow_source_line, source_cards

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


@pytest.mark.parametrize("alias, rounds, left, finished", [
    ("chat", (OTHER, {}), A, {"b": B}), ("pull", (OTHER,), {**A, **CHAT}, {"b": B}), ("a", ({},), {}, {"a": A, "b": B})],
    ids=["chat-twice", "pull", "first-card"])
def test_a_line_taken_back_and_run_again_has_the_work_of_every_card(full_line, rewind, ai_starts, alias, rounds, left,
                                                                    finished):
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


def test_a_pull_with_nothing_to_bring_in_is_done_without_a_commit(begin, rewind):
    line = begin()
    line.upstream("one.txt", "one\n")
    line.pull()
    rewind(line, "pull")
    line.pulls.chat()                               # somebody merged the upstream with Git meanwhile
    head = rewinds.head(line.folder)

    line.work.start("full")

    assert (line.work.states()["pull"], line.work.states()["b"]) == ("done", "open")
    assert rewinds.head(line.folder) == head and line.work.attempt("pull")["integrated_commit"] is None
    assert len(line.cards) == 1


def test_a_pull_refused_while_an_ai_works_is_made_once_the_ai_has_ended(begin, rewind, admin_user):
    from flowgate.ai.invoke.repository import group_ai_leases
    line = begin()
    line.upstream("one.txt", "one\n")
    line.pull()
    rewind(line, "pull")
    lease = ai_invoke.hold_lease(line.work.flow, admin_user)

    line.work.start("full")

    assert line.work.states()["pull"] == "open" and line.texts() == A
    assert line.work.attempt("pull")["integration_status"] == result_merge.PENDING
    group_ai_leases.release(line.work.flow_id, lease["run_id"])
    wait.until(lambda: "source-card-again" not in {thread.name for thread in threading.enumerate()}, timeout=15)
    assert (line.work.states()["pull"], line.work.states()["b"]) == ("done", "open")
    assert line.texts() == {**A, **ONE}


def test_a_flow_restarted_from_its_first_card_gets_no_work_twice(full_line, rewind):
    line, work = full_line, full_line.work
    before = line.commits()

    line.restart()
    work.finish("a", {})

    assert {alias: work.states()[alias] for alias in ("a", "chat", "pull", "b")} == {
        "a": "done", "chat": "done", "pull": "done", "b": "open"}
    assert line.texts() == {**A, **CHAT, **ONE} and line.commits() == before and len(line.cards) == 2
    work.finish("b", B)
    rewind(line, "chat")
    assert line.texts() == A


def test_only_a_work_card_is_refused_for_its_empty_instruction(begin):
    from flowgate.interaction.chat.control import service as chat_control
    line = begin(main="r a t s")
    line.chat(TWO)
    expected = [line.work.keys["t"]]

    assert chat_control.missing_instructions(line.work.flow_id, source_cards.revision(line.work.flow), None) == expected
    with pytest.raises(GraphApiError) as refused:
        line.restart()
    assert (refused.value.code, refused.value.params["node_keys"]) == ("chat_run_instruction_missing", expected)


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
