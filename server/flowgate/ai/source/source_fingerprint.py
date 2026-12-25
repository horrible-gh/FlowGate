"""Source fingerprint: the one scan, exclusion and hash rule set for a Group worktree.

moved here from the Source Bundle materializer so the
Test Basis no longer depends on Bundles; the earlier implementation removed Source Bundle itself and this
module is now the only owner of these rules. Three measurements share them:

* ``inspect_source`` -- Live Probe: hash the worktree in place (decision paths: run
  finalize, manual result submission, TSR gate).
* ``copy_measured`` -- copy the worktree into a run's disposable root and fingerprint the
  bytes actually copied, in one read (a spec run's preparing phase).
* ``memo_lookup`` -- display paths: the last measured fingerprint while every scanned path,
  size and mtime is unchanged. It never hashes; a miss is "not measured", not a measurement.
* ``measured_tree`` -- a display path that must show a changed source (the scenario window): the same
  recall, and one measurement when it misses, so an unchanged tree is never hashed again.
* ``measure_commit`` -- a commit's tree (``CommitTree``: an ended card attempt's result), measured
  as a clean checkout of it under the same rules; ``commit_memo`` recalls it, and ``measured_commit``
  (display paths) measures a commit once when nothing is remembered: a commit never changes.
"""
from __future__ import annotations
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import hashlib
import logging
import os
import re
import stat
import threading
import time
import uuid
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath

from flowgate.workspace.project.repository import groups as db_groups
from flowgate.delivery.gate import run_folders
from flowgate.delivery.gate.merge import review as git_service
from flowgate.ai.source.source_common import (
    EXCLUDED_DIR_NAMES, EXCLUDED_DIR_PREFIXES, EXCLUDED_FILE_NAMES,
)

# The scan/exclusion/hash rules are the ones Source Bundle v1 captured with (kept when Bundle
# was removed), so a fingerprint over the same tree is the same value. A code file whose name
# holds a secret word (``credentials.py``) is no longer left out (``_secret_name``); the
# version stays v1 because only a tree holding such a file measures differently, and that
# tree's fingerprint changes by itself -- a new version would stale every stored Basis.
POLICY_VERSION = "source-fingerprint-v1"

def _limit(name: str, default: int) -> int:
    raw = os.getenv(name) or str(default)
    return max(1, int(raw))


MAX_FILES = _limit("FLOWGATE_SOURCE_MAX_FILES", 20000)
MAX_FILE_BYTES = _limit("FLOWGATE_SOURCE_MAX_FILE_BYTES", 100 * 1024 * 1024)
MAX_TOTAL_BYTES = _limit("FLOWGATE_SOURCE_MAX_TOTAL_BYTES", 500 * 1024 * 1024)
MEASURE_SECONDS = _limit("FLOWGATE_SOURCE_MEASURE_SECONDS", 120)
# The longest a window waits for a measurement of its own (``measured_tree``).
DISPLAY_MEASURE_SECONDS = 20


def _saved_or(key: str, fallback: int) -> int:
    """The limit saved on the System > AI run screen, else the module value above (the
    environment at import, or the default) -- read on every scan, so a save applies at once."""
    from flowgate.account.settings.system import runtime_values
    saved = runtime_values.stored_int(key)
    return fallback if saved is None else saved


def max_files() -> int:
    return _saved_or("source_max_files", MAX_FILES)


def max_total_bytes() -> int:
    return _saved_or("source_max_total_bytes", MAX_TOTAL_BYTES)


def measure_seconds() -> int:
    return _saved_or("source_measure_seconds", MEASURE_SECONDS)


# Exact secret file names and key/certificate suffixes: left out whatever the name's case.
_SECRET = re.compile(
    r"^(?:\.env(?:\..*)?|\.netrc|\.npmrc|\.pypirc|credentials|credentials\.json|"
    r"service-account\.json|service_account\.json|secrets|id_(?:rsa|dsa|ecdsa|ed25519))$"
    r"|\.(?:pem|key|p12|pfx|p8|crt|cer|jks|keystore)$", re.IGNORECASE,
)
# A secret word inside a longer name (``db-credentials.yaml``, ``app.secrets``) marks a data
# file or directory. On a code file (``credentials.py``, ``secret_redaction.ts``) the word
# names what the code handles: leaving it out of a run's copy broke every import of it, so
# a code suffix exempts a file name from this rule (never from ``_SECRET``).
_SECRET_WORD = re.compile(
    r"(?:^|[._-])(?:credentials?|secrets?|private[-_]key|certificates?)(?:[._-]|$)", re.IGNORECASE,
)
_CODE_SUFFIXES = frozenset({
    ".py", ".pyi", ".pyw", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts",
    ".vue", ".svelte", ".go", ".rs", ".java", ".kt", ".kts", ".scala", ".groovy", ".rb",
    ".php", ".cs", ".fs", ".vb", ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".m",
    ".mm", ".swift", ".dart", ".lua", ".ex", ".exs", ".erl", ".hs", ".clj",
})


