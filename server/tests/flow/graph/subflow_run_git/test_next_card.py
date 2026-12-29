"""The end card of a subflow merges the lines inside as a join card does: the card after it starts from the result, and
a conflict opens a merge session. Real commits."""
import pytest

from flowgate.delivery.gate.merge.conflict import settle_committed_graph_merge
from flowgate.delivery.gate.repository import git_integration
from flowgate.flow.graph.canvas import subflow_tree
from testkit import git
from testkit.seed.flow_graph_rewind import files_of

TWO_ENDS = ["start x end", "start y end"]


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
