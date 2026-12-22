"""Git merge sessions (``git_merge_session`` + its files) and the held conflict resolution checkpoints.

Split out of ``git_integration.py``, which imports every name here back, so
``flowgate.delivery.gate.repository.git_integration`` still exports them. ``git_integration`` is on an import-time
cycle, and so is the ``flowgate.infra.db`` package: this module must not import either at module level, so the
store and the clock are looked up when they are called.
"""
from __future__ import annotations

import json
from typing import Optional


def get_store():
    """``flowgate.infra.db.connection.get_store``, looked up at call time (see the module docstring)."""
    from flowgate.infra.db.connection import get_store as connection_store
    return connection_store()


def now_iso() -> str:
    """``flowgate.infra.db.connection.now_iso``, looked up at call time (see the module docstring)."""
    from flowgate.infra.db.connection import now_iso as connection_now_iso
    return connection_now_iso()


ACTION_VALUES = ("merge", "merge_only", "push", "wait")


# git_merge_session.kind (088). 'merge' is the finalize merge — the only kind that existed
# before the earlier change — and the two tr_* kinds are a rewind's cancel and a forward
# restore's reapply hitting a conflict. A NULL column reads as 'merge': rows written before
# 088 landed are all finalize merges, and nothing should have to backfill to be correct.
SESSION_KIND_MERGE = "merge"
SESSION_KIND_TR_REVERT = "tr_revert"
SESSION_KIND_TR_REAPPLY = "tr_reapply"
SESSION_KIND_GROUP_UPDATE = "group_update"
# an ordinary Branch Manager merge (local source → local target)
# that stopped on a conflict. Unlike every kind above it has no group: it is owned by the
# project (owner_type='branch_merge', migration 123). It walks the same resolver and the same
# merge review as a finalize `merge` — never the commit-on-resolve path of `group_update`.
SESSION_KIND_BRANCH_MERGE = "branch_merge"
# an approved Graph attempt's result merged into its group's worktree stopped on a conflict.
# It lives in the group worktree like a TR revert / reapply and walks the same screen, resolver, review and
# commit / abort presses (a TR kind); its context names the attempt, and its commit is the merge commit.
SESSION_KIND_GRAPH_ATTEMPT_MERGE = "graph_attempt_merge"
SESSION_KINDS = (
    SESSION_KIND_MERGE, SESSION_KIND_TR_REVERT, SESSION_KIND_TR_REAPPLY,
    SESSION_KIND_GROUP_UPDATE, SESSION_KIND_BRANCH_MERGE, SESSION_KIND_GRAPH_ATTEMPT_MERGE,
)
TR_SESSION_KINDS = (SESSION_KIND_TR_REVERT, SESSION_KIND_TR_REAPPLY, SESSION_KIND_GRAPH_ATTEMPT_MERGE)
WORKTREE_SESSION_KINDS = (*TR_SESSION_KINDS, SESSION_KIND_GROUP_UPDATE)
# Kinds that carry a pinned merge target and end in the human merge review gate.
MERGE_REVIEW_SESSION_KINDS = (SESSION_KIND_MERGE, SESSION_KIND_BRANCH_MERGE)

# git_merge_session.owner_type (123). NULL reads as 'group': every row written before 123
# was a group's session.
OWNER_GROUP = "group"
OWNER_BRANCH_MERGE = "branch_merge"


def session_kind(session: Optional[dict]) -> str:
    """The session's kind, with the pre-088 NULL read as 'merge'."""
    return str((session or {}).get("kind") or SESSION_KIND_MERGE)


def session_owner_type(session: Optional[dict]) -> str:
    """The session's owner, with the pre-123 NULL read as 'group'."""
    owner = (session or {}).get("owner_type")
    if owner:
        return str(owner)
    if session_kind(session) == SESSION_KIND_BRANCH_MERGE:
        return OWNER_BRANCH_MERGE
    return OWNER_GROUP


def is_branch_merge_session(session: Optional[dict]) -> bool:
    return bool(session) and session_owner_type(session) == OWNER_BRANCH_MERGE


