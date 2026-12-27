"""The end card of a subflow merges the lines inside as a join card does: into the line the subflow is on. Real commits."""
import pytest

from flowgate.delivery.gate.merge.conflict import settle_committed_graph_merge
from flowgate.delivery.gate.repository import git_integration
from flowgate.flow.graph.canvas import subflow_tree
from testkit import git
from testkit.seed import delivery_gate, flow_graph_work

ONE_END = ["start x y end"]
TWO_ENDS = ["start x end", "start y end"]


@pytest.fixture
def folder(project, flow, git_remote):
    """The Flow's worktree in a project connected to a bare repository."""
    delivery_gate.connect_git(project, git_remote("main"))
    return delivery_gate.worktree_path(flow, delivery_gate.open_worktree(flow))


@pytest.fixture
def begin(flow, admin_user, folder):
    def go(main, inside):
        return flow_graph_work.begin(flow, admin_user, main, inside)

    return go


def files_of(folder, commit) -> set[str]:
    return set(git.run(["ls-tree", "--name-only", commit], folder).split())


@pytest.mark.parametrize("inside, y_line", [(ONE_END, 1), (TWO_ENDS, 2)])
def test_a_subflow_on_the_first_line_leaves_its_results_there(begin, folder, inside, y_line):
    work = begin(["r s b"], inside)

    work.finish("x", {"x.txt": "x\n"})
    work.finish("y", {"y.txt": "y\n"})

    assert [work.attempt(alias)["line_no"] for alias in ("x", "y", "end", "b")] == [1, y_line, 1, 1]
    assert work.told("open") == {"b"}
    assert {"x.txt", "y.txt"} <= files_of(folder, "HEAD")
    work.finish("b", {"b.txt": "b\n"})
    assert work.idle_reason() == "completed" and {"x.txt", "y.txt", "b.txt"} <= files_of(folder, "HEAD")


@pytest.mark.parametrize("inside, y_line", [(ONE_END, 2), (TWO_ENDS, 3)])
def test_a_subflow_on_the_second_line_leaves_its_results_there(begin, folder, inside, y_line):
    work = begin(["r a j b", "r s j"], inside)
    work.finish("a", {"a.txt": "a\n"})

    work.finish("x", {"x.txt": "x\n"})
    work.finish("y", {"y.txt": "y\n"})

    assert [work.attempt(alias)["line_no"] for alias in ("a", "x", "y", "end", "j")] == [1, 2, y_line, 2, 1]
    assert {"x.txt", "y.txt"} <= files_of(folder, work.attempt("end")["result_commit"])
    assert "a.txt" not in files_of(folder, work.attempt("end")["result_commit"])
    assert work.states()["j"] == "done" and work.told("open") == {"b"}
    assert {"a.txt", "x.txt", "y.txt"} <= files_of(folder, "HEAD")


def test_the_card_after_the_subflow_starts_from_the_results_inside(begin, folder):
    work = begin(["r s b"], TWO_ENDS)
    work.finish("x", {"x.txt": "x\n"})
    work.finish("y", {"y.txt": "y\n"})
    work.finish("b", {"b.txt": "b\n"})

    assert {"x.txt", "y.txt"} <= files_of(folder, work.attempt("b")["input_commit"])


@pytest.mark.parametrize("main, inside, later", [(["r a b s"], (), "b"), (["r a s b"], ["start x end"], "x")])
def test_a_card_starts_from_what_reached_the_flow_branch_after_its_predecessor(begin, folder, main, inside, later):
    work = begin(main, inside)
    work.finish("a", {"a.txt": "a\n"})
    (folder / "chat.txt").write_text("chat\n", encoding="utf-8")
    git.run(["add", "-A"], folder)
    git.run(["commit", "-m", "chat fix"], folder)
    head = git.run(["rev-parse", "HEAD"], folder)

    work.finish(later, {"later.txt": "later\n"})

    assert work.attempt(later)["input_commit"] == head != work.attempt("a")["result_commit"]
    assert {"a.txt", "chat.txt"} <= files_of(folder, head)
    assert {"a.txt", "chat.txt", "later.txt"} <= files_of(folder, "HEAD")


def test_a_conflict_at_the_end_opens_a_merge_session_and_its_resolution_goes_on(begin, flow, folder):
    work = begin(["r s b"], TWO_ENDS)
    work.finish("x", {"shared.txt": "x\n"})
    work.finish("y", {"shared.txt": "y\n"})

    assert work.attempt("end")["integration_status"] == "conflict" and work.idle_reason() == "merge_conflict"
    assert work.states()["end"] == "open" and work.states()["b"] == "pending"
    (shown,) = subflow_tree.of_project(flow["project_id"], [flow["group_id"]])[flow["group_id"]]
    assert (shown["cards"], shown["done"], shown["state"]) == (2, 2, "conflict")
    session = git_integration.get_open_session_by_group(flow["group_id"])
    assert git_integration.session_kind(session) == "graph_attempt_merge"

    (folder / "shared.txt").write_text("x and y\n", encoding="utf-8")
    git.run(["add", "-A"], folder)
    git.run(["commit", "-m", "resolve"], folder)
    assert settle_committed_graph_merge(flow["group_id"]) == session["merge_id"]

    assert work.states()["end"] == "done" and work.told("open") == {"b"}
    assert git.run(["show", "HEAD:shared.txt"], folder) == "x and y"
