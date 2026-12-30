"""``POST /runs/{run_id}/nodes/{node_key}/time-machine`` on lines inside a subflow: what the source holds
after the rewind and once the cards are done again."""
from testkit.seed import flow_graph_rewind as rewinds


def test_lines_inside_a_subflow_are_rewound_one_after_the_other_and_as_a_whole(begin, rewind, folder):
    work = begin(["r s c"], ["start x end", "start y end"], x={"x.txt": "x\n"}, y={"y.txt": "y\n"})

    rewind(work, "y")
    assert rewinds.texts(folder) == {"x.txt": "x\n"}
    rewinds.again(work, y={"y.txt": "y2\n"})
    assert work.states()["end"] == "done" and rewinds.texts(folder) == {"x.txt": "x\n", "y.txt": "y2\n"}

    rewind(work, "x")
    assert rewinds.texts(folder) == {}
    rewinds.again(work, x={"x.txt": "x2\n"})
    assert work.states()["end"] == "done" and rewinds.texts(folder) == {"x.txt": "x2\n", "y.txt": "y2\n"}

    rewind(work, "s")
    assert rewinds.texts(folder) == {}
    rewinds.again(work, x={"x.txt": "x3\n"}, y={"y.txt": "y3\n"})
    assert work.states()["end"] == "done" and rewinds.texts(folder) == {"x.txt": "x3\n", "y.txt": "y3\n"}
