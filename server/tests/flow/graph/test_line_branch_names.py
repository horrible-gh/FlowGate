"""Names of a Flow's line branches: a ``fg/flow/...`` Flow branch names its lines under ``fg/line/...``."""
import pytest

from flowgate.flow.graph.ports import graph_source_hooks
from flowgate.flow.graph.run.execution import lines

FLOW_BRANCH = "fg/flow/v02test/0147"


def test_line_one_is_the_flow_branch_and_line_two_is_under_fg_line():
    assert lines.branch_of(FLOW_BRANCH, 1) == FLOW_BRANCH
    assert lines.branch_of(FLOW_BRANCH, None) == FLOW_BRANCH
    assert lines.branch_of(FLOW_BRANCH, 2) == "fg/line/v02test/0147/02"


@pytest.mark.parametrize("name, number", [
    ("fg/line/v02test/0147/02", 2),
    ("fg/line/v02test/0147/10", 10),
    ("fg/line/v02test/0147/2", None),
    ("fg/line/v02test/0147/002", None),
    ("fg/line/v02test/0147/01", None),
    ("fg/flow/v02test/0147_02", None),
    ("fg/line/v02test/01470/02", None),
    (FLOW_BRANCH, None),
])
def test_only_the_exact_line_branch_name_counts_as_a_line(name, number):
    assert lines.line_no_of(FLOW_BRANCH, name) == number


def test_a_record_is_merged_into_its_own_fg_line_branch_and_never_into_another():
    assert lines.merge_branch({"line_no": 2, "line_branch": "fg/line/v02test/0147/02"}, FLOW_BRANCH) \
        == "fg/line/v02test/0147/02"
    assert lines.merge_branch({"line_no": 1, "line_branch": None}, FLOW_BRANCH) is None
    with pytest.raises(graph_source_hooks.GraphSourceError):
        lines.merge_branch({"line_no": 2, "line_branch": "fg/flow/v02test/0147_02"}, FLOW_BRANCH)
