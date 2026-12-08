"""Conflict-marker check and the frozen commit candidate of a merge review (moved from ``review``)."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.merge.review import (
    GIT_LOCAL_TIMEOUT_SEC, GIT_NET_TIMEOUT_SEC, GIT_READ_TIMEOUT_SEC, GitServiceError,
    REVIEW_FINGERPRINT_VERSION, REVIEW_STATE_RECONCILING, REVIEW_STATE_RE_REVIEW, _GIT_IDENT, _last_line,
    _load_secret_for, _merge_in_progress, _parse_name_status_manifest, _project_of_group, _rev_parse,
    _run_git, _unmerged_paths, db_git, ensure_origin_matches_config, now_iso, preserve,
)
from flowgate.delivery.gate.merge.review_common import (
    _session_project,
)
from flowgate.delivery.gate.merge.review_session_git import (
    _abort_merge, _run_session_git,
)


# ── Conflict session: list / resolve / abort ─────────

_CONFLICT_OPEN_RE = re.compile(r"^<{7}( |$)")
_CONFLICT_CLOSE_RE = re.compile(r"^>{7}( |$)")


def has_conflict_markers(content: str) -> bool:
    # A bare "=======" line doubles as a Markdown H1 underline — not checked.
    for line in (content or "").splitlines():
        if _CONFLICT_OPEN_RE.match(line) or _CONFLICT_CLOSE_RE.match(line):
            return True
    return False


def _parse_ls_tree_z(stdout: str) -> list[dict]:
    """``git ls-tree -r -z <tree>`` → ``[{path, mode, kind, oid}]`` sorted by the
    raw path bytes (not a locale collation), matching the earlier implementation's manifest order."""
    entries: list[dict] = []
    for record in (stdout or "").split("\0"):
        if not record:
            continue
        meta, sep, path = record.partition("\t")
        if not sep:
            continue
        parts = meta.split(" ", 2)
        if len(parts) != 3:
            continue
        mode, kind, oid = parts
        entries.append({"path": path, "mode": mode, "kind": kind, "oid": oid})
    entries.sort(key=lambda e: e["path"].encode("utf-8", errors="surrogateescape"))
    return entries


def _canonical_encode_manifest(manifest: list[dict]) -> bytes:
    """Length-prefixed encoding of the manifest so no field boundary is ambiguous
    (the same principle as the conflict-chunk ``canonical_encode``)."""
    chunks: list[bytes] = []
    for entry in manifest:
        path_bytes = entry["path"].encode("utf-8", errors="surrogateescape")
        chunks.append(str(len(path_bytes)).encode("ascii"))
        chunks.append(b":")
        chunks.append(path_bytes)
        chunks.append(b"|")
        chunks.append((entry.get("mode") or "").encode("ascii"))
        chunks.append(b"|")
        chunks.append((entry.get("oid") or "").encode("ascii"))
        chunks.append(b"\n")
    return b"".join(chunks)


def _compute_review_fingerprint(
    base_head: Optional[str], merge_head: Optional[str],
    expected_remote_head: Optional[str], manifest: list[dict],
) -> str:
    digest = hashlib.sha256()
    for part in (
        REVIEW_FINGERPRINT_VERSION, base_head or "", merge_head or "",
        expected_remote_head or "",
    ):
        digest.update(part.encode("ascii", errors="ignore"))
        digest.update(b"\x00")
    digest.update(_canonical_encode_manifest(manifest))
    return digest.hexdigest()


