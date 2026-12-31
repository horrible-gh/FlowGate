"""Placement inside a subflow chooses the expected predecessor and successor."""
import pytest

from testkit.seed import flow_graph
from testkit.fakes.chat_subflow_place import named
from testkit.fakes.chat_subflow_place import place  # noqa: F401 -- fixtures


@pytest.mark.parametrize("inside, after, expected", [
    (["start a end"], None, {"start>a", "a>n", "n>end"}),
    (["start a end"], "start", {"start>a", "a>end", "start>n", "n>end"}),
    (["start a g end"], None, {"start>a", "a>n", "n>g", "g>end"}),
    (["start a g c end"], None, {"start>a", "a>g", "g>c", "c>n", "n>end"}),
    (["start a g c g2 end"], None, {"start>a", "a>g", "g>c", "c>n", "n>g2", "g2>end"}),
    (["start a end", "y"], "y", {"start>a", "a>end", "y>n", "n>end"}),
], ids=["behind the last card", "a line of its own", "before a confirm card", "past a confirm card in the middle",
        "before the last of two confirm cards", "behind a loose card"])
def test_where_a_card_goes_inside(place, flow, admin_user, inside, after, expected):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"], inside)

    answer = place(subflow=keys["s"], cards=[{"label": "New"}], **({"after": keys[after]} if after else {}))

    assert flow_graph.chart(flow, named(keys, answer, "n")) == ({"r>s", "s>b"}, expected)
