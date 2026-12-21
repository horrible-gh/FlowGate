"""Approved current-worktree snapshot materialization, freshness, and cleanup."""
from __future__ import annotations

import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flowgate.workspace.project.repository import groups as db_groups
from flowgate.ai.source.repository import snapshot_requests as db
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.delivery.gate.merge import review as git_service
from flowgate.ai.source.snapshot.request import SnapshotRequestError
from flowgate.infra.storage import filesystem as storage_fs
# stage 3: the capture exclusion policy and worker-facing locator redaction moved to
# source_common (shared with the source fingerprint); re-exported here for the legacy Snapshot code and tests.
from flowgate.ai.source.source_common import (  # noqa: F401
    EXCLUDED_DIR_NAMES, EXCLUDED_DIR_PREFIXES, EXCLUDED_FILE_NAMES,
    PATH_REDACTION, SCRATCH_REDACTION, SERVER_REDACTION, STORAGE_REDACTION, WORKTREE_REDACTION,
    _ABSOLUTE_PATH_RE, _SERVER_ROOT, locator_roots, redact_error_text, redact_locators,
)

logger = logging.getLogger(__name__)

# The snapshot pieces moved to the modules below; every name stays importable from this module.
from flowgate.ai.source.snapshot.capture import (  # noqa: E402
    INTERNAL_GARBAGE_NAMES, JOURNAL_OWNER, ORPHAN_GRACE_SECONDS, SNAPSHOT_CLEANUP_MAX_ATTEMPTS, SNAPSHOT_MAX_FILES,
    SNAPSHOT_MAX_FILE_BYTES, SNAPSHOT_MAX_TOTAL_BYTES, SNAPSHOT_NAMESPACE, SNAPSHOT_OWNER, SNAPSHOT_SCHEMA,
    SNAPSHOT_SWEEP_INTERVAL_SECONDS, SNAPSHOT_TTL_HOURS, SYSTEM_ACTOR_USER_ID, _ID_RE, _assert_safe_chain,
    _check_limits, _collect_scope, _collect_tree, _copy_and_hash, _current_fingerprint, _ensure_inside,
    _excluded_reason, _excluded_summary, _fingerprint, _fixed_tuning, _is_reparse_or_symlink, _load_manifest,
    _manifest, _manifest_owned, _parse_time, _read_hash, _readme, _safe_relative, _same_file_state,
    _snapshot_namespace, _utcnow, _write_json, public_failure_reason, snapshot_path,
)
from flowgate.ai.source.snapshot.deletion import (  # noqa: E402
    _audit_metadata, _check_record_basis, _check_recorded_owner, _cleanup_busy, _cleanup_failed,
    _close_unmaterialized, _close_unmaterialized_locked, _delete_published, _drop_record, _finish_deleted,
    _garbage_summary, _journal_extra_roots, _log_delete_failure, _log_resume_stop, _operation_lock, _operations,
    _operations_guard, _record_event, _record_pending, _RECORD_BASES, _RECORD_CHECKS, _RECORD_ELIGIBILITY,
    _recorded_manifest, _recorded_project_ids, _recorded_target, _remaining_count, _remove_recorded,
    _resume_entry, _resume_pending_records, _resume_recorded, _same_path, _storage_relative, _with_warning,
    cleanup,
)

_sweep_guard = threading.Lock()
_sweep_stop = threading.Event()
_sweep_started = False


def _resolve_source_root(row: dict) -> Path:
    group = db_groups.get_by_id(row["group_id"])
    if group is None or group.get("project_id") != row["project_id"]:
        raise SnapshotRequestError(409, "group_worktree_unavailable", "group does not belong to the requested project")
    root, reason = git_service.effective_src_root_ex(row["project_id"], row["group_id"])
    if root is None:
        raise SnapshotRequestError(
            409,
            "group_worktree_unavailable",
            f"exact group worktree is unavailable ({reason}); base checkout was not used",
        )
    try:
        resolved = Path(root).resolve(strict=True)
    except OSError as exc:
        raise SnapshotRequestError(409, "group_worktree_unavailable", "exact group worktree is unavailable") from exc
    if not resolved.is_dir() or not git_service._worktree_link_ok(resolved):
        raise SnapshotRequestError(409, "group_worktree_unavailable", "exact group worktree is not live")
    return resolved


def _git_identity(root: Path, row: dict) -> tuple[str, bool]:
    head = git_service._run_git(["rev-parse", "HEAD"], cwd=root)
    if head.returncode != 0 or not head.stdout.strip():
        raise SnapshotRequestError(409, "snapshot_revision_unavailable", "worktree HEAD could not be resolved")
    args = ["status", "--porcelain", "-z", "--untracked-files=all"]
    if row["scope"] != "whole_source":
        args += ["--", *(row.get("requested_paths") or [])]
    status_result = git_service._run_git(args, cwd=root)
    if status_result.returncode != 0:
        raise SnapshotRequestError(409, "snapshot_revision_unavailable", "worktree status could not be resolved")
    return head.stdout.strip(), bool(status_result.stdout)


