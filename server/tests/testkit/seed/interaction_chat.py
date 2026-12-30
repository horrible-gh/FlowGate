"""Chat records for the interaction/chat tests: command requests, run changes, scripts, titles, a disposed Flow.

    from testkit.seed import interaction_chat
    interaction_chat.command_request(chat, user, status="running")   # a request row a dead server left behind
    interaction_chat.run_change(chat)                                # a stored change summary of one run
    interaction_chat.write_script(folder, "hold.py")                 # a script a chat command runs
    interaction_chat.fake_program(folder, "php")                     # a program on the worktree's PATH that prints its argv
    interaction_chat.link_program(folder, "remove", target)          # a link to a program there
    interaction_chat.title_provider(folder, "{mark}: Billing review") # a CLI provider that answers title requests
    interaction_chat.release_scripts(folder)                         # lets every running hold.py end
    interaction_chat.write_instruction(flow, node_key)               # the written instruction of a card
    interaction_chat.crowded_draft(flow, user, 299)                  # a draft one card short of the size limit
    interaction_chat.retitle_chat(chat["doc_id"], "New title")       # the document title only (no debt marker)
    interaction_chat.dispose_flow(flow)                              # the Flow's terminal discard document

The builders call the server's own services and stores; they need ``store``.
"""
from __future__ import annotations

import itertools
import sys
from pathlib import Path

_numbers = itertools.count(1)

RELEASE_FLAG = "release.flag"
STARTED_FLAG = "started.flag"      # hold.py writes it when it starts: proof that the command really ran
# hold.py waits for the release flag with a timed event wait (a termination condition, never a fixed sleep).
HOLD = (
    "import threading, time\n"
    "from pathlib import Path\n"
    f"Path('{STARTED_FLAG}').write_text('go\\n')\n"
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
    "write_b.py": "from pathlib import Path\nPath('other.txt').write_text('second\\n')\n",
    "edit.py": "from pathlib import Path\nwith Path('README.md').open('a') as f:\n    f.write('one more line\\n')\n",
    "remove.py": "from pathlib import Path\nPath('shared.txt').unlink()\n",
    "revert.py": "from pathlib import Path\nPath('scratch.txt').write_text('tmp\\n')\nPath('scratch.txt').unlink()\n",
}


def write_script(folder, name: str) -> Path:
    """Write one of ``SCRIPTS`` into ``folder`` (a Flow's worktree) and return its path."""
    path = Path(folder) / name
    path.write_text(SCRIPTS[name], encoding="utf-8")
    return path


def fake_program(folder, name: str) -> Path:
    """A program ``name`` that prints ``<name> <arguments>``, in the ``.venv/bin`` of ``folder`` (a Flow's worktree):
    commands look there before the server's PATH, so the real program need not be installed. POSIX only. Write it after
    the chat run started: the first run of a Flow resets its new worktree."""
    path = Path(folder) / ".venv" / "bin" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\nimport sys\nprint({name!r}, *sys.argv[1:])\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def link_program(folder, name: str, target) -> Path:
    """A link ``name`` to the program ``target``, where :func:`fake_program` puts its programs."""
    path = Path(folder) / ".venv" / "bin" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(target)
    return path


TITLE_REPLY = (
    "import re, sys\n"
    "asked = sys.stdin.buffer.read().decode('utf-8')\n"
    "mark = re.search('TITLE-[0-9a-f]{4}', asked).group()\n"
    "reply = REPLY.replace('{mark}', mark).replace('{asked}', asked)\n"
    "sys.stdout.buffer.write(reply.encode('utf-8'))\n"
)


def title_provider(folder, reply: str, *, kind: str = "custom") -> dict:
    """Register a CLI provider whose real process prints ``reply``: ``{mark}`` is the label the request asks for,
    ``{asked}`` the whole request."""
    from testkit.seed import providers

    path = Path(folder) / f"title_reply_{next(_numbers)}.py"
    path.write_text(TITLE_REPLY.replace("REPLY", ascii(reply)), encoding="utf-8")
    return providers.register_provider(kind=kind, cli_command=f'"{sys.executable}" "{path}"')


def release_scripts(folder) -> None:
    """Let every ``hold.py`` running in ``folder`` end."""
    (Path(folder) / RELEASE_FLAG).write_text("go\n", encoding="utf-8")


