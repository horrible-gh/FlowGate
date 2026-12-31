"""The folders a Flow leaves under ``src/<project>/flows/<module>/<number>/`` beside its ``flow`` worktree.

``paths.src_root`` puts a Flow branch's worktree at ``flows/<module>/<number>/flow`` and the worktrees of its line
branches at ``flows/<module>/<number>/line/<NN>``; ``paths.flow_work_dir`` puts its ``work`` folder (self-check copies)
by default at ``flows/<module>/<number>/work``. Whoever lets the ``flow`` worktree go (the Flow archive after the Git
archive preserve, the end cleanup of a run, the cleanup of an already archived Flow) leaves the rest to this module,
the one place that lists and removes it:

- ``leftovers``: the paths ``remove`` would delete now -- a dry run, nothing is touched;
- ``flow_worktree``: the ``flow`` worktree folder when one is there -- what stays for a caller that does not release
  the slot (nothing is touched);
- ``remove``: every ``line/<NN>`` folder (``git worktree remove`` when git owns it, else the folder itself), the
  ``work`` folder (``service.flow_work_target``: only a folder that is the Flow's own), then ``line/``, ``attempts/``
  and the number folder once they are empty.

What is in ``attempts/`` (Graph attempt worktrees) belongs to the attempt clean-up and is never removed here.

The ``flow`` worktree itself is never touched (its owner removes it), and a number folder that still holds it, or
anything this module does not know, stays. A line worktree git cannot be asked about stays too, and so does a live
line worktree with uncommitted or untracked files unless the caller passes ``force`` (its work is in no ref; the Flow
archive preserves it to the archive refs before the slot release removes it, so this module never meets it). The
caller decides whether the Flow's folders may go at all and holds M (``git worktree`` changes the shared gitdir).
Never raises.
"""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Optional

from flowgate.infra.storage.attempt_dirs import ATTEMPTS_DIR

_log = logging.getLogger(__name__)

LINE_DIR = "line"
FLOW_DIR = "flow"
_LINE_NAME = re.compile(r"[0-9]{2,}")


def _gs():
    from flowgate.delivery.gate.merge import review as git_service
    return git_service


def number_dir(project_name: str, flow_branch: str) -> Optional[Path]:
    """``{storage_root}/src/<project>/flows/<module>/<number>`` of the Flow ``flow_branch`` (a Flow or line branch)
    belongs to; None for any other branch."""
    from flowgate.infra.storage.paths import flow_of_branch, get_storage_root
    flow = flow_of_branch(flow_branch) if flow_branch else None
    if flow is None or not project_name:
        return None
    return get_storage_root() / "src" / project_name / "flows" / flow[0] / flow[1]


def _line_folders(number: Path) -> list[Path]:
    """The ``line/<NN>`` folders under ``number`` (a symlink or a file of another name is not one)."""
    lines = number / LINE_DIR
    if lines.is_symlink() or not lines.is_dir():
        return []
    return sorted(p for p in lines.iterdir()
                  if _LINE_NAME.fullmatch(p.name) and p.is_dir() and not p.is_symlink())


def _work(project_name: str, flow_branch: str, base_root: Optional[Path]) -> Optional[Path]:
    from flowgate.infra.git.worktree.service import flow_work_target
    work = flow_work_target(project_name, flow_branch, base_root)
    return work if work is not None and os.path.lexists(work) else None


def _key(path: Path) -> str:
    return os.path.normpath(str(Path(path).absolute()))


def _emptied(folder: Path, going: list[Path]) -> bool:
    """True when ``folder`` would hold nothing once ``going`` is deleted."""
    gone = {_key(p) for p in going}
    try:
        return all(_key(child) in gone for child in folder.iterdir())
    except OSError:
        return False


def _dirty_live(base_root: Optional[Path], folder: Path) -> bool:
    """A live line worktree with uncommitted or untracked files (``remove`` keeps it without ``force``)."""
    if base_root is None or not (Path(base_root) / ".git").exists():
        return False
    return _gs()._classify_worktree_dir(base_root, folder) == "live" and _uncommitted(folder)


def leftovers(project_name: str, flow_branch: str, base_root: Optional[Path] = None, *,
              force: bool = False, include_flow: bool = False) -> list[Path]:
    """What ``remove`` (with the same ``force``) would delete now, in its order: the ``line/<NN>`` folders, the ``work``
    folder, then ``line/``, ``attempts/`` and the number folder when nothing else is left in them. ``include_flow``
    lists the ``flow``
    worktree first and counts it as gone: for a caller whose Git archive preserve releases the slot (and so removes that
    worktree) before ``remove`` runs. Nothing is touched. Never raises."""
    try:
        number = number_dir(project_name, flow_branch)
        if number is None or number.is_symlink() or not number.is_dir():
            return []
        root = Path(base_root) if base_root else None
        going: list[Path] = []
        flow = number / FLOW_DIR
        if include_flow and flow.is_dir() and not flow.is_symlink():
            going.append(flow)
        going += [p for p in _line_folders(number) if force or not _dirty_live(root, p)]
        work = _work(project_name, flow_branch, root)
        if work is not None:
            going.append(work)
        for folder in (number / LINE_DIR, number / ATTEMPTS_DIR):
            if folder.is_dir() and not folder.is_symlink() and _emptied(folder, going):
                going.append(folder)
        if _emptied(number, going):
            going.append(number)
        return going
    except Exception:  # noqa: BLE001 -- a read only
        _log.warning("flow folders of %s could not be listed", flow_branch, exc_info=True)
        return []


