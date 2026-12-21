"""Snapshot capture: limits, the source tree scan, hashing and copying, and the snapshot manifest.

``materialization`` re-exports every name defined here.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Iterable

from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.source.snapshot.request import SnapshotRequestError
from flowgate.ai.source.source_common import (
    EXCLUDED_DIR_NAMES, EXCLUDED_DIR_PREFIXES, EXCLUDED_FILE_NAMES, locator_roots, redact_error_text,
)

SNAPSHOT_SCHEMA = 1
SNAPSHOT_OWNER = "flowgate.source-snapshot"
SNAPSHOT_NAMESPACE = "source-snapshots"
JOURNAL_OWNER = "snapshot"  # delete journal owner (storage_fs.JOURNAL_OWNERS)
# Reserved system user seeded by migration 038 (see services/q_service.py AI_SYSTEM_USER);
# every users(user_id) FK in this environment is guaranteed to resolve it. Snapshot audit
# events with no real human/AI-run actor record this instead of a free-text label, so
# workflow_events.actor_user_id (NOT NULL REFERENCES users(user_id)) never rejects the insert.
SYSTEM_ACTOR_USER_ID = "u-system"
from flowgate.shared import fixed_tuning as _fixed_tuning  # noqa: E402 -- sweep timings are fixed in code
SNAPSHOT_TTL_HOURS = max(1, int(os.getenv("FLOWGATE_SNAPSHOT_TTL_HOURS", "24")))
SNAPSHOT_SWEEP_INTERVAL_SECONDS = max(
    60, int(_fixed_tuning.override("FLOWGATE_SNAPSHOT_SWEEP_INTERVAL_SECONDS") or "900")
)
SNAPSHOT_MAX_FILES = max(1, int(os.getenv("FLOWGATE_SNAPSHOT_MAX_FILES", "20000")))
SNAPSHOT_MAX_FILE_BYTES = max(
    1, int(os.getenv("FLOWGATE_SNAPSHOT_MAX_FILE_BYTES", str(100 * 1024 * 1024)))
)
SNAPSHOT_MAX_TOTAL_BYTES = max(
    1, int(os.getenv("FLOWGATE_SNAPSHOT_MAX_TOTAL_BYTES", str(500 * 1024 * 1024)))
)
SNAPSHOT_CLEANUP_MAX_ATTEMPTS = max(
    1, int(_fixed_tuning.override("FLOWGATE_SNAPSHOT_CLEANUP_MAX_ATTEMPTS") or "5")
)
ORPHAN_GRACE_SECONDS = max(
    60, int(_fixed_tuning.override("FLOWGATE_SNAPSHOT_ORPHAN_GRACE_SECONDS") or "3600")
)

INTERNAL_GARBAGE_NAMES = frozenset({
    "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".tox", ".nox", ".cache", ".parcel-cache", ".turbo",
    "build", "dist", "htmlcov", "coverage", "coverage_html_report", "tmp", "temp",
})

_ID_RE = re.compile(r"\Asnap_[A-Za-z0-9_-]+\Z")
def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_time(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def public_failure_reason(exc: BaseException, row: dict | None) -> str:
    """The only form of an exception that may be stored in failure_reason/cleanup_last_error.

    Authored SnapshotRequestError messages keep their text; any other exception (the
    PermissionError/OSError a copy, scan, or rmtree raises embeds the live worktree or
    scratch path in str(exc)) is reduced to its type plus a path-scrubbed message.
    """
    if isinstance(exc, SnapshotRequestError):
        text = str(exc.message)
    else:
        text = f"{type(exc).__name__}: {exc}"
    return redact_error_text(text, locator_roots(row))[:1000]


def _is_reparse_or_symlink(path: Path, st: os.stat_result | None = None) -> bool:
    try:
        if path.is_symlink():
            return True
        current = st or path.lstat()
        flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        return bool(getattr(current, "st_file_attributes", 0) & flag)
    except OSError:
        return True


def _safe_relative(raw: object) -> str:
    value = str(raw or "").strip().replace("\\", "/")
    if not value or value == "." or "\x00" in value or any(ord(ch) < 32 for ch in value):
        raise SnapshotRequestError(422, "invalid_paths", "snapshot paths must be normal relative paths")
    posix = PurePosixPath(value)
    windows = PureWindowsPath(value)
    if (
        posix.is_absolute()
        or windows.is_absolute()
        or windows.drive
        or value.startswith("//")
        or any(part in ("", ".", "..") or ":" in part for part in value.split("/"))
        or ".." in posix.parts
    ):
        raise SnapshotRequestError(422, "invalid_paths", "snapshot paths must stay inside the worktree")
    return posix.as_posix().rstrip("/")


def _excluded_reason(relative: str) -> str | None:
    parts = PurePosixPath(relative).parts
    for part in parts:
        if part in EXCLUDED_DIR_NAMES or part.startswith(EXCLUDED_DIR_PREFIXES):
            return "excluded_directory"
    if parts and parts[-1] in EXCLUDED_FILE_NAMES:
        return "excluded_file"
    return None


def _snapshot_namespace(row: dict, *, create: bool) -> Path:
    if not _ID_RE.fullmatch(str(row.get("snapshot_id") or "")):
        raise SnapshotRequestError(409, "snapshot_identity_invalid", "snapshot id is not filesystem-safe")
    token_root = Path(token_service.scratch_dir_path(row["project_id"], row["token_id"]))
    try:
        token_resolved = token_root.resolve(strict=True)
    except OSError as exc:
        raise SnapshotRequestError(409, "snapshot_scratch_unavailable", "token scratch directory is unavailable") from exc
    if not token_resolved.is_dir() or _is_reparse_or_symlink(token_root):
        raise SnapshotRequestError(409, "snapshot_scratch_unavailable", "token scratch directory is not a normal directory")
    namespace = token_resolved / SNAPSHOT_NAMESPACE
    if create:
        try:
            namespace.mkdir(exist_ok=True)
        except OSError as exc:
            raise SnapshotRequestError(409, "snapshot_scratch_unavailable", "snapshot namespace could not be created") from exc
    if namespace.exists():
        if not namespace.is_dir() or _is_reparse_or_symlink(namespace):
            raise SnapshotRequestError(409, "snapshot_scratch_unavailable", "snapshot namespace is unsafe")
        if namespace.resolve(strict=True).parent != token_resolved:
            raise SnapshotRequestError(409, "snapshot_scratch_unavailable", "snapshot namespace escaped token scratch")
    return namespace


def snapshot_path(row: dict) -> Path:
    return _snapshot_namespace(row, create=False) / row["snapshot_id"]


def _ensure_inside(root: Path, candidate: Path) -> Path:
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, ValueError) as exc:
        raise SnapshotRequestError(422, "snapshot_path_escape", "resolved path leaves the group worktree") from exc
    return resolved


def _same_file_state(left: os.stat_result, right: os.stat_result) -> bool:
    if (
        int(left.st_size), int(left.st_mtime_ns), int(left.st_mode)
    ) != (
        int(right.st_size), int(right.st_mtime_ns), int(right.st_mode)
    ):
        return False
    left_identity = (int(getattr(left, "st_dev", 0)), int(getattr(left, "st_ino", 0)))
    right_identity = (int(getattr(right, "st_dev", 0)), int(getattr(right, "st_ino", 0)))
    # Some Windows filesystems report zero inode/device through DirEntry.stat().
    return not all(left_identity + right_identity) or left_identity == right_identity


def _assert_safe_chain(root: Path, relative: str) -> Path:
    current = root
    for part in PurePosixPath(relative).parts:
        current = current / part
        try:
            st = current.lstat()
        except OSError as exc:
            raise SnapshotRequestError(422, "snapshot_path_missing", f"requested path does not exist: {relative}") from exc
        if _is_reparse_or_symlink(current, st):
            raise SnapshotRequestError(422, "snapshot_link_blocked", f"symlink/junction/reparse path is not allowed: {relative}")
    return _ensure_inside(root, current)


def _collect_tree(
    root: Path, start: Path, directories: list[str], files: list[tuple[str, os.stat_result]],
    excluded: list[dict],
) -> None:
    try:
        entries = sorted(os.scandir(start), key=lambda item: item.name.casefold())
    except OSError as exc:
        raise SnapshotRequestError(422, "snapshot_scan_failed", f"cannot scan requested directory: {start.name}") from exc
    for entry in entries:
        path = Path(entry.path)
        try:
            relative = path.relative_to(root).as_posix()
            st = entry.stat(follow_symlinks=False)
        except (OSError, ValueError) as exc:
            raise SnapshotRequestError(422, "snapshot_scan_failed", "source changed while snapshot paths were scanned") from exc
        if _is_reparse_or_symlink(path, st):
            excluded.append({"path": relative, "reason": "symlink_or_reparse"})
            continue
        reason = _excluded_reason(relative)
        if stat.S_ISDIR(st.st_mode):
            if reason:
                excluded.append({"path": relative, "reason": reason})
                continue
            _ensure_inside(root, path)
            directories.append(relative)
            _collect_tree(root, path, directories, files, excluded)
        elif stat.S_ISREG(st.st_mode):
            if reason:
                excluded.append({"path": relative, "reason": reason})
                continue
            _ensure_inside(root, path)
            files.append((relative, st))
        else:
            raise SnapshotRequestError(422, "snapshot_special_file", f"special filesystem entry is not allowed: {relative}")


def _collect_scope(row: dict, root: Path) -> tuple[list[str], list[tuple[str, os.stat_result]], list[dict]]:
    directories: list[str] = []
    files: list[tuple[str, os.stat_result]] = []
    excluded: list[dict] = []
    scope = row["scope"]
    raw_paths = row.get("requested_paths") or []
    paths = [_safe_relative(raw) for raw in raw_paths]
    if scope == "whole_source":
        _collect_tree(root, root, directories, files, excluded)
    elif scope == "directory":
        relative = paths[0]
        if _excluded_reason(relative):
            raise SnapshotRequestError(422, "snapshot_path_excluded", f"requested directory is excluded: {relative}")
        target = _assert_safe_chain(root, relative)
        if not target.is_dir():
            raise SnapshotRequestError(422, "snapshot_scope_mismatch", "directory scope requires a directory")
        directories.append(relative)
        _collect_tree(root, target, directories, files, excluded)
    else:
        for relative in paths:
            if _excluded_reason(relative):
                raise SnapshotRequestError(422, "snapshot_path_excluded", f"requested file is excluded: {relative}")
            target = _assert_safe_chain(root, relative)
            try:
                st = target.lstat()
            except OSError as exc:
                raise SnapshotRequestError(422, "snapshot_path_missing", f"requested path does not exist: {relative}") from exc
            if _is_reparse_or_symlink(target, st):
                raise SnapshotRequestError(422, "snapshot_link_blocked", f"linked files are not allowed: {relative}")
            if not stat.S_ISREG(st.st_mode):
                raise SnapshotRequestError(422, "snapshot_scope_mismatch", f"{scope} requires regular files")
            files.append((relative, st))
    files.sort(key=lambda item: item[0])
    directories[:] = sorted(set(directories))
    excluded.sort(key=lambda item: (item["path"], item["reason"]))
    if scope == "single_file" and len(files) != 1:
        raise SnapshotRequestError(422, "snapshot_scope_mismatch", "single_file requires exactly one regular file")
    if scope == "selected_files" and len(files) != len(paths):
        raise SnapshotRequestError(422, "snapshot_scope_mismatch", "every selected path must be a regular file")
    return directories, files, excluded


def _check_limits(files: list[tuple[str, os.stat_result]]) -> None:
    if len(files) > SNAPSHOT_MAX_FILES:
        raise SnapshotRequestError(413, "snapshot_file_limit", f"snapshot exceeds {SNAPSHOT_MAX_FILES} files")
    total = 0
    for relative, st in files:
        size = int(st.st_size)
        if size > SNAPSHOT_MAX_FILE_BYTES:
            raise SnapshotRequestError(413, "snapshot_file_size_limit", f"file exceeds snapshot byte limit: {relative}")
        total += size
        if total > SNAPSHOT_MAX_TOTAL_BYTES:
            raise SnapshotRequestError(413, "snapshot_total_size_limit", "snapshot exceeds total byte limit")


def _read_hash(path: Path, expected: os.stat_result) -> tuple[str, int]:
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    digest = hashlib.sha256()
    count = 0
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or not _same_file_state(opened, expected):
            raise SnapshotRequestError(409, "snapshot_source_changed", "source changed while snapshot was being built")
        with os.fdopen(fd, "rb", closefd=False) as source:
            while True:
                chunk = source.read(1024 * 1024)
                if not chunk:
                    break
                count += len(chunk)
                if count > SNAPSHOT_MAX_FILE_BYTES:
                    raise SnapshotRequestError(413, "snapshot_file_size_limit", f"file grew beyond snapshot byte limit: {path.name}")
                digest.update(chunk)
    finally:
        os.close(fd)
    try:
        after = path.lstat()
    except OSError as exc:
        raise SnapshotRequestError(409, "snapshot_source_changed", "source disappeared while snapshot was being built") from exc
    if _is_reparse_or_symlink(path, after) or not _same_file_state(after, expected):
        raise SnapshotRequestError(409, "snapshot_source_changed", "source changed while snapshot was being built")
    return digest.hexdigest(), count


def _copy_and_hash(source: Path, target: Path, expected: os.stat_result) -> tuple[str, int]:
    target.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(source, flags)
    digest = hashlib.sha256()
    count = 0
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or not _same_file_state(opened, expected):
            raise SnapshotRequestError(409, "snapshot_source_changed", "source changed while snapshot was being copied")
        with os.fdopen(fd, "rb", closefd=False) as src, target.open("xb") as dst:
            while True:
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                count += len(chunk)
                if count > SNAPSHOT_MAX_FILE_BYTES:
                    raise SnapshotRequestError(413, "snapshot_file_size_limit", f"file grew beyond snapshot byte limit: {source.name}")
                dst.write(chunk)
                digest.update(chunk)
            dst.flush()
    finally:
        os.close(fd)
    try:
        after = source.lstat()
    except OSError as exc:
        raise SnapshotRequestError(409, "snapshot_source_changed", "source disappeared while snapshot was being copied") from exc
    if _is_reparse_or_symlink(source, after) or not _same_file_state(after, expected):
        raise SnapshotRequestError(409, "snapshot_source_changed", "source changed while snapshot was being copied")
    try:
        os.chmod(target, stat.S_IMODE(expected.st_mode))
    except OSError:
        pass
    return digest.hexdigest(), count


def _fingerprint(entries: Iterable[dict]) -> str:
    digest = hashlib.sha256()
    for item in sorted(entries, key=lambda value: value["path"]):
        digest.update(item["path"].encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(item["size"]).encode("ascii"))
        digest.update(b"\0")
        digest.update(item["sha256"].encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def _current_fingerprint(root: Path, row: dict) -> tuple[str, list[dict]]:
    """Content fingerprint of the requested scope in the live worktree.

    Every file is re-read and re-hashed on every call. Stat metadata (size, mtime) is not
    evidence of unchanged content: a same-length edit followed by an mtime restore keeps
    both identical, so reusing a baseline hash on a stat match would miss a real change
    and report a stale snapshot as active.
    """
    _, files, _ = _collect_scope(row, root)
    _check_limits(files)
    entries: list[dict] = []
    total = 0
    for relative, st in files:
        sha, size = _read_hash(root / PurePosixPath(relative), st)
        total += size
        if total > SNAPSHOT_MAX_TOTAL_BYTES:
            raise SnapshotRequestError(413, "snapshot_total_size_limit", "snapshot exceeds total byte limit")
        entries.append({"path": relative, "size": size, "mtime_ns": int(st.st_mtime_ns), "sha256": sha})
    return _fingerprint(entries), entries


def _excluded_summary(excluded: list[dict]) -> dict:
    return {
        "policy": {
            "directory_names": sorted(EXCLUDED_DIR_NAMES),
            "directory_prefixes": list(EXCLUDED_DIR_PREFIXES),
            "file_names": sorted(EXCLUDED_FILE_NAMES),
            "links": "all symlink/junction/reparse entries",
        },
        "count": len(excluded),
        "paths": excluded[:200],
        "paths_truncated": len(excluded) > 200,
    }


def _readme(row: dict, revision: str, fingerprint: str, created_at: str, excluded: list[dict]) -> str:
    requested = row.get("requested_paths") or []
    paths = "\n".join(f"  - {path}" for path in requested) or "  - (whole source)"
    return f"""# FlowGate Scratch Snapshot

