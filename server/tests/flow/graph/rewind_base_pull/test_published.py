"""``POST /runs/{run_id}/nodes/{node_key}/time-machine`` on a card that holds a pull of the upstream branch that was merged
into the upstream or pushed is refused."""
import pytest

from testkit import git
from testkit.seed import flow_graph_rewind as rewinds
from testkit.seed.flow_graph_pull import published

A, B, C = {"a.txt": "a\n"}, {"b.txt": "b\n"}, {"c.txt": "c\n"}


@pytest.mark.parametrize("forward", [False, True], ids=["merged", "moved-forward"])
def test_a_pull_merged_into_the_upstream_or_pushed_is_refused(client, begin, pulls, forward):
    work = begin(["r t c s"], pulls=["t"])
    pulls.upstream("one.txt", "one\n")
    with pulls.card(work, "t", forward=forward):
        pulls.chat(forward=forward)
    work.finish("c", C)
    branch = git.run(["branch", "--show-current"], pulls.folder)
    git.run(["push", "origin", f"HEAD:refs/heads/{'main' if forward else branch}"], pulls.folder)
    before = rewinds.branches(pulls.folder), rewinds.texts(pulls.folder), work.states(), pulls.recorded()

    assert "already_published" in rewinds.reasons(rewinds.ask(client, work, "t"))

    assert published(client, work) == {"r", "t"} and rewinds.backups(pulls.folder) == []
    assert (rewinds.branches(pulls.folder), rewinds.texts(pulls.folder), work.states(), pulls.recorded()) == before
