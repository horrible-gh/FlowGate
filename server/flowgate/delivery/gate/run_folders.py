"""Run folders of a Flow: the place a command the server runs keeps its files and its temp folder in.

    {work}/test/card/<run>/      a test card run
    {work}/tmp/<kind>-<run>/     every other run (``KINDS``)

``{work}`` is the Flow's work folder (``flow_work``). A run whose folder cannot be made fails; no other place is
used instead. What a stopped server left is listed (``left_folders``) and removed (``remove_left``) at the next start.
"""
from __future__ import annotations

import logging
import os
import re
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Iterator, Optional

from flowgate.infra.storage import filesystem as storage_fs
from flowgate.infra.storage import paths as storage_paths
from flowgate.infra.storage.readonly_dirs import allow_owner

_log = logging.getLogger(__name__)

KINDS = ("card", "chat", "changes", "commit", "merge", "stopped", "tr2", "upload", "voice", "zip")
_RUN_ID = re.compile(r"[A-Za-z0-9_]+")
_CARD_RUN_NAME = re.compile(r"trun_\d{8}_\d+")
_KIND_RUN_NAME = re.compile("(?:" + "|".join(KINDS) + ")-" + _RUN_ID.pattern)


class NoWorkFolder(RuntimeError):
    """The Flow's work folder cannot be told."""


def _project_name(project_id: Optional[str]) -> str:
    from flowgate.delivery.gate.merge import review as git_service
    name = git_service._project_name(project_id) if project_id else None
    if not name:
        raise NoWorkFolder("the project has no name")
    return name


def _of_branches(project_name: str, *branches: Optional[str]) -> Optional[Path]:
    for branch in branches:
        name = str(branch or "").strip()
        if name and storage_paths.flow_of_branch(name) is not None:
            return Path(os.path.abspath(storage_paths.flow_work_dir(project_name, name)))
    return None


def _of_group(project_name: str, group_id: Optional[str]) -> Path:
    from flowgate.delivery.gate.merge import review_common
    number = str(group_id or "").rsplit(".", 1)[-1]
    if not number:
        raise NoWorkFolder("no Flow")
    return Path(os.path.abspath(storage_paths.expand_flow_work_dir(
        storage_paths.flow_work_dir_template(), project_name, review_common._module_of(group_id), number)))


def branch_work(project_id: str, group_id: str, branch: Optional[str] = None) -> Optional[Path]:
    """``{work}`` by the Flow branch of the Flow's Git state, else by ``branch``; None when neither is a Flow's."""
    from flowgate.delivery.gate.merge import review as git_service
    project_name = _project_name(project_id)
    state = git_service.db_git.get_state(group_id) or {}
    return _of_branches(project_name, state.get("branch"), branch)


def flow_work(project_id: str, group_id: str) -> Path:
    """``{work}`` of the Flow: ``branch_work``, or the folder of its module and number when it has no Flow branch."""
    return branch_work(project_id, group_id) or _of_group(_project_name(project_id), group_id)


def test_card_dir(project_id: str, group_id: str, run_id: str) -> Path:
    """The run folder of a test card run; nothing is made."""
    return _card_root(flow_work(project_id, group_id)) / run_id


def tmp_root(project_id: str, group_id: str) -> Path:
    """The folder the Flow's other run folders are made in (``make_in``); nothing is made."""
    return flow_work(project_id, group_id) / "tmp"


def _card_root(work: Path) -> Path:
    return work / "test" / "card"


def make_in(root: Path, kind: str, run_id: str) -> Path:
    """Make the empty run folder ``<kind>-<run_id>`` in ``root`` (``tmp_root``)."""
    if kind not in KINDS or not _RUN_ID.fullmatch(run_id):
        raise ValueError(f"not a run folder name: {kind}-{run_id}")
    folder = Path(root) / f"{kind}-{run_id}"
    storage_fs.remove_managed_tree(folder, folder.parent, missing_ok=True)
    folder.mkdir(parents=True)
    return folder


