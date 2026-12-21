"""Snapshot deletion: the per-snapshot operation lock, audit events, cleanup and the delete journal.

``materialization`` re-exports every name defined here.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from contextlib import ExitStack
from datetime import timedelta
from pathlib import Path

from flowgate.ai.source.repository import snapshot_requests as db
from flowgate.flow.workflow.repository import workflow_events
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.source.snapshot.request import SnapshotRequestError
from flowgate.infra.storage import filesystem as storage_fs
from flowgate.infra.storage import paths as storage_paths
from flowgate.ai.source.snapshot.capture import (
    INTERNAL_GARBAGE_NAMES, JOURNAL_OWNER, SNAPSHOT_CLEANUP_MAX_ATTEMPTS, SNAPSHOT_NAMESPACE, SYSTEM_ACTOR_USER_ID,
    _ID_RE, _is_reparse_or_symlink, _load_manifest, _manifest_owned, _parse_time, _utcnow, public_failure_reason,
    snapshot_path,
)

logger = logging.getLogger("flowgate.ai.source.snapshot.materialization")


_operations_guard = threading.Lock()
_operations: dict[str, threading.RLock] = {}
def _operation_lock(snapshot_id: str) -> threading.RLock:
    with _operations_guard:
        return _operations.setdefault(snapshot_id, threading.RLock())


def _audit_metadata(row: dict, **extra: object) -> str:
    data = {
        "snapshot_id": row.get("snapshot_id"),
        "project_id": row.get("project_id"),
        "group_id": row.get("group_id"),
        "run_id": row.get("run_id"),
        "token_id": row.get("token_id"),
        "provider": row.get("provider_id"),
        "provider_id": row.get("provider_id"),
        "requested_reason": row.get("reason"),
        "purpose": row.get("purpose"),
        "requested_scope": row.get("scope"),
        "requested_paths": row.get("requested_paths") or [],
        "source_kind": row.get("source_kind"),
        "source_revision": row.get("source_revision"),
        "created_at": row.get("created_at"),
        "approved_by": row.get("approved_by"),
    }
    data.update(extra)
    return json.dumps(data, ensure_ascii=False, sort_keys=True)


def _record_event(event_type: str, row: dict, actor: str, from_state: str | None,
                  to_state: str | None, **extra: object) -> None:
    workflow_events.create({
        "event_type": event_type,
        "project_id": row["project_id"],
        "group_id": row["group_id"],
        "actor_user_id": actor,
        "from_state": from_state,
        "to_state": to_state,
        "metadata": _audit_metadata(row, **extra),
    })


def _garbage_summary(final: Path) -> dict:
    categories: set[str] = set()
    paths = 0
    bytes_found = 0
    try:
        for base, dirs, files in os.walk(final, followlinks=False):
            rel_parts = Path(base).relative_to(final).parts
            categories.update(part for part in rel_parts if part in INTERNAL_GARBAGE_NAMES)
            paths += len(dirs) + len(files)
            for name in files:
                try:
                    bytes_found += (Path(base) / name).lstat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return {"categories": sorted(categories), "path_count": paths, "byte_size": bytes_found}


def _remaining_count(path: Path) -> int:
    if not path.exists() and not path.is_symlink():
        return 0
    if path.is_symlink() or _is_reparse_or_symlink(path):
        return 1
    count = 1
    try:
        for _, dirs, files in os.walk(path, followlinks=False):
            count += len(dirs) + len(files)
    except OSError:
        pass
    return count


def _cleanup_busy(snapshot_id: str) -> dict:
    """Another cleanup of this snapshot holds it: answer at once with a retryable result.

    the first TTL sweep runs after startup returns, so its
    backlog delete can overlap a request for the same snapshot. The holder finishes or
    records the delete (and its retry state); this caller never waits on it or deletes twice.
    """
    row = db.get(snapshot_id)
    if row is None:
        raise SnapshotRequestError(404, "not_found", "snapshot request not found")
    result = dict(row)
    if row["status"] != "deleted":
        result["cleanup_busy"] = True
        result["cleanup_warning"] = "snapshot cleanup is already running; retry later"
    return result


def cleanup(snapshot_id: str, actor: str, *, trigger: str = "explicit",
           source: str | None = None) -> dict:
    lock = _operation_lock(snapshot_id)
    if not lock.acquire(blocking=False):
        return _cleanup_busy(snapshot_id)
    with ExitStack() as held:
        held.callback(lock.release)
        row = db.get(snapshot_id)
        if row is None:
            raise SnapshotRequestError(404, "not_found", "snapshot request not found")
        if row["status"] == "deleted":
            return row
        try:
            recorded = _record_pending(row)
        except Exception as exc:
            _log_delete_failure("record_lookup", snapshot_id, exc)
            if row["status"] != "created":
                return _with_warning(row, exc)
            return _cleanup_failed(row, actor, trigger, exc, source=source)
        if recorded:
            # A started delete continues from its record, never from the payload
            # checks of _load_manifest that a partial delete may already defeat.
            try:
                return _resume_recorded(row, actor, trigger, source=source)
            except Exception as exc:
                _log_resume_stop(snapshot_id, "unintentional", exc)
                if row["status"] != "created":
                    return _with_warning(row, exc)
                return _cleanup_failed(row, actor, trigger, exc, source=source)
        try:
            final = snapshot_path(row)
        except SnapshotRequestError as exc:
            if row["status"] != "created":
                return row
            return _cleanup_failed(row, actor, trigger, exc, source=source)

        if row["status"] != "created":
            if not final.exists() and not final.is_symlink():
                return row
            try:
                manifest = _load_manifest(final, row)
                if manifest:
                    _delete_published(row, final, manifest, "terminal_orphan", trigger)
                    _drop_record(row["project_id"], row["snapshot_id"])
            except Exception as exc:
                _log_delete_failure("terminal_cleanup", snapshot_id, exc)
                return _with_warning(row, exc)
            return row

        garbage = _garbage_summary(final)
        try:
            present = storage_fs.path_present(final)
        except storage_fs.PresenceUnknown as exc:
            # A failed lookup is never "already gone": the row stays created.
            return _cleanup_failed(row, actor, trigger, exc, source=source)
        if not present:
            return _finish_deleted(row, actor, trigger, garbage, recovery="directory_already_absent", source=source)
        try:
            if _is_reparse_or_symlink(final):
                raise SnapshotRequestError(409, "snapshot_cleanup_failed", "snapshot directory became a link/reparse point")
            if final.resolve(strict=True).parent != final.parent.resolve(strict=True):
                raise SnapshotRequestError(409, "snapshot_cleanup_failed", "snapshot directory escaped its namespace")
            # Returns only once the directory is confirmed absent.
            _delete_published(row, final, _recorded_manifest(final, row), "created_cleanup", trigger)
        except Exception as exc:
            return _cleanup_failed(row, actor, trigger, exc, source=source)
        # The record outlives the DB update: a failed update is finished by the resume.
        updated = _finish_deleted(row, actor, trigger, garbage, source=source)
        _drop_record(row["project_id"], row["snapshot_id"])
        return updated


# ── Delete journal ─────────────────────
#
# A published snapshot is deleted only after its owner evidence (DB row,
# token namespace, snapshot.json when still readable) is recorded outside
# the token scratch at G/snapshot/<project-key>/<snapshot-id>.json, with the
# token as ``parent`` so the token row purge waits for it.  A delete that
# stops half way is continued from that record by ``_resume_recorded``, whose
# checks do not need snapshot.json, README.md or source to remain.


def _with_warning(row: dict, exc: BaseException) -> dict:
    result = dict(row)
    result["cleanup_warning"] = public_failure_reason(exc, row)
    return result


def _record_pending(row: dict) -> bool:
    """True while any record file — valid or not — exists for this snapshot."""
    try:
        return storage_fs.journal_exists(JOURNAL_OWNER, row["project_id"], row["snapshot_id"])
    except ValueError:
        return False  # an id the journal cannot name never had a record


def _recorded_manifest(final: Path, row: dict) -> dict | None:
    """snapshot.json for the record when it still proves this row's ownership."""
    path = final / "snapshot.json"
    try:
        if _is_reparse_or_symlink(path) or not path.is_file():
            return None
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return manifest if _manifest_owned(manifest, row) else None


