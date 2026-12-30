"""Starting, stepping, stopping and resuming a subflow run."""
import pytest


def test_a_run_of_the_subflow_alone_stops_at_its_end_and_the_whole_run_goes_on(begin):
    work = begin(["r a s b"], ["start x y end"], mode="step")
    work.finish("a")
    first = work.run_id
    assert work.idle_reason() == "step_done" and not work.told("open")

    run = work.start("full", "s")
    assert (run["run_id"], run["subflow"], work.told("open")) == (first, work.keys["s"], {"x"})
    work.finish("x")
    work.finish("y")
    assert work.states()["end"] == "done" and work.states()["b"] == "pending"
    assert work.idle_reason() == "step_done"

    run = work.start("full")
    assert run["run_id"] == first and not run.get("subflow") and work.told("open") == {"b"}


def test_only_the_requirement_before_it_lets_the_subflow_start_the_run(begin):
    work = begin(["r s b", "r c"], ["start x end"], mode="full", subflow="s")

    assert work.told("open") == {"x"} and work.states()["c"] == "pending"
    work.finish("x")
    assert work.told("open") == set() and work.states()["b"] == "pending"


def test_each_step_of_the_subflow_opens_its_next_cards_only(begin):
    work = begin(["r s b"], ["start x y end"], mode="step", subflow="s")
    assert work.told("open") == {"x"}

    for alias, following in (("x", {"y"}), ("y", set())):
        work.finish(alias)
        assert work.told("open") == set() and work.idle_reason() == "step_done"
        work.start("step", "s")
        assert work.told("open") == following
    assert work.states()["end"] == "done" and work.states()["b"] == "pending"


def test_a_step_of_the_whole_flow_does_not_spend_itself_on_the_start_card(begin):
    work = begin(["r a s b"], ["start x end"], mode="step")
    work.finish("a")

    work.start("step")

    assert work.told("open") == {"x"}


@pytest.mark.parametrize("again", ["start", "resume"])
def test_a_stopped_run_of_the_subflow_goes_on_inside_it(begin, again):
    work = begin(["r s b"], ["start x end"], mode="full", subflow="s")
    stopped = work.attempt("x")["attempt_id"]
    work.stop()
    assert work.idle_reason() == "stopped"

    run = getattr(work, again)()

    assert run["subflow"] == work.keys["s"] and work.told("open") == {"x"}
    assert work.attempt("x")["attempt_id"] != stopped
    work.finish("x")
    assert work.states()["end"] == "done" and work.states()["b"] == "pending"


def test_a_whole_run_after_a_stopped_run_of_the_subflow_leaves_it(begin):
    work = begin(["r s b"], ["start x end"], mode="full", subflow="s")
    work.stop()

    work.resume("full")
    work.finish("x")

    assert work.told("open") == {"b"}