def session_project_id(session: Optional[dict]) -> Optional[str]:
    """The owning project: the stored column for a branch merge, the group prefix otherwise
    (the same derivation git_service._project_of_group has always used for group rows)."""
    if not session:
        return None
    if session.get("project_id"):
        return str(session["project_id"])
    group_id = session.get("group_id")
    if group_id:
        return str(group_id).split(".", 1)[0]
    return None


def session_context(session: Optional[dict]) -> dict:
    """The session's `context` JSON as a dict; {} for a merge session or unreadable text."""
    raw = (session or {}).get("context")
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
    except Exception:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def create_session(
    group_id: str,
    files: list[str],
    finalize_action: str | None = None,
    *,
    kind: str = SESSION_KIND_MERGE,
    context: Optional[dict] = None,
) -> int:
    """Create an open conflict session with its conflict file set (one transaction).

    `kind`/`context` (088) are what let a TR revert conflict live in this table beside the
    finalize merge it has nothing else in common with: same row shape, same file list, same
    merge_id the panel and the AI conflict token are already keyed on — and everything that
    genuinely differs (which worktree, which ledger row, what commit ends it) inside `context`.
    """
    if finalize_action is not None and finalize_action not in ACTION_VALUES:
        raise ValueError(f"invalid finalize action: {finalize_action!r}")
    if kind not in SESSION_KINDS:
        raise ValueError(f"invalid session kind: {kind!r}")
    now = now_iso()
    store = get_store()
    context_json = json.dumps(context or {}, ensure_ascii=False)
    with store.transaction():
        ledger = store._fetch_one(
            "SELECT project_id FROM group_git_state WHERE group_id = ?", [group_id]
        )
        store._execute(
            "INSERT INTO git_merge_session "
            "(group_id, status, finalize_action, kind, context, created_at, touched_at, "
            "owner_type, project_id) "
            "VALUES (?, 'open', ?, ?, ?, ?, ?, ?, ?)",
            [group_id, finalize_action, kind, context_json, now, now,
             OWNER_GROUP, (ledger or {}).get("project_id")],
        )
        row = store._fetch_one(
            "SELECT merge_id FROM git_merge_session "
            "WHERE group_id = ? AND status = 'open' ORDER BY merge_id DESC",
            [group_id],
        )
        merge_id = int(row["merge_id"])
        for path in files:
            store._execute(
                "INSERT INTO git_merge_session_file (merge_id, path, resolved) "
                "VALUES (?, ?, 0)",
                [merge_id, path],
            )
    return merge_id


def create_branch_merge_session(
    project_id: str,
    *,
    finalize_action: str | None = None,
    context: Optional[dict] = None,
) -> int:
    """Open a group-less ``branch_merge`` session owned by ``project_id``.

    Written BEFORE ``git merge`` runs (the attempt record), with no conflict files yet —
    ``add_session_files`` attaches them if the merge stops. ``group_id`` stays NULL: there is
    no group, and inventing one is exactly what the design forbids. Callers hold the project
    Git lock, so the newest open branch_merge row of this project is the one just inserted.
    """
    if finalize_action is not None and finalize_action not in ACTION_VALUES:
        raise ValueError(f"invalid finalize action: {finalize_action!r}")
    now = now_iso()
    store = get_store()
    context_json = json.dumps(context or {}, ensure_ascii=False)
    with store.transaction():
        store._execute(
            "INSERT INTO git_merge_session "
            "(group_id, status, finalize_action, kind, context, created_at, touched_at, "
            "owner_type, project_id) "
            "VALUES (NULL, 'open', ?, ?, ?, ?, ?, ?, ?)",
            [finalize_action, SESSION_KIND_BRANCH_MERGE, context_json, now, now,
             OWNER_BRANCH_MERGE, project_id],
        )
        row = store._fetch_one(
            "SELECT merge_id FROM git_merge_session "
            "WHERE project_id = ? AND owner_type = ? AND status = 'open' "
            "ORDER BY merge_id DESC",
            [project_id, OWNER_BRANCH_MERGE],
        )
    return int(row["merge_id"])