def _secret_name(name: str, is_dir: bool) -> bool:
    if _SECRET.search(name):
        return True
    if not _SECRET_WORD.search(name):
        return False
    return is_dir or PurePosixPath(name).suffix.lower() not in _CODE_SUFFIXES


class SourceFingerprintError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


def _safe_name(value: str) -> str:
    value = str(value)
    if "\\" in value:
        raise SourceFingerprintError("unsafe_path", "unsafe source path")
    if not value or value.startswith("/") or PureWindowsPath(value).drive or ":" in value:
        raise SourceFingerprintError("unsafe_path", "unsafe source path")
    if any(part in ("", ".", "..") or any(ord(c) < 32 for c in part) for part in value.split("/")):
        raise SourceFingerprintError("unsafe_path", "unsafe source path")
    return value


def _linked(st) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(
        getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


# The execute bits a run's copy carries (``_keep_mode``) change what a Case can run, so on
# POSIX they are part of the fingerprint, the memo's scan signature and the unchanged-file
# check. Windows has no execute bit: it synthesizes one from the file extension
# (.bat/.cmd/.exe/.com) in Path.lstat()/os.fstat() but not in DirEntry.stat(), and the
# copy keeps no mode there, so the bits are ignored.
_EXEC_BITS = 0 if os.name == "nt" else 0o111


def _exec_bits(st) -> int:
    return stat.S_IMODE(st.st_mode) & _EXEC_BITS


def _mode(st) -> int:
    # Content is pinned by the hash; of the execute bits only the real ones count.
    return (st.st_mode & ~0o111) | _exec_bits(st)


def _same(a, b) -> bool:
    if (_mode(a), a.st_size, a.st_mtime_ns) != (_mode(b), b.st_size, b.st_mtime_ns):
        return False
    a_identity = (int(getattr(a, "st_dev", 0)), int(getattr(a, "st_ino", 0)))
    b_identity = (int(getattr(b, "st_dev", 0)), int(getattr(b, "st_ino", 0)))
    # Some Windows filesystems report zero inode/device through DirEntry.stat().
    return not all(a_identity + b_identity) or a_identity == b_identity


def _check_time(deadline):
    if time.monotonic() > deadline:
        raise SourceFingerprintError("build_timeout", "source measurement exceeded its time ceiling")


def resolve_worktree(project_id: str, group_id: str) -> Path:
    group = db_groups.get_by_id(group_id)
    if group is None or group.get("project_id") != project_id:
        raise SourceFingerprintError("group_worktree_unavailable", "group is not in the requested project")
    root, reason = git_service.effective_src_root_ex(project_id, group_id)
    if root is None:
        raise SourceFingerprintError("group_worktree_unavailable", f"exact group worktree unavailable ({reason})")
    root = Path(root)
    try:
        st = root.lstat()
        if _linked(st) or not stat.S_ISDIR(st.st_mode) or not git_service._worktree_link_ok(root):
            raise SourceFingerprintError("group_worktree_unavailable", "exact group worktree is unsafe")
        return root.resolve(strict=True)
    except OSError as exc:
        raise SourceFingerprintError("group_worktree_unavailable", "exact group worktree unavailable") from exc


def _identity(root: Path, deadline):
    """``(revision, dirty)`` of the worktree. Git gets all the time the measurement has left, so a busy disk makes it
    slow or ``build_timeout``, never a revision that seems missing."""
    _check_time(deadline)
    timeout = max(1, int(deadline - time.monotonic()))
    head = git_service._run_git(["rev-parse", "HEAD"], cwd=root, timeout=timeout)
    _check_time(deadline)
    timeout = max(1, int(deadline - time.monotonic()))
    status = git_service._run_git(["status", "--porcelain", "-z", "--untracked-files=all"], cwd=root, timeout=timeout)
    _check_time(deadline)
    if head.returncode or status.returncode or not head.stdout.strip():
        raise SourceFingerprintError("revision_unavailable", "worktree revision unavailable")
    return head.stdout.strip(), bool(status.stdout)


def _excluded(relative: str, is_dir: bool) -> bool:
    name = PurePosixPath(relative).name
    # The two retired Bundle store names stay excluded: part of source-fingerprint-v1.
    if name in EXCLUDED_DIR_NAMES or (is_dir and name in {"source-bundles", "source-bundle-scratch"}) or name.startswith(EXCLUDED_DIR_PREFIXES):
        return True
    if is_dir:
        return _secret_name(name, True)
    parts = PurePosixPath(relative).parts
    return (name in EXCLUDED_FILE_NAMES or _secret_name(name, False)
            or any(_secret_name(part, True) for part in parts[:-1]))


def excluded(path: str) -> bool:
    """Whether the exclusion policy leaves the source-relative ``path`` out of every measure."""
    parts = path.split("/")
    return (any(_excluded("/".join(parts[:end]), True) for end in range(1, len(parts)))
            or _excluded(path, False))


def _scan(root: Path, deadline):
    files = []
    dirs = []
    pending = [("", root)]
    total = 0
    file_limit, total_limit = max_files(), max_total_bytes()
    while pending:
        _check_time(deadline)
        prefix, directory = pending.pop()
        try:
            children = list(os.scandir(directory))
        except OSError as exc:
            raise SourceFingerprintError("source_changed", "source directory changed during scan") from exc
        for child in children:
            relative = _safe_name(f"{prefix}/{child.name}" if prefix else child.name)
            try:
                st = child.stat(follow_symlinks=False)
            except OSError as exc:
                raise SourceFingerprintError("source_changed", "source entry changed during scan") from exc
            is_dir = stat.S_ISDIR(st.st_mode)
            if _excluded(relative, is_dir):
                continue
            if _linked(st):
                raise SourceFingerprintError("unsafe_path", "source contains a symlink or reparse point")
            if is_dir:
                dirs.append((relative, st))
                pending.append((relative, Path(child.path)))
            elif stat.S_ISREG(st.st_mode):
                if st.st_size > MAX_FILE_BYTES:
                    raise SourceFingerprintError("file_limit", "source single file limit exceeded")
                files.append((relative, st))
                total += st.st_size
                if len(files) > file_limit or total > total_limit:
                    raise SourceFingerprintError("resource_limit", "source resource limit exceeded")
            else:
                raise SourceFingerprintError("unsafe_path", "source contains a special file")
    return sorted(files), sorted(dirs)


def _safe_file(root: Path, relative: str, expected):
    path = root
    for part in PurePosixPath(_safe_name(relative)).parts:
        path = path / part
        try:
            st = path.lstat()
        except OSError as exc:
            raise SourceFingerprintError("source_changed", "source path disappeared") from exc
        if _linked(st):
            raise SourceFingerprintError("unsafe_path", "source path became a link")
    if not stat.S_ISREG(st.st_mode) or not _same(st, expected):
        raise SourceFingerprintError("source_changed", "source changed during capture")
    try:
        path.resolve(strict=True).relative_to(root)
    except (OSError, ValueError) as exc:
        raise SourceFingerprintError("unsafe_path", "source escaped worktree") from exc
    return path


def _hash_file(root, relative, expected, deadline, target=None, *, durable=True, gated=True):
    """Hash one scanned file; with ``target`` also copy the very bytes hashed.

    ``durable`` fsyncs the copy. A run's disposable root is removed after the run, so it
    skips the fsync.
    ``gated`` opens the document write check for ``target`` here. ``copy_measured`` opens
    it once over the whole run copy (a tree scope) and passes ``gated=False``: one check
    per file walked every document row twice under the path mutex (~6 s on stg) and a
    ~6,400-file copy outran the measurement ceiling (build_timeout).
    """
    with (document_write_ports.write_paths([target]) if gated else nullcontext()):
        source = _safe_file(root, relative, expected)
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(source, flags)
        except OSError as exc:
            raise SourceFingerprintError("source_changed", "source could not be opened safely") from exc
        digest = hashlib.sha256()
        count = 0
        try:
            opened = os.fstat(fd)
            if not stat.S_ISREG(opened.st_mode) or not _same(opened, expected):
                raise SourceFingerprintError("source_changed", "source changed before read")
            if target is not None:
                target.parent.mkdir(parents=True, exist_ok=True)
            with os.fdopen(fd, "rb", closefd=False) as stream:
                with (target.open("xb") if target is not None else open(os.devnull, "wb")) as out:
                    while True:
                        _check_time(deadline)
                        chunk = stream.read(1024 * 1024)
                        if not chunk:
                            break
                        count += len(chunk)
                        if count > MAX_FILE_BYTES:
                            raise SourceFingerprintError("file_limit", "source file grew beyond limit")
                        digest.update(chunk)
                        if target is not None:
                            out.write(chunk)
                    if target is not None and durable:
                        out.flush()
                        os.fsync(out.fileno())
            if not _same(os.fstat(fd), expected) or not _same(source.lstat(), expected):
                raise SourceFingerprintError("source_changed", "source changed while reading")
        finally:
            os.close(fd)
        item = {"path": relative, "size": count, "sha256": digest.hexdigest()}
        # The mode was checked unchanged around the read (``_same``), so it is the read's.
        if _exec_bits(expected):
            item["exec"] = format(_exec_bits(expected), "03o")
        return item


def _fingerprint(entries, directories=()):
    """Paths, sizes and byte hashes; a file's execute bits only when it has any, so a
    tree with no executable file keeps the value it always had."""
    h = hashlib.sha256()
    for name, _st in directories:
        h.update(b"D\\0")
        h.update(name.encode("utf-8"))
        h.update(b"\\n")
    for item in entries:
        h.update(item["path"].encode("utf-8"))
        h.update(b"\0")
        h.update(str(item["size"]).encode("ascii"))
        h.update(b"\0")
        h.update(item["sha256"].encode("ascii"))
        if item.get("exec"):
            h.update(b"\0x")
            h.update(item["exec"].encode("ascii"))
        h.update(b"\n")
    return h.hexdigest()


def inspect_source(root: Path, deadline):
    started = time.monotonic()
    before = _identity(root, deadline)
    scan_started = time.monotonic()
    files, dirs = _scan(root, deadline)
    scan_duration_ms = int((time.monotonic() - scan_started) * 1000)
    hash_started = time.monotonic()
    entries = [_hash_file(root, name, st, deadline) for name, st in files]
    fingerprint_duration_ms = int((time.monotonic() - hash_started) * 1000)
    if _identity(root, deadline) != before:
        raise SourceFingerprintError("source_changed", "worktree revision changed during capture")
    after_files, after_dirs = _scan(root, deadline)
    if ([(x[0], _exec_bits(x[1])) for x in files] != [(x[0], _exec_bits(x[1])) for x in after_files]
            or [x[0] for x in dirs] != [x[0] for x in after_dirs]):
        # A chmod after a file was hashed changes neither its bytes nor its mtime.
        raise SourceFingerprintError("source_changed", "source tree changed during capture")
    return {"source_revision": before[0], "source_dirty": before[1],
            "content_fingerprint": _fingerprint(entries, dirs), "entries": entries,
            "files": files, "dirs": dirs,
            "scan_duration_ms": scan_duration_ms,
            "fingerprint_duration_ms": fingerprint_duration_ms,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "bytes_hashed": sum(item["size"] for item in entries)}


# ── measurements with a memo ──────────────────────────────────────

_MEMO: dict[str, tuple[str, dict]] = {}
_MEMO_GUARD = threading.Lock()
_MEMO_LIMIT = 64


def _scan_signature(files, dirs) -> str:
    h = hashlib.sha256()
    for name, st in files:
        # chmod leaves size and mtime alone, so the execute bits are signed too.
        h.update(f"F\0{name}\0{st.st_size}\0{st.st_mtime_ns}\0{_exec_bits(st):o}\n".encode("utf-8"))
    for name, _st in dirs:
        h.update(f"D\0{name}\n".encode("utf-8"))
    return h.hexdigest()


def _measured(inspected: dict) -> dict:
    return {"exclusion_policy_version": POLICY_VERSION,
            "content_fingerprint": inspected["content_fingerprint"],
            "hashes": {entry["path"]: entry["sha256"] for entry in inspected["entries"]},
            # What Git records as executable (100755): the owner's bit. The other bits follow the umask.
            "executables": {entry["path"] for entry in inspected["entries"]
                            if int(entry.get("exec") or "0", 8) & stat.S_IXUSR},
            "source_revision": inspected["source_revision"],
            "source_dirty": inspected["source_dirty"]}


def _remember(root: Path, files, dirs, measured: dict) -> None:
    key = str(root)
    with _MEMO_GUARD:
        _MEMO.pop(key, None)
        if len(_MEMO) >= _MEMO_LIMIT:
            _MEMO.pop(next(iter(_MEMO)))
        _MEMO[key] = (_scan_signature(files, dirs), measured)


def forget(root: Path | None = None) -> None:
    with _MEMO_GUARD:
        if root is None:
            _MEMO.clear()
            _COMMIT_MEMO.clear()
        else:
            _MEMO.pop(str(root), None)


def measure(root: Path, *, seconds: int | None = None) -> dict:
    """Live Probe of ``root`` (decision paths). Remembers the result for display paths. ``seconds``: a time limit
    other than the saved one."""
    inspected = inspect_source(root, time.monotonic() + (measure_seconds() if seconds is None else seconds))
    measured = _measured(inspected)
    _remember(root, inspected["files"], inspected["dirs"], measured)
    return measured


def memo_lookup(root: Path) -> dict | None:
    """The last measurement of ``root`` if nothing scanned changed since; never hashes.

    A missing memo, a changed path list, size, mtime or execute bit, or a scan failure is ``None``:
    the caller shows "not measured" instead of measuring on a display request.
    """
    with _MEMO_GUARD:
        hit = _MEMO.get(str(root))
    if hit is None:
        return None
    try:
        files, dirs = _scan(root, time.monotonic() + measure_seconds())
    except SourceFingerprintError:
        return None
    return hit[1] if hit[0] == _scan_signature(files, dirs) else None


_ONCE_LOCKS: dict[str, threading.Lock] = {}


def _measured_once(key: str, recall, measure_now) -> dict:
    """``recall()``, or ``measure_now()`` when nothing is remembered. Concurrent requests for one ``key`` wait for a
    single measurement and recall it."""
    hit = recall()
    if hit is not None:
        return hit
    with _MEMO_GUARD:
        lock = _ONCE_LOCKS.setdefault(key, threading.Lock())
    with lock:
        hit = recall()
        if hit is not None:
            return hit
        try:
            return measure_now()
        finally:
            with _MEMO_GUARD:
                if _ONCE_LOCKS.get(key) is lock:
                    _ONCE_LOCKS.pop(key)


def measured_tree(root: Path) -> dict:
    """``root`` as it is now for a window: the last measurement while nothing scanned changed since (``memo_lookup``),
    else one measurement of at most ``DISPLAY_MEASURE_SECONDS``. Raises as ``measure``."""
    return _measured_once("tree:" + str(root), lambda: memo_lookup(root),
                          lambda: measure(root, seconds=min(measure_seconds(), DISPLAY_MEASURE_SECONDS)))


def _keep_mode(copied: Path, st) -> None:
    """Give a run copy the source file's permission bits, so an executable helper the
    Case invokes still runs from the copy. Windows has no execute bit and a copied
    read-only flag would only stop the disposable root from being removed, so it is left."""
    if os.name != "nt":
        os.chmod(copied, stat.S_IMODE(st.st_mode) & 0o777)


def copy_measured(root: Path, target: Path) -> dict:
    """Copy ``root`` into ``target`` and fingerprint exactly the bytes copied (one read).

    The scan, exclusion, link/special refusal and limits are the Live Probe's, so dirty
    and untracked work is in the copy and in its fingerprint. Each file is hashed as it is
    copied and checked unchanged (size, mtime, mode -- on POSIX with the execute bits)
    around the read; a file changed or chmod-ed mid-copy is ``source_changed``. The copy
    keeps the scanned mode, whose execute bits are in the fingerprint. A file created after
    the scan is simply not in the copy -- the fingerprint describes what the run executes,
    not the live tree after it.
    The git revision and dirty flag are display facts read once before the copy.
    """
    deadline = time.monotonic() + measure_seconds()
    started = time.monotonic()
    revision, dirty = _identity(root, deadline)
    files, dirs = _scan(root, deadline)
    entries = []
    # One write check for the whole copy (as remote_tool_delete._delete_tree does), not one per
    # file: every folder and file below is created inside ``target``.
    with document_write_ports.write_paths([], trees=[target]):
        target.mkdir(parents=True, exist_ok=False)
        for name, _st in dirs:
            (target / PurePosixPath(name)).mkdir(parents=True, exist_ok=True)
        for name, st in files:
            copied = target / PurePosixPath(name)
            entries.append(_hash_file(root, name, st, deadline, copied, durable=False, gated=False))
            _keep_mode(copied, st)
    inspected = {"source_revision": revision, "source_dirty": dirty,
                 "content_fingerprint": _fingerprint(entries, dirs), "entries": entries}
    measured = _measured(inspected)
    _remember(root, files, dirs, measured)
    return {**measured, "metrics": {"file_count": len(entries),
                                    "byte_size": sum(item["size"] for item in entries),
                                    "duration_ms": int((time.monotonic() - started) * 1000)}}


# ── a commit's tree ───────────────────────────────────────────────

@dataclass(frozen=True)
class CommitTree:
    """A commit whose tree is the source to measure: an ended card attempt's result (``result_commit``, else its
    ``input_commit``), whose own tree is gone or no longer its own. ``repo`` is a worktree of the repository that
    holds the commit (the Group worktree); it is only read. ``tmp_root`` is where its tree is unpacked while it is
    measured: the folder of the Flow's run folders (``run_folders.tmp_root``)."""
    repo: Path
    commit: str
    tmp_root: Path


# Commits never change, so a measured commit stays measured: keyed by the commit's full id.
_COMMIT_MEMO: dict[str, dict] = {}


def _git_timeout(deadline) -> int:
    return max(1, int(deadline - time.monotonic()))


def _commit_key(source: CommitTree) -> str:
    return str(source.commit).strip().lower()


def commit_memo(source: CommitTree) -> dict | None:
    """The measurement of ``source``'s commit if one was made (``measure_commit``); never checks anything out."""
    with _MEMO_GUARD:
        return _COMMIT_MEMO.get(_commit_key(source))


def changed_paths(repo: Path, before: str, after: str) -> list[str]:
    """The paths that differ (bytes or execute bit) between two commits of the repository ``repo`` is a worktree of,
    both names of a renamed file. Read only. ``revision_unavailable``: the repository cannot compare them (it does not hold one of them);
    ``build_timeout``: Git did not finish."""
    done = git_service._run_git(["diff", "--name-only", "-z", "--no-renames", "--no-ext-diff", "--no-textconv",
                                 before, after, "--"], cwd=repo, timeout=30)
    if done.returncode < 0:
        raise SourceFingerprintError("build_timeout", "commits could not be compared in time")
    if done.returncode:
        raise SourceFingerprintError("revision_unavailable", "commits could not be compared")
    return [path for path in done.stdout.split("\0") if path]


def uncommitted_paths(repo: Path) -> list[str]:
    """The paths of the worktree ``repo`` that differ from its commit, new files included and files Git ignores left
    out. Read only. Raises as ``changed_paths``."""
    paths: list[str] = []
    for args in (["diff", "--name-only", "-z", "--no-renames", "--no-ext-diff", "--no-textconv", "HEAD", "--"],
                 ["ls-files", "--others", "--exclude-standard", "-z", "--"]):
        done = git_service._run_git(["--no-optional-locks", *args], cwd=repo, timeout=30)
        if done.returncode:
            raise SourceFingerprintError("revision_unavailable", "uncommitted files could not be listed")
        paths += [path for path in done.stdout.split("\0") if path]
    return paths


def commit_at(repo: Path, at: datetime | None, branch: str | None = None) -> str | None:
    """The commit ``branch`` (the one checked out in the worktree ``repo`` when None) was at, at the time ``at`` (now
    when None): the newest one of its first-parent history committed by then. None when that history begins later. Read
    only. Raises as ``changed_paths``."""
    before = [] if at is None else [
        "--before=" + at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")]
    done = git_service._run_git(["log", "-1", "--first-parent", "--format=%H", *before,
                                 "refs/heads/" + branch if branch else "HEAD", "--"], cwd=repo, timeout=30)
    if done.returncode < 0:
        raise SourceFingerprintError("build_timeout", "the history could not be read in time")
    if done.returncode:
        raise SourceFingerprintError("revision_unavailable", "the history could not be read")
    return done.stdout.strip() or None


def changed_since(root: Path, before: dict) -> list[str]:
    """The source paths whose bytes or execute bit differ between the measurement ``before`` and the worktree ``root``
    now, both names of a renamed file. The files are the ones the fingerprint is made of, not the ones Git reports: an
    uncommitted, an untracked and an ignored file are listed alike. The last measurement of ``root`` is recalled while
    it still fits. Raises as ``measure``."""
    now = memo_lookup(root) or measure(root)

    def held(measured: dict) -> set[tuple]:
        return {(path, sha, path in measured["executables"]) for path, sha in measured["hashes"].items()}

    return sorted({path for path, _sha, _executable in held(before) ^ held(now)})


def measured_commit(source: CommitTree) -> dict:
    """``source``'s commit as measured once (display paths). A commit never changes, so the first request that finds
    no memo measures it (``measure_commit``) -- also the first one after a restart -- and every later one reuses that.
    Concurrent requests for one commit wait for a single measurement. Raises as ``measure_commit``."""
    return _measured_once("commit:" + _commit_key(source), lambda: commit_memo(source),
                          lambda: measure_commit(source))


def measure_commit(source: CommitTree) -> dict:
    """The fingerprint of ``source.commit``'s tree, as ``measure`` gives it for a checkout of that commit.

    The tree is checked out through a temporary index (``GIT_INDEX_FILE``) into a run folder of the Flow
    (``source.tmp_root``), so the repository's own index, HEAD and worktree are never touched and no Git lock is
    taken; Git's temp folder (TMPDIR / TMP / TEMP, also a checkout filter's) is in that folder too. The tree is
    scanned, excluded and hashed by the same rules and the folder removed. ``source_revision`` is the commit,
    ``source_dirty`` False.
    Execute bits: ``checkout-index`` writes a file exactly as the ``git worktree add`` that made a card attempt's tree
    did -- an executable (100755) 0777, any other 0666, less the process umask that both inherit from the server --
    so the commit carries the execute bits that tree had for the same bytes (0755 under umask 022, 0700 under
    umask 077). Nothing is re-moded: forcing Git's 0755 would differ from that tree under any other umask.
    A commit the repository does not hold, or a tree that cannot be checked out, is ``revision_unavailable``.
    """
    deadline = time.monotonic() + measure_seconds()
    _check_time(deadline)
    found = git_service._run_git(["rev-parse", "--verify", "--quiet", str(source.commit) + "^{commit}"],
                                 cwd=source.repo, timeout=min(30, _git_timeout(deadline)))
    commit = (found.stdout or "").strip().lower()
    if found.returncode or not commit:
        raise SourceFingerprintError("revision_unavailable", "commit unavailable")
    try:
        folder = run_folders.make_in(source.tmp_root, "commit", uuid.uuid4().hex)
    except OSError as exc:
        raise SourceFingerprintError("revision_unavailable", "commit tree could not be checked out") from exc
    try:
        # resolved: the hash step holds every file inside the resolved root (``_safe_file``)
        scratch = folder.resolve()
        tree = scratch / "tree"
        tmp = scratch / "tmp"
        try:
            tmp.mkdir()
        except OSError as exc:
            raise SourceFingerprintError("revision_unavailable", "commit tree could not be checked out") from exc
        env = {"GIT_INDEX_FILE": str(scratch / "index"), "TMPDIR": str(tmp), "TMP": str(tmp), "TEMP": str(tmp)}
        for args in (["read-tree", commit], ["checkout-index", "--all", "--force", "--prefix=" + tree.as_posix() + "/"]):
            _check_time(deadline)
            done = git_service._run_git(args, cwd=source.repo, timeout=_git_timeout(deadline), extra_env=env)
            if done.returncode:
                raise SourceFingerprintError("revision_unavailable", "commit tree could not be checked out")
        tree.mkdir(exist_ok=True)  # a commit with no file checks nothing out
        files, dirs = _scan(tree, deadline)
        entries = [_hash_file(tree, name, st, deadline, gated=False) for name, st in files]
    finally:
        run_folders.remove(folder)
    measured = _measured({"source_revision": commit, "source_dirty": False,
                          "content_fingerprint": _fingerprint(entries, dirs), "entries": entries})
    with _MEMO_GUARD:
        # under the full id, and under the name it was asked by when that is another (an abbreviated id)
        for key in dict.fromkeys((commit, _commit_key(source))):
            _COMMIT_MEMO.pop(key, None)
            if len(_COMMIT_MEMO) >= _MEMO_LIMIT:
                _COMMIT_MEMO.pop(next(iter(_COMMIT_MEMO)))
            _COMMIT_MEMO[key] = measured
    return measured