def flow_worktree(project_name: str, flow_branch: str) -> Optional[Path]:
    """The Flow's ``flow`` worktree folder when anything is there (a folder, a file or a link), else None: what stays
    of the Flow's folder for a caller whose cleanup does not release the slot. Nothing is touched. Never raises."""
    try:
        number = number_dir(project_name, flow_branch)
        if number is None or number.is_symlink() or not number.is_dir():
            return None
        flow = number / FLOW_DIR
        return flow if os.path.lexists(flow) else None
    except Exception:  # noqa: BLE001 -- a read only
        _log.warning("flow worktree of %s could not be looked up", flow_branch, exc_info=True)
        return None


def _uncommitted(root: Path) -> bool:
    status = _gs()._run_git(["--no-optional-locks", "status", "--porcelain", "--untracked-files=all"], cwd=root)
    return status.returncode != 0 or bool((status.stdout or "").strip())


def _remove_line(base_root: Optional[Path], folder: Path, force: bool) -> bool:
    """One ``line/<NN>`` folder: a worktree git owns goes through ``git worktree remove`` (``--force`` with ``force``,
    else only a clean one), a folder git does not own is deleted. True when it is gone."""
    from flowgate.infra.git.worktree.service import GIT_WORKTREE_RM_TIMEOUT_SEC, _force_rmtree
    gs = _gs()
    if base_root is None or not (Path(base_root) / ".git").exists():
        return False                                    # git cannot tell whether it owns the folder
    kind = gs._classify_worktree_dir(base_root, folder)
    if kind == "unknown":
        return False
    if kind == "live":
        if not force and _uncommitted(folder):
            return False
        args = ["worktree", "remove", *(["--force"] if force else []), str(folder)]
        proc = gs._run_git(args, cwd=base_root, timeout=GIT_WORKTREE_RM_TIMEOUT_SEC)
        if proc.returncode == 0 and not folder.exists():
            return True
        if gs._classify_worktree_dir(base_root, folder) != "orphan":
            _log.warning("line worktree %s could not be removed: %s", folder, gs._last_line(proc.stderr))
            return False
    gs._run_git(["worktree", "prune"], cwd=base_root)
    return _force_rmtree(folder)


def _remove_work(work: Path) -> bool:
    from flowgate.infra.git.worktree.service import _force_rmtree
    if work.is_symlink() or not work.is_dir():
        work.unlink()
        return not os.path.lexists(work)
    return _force_rmtree(work)


def remove(project_name: str, flow_branch: str, base_root: Optional[Path], *, force: bool = False) -> dict:
    """Delete what ``leftovers`` lists. A live line worktree with uncommitted or untracked files stays (its work is in
    no ref); ``force=True`` removes it too (``--force``), for a caller that preserved that work first. Returns
    ``{"removed": [path], "kept": [path]}`` (strings). The caller holds M. Never raises."""
    out: dict = {"removed": [], "kept": []}
    try:
        number = number_dir(project_name, flow_branch)
        if number is None or number.is_symlink() or not number.is_dir():
            return out
        root = Path(base_root) if base_root else None
        for folder in _line_folders(number):
            try:
                gone = _remove_line(root, folder, force)
            except Exception:  # noqa: BLE001 -- the next folder goes on
                _log.warning("line folder %s could not be removed", folder, exc_info=True)
                gone = False
            out["removed" if gone else "kept"].append(str(folder))
        work = _work(project_name, flow_branch, root)
        if work is not None:
            try:
                gone = _remove_work(work)
            except Exception:  # noqa: BLE001
                _log.warning("flow work folder %s could not be removed", work, exc_info=True)
                gone = False
            out["removed" if gone else "kept"].append(str(work))
        for folder in (number / LINE_DIR, number / ATTEMPTS_DIR, number):
            if folder.is_symlink() or not folder.is_dir():
                continue
            try:
                folder.rmdir()
                out["removed"].append(str(folder))
            except OSError:
                # something else is still in it (the flow worktree, ...). Attempts that stay are not a leftover of
                # this removal: they keep the number folder, which is reported.
                if folder.name != ATTEMPTS_DIR:
                    out["kept"].append(str(folder))
    except Exception:  # noqa: BLE001
        _log.warning("flow folders of %s could not be removed", flow_branch, exc_info=True)
    if out["removed"]:
        _log.info("flow folders of %s removed: %s (kept: %s)", flow_branch, out["removed"], out["kept"])
    return out