def list_branch_merge_sessions(project_id: str, *, open_only: bool = True) -> list[dict]:
    """A project's branch_merge sessions, newest first."""
    sql = (
        "SELECT * FROM git_merge_session WHERE project_id = ? AND owner_type = ?"
        + (" AND status = 'open'" if open_only else "")
        + " ORDER BY merge_id DESC"
    )
    return get_store()._fetch_all(sql, [project_id, OWNER_BRANCH_MERGE])


def add_session_files(merge_id: int, files: list[str]) -> None:
    """Attach conflict files to an already-open session.

    A finalize attempt record is now written BEFORE the merge runs, so its conflict
    file set is only known afterwards. Same rows ``create_session`` writes."""
    store = get_store()
    with store.transaction():
        for path in files:
            store._execute(
                "INSERT INTO git_merge_session_file (merge_id, path, resolved) "
                "VALUES (?, ?, 0)",
                [merge_id, path],
            )


def replace_session_files(merge_id: int, files: list[str], *, resolved: bool = False) -> None:
    """Replace a session's whole conflict file set in one transaction (the earlier change
    ): a reconcile handing a merge back to the resolver with NEW conflicts
    against the advanced remote (unresolved rows), or back to review with a clean
    candidate (``resolved=True``: nothing is unmerged). Same rows ``create_session``
    writes; no schema change."""
    store = get_store()
    resolved_at = now_iso() if resolved else None
    with store.transaction():
        store._execute("DELETE FROM git_merge_session_file WHERE merge_id = ?", [merge_id])
        for path in sorted(set(files)):
            store._execute(
                "INSERT INTO git_merge_session_file (merge_id, path, resolved, resolved_at) "
                "VALUES (?, ?, ?, ?)",
                [merge_id, path, 1 if resolved else 0, resolved_at],
            )


def get_session(merge_id: int) -> Optional[dict]:
    return get_store()._fetch_one(
        "SELECT * FROM git_merge_session WHERE merge_id = ?", [merge_id]
    )


def get_open_session_by_group(group_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        "SELECT * FROM git_merge_session WHERE group_id = ? AND status = 'open'",
        [group_id],
    )


def session_files(merge_id: int) -> list[dict]:
    return get_store()._fetch_all(
        "SELECT * FROM git_merge_session_file WHERE merge_id = ? ORDER BY path",
        [merge_id],
    )


def mark_file_resolved(merge_id: int, path: str) -> None:
    get_store()._execute(
        "UPDATE git_merge_session_file SET resolved = 1, resolved_at = ? "
        "WHERE merge_id = ? AND path = ?",
        [now_iso(), merge_id, path],
    )


CHECKPOINT_STATES = ("active", "consumed", "invalidated")


def create_resolution_checkpoint(data: dict) -> dict:
    """Persist one held finalize resolution independently of its merge session."""
    import uuid

    checkpoint_id = str(uuid.uuid4())
    now = now_iso()
    store = get_store()
    with store.transaction():
        store._execute(
            "UPDATE git_resolution_checkpoint SET state = 'invalidated', updated_at = ? "
            "WHERE project_id = ? AND group_id = ? AND state = 'active'",
            [now, data["project_id"], data["group_id"]],
        )
        store._execute(
            "INSERT INTO git_resolution_checkpoint "
            "(checkpoint_id, project_id, group_id, source_merge_id, target_branch, "
            "source_branch, base_head, merge_head, expected_remote_head, resolved_paths, "
            "conflict_origins, provenance, state, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            [checkpoint_id, data["project_id"], data["group_id"], data["source_merge_id"],
             data["target_branch"], data["source_branch"], data["base_head"],
             data["merge_head"], data.get("expected_remote_head"),
             json.dumps(data["resolved_paths"], ensure_ascii=False),
             json.dumps(data.get("conflict_origins") or [], ensure_ascii=False),
             json.dumps(data["provenance"], ensure_ascii=False), now, now],
        )
    return get_resolution_checkpoint(checkpoint_id)


