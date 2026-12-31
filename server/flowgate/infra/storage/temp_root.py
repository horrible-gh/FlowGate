"""Temp folders of the server that belong to no Flow: ``{storage}/runtime/server/<owner>/<kind>-<run>/``.

``{storage}`` is ``get_storage_root()`` without a project, also for a project that has a storage root of its own.
Each server process names itself ``<owner>`` and holds an OS file lock on ``server/<owner>.lock`` for as long as it
lives, so ``remove_left`` can tell what a stopped process left from what a living one uses: the folder of an owner
is deleted only when its lock can be taken, and everything else is kept. The storage is used by one server computer.
A folder that cannot be made fails; no other place is used instead.

The run folder primitives (``make_in``, ``remove``) are also those of the Flow run folders
(``delivery/gate/run_folders.py``).
"""
from __future__ import annotations

import atexit
import errno
import logging
import os
import re
import stat
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, NamedTuple, Optional

from flowgate.infra.storage import filesystem as storage_fs
from flowgate.infra.storage import paths as storage_paths

_log = logging.getLogger(__name__)

KINDS = ("card", "chat", "changes", "commit", "diag", "gitprobe", "manual", "merge", "probe", "stopped", "tr2",
         "upload", "voice", "zip")
RUN_ID = re.compile(r"[A-Za-z0-9_]+")
_OWNER = re.compile(r"own_[0-9a-f]{32}")
_LOCK_SUFFIX = ".lock"
_CONTENDED = {errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, errno.EDEADLK}
_CLAIM_TRIES = 5


class _Owner(NamedTuple):
    pid: int
    name: str
    fd: Optional[int]  # None: the file system takes no lock, so there is no ``.lock`` file


_guard = threading.Lock()
_owners: dict[Path, _Owner] = {}  # by run folder
_UPLOADS = f"upload-{uuid.uuid4().hex}"  # one folder of this process for the unnamed files of uploads


def make_in(root: Path, kind: str, run_id: str) -> Path:
    """Make the empty run folder ``<kind>-<run_id>`` in ``root``."""
    if kind not in KINDS or not RUN_ID.fullmatch(run_id):
        raise ValueError(f"not a run folder name: {kind}-{run_id}")
    folder = Path(root) / f"{kind}-{run_id}"
    storage_fs.remove_managed_tree(folder, folder.parent, missing_ok=True)
    folder.mkdir(parents=True)
    return folder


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


def run_dir() -> Path:
    """``{storage}/runtime/server``; nothing is made."""
    return Path(os.path.abspath(str(storage_paths.get_storage_root()))) / "runtime" / "server"


def run_root() -> Path:
    """The folder this process makes its run folders in (``make_in``), locked and made on first use."""
    base = run_dir()
    with _guard:
        owner = _owners.get(base)
        if owner is None or owner.pid != os.getpid() or (
                owner.fd is not None and not (base / f"{owner.name}{_LOCK_SUFFIX}").is_file()):
            owner = _owners[base] = _claim(base)
        folder = base / owner.name
        folder.mkdir(exist_ok=True)  # only after the lock is held
    return folder


def upload_folder() -> Path:
    """The folder this process keeps the unnamed files of uploads in, made when it is missing.

    It stays between requests: ``release`` removes it at a normal stop, ``remove_left`` after any other one.
    """
    folder = run_root() / _UPLOADS
    folder.mkdir(exist_ok=True)
    return folder


@contextmanager
def temporary(kind: str) -> Iterator[Path]:
    """An empty run folder for one short run of ``kind``, removed when the block ends."""
    folder = make_in(run_root(), kind, uuid.uuid4().hex)
    try:
        yield folder
    finally:
        remove(folder)


