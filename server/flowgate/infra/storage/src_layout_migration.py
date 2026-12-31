"""Move the source folders of the old layout to the ``src_root`` layout, once at server start.

Old layout: ``{storage}/src/<project>/<branch name>`` (the base clone, the Flow/line worktrees
of that clone and the folders of projects without Git integration). New layout: whatever
``infra.storage.paths.src_root(project, branch)`` returns. The rule is never written here: the
new path of a branch is ``src_root`` under the storage root being migrated, the old path is
built here from the branch name.

One project, Git-integrated (a clone with a ``.git`` directory somewhere under ``src/<project>``):

1. read the worktrees and their branches from the base clone (``git worktree list --porcelain``);
2. move the base clone to ``src_root(project, base branch)``;
3. move every worktree under ``src/<project>`` to ``src_root(project, its branch)``;
4. ``git worktree repair <new paths>`` in the base clone, then check that
   ``git worktree list`` names the new paths;
5. remove the old folders left empty (``fg/flow/...``); a folder that is not empty stays and is
   logged.

The old merge folders (``{storage}/git_merge_targets/...``) are not moved: after step 5 they are
detached with ``git worktree remove --force`` and what is left of ``{storage}/git_merge_targets``
is removed -- only once the merge-folder rule no longer puts them there (``merge_folders_moved``),
only when no project of that storage root failed, and never a folder git still knows.

A project without ``.git`` moves each folder right under ``src/<project>`` as a branch folder;
the first folders of the new layout (``layout_dirs``) are not branch folders.
A Flow's ``attempts`` folder (card attempt worktrees) is not moved or counted, also when a tree
in it has a branch checked out; its links are still repaired when the base clone moves.
Detached worktrees and folders git does not know stay where they are (logged). A project that
fails stops at that point with an error log; the other projects and the server start go on.
Everything is decided from the folders as they are, so a second run (or a run after an
interrupted one) only does what is left.

Stored absolute paths: rows that may still run after the restart (``command_runs.cwd``,
``agent_jobs.cwd``, ``tr_self_check_runs.resolved_executable_path`` of non-terminal rows) and
the TR2 approval backup manifests (``source_root``) are rewritten from the old to the new path.
The (old, new) pairs are written to ``{storage}/src_layout_migration.json`` before a folder
moves and leave it only once every rewrite went through, so a start after a stop (or after a
failed rewrite) rewrites them again.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional

from flowgate.infra.storage.readonly_dirs import allow_owner

_log = logging.getLogger(__name__)

SRC_DIR = "src"
MERGE_TARGETS_DIR = "git_merge_targets"        # where the merge-folder rule used to put merge folders
TR2_BACKUPS_DIR = "tr2_approval_backups"       # tr2.approval_service._backup_root
JOURNAL_FILE = "src_layout_migration.json"     # moves whose stored paths are not rewritten yet
MERGE_PROBE_PROJECT = "src-layout-migration-probe"
SCAN_DEPTH = 8                                 # deepest branch folder looked for under src/<project>

# (table, key columns, path column, statuses of rows that may still run)
_PATH_COLUMNS = (
    ("command_runs", ("run_id",), "cwd", ("queued", "running")),
    ("agent_jobs", ("job_id", "attempt_id"), "cwd", ("NEW", "CLAIMED", "STARTED")),
    ("tr_self_check_runs", ("self_check_run_id",), "resolved_executable_path",
     ("queued", "pending", "running")),
)


Rule = Callable[[str, str], Path]      # src_root(project_name, branch)


class MigrationError(Exception):
    """The current project cannot go on; logged, the next project is migrated."""


@dataclass
class ProjectResult:
    storage: str
    project: str
    status: str = "unchanged"                  # unchanged | moved | failed
    moved: list = field(default_factory=list)  # [(old, new)]
    left: list = field(default_factory=list)   # folders left in place (logged)
    error: Optional[str] = None


@dataclass
class _Worktree:
    path: Path
    branch: Optional[str] = None


# ── paths ────────────────────────────────────────────────────────────────────

def _norm(path) -> str:
    return os.path.normcase(str(Path(path).resolve(strict=False)))


def _same(a, b) -> bool:
    return _norm(a) == _norm(b)


def _inside(child, parent) -> bool:
    """``child`` is strictly below ``parent``."""
    return _norm(child).startswith(_norm(parent).rstrip(os.sep) + os.sep)


def old_path(storage: Path, project: str, branch: str) -> Path:
    """``{storage}/src/<project>/<branch name>`` -- the layout this module moves away from."""
    return storage / SRC_DIR / project / Path(*branch.split("/"))


def new_path(storage: Path, project: str, branch: str, rule: Optional[Rule] = None) -> Path:
    """``src_root(project, branch)`` placed under ``storage`` (a project storage root keeps its folders).

    ``rule`` stands in for ``src_root`` (tests); the server always uses ``src_root``."""
    from flowgate.infra.storage import paths

    target = (rule or paths.src_root)(project, branch)
    system_src = paths.get_storage_root() / SRC_DIR
    try:
        rel = Path(target).relative_to(system_src)
    except ValueError:
        raise MigrationError(f"src_root({project!r}, {branch!r}) = {target} is not under {system_src}")
    if not rel.parts or rel.parts[0] != project or len(rel.parts) < 2:
        raise MigrationError(f"src_root({project!r}, {branch!r}) = {target} is not under src/{project}")
    return storage / SRC_DIR / rel


def layout_dirs(storage: Path, project: str, rule: Optional[Rule] = None) -> set:
    """First folders under ``src/<project>`` that the new layout puts branch folders in.

    Asked from ``src_root`` with one branch name of every kind the server makes (a plain branch,
    a Flow and its line, a Flow and line of the names used before ``fg/``); a folder named so
    right under ``src/<project>`` is part of the new layout, not a branch folder."""
    names = ["main"]
    try:
        from flowgate.infra.git.worktree import service as worktrees

        for flow in (worktrees.worktree_branch_name(project, "module", "group.0001"),
                     worktrees.legacy_worktree_branch_name(project, "module", "group.0001")):
            names += [flow, worktrees.line_branch_name(flow, 2)]
    except Exception:
        _log.warning("src layout migration: Flow branch names could not be made", exc_info=True)
    project_src = storage / SRC_DIR / project
    found = set()
    for name in names:
        try:
            rel = new_path(storage, project, name, rule).relative_to(project_src)
        except (MigrationError, ValueError):
            continue
        if len(rel.parts) > 1:
            found.add(rel.parts[0])
    return found


# ── git ──────────────────────────────────────────────────────────────────────

def _git(cwd: Path, args: list):
    from flowgate.infra.git.command import _run_git

    return _run_git([str(a) for a in args], cwd=cwd)


def _git_ok(cwd: Path, args: list) -> str:
    proc = _git(cwd, args)
    if proc.returncode != 0:
        lines = [line.strip() for line in (proc.stderr or "").splitlines() if line.strip()]
        raise MigrationError(f"git {' '.join(str(a) for a in args[:2])} failed in {cwd}: "
                             f"{lines[-1][:300] if lines else proc.returncode}")
    return proc.stdout or ""


def _worktrees(base: Path) -> list:
    """``git worktree list --porcelain`` of ``base``; the first entry is the base checkout itself."""
    items: list = []
    for line in _git_ok(base, ["worktree", "list", "--porcelain"]).splitlines():
        if line.startswith("worktree "):
            items.append(_Worktree(Path(line[len("worktree "):])))
        elif items and line.startswith("branch refs/heads/"):
            items[-1].branch = line[len("branch refs/heads/"):]
    if not items:
        raise MigrationError(f"git worktree list returned nothing in {base}")
    return items


def _gitdir_of(path: Path) -> Optional[Path]:
    """The gitdir ``path/.git`` (a file) names, or None."""
    try:
        text = (path / ".git").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text.startswith("gitdir:"):
        return None
    gitdir = Path(text[len("gitdir:"):].strip())
    return gitdir if gitdir.is_absolute() else path / gitdir


def _link_ok(base: Path, path: Path) -> bool:
    """``path/.git`` names a gitdir of ``base`` that names ``path`` back."""
    try:
        gitdir = _gitdir_of(path)
        if gitdir is None or not _inside(gitdir, base / ".git") or not gitdir.is_dir():
            return False
        back = Path((gitdir / "gitdir").read_text(encoding="utf-8").strip())
        return _same(back.parent, path)
    except OSError:
        return False


def _known_to_git(path: Path) -> bool:
    """``path`` is a clone, or a worktree whose gitdir is still there (not detached by git)."""
    git = path / ".git"
    if git.is_dir():
        return True
    if not git.exists():
        return False
    gitdir = _gitdir_of(path)
    return gitdir is None or gitdir.is_dir()      # an unreadable link is kept, not guessed


# ── filesystem ───────────────────────────────────────────────────────────────

def _move(src: Path, dst: Path) -> None:
    if dst.exists():
        if dst.is_dir() and not any(dst.iterdir()):
            dst.rmdir()
        else:
            raise MigrationError(f"cannot move {src}: {dst} already exists")
    dst.parent.mkdir(parents=True, exist_ok=True)
    os.rename(src, dst)
    _log.info("src layout migration: moved %s -> %s", src, dst)


def _remove_empty_parents(start: Path, stop: Path, result: ProjectResult) -> None:
    """Remove ``start`` and its parents below ``stop`` while they are empty."""
    current = start
    while _inside(current, stop):
        if not current.is_dir():
            current = current.parent
            continue
        if any(current.iterdir()):
            if not any(_same(current, p) for p in result.left):
                result.left.append(current)
                _log.info("src layout migration: %s is not empty, left in place", current)
            return
        current.rmdir()
        current = current.parent


def _scan(project_dir: Path) -> tuple:
    """(clones, linked): folders under ``project_dir`` whose ``.git`` is a directory / a file.
    A Flow's ``attempts`` folder is not looked into."""
    from flowgate.infra.storage.attempt_dirs import in_flow_attempts

    clones, linked = [], []
    stack = [(project_dir, 0)]
    while stack:
        current, depth = stack.pop()
        if depth >= SCAN_DEPTH:
            continue
        try:
            children = sorted(current.iterdir())
        except OSError:
            continue
        for child in children:
            if not child.is_dir() or child.is_symlink() or in_flow_attempts(project_dir, child):
                continue
            git = child / ".git"
            if git.is_dir():
                clones.append(child)
            elif git.exists():
                linked.append(child)
            else:
                stack.append((child, depth + 1))
    return clones, linked


