"""Listing a session's conflicts and applying a submitted resolution: validation, the
supersede checks, writing or deleting each file, and committing a finished update.

Split out of ``conflict.py``. This module imports ``conflict``; ``conflict`` re-exports
these names lazily (module ``__getattr__``), so importing them from
``flowgate.delivery.gate.merge.conflict`` keeps working without an import cycle.
"""
from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Optional

from flowgate.infra.git.credentials import GitServiceError
from flowgate.shared import locale as request_locale
from flowgate.shared import stored_messages
from flowgate.delivery.gate.merge import conflict_companions
# Names from modules on the import cycle (``finalize.target``, ``git_integration``), the
# delivery -> flow port and the process-starting helpers come through ``conflict``: the
# import cycle list and the delivery -> flow import count stay as they were, and processes
# still start only in ``conflict.py``.
from flowgate.delivery.gate.merge.conflict import (
    _MERGE_REVIEW_KINDS,
    _conflict_text,
    _git_bytes,
    _is_branch_merge_session,
    _session_owner_type,
    _session_project_id,
    _write_resolved_file,
    document_write_ports,
    merge_target,
)
from flowgate.delivery.gate.merge.conflict_chunks import (
    _SUPERSEDE_HINT,
    _SUPERSEDE_SIDES,
    _classify_conflict_chunks,
    _conflict_side_violations,
    _content_from_chunk_resolutions,
    _split_content_segments,
)
from flowgate.delivery.gate.merge.conflict_files import (
    CONFLICT_KINDS_KEY,
    DELETE_RESOLVABLE_KINDS,
    DELETED_PATHS_KEY,
    _git_text,
    _real_path,
    session_conflict_kind,
)
from flowgate.delivery.gate.merge.conflict_state import (
    TR_CONFLICT_REVIEW_OPEN,
    TR_CONFLICT_REVIEW_RESOLVED,
    _MERGE_HEAD_SESSION_KINDS,
    _freeze_tr_candidate,
    _group_update_refs,
    _raise_if_merge_gone,
    _resolver_run_provider,
)
from flowgate.delivery.gate.merge.conflict_record import (
    RESOLVER_ATTEMPT_KEY,
    _clear_resolver_attempt,
    commit_group_update,
    note_resolver_rejection,
    resolver_attempt,
)
from flowgate.delivery.gate.merge.conflict_supersede import _supersede_findings
from flowgate.shared import ai_run_ports

# The logger of ``conflict.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.conflict")


def _auto_merged_lines_lost(root: Path, path: str, original: str, submitted: str, side: str) -> list[str]:
    """Lines of the DROPPED side that git merged cleanly outside the
    conflict chunks and that the submitted file no longer has.

    A ``supersede`` declaration is checked chunk by chunk, so a submission that is simply the
    kept side's whole pre-merge file passed it while silently undoing every change of the
    other side that had merged without a conflict. A line of the conflicted file's common text
    that exists in the dropped side's version of the file but not in the kept side's came from
    the dropped side; it must still be in the submission as an exact copy (trimmed). No
    "similar line" counts here, unlike inside a chunk: git put these lines in place itself, so
    nothing needs rewording, and on F80's real conflict the base's two log lines were 0.7-similar
    to the Flow's own log line and would have been waved through. Returns the lines that are
    missing, in file order; empty when either version cannot be read (nothing to compare against).
    """
    kept_ref, dropped_ref = ("HEAD", "MERGE_HEAD") if side == "ours" else ("MERGE_HEAD", "HEAD")
    kept_raw = _git_bytes(["show", f"{kept_ref}:{path}"], root)
    dropped_raw = _git_bytes(["show", f"{dropped_ref}:{path}"], root)
    if kept_raw is None or dropped_raw is None:
        return []
    segments = _split_content_segments(original)
    if segments is None:
        return []
    kept_set = {line.strip() for line in kept_raw.decode("utf-8", errors="replace").splitlines()}
    dropped_set = {line.strip() for line in dropped_raw.decode("utf-8", errors="replace").splitlines()}
    incoming: list[str] = []
    for segment in segments:
        if segment["type"] != "common":
            continue
        for line in segment["lines"]:
            text = line.strip()
            if text and text in dropped_set and text not in kept_set:
                incoming.append(line)
    submitted_set = {line.strip() for line in (submitted or "").splitlines()}
    return [line for line in incoming if line.strip() not in submitted_set]