This directory is a disposable snapshot.

- This is NOT the source of truth.
- The actual source of truth is the FlowGate current worktree.
- Changes made inside this directory are NOT persistent.
- Never copy modified scratch files back to the worktree/main.
- All persistent source/document changes MUST use FlowGate CRUD/tools
  (write_source_file, patch_source_file, or remove_source_file).
- Test/build results executed here only validate this snapshot.
- If the FlowGate worktree changes after this snapshot was created, this snapshot may be stale.
- This directory may be automatically deleted.
- Do not treat files here as final deliverables unless explicitly requested.
- Snapshot-to-worktree/main promotion, upload, commit, merge, and sync are prohibited.

## Provenance

- snapshot_id: {row["snapshot_id"]}
- created_at: {created_at}
- source_kind: current_worktree
- scope: {row["scope"]}
- source_revision: {revision}
- worktree_fingerprint: {fingerprint}
- excluded_entries: {len(excluded)}
- requested_paths:
{paths}
"""


def _write_json(path: Path, payload: dict) -> None:
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, sort_keys=True, indent=2)
        handle.write("\n")
        handle.flush()
    temporary.replace(path)


def _manifest(row: dict, revision: str, dirty: bool, fingerprint: str, entries: list[dict],
              copied_bytes: int, excluded: list[dict], created_at: str, expires_at: str) -> dict:
    return {
        "schema": SNAPSHOT_SCHEMA,
        "owner": SNAPSHOT_OWNER,
        "snapshot_id": row["snapshot_id"],
        "project_id": row["project_id"],
        "group_id": row["group_id"],
        "run_id": row["run_id"],
        "token_id": row["token_id"],
        "provider_id": row["provider_id"],
        "source_kind": "current_worktree",
        "scope": row["scope"],
        "requested_paths": row.get("requested_paths") or [],
        "reason": row["reason"],
        "purpose": row["purpose"],
        "created_at": created_at,
        "expires_at": expires_at,
        "source_revision": revision,
        "source_dirty": dirty,
        "source_fingerprint": fingerprint,
        "worktree_fingerprint": fingerprint,
        "fingerprint": {
            "algorithm": "sha256(path NUL size NUL content-sha256 LF)",
            "entries": entries,
        },
        "copied_file_count": len(entries),
        "copied_byte_size": copied_bytes,
        "excluded": _excluded_summary(excluded),
        "stale": False,
        "stale_detected_at": None,
    }


def _manifest_owned(manifest: object, row: dict) -> bool:
    expected = {
        "schema": SNAPSHOT_SCHEMA,
        "owner": SNAPSHOT_OWNER,
        "snapshot_id": row["snapshot_id"],
        "project_id": row["project_id"],
        "group_id": row["group_id"],
        "run_id": row["run_id"],
        "token_id": row["token_id"],
        "source_kind": "current_worktree",
    }
    return isinstance(manifest, dict) and all(
        manifest.get(key) == value for key, value in expected.items())


def _load_manifest(path: Path, row: dict) -> dict:
    if _is_reparse_or_symlink(path):
        raise SnapshotRequestError(409, "snapshot_integrity_error", "snapshot directory is a link/reparse point")
    try:
        resolved = path.resolve(strict=True)
        if resolved.parent != path.parent.resolve(strict=True) or not resolved.is_dir():
            raise ValueError("not a direct child")
        manifest_path = resolved / "snapshot.json"
        if _is_reparse_or_symlink(manifest_path):
            raise ValueError("linked manifest")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise SnapshotRequestError(409, "snapshot_integrity_error", "snapshot manifest is missing or invalid") from exc
    if not _manifest_owned(manifest, row):
        raise SnapshotRequestError(409, "snapshot_integrity_error", "snapshot manifest ownership does not match")
    # The payload roots are checked without following links: a ``source`` swapped for a
    # symlink/junction to another directory would otherwise pass here (is_dir() follows
    # it) and let freshness/status report a tree that access/run reject as
    # ``snapshot_locator_invalid``.
    source = resolved / "source"
    readme = resolved / "README.md"
    if _is_reparse_or_symlink(source) or _is_reparse_or_symlink(readme):
        raise SnapshotRequestError(409, "snapshot_integrity_error", "snapshot payload root is a link/reparse point")
    if not source.is_dir() or not readme.is_file():
        raise SnapshotRequestError(409, "snapshot_integrity_error", "snapshot payload is incomplete")
    return manifest