def _record_create_failure(row: dict, actor: str, exc: Exception, *, source: str | None = None) -> dict:
    reason = public_failure_reason(exc, row)
    stage = getattr(exc, "code", type(exc).__name__)
    # Preserve the durable create-failure contract for existing consumers. Only a
    # changed source needs its own terminal code to guide a fresh request.
    code = "snapshot_source_changed" if stage == "snapshot_source_changed" else "snapshot_create_failed"
    with get_store().transaction():
        failed, changed = db.mark_failed(row["snapshot_id"], code, reason)
        if changed:
            _record_event(
                "state_changed", failed, actor, "approved", "failed",
                error_code=code, failure_stage=stage, failure_reason=reason,
                source=source,
            )
    return failed


def _fail_creation(row: dict, actor: str, exc: BaseException, *, source: str | None = None):
    """Persist approved->failed for a materialization that did not publish, then raise.

    Every pre-publish failure (namespace preparation, claim creation, scan, copy, verify)
    goes through here so the request never stays ``approved`` and non-request
    exceptions reach callers as the same scrubbed 409 ``snapshot_create_failed``.
    """
    try:
        _record_create_failure(row, actor, exc, source=source)
    except Exception:
        logger.exception("snapshot %s creation failure could not be persisted", row.get("snapshot_id"))
    if isinstance(exc, SnapshotRequestError):
        raise exc
    # The raw OSError text names the live worktree/scratch path; callers
    # (human approve, CLI materialize) get the same scrubbed reason as the DB.
    raise SnapshotRequestError(
        409, "snapshot_create_failed", public_failure_reason(exc, row),
    ) from exc


def _recover_published(row: dict, final: Path, actor: str) -> dict:
    """Finish the DB half of a tree that was published before its DB update.

    Only a valid published tree is recoverable. An existing ``final`` whose manifest or
    payload fails integrity (missing/corrupt ``snapshot.json``, link/reparse roots,
    ownership mismatch, unusable fields) can never become ``created``: it is an
    unrecoverable creation failure and goes through ``_fail_creation`` (approved->failed
    event + scrubbed error). A failing DB update stays outside so the retry is kept.
    """
    try:
        manifest = _load_manifest(final, row)
        created_at = str(manifest["created_at"])
        expires_at = str(manifest.get("expires_at") or (
            (_parse_time(created_at) or _utcnow()) + timedelta(hours=SNAPSHOT_TTL_HOURS)
        ).isoformat())
        published = (
            str(manifest["source_revision"]), str(manifest["worktree_fingerprint"]),
            int(manifest["copied_file_count"]), int(manifest["copied_byte_size"]),
        )
    except Exception as exc:
        _fail_creation(row, actor, exc, source="snapshot_recovery")
    with get_store().transaction():
        updated, changed = db.mark_created(
            row["snapshot_id"], created_at, expires_at, *published,
        )
        if changed:
            _record_event(
                "snapshot_created", updated, actor, "approved", "created",
                copied_file_count=manifest["copied_file_count"],
                copied_byte_size=manifest["copied_byte_size"],
                excluded=manifest.get("excluded"),
                recovery="published_before_db_update",
                source="snapshot_recovery",
            )
    return updated


def materialize(snapshot_id: str, actor: str) -> dict:
    raise SnapshotRequestError(410, "snapshot_feature_retired", "Legacy Snapshot materialization is retired")


def _mark_stale(row: dict, actor: str, current_revision: str | None, reason: str,
                *, source: str | None = None) -> dict:
    detected_at = now_iso()
    with get_store().transaction():
        updated, changed = db.mark_stale(row["snapshot_id"], detected_at)
        if changed:
            _record_event(
                "snapshot_stale", updated, actor, "created", "created",
                created_source_revision=row.get("source_revision"),
                current_source_revision=current_revision,
                stale_detected_at=detected_at,
                stale_reason=reason,
                source=source,
            )
    return updated


