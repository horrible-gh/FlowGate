"""Source package data: finished AI runs for the Snapshot CLI routes and Snapshot rows in every state.

Snapshots can no longer be requested or materialized (those routes answer 410), so a test starts from rows
and folders the earlier flow left behind. The rows go through the repository's own transitions
(``create`` -> ``transition`` -> ``mark_created`` ...); the folder is laid out the way the materializer did:
``<token scratch>/source-snapshots/<snapshot_id>/{snapshot.json, README.md, source/...}``.
Server imports are made inside the functions (the modules need the store first).
"""
from __future__ import annotations

import hashlib
import itertools
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

_numbers = itertools.count(1)
SCOPE = "selected_files"
OWNER = "flowgate.source-snapshot"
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


def fingerprint(files: dict) -> str:
    """The scope fingerprint of ``files`` (``{relative path: bytes}``) as the freshness check computes it."""
    digest = hashlib.sha256()
    for rel in sorted(files):
        data = files[rel]
        digest.update(rel.encode("utf-8") + b"\0" + str(len(data)).encode("ascii") + b"\0")
        digest.update(hashlib.sha256(data).hexdigest().encode("ascii") + b"\n")
    return digest.hexdigest()


def snapshot_dir(row: dict) -> Path:
    """Where the folder of snapshot ``row`` lives (it may not exist)."""
    from flowgate.account.identity.tokens import service as tokens

    return Path(tokens.scratch_dir_path(row["project_id"], row["token_id"])) / "source-snapshots" / row["snapshot_id"]


def create_snapshot(run: dict, *, status: str = "created", paths: tuple = ("README.md",), reason: str | None = None,
                    failure: tuple = ("snapshot_create_failed", "copy failed"), chain_id: str | None = None,
                    source_fingerprint: str | None = None) -> dict:
    """A Snapshot row of ``run`` in ``status``: requested, approved, rejected, created, failed or deleted.

    ``created`` and ``deleted`` rows carry ``source_fingerprint`` (a made-up one by default) and no folder;
    ``publish_snapshot`` adds one. ``reason`` is the human text of a rejection.
    """
    from flowgate.ai.source.repository import snapshot_requests as db
    from flowgate.infra.db.connection import now_iso

    flow, owner = run["flow"], run["owner"]["user_id"]
    row = db.create({
        "project_id": flow["project_id"], "group_id": flow["group_id"], "run_id": run["run_id"],
        "chain_id": chain_id, "token_id": run["token_id"], "provider_id": run["provider_id"],
        "reason": "check the plan", "scope": SCOPE, "requested_paths": list(paths), "purpose": "review",
        "source_kind": "current_worktree",
    })
    snapshot_id = row["snapshot_id"]
    if status == "requested":
        return row
    if status == "rejected":
        return db.transition(snapshot_id, "rejected", owner, reason or "not needed")[0]
    db.transition(snapshot_id, "approved", owner)
    if status == "approved":
        return db.get(snapshot_id)
    if status == "failed":
        return db.mark_failed(snapshot_id, *failure)[0]
    created = datetime.now(timezone.utc)
    db.mark_created(snapshot_id, created.isoformat(), (created + timedelta(hours=24)).isoformat(), "rev0",
                    source_fingerprint or "0" * 64, len(paths), 0)
    if status == "deleted":
        db.mark_deleted(snapshot_id, now_iso())
    return db.get(snapshot_id)


def publish_snapshot(run: dict, files: dict, *, stale: bool = False, chain_id: str | None = None) -> dict:
    """A ``created`` Snapshot of ``files`` (``{relative path: bytes}``) with its folder in place.

    ``stale`` marks it the way a failed freshness check does. A snapshot that is not stale stays ``active``
    only while the group's worktree holds the same ``files`` (see ``write_worktree``).
    """
    from flowgate.ai.source.repository import snapshot_requests as db
    from flowgate.infra.db.connection import now_iso

    row = create_snapshot(run, status="created", paths=tuple(sorted(files)), chain_id=chain_id,
                          source_fingerprint=fingerprint(files))
    place_files(row, files)
    if stale:
        db.mark_stale(row["snapshot_id"], now_iso())
    return db.get(row["snapshot_id"])


def place_files(row: dict, files: dict) -> Path:
    """Lay out the folder of ``row``: manifest, README and the copied ``source`` files."""
    final = snapshot_dir(row)
    (final / "source").mkdir(parents=True)
    for rel, data in files.items():
        target = final / "source" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    entries = [{"path": rel, "size": len(files[rel]), "sha256": hashlib.sha256(files[rel]).hexdigest()}
               for rel in sorted(files)]
    manifest = {
        "schema": 1, "owner": OWNER, "snapshot_id": row["snapshot_id"], "project_id": row["project_id"],
        "group_id": row["group_id"], "run_id": row["run_id"], "token_id": row["token_id"],
        "source_kind": "current_worktree", "scope": row["scope"], "requested_paths": row["requested_paths"],
        "created_at": row["created_at"], "expires_at": row["expires_at"], "source_revision": "rev0",
        "source_fingerprint": row["source_fingerprint"], "worktree_fingerprint": row["source_fingerprint"],
        "fingerprint": {"entries": entries}, "stale": False, "stale_detected_at": None,
    }
    (final / "snapshot.json").write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
    (final / "README.md").write_text("snapshot\n", encoding="utf-8")
    return final