def _journal_extra_roots() -> list[Path]:
    # The record must stay outside the source tree too.
    return [storage_paths.get_storage_root() / "src"]


def _delete_published(row: dict, final: Path, manifest: dict | None, basis: str,
                      trigger: str) -> None:
    """Record the verified owner evidence, then delete *final* until it is absent.

    The caller has already checked the DB row and that *final* is a plain direct
    child of the token's snapshot namespace.  A record that cannot be written
    and re-read raises before anything is deleted; a failed delete keeps it.
    """
    snapshot_id, project_id = row["snapshot_id"], row["project_id"]
    with storage_fs.journal_lock(JOURNAL_OWNER, project_id, snapshot_id):
        resolved = final.resolve(strict=True)
        record = storage_fs.new_journal_record(
            JOURNAL_OWNER, "delete", project_id, snapshot_id,
            managed_root=resolved.parent, target=resolved, manifest=manifest,
            reason=f"snapshot_{basis}",
            eligibility={
                "basis": basis, "at": _utcnow().isoformat(), "trigger": trigger,
                "status": row["status"], "expires_at": row.get("expires_at"),
                "group_id": row.get("group_id"), "run_id": row.get("run_id"),
                "checks": ["db_row", "token_namespace", "direct_child", "no_link"]
                          + (["manifest_owner"] if manifest is not None else []),
            },
            parent={"owner": "token", "id": row["token_id"]})
        stored = storage_fs.write_journal(record, extra_roots=_journal_extra_roots())
        _remove_recorded(stored)