def _on_rm_error(func, path, exc_info):
    if os.name != "nt":
        raise exc_info[1]
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _write_json(path: Path, data) -> None:
    tmp = path.with_name(path.name + ".migrating")
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(data, ensure_ascii=False))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


# ── journal of moves (decisions 7, 10) ───────────────────────────────────────

class Journal:
    """(old, new) pairs of ``storage`` whose stored absolute paths are not rewritten yet.

    A pair is added before its folder moves and dropped only after the DB rows and the
    manifests were rewritten with it."""

    def __init__(self, storage: Path):
        self.path = Path(storage) / JOURNAL_FILE

    def pairs(self) -> list:
        if not self.path.exists():
            return []
        data = json.loads(self.path.read_text(encoding="utf-8"))
        moves = data.get("moves") if isinstance(data, dict) else None
        if not isinstance(moves, list):
            raise MigrationError(f"{self.path} is not a move journal")
        return [(str(m["old"]), str(m["new"])) for m in moves]

    def add(self, moves: Iterable) -> None:
        pairs = self.pairs()
        for old, new in moves:
            pair = (str(old), str(new))
            if pair not in pairs:
                pairs.append(pair)
        _write_json(self.path, {"moves": [{"old": old, "new": new} for old, new in pairs]})

    def drop(self, done: Iterable) -> None:
        done = {(str(old), str(new)) for old, new in done}
        pairs = [pair for pair in self.pairs() if pair not in done]
        if pairs:
            _write_json(self.path, {"moves": [{"old": old, "new": new} for old, new in pairs]})
        elif self.path.exists():
            self.path.unlink()