def write_instruction(flow: dict, node_key: str, body: str = "Build the report page and list its totals.\n") -> dict:
    """Write the instruction document of a work card of ``flow`` (the line the card shows as its instruction)."""
    from flowgate.flow.card.documents import lines, slots
    from flowgate.infra.storage import paths
    from flowgate.workspace.document.repository import documents as stored

    line = lines.line_document(flow["group_id"], node_key, slots.INSTRUCTION, "document", "T")
    doc = (line or {}).get("document")
    if doc is None:
        raise AssertionError(f"card {node_key} has no instruction document: {line}")
    if not (doc.get("file_path") or "").strip():
        path = paths.document_path(project_id=flow["project_id"], group_code=flow["group_id"],
                                   doc_code=f"I{next(_numbers):03d}", filename="instruction.md",
                                   module=flow.get("module") or "none", branch="main")
        path.parent.mkdir(parents=True, exist_ok=True)
        doc = stored.update(doc["doc_id"], {"file_path": paths.to_storage_relative(path, flow["project_id"])}) or doc
    target = paths.resolve_storage_path(doc["file_path"], doc["project_id"], branch="main")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"---\ndoc_id: {doc['doc_id']}\n---\n\n{body}", encoding="utf-8")
    return doc


def command_request(chat: dict, user: dict, *, status: str = "pending_approval", ai_run_id: str | None = None,
                    program: str = "python", args=("ok.py",), cwd: str = ".", timeout_seconds: int = 30,
                    error_code: str | None = None, run_start_seq: int | None = None) -> dict:
    """A stored chat command request of ``user`` in ``chat`` (no live run behind it), returned as stored."""
    from flowgate.interaction.chat.session import repository

    number = next(_numbers)
    return repository.insert_command(
        request_id=f"ccr_seed{number:018d}", ai_run_id=ai_run_id or f"aiv2_seed_{number:06d}",
        doc_id=chat["doc_id"], project_id=chat["project_id"], group_id=chat["group_id"], token_id=None,
        issued_to=user["user_id"], provider_name=None, program=program, args=list(args), cwd_relative=cwd,
        timeout_seconds=timeout_seconds, category="test_build", policy="user_approval", status=status,
        decision_source=None, error_code=error_code, run_start_seq=run_start_seq)


def run_change(chat: dict, *, run_id: str | None = None, files: list[dict] | None = None) -> dict:
    """A stored change summary of one run of ``chat`` (its trees do not exist in any worktree)."""
    from flowgate.infra.db.connection import now_iso
    from flowgate.interaction.chat.session import repository

    number = next(_numbers)
    listed = files if files is not None else [{"path": "a.txt", "status": "added", "insertions": 1, "deletions": 0}]
    return repository.upsert_run_change(
        run_id=run_id or f"aiv2_seed_change_{number:06d}", doc_id=chat["doc_id"], project_id=chat["project_id"],
        group_id=chat["group_id"], start_tree="0" * 40, end_tree="1" * 40, run_started_at=now_iso(),
        run_finished_at=now_iso(), files=listed, insertions=len(listed), deletions=0)


def retitle_chat(doc_id: str, title: str) -> dict:
    """Change the document title only, the way a rename that owes nothing does."""
    from flowgate.workspace.document.repository import documents

    return documents.update(doc_id, {"title": title})


def dispose_flow(flow: dict) -> None:
    """Dispose the Flow through the group service (its terminal discard document)."""
    from flowgate.workspace.document.workflow import process

    result = process.dispose_group(flow["group_id"], "", "test")
    if result.get("status") == "error":
        raise AssertionError(f"dispose_group failed: {result}")


def crowded_draft(flow: dict, user: dict, nodes: int) -> dict:
    """Save a draft of ``nodes`` cards (a start card of the Flow's requirement and work cards, no edge) through the
    Graph's own draft save, the way ``delivery_gate.gate_flow`` saves its two cards; returns the ``key_map``.
    The Flow's requirement root (``delivery_gate.root_document``) must exist first."""
    from flowgate.flow.graph.engine import graph_service
    from flowgate.flow.graph.model import draft_request
    from flowgate.flow.graph.store import definition_store

    current = definition_store.draft(flow["group_id"])
    cards = [{"client_key": "tmp_start", "node_type": "document", "doc_type": "R", "label": "Requirement"}]
    cards += [{"client_key": f"tmp_card{i}", "node_type": "document", "doc_type": "T", "label": f"Card {i}"}
              for i in range(nodes - 1)]
    request = draft_request.parse_draft({"draft_version": current["draft_version"] if current else 0,
                                         "nodes": cards, "edges": []})
    if request.errors:
        raise AssertionError(f"invalid draft request: {request.errors}")
    return graph_service.save_draft(flow, user["user_id"], request, None)["key_map"]
