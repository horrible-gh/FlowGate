"""Commit reflection storage (migration 219).

``commit_reflections``       one row per (card, commit): the commit kind, ``recorded`` or ``unrecorded``.
``commit_reflection_files``  one row per changed file of a recorded commit: M/A/D, the path (display text and
                             Git's exact bytes as base64) and the sha256 of the before / after content.

The before / after bytes live once per content hash in the project storage (``blob_path``): the same
content written by any number of commits is one file. Contents are written and read in fixed-size chunks
(``CHUNK_BYTES``), so no file is ever held whole in memory, whatever its size.

The unrecorded journal (``journal_unrecorded``) is the last resort of a commit whose reflection row could not
be written at all (no table, the DB write failing): one JSON file per (card, commit) under the storage root,
written once. The reads list it as ``unrecorded``.

What a reflection says of its commit is written once and then only read: nothing here changes that part of a row,
deletes a row or touches a journal entry, and no route does either. Only what a rewind did to the commit is added later
(``mark_removed``, ``mark_replaced``).
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import BinaryIO, Iterable, Iterator, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.infra.storage import paths as storage_paths
from flowgate.infra.storage import records

COMMIT_KINDS = ("work", "merge", "conflict_resolution", "revert")
STATUSES = ("recorded", "unrecorded")
CHANGE_TYPES = ("M", "A", "D")
# The cards whose attempt merges lines instead of handing in a result (``graph_revision_nodes.node_type``).
MERGING_NODE_TYPES = ("join", "subflow_end")
TABLE = "commit_reflections"
FILES_TABLE = "commit_reflection_files"
CHUNK_BYTES = 1024 * 1024
_SHA256_LEN = 64
_JOURNAL_DIR = "_unrecorded"
_O_NOFOLLOW = os.O_NOFOLLOW if hasattr(os, "O_NOFOLLOW") else 0

_cr = tables.commit_reflections.c
_f = tables.commit_reflection_files.c
_a = tables.graph_node_attempts.c
_gr = tables.graph_runs.c
_rn = tables.graph_revision_nodes.c


def available() -> bool:
    store = get_store()
    return store.table_exists(TABLE) and store.table_exists(FILES_TABLE)


# ── content blobs ───────────────────────────────────────────────────────────

def _safe(part: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in str(part or "")) or "_"


def _reflections_root(project_id: Optional[str]) -> Path:
    """Where new contents and journal entries are written."""
    return records.folder(storage_paths.get_storage_root(project_id), records.COMMIT_REFLECTIONS)


def _older_reflections_root(project_id: Optional[str]) -> Path:
    return records.older_folder(storage_paths.get_storage_root(project_id), records.COMMIT_REFLECTIONS)


def _blob_copies(project_id: str, sha256: str) -> tuple[Path, Path]:
    if len(sha256 or "") != _SHA256_LEN or any(c not in "0123456789abcdef" for c in sha256):
        raise ValueError("invalid content hash")
    name = Path(_safe(project_id), "objects", sha256[:2], sha256)
    return _reflections_root(project_id) / name, _older_reflections_root(project_id) / name


def blob_path(project_id: str, sha256: str) -> Path:
    """Where the content is read."""
    return records.pick(*_blob_copies(project_id, sha256))


def put_blob_stream(project_id: str, stream: BinaryIO, size: int) -> tuple[str, bytes]:
    """Store exactly ``size`` bytes read from ``stream`` once per content hash, chunk by chunk.

    Returns ``(sha256, the first 8000 bytes)`` (the head tells a binary file). An existing blob is never
    rewritten. Raises ``EOFError`` when the stream ends early (nothing is stored then)."""
    temp_dir = _reflections_root(project_id) / _safe(project_id) / "objects" / "tmp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp = temp_dir / f".{os.getpid()}.{os.urandom(6).hex()}.tmp"
    descriptor = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW, 0o600)
    digest, head, remaining = hashlib.sha256(), b"", int(size)
    try:
        with os.fdopen(descriptor, "wb") as out:
            while remaining > 0:
                chunk = stream.read(min(CHUNK_BYTES, remaining))
                if not chunk:
                    raise EOFError("content stream ended early")
                digest.update(chunk)
                out.write(chunk)
                if len(head) < 8000:
                    head += chunk[:8000 - len(head)]
                remaining -= len(chunk)
            out.flush()
            os.fsync(out.fileno())
        name = digest.hexdigest()
        target = _blob_copies(project_id, name)[0]
        if target.is_file():
            temp.unlink(missing_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(temp, 0o444)
            os.replace(temp, target)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return name, head


def put_blob(project_id: str, data: bytes) -> str:
    """Store ``data`` once per content hash; returns the hash."""
    import io
    return put_blob_stream(project_id, io.BytesIO(data), len(data))[0]


def verified_blob(project_id: str, sha256: Optional[str]) -> Optional[Path]:
    """The stored file of ``sha256`` after its hash is checked again (read in chunks); None for no content
    (a new file's before, a deleted file's after)."""
    if not sha256:
        return None
    target = blob_path(project_id, sha256)
    digest = hashlib.sha256()
    with open(target, "rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_BYTES), b""):
            digest.update(chunk)
    if digest.hexdigest() != sha256:
        raise ValueError("stored content does not match its hash")
    return target


def iter_file(path: Path) -> Iterator[bytes]:
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_BYTES), b""):
            yield chunk


def read_head(path: Path, limit: int) -> bytes:
    with open(path, "rb") as stream:
        return stream.read(limit)


def read_blob(project_id: str, sha256: Optional[str]) -> Optional[bytes]:
    """The whole stored bytes of ``sha256`` (small contents and tests; the routes stream instead)."""
    target = verified_blob(project_id, sha256)
    return target.read_bytes() if target is not None else None


# ── unrecorded journal ──────────────────────────────────────────────────────

def _journal_roots(project_id: Optional[str], *, older: bool = False) -> list[Path]:
    of_project = _older_reflections_root if older else _reflections_root
    of_root = records.older_folder if older else records.folder
    roots: list[Path] = []
    for candidate in (project_id, None):
        try:
            root = of_project(candidate) / _JOURNAL_DIR
        except Exception:
            continue
        if root not in roots:
            roots.append(root)
    fallback = of_root(storage_paths.default_storage_root(), records.COMMIT_REFLECTIONS) / _JOURNAL_DIR
    if fallback not in roots:
        roots.append(fallback)
    return roots


def _read_journal_roots(project_id: Optional[str]) -> list[Path]:
    return _journal_roots(project_id) + _journal_roots(project_id, older=True)


def journal_unrecorded(*, project_id: Optional[str], group_id: str, node_key: str, commit_sha: str,
                       commit_kind: str, doc_id: Optional[str], attempt_id: Optional[str], error_code: str,
                       line_no: Optional[int] = None, source_node_key: Optional[str] = None) -> Path:
    """Write once (an existing entry stays) the commit whose reflection row could not be stored."""
    entry = {"project_id": project_id, "group_id": group_id, "node_key": node_key or "", "commit_sha": commit_sha,
             "commit_kind": commit_kind, "doc_id": doc_id, "attempt_id": attempt_id, "error_code": error_code,
             "line_no": line_no, "source_node_key": source_node_key, "created_at": now_iso()}
    last: Optional[BaseException] = None
    name = Path(_safe(group_id), _safe(node_key or ""), f"{_safe(commit_sha)}.json")
    for root in _read_journal_roots(project_id):
        try:
            if (root / name).is_file():
                return root / name
        except OSError as exc:
            last = exc
    for root in _journal_roots(project_id):
        target = root / name
        try:
            if target.is_file():
                return target
            target.parent.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW, 0o444)
            with os.fdopen(descriptor, "w", encoding="utf-8") as out:
                json.dump(entry, out, ensure_ascii=False)
                out.flush()
                os.fsync(out.fileno())
            return target
        except FileExistsError:
            return target
        except OSError as exc:                                         # this root unwritable: the next one
            last = exc
    raise last or OSError("no journal root")


def journal_entries(project_id: Optional[str], group_id: str, node_key: str) -> list[dict]:
    """The card's journaled unrecorded commits (every storage root that may hold them)."""
    out: dict[str, dict] = {}
    for root in _read_journal_roots(project_id):
        folder = root / _safe(group_id) / _safe(node_key or "")
        if not folder.is_dir():
            continue
        for item in sorted(folder.glob("*.json")):
            try:
                entry = json.loads(item.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                entry = {"commit_sha": item.stem, "error_code": "journal_unreadable"}
                entry.update(group_id=group_id, node_key=node_key or "")
            if entry.get("group_id") == group_id and (entry.get("node_key") or "") == (node_key or ""):
                out.setdefault(str(entry.get("commit_sha")), entry)
    return list(out.values())


# ── rows ────────────────────────────────────────────────────────────────────

def get(group_id: str, node_key: str, commit_sha: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.commit_reflections)
        .where(_cr.group_id == group_id, _cr.node_key == (node_key or ""), _cr.commit_sha == commit_sha))


