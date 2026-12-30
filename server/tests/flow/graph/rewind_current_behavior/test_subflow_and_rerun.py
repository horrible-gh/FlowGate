"""Rewind of a merged subflow line and a subsequent rerun."""
from testkit import git
from testkit.seed.flow_graph_rewind import ask as rewind, texts, told


def test_a_card_of_the_second_line_is_taken_back_after_the_end_of_its_subflow_merged_it(client, begin, folder):
    work = begin(["r s c"], ["start x end", "start y end"])
    for alias in ("x", "y"):
        work.finish(alias, {f"{alias}.txt": f"{alias}\n"})

    told(rewind(client, work, "y"))

    assert {"y", "end"} <= work.told("pending") and work.states()["x"] == "done"
    assert texts(folder) == {"x.txt": "x\n"}


def test_a_rewound_card_works_again_from_the_source_without_its_first_result(client, begin, folder):
    work = begin(["r a b s"])
    work.finish("a", {"a.txt": "first\n", "old.txt": "old\n"})
    work.finish("b", {"b.txt": "b\n"})
    head = git.run(["rev-parse", "HEAD"], folder)

    assert len(told(rewind(client, work, "a"))["reverts"]) == 2
    assert {"a", "b"} <= work.told("pending") and texts(folder) == {}
    git.run(["merge-base", "--is-ancestor", head, "HEAD"], folder)      # undone by new commits: never moved back

    work.start()
    work.finish("a", {"a.txt": "second\n"})
    work.finish("b", {"b.txt": "b\n"})

    assert {"a", "b"} <= work.told("done")
    assert texts(folder) == {"a.txt": "second\n", "b.txt": "b\n"}