# ── merge folders (decision 6) ───────────────────────────────────────────────

def merge_folders_moved(target=None) -> bool:
    """True when the merge-folder rule no longer places folders under ``{storage}/git_merge_targets``.

    The merge module that puts merge folders under ``src_root`` has ``merge_tree_dir`` and no
    ``workspace_dir``; the one before it has ``workspace_dir`` (asked where a folder would go).
    Until the rule moved, a merge would make the old folder again and every start would remove
    it, so the old merge folders are left alone (logged). ``target`` stands in for the merge
    module (tests); the server reads ``delivery.gate.merge.finalize.target``."""
    try:
        from flowgate.infra.storage import paths

        if target is None:
            from flowgate.delivery.gate.merge.finalize import target
        workspace_dir = getattr(target, "workspace_dir", None)
        if workspace_dir is None:
            if callable(getattr(target, "merge_tree_dir", None)):
                return True
            _log.warning("src layout migration: the merge module has neither workspace_dir nor "
                         "merge_tree_dir; old merge folders are kept")
            return False
        probe = workspace_dir(MERGE_PROBE_PROJECT, "main")
        return not _inside(probe, paths.get_storage_root() / MERGE_TARGETS_DIR)
    except Exception:
        _log.warning("src layout migration: merge folder rule could not be read; "
                     "old merge folders are kept", exc_info=True)
        return False