def _remove_recorded(record: dict) -> None:
    """Delete the recorded target unless it is already gone (a real ENOENT)."""
    target, managed_root = Path(record["target"]), Path(record["managed_root"])
    if not storage_fs.path_present(target):
        return
    if not (storage_fs.same_identity(managed_root, record["root_identity"])
            and storage_fs.same_identity(target, record["target_identity"])):
        raise storage_fs.DeleteJournalError("identity_mismatch")
    storage_fs.remove_managed_tree(target, managed_root)


def _drop_record(project_id: str, snapshot_id: str) -> None:
    try:
        storage_fs.remove_journal(JOURNAL_OWNER, project_id, snapshot_id)
    except Exception as exc:
        # The target is gone; the record stays pending and the next sweep drops it.
        _log_delete_failure("record_remove", snapshot_id, exc)


def _recorded_target(project_id: str, snapshot_id: str, record: dict) -> Path | None:
    """Resume-only check of the recorded paths; None when the target is already gone.

    Unlike _load_manifest this needs no snapshot.json, README.md or source: the
    record must name a direct child of the snapshot namespace of its parent
    token, and every path from the token's work root down to the target must be
    a plain directory.  Only a real ENOENT on that chain counts as "gone".
    """
    parent = record["parent"] or {}
    target, managed_root = Path(record["target"]), Path(record["managed_root"])
    token_root = Path(token_service.scratch_dir_path(project_id, parent["id"])).resolve(strict=False)
    namespace = token_root / SNAPSHOT_NAMESPACE
    if (not _ID_RE.fullmatch(snapshot_id) or target.name != snapshot_id
            or not _same_path(target.parent, managed_root)
            or not _same_path(managed_root, namespace)):
        raise storage_fs.DeleteJournalError("record_target_mismatch")
    for part in (token_root.parent, token_root, namespace, target):
        if not storage_fs.path_present(part):
            return None
        if _is_reparse_or_symlink(part) or not part.is_dir():
            raise storage_fs.DeleteJournalError("unsafe_path")
    if not (storage_fs.same_identity(managed_root, record["root_identity"])
            and storage_fs.same_identity(target, record["target_identity"])):
        raise storage_fs.DeleteJournalError("identity_mismatch")
    return target


def _same_path(left: Path, right: Path) -> bool:
    return os.path.normcase(os.path.abspath(left)) == os.path.normcase(os.path.abspath(right))


_RECORD_BASES = ("created_cleanup", "terminal_orphan")
_RECORD_ELIGIBILITY = frozenset({
    "basis", "at", "trigger", "status", "expires_at", "group_id", "run_id", "checks"})
_RECORD_CHECKS = ["db_row", "token_namespace", "direct_child", "no_link"]


