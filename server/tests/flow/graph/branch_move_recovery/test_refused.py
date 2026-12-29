"""A rewind of a join refused for uncommitted changes or a running Flow changes nothing."""
import pytest

from testkit.seed import flow_graph_rewind as rewinds, flow_graph_work
from testkit.seed.flow_graph_rewind import left

JOINED = ["r a j c s", "r b j"]
A, B, C = {"a.txt": "a\n"}, {"b.txt": "b\n"}, {"c.txt": "c\n"}


@pytest.mark.parametrize("name", ["a.txt", "new.txt"])
def test_an_uncommitted_change_refuses_the_rewind_and_stays(client, joined, folder, name):
    (folder / name).write_text("mine\n", encoding="utf-8")
    before, records = (rewinds.branches(folder), joined.states()), rewinds.records()

    reason = rewinds.reasons(rewinds.ask(client, joined, "j"))["worktree_dirty"]

    assert reason["paths"] == [name] and reason["message"]
    assert (rewinds.branches(folder), joined.states()) == before and rewinds.changed_records(records) == {}
    assert (folder / name).read_text(encoding="utf-8") == "mine\n"
    assert rewinds.statuses(joined) == [] and rewinds.backups(folder) == []


def test_a_change_in_the_folder_of_the_second_line_refuses_until_it_is_gone(client, flow, admin_user, folder):
    work = flow_graph_work.begin(flow, admin_user, JOINED)
    work.finish("b", B)
    line = rewinds.line_folder(folder)
    before, records = (rewinds.branches(folder), work.states()), rewinds.records()

    for name in ("new.txt", "notes/new.txt", "b.txt"):              # two files Git does not know yet, one it does
        (line / name).parent.mkdir(exist_ok=True)
        (line / name).write_text("mine\n", encoding="utf-8")

        reason = rewinds.reasons(rewinds.ask(client, work, "b"))["worktree_dirty"]

        assert reason["branch"] == rewinds.line_branch(folder) and reason["paths"] == [name]
        assert (line / name).read_text(encoding="utf-8") == "mine\n"
        assert (rewinds.branches(folder), work.states()) == before and rewinds.backups(folder) == [], name
        assert rewinds.changed_records(records) == {}, name
        if name == "b.txt":
            rewinds.git.run(["checkout", "--", name], line)
        else:
            (line / name).unlink()

    (line / "__pycache__").mkdir()                                  # what a tool left behind is nobody's work
    (line / "__pycache__" / "b.pyc").write_bytes(b"x")
    assert rewinds.told(rewinds.ask(client, work, "b"))["operation_status"] == "completed"
    assert not (line / "b.txt").exists() and "b" in work.told("pending")


def test_a_running_flow_refuses_the_rewind(client, joined, folder):
    before = left(joined, folder)
    rewinds.set_run_status(joined, "running")

    response = rewinds.ask(client, joined, "j")

    assert response.status_code == 409, response.json()
    assert left(joined, folder) == before and rewinds.statuses(joined) == []
