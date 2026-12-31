"""Rewinding a card leaves later source cards and their changes intact."""
from testkit.seed import flow_graph_rewind as rewinds
from testkit.seed.source_card_order import A, B, ONE, order, pull


def test_a_rewind_of_the_card_behind_the_pull_takes_back_its_work_before_and_after_it_only(begin, client):
    line = begin("r a b c", a=A)
    rewinds.chat_commit(line.folder, {"early.txt": "early\n"}, card=(line.work, "b"))
    pull(line)
    line.work.finish("b", B)
    assert line.texts() == {**A, **ONE, **B, "early.txt": "early\n"}

    assert rewinds.told(rewinds.ask(client, line.work, "b"))["operation_status"] == "completed"

    assert line.texts() == {**A, **ONE} and line.work.states()["pull"] == "done"


def test_a_rewind_that_meets_the_later_chat_work_asks_a_person_and_keeps_it(begin, client):
    line = begin("r a b c", a=A)
    rewinds.chat_commit(line.folder, {"same.txt": "first\n"}, card=(line.work, "b"))
    line.chat({"same.txt": "second\n"})
    line.work.finish("b", B)
    assert order(line) == "r a chat b c" and line.texts() == {**A, **B, "same.txt": "second\n"}

    assert rewinds.told(rewinds.ask(client, line.work, "b"))["operation_status"] == "conflict"
    rewinds.resolve(line.work.flow_id, {"same.txt": "second\n"})

    assert line.texts() == {**A, "same.txt": "second\n"}
    assert (line.work.states()["chat"], line.work.states()["b"]) == ("done", "pending")