def _check_record_basis(record: dict) -> str:
    """The recorded delete basis is complete and self-consistent; returns it.

    read_journal only checks that ``eligibility`` is a dict, so a lost or
    foreign basis must be refused here before the record authorizes a delete
    or a DB update.
    """
    eligibility = record["eligibility"]
    if (not _RECORD_ELIGIBILITY <= set(eligibility)
            or not all(isinstance(eligibility[key], str) and eligibility[key]
                       for key in ("basis", "trigger", "status"))
            or _parse_time(eligibility["at"]) is None
            or not isinstance(eligibility["checks"], list)):
        raise storage_fs.DeleteJournalError("eligibility_missing")
    basis = eligibility["basis"]
    if basis not in _RECORD_BASES:
        raise storage_fs.DeleteJournalError("basis_unknown")
    checks = _RECORD_CHECKS + (["manifest_owner"] if record["manifest"] is not None else [])
    if (set(eligibility) != _RECORD_ELIGIBILITY or record["kind"] != "delete"
            or record["reason"] != f"snapshot_{basis}" or eligibility["checks"] != checks
            or (basis == "created_cleanup") != (eligibility["status"] == "created")
            or eligibility["status"] == "deleted"):
        raise storage_fs.DeleteJournalError("eligibility_mismatch")
    return basis


def _check_recorded_owner(row: dict | None, record: dict, *, target_present: bool) -> None:
    """The record's basis, the DB row and any remaining snapshot.json still match.

    Also required when the recorded target is gone: its absence says nothing
    about a row that now names another token's snapshot.  Only a record whose
    row and target are both gone is left to be dropped.
    """
    basis = _check_record_basis(record)
    if row is None and not target_present:
        return
    eligibility = record["eligibility"]
    if (row is None or row["project_id"] != record["project_id"]
            or record["parent"] != {"owner": "token", "id": row["token_id"]}
            or eligibility["group_id"] != row.get("group_id")
            or eligibility["run_id"] != row.get("run_id")):
        raise storage_fs.DeleteJournalError("owner_evidence_lost")
    if row["status"] == "deleted" and not target_present:
        pass  # the delete finished; only the record removal failed
    elif (row["status"] == "deleted"
            or (basis == "created_cleanup") != (row["status"] == "created")):
        raise storage_fs.DeleteJournalError("owner_state_mismatch")
    if record["manifest"] is not None and not _manifest_owned(record["manifest"], row):
        raise storage_fs.DeleteJournalError("owner_evidence_lost")
    if not target_present:
        return
    manifest_path = Path(record["target"]) / "snapshot.json"
    if storage_fs.path_present(manifest_path) and _recorded_manifest(Path(record["target"]), row) is None:
        raise storage_fs.DeleteJournalError("manifest_conflict")


def _resume_recorded(row: dict, actor: str, trigger: str, *, source: str | None = None) -> dict:
    """Continue a recorded delete; the DB is finished only after the target is absent."""
    snapshot_id, project_id = row["snapshot_id"], row["project_id"]
    with storage_fs.journal_lock(JOURNAL_OWNER, project_id, snapshot_id):
        record = storage_fs.read_journal(JOURNAL_OWNER, project_id, snapshot_id)
        target = _recorded_target(project_id, snapshot_id, record)
        # Checked before the DB is touched, whether or not the recorded target remains.
        _check_recorded_owner(row, record, target_present=target is not None)
        garbage = {"categories": [], "path_count": 0, "byte_size": 0}
        if target is not None:
            garbage = _garbage_summary(target)
            try:
                _remove_recorded(record)
            except Exception as exc:
                _log_delete_failure("resume", snapshot_id, exc)
                if row["status"] != "created":
                    return _with_warning(row, exc)
                return _cleanup_failed(row, actor, trigger, exc, source=source)
        result = row
        if row["status"] == "created":
            result = _finish_deleted(row, actor, trigger, garbage,
                                     recovery="delete_record_resumed", source=source)
        _drop_record(row["project_id"], row["snapshot_id"])
        return result