def _freeze_commit_candidate(base_root: Path, base_branch: str) -> dict:
    """Fork of the design / the earlier implementation's ``freeze_commit_candidate``.

    MUST be called with the project git lock already held by the caller — this
    function never acquires or releases it. Returns the one frozen commit
    candidate: the full index/tree this merge would commit (every path, not just
    the ones a person or AI resolved), the heads it was built from, and the
    fingerprint that ties a review screen to a specific approval."""
    if not _merge_in_progress(base_root):
        raise GitServiceError(409, "invalid_state", "no merge in progress to freeze")
    unmerged = _unmerged_paths(base_root)
    if unmerged:
        raise GitServiceError(
            409, "conflict_markers_remain",
            f"git still reports {len(unmerged)} unmerged path(s)",
        )
    base_head = _rev_parse(base_root, "HEAD")
    merge_head = _rev_parse(base_root, "MERGE_HEAD")
    expected_remote_head = _rev_parse(base_root, f"refs/remotes/origin/{base_branch}")
    write_tree = _run_git(["write-tree"], cwd=base_root, timeout=GIT_READ_TIMEOUT_SEC)
    if write_tree.returncode != 0:
        raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_last_line(write_tree.stderr))
    snapshot_tree = (write_tree.stdout or "").strip()
    ls = _run_git(["ls-tree", "-r", "-z", snapshot_tree], cwd=base_root, timeout=GIT_READ_TIMEOUT_SEC)
    if ls.returncode != 0:
        raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_last_line(ls.stderr))
    manifest = _parse_ls_tree_z(ls.stdout or "")
    diff_proc = _run_git(
        ["diff", "--name-status", "-M", "-z", base_head or "", snapshot_tree, "--"],
        cwd=base_root, timeout=GIT_READ_TIMEOUT_SEC,
    )
    if diff_proc.returncode != 0:
        raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_last_line(diff_proc.stderr))
    changes = _parse_name_status_manifest(diff_proc.stdout or "")
    fingerprint = _compute_review_fingerprint(base_head, merge_head, expected_remote_head, manifest)
    return {
        "snapshot_tree": snapshot_tree,
        "snapshot_manifest": manifest,
        "base_head": base_head,
        "merge_head": merge_head,
        "expected_remote_head": expected_remote_head,
        "changes": changes,
        "review_fingerprint": fingerprint,
    }


def _live_candidate_matches_snapshot(base_root: Path, context: dict) -> bool:
    """The TOCTOU identity check: is the tree the base checkout would
    commit RIGHT NOW, from the SAME heads, byte-identical to the frozen one? A tree
    object id already encodes every path's content/mode/existence recursively, so
    comparing two tree ids is exactly the manifest comparison the earlier implementation describes."""
    if not _merge_in_progress(base_root):
        return False
    if _unmerged_paths(base_root):
        return False
    if _rev_parse(base_root, "HEAD") != context.get("base_head"):
        return False
    if _rev_parse(base_root, "MERGE_HEAD") != context.get("merge_head"):
        return False
    write_tree = _run_git(["write-tree"], cwd=base_root, timeout=GIT_READ_TIMEOUT_SEC)
    if write_tree.returncode != 0:
        return False
    return (write_tree.stdout or "").strip() == context.get("snapshot_tree")


