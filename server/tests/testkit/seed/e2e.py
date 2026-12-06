"""Worlds for the e2e scenarios: the data a scenario starts from, built before the server process starts.

    from testkit.seed import e2e
    world = e2e.chat_world(fake_cli.command)
    world = e2e.git_world(git_remote("main"))
    keys = e2e.confirm_graph(world["flow"], world["admin"], nodes, edges)

The builders call the server's own services in this process (they need ``store``); the server process
then opens the same database file and storage folder, so a scenario sees them through HTTP only.
"""
from __future__ import annotations

import shlex
import sys
from pathlib import Path

# Scripts a command card runs inside the Flow's worktree. ``deliver.py`` commits one file on the Flow's branch.
DELIVER = (
    "import subprocess\n"
    "from pathlib import Path\n"
    "Path('feature.txt').write_text('feature\\n')\n"
    "ident = ['-c', 'user.name=T', '-c', 'user.email=t@t']\n"
    "subprocess.run(['git', 'add', 'feature.txt'], check=True)\n"
    "subprocess.run(['git', *ident, 'commit', '-m', 'feat: add feature'], check=True)\n"
)
SCRIPTS = {"deliver.py": DELIVER, "ok.py": "print('ok')\n"}


def chat_world(cli_command: str) -> dict:
    """An administrator, a project, a Flow without Git, a conversation (CH) and one provider running ``cli_command``."""
    from testkit import seed

    admin = seed.users.create_admin()
    project = seed.projects.create_project(admin)
    flow = seed.flows.create_flow(project)
    chat = seed.conversations.create_conversation(flow, admin)
    provider = seed.providers.register_provider(cli_command=cli_command)
    return {"admin": admin, "project": project, "flow": flow, "chat": chat, "provider": provider}


def git_world(remote, cli_command: str | None = None) -> dict:
    """An administrator, a project connected to ``remote`` and a Flow with its branch and worktree (``worktree``);
    with ``cli_command`` also one provider (``provider``) that runs it."""
    from testkit import seed
    from testkit.seed import delivery_gate

    admin = seed.users.create_admin()
    project = seed.projects.create_project(admin)
    delivery_gate.connect_git(project, remote)
    flow = seed.flows.create_flow(project)
    state = delivery_gate.open_worktree(flow)
    provider = seed.providers.register_provider(cli_command=cli_command) if cli_command else None
    return {"admin": admin, "project": project, "flow": flow, "remote": remote, "provider": provider,
            "worktree": Path(delivery_gate.worktree_path(flow, state)), "base": Path(delivery_gate.base_checkout(project))}


def script_command(name: str) -> str:
    """The command line that runs one of `SCRIPTS` with the interpreter of this test run (no `python` on PATH needed)."""
    return " ".join(shlex.quote(part) for part in (sys.executable, name))


def write_script(folder, name: str) -> Path:
    """Write one of ``SCRIPTS`` into ``folder`` (a Flow's worktree) and return its path."""
    path = Path(folder) / name
    path.write_text(SCRIPTS[name], encoding="utf-8")
    return path


def confirm_graph(flow: dict, user: dict, nodes: list[dict], edges: list[tuple[str, str]]) -> dict:
    """Confirm a revision of ``flow`` whose first card is the requirement root (``R``, bound to a new document).

    ``nodes`` are draft nodes with a ``client_key`` (the first one must be the ``R`` card); ``edges`` pair client keys.
    Returns ``{client key: node key}`` plus ``"root_doc"``.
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
        "nodes": nodes,
        "edges": [{"client_key": f"tmp_e{index}", "source": source, "target": target}
                  for index, (source, target) in enumerate(edges, start=1)],
    })
    if request.errors:
        raise AssertionError(f"invalid draft request: {request.errors}")
    saved = graph_service.save_draft(flow, user["user_id"], request, None)
    version = definition_store.draft(flow["group_id"])["draft_version"]
    confirm.confirm_revision(flow, user["user_id"], version, definition_store.latest_revision_no(flow["group_id"]),
                             None)
    return {**saved["key_map"], "root_doc": root["doc_id"]}
