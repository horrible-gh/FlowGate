"""Copies the records of every storage root from ``work/_<kind>/`` to ``records/<kind>/``, points the stored paths at
the copies, and later removes the old files. ``_tools/records_migrate.py`` runs it; ``records.py`` says where they are.

Nothing here overwrites a file or follows a link. An old file is removed only when the same bytes are at the new place
and no stored path names the old one. A server may keep running while records are copied: it reads both places and
removes the old file first, so a copy whose source is gone by the time it is placed belongs to a removed record and is
taken back. That needs one run at a time, which ``exclusive`` keeps. Old files are removed with every server stopped,
since a server chooses the path of a file before it opens it; the command line checks that.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import uuid
from contextlib import contextmanager
from pathlib import Path

from flowgate.infra.db.connection import get_store
from flowgate.infra.storage import paths as storage_paths
from flowgate.infra.storage import records

TEMP_PREFIX = ".records-migrate-"
LOCK_NAME = ".migrate.lock"

_ANY = r"[^/]+"
# The files of each kind, below its folder. Anything else is listed and left alone.
_FILES = {
    records.MESSAGE_IMAGES: (rf"{_ANY}/{_ANY}/img_[0-9a-f]{{32}}",),
    records.MESSAGE_AUDIO: (rf"{_ANY}/{_ANY}/aud_[0-9a-f]{{32}}\.m4a",),
    records.MESSAGE_TEXTS: (rf"{_ANY}/{_ANY}/txt_[0-9a-f]{{32}}",),
    records.ATTACHMENT_REQUESTS: (rf"{_ANY}/aur_[0-9a-f]{{24}}/(?:blob|previous)",),
    records.COMMIT_REFLECTIONS: (rf"{_ANY}/objects/([0-9a-f]{{2}})/\1[0-9a-f]{{62}}",
                                 rf"_unrecorded/{_ANY}/{_ANY}/{_ANY}\.json"),
}
# The deepest folder a kind has below its own; a deeper empty folder is not one of ours.
_FOLDER_DEPTH = {records.MESSAGE_IMAGES: 2, records.MESSAGE_AUDIO: 2, records.MESSAGE_TEXTS: 2,
                 records.ATTACHMENT_REQUESTS: 2, records.COMMIT_REFLECTIONS: 3}
# (kind, column, the name the file of the column has, select, compare-and-set update)
_STORED_PATHS = (
    (records.MESSAGE_IMAGES, "message_images.file_path", None,
     "SELECT image_id AS id, project_id, file_path AS path FROM message_images",
     "UPDATE message_images SET file_path = ? WHERE image_id = ? AND file_path = ?"),
    (records.MESSAGE_TEXTS, "message_texts.file_path", None,
     "SELECT text_id AS id, project_id, file_path AS path FROM message_texts",
     "UPDATE message_texts SET file_path = ? WHERE text_id = ? AND file_path = ?"),
    (records.ATTACHMENT_REQUESTS, "attachment_upload_requests.staging_path", "blob",
     "SELECT request_id AS id, project_id, staging_path AS path FROM attachment_upload_requests",
     "UPDATE attachment_upload_requests SET staging_path = ? WHERE request_id = ? AND staging_path = ?"),
    (records.ATTACHMENT_REQUESTS, "attachment_upload_requests.backup_path", "previous",
     "SELECT request_id AS id, project_id, backup_path AS path FROM attachment_upload_requests",
     "UPDATE attachment_upload_requests SET backup_path = ? WHERE request_id = ? AND backup_path = ?"),
)


class Busy(Exception):
    """Another run holds the lock."""


def new_report() -> dict:
    return {"roots": [], "files": {}, "rows": {}, "problems": [], "notices": []}


def _count(report: dict, section: str, name: str, key: str, amount: int = 1) -> None:
    entry = report[section].setdefault(name, {})
    entry[key] = entry.get(key, 0) + amount


def _problem(report: dict, where, reason: str) -> None:
    report["problems"].append({"item": str(where), "reason": reason})


def _notice(report: dict, where, reason: str) -> None:
    report["notices"].append({"item": str(where), "reason": reason})


def storage_roots() -> list[Path]:
    """The system root, the default root and every project ``storage_root_override``, each once."""
    rows = get_store()._fetch_all(
        "SELECT project_id, storage_root_override FROM project_settings WHERE storage_root_override IS NOT NULL")
    roots = [storage_paths.get_storage_root(), storage_paths.default_storage_root()]
    for row in rows:
        value = (row.get("storage_root_override") or "").strip()
        if value:
            roots += [Path(value), storage_paths.get_storage_root(row["project_id"])]
    unique: dict[str, Path] = {}
    for root in roots:
        unique.setdefault(os.path.normcase(os.path.realpath(root)), Path(root))
    return [root for root in unique.values() if root.is_dir()]


def _is_link(path: Path) -> bool:
    """A symbolic link, or anything else (a junction) that leads away from where it stands."""
    if os.path.islink(path):
        return True
    expected = os.path.join(os.path.realpath(path.parent), path.name)
    return os.path.normcase(os.path.realpath(path)) != os.path.normcase(expected)


def _linked(root: Path, path: Path) -> bool:
    """A link between ``root`` (not itself) and ``path``."""
    current = Path(root)
    for part in path.relative_to(root).parts:
        current = current / part
        if os.path.lexists(current) and _is_link(current):
            return True
    return False


def _walk(base: Path, report: dict):
    """``(files, folders)`` below ``base``; links and special files are noted and not entered."""
    files, folders, pending = [], [], [base]
    while pending:
        folder = pending.pop()
        with os.scandir(folder) as entries:
            found = sorted(entries, key=lambda entry: entry.name)
        for entry in found:
            path = folder / entry.name
            if _is_link(path):
                _notice(report, path, "link_left_alone")
            elif entry.is_dir(follow_symlinks=False):
                folders.append(path)
                pending.append(path)
            elif entry.is_file(follow_symlinks=False):
                files.append(path)
            else:
                _notice(report, path, "not_a_regular_file")
    return files, folders


def _known(kind: str, relative: str) -> bool:
    return any(re.fullmatch(pattern, relative) for pattern in _FILES[kind])


def _old_records(roots: list[Path], report: dict):
    """``[(kind, root, old file, new file)]`` and ``[(kind, old folder, [folders below it])]`` of every root."""
    files, trees = [], []
    for root in roots:
        for kind in records.KINDS:
            base = records.older_folder(root, kind)
            if not os.path.lexists(base):
                continue
            if _linked(root, base) or not base.is_dir():
                _notice(report, base, "link_left_alone")
                continue
            found, folders = _walk(base, report)
            trees.append((kind, base, folders))
            for old in found:
                relative = old.relative_to(base)
                if not _known(kind, relative.as_posix()):
                    _notice(report, old, "unknown_name")
                    continue
                files.append((kind, root, old, records.folder(root, kind) / relative))
    return files, trees


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _same(root: Path, old: Path, new: Path) -> bool:
    return (not _linked(root, new) and new.is_file() and old.stat().st_size == new.stat().st_size
            and _digest(old) == _digest(new))


def _copy(source: Path, target: Path) -> None:
    """Place a whole copy of ``source`` at ``target``; ``FileExistsError`` when something is there."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.parent / f"{TEMP_PREFIX}{uuid.uuid4().hex}.tmp"
    try:
        with open(source, "rb") as stream, open(temp, "xb") as out:
            shutil.copyfileobj(stream, out, 1024 * 1024)
            out.flush()
            os.fsync(out.fileno())
        shutil.copystat(source, temp)
        if os.name == "nt":
            os.rename(temp, target)     # refuses an existing name on Windows
        else:
            try:
                os.link(temp, target)   # refuses an existing name; a rename would replace it
            except FileExistsError:
                raise
            except OSError:             # no hard links on this file system
                if os.path.lexists(target):
                    raise FileExistsError(str(target)) from None
                os.rename(temp, target)
    finally:
        if os.path.lexists(temp):
            _unlink(temp)