def list_conflicts(group_id: Optional[str], merge_id: int, *, project_id: Optional[str] = None) -> dict:
    from flowgate.delivery.gate.merge import review as _gs
    session, cfg, _project_id, root = _gs._session_context(group_id, merge_id, **({"project_id": project_id} if project_id else {}))
    # reading the list is NOT activity. Only a real operation
    # (a resolution submission, an abort) bumps the sweep TTL; opening the screen used to
    # restart the 24 h clock every time, so a stuck session could never age out.
    state = (_gs.db_git.get_state(group_id) if group_id else None) or {}
    context = _gs.db_git.session_context(session)
    kinds = context.get(CONFLICT_KINDS_KEY) or {}
    files = []
    for row in _gs.db_git.session_files(merge_id):
        path = row["path"]
        content = _conflict_text(root, path, session)
        files.append({
            "path": path,
            "content": content,
            "conflict_count": sum(
                1 for l in content.splitlines() if _gs._CONFLICT_OPEN_RE.match(l)
            ),
            # both | deleted_ours | deleted_theirs; None for a session opened before.
            "kind": kinds.get(path),
        })
    kind = _gs.db_git.session_kind(session)
    baseline = context.get("resolver_baseline") or {}
    target_branch = (
        merge_target.resolve_session_target(session).target_branch
        if kind in _MERGE_REVIEW_KINDS else None
    )
    branch_merge_info = context.get("branch_merge") or {}
    return {
        "ok": True,
        "merge_id": merge_id,
        # for an ordinary branch merge "the incoming branch" is its source.
        "branch": state.get("branch") or branch_merge_info.get("source_branch"),
        "owner_type": _session_owner_type(session),
        "project_id": _session_project_id(session),
        "source_branch": branch_merge_info.get("source_branch"),
        "base_branch": (cfg.get("base_branch") or "main"),
        # (additive): the branch this merge lands on ("ours").
        "target_branch": target_branch,
        "files": files,
        "resolved_paths": [row["path"] for row in _gs.db_git.session_files(merge_id) if row["resolved"]],
        "companion_candidates": conflict_companions.candidates(root, {f["path"] for f in files}),
        "companion_files": context.get("conflict_companions") or [],
        "checkpoint_recovery": context.get("checkpoint_recovery"),
        # session files that differed only in line endings and were already
        # merged on normalised text (apply_eol_separation) — nothing to resolve there.
        "eol_only_paths": list(context.get("eol_only_paths") or []),
        # session files resolved by deleting them.
        "deleted_paths": list(context.get(DELETED_PATHS_KEY) or []),
        # (additive): the last failed abort/cleanup of this
        # session — {trigger, reason (git's last stderr line), returncode, at} — or None.
        "abort_failure": context.get("abort_failure"),
        # The last AI resolver attempt that was refused or
        # ended with conflicts left - {run_id, state, code, path, lines, provider, at} - or None.
        "resolver_attempt": stored_messages.resolver_attempt(
            context.get(RESOLVER_ATTEMPT_KEY), request_locale.current_locale()),
        # The two commits a finalize merge joined, for reading either side's whole file
        # (`/remote/read` with `ref`). None for a TR session, which has no MERGE_HEAD.
        # An update conflict (base merged INTO the group worktree) has
        # them too - ours is the group's HEAD, theirs the pinned base commit.
        "refs": (
            {"ours": baseline.get("base_head"), "theirs": baseline.get("merge_head")}
            if baseline.get("base_head") and baseline.get("merge_head")
            else _group_update_refs(kind, context, root)
        ),
        # 088 — the same payload for both kinds, plus what a reader needs to know WHICH
        # question is being asked. "Combine two branches" and "undo this TR's commit" want
        # very different resolutions out of the same conflict markers, and the editor, the
        # toast and the AI mention all read this to say so.
        "kind": kind,
        "tr_conflict": (
            None if kind not in _gs.db_git.TR_SESSION_KINDS else {
                "doc_id": context.get("doc_id"),
                "doc_code": context.get("doc_code"),
                "target_sha": (context.get("target_sha") or "")[:7] or None,
                "subject": context.get("subject"),
                "review_state": context.get("review_state") or TR_CONFLICT_REVIEW_OPEN,
            }
        ),
    }


