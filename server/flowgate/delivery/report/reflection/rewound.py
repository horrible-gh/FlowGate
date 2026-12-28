"""What a rewind changes in the stored reflections. A reflection itself is never rewritten: a commit taken out of the
source keeps its row with the operation that took it, and a commit laid on a moved branch again gets a row of its own.

    contents = rewound.replayed_contents(group_id, {old: new}, root)      # before the transaction: Git and file contents
    with store.transaction():
        rewound.record_replayed(contents, operation_id)
        rewound.mark_removed(group_id, dropped, operation_id)

Both writes join the caller's transaction and raise when they fail, so that it rolls back as a whole.
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable, Mapping, Optional

from flowgate.delivery.report.reflection import record, store
from flowgate.infra.db.connection import get_store, now_iso

_MERGES = ("merge", "conflict_resolution")
_KEPT = ("project_id", "group_id", "node_key", "commit_kind", "doc_id", "attempt_id", "line_no", "source_node_key",
         "created_at", "removed_operation_id", "removed_at")


def mark_removed(group_id: str, commit_shas: Iterable[str], operation_id: str, removed_at: Optional[str] = None) -> dict:
    """The commits are no longer in the source, by ``operation_id``. A merge takes the work of its attempt with it, so
    naming the merge is enough. The cards of a line a join merged are not marked with the join's merge: the commit that
    undoes it tells theirs (``history.standing``), and a rewind that leaves no such commit names their commits too. A mark
    already there stays. Returns ``{"marked": [commit], "unknown": [commit]}``; ``unknown`` have no row (a commit whose
    reflection was only journaled)."""
    wanted = set(commit_shas)
    rows = [row for row in store.group_rows(group_id) if not row["replaced_by_sha"]]
    named = [row for row in rows if row["commit_sha"] in wanted]
    attempts = {(row["node_key"], row["attempt_id"]) for row in named if row["commit_kind"] in _MERGES and row["attempt_id"]}
    taken = [row for row in rows if not row["removed_at"] and (
        row["commit_sha"] in wanted
        or row["commit_kind"] != "revert" and (row["node_key"], row["attempt_id"]) in attempts)]
    at = removed_at or now_iso()
    with get_store().transaction():
        for row in taken:
            store.mark_removed(row["id"], operation_id, at)
    return {"marked": sorted({row["commit_sha"] for row in taken}),
            "unknown": sorted(wanted - {row["commit_sha"] for row in named})}


def replayed_contents(group_id: str, renamed: Mapping[str, str], root: Path) -> list[dict]:
    """The rows of the commits laid on a moved branch again (``renamed``: old -> new), as their new commits make them:
    the files are read from Git again, for what a commit changed is no longer the same. Writes file contents only, no
    row. A commit that cannot be read is told as ``unrecorded`` with its ``error_code``: the caller may still stop."""
    found = []
    for row in reversed(store.group_rows(group_id)):              # oldest first, the order they are inserted in
        new = renamed.get(row["commit_sha"])
        if not new or new == row["commit_sha"] or row["replaced_by_sha"]:
            continue
        parent, files, subject, error = record.snapshot(row["project_id"], root, new)
        found.append({"replaces": row["id"],
                      "row": {**{key: row[key] for key in _KEPT}, "commit_sha": new, "parent_sha": parent, "files": files,
                              "subject": subject or row["subject"], "error_code": error,
                              "status": "unrecorded" if error else "recorded"}})
    return found


def record_replayed(contents: list[dict], operation_id: str) -> int:
    """Store ``replayed_contents`` and point each old row to its new commit. A new row keeps the card, the kind, the time
    and a mark of having been removed. Storing the same contents again changes nothing. Returns the number of rows."""
    with get_store().transaction():
        for item in contents:
            store.insert(**item["row"])
            store.mark_replaced(item["replaces"], item["row"]["commit_sha"], operation_id)
    return len(contents)
