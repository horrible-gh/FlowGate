"""The end card of a subflow merges the lines inside as a join card does: into the line the subflow is on. Real commits."""
import pytest

from testkit.seed.flow_graph_rewind import files_of

ONE_END = ["start x y end"]
TWO_ENDS = ["start x end", "start y end"]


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