def _recorded_project_ids() -> list[str]:
    """Projects with snapshot records: each directory is sha256(project_id).

    Only the candidate project id is taken from a record here; list_journals
    then validates every record of that project.
    """
    base = storage_fs.journal_storage_root() / storage_fs.GC_DIR_NAME / JOURNAL_OWNER
    try:
        if _is_reparse_or_symlink(base) or not base.is_dir():
            return []
        keys = sorted(entry.path for entry in os.scandir(base) if entry.is_dir(follow_symlinks=False))
    except OSError as exc:
        _log_delete_failure("resume_list", None, exc)
        return []
    found = []
    for key in keys:
        project_id = None
        try:
            for entry in sorted(os.scandir(key), key=lambda item: item.name):
                if not entry.name.endswith(".json") or not entry.is_file(follow_symlinks=False):
                    continue
                try:
                    candidate = json.loads(Path(entry.path).read_text(encoding="utf-8")).get("project_id")
                except (OSError, ValueError, AttributeError):
                    continue
                if isinstance(candidate, str) and storage_fs.project_key(candidate) == Path(key).name:
                    project_id = candidate
                    break
        except OSError as exc:
            _log_delete_failure("resume_list", None, exc)
            continue
        if project_id is None:
            logger.warning("snapshot delete records unusable: owner=%s project_key=%s code=%s",
                           JOURNAL_OWNER, Path(key).name, "project_unknown")
        else:
            found.append(project_id)
    return found


def _resume_pending_records() -> int:
    """Continue recorded snapshot deletes before the ordinary orphan scan.

    A created row whose snapshot still exists stays with the existing retry
    policy (sweep_expired's attempts/backoff through cleanup()); this pass only
    finishes such a row once its target is confirmed absent.
    """
    resumed = 0
    for project_id in _recorded_project_ids():
        try:
            entries = storage_fs.list_journals(JOURNAL_OWNER, project_id)
        except Exception as exc:
            _log_delete_failure("resume_list", None, exc)
            continue
        for entry in entries:
            if entry.error is not None:
                _log_resume_stop(entry.record_id, "unintentional",
                                 storage_fs.DeleteJournalError(entry.error))
                continue
            lock = _operation_lock(entry.record_id)
            if not lock.acquire(blocking=False):
                continue  # a cleanup of this snapshot is running; the next sweep retries
            try:
                if _resume_entry(project_id, entry.record_id):
                    resumed += 1
            except Exception as exc:
                _log_resume_stop(entry.record_id, "unintentional", exc)
            finally:
                lock.release()
    return resumed


def _resume_entry(project_id: str, snapshot_id: str) -> bool:
    row = db.get(snapshot_id)
    if row is not None and row["status"] == "created":
        with storage_fs.journal_lock(JOURNAL_OWNER, project_id, snapshot_id):
            record = storage_fs.read_journal(JOURNAL_OWNER, project_id, snapshot_id)
            target = _recorded_target(project_id, snapshot_id, record)
        if target is not None:
            attempts = int(row.get("cleanup_attempts") or 0)
            if attempts >= SNAPSHOT_CLEANUP_MAX_ATTEMPTS:
                _log_resume_stop(snapshot_id, "intentional",
                                 storage_fs.DeleteJournalError("retry_limit_reached"))
            return False  # cleanup() continues it within the retry policy
        result = _resume_recorded(row, SYSTEM_ACTOR_USER_ID, "recovery", source="snapshot_recovery")
        return result.get("status") == "deleted"
    with storage_fs.journal_lock(JOURNAL_OWNER, project_id, snapshot_id):
        record = storage_fs.read_journal(JOURNAL_OWNER, project_id, snapshot_id)
        target = _recorded_target(project_id, snapshot_id, record)
        _check_recorded_owner(row, record, target_present=target is not None)
        if target is not None:
            # A terminal row's leftover tree: no DB state to change.
            try:
                _remove_recorded(record)
            except Exception as exc:
                _log_delete_failure("resume", snapshot_id, exc)
                return False
        # Confirmed absent (also when the parent token scratch took it) and the
        # row, if any, still matches the record: only the record is left.
        _drop_record(project_id, snapshot_id)
    return True


def _log_delete_failure(stage: str, snapshot_id: str | None, exc: BaseException) -> None:
    """owner/id/stage/errno/winerror and a storage-relative path only."""
    logger.warning(
        "snapshot delete failed: owner=%s id=%s stage=%s code=%s errno=%s winerror=%s path=%s",
        JOURNAL_OWNER, snapshot_id, stage, getattr(exc, "code", None) or type(exc).__name__,
        getattr(exc, "errno", None), getattr(exc, "winerror", None),
        _storage_relative(getattr(exc, "filename", None)))


def _log_resume_stop(snapshot_id: str | None, kind: str, exc: BaseException) -> None:
    """``intentional`` = the existing retry policy stopped it; ``unintentional`` =
    the owner evidence could not be verified (the record is kept)."""
    logger.warning(
        "snapshot delete resume stopped: owner=%s id=%s stop=%s code=%s errno=%s winerror=%s path=%s",
        JOURNAL_OWNER, snapshot_id, kind, getattr(exc, "code", None) or type(exc).__name__,
        getattr(exc, "errno", None), getattr(exc, "winerror", None),
        _storage_relative(getattr(exc, "filename", None)))