def insert(*, project_id: str, group_id: str, node_key: str, commit_sha: str, parent_sha: Optional[str],
           commit_kind: str, status: str, error_code: Optional[str], subject: Optional[str],
           doc_id: Optional[str], attempt_id: Optional[str], files: Iterable[dict], line_no: Optional[int] = None,
           source_node_key: Optional[str] = None, created_at: Optional[str] = None,
           removed_operation_id: Optional[str] = None, removed_at: Optional[str] = None) -> Optional[dict]:
    """One reflection and its files in one transaction. An existing (card, commit) row wins: returns it.
    ``line_no`` / ``source_node_key``: the line a join's merge brought in and the last card of that line."""
    if commit_kind not in COMMIT_KINDS or status not in STATUSES:
        raise ValueError("invalid commit kind or status")
    files = list(files)
    store = get_store()
    with store.transaction():
        existing = get(group_id, node_key, commit_sha)
        if existing:
            return existing
        store._execute(sa.insert(tables.commit_reflections).values(
            project_id=project_id, group_id=group_id, node_key=node_key or "", commit_sha=commit_sha,
            parent_sha=parent_sha, commit_kind=commit_kind, status=status, error_code=error_code,
            subject=(subject or "")[:500] or None, doc_id=doc_id, attempt_id=attempt_id, file_count=len(files),
            created_at=created_at or now_iso(), line_no=line_no, source_node_key=source_node_key,
            removed_operation_id=removed_operation_id, removed_at=removed_at))
        row = get(group_id, node_key, commit_sha)
        if row is None:
            raise RuntimeError("commit reflection row not readable after insert")
        for item in files:
            if item["change_type"] not in CHANGE_TYPES:
                raise ValueError("invalid change type")
            store._execute(sa.insert(tables.commit_reflection_files).values(
                reflection_id=row["id"], path=item["path"], path_b64=item["path_b64"],
                change_type=item["change_type"], before_sha256=item.get("before_sha256"),
                before_size=item.get("before_size"), after_sha256=item.get("after_sha256"),
                after_size=item.get("after_size"), is_binary=1 if item.get("is_binary") else 0))
    return row