def _refreeze_for_re_review(
    group_id: str, merge_id: int, base_root: Path, base_branch: str,
    context: dict, reason: str,
) -> dict:
    """the target changed under review (or a conditional push was
    rejected). Discard the stale approval bookkeeping, re-freeze the WHOLE tree
    from scratch, and land back at re_review with a new fingerprint. Never
    commits, never reuses the old approval_attempt_id."""
    if reason == "push_rejected":
        # The caller already `git reset --hard ORIG_HEAD`ed the rolled-back merge
        # commit — but that commit had ALREADY completed the merge, so git cleared
        # MERGE_HEAD the moment it was created; resetting the ref/tree does not
        # bring MERGE_HEAD back. There is nothing "in progress" left to write-tree
        # from, and the base_head this candidate was built on may not even be
        # origin/base_branch's ancestor anymore (someone else's push moved it) —
        # so re-fetch and redo the SAME merge against the base's current tip
        # before falling through to the ordinary freeze below.
        # the project comes from the session's owner (a branch merge has no group).
        project_id = _session_project(db_git.get_session(merge_id)) or _project_of_group(group_id)
        cfg = db_git.get_config(project_id) or {}
        # this recovery fetch must target the
        # currently configured remote, not whatever `origin` happened to point at
        # when the base checkout was adopted/cloned.
        ensure_origin_matches_config(base_root, (cfg.get("repo_url") or "").strip())
        fetch = _run_session_git(
            merge_id, context, "fetch", "refreeze_remote_sync",
            ["fetch", "origin"], cwd=base_root, timeout=GIT_NET_TIMEOUT_SEC,
            username=cfg.get("username"), secret=_load_secret_for(cfg) or "",
        )
        ff = _run_session_git(
            merge_id, context, "merge", "refreeze_remote_sync",
            ["merge", "--ff-only", f"origin/{base_branch}"],
            cwd=base_root, timeout=GIT_LOCAL_TIMEOUT_SEC,
        ) if fetch.returncode == 0 else None
        if fetch.returncode != 0 or ff is None or ff.returncode != 0:
            context["review_state"] = REVIEW_STATE_RECONCILING
            context["reconciliation_kind"] = "push_remote_third"
            context["last_error"] = {"code": "base_diverged_after_rollback"}
            db_git.set_session_context(merge_id, context)
            return {"ok": True, "result": {
                "status": "reconciling", "review_state": REVIEW_STATE_RECONCILING,
            }}
        # Redo against the OLD MERGE COMMIT itself, not the raw group branch: that
        # commit's tree already carries the human-reviewed resolution (shared.txt
        # etc.), so re-merging it onto the refreshed base only re-raises a conflict
        # when the concurrent remote change actually touches the same content —
        # an unrelated concurrent change (the common case) auto-merges cleanly and
        # the approved resolution is preserved instead of being thrown away.
        old_merge_commit = context.get("merge_commit")
        # _GIT_IDENT: a `--no-ff` merge validates the committer identity before it
        # touches anything, so without it this redo cannot even start and the retry
        # collapses into reconciling/push_remote_third on a server with no ambient
        # git config — see the same fix on the rejection restore below.
        redo = _run_session_git(
            merge_id, context, "merge", "_refreeze_for_re_review",
            [*_GIT_IDENT, "-c", "merge.conflictStyle=zdiff3", "merge",
             "--no-commit", "--no-ff", old_merge_commit],
            cwd=base_root, timeout=GIT_LOCAL_TIMEOUT_SEC,
        )
        if redo.returncode != 0 and _unmerged_paths(base_root):
            # The advanced base now genuinely conflicts with the reviewed
            # resolution — a fresh conflict, not something a push-result
            # reconciler should try to auto-resolve. Park it for a human;
            # automatic re-resolution is out of scope for this retry path.
            _abort_merge(base_root, merge_id=merge_id, context=context,
                         reason="_refreeze_for_re_review_abort", timeout=GIT_LOCAL_TIMEOUT_SEC)
            context["review_state"] = REVIEW_STATE_RECONCILING
            context["reconciliation_kind"] = "push_remote_third"
            context["last_error"] = {"code": "conflicts_after_remote_moved"}
            db_git.set_session_context(merge_id, context)
            return {"ok": True, "result": {
                "status": "reconciling", "review_state": REVIEW_STATE_RECONCILING,
            }}
    if not _merge_in_progress(base_root) or _unmerged_paths(base_root):
        context["review_state"] = REVIEW_STATE_RECONCILING
        context["reconciliation_kind"] = "apply_restore_failed"
        context["last_error"] = {"code": reason}
        db_git.set_session_context(merge_id, context)
        return {"ok": True, "result": {
            "status": "reconciling", "review_state": REVIEW_STATE_RECONCILING,
            "error": reason,
        }}
    snapshot = _freeze_commit_candidate(base_root, base_branch)
    context.update(snapshot)
    context["review_state"] = REVIEW_STATE_RE_REVIEW
    context["instruction_generation"] = int(context.get("instruction_generation") or 0) + 1
    from flowgate.delivery.gate.merge.finalize import recovery
    recovery.archive_attempt(context, "superseded")
    context["approval_attempt_id"] = None
    # the resolution commit leaves the session here — close its
    # preservation round (the ref itself stays); a re-approval pins `-r<N+1>`.
    preserve.close_round(context, preserve.CLOSE_RE_REVIEW, now=now_iso())
    context["merge_commit"] = None
    context["apply_phase"] = None
    context["last_error"] = {"code": reason}
    db_git.set_session_context(merge_id, context)
    return {"ok": True, "result": {
        "status": "re_review", "review_state": REVIEW_STATE_RE_REVIEW,
        "review_fingerprint": snapshot["review_fingerprint"],
        "changed_paths": [c["path"] for c in snapshot["changes"]],
        "error": reason,
    }}
