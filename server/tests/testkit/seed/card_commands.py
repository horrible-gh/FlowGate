"""Command cards for the card_commands tests: the card, its scripts and runs a dead server left behind.

    from testkit.seed import card_commands
    key = card_commands.command_card(flow, user)                      # an ``exec`` card on a Flow without a draft
    card_commands.write_script(folder, "fail.py")                     # a script a card command runs
    card_commands.release_scripts(folder)                             # lets every running hold.py end
    run = card_commands.left_running(flow, key, graph_run_id="r1")    # a run row a dead server left running
    card_commands.queue_request(run["command_run_id"], folder, owner=None)   # its queue request (waiting, or claimed)

The builders call the server's own services and stores; they need ``store``.
"""
from __future__ import annotations

from pathlib import Path

RELEASE_FLAG = "release.flag"
# hold.py waits for the release flag with a timed event wait (a termination condition, never a fixed sleep).
HOLD = (
    "import threading, time\n"
    "from pathlib import Path\n"
    "event = threading.Event()\n"
    "deadline = time.monotonic() + 120\n"
    f"while not Path('{RELEASE_FLAG}').exists() and time.monotonic() < deadline:\n"
    "    event.wait(0.05)\n"
    "print('released')\n"
)
SCRIPTS = {
    "ok.py": "print('ok')\n",
    "fail.py": "import sys\nprint('bad')\nsys.exit(3)\n",
    "hold.py": HOLD,
    "write.py": "from pathlib import Path\nPath('written.txt').write_text('hello\\n')\n",
    "secret.py": "print('deploy token=abc123secret done')\n",
    "long.py": "print('first line')\nprint('x' * 5000)\nprint('last line')\n",
    "argv.py": "import sys\nprint(sys.argv[1:])\n",
}


def command_card(flow: dict, user: dict, label: str = "Copy files") -> str:
    """Place one command (``exec``) card on a Flow that has no draft yet and return its node key."""
    from testkit.seed import cards

    return cards.add_cards(flow, user, [label], node_type="exec")[0]["node_key"]


def plain_card(flow: dict, user: dict, label: str = "Plain card") -> str:
    """Place one card that is not a command card on a Flow that has no draft yet and return its node key."""
    from testkit.seed import cards

    return cards.add_cards(flow, user, [label], node_type="custom")[0]["node_key"]


def write_script(folder, name: str) -> Path:
    """Write one of ``SCRIPTS`` into ``folder`` (a Flow's worktree) and return its path."""
    path = Path(folder) / name
    path.write_text(SCRIPTS[name], encoding="utf-8")
    return path


def release_scripts(folder) -> None:
    """Let every ``hold.py`` running in ``folder`` end."""
    (Path(folder) / RELEASE_FLAG).write_text("go\n", encoding="utf-8")


def left_running(flow: dict, node_key: str, *, commands: tuple[str, ...] = ("python ok.py", "python ok.py"),
                 graph_run_id: str | None = None, first_running: bool = True) -> dict:
    """A run row a server that ended mid-run left: status running, the first command running (or done), the
    rest pending. Returns the stored row."""
    from flowgate.card_commands import repository, runner
    from flowgate.infra.db.connection import get_store

    items = [{"command": line, "cwd": ".", "timeout_seconds": 30, "on_failure": "stop"} for line in commands]
    results = runner.blank_results(items)
    results[0]["status"] = runner.RUNNING if first_running else runner.SUCCEEDED
    results[0]["started_at"] = repository.now()
    with get_store().transaction():
        return repository.insert_run(flow["group_id"], node_key, graph_run_id, "flow", None, results)


def this_server_owner() -> str:
    """A queue claim owner of this very server (``<instance>#<claim>``), as a worker of this process would hold."""
    import os

    from flowgate.infra.git.locks import instance_registry

    return f"{instance_registry.current_instance_id() or f'proc:{os.getpid()}'}#own-claim"


def queue_request(command_run_id: str, folder, *, owner: str | None = None) -> dict:
    """One command queue request of the card run ``command_run_id`` (its ``source_ref``): waiting in the queue, or
    claimed (running) by ``owner`` when given. Nothing starts it. Returns the stored request row."""
    from flowgate.card_commands import runner
    from flowgate.infra.process import command_queue, command_runs

    request = command_queue.enqueue("card", ["python", "ok.py"], folder, source_ref=runner.source_ref(command_run_id))
    if owner is not None:
        assert command_runs.claim(request["run_id"], owner, command_runs.stamp(300), 0)
    return request_of(request["run_id"])


