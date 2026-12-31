"""Where Graph attempt workspaces are on disk. The one place that knows both layouts.

    {storage}/src/<project name>/flows/<module>/<number>/attempts/<key>/   new attempts
    {storage}/graph_attempts/<project dir>/<key>/                          attempts made there before

An attempt stays where it was made: nothing is migrated. ``attempts`` sits beside the Flow's ``work`` folder, not in
it, so the Flow clean-up does not take it. The storage root is the global one, as for the Flow folders (a project's
own storage root does not move them). Only paths and ``rmdir`` of emptied folders here; who owns a directory is told
by its owner marker.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Iterator, Optional

from flowgate.infra.storage.paths import get_storage_root, project_dir_name

LEGACY_DIR = "graph_attempts"
ATTEMPTS_DIR = "attempts"


def legacy_root() -> Path:
    return get_storage_root() / LEGACY_DIR


def flow_attempts(project_name: str, module: str, number: str) -> Path:
    """The ``attempts`` folder of a Flow; nothing is made."""
    return get_storage_root() / "src" / project_name / "flows" / module / number / ATTEMPTS_DIR


def is_legacy(directory: Path) -> bool:
    return legacy_root() in directory.parents


def in_flow_attempts(project_dir: Path, path: Path) -> bool:
    """``path`` is a Flow's ``attempts`` folder of the project folder ``src/<project>``, or lies inside one."""
    try:
        parts = Path(os.path.realpath(path)).relative_to(os.path.realpath(project_dir)).parts
    except ValueError:
        return False
    return len(parts) >= 4 and parts[0] == "flows" and parts[3] == ATTEMPTS_DIR


def _folders(parent: Path) -> list[Path]:
    """The folders in ``parent``; [] when it is not there. A listing that fails otherwise raises: an attempt that
    cannot be seen must not be taken for one that does not exist."""
    try:
        return sorted(path for path in parent.iterdir() if path.is_dir())
    except (FileNotFoundError, NotADirectoryError):
        return []


def _flow_attempt_folders(number: Optional[str] = None) -> Iterator[Path]:
    """Every Flow's ``attempts`` folder; only those of the Flows numbered ``number`` when it is given."""
    for project in _folders(get_storage_root() / "src"):
        for module in _folders(project / "flows"):
            for flow in ([module / number] if number is not None else _folders(module)):
                folder = flow / ATTEMPTS_DIR
                if folder.is_dir():
                    yield folder


def found(project_id: str, number: str, key: str) -> list[Path]:
    """The directories of the attempt ``key`` that are on disk now, the legacy one first. ``number`` is its Flow's.

    A Flow folder is named after its branch and its module, which can change; its number cannot. So an attempt made
    earlier is found wherever it is, and more than one answer means two directories claim the same attempt."""
    candidates = [legacy_root() / project_dir_name(project_id) / key]
    candidates += [folder / key for folder in _flow_attempt_folders(number)]
    there: dict[str, Path] = {}
    for path in candidates:
        if os.path.lexists(path):
            there.setdefault(os.path.realpath(path), path)
    return list(there.values())


def project_directories(project_id: str) -> list[Path]:
    """Every attempt directory that may be the project's: its legacy ones and those of all Flow folders (the
    caller tells the owner by the marker)."""
    directories = _folders(legacy_root() / project_dir_name(project_id))
    for folder in _flow_attempt_folders():
        directories += _folders(folder)
    return directories


def all_directories() -> list[Path]:
    directories: list[Path] = []
    for parent in [*_folders(legacy_root()), *_flow_attempt_folders()]:
        directories += _folders(parent)
    return directories


def _rmdir(folder: Path) -> None:
    try:
        folder.rmdir()      # empty folders only; a link or a folder still in use stays
    except OSError:
        pass


def prune(directory: Path) -> None:
    """After an attempt directory is gone: drop the folders it leaves empty."""
    legacy = is_legacy(directory)
    _rmdir(directory.parent)
    if legacy:
        _rmdir(legacy_root())


def prune_empty() -> None:
    for folder in [*_folders(legacy_root()), legacy_root(), *_flow_attempt_folders()]:
        _rmdir(folder)


def holds_attempts(path: Path) -> bool:
    """``path`` is ``graph_attempts`` or a Flow's ``attempts`` folder, or lies inside one (compare as given; a
    caller that must see through links passes the resolved path too)."""
    root = get_storage_root()
    for base in {Path(os.path.normpath(root.absolute())), Path(os.path.realpath(root))}:
        legacy = base / LEGACY_DIR
        for spot in (legacy, Path(os.path.realpath(legacy))):
            if path == spot or spot in path.parents:
                return True
        try:
            parts = path.relative_to(base / "src").parts
        except ValueError:
            continue
        if len(parts) >= 5 and parts[1] == "flows" and parts[4] == ATTEMPTS_DIR:
            return True
    return False
