"""The cards of chat work and of pulls run again after they were taken back: no work is put in twice, and
a pull that has to wait is made later."""
import threading

import pytest

from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.run.result import merge as result_merge
from testkit import wait
from testkit.seed import ai_invoke, flow_graph_rewind as rewinds, source_cards

A, B = {"a.txt": "a\n"}, {"b.txt": "b\n"}
ONE, TWO, THREE, OTHER = ({f"{name}.txt": f"{name}\n"} for name in ("one", "two", "three", "other"))
CHAT = {**TWO, **THREE}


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