def _remove_merge_worktrees(base: Path, storage: Path, worktrees: list) -> None:
    root = storage / MERGE_TARGETS_DIR
    for wt in worktrees:
        if not _inside(wt.path, root) or not wt.path.exists():
            continue
        _git_ok(base, ["worktree", "remove", "--force", "--force", wt.path])
        _log.info("src layout migration: removed old merge folder %s", wt.path)


def _prune_merge_folder(folder: Path, kept: list) -> bool:
    """Remove ``folder`` except the worktrees git still knows; True when it is gone."""
    allow_owner(folder)         # first: a folder closed to its owner does not even tell whether git knows it
    if _known_to_git(folder):
        kept.append(folder)
        return False
    gone = True
    for child in sorted(folder.iterdir()):
        if child.is_dir() and not child.is_symlink():
            gone = _prune_merge_folder(child, kept) and gone
        else:
            child.unlink()
    if gone:
        try:
            folder.rmdir()
        except OSError:
            shutil.rmtree(folder, onerror=_on_rm_error)
    return gone


def _remove_merge_root(storage: Path) -> None:
    root = storage / MERGE_TARGETS_DIR
    if not root.is_dir():
        return
    kept: list = []
    try:
        if _prune_merge_folder(root, kept):
            _log.info("src layout migration: removed %s", root)
        for folder in kept:
            _log.warning("src layout migration: %s is still a worktree, left in place", folder)
    except OSError:
        _log.error("src layout migration: could not remove %s", root, exc_info=True)


# ── one project ──────────────────────────────────────────────────────────────

def _check_plan(moves: list, finals: list) -> None:
    for _src, dst in moves:
        for src, _ in moves:
            if _same(dst, src) or _inside(dst, src):
                raise MigrationError(f"new path {dst} is inside the folder {src} that moves")
    for a in finals:
        for b in finals:
            if a is not b and (_same(a, b) or _inside(a, b)):
                raise MigrationError(f"new path {a} collides with {b}")


