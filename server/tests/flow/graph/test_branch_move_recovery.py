"""A rewind of a join that is cut off, given up in the conflict window or refused: it ends finished or as if it had never
begun, and never in between."""
import pytest

from flowgate.flow.graph.time_machine import operation
from testkit.seed import flow_graph_rewind as rewinds, flow_graph_work

JOINED = ["r a j c s", "r b j"]
A, B, C = {"a.txt": "a\n"}, {"b.txt": "b\n"}, {"c.txt": "c\n"}


@pytest.fixture
def folder(project, flow, git_remote):
    return rewinds.connected(project, flow, git_remote("main"))


@pytest.fixture
def joined(flow, admin_user, folder):
    """Both lines and their join done, c waiting."""
    work = flow_graph_work.begin(flow, admin_user, JOINED)
    work.finish("a", A)
    work.finish("b", B)
    assert rewinds.texts(folder) == {**A, **B}
    return work


def left(work, folder) -> tuple:
    return rewinds.branches(folder), rewinds.texts(folder), work.states()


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


@pytest.fixture
def parked(client, joined, folder):
    """The join asked back while a later chat commit changed a file it brought in: the conflict window is open."""
    rewinds.chat_commit(folder, {"b.txt": "b\nchat\n", "chat.txt": "chat\n"})
    before = left(joined, folder)
    answer = rewinds.told(rewinds.ask(client, joined, "j"))
    assert answer["operation_status"] == "conflict"
    assert [row["path"] if isinstance(row, dict) else row for row in answer["conflict_session"]["files"]] == ["b.txt"]
    return before


def test_a_conflict_given_up_brings_every_branch_back(joined, flow, folder, parked):
    rewinds.give_up(flow["group_id"])

    assert left(joined, folder) == parked
    assert rewinds.statuses(joined)[-1] == "blocked"


def test_a_resolved_conflict_goes_on_with_the_resolution(joined, flow, folder, parked):
    rewinds.resolve(flow["group_id"], {"b.txt": "chat\n"})

    assert rewinds.statuses(joined)[-1] == "completed" and "j" in joined.told("pending")
    assert rewinds.texts(folder) == {**A, "b.txt": "chat\n", "chat.txt": "chat\n"}


def test_putting_the_branches_back_cut_off_goes_on_at_the_next_start(joined, flow, folder, parked, move_crash):
    with move_crash.after("restore"):
        rewinds.give_up(flow["group_id"])

    operation.recover()

    assert left(joined, folder) == parked
    assert rewinds.statuses(joined)[-1] == "blocked"


@pytest.mark.parametrize("target", ["main", "flow"])
def test_a_join_merged_or_pushed_is_refused_and_told_by_the_run(client, joined, folder, target):
    joined.finish("c", C)
    branch = rewinds.git.run(["branch", "--show-current"], folder)
    pushed = rewinds.git.run(["rev-parse", "HEAD^1"], folder)                   # up to the join, without c
    rewinds.git.run(["push", "origin", f"{pushed}:refs/heads/{'main' if target == 'main' else branch}"], folder)
    before = left(joined, folder)

    for alias in ("j", "a", "b"):
        assert "already_published" in rewinds.reasons(rewinds.ask(client, joined, alias))

    assert left(joined, folder) == before and rewinds.backups(folder) == []
    response = client.get(f"/api/v1/runs/{joined.run_id}")
    assert response.status_code == 200, response.json()
    told = {row["node_key"]: row["already_published"] for row in response.json()["run"]["node_runs"]}
    assert {alias: told[joined.keys[alias]] for alias in "abjc"} == {"a": True, "b": True, "j": True, "c": False}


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