def _delete_session_file(root: Path, path: str, target: Optional[Path]) -> None:
    """``git rm`` exactly one session file (resolve by deleting it).

    The session row is turned into the real Git path and handed to Git as a LITERAL
    pathspec (``--literal-pathspecs``, no ``-r``), so ``*``, ``?``, ``[`` or ``:(...)`` in a
    file name can never select another file. The index must hold that one path before
    the removal, and ``git rm`` must report exactly that one path after it."""
    from flowgate.delivery.gate.merge import review as _gs
    real = _real_path(path)
    if target is None:
        raise GitServiceError(422, "invalid_request", f"unsafe path: '{path}'")
    listed = _gs._run_git(["--literal-pathspecs", "ls-files", "-z", "--stage", "--", real],
                          cwd=root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
    if listed.returncode != 0:
        raise GitServiceError(500, "git_error", "Git command failed",
                              diagnostic=_gs._last_line(listed.stderr))
    indexed = {entry.split("\t", 1)[1] for entry in _git_text(listed.stdout).split("\0") if "\t" in entry}
    if indexed != {real}:
        raise GitServiceError(
            409, "conflict_session_changed",
            f"'{path}' is not the one indexed file to delete; reload the session",
            {"files": [{"path": path, "matched": len(indexed)}]},
        )
    proc = document_write_ports.write_gate("paths", [target], lambda: _gs._run_git(
        ["--literal-pathspecs", "rm", "-f", "--", real], cwd=root,
    ))
    if proc.returncode != 0:
        raise GitServiceError(500, "git_error", "Git command failed",
                              diagnostic=_gs._last_line(proc.stderr))
    removed = [line for line in _git_text(proc.stdout).splitlines() if line.startswith("rm '")]
    if removed != [f"rm '{real}'"]:
        _log.warning("git rm removed an unexpected set: path=%r removed=%d", path, len(removed))
        raise GitServiceError(500, "git_error", "git rm did not remove exactly the one session file",
                              diagnostic=f"removed {len(removed)} paths")


def _apply_conflict_resolution_locked(
    group_id: Optional[str],
    merge_id: int,
    staged: list[tuple[str, Path, str, str]],
    complete: bool,
    supersedes: list[dict],
    evaluated_paths: set[str],
    resolver_run_id: Optional[str],
    *,
    expected_project_id: str,
    companion_sources: Optional[dict[str, str]] = None,
    deletions: Optional[list[str]] = None,
) -> dict:
    """Apply a validated conflict submission inside the session's workspace lock.

    The pre-lock pass in resolve_conflicts performs expensive semantic validation.
    This boundary then re-reads the authoritative session/root and verifies both the
    registered path set and the exact pre-write file content before the first write.
    Thus no Git mutation of the same workspace (TR2 approval, review action, merge)
    can interleave between the final ownership check and write/git-add/session update.
    unit 8b: that lock is the session's G / W / B, no longer the project mutex.
    """
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.storage.safe_path import resolve_in_root

    # unit 8b: the session's workspace domain (TR / group update: the Group's G;
    # finalize / branch merge: the target's G / W / B) instead of the project mutex. The
    # domain comes from a pre-lock read; everything below re-reads under it as before.
    from flowgate.delivery.gate.publish import branch_merge as _bmp
    session_kwargs = (
        {"project_id": expected_project_id} if group_id is None else {}
    )
    prelock_session = _gs._session_context(group_id, merge_id, **session_kwargs)[0]
    lock_ctx, held = _bmp.session_lock(
        prelock_session, expected_project_id,
        holder_kind=(
            "tr_conflict"
            if _gs.db_git.session_kind(prelock_session) in _gs.db_git.TR_SESSION_KINDS
            else "merge_resolve"
        ),
    )

    automatic = False
    pulled_head: Optional[str] = None
    snapshot: Optional[dict] = None
    result: Optional[dict] = None
    try:
        # Owner identity and source root are authoritative only after the session's
        # domain is ours. Branch-merge sessions are project-addressed; all other sessions
        # stay group-addressed exactly as before.
        session, cfg, project_id, root = _gs._session_context(
            group_id, merge_id, **session_kwargs
        )
        if project_id != expected_project_id:
            raise GitServiceError(
                409, "invalid_state", "conflict session project changed"
            )
        is_branch_merge = _is_branch_merge_session(session)
        if _gs.db_git.session_kind(session) == _gs.db_git.SESSION_KIND_GRAPH_ATTEMPT_MERGE:
            from flowgate.flow.card.merge import auto_resolve
            auto_resolve.before_resolve(merge_id, resolver_run_id)
        _gs.db_git.touch_session(merge_id)

        # Re-check the review-conversation exclusion under the same mutex that guards
        # the following source write.
        if resolver_run_id and (
            _gs.db_git.session_context(session).get("pending_conversation_run_id")
            == resolver_run_id
        ):
            raise GitServiceError(
                409, "review_conversation_cannot_resolve",
                "this run is a review conversation turn: answer in your final message, "
                "do not submit a resolution",
            )

        # a merge session whose workspace is no
        # longer merging (MERGE_HEAD gone) is refused BEFORE any file is written. It used
        # to write + `git add` + mark "resolved" and only then fail at the freeze, so every
        # retry just grew the "resolved" count while the session stayed stuck.
        _raise_if_merge_gone(session, root, merge_id)

        session_paths = {row["path"] for row in _gs.db_git.session_files(merge_id)}
        companion_sources = companion_sources or {}
        allowed = conflict_companions.candidates(root, session_paths) if companion_sources else {}
        locked_staged: list[tuple[str, Path, str, str]] = []
        for path, _prelock_target, content, original in staged:
            if path not in session_paths and path not in allowed.get(companion_sources.get(path), []):
                raise GitServiceError(
                    409, "conflict_session_changed",
                    f"'{path}' is no longer registered in merge session {merge_id}",
                )
            target = resolve_in_root(root, path)
            if target is None:
                raise GitServiceError(422, "invalid_request", f"unsafe path: '{path}'")
            current = _conflict_text(root, path, session)
            if current != original:
                raise GitServiceError(
                    409, "conflict_source_changed",
                    f"'{path}' changed after conflict validation; reload the session",
                )
            locked_staged.append((path, target, content, original))
        deletions = list(deletions or [])
        for path in deletions:
            if path not in session_paths or session_conflict_kind(session, root, path) not in DELETE_RESOLVABLE_KINDS:
                raise GitServiceError(
                    409, "conflict_session_changed",
                    f"'{path}' can no longer be resolved by deleting it; reload the session",
                )
            if resolve_in_root(root, _real_path(path)) is None:
                raise GitServiceError(422, "invalid_request", f"unsafe path: '{path}'")

        for path, target, content, _original in locked_staged:
            _write_resolved_file(root, path, target, content)
            if _gs.db_git.session_kind(session) == _gs.db_git.SESSION_KIND_MERGE:
                from flowgate.infra.git import rerere_checkpoint
                rerere_checkpoint.record_resolution(merge_id, root, path)
            proc = _gs._run_git(["add", "--", path], cwd=root)
            if proc.returncode != 0:
                raise GitServiceError(
                    500, "git_error", "Git command failed",
                    diagnostic=_gs._last_line(proc.stderr),
                )
            if path in session_paths:
                _gs.db_git.mark_file_resolved(merge_id, path)

        for path in deletions:
            _delete_session_file(root, path, resolve_in_root(root, _real_path(path)))
            _gs.db_git.mark_file_resolved(merge_id, path)
        # ``deleted_paths`` follows the files: a file written again is no longer
        # resolved by deleting it (paths are unique per request, so the two never overlap).
        written = {p for p, *_ in locked_staged}
        if deletions or written:
            context = _gs.db_git.session_context(session)
            previous_deleted = list(context.get(DELETED_PATHS_KEY) or [])
            deleted_now = [p for p in previous_deleted if p not in written] + [
                p for p in deletions if p not in previous_deleted
            ]
            if deleted_now != previous_deleted:
                context[DELETED_PATHS_KEY] = deleted_now
                _gs.db_git.set_session_context(merge_id, context)
                session = _gs.db_git.get_session(merge_id)

        if companion_sources:
            context = _gs.db_git.session_context(session)
            previous_companions = context.get("conflict_companions") or []
            context["conflict_companions"] = [r for r in previous_companions if r["path"] not in companion_sources] + [
                {"path": p, "source_path": source} for p, source in companion_sources.items()
            ]
            _gs.db_git.set_session_context(merge_id, context)
            session = _gs.db_git.get_session(merge_id)

        if locked_staged:
            context = _gs.db_git.session_context(session)
            previous = context.get("conflict_supersedes") or []
            if supersedes or any(
                row.get("path") in evaluated_paths for row in previous
            ):
                context["conflict_supersedes"] = [
                    row for row in previous
                    if row.get("path") not in evaluated_paths
                ] + supersedes
                _gs.db_git.set_session_context(merge_id, context)
                session = _gs.db_git.get_session(merge_id)

        if (locked_staged or deletions) and is_branch_merge:
            from flowgate.delivery.gate.merge.branches import merge as _branch_merge
            _branch_merge.note_resolution_submitted(session, resolver_run_id)
            session = _gs.db_git.get_session(merge_id)

        if locked_staged and _gs.db_git.session_kind(session) in _MERGE_REVIEW_KINDS:
            context = _gs.db_git.session_context(session)
            touched = {p for p, *_ in locked_staged}
            origins = [
                o for o in (context.get("conflict_origins") or [])
                if o.get("path") not in touched
            ]
            for path, _target, content, original in locked_staged:
                origins.extend(_classify_conflict_chunks(path, original, content))
            context["conflict_origins"] = origins
            _gs.db_git.set_session_context(merge_id, context)
            session = _gs.db_git.get_session(merge_id)

        remaining = _gs.db_git.remaining_conflicts(merge_id)
        # an update (pull of the base) commits as soon as nothing is left, `complete` or not.
        is_update = _gs.db_git.session_kind(session) == _gs.db_git.SESSION_KIND_GROUP_UPDATE
        if remaining or (not complete and not is_update):
            result = {
                "ok": True,
                "result": {
                    "status": "conflict",
                    "merge_commit": None,
                    "pushed": False,
                    "remaining_conflicts": remaining,
                },
            }
        elif is_update:
            rebuilds = _gs.db_git.session_context(session).get("reconstruct_head")
            committed = commit_group_update(group_id, merge_id, root, cfg)
            pulled_head = None if rebuilds else committed.get("result_head")
            result = {
                "ok": True,
                "result": {
                    "status": "updated",
                    "merge_commit": committed["merge_commit"],
                    "pushed": False,
                    "remaining_conflicts": [],
                    "source_ref": committed.get("source_ref"),
                    "source_sha": committed.get("source_sha"),
                },
            }
        elif _gs.db_git.session_kind(session) in _gs.db_git.TR_SESSION_KINDS:
            # freeze the candidate under the same mutex as the writes, so the
            # common review screen shows exactly what the commit press will record.
            context = _gs.db_git.session_context(session)
            context.update(_freeze_tr_candidate(root, context))
            context["review_state"] = TR_CONFLICT_REVIEW_RESOLVED
            provider_id, provider_name = _resolver_run_provider(resolver_run_id)
            context["resolver_provider"] = provider_name or provider_id
            context["last_error"] = None
            _gs.db_git.set_session_context(merge_id, context)
            result = {
                "ok": True,
                "result": {
                    "status": "resolved_pending_review",
                    "merge_commit": None,
                    "pushed": False,
                    "remaining_conflicts": [],
                    "review_fingerprint": context["review_fingerprint"],
                },
            }
        else:
            # Finalize merge and ordinary branch-merge conflicts freeze their complete
            # candidate while the SAME mutex that protected resolution writes is held.
            base_branch = merge_target.resolve_session_target(session).target_branch
            snapshot = _gs._freeze_commit_candidate(root, base_branch)
            context = _gs.db_git.session_context(session)
            context.update(snapshot)
            context["review_state"] = _gs.REVIEW_STATE_PENDING
            context["instruction_generation"] = int(
                context.get("instruction_generation") or 0
            )
            context["resolver_run_id"] = resolver_run_id
            provider_id, provider_name = _resolver_run_provider(resolver_run_id)
            context["resolver_provider"] = provider_name or provider_id
            context.setdefault("conversation", [])
            _gs.db_git.set_session_context(merge_id, context)
            automatic = (
                bool(context.get("auto_authority"))
                and not context.get("conflict_supersedes")
                and not is_branch_merge
            )

            if is_branch_merge:
                from flowgate.delivery.gate.merge.branches import merge as _branch_merge
                _branch_merge.note_review_pending(session)

            result = {
                "ok": True,
                "result": {
                    "status": "resolved_pending_review",
                    "merge_commit": None,
                    "pushed": False,
                    "remaining_conflicts": [],
                    "review_fingerprint": snapshot["review_fingerprint"],
                },
            }
    finally:
        _bmp.session_unlock(lock_ctx, held)

    if pulled_head:
        ai_run_ports.base_pulled(group_id)
    # approve_merge_review takes its own locks (the same target domain plus R). Taking R
    # while this hold is still open would be legal now, but the review keeps its own
    # boundary as before.
    if automatic:
        assert snapshot is not None
        return _gs.approve_merge_review(
            group_id,
            merge_id,
            attempt_id=str(uuid.uuid4()),
            review_fingerprint=snapshot["review_fingerprint"],
            authority="automatic",
        )
    assert result is not None
    return result


def resolve_conflicts(
    group_id: Optional[str], merge_id: int, files: list[dict], complete: bool,
    *, resolver_run_id: Optional[str] = None, project_id: Optional[str] = None,
) -> dict:
    """Validate and apply a conflict resolution. An AI run's refused
    submission is recorded on the session (:func:`note_resolver_rejection`), an accepted one
    removes that record."""
    try:
        result = _resolve_conflicts_checked(
            group_id, merge_id, files, complete,
            resolver_run_id=resolver_run_id, project_id=project_id,
        )
    except GitServiceError as exc:
        if exc.status == 422:
            note_resolver_rejection(merge_id, resolver_run_id, exc.code, getattr(exc, "details", None))
        raise
    _clear_resolver_attempt(merge_id)
    return result


def _resolve_conflicts_checked(
    group_id: Optional[str], merge_id: int, files: list[dict], complete: bool,
    *, resolver_run_id: Optional[str] = None, project_id: Optional[str] = None,
) -> dict:
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.storage.safe_path import resolve_in_root

    session, cfg, project_id, root = _gs._session_context(group_id, merge_id, **({"project_id": project_id} if project_id else {}))
    is_branch_merge = _is_branch_merge_session(session)
    _gs.db_git.touch_session(merge_id)   # activity → resets the sweep TTL (0205 L §1)
    # (rejection 3): a review-conversation turn's run must never submit a
    # resolution. Until rev5 it was launched with the ordinary resolver mention -- resolve
    # every conflict, call the bound endpoint -- so it did, and a submission re-freezes the
    # candidate further down. That new fingerprint then fails
    # `_materialize_pending_conversation_run`'s identity check and the run's OWN answer is
    # discarded as `stale_run`. Both thrown-away answers in the rejected transcript were
    # self-inflicted exactly this way: the human asked a question, the run answered it AND
    # submitted, and its submission deleted the answer. The mention no longer asks for one;
    # this refuses it even if a model tries anyway, and it refuses BEFORE any file is
    # written, so the reviewer's frozen candidate never moves mid-question.
    if resolver_run_id and (
        _gs.db_git.session_context(session).get("pending_conversation_run_id") == resolver_run_id
    ):
        raise GitServiceError(
            409, "review_conversation_cannot_resolve",
            "this run is a review conversation turn: answer in your final message, "
            "do not submit a resolution",
        )
    session_paths = {row["path"] for row in _gs.db_git.session_files(merge_id)}
    merge_head_kind = _gs.db_git.session_kind(session) in _MERGE_HEAD_SESSION_KINDS

    # Validate EVERYTHING before writing anything (E12 — all-or-nothing).
    # side-drop and supersede failures are collected across ALL files and
    # reported in one 422, instead of stopping at the first failing file.
    staged: list[tuple[str, Path, str, str]] = []
    side_dropped: list[dict] = []
    supersede_invalid: list[dict] = []
    supersedes: list[dict] = []
    evaluated_paths: set[str] = set()
    companion_sources: dict[str, str] = {}
    verified_companions: dict[str, list[dict]] = {}
    if any(not isinstance(f, dict) or not isinstance(f.get("path"), str) for f in files or []):
        raise GitServiceError(422, "invalid_request", "each file needs a string path")
    allowed = conflict_companions.candidates(root, session_paths) if any(f.get("companion_files") for f in files or []) else {}
    submitted_paths = [f.get("path") for f in files or []]
    if len(set(submitted_paths)) != len(submitted_paths):
        raise GitServiceError(422, "invalid_request", "duplicate resolution path")
    # "resolve by deleting" - only for a conflict one side deleted, never with content.
    deletions: list[str] = []
    for f in files or []:
        if not f.get("delete"):
            continue
        path = f["path"]
        if any(f.get(key) is not None for key in ("content", "chunks", "supersede", "companion_files")):
            raise GitServiceError(
                422, "invalid_request",
                f"'{path}': send delete alone, without content, chunks, supersede or companion_files",
            )
        if path not in session_paths:
            raise GitServiceError(
                422, "invalid_request", f"'{path}' is not part of merge session {merge_id}"
            )
        kind = session_conflict_kind(session, root, path)
        if kind not in DELETE_RESOLVABLE_KINDS:
            raise GitServiceError(
                422, "delete_not_allowed",
                f"'{path}' was not deleted by one side (kind: {kind or 'unknown'}); resolve it with content",
                {"files": [{"path": path, "kind": kind}]},
            )
        deletions.append(path)
    files = [f for f in files or [] if not f.get("delete")]
    for f in files or []:
        companions = f.get("companion_files") or []
        if not isinstance(companions, list):
            raise GitServiceError(422, "invalid_request", "companion_files must be a list")
        for companion in companions:
            if not isinstance(companion, dict):
                raise GitServiceError(422, "invalid_request", "invalid companion file")
            path, content = companion.get("path"), companion.get("content")
            if not isinstance(path, str) or not isinstance(content, str) or path not in allowed.get(f.get("path"), []):
                raise GitServiceError(422, "invalid_request", "companion is not a verified target-side move")
            if path in companion_sources or path in submitted_paths:
                raise GitServiceError(422, "invalid_request", "duplicate companion path")
            target = resolve_in_root(root, path)
            if target is None:
                raise GitServiceError(422, "invalid_request", "unsafe companion path")
            if _gs.has_conflict_markers(content):
                raise GitServiceError(422, "conflict_markers_remain", f"Conflict markers remain in '{path}'")
            original = target.read_text(encoding="utf-8", errors="replace")
            companion_sources[path] = f["path"]
            verified_companions.setdefault(f["path"], []).append(companion)
            staged.append((path, target, content, original))
    for f in files or []:
        path = f.get("path")
        content = f.get("content")
        chunks = f.get("chunks")
        if not isinstance(path, str) or (chunks is None and not isinstance(content, str)):
            raise GitServiceError(422, "invalid_request", "each file needs path and content (or chunks)")
        if chunks is not None and content is not None:
            raise GitServiceError(
                422, "invalid_request", f"'{path}': send either content or chunks, not both",
            )
        if path not in session_paths:
            raise GitServiceError(
                422, "invalid_request", f"'{path}' is not part of merge session {merge_id}"
            )
        if chunks is not None:
            # per-chunk resolutions become the whole-file submission right
            # here, so everything below validates them exactly like `content`.
            current = _conflict_text(root, path, session)
            content = _content_from_chunk_resolutions(path, current, chunks)
        if _gs.has_conflict_markers(content):
            line_no = next(
                (i for i, l in enumerate(content.splitlines(), start=1)
                 if _gs._CONFLICT_OPEN_RE.match(l) or _gs._CONFLICT_CLOSE_RE.match(l)),
                1,
            )
            raise GitServiceError(
                422, "conflict_markers_remain",
                f"Conflict markers remain in '{path}' (line {line_no})",
            )
        else:
            # Markers are gone — but "gone" also happens when an entire side of a real
            # base-having chunk got dropped instead of merged. Compare against the
            # pre-write working-tree original; if THAT never had markers either (e.g. a
            # retry after an earlier file in this same request already failed), this file
            # is out of scope for the check and passes silently.
            original = _conflict_text(root, path, session)
            violations = []
            if _gs.has_conflict_markers(original):
                evaluated_paths.add(path)
                violations = _conflict_side_violations(original, content)
            # an explicit, evidence-checked declaration is the only
            # thing that can excuse a violating chunk; it never touches a clean one.
            supersede = f.get("supersede")
            if supersede is not None:
                problems, records = _supersede_findings(
                    path, supersede, violations, verified_companions.get(path), submitted=content,
                )
                if not problems and merge_head_kind and not verified_companions.get(path):
                    lost = _auto_merged_lines_lost(root, path, original, content, supersede["side"])
                    if lost:
                        problems = [{
                            "path": path, "chunk": None, "side": supersede["side"],
                            "condition": "auto_merged_lines_removed",
                            "removed": len(lost), "removed_lines": lost,
                        }]
                if problems:
                    supersede_invalid.extend(problems)
                else:
                    supersedes.append({
                        "path": path, "side": supersede["side"],
                        "reason": supersede["reason"].strip(), "chunks": records,
                    })
            elif violations:
                row = {
                    "path": path,
                    "chunks": [
                        {key: v[key] for key in ("chunk", "start_line", "end_line", "side", "dropped_side")}
                        for v in violations
                    ],
                }
                # A correct one-side resolution was refused here with
                # nothing but the general hint, and the resolver had to work out by itself that
                # the same content plus a declaration would pass. Say so when it would.
                ready_side = violations[0]["side"]
                probe_problems, _probe = _supersede_findings(
                    path, {"side": ready_side, "reason": "probe"}, violations,
                    verified_companions.get(path), submitted=content,
                )
                if not probe_problems and not (
                    merge_head_kind and not verified_companions.get(path)
                    and _auto_merged_lines_lost(root, path, original, content, ready_side)
                ):
                    row["supersede_ready"] = {"side": ready_side}
                side_dropped.append(row)
            # An AI run that submits one side's OLD whole file may match
            # no chunk at all (the text around the chunk differs too), so it was taken for a
            # hand-merged file and accepted - undoing everything git had merged cleanly from the
            # other side. Whatever the chunks resolved to, an AI submission must still carry the
            # lines both sides brought into the file outside the chunks.
            if (
                merge_head_kind and resolver_run_id and path in evaluated_paths
                and not verified_companions.get(path)
                and not any(
                    p.get("path") == path and p.get("condition") == "auto_merged_lines_removed"
                    for p in supersede_invalid
                )
            ):
                lost = [
                    line for lost_side in _SUPERSEDE_SIDES
                    for line in _auto_merged_lines_lost(root, path, original, content, lost_side)
                ]
                if lost:
                    supersede_invalid.append({
                        "path": path, "chunk": None, "side": None,
                        "condition": "auto_merged_lines_removed",
                        "removed": len(lost), "removed_lines": lost,
                    })
        target = resolve_in_root(root, path)
        if target is None:
            raise GitServiceError(422, "invalid_request", f"unsafe path: '{path}'")
        staged.append((path, target, content, original))

    if side_dropped:
        details = {"files": side_dropped, "hint": _SUPERSEDE_HINT}
        if supersede_invalid:
            details["supersede_invalid"] = supersede_invalid
        names = ", ".join(f"'{row['path']}'" for row in side_dropped)
        ready = [row for row in side_dropped if row.get("supersede_ready")]
        ready_note = ""
        if ready and len(ready) == len(side_dropped):
            ready_note = (
                " The submitted content already carries every line of the other side: resend the "
                "SAME content with the `supersede` declaration named in each file's "
                "`supersede_ready` (add your reason) and it is accepted."
            )
        elif ready:
            ready_note = (
                " Files with `supersede_ready` already carry every line of the other side and "
                "only need that declaration added; the others still need both sides merged."
            )
        raise GitServiceError(
            422, "conflict_side_dropped",
            f"{names} dropped one whole side of a resolved conflict chunk.{ready_note} {_SUPERSEDE_HINT}",
            details,
        )
    if supersede_invalid:
        names = ", ".join(sorted({f"'{row['path']}'" for row in supersede_invalid}))
        if all(row.get("condition") == "auto_merged_lines_removed" for row in supersede_invalid):
            message = (
                f"{names} no longer has lines that git had merged cleanly outside the conflict "
                "chunks (details.files[].removed_lines). Start from the conflicted file as it is "
                "now, replace only the marker blocks, and submit again."
            )
        else:
            message = (
                f"supersede declaration rejected for {names}; see details.files for the failed "
                "condition of each chunk"
            )
        raise GitServiceError(
            422, "conflict_supersede_invalid", message, {"files": supersede_invalid},
        )

    return _apply_conflict_resolution_locked(
        group_id,
        merge_id,
        staged,
        complete,
        supersedes,
        evaluated_paths,
        resolver_run_id,
        expected_project_id=project_id,
        companion_sources=companion_sources,
        deletions=deletions,
    )
