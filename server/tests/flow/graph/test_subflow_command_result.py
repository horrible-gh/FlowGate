"""``GET /runs/{run_id}/command-result`` of a run through a subflow: the subflow is told done only when its inside ended."""
import pytest

from testkit.seed import delivery_gate, flow_graph, flow_graph_work, providers


@pytest.fixture
def result_of(client):
    """``result_of(work)``: the latest command's result, its cards as ``{alias: outcome}`` under ``told``."""
    def read(work):
        response = client.get(f"/api/v1/runs/{work.run_id}/command-result")
        assert response.status_code == 200, response.json()
        result = response.json()["command_result"]
        names = {key: alias for alias, key in work.keys.items()}
        return {**result, "told": {names[node["node_key"]]: node["outcome"] for node in result["nodes"]}}

    return read


def test_a_subflow_whose_inside_still_works_is_not_told_done(result_of, flow, admin_user):
    work = flow_graph_work.begin(flow, admin_user, ["r s b"], ["start x y end"])
    work.finish("x")

    result = result_of(work)

    assert result["told"]["x"] == "done" and set(result["told"]) == {"x", "y"}
    assert result["counts"]["done"] == 1
    assert work.keys["start"] not in {message["node_key"] for message in result["messages"]}


def test_a_subflow_whose_card_failed_is_not_told_done(result_of, flow, admin_user, ai_starts):
    flow_graph.assign_ai_roles(admin_user, providers.register_provider())
    ai_starts.fail_next()

    work = flow_graph_work.begin(flow, admin_user, ["r s b"], ["start x end"])
    result = result_of(work)

    assert result["told"] == {"x": "failed"} and result["state"] == "failed"
    assert (result["counts"]["done"], result["counts"]["failed"]) == (0, 1)


def test_an_ended_subflow_is_told_done_and_only_its_cards_are_counted(result_of, flow, admin_user):
    work = flow_graph_work.begin(flow, admin_user, ["r s b"], ["start x end"])
    work.finish("x")
    work.finish("b")

    result = result_of(work)

    assert result["state"] == "completed"
    assert result["told"] == {"x": "done", "end": "done", "b": "done"}
    assert result["counts"] == {"done": 2, "failed": 0, "waiting": 0}


def test_an_ended_subflow_goes_by_the_title_a_person_gave_it(client, result_of, flow, admin_user):
    work = flow_graph_work.begin(flow, admin_user, ["r s b"], ["start x end"])
    renamed = client.put(f"/api/v1/flows/{flow['group_id']}/graph/nodes/{work.keys['s']}/title", json={"title": "Sign-in"})
    assert renamed.status_code == 200, renamed.json()
    work.finish("x")

    titles = {node["node_key"]: node["title"] for node in result_of(work)["nodes"]}

    assert titles[work.keys["end"]] == "Sign-in"


def test_a_merge_conflict_at_the_end_card_fails_the_subflow(result_of, project, flow, admin_user, git_remote):
    delivery_gate.connect_git(project, git_remote("main"))
    delivery_gate.worktree_path(flow, delivery_gate.open_worktree(flow))
    work = flow_graph_work.begin(flow, admin_user, ["r s b"], ["start x end", "start y end"])
    work.finish("x", {"shared.txt": "x\n"})
    work.finish("y", {"shared.txt": "y\n"})

    result = result_of(work)

    assert result["state"] == "failed" and result["told"]["end"] != "done"
    assert result["counts"]["done"] == 2
