"""numbering_jobs queue worker — single-process polling mode."""
from __future__ import annotations

import threading
import time
import logging
from pathlib import Path
from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.workspace.project.repository import numbering_jobs as db_jobs
from flowgate.workspace.project.numbering.migration_service import process_job

logger = logging.getLogger(__name__)

_j = tables.numbering_jobs.c


class NumberingWorker:
    """Worker that processes the numbering_jobs queue with a single thread.

    Usage::

        worker = NumberingWorker()
        worker.start()          # Start the background thread
        ...
        worker.stop()           # Stop the worker
    """

    def __init__(
        self,
        poll_interval: float = 5.0,
        backup_dir: Optional[Path] = None,
    ) -> None:
        self._poll_interval = poll_interval
        self._backup_dir = backup_dir
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        """Start the worker thread."""
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="numbering-worker"
        )
        self._thread.start()
        logger.info("[NumberingWorker] started")

    def stop(self, timeout: float = 10.0) -> None:
        """Stop the worker thread."""
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=timeout)
        logger.info("[NumberingWorker] stopped")

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self._process_one_batch()
            except Exception as exc:
                logger.exception(f"[NumberingWorker] Exception: {exc}")
            self._stop_event.wait(self._poll_interval)

    def _process_one_batch(self) -> None:
        """Fetch and process one job in queued status."""
        # Process the oldest queued job across all projects
        from flowgate.infra.db.connection import get_store
        row = get_store()._fetch_one(
            sa.select(_j.id).where(_j.status == "queued").order_by(_j.created_at).limit(1)
        )
        if row is None:
            return
        job_id = row["id"]
        try:
            result = process_job(job_id, backup_dir=self._backup_dir)
            logger.info(
                f"[NumberingWorker] job={job_id} → {result.get('status')}"
            )
        except Exception as exc:
            logger.error(f"[NumberingWorker] job={job_id} processing error: {exc}")


# Singleton worker instance
_worker: Optional[NumberingWorker] = None
_worker_meta = threading.Lock()


def get_worker(poll_interval: float = 5.0) -> NumberingWorker:
    """Return the singleton worker instance."""
    global _worker
    with _worker_meta:
        if _worker is None:
            _worker = NumberingWorker(poll_interval=poll_interval)
        return _worker


def fail_interrupted_jobs() -> int:
    """End the jobs a stopped server left ``running`` as failed, so the project can queue again.

    No job can be running when the worker of this process has not started yet. The ids such
    a job had already rewritten are not rolled back here: the error message says so.
    """
    from flowgate.infra.db.connection import get_store, now_iso

    rows = get_store()._fetch_all(sa.select(_j.id).where(_j.status == "running"))
    for row in rows:
        db_jobs.update(row["id"], {
            "status": "failed",
            "error_message": "Interrupted by a server restart; run numbering verify to check the ids.",
            "finished_at": now_iso(),
        })
    return len(rows)


def startup() -> None:
    """Server start: settle the jobs the previous process left running, then start the worker."""
    try:
        interrupted = fail_interrupted_jobs()
        if interrupted:
            logger.warning(f"[NumberingWorker] {interrupted} job(s) left running by a restart ended as failed")
    except Exception:
        logger.warning("[NumberingWorker] failed to settle interrupted jobs", exc_info=True)
    get_worker().start()
