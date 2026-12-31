"""An empty subflow is passed both by full runs and by a single step."""
import pytest


@pytest.mark.parametrize("inside, left_out", [((), set()), (("start", "end"), set()), (("start x", "end"), {"x"})])
def test_a_subflow_with_no_way_through_is_passed(begin, inside, left_out):
    work = begin(["r a s b"], inside)
    work.finish("a")

    states = work.states()
    assert (states["start"], states["end"], states["b"]) == ("done", "done", "open")
    assert not left_out & set(states)


# The arrow start -> end as a new subflow has it, no arrow at all, and a card that does not lead to the end.
@pytest.mark.parametrize("inside", [(), ("start", "end"), ("start x", "end")])
@pytest.mark.parametrize("subflow, following", [(None, {"b"}), ("s", set())])
def test_a_step_passes_a_subflow_with_nothing_to_run_however_it_is_drawn(begin, inside, subflow, following):
    work = begin(["r a s b c"], inside, mode="step")
    work.finish("a")

    work.start("step", subflow)

    states = work.states()
    assert (states["start"], states["end"], work.told("open")) == ("done", "done", following)
    assert states["c"] == "pending"
