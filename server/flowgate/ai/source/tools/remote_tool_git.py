"""Remote tool step 5, git operations: resolve_base_dirty, diff, log, show and merge_preview.

Split out of ``remote_tool``; ``remote_tool`` re-exports every name defined here.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from flowgate.ai.source.tools.remote_tool_auth import _worker_token_for_grant
from flowgate.ai.source.tools.remote_tool_common import (
    _MAX_CONFLICT_FILES,
    _MAX_DIFF_BYTES,
    _MAX_LOG_COUNT,
    _OpError,
)


def _exec_resolve_base_dirty(body: dict, grant: dict) -> tuple[dict, Optional[int]]:
    """Validate the complete decision batch before applying any base-checkout change.

    Holds the base checkout's B for the whole call (baseline capture through
    discard/commit) and hands it to base_revert/base_commit via `_holder`, instead of
    the previous three independently locked calls (project_git_status has none,
    base_revert/base_commit each took and released their own) that left a race window
    where a concurrent git operation could change the dirty set between baseline and
    application, or between discard and commit. 0669 unit 9a (D §7 "base dirty-state cleanup"):
    B replaced the project mutex; a refusal is the old 409 git_busy, nothing is queued."""
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.infra.git.locks import manager as locks
    project_id = str(grant.get("project") or "")
    token = _worker_token_for_grant(grant) or {}
    if token.get("action_scope") != "resolve_base_dirty" or not project_id:
        raise _OpError(403)
    decisions = body["decisions"]
    paths = [str(item["path"]) for item in decisions]
    commit_paths = [str(item["path"]) for item in decisions if item["action"] == "commit"]
    discard_paths = [str(item["path"]) for item in decisions if item["action"] == "discard"]
    message = (body.get("commit_message") or "").strip()
    if commit_paths and body["complete"] and not message:
        raise _OpError(422, details={"reason": "commit_message_required"})

    lock_ctx = locks.current_context() or locks.new_context("req")
    lock = locks.acquire("B", project_id, holder_kind="base_mutation", ctx=lock_ctx)
    if not lock.ok:
        raise _OpError(409, details={"reason": "git_busy", **locks.outcome_details(lock)})
    holder = lock.lock_key
    try:
        baseline = list((((git_service.project_git_status(project_id).get("status") or {})
                         .get("base_dirty") or {}).get("files") or []))
        baseline_set = set(baseline)
        if any(path not in baseline_set for path in paths):
            raise _OpError(422, details={"reason": "path_not_dirty"})
        if discard_paths:
            git_service.base_revert(project_id, discard_paths, _holder=holder)
        remaining = [path for path in baseline if path not in paths]
        if not body["complete"]:
            return {"status": "partial", "remaining": remaining, "commit": None}, None
        if remaining:
            return {"status": "dirty", "remaining": remaining, "commit": None}, None
        commit = None
        if commit_paths:
            result = git_service.base_commit(project_id, message, commit_paths, _holder=holder)
            commit = (result.get("result") or {}).get("commit")
        return {"status": "resolved", "remaining": [], "commit": commit}, None
    except _OpError:
        raise
    except Exception as exc:
        if getattr(exc, "status_code", None) == 409:
            raise _OpError(409, details={"reason": "git_busy"}) from exc
        raise
    finally:
        if lock_ctx.find_held(holder) is not None:
            locks.release(lock_ctx, holder)


def _merge_base(root: Path, target_ref: str) -> str:
    from flowgate.delivery.gate.merge import review as git_service

    proc = git_service._run_git(["merge-base", "HEAD", target_ref], cwd=root)
    merge_base = (proc.stdout or "").strip()
    if proc.returncode != 0 or not re.fullmatch(r"[0-9a-fA-F]{40,64}", merge_base):
        raise _OpError(503, details={"reason": "git_error"}, message="git merge-base failed")
    return merge_base


def _rev_parse(root: Path, ref: str) -> str:
    """Resolve a single ref to its full commit sha (the earlier implementation(b))."""
    from flowgate.delivery.gate.merge import review as git_service

    proc = git_service._run_git(["rev-parse", ref], cwd=root)
    value = (proc.stdout or "").strip()
    if proc.returncode != 0 or not re.fullmatch(r"[0-9a-fA-F]{40,64}", value):
        raise _OpError(503, details={"reason": "git_error"}, message="git rev-parse failed")
    return value


def _exec_diff(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    from flowgate.delivery.gate.merge import review as git_service

    target_ref = body.get("target_ref", "origin/main")
    merge_base = _merge_base(root, target_ref)
    args = ["diff", merge_base, target_ref, "--"]
    if body.get("path") is not None:
        args.append(body["path"])
    proc = git_service._run_git(args, cwd=root)
    if proc.returncode != 0:
        raise _OpError(503, details={"reason": "git_error"}, message="git diff failed")
    raw = (proc.stdout or "").encode("utf-8")
    truncated = len(raw) > _MAX_DIFF_BYTES
    patch = raw[:_MAX_DIFF_BYTES].decode("utf-8", errors="replace")
    return {
        "merge_base": merge_base, "target_ref": target_ref, "patch": patch,
        "returned_bytes": len(patch.encode("utf-8")), "truncated": truncated,
    }, len(patch.encode("utf-8"))


def _exec_log(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    """(a): `side` selects which end of the merge-base range is
    walked. `target` (default, unchanged) is `merge_base..target_ref`; `head` is
    the symmetric `merge_base..HEAD` — the authorized group worktree's own
    branch-only history that `target` can never see.
    """
    from flowgate.delivery.gate.merge import review as git_service

    target_ref = body.get("target_ref", "origin/main")
    side = body.get("side") or "target"
    merge_base = _merge_base(root, target_ref)
    requested = body.get("max_count")
    limit = min(requested or _MAX_LOG_COUNT, _MAX_LOG_COUNT)
    range_end = "HEAD" if side == "head" else target_ref
    args = ["log", "--format=%H%x00%s", f"--max-count={limit + 1}", f"{merge_base}..{range_end}", "--"]
    if body.get("path") is not None:
        args.append(body["path"])
    proc = git_service._run_git(args, cwd=root)
    if proc.returncode != 0:
        raise _OpError(503, details={"reason": "git_error"}, message="git log failed")
    rows = [line for line in (proc.stdout or "").splitlines() if line]
    truncated = len(rows) > limit
    commits = []
    for row in rows[:limit]:
        sha, sep, subject = row.partition("\x00")
        if not sep:
            raise _OpError(503, details={"reason": "git_error"}, message="git log output invalid")
        commits.append({"sha": sha, "subject": subject})
    return {
        "merge_base": merge_base, "target_ref": target_ref, "side": side,
        "commits": commits, "total": len(commits), "truncated": truncated,
    }, len((proc.stdout or "").encode("utf-8"))


def _exec_show(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    """(b): individual commit inspection — metadata, per-file
    stat and a bounded patch — for a `sha` already confirmed to be a real commit
    object in this repository. `cat-file -e`/`show`/`diff-tree` are read-only;
    none of them touch HEAD, the index or the working tree.
    """
    from flowgate.delivery.gate.merge import review as git_service

    sha = body["sha"]
    exists = git_service._run_git(["cat-file", "-e", f"{sha}^{{commit}}"], cwd=root)
    if exists.returncode != 0:
        raise _OpError(404, details={"reason": "not_found", "sha": sha})

    meta = git_service._run_git(
        ["show", "-s", "--format=%H%x00%P%x00%an%x00%ae%x00%aI%x00%s", sha], cwd=root,
    )
    if meta.returncode != 0:
        raise _OpError(503, details={"reason": "git_error"}, message="git show failed")
    fields = (meta.stdout or "").rstrip("\n").split("\x00")
    if len(fields) != 6:
        raise _OpError(503, details={"reason": "git_error"}, message="git show output invalid")
    full_sha, parents_raw, author_name, author_email, author_date, subject = fields
    parents = parents_raw.split() if parents_raw else []

    numstat = git_service._run_git(
        ["diff-tree", "--root", "--no-commit-id", "--numstat", "-r", sha], cwd=root,
    )
    if numstat.returncode != 0:
        raise _OpError(503, details={"reason": "git_error"}, message="git diff-tree numstat failed")
    files = []
    for line in (numstat.stdout or "").splitlines():
        if not line:
            continue
        parts = line.split("\t", 2)
        if len(parts) != 3:
            raise _OpError(503, details={"reason": "git_error"}, message="git diff-tree numstat output invalid")
        ins_raw, del_raw, file_path = parts
        insertions = None if ins_raw == "-" else int(ins_raw)
        deletions = None if del_raw == "-" else int(del_raw)
        files.append({"path": file_path, "insertions": insertions, "deletions": deletions})

    patch_proc = git_service._run_git(["diff-tree", "--root", "-p", "--no-commit-id", "-r", sha], cwd=root)
    if patch_proc.returncode != 0:
        raise _OpError(503, details={"reason": "git_error"}, message="git diff-tree patch failed")
    raw = (patch_proc.stdout or "").encode("utf-8")
    truncated = len(raw) > _MAX_DIFF_BYTES
    patch = raw[:_MAX_DIFF_BYTES].decode("utf-8", errors="replace")

    return {
        "sha": full_sha,
        "parents": parents,
        "author_name": author_name,
        "author_email": author_email,
        "author_date": author_date,
        "subject": subject,
        "files": files,
        "patch": patch,
        "returned_bytes": len(patch.encode("utf-8")),
        "truncated": truncated,
    }, len(patch.encode("utf-8"))


def _exec_merge_preview(body: dict, root: Path) -> tuple[dict, Optional[int]]:
    """(b): read-only 3-way merge preview of the authorized group
    worktree's HEAD onto target_ref, via `git merge-tree --write-tree` (git 2.38+).

    This never touches HEAD, the index or the working tree. It may write loose
    objects (the candidate merge tree, and any newly merged blobs) to the object
    database, but none of them are reachable through any ref/HEAD/index/working
    tree, so this is not a violation of the read-only contract (the earlier implementation(b)
    final paragraph) -- the tests here prove HEAD/index/working-tree invariance,
    not "no object was created".

    `--merge-base` is passed explicitly (fixed to the same merge_base `_merge_base`
    already computed) so the response's `merge_base` field always matches what
    merge-tree actually used, even in a criss-cross history where merge-tree could
    otherwise pick a different base on its own. The returned `merge_tree` is the
    candidate merge tree oid and can be used as the `ref` for read/grep/glob.
    """
    from flowgate.delivery.gate.merge import review as git_service

    target_ref = body.get("target_ref", "origin/main")
    merge_base = _merge_base(root, target_ref)
    head_sha = _rev_parse(root, "HEAD")
    target_sha = _rev_parse(root, target_ref)

    proc = git_service._run_git(
        ["merge-tree", "--write-tree", "--name-only", "--merge-base", merge_base, head_sha, target_sha],
        cwd=root,
    )
    if proc.returncode not in (0, 1):
        raise _OpError(503, details={"reason": "git_error"}, message="git merge-tree failed")
    clean = proc.returncode == 0

    # exit 0 (clean): stdout is a single tree-oid line, nothing else.
    # exit 1 (conflict): stdout is TWO blank-line-separated sections -- the first
    # is the tree oid followed by the conflicted file paths (--name-only puts
    # them on their own lines, still inside the first section, no blank line
    # before the file list); the second is human-readable Auto-merging/CONFLICT
    # messages. Verified directly against this machine's git 2.52.0:
    # a single- and a two-file conflict both come back as
    # "<oid>\n<path1>[\n<path2>...]\n\nAuto-merging ...\nCONFLICT ...".
    first_section = (proc.stdout or "").split("\n\n", 1)[0]
    section_lines = first_section.splitlines()
    merge_tree = section_lines[0] if section_lines else ""
    conflicts = [] if clean else section_lines[1:]

    truncated = len(conflicts) > _MAX_CONFLICT_FILES
    if truncated:
        conflicts = conflicts[:_MAX_CONFLICT_FILES]

    stdout_bytes = (proc.stdout or "").encode("utf-8")
    return (
        {
            "clean": clean,
            "merge_base": merge_base,
            "head": head_sha,
            "target_ref": target_ref,
            "target_sha": target_sha,
            "merge_tree": merge_tree,
            "conflicts": conflicts,
            "truncated": truncated,
        },
        len(stdout_bytes),
    )
