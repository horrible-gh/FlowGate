"""Self-check snapshot files: the signatures and copies of single files, the state and list
of a capture, applying a capture to the test copy, the run folder, the request meta, and the
removal of a snapshot.

Split out of ``queue.py``, which imports every name here back, so
``flowgate.delivery.report.self_check.queue`` still exports them. This module must not import
``queue``.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import stat
import uuid
from pathlib import Path

from flowgate.delivery.report.repository import tr_self_check_runs as db_runs
from flowgate.infra.storage import filesystem as storage_fs
from flowgate.infra.storage.readonly_dirs import allow_owner
from flowgate.delivery.report.self_check.queue_place import (
    CopyPlace, FILES_DIR, LEGACY_SNAPSHOT_DIR, LIST_FILE, META_FILE, QueueError, RACY_NS, REQUEST_DIR, RUN_DIR,
    SHARED_DIRS, SNAPSHOT_FAILED, SNAPSHOT_MISSING, TEST_DIR, _copy_lock, _meta_place,
)

# The logger of ``queue.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.report.self_check.queue")


def _inside(base: Path, rel: str) -> Path:
    target = base / rel
    if Path(rel).is_absolute() or ".." in Path(rel).parts:
        raise QueueError(SNAPSHOT_FAILED, f"path outside the tree: {rel!r}")
    return target


def _sig(path: Path) -> list | None:
    """What the copy compares a file by: ``["f", size, mtime_ns, executable]`` for a regular file,
    ``["l", target]`` for a link; None when ``path`` is gone or is a folder."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode):
        return ["l", os.readlink(path)]
    if stat.S_ISREG(st.st_mode):
        return ["f", st.st_size, st.st_mtime_ns, 1 if st.st_mode & 0o111 else 0]
    return None


def _is_junction(path: Path) -> bool:
    check = getattr(os.path, "isjunction", None)
    return bool(check and check(path))