def _unlink(path: Path) -> None:
    try:
        os.unlink(path)
    except PermissionError:             # Windows refuses to delete a read-only file
        os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
        os.unlink(path)


def _copy_one(kind: str, root: Path, old: Path, new: Path, report: dict) -> None:
    created = False
    try:
        if _linked(root, new):
            _problem(report, new, "link_at_the_new_place")
            return
        if not os.path.lexists(new):
            try:
                _copy(old, new)
                created = True
            except FileExistsError:
                pass                    # written meanwhile; the comparison below decides
        if not os.path.lexists(old):    # the server removed this record while it was copied
            if created:
                _unlink(new)
            _notice(report, old, "removed_while_copying")
        elif _same(root, old, new):
            _count(report, "files", kind, "verified")
            if created:
                _count(report, "files", kind, "copied")
        else:
            if created:
                _unlink(new)
            _problem(report, new, "different_content_at_the_new_place")
    except OSError as error:
        if not os.path.lexists(old):
            _notice(report, old, "removed_while_copying")
        else:
            _problem(report, old, f"copy_failed ({type(error).__name__})")


def _survey(kind: str, root: Path, old: Path, new: Path, report: dict) -> None:
    """What a copy would do; nothing is written."""
    try:
        size = old.stat().st_size
        _count(report, "files", kind, "found")
        _count(report, "files", kind, "found_bytes", size)
        if _linked(root, new):
            _problem(report, new, "link_at_the_new_place")
        elif not os.path.lexists(new):
            _count(report, "files", kind, "to_copy")
            _count(report, "files", kind, "to_copy_bytes", size)
        elif _same(root, old, new):
            _count(report, "files", kind, "already_copied")
        else:
            _problem(report, new, "different_content_at_the_new_place")
    except OSError as error:
        _problem(report, old, f"unreadable ({type(error).__name__})")