def _migrate_git_project(storage: Path, project: str, project_dir: Path, base: Path,
                         remove_merge: bool, result: ProjectResult, rule: Optional[Rule],
                         journal: Journal) -> None:
    from flowgate.infra.storage.attempt_dirs import in_flow_attempts

    worktrees = _worktrees(base)                                   # 1
    main, linked = worktrees[0], worktrees[1:]
    if not main.branch:
        raise MigrationError(f"base checkout {base} is not on a branch")
    base_target = new_path(storage, project, main.branch, rule)
    if not (_same(base, base_target) or _same(base, old_path(storage, project, main.branch))):
        raise MigrationError(f"{base} is neither the old nor the new folder of branch {main.branch}")

    moves, finals, repair = [], [base_target], False
    if not _same(base, base_target):
        moves.append((base, base_target))
    registered = {_norm(base), _norm(base_target)}
    old_folders = [old_path(storage, project, main.branch)]
    for wt in linked:
        registered.add(_norm(wt.path))
        if not _inside(wt.path, project_dir) or in_flow_attempts(project_dir, wt.path):
            continue                        # an attempt stays where it was made, whatever it has checked out
        if not wt.branch:
            result.left.append(wt.path)
            _log.warning("src layout migration: %s is a detached worktree, left in place", wt.path)
            continue
        old_folders.append(old_path(storage, project, wt.branch))
        target = new_path(storage, project, wt.branch, rule)
        registered.add(_norm(target))
        if _same(wt.path, target):
            finals.append(target)
            continue
        old_there, new_there = wt.path.is_dir(), target.exists()
        if old_there and new_there:
            raise MigrationError(f"both {wt.path} and {target} exist")
        if old_there:
            moves.append((wt.path, target))
            finals.append(target)
        elif new_there:                     # moved by an interrupted run, not repaired yet
            finals.append(target)
            repair = True
        else:
            _log.warning("src layout migration: worktree %s of %s is missing", wt.path, wt.branch)

    _, found_linked = _scan(project_dir)
    for path in found_linked:
        if _norm(path) not in registered:
            result.left.append(path)
            _log.warning("src layout migration: %s is not a worktree of %s, left in place", path, base)

    _check_plan(moves, finals)
    if moves:
        journal.add(moves)                  # before the first rename: a stop leaves the pairs behind
    for src, dst in moves:                                         # 2, 3
        _move(src, dst)
        result.moved.append((src, dst))
    base = base_target

    # 4: every linked worktree of the clone that is on disk, wherever it is (a moved clone
    # breaks the links of all of them); git is asked only when something moved or a link is off.
    expected = {_norm(t): t for t in finals[1:]}
    repair_paths = []
    for wt in _worktrees(base)[1:]:
        final = next((dst for src, dst in moves if _same(src, wt.path)), wt.path)
        expected.pop(_norm(final), None)
        if final.exists():
            repair_paths.append(final)
            if moves or not _same(final, wt.path) or not _link_ok(base, final):
                repair = True
    for target in expected.values():        # registered under an old path that is gone already
        repair_paths.append(target)
        repair = True
    if repair and repair_paths:
        _git_ok(base, ["worktree", "repair", *repair_paths])
        result.status = "moved"
    listed = {_norm(wt.path) for wt in _worktrees(base)}
    lost = [str(p) for p in finals[1:] if _norm(p) not in listed]
    if lost:
        raise MigrationError(f"git worktree list does not name {', '.join(lost)}")
    if moves:
        result.status = "moved"

    # 5: the old folders that moved now, and those an interrupted run moved before
    for folder in [src for src, _dst in moves] + [f for f in old_folders if not f.exists()]:
        _remove_empty_parents(folder.parent, project_dir, result)
    if remove_merge:                                               # decision 6, links repaired above
        _remove_merge_worktrees(base, storage, _worktrees(base)[1:])


def _migrate_plain_project(storage: Path, project: str, project_dir: Path,
                           result: ProjectResult, rule: Optional[Rule], journal: Journal) -> None:
    layout = layout_dirs(storage, project, rule)
    moves = []
    for child in sorted(project_dir.iterdir()):
        if not child.is_dir() or child.is_symlink():
            continue
        if child.name in layout:
            continue                        # a first folder of the new layout (branches/, flows/)
        target = new_path(storage, project, child.name, rule)
        if _same(child, target) or _inside(target, child):   # already new, or a folder of the new layout
            continue
        moves.append((child, target))
    _check_plan(moves, [dst for _, dst in moves])
    if moves:
        journal.add(moves)
    for src, dst in moves:
        _move(src, dst)
        result.moved.append((src, dst))
        result.status = "moved"