def make(project_id: str, group_id: str, kind: str, run_id: str) -> Path:
    """Make the Flow's empty run folder for one run of ``kind``."""
    return make_in(tmp_root(project_id, group_id), kind, run_id)


def remove(folder: Path) -> bool:
    """Remove a run folder with everything in it; a failure is logged and answered False, never raised."""
    try:
        storage_fs.remove_managed_tree(folder, folder.parent, missing_ok=True)
    except Exception as exc:
        _log.warning("scratch cleanup failed: owner=run-folder code=%s errno=%s winerror=%s path=%s",
                     getattr(exc, "code", "cleanup_failed"), getattr(exc, "errno", None),
                     getattr(exc, "winerror", None), folder)
        return False
    return True


@contextmanager
def temporary(project_id: str, group_id: str, kind: str) -> Iterator[Path]:
    """The Flow's empty run folder for one short run of ``kind``, removed when the block ends."""
    folder = make(project_id, group_id, kind, uuid.uuid4().hex)
    try:
        yield folder
    finally:
        remove(folder)


class Spool(tempfile.SpooledTemporaryFile):
    """A file kept in memory up to ``max_size``, then in a run folder of its own in ``root`` (``tmp_root``).

    The folder is made when the file outgrows the memory and removed when it is closed.
    """

    def __init__(self, root: Path, kind: str, max_size: int):
        self._run, self._folder = (Path(root), kind, uuid.uuid4().hex), None
        super().__init__(max_size=max_size, dir=str(self._run[0] / f"{kind}-{self._run[2]}"))

    def rollover(self) -> None:
        if not self._rolled and not self.closed and self._folder is None:
            self._folder = make_in(*self._run)
        super().rollover()

    def close(self) -> None:
        super().close()
        folder, self._folder = self._folder, None
        if folder is not None:
            remove(folder)

    def __exit__(self, *_exc) -> None:
        self.close()


def _scan(root: Path, name: re.Pattern) -> list[Path]:
    with os.scandir(root) as entries:
        return sorted(root / entry.name for entry in entries
                      if name.fullmatch(entry.name) and entry.is_dir(follow_symlinks=False))


def _named(work: Path, root: Path, name: re.Pattern) -> list[Path]:
    """The folders called ``name`` in ``root``, a folder of ``work``. A Flow cleanup that failed half way may have
    left the folders from ``work`` down to ``root`` without access: they are opened to their owner and read again."""
    try:
        try:
            return _scan(root, name)
        except PermissionError:
            above = [folder for folder in root.parents if folder == work or work in folder.parents]
            if not allow_owner(*reversed(above), root):
                raise
            return _scan(root, name)
    except FileNotFoundError:
        return []
    except OSError:
        _log.warning("run folders could not be listed: path=%s", root, exc_info=True)
        return []


def left_folders(flows: Iterable[tuple[str, str]]) -> list[Path]:
    """The run folders that exist now under the ``{work}`` of ``flows`` (``(project_id, group_id)`` of each Flow).

    Taken before any run of this server starts, they are the ones an earlier server left. Only names this module
    gives are listed: several Flows may share one ``{work}``, and other folders may be next to them.
    """
    from flowgate.delivery.gate.merge import review as git_service
    by_project: dict[str, list[str]] = {}
    for project_id, group_id in flows:
        by_project.setdefault(project_id, []).append(group_id)
    works: dict[Path, None] = {}
    for project_id, group_ids in by_project.items():
        try:
            project_name = _project_name(project_id)
            branches = {row["group_id"]: row.get("branch")
                        for row in git_service.db_git.list_states_of_project_any(project_id)}
            for group_id in group_ids:
                works[_of_branches(project_name, branches.get(group_id)) or _of_group(project_name, group_id)] = None
        except Exception:
            _log.warning("run folders of project %s could not be listed", project_id, exc_info=True)
    return [folder for work in works
            for folder in (*_named(work, _card_root(work), _CARD_RUN_NAME),
                           *_named(work, work / "tmp", _KIND_RUN_NAME))]


def remove_left(folders: Iterable[Path]) -> int:
    """Remove the listed run folders; answers how many are gone."""
    return sum(remove(folder) for folder in folders)