def _stored_rows():
    for kind, column, name, select, update in _STORED_PATHS:
        for row in get_store()._fetch_all(select):
            if row.get("path"):
                yield kind, column, name, update, row


def _rest_of(kind: str, name, row_id: str, value: str, prefix: str):
    """The part of a stored path below ``prefix``, when it is the path of this row's file; else None."""
    if not value.startswith(prefix):
        return None
    rest = value[len(prefix):]
    parts = rest.split("/")
    if not _known(kind, rest) or row_id not in parts or ".." in parts or (name and parts[-1] != name):
        return None
    return rest


def _move_stored_paths(report: dict, apply: bool) -> None:
    for kind, column, name, update, row in _stored_rows():
        value = row["path"]
        root = storage_paths.get_storage_root(row["project_id"])
        where = f"{column} {row['id']}"
        moved = _rest_of(kind, name, row["id"], value, f"records/{kind}/")
        rest = moved or _rest_of(kind, name, row["id"], value, f"work/_{kind}/")
        if rest is None:
            _notice(report, where, "stored_path_not_recognized")
            continue
        new, old = records.locations(root, kind, *rest.split("/"))
        # The staging path is only a record: a decided request has no staged file any more.
        record_only = column.endswith("staging_path")
        if not os.path.lexists(old) and not os.path.lexists(new) and not record_only:
            _notice(report, where, "file_missing")
            continue
        if moved:
            continue
        _count(report, "rows", column, "to_update")
        if not apply:
            continue
        try:
            if os.path.lexists(old):
                ready = not _linked(root, old) and _same(root, old, new)
            elif os.path.lexists(new):
                ready = not _linked(root, new) and new.is_file()
            else:
                ready = record_only
            if not ready:
                _problem(report, where, "stored_path_kept (the copy is not verified)")
                continue
            if get_store()._execute_affected(update, [f"records/{kind}/{rest}", row["id"], value]) == 1:
                _count(report, "rows", column, "updated")
        except Exception as error:
            _problem(report, where, f"update_failed ({type(error).__name__})")


