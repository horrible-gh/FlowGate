"""A rewind of a join that is cut off after any of its phases is finished at the next start."""
from flowgate.flow.graph.time_machine import operation
from testkit.seed import flow_graph_rewind as rewinds

A, B, C = {"a.txt": "a\n"}, {"b.txt": "b\n"}, {"c.txt": "c\n"}


def test_a_rewind_cut_off_after_any_phase_is_finished_at_the_next_start(joined, folder, move_crash):
    chats = {}
    for phase in ("back_up", "lay_again", "files", "move", "revert", "record"):     # one rewind after the other
        chats[f"{phase}.txt"] = "chat\n"
        rewinds.chat_commit(folder, {f"{phase}.txt": "chat\n"})
        with move_crash.after(phase):
            rewinds.begin_directly(joined, "b")
        assert joined.states()["b"] == "done", phase    # the cards go back last

        operation.recover()

        assert rewinds.statuses(joined)[-1] == "completed", phase
        assert {"b", "j", "c"} <= joined.told("pending") and joined.states()["a"] == "done", phase
        assert rewinds.texts(folder) == {**A, **chats}, phase
        rewinds.again(joined, b={"b.txt": f"{phase}\n"})
        assert joined.states()["j"] == "done", phase
        assert rewinds.texts(folder) == {**A, **chats, "b.txt": f"{phase}\n"}, phase
