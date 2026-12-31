"""Rename a Group's module key everywhere.

``rename_module(project_id, old, new)`` is what ``PATCH /projects/{pid}/modules/{name}`` runs when
the identifier changes. Every group of the module ``old`` becomes a group of ``new``:

- database: every stored form of the key (``db.module_rename.rewrite_database``) — group, sub-group
  and document ids, ``module`` columns, ``id_counter``, ``project_modules``, storage paths, branch
  names, ids inside JSON and text;
- files: the module directories under ``documents/{project}/{branch}/``, revision snapshots named
  after the doc id, front matter and the ids inside bodies, the legacy per-doc-id stores, the Flow folders
  of the files of messages (copied byte for byte; only what was copied is removed from the old ones);
- Git: each group worktree is moved and its branch renamed in its own shape (``fg/flow/old/0012`` ->
  ``fg/flow/new/0012``, an older ``flowgate_old_0012`` -> ``flowgate_new_0012``), its line branches and
  worktrees with it (``fg/line/old/0012/02`` -> ``fg/line/new/0012/02``, ``flowgate_old_0012_02`` -> ...).
  Graph attempt worktrees in a Flow folder's ``attempts/`` move to the renamed folder (``git worktree move``);
  those in ``graph_attempts`` stay. Both get their owner marker rewritten.

One transaction. While it is open every Flow of the module is guarded (no run, card work or
document save can start) and the database's path namespace is held. The new file trees are written
next to the old ones first; the old ones go only after the commit, and a failure anywhere removes
the new trees and moves Git back, so nothing is half renamed.

Refused (409, nothing changed) when ``new`` is already a key of the project
(``module_identifier_taken``, the details name that group and whether it is archived — an archived
group keeps its key, and is renamed like any other to free it), while anything is running in one of
the module's groups (``module_rename_busy``, the details list what and where), or when a branch /
worktree / directory of the new name is already there.

(the v01 rename of 11/17 15:15 held 691 Flow locks and the path namespace
for about 3 minutes, blocked the whole server, rolled back and left no trace):

- a module with more documents than ``max_documents()`` (env ``FLOWGATE_MODULE_RENAME_MAX_DOCUMENTS``,
  default 2,000; 0 or less = no limit) is refused before any lock is taken (409
  ``module_rename_too_large``, details ``documents`` / ``groups`` / ``limit``);
- a Flow / document lock not free within ``lock_wait_sec()`` (env ``FLOWGATE_MODULE_RENAME_LOCK_WAIT_SEC``,
  default 5 s for all the locks together, one deadline in write_gate.module_rename) is a 409 ``module_rename_busy`` with ``reason: flow_lock_timeout`` (or
  ``document_lock_timeout``) instead of a 500; nothing is changed and the locks taken are released;
- every refusal is a warning, an unexpected failure an exception record, a success an info line with its
  duration and document count — all of them in ``logs/default.log`` (route_logging.forward_to_file_log).

Not rewritten, because it cannot be: Git commit messages, text outside FlowGate (links, copies)
and branches already pushed to the remote (they keep the old name on origin).
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import connection, tables
from flowgate.infra.db.connection import get_store
from flowgate.infra.git.worktree.attempt_move import AttemptMove, AttemptMoveError
from flowgate.workspace.project.repository.module_rename import (
    KeyRewriter, ModuleRenameRefused, defer_foreign_keys, module_in_use, reset_foreign_keys, restore_foreign_keys,
    rewrite_database,
)
from flowgate.infra.process.route_logging import forward_to_file_log

# A plain getLogger(__name__) propagates to a handler-less root: no line of a rename (not even its success) reached
# logs/default.log. forward_to_file_log hands INFO and above to LogAssist's file handlers.
_log = forward_to_file_log(logging.getLogger(__name__), logging.INFO)
_log.setLevel(logging.INFO)

_g = tables.groups.c
_d = tables.documents.c
_job = tables.operation_job.c
_chat = tables.chat_command_requests.c
_agent = tables.agent_jobs.c

__all__ = ["rename_module", "ModuleRenameRefused", "busy_reasons"]


# ── running work ───────────────────────────────────────────────────────────────────────────────

_RUN_BUSY = ("running", "paused", "stopped", "stopping")


def busy_reasons(project_id: str, group_ids: list[str]) -> list[dict]:
    """What runs in these groups now; empty when the rename may go ahead.

    Called again inside the guard, where nothing new can start in these Flows."""
    from flowgate.infra.db import (
        operation_job,
    )
    from flowgate.ai.invoke.repository import ai_invoke_paused_chains
    from flowgate.delivery.gate.repository import git_integration
    from flowgate.ai.invoke.repository import group_ai_leases
    from flowgate.delivery.verify.repository import ts_runs as test_runs
    from flowgate.delivery.report.repository import tr_self_check_runs
    from flowgate.flow.graph.store import run_store
    from flowgate.ai.invoke.engine.chain import has_active_run

    store = get_store()
    reasons: list[dict] = []
    has_agent_group = store.table_exists("agent_jobs") and store.column_exists("agent_jobs", "ai_group_id")
    terminal = list(operation_job.TERMINAL_STATUSES)
    for gid in group_ids:
        # Both columns are nullable: a missing group matches no row, not the jobs without a group.
        job_in_group = sa.null() if gid is None else _job.group_id == gid
        agent_in_group = sa.null() if gid is None else _agent.ai_group_id == gid
        run = run_store.active_run(gid)
        if run and str(run.get("status") or "") in _RUN_BUSY:
            reasons.append({"group_id": gid, "reason": "flow_run_active", "status": run.get("status")})
        if group_ai_leases.get_active(gid):
            reasons.append({"group_id": gid, "reason": "ai_lease_active"})
        if has_active_run(gid):
            reasons.append({"group_id": gid, "reason": "ai_run_active"})
        if ai_invoke_paused_chains.exists(gid):
            reasons.append({"group_id": gid, "reason": "ai_chain_paused"})
        if git_integration.get_open_session_by_group(gid):
            reasons.append({"group_id": gid, "reason": "merge_session_open"})
        if test_runs.get_active_by_group(gid):
            reasons.append({"group_id": gid, "reason": "test_run_active"})
        # queued and running queue runs too (they carry no active_key).
        if tr_self_check_runs.group_open_runs(project_id, gid):
            reasons.append({"group_id": gid, "reason": "self_check_active"})
        if store._fetch_one(
                sa.select(_job.job_id).where(job_in_group, _job.status.not_in(terminal)).limit(1)):
            reasons.append({"group_id": gid, "reason": "git_job_active"})
        if store._fetch_one(
                sa.select(_chat.request_id)
                .where(_chat.group_id == gid, _chat.status.in_(["pending_approval", "approved", "running"]))
                .limit(1)):
            reasons.append({"group_id": gid, "reason": "chat_command_active"})
        if has_agent_group and store._fetch_one(
                sa.select(_agent.job_id)
                .where(agent_in_group, _agent.status.in_(["NEW", "CLAIMED", "STARTED"])).limit(1)):
            reasons.append({"group_id": gid, "reason": "agent_job_active"})
    return reasons


def _refuse_busy(reasons: list[dict]) -> None:
    if reasons:
        where = ", ".join(sorted({r["group_id"] for r in reasons}))
        raise ModuleRenameRefused(
            "module_rename_busy",
            f"Work is running in {where}. Wait until it ends (or stop it) and try again.",
            details={"busy": reasons})

# ── files ──────────────────────────────────────────────────────────────────────────────────────
# Copy-then-swap: the new trees are written first (renamed names, rewritten front matter/bodies)
# while the old trees stay untouched; the old trees are removed only after the database commit.
# A failure before the commit removes the new trees instead, so disk and database never disagree.

_TEXT_SUFFIXES = frozenset({".md", ".json", ".txt", ".yaml", ".yml"})


@dataclass
class _TreeMove:
    old: Path
    new: Path
    rewrite_content: bool  # document bodies/revisions yes; attachments (user uploads) never
    # Message media: uploads can put files there that were not copied, so only the copied ones are removed.
    keep_uncopied: bool = False
    copied: list[Path] = field(default_factory=list)


def _is_document_text(rel: Path) -> bool:
    """A body or revision snapshot (rewritten) rather than an attachment (copied byte for byte).

    Inside a module directory bodies sit in ``{group}/[{subgroup}/]`` and snapshots in ``revisions/``;
    attachments sit in a ``{doc_code}/`` directory next to the body (attachments/locator.py)."""
    if rel.suffix.lower() not in _TEXT_SUFFIXES:
        return False
    return all(part.isdigit() or part == "revisions" for part in rel.parts[:-1])


def _plan_trees(project_id: str, rw: KeyRewriter, group_ids: list[str]) -> list[_TreeMove]:
    from flowgate.infra import db as fg_db
    from flowgate.infra.storage import paths as storage_paths

    moves: list[_TreeMove] = []
    root = storage_paths.get_storage_root(project_id)
    project_docs = root / "documents" / storage_paths.project_dir_name(project_id)
    if project_docs.is_dir():
        for branch_dir in sorted(p for p in project_docs.iterdir() if p.is_dir()):
            old_dir = branch_dir / rw.old
            if old_dir.is_dir():
                moves.append(_TreeMove(old_dir, branch_dir / rw.new, True))
            # Legacy layout without the branch segment (paths._apply_branch_segment reads it too).
        legacy_module = project_docs / rw.old
        if legacy_module.is_dir() and any(c.is_dir() and c.name.isdigit() for c in legacy_module.iterdir()):
            moves.append(_TreeMove(legacy_module, project_docs / rw.new, True))
    # Legacy attachment tree: one directory per full doc id.
    legacy_attach = root / "projects" / storage_paths.project_dir_name(project_id) / "attachments"
    for parent in (legacy_attach, legacy_attach / "_migrated"):
        if parent.is_dir():
            for child in sorted(parent.iterdir()):
                renamed = rw.text(child.name)
                if renamed != child.name:
                    moves.append(_TreeMove(child, parent / renamed, False))
    # Legacy single-file stores whose file names carry the full doc id (process_service).
    single_file_stores = [fg_db.DESIGN_REOPEN_DIR]
    for base in (*storage_paths.report_original_dirs(), *single_file_stores):
        if base and Path(base).is_dir():
            for child in sorted(Path(base).iterdir()):
                renamed = rw.text(child.name)
                if child.is_file() and renamed != child.name:
                    moves.append(_TreeMove(child, Path(base) / renamed, True))
    moves.extend(_media_moves(project_id, rw, group_ids, root))
    return moves


def _media_moves(project_id: str, rw: KeyRewriter, group_ids: list[str], root: Path) -> list[_TreeMove]:
    """The image / audio / pasted text folders of each Flow (``records/message_*/{project}/{flow}`` and the
    older ``work/_message_*``); a folder stays in the place it is in."""
    from flowgate.workspace.conversation.media import folders
    from flowgate.workspace.document.attachments.locator import within_storage_jail
    from flowgate.workspace.document.attachments.requests import service as attachments

    moves: list[_TreeMove] = []
    for group_id in group_ids:
        for kind in folders.MEDIA_KINDS:
            places = zip(folders.locations(root, kind, project_id, group_id),
                         folders.locations(root, kind, project_id, rw.text(group_id)))
            for old, new in places:
                if not old.is_dir() and not old.is_symlink():
                    continue
                if not within_storage_jail(old, project_id) or not attachments._no_links(old, root):
                    _log.warning("module rename: %s is a link or outside the storage root; left as it is", old)
                    continue
                moves.append(_TreeMove(old, new, False, keep_uncopied=True))
    return moves


# ── Graph attempt workspaces ───────────────────────────────────────────────────────────────────
# An attempt records its owner's ``group_id`` in ``owner.json``, and graph_run.workspace refuses a workspace
# whose marker disagrees with the run row (``owner_mismatch``).


@dataclass
class _Attempt:
    directory: Path
    text: str                   # the owner marker as it was
    owner: dict
    target: Optional[Path]      # where the directory moves; None when it stays


def _plan_attempts(project_id: str, rw: KeyRewriter, group_ids: list[str]) -> list[_Attempt]:
    """The attempt workspaces of these groups. One in the ``attempts/`` of a Flow folder named after the old key
    moves to the renamed folder; a ``graph_attempts`` one is never moved."""
    from flowgate.infra.git.worktree.service import legacy_worktree_branch_name, worktree_branch_name
    from flowgate.infra.storage import attempt_dirs
    from flowgate.infra.storage.paths import flow_of_branch

    wanted = set(group_ids)
    attempts: list[_Attempt] = []
    for directory in sorted(attempt_dirs.all_directories()):
        marker = directory / "owner.json"
        if not marker.is_file():
            continue
        try:
            text = marker.read_text(encoding="utf-8")
            owner = json.loads(text)
        except (OSError, ValueError):
            continue
        if not isinstance(owner, dict) or owner.get("group_id") not in wanted:
            continue
        target = None
        if not attempt_dirs.is_legacy(directory):
            number = directory.parent.parent
            group_id = owner["group_id"]
            for derive in (worktree_branch_name, legacy_worktree_branch_name):
                try:
                    old = flow_of_branch(derive(project_id, rw.old, group_id))
                    new = flow_of_branch(derive(project_id, rw.new, rw.text(group_id)))
                except Exception:  # noqa: BLE001 -- an underivable name names no folder
                    continue
                if old and new and old[0] == number.parent.name and new[0] != old[0]:
                    target = (number.parent.parent / new[0] / number.name / attempt_dirs.ATTEMPTS_DIR
                              / directory.name)
                    break
        attempts.append(_Attempt(directory, text, owner, target))
    return attempts


def _moved_repository(repository, plans: list) -> Optional[str]:
    """The new path of the Flow / line worktree a marker names as its ``repository``, when that worktree moves."""
    if not isinstance(repository, str) or not repository:
        return None
    for plan in plans:
        if _has_worktree(plan) and os.path.realpath(repository) == os.path.realpath(plan.old_path):
            return os.path.realpath(plan.new_path)
    return None


def _rewrite_attempt_markers(attempts: list[_Attempt], rw: KeyRewriter, plans: list,
                             changed: list[tuple[Path, str]]) -> None:
    """Rewrite each ``owner.json`` in place. The caller restores the old texts on rollback; each one is recorded in
    ``changed`` before its file is written."""
    for attempt in attempts:
        new_text = rw.text(attempt.text)
        repository = attempt.owner.get("repository")
        if repository:
            # A path, not an identifier: only the worktree moved here changes it, never the text rewrite.
            updated = json.loads(new_text)
            kept = _moved_repository(repository, plans) or repository
            if updated.get("repository") != kept:
                new_text = json.dumps({**updated, "repository": kept}, ensure_ascii=False)
        if new_text != attempt.text:
            marker = attempt.directory / "owner.json"
            changed.append((marker, attempt.text))
            marker.write_text(new_text, encoding="utf-8")


def _attempt_moves(base: Optional[Path], attempts: list[_Attempt]) -> list[AttemptMove]:
    moves = []
    for attempt in attempts:
        if attempt.target is None:
            continue
        common = Path(str(attempt.owner.get("common_dir") or ""))
        repo = common if common.is_absolute() and common.is_dir() else base
        moves.append(AttemptMove(attempt.directory, attempt.target, repo))
    return moves


def _move_attempts(moves: list[AttemptMove]) -> None:
    """Move each planned attempt directory, its worktree through git. Raises on failure."""
    for move in moves:
        try:
            move.apply()
        except AttemptMoveError as exc:
            raise ModuleRenameRefused(
                "module_rename_git_failed", f"git worktree move failed for {move.directory.name}: {exc}",
                status=500, details={"attempt": move.directory.name}) from exc


def _restore_texts(items: list[tuple[Path, str]]) -> None:
    for path, text in reversed(items):
        try:
            path.write_text(text, encoding="utf-8")
        except OSError:
            _log.error("module rename: could not restore %s", path, exc_info=True)


def _copy_rewritten(move: _TreeMove, rw: KeyRewriter) -> None:
    """Write ``move.new`` from ``move.old`` (names and, for document text, content rewritten)."""
    if move.old.is_file():
        _copy_file(move.old, move.new, rw, move.rewrite_content)
        return
    for current, dirs, files in os.walk(move.old):
        current_path = Path(current)
        rel_dir = current_path.relative_to(move.old)
        target_dir = move.new / Path(*[rw.text(part) for part in rel_dir.parts]) if rel_dir.parts else move.new
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in files:
            rel = rel_dir / name
            source = current_path / name
            if move.keep_uncopied and (source.is_symlink() or not source.is_file()):
                continue  # copy2 would follow a link out of the storage root
            _copy_file(source, target_dir / rw.text(name), rw,
                       move.rewrite_content and _is_document_text(rel))
            if move.keep_uncopied:
                move.copied.append(source)


def _copy_file(src: Path, dst: Path, rw: KeyRewriter, rewrite: bool) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if rewrite:
        raw = src.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        if text is not None:
            new_text = rw.text(text)
            if new_text != text:
                with open(dst, "xb") as fh:  # never overwrite: the target tree is ours alone
                    fh.write(new_text.encode("utf-8"))
                shutil.copystat(src, dst)
                return
    shutil.copy2(src, dst)


def _remove_tree(path: Path) -> None:
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        elif path.exists() or path.is_symlink():
            path.unlink()
    except OSError:
        _log.warning("module rename: could not remove %s", path, exc_info=True)


def _remove_old(move: _TreeMove) -> None:
    """The old tree of a committed rename; of a ``keep_uncopied`` one the copied files and the folders left empty."""
    if not move.keep_uncopied:
        _remove_tree(move.old)
        return
    for path in move.copied:
        _remove_tree(path)
    for current, _dirs, _files in os.walk(move.old, topdown=False):
        try:
            os.rmdir(current)
        except OSError:
            pass  # not empty
    if move.old.exists():
        left = sorted(str(p) for p in move.old.rglob("*") if p.is_symlink() or not p.is_dir())
        _log.warning("module rename: files that were not copied are left in place: %s",
                     ", ".join(left) or move.old)


# ── git ────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class _BranchMove:
    group_id: str
    old_branch: str
    new_branch: str
    old_path: Optional[Path]
    new_path: Optional[Path]
    moved_worktree: bool = False
    renamed_branch: bool = False


def _has_worktree(plan: _BranchMove) -> bool:
    """A worktree stands at the old place: ``_apply_git`` moves it."""
    return plan.old_path is not None and plan.old_path.is_dir() and (plan.old_path / ".git").exists()


def _git_plan(project_id: str, rw: KeyRewriter, groups: list[dict]) -> tuple[Optional[Path], list[_BranchMove]]:
    from flowgate.delivery.gate.repository import git_integration as db_git
    from flowgate.infra.git.branch_namespace import is_fg_branch
    from flowgate.infra.git.worktree.service import (
        legacy_worktree_branch_name, line_branch_name, line_branch_no, worktree_branch_name,
    )
    from flowgate.infra.git.config import _base_root_of
    from flowgate.delivery.gate.merge import review as git_service
    from flowgate.infra.storage.paths import src_root

    plans: list[_BranchMove] = []
    base = _base_root_of(project_id)
    project_name = git_service._project_name(project_id)
    heads = _Refs(base).heads() if groups and base is not None and base.is_dir() else []

    def path(name: str) -> Optional[Path]:
        return src_root(project_name, name) if project_name else None

    for group in groups:
        old_gid = group["group_id"]
        state = db_git.get_state(old_gid) or {}
        branch = (state.get("branch") or "").strip()
        try:
            # The branch keeps its shape: an ``fg/`` name the ``fg/`` rule, an older name the older rule. Without a
            # ledger name, an existing local branch of the older name counts as older.
            legacy = (not is_fg_branch(branch) if branch
                      else legacy_worktree_branch_name(project_id, rw.old, old_gid) in heads)
            derive = legacy_worktree_branch_name if legacy else worktree_branch_name
            derived_old = derive(project_id, rw.old, old_gid)
            new_branch = derive(project_id, rw.new, rw.text(old_gid))
        except Exception:  # noqa: BLE001 — an underivable name has no branch to move
            continue
        if not branch:
            branch = derived_old
        elif branch != derived_old:
            continue  # a branch not named after the module does not carry the key
        if new_branch == branch:
            continue
        plans.append(_BranchMove(old_gid, branch, new_branch, path(branch), path(new_branch)))
        for name in heads:
            number = line_branch_no(branch, name)
            if number is not None:
                new_line = line_branch_name(new_branch, number)
                plans.append(_BranchMove(old_gid, name, new_line, path(name), path(new_line)))
    return base, plans


def _git(base: Path, args: list[str]):
    from flowgate.infra.git.command import _run_git
    return _run_git(args, cwd=base)


def _ref_exists(base: Path, ref: str) -> bool:
    return _git(base, ["show-ref", "--verify", "--quiet", ref]).returncode == 0


class _Refs:
    """The local and origin branch refs of ``base``, read with one ``git for-each-ref``.

    One Git process per check instead of up to three ``show-ref`` per group (each Git call
    costs 0.5-0.7 s on stg, held under the module's Flow locks). Falls back to ``show-ref`` per ref
    when the listing fails.
    """

    def __init__(self, base: Path):
        self._base = base
        proc = _git(base, ["for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes/origin"])
        self._names = ({line.strip() for line in (proc.stdout or "").splitlines() if line.strip()}
                       if proc.returncode == 0 else None)

    def __contains__(self, ref: str) -> bool:
        if self._names is None:
            return _ref_exists(self._base, ref)
        return ref in self._names

    def heads(self) -> list[str]:
        """The local branch names, sorted ([] when the listing failed)."""
        return sorted(n[len("refs/heads/"):] for n in self._names or () if n.startswith("refs/heads/"))


def _check_git(base: Optional[Path], plans: list[_BranchMove]) -> None:
    if not plans:
        return
    blocked = []
    refs = _Refs(base) if base is not None and base.is_dir() else None
    for plan in plans:
        if refs is not None:
            if f"refs/heads/{plan.new_branch}" in refs:
                blocked.append({"branch": plan.new_branch, "where": "local"})
            # A remote branch of that name would be adopted by the next provisioning
            # (worktree add --track -b {branch} origin/{branch}): the new group would start from the
            # old group's history.
            if f"refs/remotes/origin/{plan.new_branch}" in refs:
                blocked.append({"branch": plan.new_branch, "where": "origin"})
        if plan.new_path is not None and plan.new_path.exists():
            blocked.append({"branch": plan.new_branch, "where": "worktree", "path": str(plan.new_path)})
    if blocked:
        names = ", ".join(sorted({b["branch"] for b in blocked}))
        raise ModuleRenameRefused(
            "module_rename_branch_exists",
            f"Git branch or worktree already exists: {names}. Remove it first.",
            details={"branches": blocked})


def _apply_git(base: Optional[Path], plans: list[_BranchMove]) -> None:
    """Move each worktree, then rename its branch (git updates the worktree HEAD). Raises on failure."""
    if base is None or not base.is_dir() or not plans:
        return
    # Read once: each plan renames only its own old branch, so the listing stays valid for the rest.
    refs = _Refs(base)
    for plan in plans:
        if _has_worktree(plan):
            plan.new_path.parent.mkdir(parents=True, exist_ok=True)
            proc = _git(base, ["worktree", "move", str(plan.old_path), str(plan.new_path)])
            if proc.returncode != 0:
                raise ModuleRenameRefused(
                    "module_rename_git_failed",
                    f"git worktree move failed for {plan.old_branch}: {(proc.stderr or '').strip()[:300]}",
                    status=500, details={"branch": plan.old_branch})
            plan.moved_worktree = True
        if f"refs/heads/{plan.old_branch}" in refs:
            proc = _git(base, ["branch", "-m", plan.old_branch, plan.new_branch])
            if proc.returncode != 0:
                raise ModuleRenameRefused(
                    "module_rename_git_failed",
                    f"git branch rename failed for {plan.old_branch}: {(proc.stderr or '').strip()[:300]}",
                    status=500, details={"branch": plan.old_branch})
            plan.renamed_branch = True
            # The upstream still names the old remote branch; the next push names the new one.
            _git(base, ["branch", "--unset-upstream", plan.new_branch])


def _revert_git(base: Optional[Path], plans: list[_BranchMove]) -> None:
    if base is None:
        return
    for plan in reversed(plans):
        try:
            if plan.renamed_branch:
                _git(base, ["branch", "-m", plan.new_branch, plan.old_branch])
            if plan.moved_worktree:
                _git(base, ["worktree", "move", str(plan.new_path), str(plan.old_path)])
        except Exception:  # noqa: BLE001 — best effort; logged for the operator
            _log.error("module rename: git revert failed for %s", plan.group_id, exc_info=True)


# ── limits ────────────────────────────────────────────────────────────────

from flowgate.shared import fixed_tuning as _fixed_tuning  # noqa: E402 -- both limits are fixed in code

MAX_DOCUMENTS_ENV = "FLOWGATE_MODULE_RENAME_MAX_DOCUMENTS"
# v01: 6,049 documents took about 3 minutes under the global path lock; 2,000 stays under about a minute even
# without the foreign key indexes of migration 194. To be adjusted after the test server measurement.
MAX_DOCUMENTS_DEFAULT = 2000
LOCK_WAIT_ENV = "FLOWGATE_MODULE_RENAME_LOCK_WAIT_SEC"
# For all the locks together, not per lock: write_gate.module_rename sets one deadline before the first lock and
# each acquire waits only for what is left of it. Every other writer waits FLOW_LOCK_WAIT_SEC (30 s) for a Flow lock
# the rename already holds; a rename still waiting for its next locks (per-lock waits add up: 9 x 4.9 s = 44 s)
# would make those writers time out (500) while it waits. 5 s covers ordinary guarded writes (milliseconds to a few
# seconds); locks not all free by then mean work is running there (busy).
LOCK_WAIT_SEC_DEFAULT = 5.0


def max_documents() -> int:
    """The largest module (in documents) an identifier change accepts; 0 or less means no limit."""
    try:
        return int(str(_fixed_tuning.override(MAX_DOCUMENTS_ENV) or MAX_DOCUMENTS_DEFAULT).strip())
    except (TypeError, ValueError):
        return MAX_DOCUMENTS_DEFAULT


def lock_wait_sec() -> float:
    """Seconds the rename waits for its Flow / document locks, all together, before it gives up (409 busy)."""
    try:
        value = float(str(_fixed_tuning.override(LOCK_WAIT_ENV) or LOCK_WAIT_SEC_DEFAULT).strip())
    except (TypeError, ValueError):
        return LOCK_WAIT_SEC_DEFAULT
    return value if value > 0 else LOCK_WAIT_SEC_DEFAULT


def _refuse_too_large(docs: list[dict], group_ids: list[str]) -> None:
    limit = max_documents()
    if limit > 0 and len(docs) > limit:
        raise ModuleRenameRefused(
            "module_rename_too_large",
            f"This group set has {len(docs)} documents in {len(group_ids)} groups. An identifier change is limited "
            f"to {limit} documents because it holds the server's document writes while it runs.",
            details={"documents": len(docs), "groups": len(group_ids), "limit": limit})


def _lock_busy(exc: Exception, docs: list[dict]) -> ModuleRenameRefused:
    """A lock not acquired in time (``FlowLockTimeout``) as the refusal the route answers with 409."""
    key = exc.key or (exc.args[0] if exc.args else "")
    wait = exc.wait_sec
    if exc.kind == "document":
        doc = next((d for d in docs if d.get("doc_id") == key), None) or {}
        entry = {"group_id": doc.get("group_id"), "doc_id": key, "reason": "document_lock_timeout"}
    else:
        entry = {"group_id": key, "reason": "flow_lock_timeout"}
    if wait is not None:
        entry["wait_sec"] = wait
    waited = f" within {wait:g}s" if isinstance(wait, (int, float)) else ""
    return ModuleRenameRefused(
        "module_rename_busy",
        f"{key} is being written right now (its lock was not free{waited}). Try again in a moment.",
        status=409, details={"busy": [entry]})


_SUMMARY_ITEMS = 5
_SUMMARY_CHARS = 500


def _details_summary(details: Optional[dict]) -> str:
    """The refusal details for one log line: long lists cut to their first items, the text capped."""
    if not details:
        return "{}"
    short = {}
    for key, value in details.items():
        if isinstance(value, list) and len(value) > _SUMMARY_ITEMS:
            short[key] = value[:_SUMMARY_ITEMS]
            short[f"{key}_total"] = len(value)
        else:
            short[key] = value
    try:
        text = json.dumps(short, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        text = repr(short)
    if len(text) > _SUMMARY_CHARS:
        text = f"{text[:_SUMMARY_CHARS]}...(+{len(text) - _SUMMARY_CHARS} chars)"
    return text


def _elapsed_ms(started: float) -> int:
    return int(round((time.perf_counter() - started) * 1000))


# ── the operation ──────────────────────────────────────────────────────────────────────────────

def rename_module(project_id: str, old: str, new: str, actor: Optional[str] = None) -> dict:
    """Rename module ``old`` of ``project_id`` to ``new``. Returns ``{"groups": {old_id: new_id}, ...}``.

    Every outcome reaches ``logs/default.log``: a refusal (``ModuleRenameRefused``) as a warning with its code
    and details, any other failure as an exception record (re-raised, the rollback unchanged), a success as an
    info line with its duration and document count."""
    started = time.perf_counter()
    try:
        return _rename_module(project_id, old, new, actor, started)
    except ModuleRenameRefused as exc:
        _log.warning("module rename refused %s: %s -> %s by %s: %s %s", project_id, (old or "").strip(), new, actor,
                     exc.code, _details_summary(exc.details))
        raise
    except Exception:
        _log.exception("module rename failed %s: %s -> %s by %s after %d ms (rolled back)", project_id,
                       (old or "").strip(), new, actor, _elapsed_ms(started))
        raise


def _rename_module(project_id: str, old: str, new: str, actor: Optional[str], started: float) -> dict:
    from flowgate.workspace.project.repository.module_identifiers import validate_identifier_format, ModuleIdentifierError
    from flowgate.flow.graph.ports import card_document_ports
    from flowgate.flow.graph.engine.errors import FlowLockTimeout
    from flowgate.infra.storage import paths as storage_paths

    store = get_store()
    old = (old or "").strip()
    try:
        new = validate_identifier_format(new)
    except ModuleIdentifierError as exc:
        raise ModuleRenameRefused(exc.code, exc.message, exc.status) from exc
    if old in ("", "none", "__ALL__"):
        raise ModuleRenameRefused("module_identifier_reserved", "The 'All' group's identifier cannot be changed.", 422)
    if new == old:
        return {"groups": {}, "tables": {}, "files": 0, "branches": []}
    _refuse_taken(store, project_id, new)

    groups = store._fetch_all(
        sa.select(tables.groups).where(_g.project_id == project_id, _g.module == old).order_by(_g.group_id))
    group_ids = [g["group_id"] for g in groups]
    in_groups = _d.group_id.in_(group_ids) if group_ids else sa.null()
    docs = store._fetch_all(
        sa.select(tables.documents).where(_d.project_id == project_id, sa.or_(_d.module == old, in_groups)))
    # Before any lock: too large is refused first — waiting for running work to end would
    # not help it — and without touching a Flow lock or the path namespace.
    _refuse_too_large(docs, group_ids)
    _refuse_busy(busy_reasons(project_id, group_ids))

    base, branch_plans = _git_plan(project_id, KeyRewriter(project_id, old, new, ""), groups)
    from flowgate.infra.git.branch_namespace import is_fg_branch
    # An fg/ name has no project id: another project may hold the same name, so it is rewritten only in this
    # project's rows (the older names carry the project id).
    exact = {p.old_branch: p.new_branch for p in branch_plans if not is_fg_branch(p.old_branch)}
    owned = {p.old_branch: p.new_branch for p in branch_plans if is_fg_branch(p.old_branch)}
    rw = KeyRewriter(project_id, old, new, storage_paths.project_dir_name(project_id), exact, owned)
    renamed = {gid: rw.text(gid) for gid in group_ids}

    def body() -> dict:
        # Inside every Flow guard of the module, one transaction, the path namespace held.
        _refuse_taken(store, project_id, new)
        _refuse_busy(busy_reasons(project_id, group_ids))
        _check_git(base, branch_plans)
        moves = _plan_trees(project_id, rw, group_ids)
        attempts = _plan_attempts(project_id, rw, group_ids)
        occupied = [str(m.new) for m in moves if m.new.exists() or m.new.is_symlink()]
        occupied += [str(a.target) for a in attempts if a.target is not None and os.path.lexists(a.target)]
        if occupied:
            raise ModuleRenameRefused(
                "module_rename_path_exists",
                f"'{occupied[0]}' already exists; the new identifier would overwrite it.",
                details={"paths": occupied})
        written: list[Path] = []  # only paths this call created (checked free just above)
        connection.after_rollback(lambda: [_remove_tree(p) for p in reversed(written)])
        for move in moves:
            written.append(move.new)
            _copy_rewritten(move, rw)
        markers: list[tuple[Path, str]] = []
        connection.after_rollback(lambda: _restore_texts(markers))
        _rewrite_attempt_markers(attempts, rw, branch_plans if base is not None and base.is_dir() else [], markers)
        changed_keys = defer_foreign_keys(store)
        try:
            result = rewrite_database(store, rw)
        finally:
            restore_foreign_keys(store)
        reset_foreign_keys(store, changed_keys)
        connection.after_rollback(lambda: _revert_git(base, branch_plans))
        _apply_git(base, branch_plans)
        attempt_moves = _attempt_moves(base, attempts)
        # after the Git revert's registration, so a rollback moves the attempts back first.
        connection.after_rollback(lambda: [m.revert() for m in reversed(attempt_moves)])
        _move_attempts(attempt_moves)
        connection.after_commit(lambda: [m.drop_emptied() for m in attempt_moves])
        connection.after_commit(lambda: [_remove_old(m) for m in moves])
        connection.after_commit(lambda: _forget_caches(project_id, group_ids))
        return {"groups": renamed, "tables": result["tables"], "files": len(moves),
                "branches": [{"from": p.old_branch, "to": p.new_branch} for p in branch_plans]}

    try:
        result = card_document_ports.write_gate("module_rename", group_ids, docs, body, lock_wait_sec=lock_wait_sec())
    except FlowLockTimeout as exc:
        # Nothing was written (no transaction was open yet) and the locks taken are released by the gate.
        raise _lock_busy(exc, docs) from exc
    _log.info("module rename %s: %s -> %s by %s (%d groups, %d documents, %d tables, %d ms)", project_id, old, new,
              actor, len(group_ids), len(docs), len(result.get("tables") or {}), _elapsed_ms(started))
    return result


def _refuse_taken(store, project_id: str, new: str) -> None:
    """409 ``module_identifier_taken`` naming the holder (and whether it is archived).

    An archived group keeps holding its identifier (its documents' ids carry it); the message says the
    holder is archived — the default tree hides it — and how to free the identifier: change that group's
    identifier first. The code stays the same for clients; ``details.holder.archived`` carries the state."""
    holder = module_in_use(store, project_id, new)
    if holder:
        title = holder.get("title") or new
        if holder.get("archived"):
            message = (f"Identifier '{new}' is used by the archived group '{title}'. "
                       "Change that group's identifier first to free it.")
        else:
            message = f"Identifier '{new}' is used by the group '{title}'."
        raise ModuleRenameRefused("module_identifier_taken", message, details={"holder": holder})


def _forget_caches(project_id: str, group_ids: list[str]) -> None:
    try:
        from flowgate.delivery.gate.merge.finalize.target import invalidate_check_targets
        for gid in group_ids:
            invalidate_check_targets(project_id, gid)
    except Exception:  # noqa: BLE001 — a cache miss later is harmless
        _log.debug("module rename: cache invalidation skipped", exc_info=True)