def card_rows(group_id: str, node_key: str) -> list[dict]:
    """The card's reflections, newest commit first."""
    return get_store()._fetch_all(
        sa.select(tables.commit_reflections)
        .where(_cr.group_id == group_id, _cr.node_key == (node_key or "")).order_by(_cr.id.desc()))


def group_rows(group_id: str) -> list[dict]:
    """The reflections of every card of the Flow, newest commit first."""
    return get_store()._fetch_all(
        sa.select(tables.commit_reflections).where(_cr.group_id == group_id).order_by(_cr.id.desc()))


def replaced_commits(group_id: str) -> dict[str, str]:
    """``{old commit: new commit}`` of every card's commits that were laid on a moved branch again."""
    rows = get_store()._fetch_all(
        sa.select(_cr.commit_sha, _cr.replaced_by_sha)
        .where(_cr.group_id == group_id, _cr.replaced_by_sha.is_not(None)).order_by(_cr.id))
    return {row["commit_sha"]: row["replaced_by_sha"] for row in rows}


def mark_removed(reflection_id: int, operation_id: str, removed_at: str) -> None:
    """The commit is no longer in the source: the operation that took it out, and when. The first mark stays."""
    get_store()._execute(
        sa.update(tables.commit_reflections).where(_cr.id == reflection_id, _cr.removed_at.is_(None))
        .values(removed_operation_id=operation_id, removed_at=removed_at))


def mark_replaced(reflection_id: int, commit_sha: str, operation_id: str) -> None:
    """The commit was laid on a moved branch again as ``commit_sha``, which has a row of its own: not removed."""
    get_store()._execute(
        sa.update(tables.commit_reflections).where(_cr.id == reflection_id)
        .values(replaced_by_sha=commit_sha, removed_operation_id=operation_id))


def files_of(reflection_ids: list[int]) -> list[dict]:
    if not reflection_ids:
        return []
    return get_store()._fetch_all(
        sa.select(tables.commit_reflection_files).where(_f.reflection_id.in_(list(reflection_ids)))
        .order_by(_f.reflection_id.desc(), _f.path_b64))


def card_file(group_id: str, node_key: str, file_id: int) -> Optional[dict]:
    """One file row joined with its reflection, only when it belongs to this card."""
    return get_store()._fetch_one(
        sa.select(tables.commit_reflection_files, _cr.project_id, _cr.group_id, _cr.node_key, _cr.commit_sha,
                  _cr.commit_kind, _cr.status)
        .select_from(tables.commit_reflection_files)
        .join(tables.commit_reflections, _cr.id == _f.reflection_id)
        .where(_f.id == int(file_id), _cr.group_id == group_id, _cr.node_key == (node_key or "")))


def card_attempt_commits(group_id: str, node_key: str) -> list[dict]:
    """The card's attempts with the commits the Graph made for them (independent of the reflection rows):
    ``result_commit`` (the card's work commit unless it equals ``input_commit``) and ``integrated_commit``
    (its merge or conflict resolution in the group branch). ``node_type``: of a card of ``MERGING_NODE_TYPES`` both
    name the tip of its line after the merges, whoever committed it."""
    return get_store()._fetch_all(
        sa.select(_a.attempt_id, _a.input_commit, _a.result_commit, _a.integrated_commit, _a.created_at, _a.ended_at,
                  _rn.node_type)
        .select_from(tables.graph_node_attempts)
        .join(tables.graph_runs, _gr.run_id == _a.run_id)
        .outerjoin(tables.graph_revision_nodes, sa.and_(
            _rn.group_id == _gr.group_id, _rn.revision_no == _a.revision_no, _rn.node_key == _a.node_key))
        .where(_gr.group_id == group_id, _a.node_key == (node_key or "")).order_by(_a.created_at))