def write_worktree(root: Path, files: dict) -> None:
    """Put ``files`` into the live worktree ``root`` (a group's slot), creating folders."""
    for rel, data in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def edit_keeping_mtime(path: Path, data: bytes) -> None:
    """Replace the content of ``path`` and put its modification time back (a disguised edit)."""
    before = path.stat()
    path.write_bytes(data)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))


def expire(row: dict, *, hours_ago: int = 1, attempts: int | None = None, next_at: str | None = None) -> dict:
    """Make ``row`` past its time to live (and, if told, set its failed-cleanup count and next try)."""
    from flowgate.infra.db.connection import get_store
    from flowgate.ai.source.repository import snapshot_requests as db

    past = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()
    store = get_store()
    store._execute("UPDATE snapshot_requests SET expires_at=? WHERE snapshot_id=?", [past, row["snapshot_id"]])
    if attempts is not None:
        store._execute("UPDATE snapshot_requests SET cleanup_attempts=?, cleanup_next_at=? WHERE snapshot_id=?",
                       [attempts, next_at, row["snapshot_id"]])
    return db.get(row["snapshot_id"])


def delete_record_exists(row: dict) -> bool:
    """Whether the delete record of ``row`` (written before a published folder is removed) is still there."""
    from flowgate.infra.storage import filesystem

    return filesystem.journal_exists("snapshot", row["project_id"], row["snapshot_id"])


def events(project_id: str, event_type: str) -> list[dict]:
    """The ``event_type`` workflow events of the project, oldest first, ``metadata`` decoded."""
    from flowgate.flow.workflow.repository import workflow_events

    rows = [row for row in workflow_events.list_by_project(project_id, limit=500) if row["event_type"] == event_type]
    for row in rows:
        row["metadata"] = json.loads(row["metadata"]) if isinstance(row.get("metadata"), str) else row.get("metadata")
    return sorted(rows, key=lambda row: row.get("event_id") or row.get("id") or 0)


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


# ── Snapshot delete records: a delete that stopped half way and the evidence it left ────────────

JOURNAL_FILES = {"a.txt": b"a\n", "dir/b.txt": b"b\n"}


def cleanup_snapshot(client, row: dict):
    """``POST /snapshots/{id}/cleanup`` for ``row``."""
    return client.post(f"/api/v1/snapshots/{row['snapshot_id']}/cleanup")


def held_snapshot(client, run: dict, tree_removal, *, partly: bool = False, status: str = "created"):
    """A Snapshot whose delete stopped (the record stays); returns the row and the cleanup response.

    ``status="failed"`` is a terminal request that left its folder behind; the stand-in works again afterwards.
    """
    from flowgate.ai.source.repository import snapshot_requests as snapshots

    if status == "created":
        row = publish_snapshot(run, JOURNAL_FILES)
    else:
        row = create_snapshot(run, status=status)
        place_files(snapshots.get(row["snapshot_id"]), JOURNAL_FILES)
    tree_removal.fails(partly=partly)
    response = cleanup_snapshot(client, row)
    tree_removal.works()
    assert delete_record_exists(row)
    return row, response


def edit_delete_record(row: dict, edit) -> None:
    """Rewrite the stored delete record of ``row`` with ``edit(record_dict)`` (to lose or corrupt its evidence)."""
    from flowgate.infra.storage import filesystem

    path = filesystem.journal_path("snapshot", row["project_id"], row["snapshot_id"])
    data = json.loads(path.read_text(encoding="utf-8"))
    edit(data)
    path.write_text(json.dumps(data), encoding="utf-8")


def lose_basis(record: dict) -> None:
    record["eligibility"] = {}


def unknown_basis(record: dict) -> None:
    record["eligibility"]["basis"] = "unknown_basis"


def holding_records(row: dict) -> list:
    """Ids of the delete records that keep the token row of ``row`` from being purged."""
    from flowgate.infra.storage import filesystem

    entries = filesystem.pending_journals_for_parent("snapshot", row["project_id"], "token", row["token_id"])
    return [entry.record_id for entry in entries]


def past_iso() -> str:
    """One minute ago, as a retry time that has come."""
    return (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()


def deleted_events(project: dict) -> list[dict]:
    """The ``snapshot_deleted`` events of the project."""
    return events(project["project_id"], "snapshot_deleted")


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
