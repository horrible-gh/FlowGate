"""A rewind of a join whose merge has left the Flow's own branch is refused, and the run tells it."""
import pytest

from testkit.seed import flow_graph_rewind as rewinds
from testkit.seed.flow_graph_rewind import left

A, B, C = {"a.txt": "a\n"}, {"b.txt": "b\n"}, {"c.txt": "c\n"}


@pytest.mark.parametrize("target", ["main", "flow"])
def test_a_join_merged_or_pushed_is_refused_and_told_by_the_run(client, joined, folder, target):
    joined.finish("c", C)
    branch = rewinds.git.run(["branch", "--show-current"], folder)
    pushed = rewinds.git.run(["rev-parse", "HEAD^1"], folder)                   # up to the join, without c
    rewinds.git.run(["push", "origin", f"{pushed}:refs/heads/{'main' if target == 'main' else branch}"], folder)
    before = left(joined, folder)

    for alias in ("j", "a", "b"):
        assert "already_published" in rewinds.reasons(rewinds.ask(client, joined, alias))

    assert left(joined, folder) == before and rewinds.backups(folder) == []
    response = client.get(f"/api/v1/runs/{joined.run_id}")
    assert response.status_code == 200, response.json()
    told = {row["node_key"]: row["already_published"] for row in response.json()["run"]["node_runs"]}
    assert {alias: told[joined.keys[alias]] for alias in "abjc"} == {"a": True, "b": True, "j": True, "c": False}