def _storage_relative(filename: object) -> str:
    if not filename:
        return "-"
    try:
        storage_root = os.path.abspath(storage_paths.get_storage_root())
        path = os.path.abspath(str(filename))
        if os.path.normcase(os.path.commonpath([path, storage_root])) == os.path.normcase(storage_root):
            return Path(os.path.relpath(path, storage_root)).as_posix()
    except (OSError, TypeError, ValueError):
        pass
    return "<outside-storage>"


def _finish_deleted(row: dict, actor: str, trigger: str, garbage: dict,
                    recovery: str | None = None, *, source: str | None = None) -> dict:
    deleted_at = now_iso()
    with get_store().transaction():
        updated, changed = db.mark_deleted(row["snapshot_id"], deleted_at)
        if changed:
            created = _parse_time(row.get("created_at"))
            deleted = _parse_time(deleted_at)
            lifetime = max(0.0, (deleted - created).total_seconds()) if created and deleted else None
            _record_event(
                "snapshot_deleted", updated, actor, "created", "deleted",
                trigger=trigger, lifetime_seconds=lifetime, garbage=garbage, recovery=recovery,
                source=source,
            )
    return updated


def _cleanup_failed(row: dict, actor: str, trigger: str, exc: Exception,
                    *, source: str | None = None) -> dict:
    reason = public_failure_reason(exc, row)
    current_attempt = int(row.get("cleanup_attempts") or 0) + 1
    delay = min(3600, 60 * (2 ** max(0, current_attempt - 1)))
    next_at = (_utcnow() + timedelta(seconds=delay)).isoformat()
    try:
        remaining = _remaining_count(snapshot_path(row))
    except SnapshotRequestError:
        remaining = None
    with get_store().transaction():
        updated = db.mark_cleanup_failed(row["snapshot_id"], reason, next_at)
        attempt = int(updated.get("cleanup_attempts") or current_attempt)
        _record_event(
            "snapshot_delete_failed", updated, actor, "created", "created",
            error_code="snapshot_cleanup_failed",
            failure_reason=reason,
            retry_attempt=attempt,
            retry_limit_reached=attempt >= SNAPSHOT_CLEANUP_MAX_ATTEMPTS,
            remaining_path_count=remaining,
            trigger=trigger,
            source=source,
        )
    # No traceback: the raw exception text names live scratch paths.
    logger.warning(
        "snapshot cleanup failed snapshot_id=%s trigger=%s attempt=%s reason=%s "
        "code=%s errno=%s winerror=%s path=%s",
        row["snapshot_id"], trigger, current_attempt, reason,
        getattr(exc, "code", None) or type(exc).__name__, getattr(exc, "errno", None),
        getattr(exc, "winerror", None), _storage_relative(getattr(exc, "filename", None)),
    )
    return updated


def _close_unmaterialized(rows: list[dict], actor: str, trigger: str,
                          *, source: str | None = None) -> None:
    for row in rows:
        _record_event(
            "snapshot_rejected", row, actor, "requested_or_approved", "rejected",
            trigger=trigger, reason="owner_lifecycle_finished", source=source,
        )


def _close_unmaterialized_locked(*, actor: str, trigger: str,
                                 run_id: str | None = None,
                                 group_id: str | None = None,
                                 source: str | None = None) -> list[dict]:
    candidates = db.list_unmaterialized(run_id=run_id, group_id=group_id)
    if run_id is not None:
        candidates = [row for row in candidates if not row.get("chain_id")]
        if not candidates:
            return []
    # Acquire in a stable order so overlapping run/group cleanup cannot deadlock.
    with ExitStack() as locks:
        for snapshot_id in sorted(row["snapshot_id"] for row in candidates):
            locks.enter_context(_operation_lock(snapshot_id))
        with get_store().transaction():
            if run_id is not None:
                closed = db.close_unmaterialized_for_run(run_id, actor)
            else:
                closed = db.close_unmaterialized_for_group(group_id, actor)
            _close_unmaterialized(closed, actor, trigger, source=source)
    return closed