def refresh_stale(snapshot_id: str, actor: str = SYSTEM_ACTOR_USER_ID, *, source: str | None = None) -> dict:
    row = db.get(snapshot_id)
    if row is None:
        raise SnapshotRequestError(404, "not_found", "snapshot request not found")
    result = dict(row)
    if row["status"] != "created":
        result["available"] = False
        return result
    try:
        final = snapshot_path(row)
    except SnapshotRequestError:
        result["available"] = False
        result["integrity_error"] = "snapshot_scratch_unavailable"
        return result
    if not final.exists():
        result["available"] = False
        result["integrity_error"] = "snapshot_missing"
        return result
    try:
        manifest = _load_manifest(final, row)
    except SnapshotRequestError:
        updated = _mark_stale(row, actor, None, "manifest_unreadable", source=source)
        result = dict(updated)
        result["available"] = False
        result["integrity_error"] = "snapshot_integrity_error"
        return result
    result["available"] = True
    result["snapshot_path"] = str(final)
    if bool(row.get("stale")):
        if not manifest.get("stale"):
            try:
                manifest["stale"] = True
                manifest["stale_detected_at"] = row.get("stale_detected_at")
                _write_json(final / "snapshot.json", manifest)
            except Exception:
                logger.warning("snapshot %s stale manifest repair failed", snapshot_id, exc_info=True)
        return result
    try:
        root = _resolve_source_root(row)
        current_revision, _ = _git_identity(root, row)
        fingerprint_data = manifest.get("fingerprint") or {}
        if not isinstance(fingerprint_data.get("entries"), list):
            raise SnapshotRequestError(409, "snapshot_integrity_error", "fingerprint entries are missing")
        current_fingerprint, _ = _current_fingerprint(root, row)
        if current_fingerprint == row.get("source_fingerprint"):
            result["current_source_revision"] = current_revision
            return result
        updated = _mark_stale(row, actor, current_revision, "scope_fingerprint_changed", source=source)
    except Exception:
        logger.warning("snapshot %s freshness check failed closed", snapshot_id, exc_info=True)
        updated = _mark_stale(row, actor, None, "source_unavailable", source=source)
    try:
        manifest["stale"] = True
        manifest["stale_detected_at"] = updated.get("stale_detected_at")
        _write_json(final / "snapshot.json", manifest)
    except Exception:
        logger.warning("snapshot %s stale manifest update failed", snapshot_id, exc_info=True)
    result = dict(updated)
    result["available"] = True
    result["snapshot_path"] = str(final)
    return result


def cleanup_for_run(run_id: str, actor: str = SYSTEM_ACTOR_USER_ID) -> dict:
    """``actor`` should be the run's real actor (e.g. the token's ``issued_to``) when the
    caller has one; it falls back to the reserved system user otherwise. Either way the
    run-cleanup nature is recorded as ``source``/``trigger`` metadata, never as the actor.
    """
    closed = _close_unmaterialized_locked(
        run_id=run_id, actor=actor, trigger="run_finished", source="snapshot_run_cleanup",
    )
    # Chain-bound capabilities outlive one hop; group cleanup/TTL remains authoritative.
    rows = [row for row in db.list_created(run_id=run_id) if not row.get("chain_id")]
    results = [
        cleanup(row["snapshot_id"], actor, trigger="run_finished", source="snapshot_run_cleanup")
        for row in rows
    ]
    return {
        "matched": len(closed) + len(rows),
        "closed": len(closed),
        "deleted": sum(row.get("status") == "deleted" for row in results),
        "cleanup_failed": sum(bool(row.get("cleanup_failed")) for row in results),
    }


def cleanup_for_group(group_id: str, actor: str = SYSTEM_ACTOR_USER_ID) -> dict:
    """``actor`` should be the real user closing the group when one is known (e.g. a
    human group-close); it falls back to the reserved system user otherwise. The
    group-close nature is recorded as ``trigger="group_finished"``/``source`` metadata.
    """
    closed = _close_unmaterialized_locked(
        group_id=group_id, actor=actor, trigger="group_finished", source="snapshot_group_cleanup",
    )
    rows = db.list_created(group_id=group_id)
    results = [
        cleanup(row["snapshot_id"], actor, trigger="group_finished", source="snapshot_group_cleanup")
        for row in rows
    ]
    return {
        "matched": len(closed) + len(rows),
        "closed": len(closed),
        "deleted": sum(row.get("status") == "deleted" for row in results),
        "cleanup_failed": sum(bool(row.get("cleanup_failed")) for row in results),
    }


def _orphan_candidates(namespace: Path, snapshot_id: str | None = None) -> list[Path]:
    if not namespace.is_dir() or _is_reparse_or_symlink(namespace):
        return []
    prefixes = (f".{snapshot_id}.",) if snapshot_id else (".snap_",)
    return [
        child for child in namespace.iterdir()
        if child.name.startswith(prefixes) and (
            child.name.endswith(".tmp") or child.name.endswith(".materializing")
        )
    ]