def migrate_project(storage: Path, project_dir: Path, *, remove_merge: bool,
                    rule: Optional[Rule] = None, journal: Optional[Journal] = None) -> ProjectResult:
    project = project_dir.name
    result = ProjectResult(str(storage), project)
    journal = journal or Journal(storage)
    try:
        clones, linked = _scan(project_dir)
        if not clones and not linked:
            _migrate_plain_project(storage, project, project_dir, result, rule, journal)
        elif len(clones) != 1:
            raise MigrationError(f"expected one base clone under {project_dir}, found "
                                 f"{[str(c) for c in clones] or 'none'}")
        else:
            _migrate_git_project(storage, project, project_dir, clones[0], remove_merge, result, rule,
                                 journal)
    except Exception as exc:  # noqa: BLE001 -- the project stops here; the next one goes on
        result.status = "failed"
        result.error = str(exc)
        _log.error("src layout migration: project %s in %s stopped: %s", project, storage, exc,
                   exc_info=not isinstance(exc, MigrationError))
    return result


def migrate_storage_root(storage: Path, *, remove_merge: bool, rule: Optional[Rule] = None) -> list:
    """Migrate every ``src/<project>`` of one storage root; remove its old merge folders.

    The old merge folders stay when a project of this storage root failed: its merge worktrees
    may still be registered (decision 9)."""
    results = []
    src = storage / SRC_DIR
    journal = Journal(storage)
    if src.is_dir():
        for project_dir in sorted(src.iterdir()):
            if project_dir.is_dir() and not project_dir.is_symlink():
                results.append(migrate_project(storage, project_dir, remove_merge=remove_merge, rule=rule,
                                               journal=journal))
    merge_root = storage / MERGE_TARGETS_DIR
    failed = [r.project for r in results if r.status == "failed"]
    if remove_merge and not failed:
        _remove_merge_root(storage)
    elif merge_root.exists():
        _log.info("src layout migration: %s kept (%s)", merge_root,
                  f"projects {', '.join(failed)} stopped" if failed else "merge folders still use it")
    return results


# ── stored absolute paths (decision 10) ──────────────────────────────────────

def _rewrite(value, mapping: list) -> Optional[str]:
    """``value`` with its old-path prefix replaced, or None when it names no moved folder."""
    if not value:
        return None
    raw = os.path.normpath(str(value))
    for candidate in (raw, str(Path(raw).resolve(strict=False))):
        norm = os.path.normcase(candidate)
        for old, new in mapping:
            if norm == old or norm.startswith(old + os.sep):
                return str(new) + candidate[len(old):]
    return None


def _mapping(pairs: Iterable) -> list:
    """(old prefix as written and as resolved, new path), longest prefix first."""
    mapping = []
    for old, new in pairs:
        for key in {os.path.normcase(os.path.normpath(str(old))), _norm(old)}:
            mapping.append((key, Path(new)))
    mapping.sort(key=lambda pair: len(pair[0]), reverse=True)    # longest prefix first
    return mapping


def rewrite_db_paths(mapping: list) -> tuple:
    """(every table rewritten, rows changed)."""
    if not mapping:
        return True, 0
    from flowgate.infra.db.connection import get_store

    store, changed, ok = get_store(), 0, True
    for table, keys, column, statuses in _PATH_COLUMNS:
        marks = ", ".join("?" for _ in statuses)
        try:
            rows = store._fetch_all(
                f"SELECT {', '.join(keys)}, {column} FROM {table} WHERE status IN ({marks})",
                list(statuses))
            for row in rows or []:
                new_value = _rewrite(row.get(column), mapping)
                if new_value is None:
                    continue
                where = " AND ".join(f"{key} = ?" for key in keys)
                store._execute(f"UPDATE {table} SET {column} = ? WHERE {where} AND {column} = ?",
                               [new_value, *[row[key] for key in keys], row[column]])
                changed += 1
        except Exception:
            ok = False
            _log.error("src layout migration: stored paths of %s.%s were not rewritten", table, column,
                       exc_info=True)
    return ok, changed