def _claim(base: Path) -> _Owner:
    """A new owner name of ``base``, with its ``.lock`` file made and locked."""
    base.mkdir(parents=True, exist_ok=True)
    for _ in range(_CLAIM_TRIES):
        name = f"own_{uuid.uuid4().hex}"
        path = base / f"{name}{_LOCK_SUFFIX}"
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        try:
            storage_fs.lock_exclusive(fd)
        except OSError as exc:
            os.close(fd)
            if exc.errno in _CONTENDED:
                continue  # a cleanup holds it: another name
            # No lock here: without a ``.lock`` file no cleanup ever removes the folder.
            _log.warning("temp folder lock not supported, left folders of this process stay: path=%s errno=%s",
                         path, exc.errno)
            _unlink(path)
            return _Owner(os.getpid(), name, None)
        if _still_named(fd, path):
            return _Owner(os.getpid(), name, fd)
        os.close(fd)  # a cleanup removed the file between its creation and the lock
    raise OSError(errno.EAGAIN, "no temp folder owner could be locked", str(base))


def _still_named(fd: int, path: Path) -> bool:
    """True when ``path`` is still the file ``fd`` holds. Windows removes no open file, so there it always is."""
    if os.name == "nt":
        return True
    try:
        held, named = os.fstat(fd), os.lstat(path)
    except OSError:
        return False
    return (held.st_dev, held.st_ino) == (named.st_dev, named.st_ino)


def _unlink(path: Path) -> bool:
    try:
        os.unlink(path)
    except FileNotFoundError:
        return True
    except OSError as exc:
        _log.warning("temp folder lock file stays: path=%s errno=%s", path, exc.errno)
        return False
    return True


def remove_left(base: Optional[Path] = None) -> int:
    """Delete the folders of the owners that have stopped; answers how many owners are gone. Never raises.

    Kept, with one log line each: an owner whose lock cannot be taken (held, not supported, failing), a folder
    without its ``.lock`` file, a name this module does not give, and a link.
    """
    removed = 0
    try:
        base = run_dir() if base is None else Path(base)
        with os.scandir(base) as entries:
            names = sorted(entry.name for entry in entries)
    except FileNotFoundError:
        return 0
    except Exception:
        _log.warning("left temp folders could not be listed: path=%s", base, exc_info=True)
        return 0
    present = set(names)
    with _guard:  # skipped by name: a file system that locks per process would grant this process its own lock
        ours = {owner.name for owner in _owners.values() if owner.pid == os.getpid()}
    for name in names:
        try:
            owner = name[:-len(_LOCK_SUFFIX)] if name.endswith(_LOCK_SUFFIX) else name
            if owner in ours:
                continue
            if not _OWNER.fullmatch(owner):
                _log.info("temp folder kept, unknown name: path=%s", base / name)
            elif owner == name:
                if f"{owner}{_LOCK_SUFFIX}" not in present:
                    _log.info("temp folder kept, no lock file: path=%s", base / name)
            elif _remove_owner(base, owner):
                removed += 1
        except Exception:
            _log.warning("temp folder cleanup failed: path=%s", base / name, exc_info=True)
    return removed


def _remove_owner(base: Path, owner: str) -> bool:
    path = base / f"{owner}{_LOCK_SUFFIX}"
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            _log.info("temp folder kept, the lock is not a file: path=%s", path)
            return False
        fd = os.open(path, os.O_RDWR | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return False  # another cleanup finished it
    folder = base / owner
    try:
        try:
            storage_fs.lock_exclusive(fd)
        except OSError as exc:
            _log.info("temp folder kept, its lock cannot be taken: path=%s errno=%s", path, exc.errno)
            return False
        if not _still_named(fd, path) or not remove(folder):
            return False
        if os.name != "nt":
            return _unlink(path)  # while still locked
    finally:
        os.close(fd)
    return _unlink(path)  # Windows removes no open file


def release() -> None:
    """At a normal stop: remove this process's folders that are empty, each with its ``.lock`` file."""
    with _guard:
        for base, owner in list(_owners.items()):
            if owner.pid != os.getpid():
                continue
            try:
                (base / owner.name / _UPLOADS).rmdir()
            except OSError:
                pass  # never made, or a file is still in it: the owner folder below then stays too
            try:
                (base / owner.name).rmdir()
            except FileNotFoundError:
                pass
            except OSError:
                continue  # not empty: still in use, or left for the next start
            del _owners[base]
            if owner.fd is None:
                continue
            path = base / f"{owner.name}{_LOCK_SUFFIX}"
            if os.name != "nt":
                _unlink(path)
                os.close(owner.fd)
            else:
                os.close(owner.fd)
                _unlink(path)


atexit.register(release)
