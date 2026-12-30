"""``POST /runs/{run_id}/nodes/{node_key}/time-machine`` with subflows: the subflow card takes back the whole inside and
what follows on the main canvas, a card inside only what follows it."""
import pytest

from testkit.seed import flow_graph_work
from testkit.seed.flow_graph_rewind import aliases, ask as rewind, told


@pytest.fixture
def finished(flow, admin_user):
    """``r -> a -> s -> b`` with ``x -> y`` inside ``s``, every card done."""
    work = flow_graph_work.begin(flow, admin_user, ["r a s b"], ["start x y end"])
    for alias in ("a", "x", "y", "b"):
        work.finish(alias)
    return work


@pytest.mark.parametrize("asked, back", [
    ("s", {"start", "x", "y", "end", "b"}),
    ("x", {"x", "y", "end", "b"}),
    ("y", {"y", "end", "b"}),
    ("a", {"a", "start", "x", "y", "end", "b"}),
])
def test_a_rewind_takes_back_what_follows_inside_and_on_the_main_canvas(client, finished, asked, back):
    answer = told(rewind(client, finished, asked))

    assert answer["node_key"] == answer["impact"].get("node_key", answer["node_key"]) == finished.keys[asked]
    assert aliases(finished, answer["impact"]["node_keys"]) == back
    assert finished.told("pending") == back


def test_the_next_command_goes_through_the_subflow_again(client, finished):
    told(rewind(client, finished, "s"))

    finished.start()
    for alias in ("x", "y", "b"):
        finished.finish(alias)

    assert finished.idle_reason() == "completed"


def test_a_subflow_the_run_has_not_entered_cannot_be_rewound(client, flow, admin_user):
    work = flow_graph_work.begin(flow, admin_user, ["r a s b"], ["start x end"])

    response = rewind(client, work, "s")

    assert response.status_code == 409, response.json()
    (reason,) = [r for r in response.json()["error"]["params"]["reasons"] if r["code"] == "node_not_done"]
    assert reason["node_key"] == work.keys["s"]