def rewrite_manifest_paths(storage: Path, mapping: list) -> tuple:
    """``source_root`` of the TR2 approval backup manifests under ``storage``: (all rewritten, changed)."""
    root = storage / TR2_BACKUPS_DIR
    if not mapping or not root.is_dir():
        return True, 0
    changed, ok = 0, True
    for manifest in sorted(root.glob("*/*/*/manifest.json")):
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            new_value = _rewrite(data.get("source_root"), mapping) if isinstance(data, dict) else None
            if new_value is None:
                continue
            data["source_root"] = new_value
            _write_json(manifest, data)
            changed += 1
        except Exception:
            ok = False
            _log.error("src layout migration: %s was not rewritten", manifest, exc_info=True)
    return ok, changed


def rewrite_stored_paths(storages: list) -> dict:
    """Rewrite the stored paths with every journaled pair whose move is done on disk.

    The pairs leave the journals only when every rewrite went through; a pair whose folder has
    not moved (yet) stays for a later start."""
    out = {"db_rows": 0, "manifests": 0, "pending": 0}
    done: list = []                         # (journal, [(old, new)])
    for storage in storages:
        journal = Journal(storage)
        try:
            pairs = journal.pairs()
        except Exception:
            _log.error("src layout migration: %s could not be read", journal.path, exc_info=True)
            continue
        moved = [(old, new) for old, new in pairs if Path(new).exists() and not Path(old).exists()]
        out["pending"] += len(pairs) - len(moved)
        if moved:
            done.append((journal, moved))
    mapping = _mapping(pair for _journal, pairs in done for pair in pairs)
    if not mapping:
        return out
    ok, out["db_rows"] = rewrite_db_paths(mapping)
    for storage in storages:
        manifests_ok, count = rewrite_manifest_paths(storage, mapping)
        ok = ok and manifests_ok
        out["manifests"] += count
    if not ok:
        _log.error("src layout migration: stored paths not all rewritten; tried again at the next start")
        return out
    for journal, pairs in done:
        try:
            journal.drop(pairs)
        except Exception:
            _log.error("src layout migration: %s could not be updated", journal.path, exc_info=True)
    return out


# ── server start ─────────────────────────────────────────────────────────────

def storage_roots() -> list:
    """The system storage root and every project ``storage_root_override``, each once."""
    from flowgate.infra.storage import paths

    roots = [paths.get_storage_root()]
    try:
        from flowgate.infra.db.connection import get_store

        rows = get_store()._fetch_all(
            "SELECT DISTINCT storage_root_override FROM project_settings"
            " WHERE storage_root_override IS NOT NULL")
        roots += [Path(v.strip()) for v in (r.get("storage_root_override") for r in rows or [])
                  if v and v.strip()]
    except Exception:
        _log.warning("src layout migration: project storage roots could not be read", exc_info=True)
    unique, seen = [], set()
    for root in roots:
        if _norm(root) not in seen:
            seen.add(_norm(root))
            unique.append(root)
    return unique


def run(*, rule: Optional[Rule] = None) -> dict:
    """Server start entry point. Never raises: failures are logged per project.

    ``rule`` stands in for ``src_root`` (tests); the server calls ``run()``."""
    summary = {"moved": 0, "unchanged": 0, "failed": 0, "db_rows": 0, "manifests": 0, "pending": 0}
    try:
        remove = merge_folders_moved()
        roots = storage_roots()
        results = []
        for storage in roots:
            results += migrate_storage_root(storage, remove_merge=remove, rule=rule)
        summary.update(rewrite_stored_paths(roots))
        for result in results:
            summary[result.status] += 1
        if summary["moved"] or summary["failed"] or summary["db_rows"] or summary["manifests"]:
            _log.info("src layout migration: %s", summary)
    except Exception:
        _log.error("src layout migration could not run", exc_info=True)
    return summary
