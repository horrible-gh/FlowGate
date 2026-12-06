"""Fixtures of the e2e scenarios: a seeded world, a real server process over it and a fake AI CLI."""
import pytest

from testkit import wait
from testkit.fakes.e2e import e2e_runtime, e2e_server, fake_cli  # noqa: F401 -- fixtures
from testkit.fakes.e2e_self_check import fake_check  # noqa: F401 -- fixture
from testkit.seed import e2e as e2e_seed
from testkit.seed import e2e_self_check


@pytest.fixture
def chat_world(store, fake_cli):
    """Administrator, project, Flow, conversation and a provider whose command is ``fake_cli``."""
    return e2e_seed.chat_world(fake_cli.command)


@pytest.fixture
def chat_session(chat_world, e2e_server):
    """``(client, world)``: the server of ``chat_world`` is running and the administrator is signed in."""
    client = e2e_server.start().client()
    client.login(chat_world["admin"])
    return client, chat_world


@pytest.fixture
def git_world(store, storage_root, git_remote, fake_cli):
    """Administrator, a project connected to a real bare repository, a Flow with its worktree and the fake CLI provider."""
    return e2e_seed.git_world(git_remote("main"), fake_cli.command)


@pytest.fixture
def git_chat_session(git_world, e2e_server):
    """``(client, world)``: ``git_world`` plus a conversation (CH) of its Flow; the server is running and the administrator is signed in."""
    from testkit import seed

    world = {**git_world, "chat": seed.conversations.create_conversation(git_world["flow"], git_world["admin"])}
    client = e2e_server.start().client()
    client.login(world["admin"])
    return client, world


@pytest.fixture
def graph_run(git_world, e2e_server):
    """Factory ``graph_run(nodes, edges, commands={})`` -> ``(client, world, keys)``: the revision is confirmed, the
    commands are registered on the named cards through the running server, and the administrator is signed in.
    The run is not started."""
    def make(nodes, edges, commands=None, scripts=("ok.py",)):
        world = git_world
        keys = e2e_seed.confirm_graph(world["flow"], world["admin"], nodes, edges)
        for name in scripts:
            e2e_seed.write_script(world["worktree"], name)
        client = e2e_server.start().client()
        client.login(world["admin"])
        flow_id = world["flow"]["group_id"]
        for client_key, items in (commands or {}).items():
            saved = client.put(f"/api/v1/flows/{flow_id}/nodes/{keys[client_key]}/commands", json_body={"commands": items})
            assert saved.status_code == 200, saved.text
        return client, world, keys

    return make


@pytest.fixture
def run_state(e2e_server):
    """``run_state(client, flow_id)`` -> the Flow's current run (``None`` once no run is current)."""
    def read(client, flow_id):
        response = client.get(f"/api/v1/flows/{flow_id}/runs/current")
        assert response.status_code == 200, f"{response.text}\n{e2e_server.log_tail()}"
        return response.json().get("run")

    return read


@pytest.fixture
def node_status(run_state):
    """``node_status(client, flow_id, node_key)`` -> the status of that card in the current run (``None`` without a run)."""
    def read(client, flow_id, node_key):
        run = run_state(client, flow_id)
        row = next((r for r in (run or {}).get("node_runs", []) if r["node_key"] == node_key), None)
        return None if row is None else row["status"]

    return read


@pytest.fixture
def until_status(node_status, e2e_server):
    """``until_status(client, flow_id, node_key, status)`` waits for a card to reach ``status``; the failure shows the server log."""
    def wait_for(client, flow_id, node_key, status, timeout=25):
        try:
            wait.until(lambda: node_status(client, flow_id, node_key) == status, timeout=timeout,
                       message=f"card {node_key} did not reach {status}")
        except AssertionError as error:
            raise AssertionError(f"{error}; it is {node_status(client, flow_id, node_key)}\n{e2e_server.log_tail()}") from None

    return wait_for


@pytest.fixture
def gate_settings(e2e_server):
    """``gate_settings(client, flow_id, gate_key, **settings)`` sets the confirm gate: manual confirm, hold mode unless given."""
    def apply(client, flow_id, gate, **settings):
        for field, value in {"auto_approve": False, "merge_mode": "hold", **settings}.items():
            saved = client.patch(f"/api/v1/flows/{flow_id}/nodes/{gate}/settings", json_body={"field": field, "value": value})
            assert saved.status_code == 200, saved.text

    return apply


