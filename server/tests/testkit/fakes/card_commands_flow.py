"""A run of a Flow with a command card, as the card_commands Flow tests start, read and stop it."""
import pytest

from testkit import wait
from testkit.seed import card_commands, flow_graph

OK = {"command": "python ok.py"}
FAIL = {"command": "python fail.py"}
HOLD = {"command": "python hold.py", "on_failure": "continue"}
WRITE = {"command": "python write.py"}


def started_flow(client, flow, flow_id, admin_user, worktree, items):
    """The Flow's revision ``R -> command card`` with the card's commands registered, and its run started."""
    keys = card_commands.command_revision(flow, admin_user)
    for name in ("ok.py", "fail.py", "hold.py", "write.py"):
        card_commands.write_script(worktree, name)
    saved = client.put(f"/api/v1/flows/{flow_id}/nodes/{keys['card']}/commands", json={"commands": items})
    assert saved.status_code == 200, saved.text
    started = client.post(f"/api/v1/flows/{flow_id}/runs", json={"revision_no": None})
    assert started.status_code == 201, started.text
    return keys, started.json()["run"]["run_id"]


def card_row(client, flow_id, keys):
    """The card's row of the Flow's current run, or None once no run is current."""
    response = client.get(f"/api/v1/flows/{flow_id}/runs/current")
    assert response.status_code == 200, response.text
    run = response.json().get("run")
    return None if run is None else next(row for row in run["node_runs"] if row["node_key"] == keys["card"])


def run_statuses(client, flow_id, node_key):
    return [run["status"] for run in command_runs(client, flow_id, node_key)]


def command_runs(client, flow_id, node_key):
    response = client.get(f"/api/v1/flows/{flow_id}/nodes/{node_key}/command-runs")
    assert response.status_code == 200, response.text
    return response.json()["runs"]


def stop(client, run_id):
    response = client.post(f"/api/v1/runs/{run_id}/stop", json={})
    assert response.status_code == 200, response.text
    return response.json()


def status_of(run_id):
    row = flow_graph.run_row(run_id)
    return row["status"], row["idle_reason"]


@pytest.fixture
def holding(client, flow, flow_id, admin_user, worktree, command_controller):
    """A run whose command card runs ``hold.py`` (a failure goes on with the next command), ``write.py`` after it.
    Returns ``(node keys, run id, the queue request of hold.py)``."""
    keys, run_id = started_flow(client, flow, flow_id, admin_user, worktree, [HOLD, WRITE])
    request = wait.until(lambda: next((card_commands.running_request(run)
                                       for run in command_runs(client, flow_id, keys["card"])), None),
                         timeout=30, message="the command did not start")
    yield keys, run_id, request
    card_commands.release_scripts(worktree)