def request_of(request_id: str) -> dict:
    """The stored row of a command queue request."""
    from flowgate.infra.process import command_runs

    return command_runs.get(request_id)


def command_cards(flow: dict, user: dict, count: int) -> list[str]:
    """Place ``count`` command (``exec``) cards on a Flow that has no draft yet and return their node keys."""
    from testkit.seed import cards

    return [card["node_key"] for card in cards.add_cards(flow, user, [f"Copy files {n}" for n in range(count)],
                                                         node_type="exec")]


def dead_server() -> str:
    """A server instance that is proved dead: its row names a process of this host that has ended. Returns the id a
    claim owner of that server starts with (``<id>#<claim>``)."""
    import secrets
    import subprocess
    import sys

    from flowgate.delivery.gate.repository import git_concurrency
    from flowgate.infra.git.locks import instance_registry

    pid = int(subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True,
                             check=True).stdout)
    instance = "inst_dead_" + secrets.token_hex(8)
    git_concurrency.insert_instance(instance, instance_registry.node_key(), pid, "ended")
    return instance


def worktree_state(flow: dict) -> dict | None:
    """The Git state row of the Flow (its branch, whether its worktree is registered), or None."""
    from flowgate.delivery.gate.merge import review as git_service

    return git_service.db_git.get_state(flow["group_id"])


def registered_worktree(flow: dict):
    """Folder of the Flow's worktree when one is registered for it, else None."""
    from testkit.seed import delivery_gate

    state = worktree_state(flow)
    return delivery_gate.worktree_path(flow, state) if state and state.get("worktree_registered") else None


def project_source_folder(project: dict) -> Path:
    """The source folder of a project without Git integration (what its AI cards and command cards run in), made."""
    from testkit.seed import delivery_gate

    folder = Path(delivery_gate.base_checkout(project))
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def command_revision(flow: dict, user: dict) -> dict:
    """Confirm the revision ``R -> command card -> command card`` of ``flow``, its R card bound to a new root document.

    Returns ``{"root": node key, "card": node key, "next": node key, "root_doc": doc id}``. A run of it starts with the
    root done and opens ``card``; ``next`` has no commands until a test registers some.
    """
    from flowgate.flow.graph.engine import graph_service
    from flowgate.flow.graph.engine.nodes import confirm
    from flowgate.flow.graph.model import draft_request
    from flowgate.flow.graph.store import definition_store
    from testkit.seed import delivery_gate

    root = delivery_gate.root_document(flow, user)
    current = definition_store.draft(flow["group_id"])
    request = draft_request.parse_draft({
        "draft_version": current["draft_version"] if current else 0,
        "nodes": [{"client_key": "tmp_r", "node_type": "document", "doc_type": "R", "label": "R"},
                  {"client_key": "tmp_c", "node_type": "exec", "doc_type": None, "label": "Copy files"},
                  {"client_key": "tmp_n", "node_type": "exec", "doc_type": None, "label": "Next files"}],
        "edges": [{"client_key": "tmp_e1", "source": "tmp_r", "target": "tmp_c"},
                  {"client_key": "tmp_e2", "source": "tmp_c", "target": "tmp_n"}],
    })
    if request.errors:
        raise AssertionError(f"invalid draft request: {request.errors}")
    saved = graph_service.save_draft(flow, user["user_id"], request, None)
    version = definition_store.draft(flow["group_id"])["draft_version"]
    confirm.confirm_revision(flow, user["user_id"], version, definition_store.latest_revision_no(flow["group_id"]),
                             None)
    return {"root": saved["key_map"]["tmp_r"], "card": saved["key_map"]["tmp_c"], "next": saved["key_map"]["tmp_n"],
            "root_doc": root["doc_id"]}


def running_request(command_run: dict) -> dict | None:
    """The queue request of the command that ``command_run`` runs now, once its process was started, else None."""
    from flowgate.card_commands import runner
    from flowgate.infra.process import command_runs

    return next((row for row in command_runs.by_source(runner.source_ref(command_run["command_run_id"]))
                 if row["status"] == "running" and row.get("target_pid")), None)