def _put(source: Path, target: Path, sig: list) -> None:
    """Copy one file (or link) as it is, its time and mode kept. It is written next to ``target`` and
    renamed over it, so ``target`` is never left half written."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".fg-put-{uuid.uuid4().hex}")
    try:
        if sig[0] == "l":
            os.symlink(sig[1], temp)
        else:
            shutil.copy2(source, temp, follow_symlinks=False)
        os.replace(temp, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp)
        raise


def _write_json(path: Path, data: dict) -> None:
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, path)


def _read_json(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} is not an object")
    return data


def _read_state(place: CopyPlace) -> dict | None:
    """What the copy holds: ``files`` (each file's worktree signature, as the request that put it
    there captured it), ``copy`` (each file's signature in the copy once that apply ended),
    ``links`` and ``taken_ns`` (when that capture began). None when there is no usable copy (none
    yet, or one of an older format), so the next request takes a full copy."""
    if not place.tree.is_dir():
        return None
    try:
        data = _read_json(place.state_file)
    except Exception:
        return None
    if all(isinstance(data.get(key), dict) for key in ("files", "copy", "links")):
        return data
    return None


def _shared_prefix(root: Path, rel: str) -> str | None:
    """The dependency folder (``SHARED_DIRS``) ``rel`` is or lies in, the outermost one; None if none."""
    parts = rel.split("/")
    for index, name in enumerate(parts):
        if name in SHARED_DIRS:
            prefix = "/".join(parts[:index + 1])
            if index < len(parts) - 1 or _inside(root, prefix).is_dir():
                return prefix
    return None


def _under(rel: str, folders) -> bool:
    """``rel`` is one of ``folders`` or lies inside one."""
    parts = rel.split("/")
    return any("/".join(parts[:index]) in folders for index in range(1, len(parts) + 1))


def _walk_ignored(root: Path, rel: str, files: dict | None, links: dict) -> None:
    """An ignored folder: its dependency folders are linked; with ``files`` (a full copy) its files
    are listed as well."""
    for current, dirs, names in os.walk(root / rel):
        here = Path(current)
        keep = []
        for name in dirs:
            path = here / name
            sub = path.relative_to(root).as_posix()
            if name == ".git":
                continue
            if name in SHARED_DIRS:
                links[sub] = str(path.resolve())
            elif path.is_symlink() or _is_junction(path):
                sig = _sig(path) if files is not None else None
                if sig is not None:
                    files[sub] = sig
            else:
                keep.append(name)
        dirs[:] = keep
        if files is None:
            continue
        for name in names:
            if name == ".git":
                continue
            sig = _sig(here / name)
            if sig is not None:
                files[(here / name).relative_to(root).as_posix()] = sig


def _held(tree: Path, state: dict, rel: str, sig: list) -> bool:
    """The copy already holds the worktree's ``rel``: the state recorded the same signature, not so
    close to its capture that a rewrite could hide behind it (``RACY_NS``), and the copy's file is
    still the one its apply put there (no run changed it since)."""
    if state["files"].get(rel) != sig:
        return False
    if sig[0] == "f" and sig[2] >= int(state.get("taken_ns") or 0) - RACY_NS:
        return False
    held = state["copy"].get(rel)
    return held is not None and _sig(_inside(tree, rel)) == held


class _Waiting:
    """Another request's capture of the same copy, not removed yet (it may still be applied)."""

    def __init__(self, base: Path):
        self.base, self._files = base, None

    @property
    def files(self) -> dict:
        if self._files is None:
            try:
                self._files = _read_json(self.base / LIST_FILE).get("files") or {}
            except Exception:
                self._files = {}
        return self._files


def _waiting_captures(place: CopyPlace, own: Path) -> list[_Waiting]:
    folder = place.test_root / REQUEST_DIR
    found = []
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return found
    for entry in entries:
        base = Path(entry.path)
        if base == own or not entry.is_dir(follow_symlinks=False):
            continue
        try:
            if _read_json(base / LIST_FILE).get("copy") == place.name:
                found.append(_Waiting(base))
        except Exception:
            continue
    return found


def _copy_list(tree: Path, want_links: dict) -> tuple[dict, dict, list]:
    """``(files, links, folders)`` the copy holds now; a link is not followed."""
    files: dict[str, list] = {}
    links: dict[str, str] = {}
    folders: list[str] = []
    for current, dirs, names in os.walk(tree):
        here = Path(current)
        keep = []
        for name in dirs:
            path = here / name
            rel = path.relative_to(tree).as_posix()
            if path.is_symlink() or _is_junction(path):
                if rel in want_links or _is_junction(path):
                    links[rel] = os.readlink(path)
                else:
                    files[rel] = ["l", os.readlink(path)]
            else:
                folders.append(rel)
                keep.append(name)
        dirs[:] = keep
        for name in names:
            files[(here / name).relative_to(tree).as_posix()] = _sig(here / name) or ["x"]
    return files, links, folders


def _remove_entry(path: Path, tree: Path) -> None:
    if path.is_symlink():
        os.unlink(path)
    elif _is_junction(path):
        os.rmdir(path)
    elif path.is_dir():
        storage_fs.remove_managed_tree(path, tree, missing_ok=True)
    elif os.path.lexists(path):
        os.unlink(path)


def _sync(tree: Path, base: Path, wanted: dict, state: dict, worktree: Path | None,
          waiting: list[_Waiting]) -> dict:
    """Make the copy hold exactly what the request saw; returns each file's signature in the copy.
    What the request did not see goes (a deleted or renamed file, a file a run wrote); every file
    the request took is put in, whatever the copy holds; a file it did not take stays while the copy
    still holds it as ``state`` recorded it, else it is taken from the worktree if that is unchanged
    since the request (kept with the request first) and otherwise the apply is refused. Before a
    file of the copy is changed or removed, it is kept for any waiting capture that relies on it.
    Nothing of the request is used up, so an apply cut short can be done again."""
    want_files, want_links = wanted["files"], wanted["links"]
    stored = base / FILES_DIR
    held_files, held_copy = state["files"], state["copy"]
    have_files, have_links, folders = _copy_list(tree, want_links)

    def intact(rel: str) -> bool:
        return have_files.get(rel) is not None and have_files.get(rel) == held_copy.get(rel)

    def keep_for_waiting(rel: str) -> None:
        if not intact(rel):
            return
        for other in waiting:
            target = _inside(other.base / FILES_DIR, rel)
            if other.files.get(rel) == held_files.get(rel) and not os.path.lexists(target):
                _put(_inside(tree, rel), target, have_files[rel])

    for rel, source in have_links.items():
        if want_links.get(rel) != source:
            _remove_entry(_inside(tree, rel), tree)
    for rel in have_files:
        if rel not in want_files:
            keep_for_waiting(rel)
            _remove_entry(_inside(tree, rel), tree)
    for rel in sorted(folders, key=lambda name: name.count("/"), reverse=True):
        try:
            os.rmdir(_inside(tree, rel))            # only an empty folder goes
        except OSError:
            pass
    copy: dict[str, list] = {}
    for rel, sig in want_files.items():
        source, target = _inside(stored, rel), _inside(tree, rel)
        if not os.path.lexists(source):
            if intact(rel) and held_files.get(rel) == sig:
                copy[rel] = have_files[rel]
                continue
            if worktree is None or _sig(_inside(worktree, rel)) != sig:
                raise QueueError(SNAPSHOT_MISSING, f"the request's copy of {rel!r} is gone; request again")
            _put(_inside(worktree, rel), source, sig)   # unchanged in the worktree since the request
        if rel in have_files:
            keep_for_waiting(rel)
        if os.path.lexists(target) or target.is_dir():
            _remove_entry(target, tree)
        _put(source, target, _sig(source) or sig)
        copy[rel] = _sig(target) or ["x"]
    for rel, source in want_links.items():
        target = _inside(tree, rel)
        if have_links.get(rel) == source and os.path.lexists(target):
            continue
        if os.path.lexists(target):
            _remove_entry(target, tree)
        target.parent.mkdir(parents=True, exist_ok=True)
        _link_dir(Path(source), target)
    return copy


def _move_in(place: CopyPlace, base: Path, wanted: dict) -> dict:
    """The first copy: the full capture's files are moved in as the copy. The state naming them is
    written before the move, so an apply cut short after it finds the copy whole and goes on from
    there; cut short before it, the files are still in the capture. Returns that state."""
    stored = base / FILES_DIR
    storage_fs.remove_managed_tree(place.tree, place.test_root, missing_ok=True)
    copy = {}
    for rel in wanted["files"]:
        sig = _sig(_inside(stored, rel))
        if sig is not None:
            copy[rel] = sig
    state = {"files": {rel: wanted["files"][rel] for rel in copy}, "links": {}, "copy": copy,
             "taken_ns": wanted.get("taken_ns") or 0}
    _write_json(place.state_file, state)
    place.tree.parent.mkdir(parents=True, exist_ok=True)
    os.replace(stored, place.tree)
    return state


def apply_snapshot(row: dict, meta: dict) -> Path:
    """Bring the run's test copy to what its request captured, when the run starts; returns the
    copy's folder. No copy yet: a full capture's files become the copy (``_move_in``). A capture of
    changed files whose copy is gone, or a file it needs that nobody kept, is
    ``QueueError(selfcheck_snapshot_missing)``. The state is rewritten only once the copy is whole
    and the capture is not used up, so an apply that fails or is cut short (its run is queued again
    and handed to another worker) leaves a copy that any later apply, this one again included, can
    bring to what its own request saw."""
    place = _meta_place(meta)
    base = Path(row["snapshot_path"])
    worktree = Path(meta["worktree"]) if meta.get("worktree") else None
    try:
        wanted = _read_json(base / LIST_FILE)
    except Exception as exc:
        raise QueueError(SNAPSHOT_MISSING, f"snapshot list unreadable: {type(exc).__name__}") from exc
    with _copy_lock(place):
        try:
            state = _read_state(place)
            if state is None:
                if not wanted.get("full") or not (base / FILES_DIR).is_dir():
                    raise QueueError(SNAPSHOT_MISSING, "the test copy is gone; request again")
                state = _move_in(place, base, wanted)
            copy = _sync(place.tree, base, wanted, state, worktree, _waiting_captures(place, base))
            _write_json(place.state_file, {"files": wanted["files"], "links": wanted["links"], "copy": copy,
                                           "taken_ns": wanted.get("taken_ns") or 0})
        except QueueError:
            raise
        except Exception as exc:
            raise QueueError(SNAPSHOT_FAILED, f"{type(exc).__name__}: {exc}"[:300]) from exc
    return place.tree


def new_run_dir(row: dict, meta: dict) -> Path:
    """The run's own folder (HOME, TMP, caches): ``{work}/test/run/<run>``, empty."""
    path = _meta_place(meta).run_dir(row["self_check_run_id"])
    storage_fs.remove_managed_tree(path, path.parent, missing_ok=True)
    path.mkdir(parents=True)
    return path


def _link_dir(source: Path, target: Path) -> None:
    """A directory link: a symlink, or on Windows without the symlink right a junction.
    Removing the snapshot removes the link only (``shutil.rmtree`` never follows either)."""
    try:
        os.symlink(source, target, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi
        _winapi.CreateJunction(str(source), str(target))


def remove_snapshot_dir(path: str | Path | None) -> None:
    """Remove a request's capture (``{work}/test/req/<run>``) and its run folder
    (``{work}/test/run/<run>``); a legacy snapshot is removed from its old folder.
    Anything else is refused. Raises on failure. The Flow's own folders above the two are opened to
    their owner first: a Flow cleanup that failed half way may have left them without access."""
    if not path:
        return
    base = Path(os.path.abspath(str(path)))
    if base.parent.name == REQUEST_DIR and base.parent.parent.name == TEST_DIR:
        test_root = base.parent.parent
        run = test_root / RUN_DIR / base.name
        allow_owner(test_root.parent, test_root, base.parent, run.parent)
        storage_fs.remove_managed_tree(base, base.parent, missing_ok=True)
        storage_fs.remove_managed_tree(run, run.parent, missing_ok=True)
    elif base.parent.name == LEGACY_SNAPSHOT_DIR:
        storage_fs.remove_managed_tree(base, base.parent, missing_ok=True)
    else:
        raise storage_fs.TreeDeleteRefused("outside_allowed_root")


def _write_meta(base: Path, meta: dict) -> None:
    (base / META_FILE).write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def read_meta(row: dict) -> dict:
    base = Path(row.get("snapshot_path") or "")
    try:
        meta = json.loads((base / META_FILE).read_text(encoding="utf-8"))
    except Exception as exc:
        raise QueueError(SNAPSHOT_MISSING, f"snapshot meta unreadable: {type(exc).__name__}") from exc
    if not isinstance(meta, dict):
        raise QueueError(SNAPSHOT_MISSING, "the snapshot meta is not an object")
    return meta


def snapshot_exists(row: dict) -> bool:
    base = row.get("snapshot_path")
    return bool(base) and (Path(base) / LIST_FILE).is_file() and (Path(base) / META_FILE).is_file()


def cleanup_snapshot(row: dict | None) -> bool:
    """Remove an ended run's capture and run folder; a failure is recorded as ``cleanup_pending``
    for the next maintenance pass, and logged when it is not the error recorded before (every pass tries
    again). True = removed (or nothing to remove). The test copy stays."""
    if not row or not row.get("snapshot_path"):
        return True
    rid = row["self_check_run_id"]
    try:
        remove_snapshot_dir(row["snapshot_path"])
    except Exception as exc:
        error = "snapshot_cleanup_failed %s: %s" % (type(exc).__name__, exc)
        stored = None
        try:
            stored = db_runs.set_cleanup_result(rid, cleanup_pending=True, cleanup_error=error)
        except Exception:
            _log.warning("selfcheck %s: recording snapshot cleanup failure failed", rid, exc_info=True)
        if stored is None or stored["cleanup_error"] != row.get("cleanup_error"):
            _log.warning("selfcheck %s: %s", rid, error)
        return False
    if row.get("cleanup_pending"):
        db_runs.set_cleanup_result(rid, cleanup_pending=False, cleanup_error=None)
    return True
