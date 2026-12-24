"""Source package data: finished AI runs with their worker token, worktree files, remote tool grants and history.

Server imports are made inside the functions (the modules need the store first).
"""
from __future__ import annotations

import hashlib
import itertools
from pathlib import Path

_numbers = itertools.count(1)
# Request bodies of ``POST /remote/<operation>`` for the source root of the remote tool tests.
READ_BODY = {"path": "app/main.py"}
OPERATION_BODIES = {
    "read": {"path": "app/main.py"},
    "stat": {"path": "app/main.py"},
    "grep": {"pattern": "TODO"},
    "glob": {"pattern": "**/*.py"},
    "write": {"path": "docs/new.md", "content": "x", "mode": "create"},
    "patch": {"path": "app/main.py", "old_string": "hi", "new_string": "yo"},
    "move": {"source_path": "docs/readme.md", "target_path": "docs/moved.md"},
    "remove": {"path": "docs/readme.md"},
}


def create_cli_run(flow: dict, owner: dict, *, doc_type: str = "TR", action_scope: str = "edit") -> dict:
    """A finished AI run of ``flow`` and the live worker token of that run (what a CLI worker sends).

    Returns ``run_id``, ``token_id``, ``raw_token``, ``document``, ``provider_id`` and ``flow``.
    """
    from flowgate.account.identity.tokens import service as tokens
    from flowgate.ai.invoke.repository import ai_invoke_runs
    from flowgate.infra.db.connection import now_iso
    from testkit.seed import documents, providers

    document = documents.create_document(flow, owner, type_code=doc_type, status="open")
    run_id = f"run-snap-{next(_numbers)}"
    issued = tokens.issue(project=flow["project_id"], group_id=flow["group_id"], action_scope=action_scope,
                          doc_ref=document["doc_id"], issued_to=owner["user_id"], ai_run_id=run_id)
    provider = providers.register_provider()
    stamp = now_iso()
    ai_invoke_runs.upsert({
        "run_id": run_id, "group_id": flow["group_id"], "project_id": flow["project_id"],
        "doc_ref": document["doc_id"], "mode": "single", "provider_id": provider["id"],
        "token_id": issued["token_id"], "issued_to": owner["user_id"],
        "started_at": stamp, "finished_at": stamp, "created_at": stamp, "updated_at": stamp,
    })
    return {"run_id": run_id, "token_id": issued["token_id"], "raw_token": issued["raw_token"],
            "document": document, "provider_id": provider["id"], "flow": flow, "owner": owner}


def write_worktree(root: Path, files: dict) -> None:
    """Put ``files`` into the live worktree ``root`` (a group's slot), creating folders."""
    for rel, data in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def op_log_rows() -> list[dict]:
    """The remote tool operation history, oldest first.

    The server only writes this table, so the single reader lives here (the test database's own backend,
    not a server function). Tests reach it through the ``op_log`` fixture.
    """
    from flowgate.infra.db.connection import get_store

    return get_store()._db.fetch_all(
        "SELECT op, result, error_code, target_path, target_pattern, bytes_processed "
        "FROM remote_tool_op_log ORDER BY log_id", [])


def card_report_with_file(flow: dict, owner: dict, path: Path) -> dict:
    """A card of ``flow`` whose report line shows a document whose body file is ``path``.

    ``path`` must not exist yet (the document service refuses to attach a body file that is already there);
    the caller writes the file afterwards. The row stores ``path`` the way a stored body file is stored
    (relative to the storage root when it lies inside it), so the card document write gate recognises the
    file as a card document body.
    """
    from flowgate.flow.card.documents import repository as card_lines
    from flowgate.infra.storage import paths as storage_paths
    from testkit.seed import cards, documents

    group_id = flow["group_id"]
    node = cards.add_cards(flow, owner, ["Card with a body file"])[0]
    line = next(row for row in card_lines.rows(group_id) if row["node_key"] == node["node_key"]
                and row["slot"] == "report")
    root = storage_paths.get_storage_root(flow["project_id"]).resolve()
    try:
        stored = path.resolve().relative_to(root).as_posix()
    except ValueError:
        stored = str(path.resolve())
    document = documents.create_document(flow, owner, type_code=line["doc_type"], status="open", seq=900,
                                         file_path=stored)
    card_lines.rebind(group_id, node["node_key"], "report", line["doc_type"], document["doc_id"])
    return document


# ── Chat encoding probe helpers ─────────────────────────────────────────────────────────────────

def probe_of(token: dict) -> str:
    """The encoding probe line the server expects a worker to put at the end of a turn for ``token``."""
    from flowgate.ai.source import encoding_probe

    return encoding_probe.probe_for(token["token_id"])


def damaged(text: str, codec: str) -> str:
    """``text`` as a wrong code page would leave it (characters it cannot hold become ``?``)."""
    return text.encode(codec, errors="replace").decode(codec)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def tr2_owned_paths(group_id: str, document: dict, owner: dict, *paths: str) -> None:
    """An approved TR2 document of the Flow now owns ``paths`` (a succeeded approval attempt with its ledger row)."""
    from flowgate.delivery.report.repository import tr2_approval_attempts as attempts
    from flowgate.delivery.report.repository import tr_commit_ledger as ledger

    attempt = attempts.create(doc=document, actor_user_id=owner["user_id"], spec_fingerprint="s" * 64,
                              baseline_fingerprint="b" * 64, request_key=None)
    row = ledger.record_commit(group_id=group_id, doc_id=document["doc_id"], commit_sha="a" * 40,
                               commit_subject="tr2 approval", attempt_id=attempt["attempt_id"])
    attempts.finish(attempt["attempt_id"], state="succeeded", result_code="applied", ledger_row_id=row["id"],
                    commit_json={"paths": list(paths)})


def store_grant(project_id: str, issued: dict, scopes, *, grant_id: str | None = None, status: str = "active",
                expires_at: str | None = None, report_doc_id: str | None = None) -> str:
    """Stores a remote-tool grant with ``scopes`` over the token ``issued`` (a token issue result); returns its id."""
    from flowgate.account.identity.repository import tokens as db_tokens
    from flowgate.ai.source.repository import remote_tool_grants

    grant_id = grant_id or f"grant_{issued['token_id']}"
    remote_tool_grants.create({
        "grant_id": grant_id, "token_hash": db_tokens.get_by_id(issued["token_id"])["hash"], "project": project_id,
        "module": "default", "report_doc_id": report_doc_id, "status": status, "expires_at": expires_at,
    }, list(scopes))
    return grant_id


def remote_grant(project_id: str, owner_id: str, scopes, **fields) -> str:
    """A stored grant with ``scopes`` (``status``, ``expires_at``, ``report_doc_id`` as in ``store_grant``); returns the raw token."""
    from flowgate.account.identity.tokens import service as tokens

    issued = tokens.issue(project_id, None, "review", None, owner_id)
    store_grant(project_id, issued, scopes, **fields)
    return issued["raw_token"]