def cleanup_orphans(*, startup: bool = False) -> int:
    # Recorded deletes first: a partial delete may already have removed the
    # snapshot.json/README.md/source that the ordinary checks below depend on.
    _resume_pending_records()
    removed = 0
    for row in db.list_materialization_candidates():
        try:
            namespace = _snapshot_namespace(row, create=False)
        except SnapshotRequestError:
            continue
        candidates = _orphan_candidates(namespace, row["snapshot_id"])
        had_orphan = False
        for candidate in candidates:
            try:
                age = _utcnow().timestamp() - candidate.lstat().st_mtime
                if not startup and age < ORPHAN_GRACE_SECONDS:
                    continue
                if _is_reparse_or_symlink(candidate):
                    continue
                if candidate.is_dir():
                    storage_fs.remove_managed_tree(candidate, namespace)
                else:
                    candidate.unlink()
                removed += 1
                had_orphan = True
            except OSError as exc:
                _log_delete_failure("staging_orphan", row["snapshot_id"], exc)
        final = namespace / row["snapshot_id"]
        if row["status"] == "approved" and final.exists():
            try:
                _recover_published(row, final, SYSTEM_ACTOR_USER_ID)
            except Exception:
                logger.warning("snapshot published-directory recovery failed for %s", row["snapshot_id"], exc_info=True)
        elif startup and row["status"] == "approved" and had_orphan and not final.exists():
            try:
                _record_create_failure(
                    row, SYSTEM_ACTOR_USER_ID,
                    SnapshotRequestError(500, "orphan_staging_recovered", "materialization stopped before atomic publish"),
                    source="snapshot_recovery",
                )
            except Exception:
                logger.warning("snapshot interrupted creation recovery failed for %s", row["snapshot_id"], exc_info=True)
        elif row["status"] == "created" and _confirmed_absent(final):
            try:
                _finish_deleted(
                    row, SYSTEM_ACTOR_USER_ID, "recovery",
                    {"categories": [], "path_count": 0, "byte_size": 0},
                    recovery="filesystem_deleted_before_db_update",
                    source="snapshot_recovery",
                )
            except Exception:
                logger.warning("snapshot deleted-state recovery failed for %s", row["snapshot_id"], exc_info=True)
    return removed


def _confirmed_absent(path: Path) -> bool:
    """Only a real ENOENT lets the deleted state be recorded (a failed lookup is not)."""
    try:
        return not storage_fs.path_present(path)
    except storage_fs.PresenceUnknown:
        return False


def sweep_expired(now: datetime | None = None) -> dict:
    point = (now or _utcnow()).astimezone(timezone.utc)
    cleanup_orphans()
    matched = deleted = failed = skipped = 0
    for row in db.list_created():
        expires = _parse_time(row.get("expires_at"))
        if expires is None:
            created = _parse_time(row.get("created_at"))
            expires = created + timedelta(hours=SNAPSHOT_TTL_HOURS) if created else None
        if expires is None or expires > point:
            continue
        matched += 1
        attempts = int(row.get("cleanup_attempts") or 0)
        next_at = _parse_time(row.get("cleanup_next_at"))
        if attempts >= SNAPSHOT_CLEANUP_MAX_ATTEMPTS or (next_at and next_at > point):
            skipped += 1
            continue
        result = cleanup(
            row["snapshot_id"], SYSTEM_ACTOR_USER_ID,
            trigger="ttl_expired", source="snapshot_ttl_cleanup",
        )
        if result.get("status") == "deleted":
            deleted += 1
        elif result.get("cleanup_failed"):
            failed += 1
    return {"matched": matched, "deleted": deleted, "cleanup_failed": failed, "skipped": skipped}


def startup() -> None:
    global _sweep_started
    with _sweep_guard:
        if _sweep_started:
            return
        _sweep_started = True
        _sweep_stop.clear()
    from flowgate.ai.source.snapshot import request as snapshot_request_service
    snapshot_request_service.retire_unmaterialized(SYSTEM_ACTOR_USER_ID)

    def _loop() -> None:
        # the first (startup=True) recovery and TTL sweep run as
        # this thread's first pass, not before startup() returns, so a backlog never holds
        # the lifespan. A failed first pass is logged and the periodic sweep still follows.
        try:
            cleanup_orphans(startup=True)
        except Exception:
            logger.warning("snapshot startup orphan cleanup failed", exc_info=True)
        try:
            sweep_expired()
        except Exception:
            logger.warning("snapshot TTL sweep failed", exc_info=True)
        while not _sweep_stop.wait(SNAPSHOT_SWEEP_INTERVAL_SECONDS):
            try:
                sweep_expired()
            except Exception:
                logger.warning("snapshot TTL sweep failed", exc_info=True)

    threading.Thread(target=_loop, name="snapshot-cleanup-sweep", daemon=True).start()


def shutdown() -> None:
    global _sweep_started
    _sweep_stop.set()
    with _sweep_guard:
        _sweep_started = False
