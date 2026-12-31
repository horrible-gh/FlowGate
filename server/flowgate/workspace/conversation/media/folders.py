"""Where the files a Flow's messages carry are kept, and the writes of them beside the Flow guard."""
from __future__ import annotations

import logging
import os
from datetime import datetime
from pathlib import Path

from flowgate.infra.db.connection import after_commit, get_store, is_transient_failure
from flowgate.infra.storage import paths as storage_paths
from flowgate.infra.storage import records
from flowgate.shared import ai_run_ports
from flowgate.workspace.document.attachments.naming import sanitize_path_component

MEDIA_KINDS = (records.MESSAGE_IMAGES, records.MESSAGE_AUDIO, records.MESSAGE_TEXTS)
IMAGES, AUDIO, TEXTS = MEDIA_KINDS
STAGING_FOLDER = "message_uploads"      # no Flow in its path: an identifier change neither moves nor removes it


def locations(root: Path, kind: str, project_id: str, flow_id: str, *name: str) -> tuple[Path, Path]:
    """``(records path, older path)`` of a Flow's folder of ``kind``, or of the file ``name`` in it."""
    return records.locations(root, kind, sanitize_path_component(project_id), sanitize_path_component(flow_id), *name)


def _staging_folder(root: Path, project_id: str) -> Path:
    return root / "runtime" / STAGING_FOLDER / sanitize_path_component(project_id)


def _safe(path: Path, root: Path, project_id: str) -> bool:
    from flowgate.workspace.document.attachments.locator import within_storage_jail
    from flowgate.workspace.document.attachments.requests import service as attachments

    return within_storage_jail(path, project_id) and attachments._no_links(path, root)


def stage(project_id: str, name: str, data: bytes, unsafe: Exception) -> Path:
    """Write ``data`` outside every Flow folder; the upload moves it into place under the Flow guard."""
    root = storage_paths.get_storage_root(project_id)
    path = _staging_folder(root, project_id) / name
    if not _safe(path, root, project_id):
        raise unsafe
    path.parent.mkdir(parents=True, exist_ok=True)
    if not _safe(path, root, project_id):
        raise unsafe
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
                 | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def sweep_staged(prefix: str, cutoff: datetime) -> None:
    """Remove the staged files of ``prefix`` a stopped server left behind, not newer than ``cutoff``."""
    from flowgate.workspace.project.repository import projects

    logger = logging.getLogger(__name__)
    for project in projects.list_projects():
        project_id = project["project_id"]
        try:
            root = storage_paths.get_storage_root(project_id)
            folder = _staging_folder(root, project_id)
            if not folder.is_dir() or not _safe(folder, root, project_id):
                continue
            for path in folder.glob(prefix + "*"):
                if path.lstat().st_mtime <= cutoff.timestamp():
                    path.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001 -- one project never stops the sweep
            logger.warning("staged upload sweep failed project_id=%s", project_id, exc_info=True)


def flow_write(flow_id: str, body, *, gone: Exception, busy: Exception, before=None):
    """``body`` under the Flow guard; raises ``gone`` for a Flow renamed meanwhile and ``busy`` for a lock not had."""
    try:
        return ai_run_ports.flow_write(flow_id, body, gone=gone, busy=busy, before=before)
    except Exception as exc:
        if exc is gone or exc is busy or not is_transient_failure(exc):
            raise
        raise busy from exc


class _FlowGone(Exception):
    """The Flow of an expired upload is no longer there."""


def expire(flow_id: str, delete, discard) -> bool:
    """Remove one expired upload: ``delete()`` answers how many rows it deleted, ``discard()`` removes its files.

    The files go after the commit (a failed one leaves them with their row) and before the Flow guard is let go. A Flow
    that is gone has nothing to be serialized with: a plain transaction."""
    removed, failed = [], []

    def drop():
        try:
            discard()
            removed.append(flow_id)
        except OSError as exc:
            failed.append(exc)

    def body():
        if delete() == 1:
            after_commit(drop)

    try:
        ai_run_ports.flow_write(flow_id, body, gone=_FlowGone(), busy=TimeoutError(f"Flow lock not had: {flow_id}"))
    except _FlowGone:
        with get_store().transaction():
            body()
    if failed:
        raise failed[0]
    return bool(removed)