def _audio_without_file(files: list, roots: list[Path], report: dict) -> None:
    """An audio row stores no path: list the rows whose file is in neither place of any root."""
    names = {old.name for kind, _root, old, _new in files if kind == records.MESSAGE_AUDIO}
    for root in roots:
        base = records.folder(root, records.MESSAGE_AUDIO)
        if base.is_dir():
            names.update(path.name for path in base.rglob("*.m4a"))
    for row in get_store()._fetch_all("SELECT audio_id FROM message_audio"):
        if f"{row['audio_id']}.m4a" not in names:
            _notice(report, f"message_audio {row['audio_id']}", "file_missing")


def preview(report: dict) -> dict:
    """Count what would move and list what is in the way. Nothing is written."""
    roots = storage_roots()
    report["roots"] = [str(root) for root in roots]
    files, _trees = _old_records(roots, report)
    for item in files:
        _survey(*item, report)
    _move_stored_paths(report, apply=False)
    _audio_without_file(files, roots, report)
    return report


def apply(report: dict) -> dict:
    """Copy, compare, then point the stored paths at the copies. No old file is removed."""
    roots = storage_roots()
    report["roots"] = [str(root) for root in roots]
    files, _trees = _old_records(roots, report)
    for root in roots:                  # half-written copies of a run that was stopped
        for kind in records.KINDS:
            base = records.folder(root, kind)
            if base.is_dir() and not _linked(root, base):
                for path in _walk(base, new_report())[0]:
                    if path.name.startswith(TEMP_PREFIX):
                        _unlink(path)
    for kind, root, old, new in files:
        _count(report, "files", kind, "found")
        _copy_one(kind, root, old, new, report)
    _move_stored_paths(report, apply=True)
    _audio_without_file(files, roots, report)
    return report


def delete_old(report: dict) -> dict:
    """Remove the old files that are safely in ``records/``, then the folders that became empty."""
    roots = storage_roots()
    report["roots"] = [str(root) for root in roots]
    named = {row["path"].replace("\\", "/") for *_column, row in _stored_rows()}
    files, trees = _old_records(roots, report)
    for kind, root, old, new in files:
        try:
            if old.relative_to(root).as_posix() in named or old.as_posix() in named:
                _problem(report, old, "kept (a stored path still names it)")
            elif not os.path.lexists(new):
                _problem(report, old, "kept (not copied)")
            elif not _same(root, old, new):
                _problem(report, old, "kept (the records file differs)")
            else:
                size = old.stat().st_size
                _unlink(old)
                _count(report, "files", kind, "deleted")
                _count(report, "files", kind, "deleted_bytes", size)
        except FileNotFoundError:
            continue                    # the server removed it
        except OSError as error:
            _problem(report, old, f"delete_failed ({type(error).__name__})")
    for kind, base, folders in trees:
        ours = [f for f in folders if len(f.relative_to(base).parts) <= _FOLDER_DEPTH[kind]]
        for folder in sorted(ours, key=lambda f: len(f.parts), reverse=True) + [base]:
            _remove_empty(folder)
    for root in roots:
        work = root / "work"
        if work.is_dir() and not _is_link(work):
            _remove_empty(work)
    return report


def _remove_empty(folder: Path) -> None:
    try:
        folder.rmdir()                  # only an empty folder can be removed this way
    except OSError:
        pass


@contextmanager
def exclusive():
    """One changing run at a time: an OS lock on a file, so a stopped run leaves nothing to clear."""
    root = storage_paths.get_storage_root()
    folder = root / "records"
    folder.mkdir(parents=True, exist_ok=True)
    if _linked(root, folder):
        raise Busy(f"{folder} is a link")
    descriptor = os.open(folder / LOCK_NAME, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Busy("another records migration is running") from None
        yield
    finally:
        os.close(descriptor)