def rollback_resolution_checkpoint(checkpoint_id: str, previous_id: str | None) -> None:
    """Undo the committed hold ledger transition when merge --abort failed."""
    store = get_store()
    with store.transaction():
        store._execute(
            "UPDATE git_resolution_checkpoint SET state = 'invalidated', updated_at = ? "
            "WHERE checkpoint_id = ? AND state = 'active'",
            [now_iso(), checkpoint_id],
        )
        if previous_id:
            store._execute(
                "UPDATE git_resolution_checkpoint SET state = 'active', updated_at = ? "
                "WHERE checkpoint_id = ? AND state = 'invalidated'",
                [now_iso(), previous_id],
            )


def get_resolution_checkpoint(checkpoint_id: str) -> Optional[dict]:
    row = get_store()._fetch_one(
        "SELECT * FROM git_resolution_checkpoint WHERE checkpoint_id = ?", [checkpoint_id]
    )
    return _decode_resolution_checkpoint(row)


def _decode_resolution_checkpoint(row: Optional[dict]) -> Optional[dict]:
    if row is None:
        return None
    result = dict(row)
    for key in ("resolved_paths", "conflict_origins", "provenance", "replay_result"):
        try:
            result[key] = json.loads(result[key]) if result.get(key) else ([] if key != "provenance" else {})
        except (TypeError, ValueError):
            result[key] = [] if key != "provenance" else {}
    return result


def active_resolution_checkpoint(project_id: str, group_id: str) -> Optional[dict]:
    row = get_store()._fetch_one(
        "SELECT * FROM git_resolution_checkpoint WHERE project_id = ? AND group_id = ? "
        "AND state = 'active' ORDER BY created_at DESC LIMIT 1",
        [project_id, group_id],
    )
    return _decode_resolution_checkpoint(row)


def set_resolution_checkpoint_replay(checkpoint_id: str, merge_id: int, result: dict) -> None:
    get_store()._execute(
        "UPDATE git_resolution_checkpoint SET replay_merge_id = ?, replay_result = ?, "
        "updated_at = ? WHERE checkpoint_id = ? AND state = 'active'",
        [merge_id, json.dumps(result, ensure_ascii=False), now_iso(), checkpoint_id],
    )


def invalidate_resolution_checkpoint(checkpoint_id: str) -> None:
    get_store()._execute(
        "UPDATE git_resolution_checkpoint SET state = 'invalidated', updated_at = ? "
        "WHERE checkpoint_id = ? AND state = 'active'",
        [now_iso(), checkpoint_id],
    )


def invalidate_resolution_checkpoint_for_merge(merge_id: int) -> None:
    """Discard any hold or replayed checkpoint abandoned by explicit [abort]."""
    get_store()._execute(
        "UPDATE git_resolution_checkpoint SET state = 'invalidated', updated_at = ? "
        "WHERE state = 'active' AND (source_merge_id = ? OR replay_merge_id = ?)",
        [now_iso(), merge_id, merge_id],
    )


def consume_resolution_checkpoint(merge_id: int) -> None:
    get_store()._execute(
        "UPDATE git_resolution_checkpoint SET state = 'consumed', updated_at = ? "
        "WHERE replay_merge_id = ? AND state = 'active'",
        [now_iso(), merge_id],
    )


def consume_active_resolution_checkpoint(project_id: str, group_id: str) -> None:
    """Finish a held checkpoint when retry merges cleanly without a conflict session."""
    get_store()._execute(
        "UPDATE git_resolution_checkpoint SET state = 'consumed', updated_at = ? "
        "WHERE project_id = ? AND group_id = ? AND state = 'active'",
        [now_iso(), project_id, group_id],
    )


def remaining_conflicts(merge_id: int) -> list[str]:
    rows = get_store()._fetch_all(
        "SELECT path FROM git_merge_session_file "
        "WHERE merge_id = ? AND resolved = 0 ORDER BY path",
        [merge_id],
    )
    return [r["path"] for r in rows]