@pytest.fixture
def confirm_gate(e2e_server):
    """``confirm_gate(client, run_id, gate_key, request_id)`` confirms the gate and returns the settled decision.

    The decision of a merge + push confirm is applied by the server's own job runner, so this waits for it to leave
    ``accepted``; a hold-mode confirm is settled by the answer itself.
    """
    def confirm(client, run_id, gate, request_id):
        answer = client.post(f"/api/v1/runs/{run_id}/nodes/{gate}/gate-decision",
                             json_body={"decision": "confirm", "request_id": request_id})
        assert answer.status_code in (200, 202), f"{answer.text}\n{e2e_server.log_tail()}"

        def settled():
            history = client.get(f"/api/v1/runs/{run_id}/nodes/{gate}/gate-decisions")
            assert history.status_code == 200, history.text
            latest = history.json()["latest"]
            return latest if latest and latest["status"] not in ("accepted", "applying") else None

        return wait.until(settled, timeout=60, message=f"the gate decision did not settle\n{e2e_server.log_tail()}")

    return confirm


@pytest.fixture
def ai_card():
    """``ai_card(client, world, card_key, review_count=0, provider=None)`` makes the card an AI card of ``provider`` (a
    provider id; default the world's provider): no instruction stage, the provider writes the result and reviews it
    ``review_count`` times."""
    def apply(client, world, card, review_count=0, provider=None):
        flow_id, provider = world["flow"]["group_id"], provider or world["provider"]["id"]
        settings = {"instruction": "omit", "run_ai": provider, "review_ai": provider, "review_count": review_count}
        for field, value in settings.items():
            saved = client.patch(f"/api/v1/flows/{flow_id}/nodes/{card}/settings", json_body={"field": field, "value": value})
            assert saved.status_code == 200, saved.text

    return apply


@pytest.fixture
def start_run():
    """``start_run(client, flow_id)`` starts the Flow's run and returns its id."""
    def start(client, flow_id):
        started = client.post(f"/api/v1/flows/{flow_id}/runs", json_body={"revision_no": None})
        assert started.status_code == 201, started.text
        return started.json()["run"]["run_id"]

    return start


@pytest.fixture
def failure_report(e2e_server, run_state, fake_cli):
    """``failure_report(client, flow_id, error)`` -> an AssertionError that carries the cards, the CLI calls and the server log."""
    import json

    def report(client, flow_id, error):
        rows = [{k: r.get(k) for k in ("node_key", "status", "stage", "wait_reason", "dispatch", "awaiting_approval")}
                for r in (run_state(client, flow_id) or {}).get("node_runs", [])]
        calls = [{k: v for k, v in call.items() if k != "prompt"} for call in fake_cli.invocations()]
        return AssertionError(f"{error}\ncards={json.dumps(rows)}\ncalls={json.dumps(calls)}\n{e2e_server.log_tail()[-2500:]}")

    return report


@pytest.fixture
def second_cli(e2e_runtime):
    """A second fake CLI with its own plan and record (a second provider for cards that run side by side)."""
    from testkit.fakes.e2e import FakeCli

    folder = e2e_runtime / "second"
    folder.mkdir()
    return FakeCli(folder)


@pytest.fixture
def self_check_session(git_world, e2e_server):
    """``(client, world)``: ``git_world`` with a report and a draft owner token; the server is running and the
    administrator is signed in."""
    world = e2e_self_check.report_world(git_world)
    client = e2e_server.start().client()
    client.login(world["admin"])
    return client, world


@pytest.fixture
def ended_run(e2e_server):
    """``ended_run(client, runs_url, run_id, token=None)`` waits until the server's own queue worker has run the
    ``fake_check`` command of the Self-check run and it is no longer waiting or running, then returns the run as read;
    the failure shows the server log."""
    def wait_for(client, runs_url, run_id, token=None):
        def ended():
            response = client.get(f"{runs_url}/{run_id}", token=token)
            assert response.status_code == 200, f"{response.text}\n{e2e_server.log_tail()}"
            run = response.json()
            return run if run["status"] in ("completed", "failed", "cancelled") else None

        try:
            return wait.until(ended, timeout=60, interval=0.2, message="the Self-check run did not end")
        except AssertionError as error:
            raise AssertionError(f"{error}\n{e2e_server.log_tail()}") from None

    return wait_for
