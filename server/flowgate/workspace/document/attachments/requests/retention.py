"""Retention, recovery and orphan cleanup of staged AI attachment upload requests.

Split out of ``service.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import hashlib
import os
import time
import uuid
from pathlib import Path
from typing import Optional

from flowgate.workspace.document.attachments.repository import attachment_upload_requests as db
from flowgate.infra.db.connection import now_iso

from flowgate.workspace.document.attachments.constants import (
    ATTACH_COPY_CHUNK_BYTES,
)
from flowgate.workspace.document.attachments.requests.staging import (
    BACKUP_NAME, ORPHAN_GRACE_SEC, _O_BINARY, _emit, _hash_file, _inside_jail, _remove_staging, _valid_id, logger,
    staged_path, staging_copies, staging_roots,
)


def _remove_backup(project_id: str, request_id: str) -> None:
    """Delete the kept previous file from both places, the older one first."""
    for directory in reversed(staging_copies(project_id, request_id)):
        backup = _inside_jail(directory, project_id) / BACKUP_NAME
        if backup.exists() and not backup.is_symlink():
            backup.unlink()


def _copy_plain(src: Path, dest: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    fd = os.open(str(dest), os.O_CREAT | os.O_EXCL | os.O_WRONLY | _O_BINARY)
    try:
        with open(src, "rb") as fh:
            while True:
                chunk = fh.read(ATTACH_COPY_CHUNK_BYTES)
                if not chunk:
                    break
                size += len(chunk)
                digest.update(chunk)
                os.write(fd, chunk)
        os.fsync(fd)
    finally:
        os.close(fd)
    return digest.hexdigest(), size


def _restore_backup(backup: Path, existing_path: Path) -> None:
    """Put the previous bytes back at the existing name (copy next to it, then atomic replace)."""
    restore_tmp = existing_path.parent / f".aur-restore-{uuid.uuid4().hex[:12]}.part"
    _copy_plain(backup, restore_tmp)
    os.replace(restore_tmp, existing_path)


def expire_due(now: Optional[str] = None) -> int:
    now = now or now_iso()
    expired = 0
    for row in db.list_expired_pending(now):
        updated = db.transition(row["request_id"], (db.STATUS_PENDING,), db.STATUS_EXPIRED,
                                error_code="attachment_request_expired")
        if updated is None:
            continue
        expired += 1
        _remove_staging(row["project_id"], row["request_id"])
        _emit(updated)
    for row in db.list_expired_backups(now):
        try:
            _remove_backup(row["project_id"], row["request_id"])
            db.clear_backup(row["request_id"], row["backup_path"])
            _remove_staging(row["project_id"], row["request_id"])
        except Exception:
            logger.warning("attachment backup expiry failed for %s", row["request_id"], exc_info=True)
    return expired


def recover() -> int:
    """Startup: an approval a dead process left in ``approving`` never committed (the registry
    change and the status change are one transaction), so the request goes back to pending.
    An overwrite whose file was replaced before the crash gets its previous bytes back."""
    from flowgate.workspace.document.attachments.locator import resolve_attach_dir, resolve_registered_attachment
    from flowgate.workspace.document.attachments.registry import registry_get

    recovered = 0
    for row in db.list_by_status(db.STATUS_APPROVING):
        try:
            doc_id = row.get("final_doc_id")
            if doc_id:
                from flowgate.workspace.document.repository import documents as db_documents

                doc = db_documents.get_by_id(doc_id)
                if doc is not None:
                    room = resolve_attach_dir(doc)
                    temp = room / (row.get("approve_temp_name") or f".aur-{row['request_id']}.part")
                    if temp.is_file() and not temp.is_symlink():
                        temp.unlink()
                    if row.get("decision") == "overwrite":
                        backup = staged_path(row["project_id"], row["request_id"], BACKUP_NAME)
                        existing = registry_get(doc_id, row["filename"])
                        if existing is not None and backup.is_file():
                            _reg, path = resolve_registered_attachment(doc, row["filename"], require_file=False)
                            current_sha = _hash_file(path)[0] if path.is_file() else None
                            backup_sha = _hash_file(backup)[0]
                            if current_sha != existing.get("content_sha256") and backup_sha == existing.get("content_sha256"):
                                _restore_backup(backup, path)
                        _remove_backup(row["project_id"], row["request_id"])
            reverted = db.transition(row["request_id"], (db.STATUS_APPROVING,), db.STATUS_PENDING,
                                     decided_by=None, decided_at=None, decision=None, final_doc_id=None,
                                     approve_phase=None, approve_temp_name=None,
                                     error_code="attachment_request_interrupted")
            if reverted:
                recovered += 1
                _emit(reverted)
        except Exception:
            logger.warning("attachment request recovery failed for %s", row.get("request_id"), exc_info=True)
    return recovered


def sweep_orphans(project_id: str, now_ts: Optional[float] = None) -> int:
    """Staged directories no open request owns (an intake cut off half-way, a row a Flow
    deletion cascaded away) are removed after a grace period; an approved overwrite's backup
    stays until its own retention ends."""
    roots = [root for root in staging_roots(project_id) if root.is_dir() and not root.is_symlink()]
    if not roots:
        return 0
    now_ts = now_ts if now_ts is not None else time.time()
    keep = db.known_staging_ids(project_id)
    backups = db.known_backup_paths(project_id)
    removed = set()
    from flowgate.infra.storage import paths as storage_paths

    for entry in [child for root in roots for child in root.iterdir()]:
        if entry.is_symlink() or not entry.is_dir() or not _valid_id(entry.name) or entry.name in keep:
            continue
        # The row names the backup in either place; a removal reaches both, so either name keeps it.
        kept = any(storage_paths.to_storage_relative(folder / BACKUP_NAME, project_id) in backups
                   for folder in staging_copies(project_id, entry.name))
        try:
            age = now_ts - entry.stat().st_mtime
        except OSError:
            continue
        if age < ORPHAN_GRACE_SEC:
            continue
        _remove_staging(project_id, entry.name, keep_backup=kept)
        removed.add(entry.name)
    return len(removed)
