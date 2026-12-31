"""Per-run scratch directory of an AI run: create, validate, mark complete, delete and the
retention sweep.

Moved out of ``runtime`` unchanged; ``runtime`` re-exports every name, so
``runtime.<name>`` and ``from flowgate.ai.invoke.engine.runtime import <name>`` keep working.
The mutable registry is still read through ``_svc()`` at call time.
"""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from flowgate.ai.invoke.repository import ai_run_identity
from flowgate.ai.invoke.repository import ai_invoke_runs as db_ai_invoke_runs
from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.workspace.project.repository import projects as db_projects
from flowgate.account.settings.system import scratch_retention
from flowgate.infra.storage import filesystem as storage_fs
from flowgate.infra.storage import paths as storage_paths
from flowgate.ai.invoke.engine.runtime_params import SCRATCH_RETENTION_DAYS
from flowgate.ai.invoke.engine.runtime_seam import _svc, logger



# ── Scratch lifecycle ───────────────────────────────────────────

def _sanitize_project_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\-]", "_", name) or "_"


# Where run scratch lives under the storage root. Runs are made in the first layout only; the second is where
# earlier runs made theirs, so it is still validated and swept until it is empty.
_SCRATCH_LAYOUTS = (("runtime", "ai", "run"), ("scratch",))
# Folders in the earlier ``scratch`` folder that belong to no project.
_EARLIER_SHARED_FOLDERS = ("_manual_git", "_ai_evaluation")


def _scratch_chains(project_id: str) -> list[tuple[Path, ...]]:
    """Per layout, every folder from the storage root down to the project's scratch root."""
    project = db_projects.get_by_id(project_id)
    project_name = project["project_name"] if project else project_id
    storage = storage_paths.get_storage_root(project_id, create=True)
    chains = []
    for layout in _SCRATCH_LAYOUTS:
        chain = [storage]
        for part in (*layout, _sanitize_project_name(project_name)):
            chain.append(chain[-1] / part)
        chains.append(tuple(chain))
    return chains


def _scratch_chain_of(project_id: str, root: Path) -> tuple[Path, ...]:
    """The chain whose scratch root is ``root`` (the parent of a run's folder), else the one of new runs."""
    chains = _scratch_chains(project_id)
    wanted = _scratch_path_key(Path(root).resolve(strict=False))
    return next((chain for chain in chains if _scratch_path_key(chain[-1].resolve(strict=False)) == wanted),
                chains[0])


def _project_scratch_root(project_id: str) -> Path:
    """The folder new runs of the project make their scratch in."""
    return _scratch_chains(project_id)[0][-1]


SCRATCH_MANIFEST_NAME = ".flowgate-ai-scratch.json"

SCRATCH_MANIFEST_SCHEMA = 1

# v0.2 issues ``aiv2_``; ``aiv_`` (v0.1 / pre-0139 rows) stays recognisable.
_RUN_ID_RE = re.compile(r"\Aaiv2?_[0-9]{8}_[0-9]{6}\Z")


def _safe_scratch_log(project_id: str, run_id: str, scratch: Path, action: str, reason: str) -> None:
    """Emit one escaped event without prompts, commands, credentials, or raw paths."""
    try:
        root = _scratch_chain_of(project_id, scratch.parent)[-1].resolve(strict=False)
        relative = scratch.resolve(strict=False).relative_to(root).as_posix()
    except Exception:
        relative = "<outside-managed-root>"
    logger.info("ai-invoke scratch %s", json.dumps({
        "run_id": str(run_id) if _RUN_ID_RE.fullmatch(str(run_id)) else "<invalid>",
        "scratch": relative,
        "action": action,
        "reason": reason,
    }, ensure_ascii=True))


def _is_reparse_or_symlink(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        attrs = getattr(path.lstat(), "st_file_attributes", 0)
        reparse_flag = getattr(__import__("stat"), "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        return bool(attrs & reparse_flag)
    except OSError:
        return True


def _atomic_write_manifest(scratch: Path, manifest: dict) -> None:
    target = scratch / SCRATCH_MANIFEST_NAME
    temporary = scratch / (SCRATCH_MANIFEST_NAME + ".tmp")
    data = json.dumps(manifest, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    with temporary.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(data)
        handle.flush()
    temporary.replace(target)


def _manifest_for(project_id: str, run_id: str, scratch: Path, execution_nonce: str) -> dict:
    return {
        "schema": SCRATCH_MANIFEST_SCHEMA,
        "execution_nonce": execution_nonce,
        "owner": "flowgate.ai-invoke",
        "project_id": project_id,
        "run_id": run_id,
        "scratch_path": str(scratch.resolve(strict=True)),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "completed_at": None,
        "policy": {"retention_source": "system_settings", "delete_on_complete": True},
    }


class ScratchPathConflict(FileExistsError):
    """This run's scratch directory already exists.

    The exclusive ``mkdir`` refused a path some other execution created (a retained folder
    of a run that held the same id, or a concurrent creator). Nothing of that folder is
    touched, adopted or renamed; the start fails with this one domain code instead of an
    opaque internal error. It stays a ``FileExistsError`` so callers that already move on
    to a whole new id (the AI evaluation's bounded retry) keep working unchanged.

    The message carries no path: the original OS error is chained as ``__cause__`` for the
    server log, and only the run id, phase and errno/winerror are kept as attributes.
    """

    code = "scratch_path_conflict"
    phase = "scratch_create"

    def __init__(self, run_id: str, *, os_errno=None, os_winerror=None):
        super().__init__(17, self.code)  # errno.EEXIST; strerror is the code, never a path
        self.run_id = str(run_id) if _RUN_ID_RE.fullmatch(str(run_id)) else "<invalid>"
        self.os_errno = os_errno
        self.os_winerror = os_winerror


def _create_scratch(project_id: str, run_id: str, execution_nonce: str | None = None) -> Path:
    if not _RUN_ID_RE.fullmatch(str(run_id)):
        raise ValueError("invalid ai-invoke run id")
    if not ai_run_identity.scratch_owner(project_id, run_id, execution_nonce):
        raise ai_run_identity.RunIdentityConflict()
    root = _project_scratch_root(project_id)
    root.mkdir(parents=True, exist_ok=True)
    root_resolved = root.resolve(strict=True)
    scratch = root / run_id
    # Serialize creation with deletion across processes, including the journal gap.
    with storage_fs.journal_lock("ai-run", project_id, run_id):
        if storage_fs.journal_exists("ai-run", project_id, run_id):
            raise ValueError("ai-invoke scratch has a pending delete record")
        created_at = datetime.now(timezone.utc).isoformat()
        try:
            scratch.mkdir(exist_ok=False)
        except FileExistsError as exc:
            # never exist_ok/reuse/rename/suffix. The existing folder belongs to
            # someone else; this run did not create it and must not register or clean it.
            conflict = ScratchPathConflict(run_id, os_errno=getattr(exc, "errno", None),
                                           os_winerror=getattr(exc, "winerror", None))
            logger.warning("ai-invoke scratch path conflict: run_id=%s phase=%s errno=%s winerror=%s",
                           conflict.run_id, conflict.phase, conflict.os_errno, conflict.os_winerror)
            _safe_scratch_log(project_id, run_id, scratch, "conflict", "path_exists")
            raise conflict from exc
        identity = None
        try:
            identity = storage_fs.path_identity(scratch)
            if _svc()._is_reparse_or_symlink(scratch) or scratch.resolve(strict=True).parent != root_resolved:
                raise ValueError("scratch is not a direct managed child")
            (scratch / "tmp").mkdir()
            (scratch / "cache").mkdir()
            _atomic_write_manifest(scratch, _manifest_for(project_id, run_id, scratch, execution_nonce))
        except Exception:
            try:
                if identity is None or not storage_fs.same_identity(scratch, identity):
                    raise storage_fs.DeleteJournalError("identity_mismatch")
                record = _scratch_delete_record(project_id, run_id, scratch,
                    kind="rollback", reason="create_rollback",
                    eligibility={"basis": "created_at", "at": created_at},
                    planned={"owner": "flowgate.ai-invoke", "id": run_id, "created_at": created_at,
                             "execution_nonce": execution_nonce},
                    target_identity=identity)
                _remove_journaled_scratch(project_id, run_id, record)
            except Exception as exc:
                _scratch_delete_failure(run_id, "rollback", exc)
            raise
    _safe_scratch_log(project_id, run_id, scratch, "created", "manifest_written")
    return scratch


def _validate_scratch_manifest(project_id: str, run_id: str, scratch: Path,
                               execution_nonce: str | None = None) -> tuple[Optional[dict], str]:
    if not _RUN_ID_RE.fullmatch(str(run_id)):
        return None, "invalid_run_id"
    try:
        root = _scratch_chain_of(project_id, scratch.parent)[-1].resolve(strict=True)
        if _svc()._is_reparse_or_symlink(scratch):
            return None, "reparse_or_symlink"
        resolved = scratch.resolve(strict=True)
        if resolved == root or resolved.parent != root or scratch.parent.resolve(strict=True) != root:
            return None, "outside_or_nested"
        if not resolved.is_dir() or resolved.name != run_id:
            return None, "path_identity_mismatch"
        manifest_path = resolved / SCRATCH_MANIFEST_NAME
        if _svc()._is_reparse_or_symlink(manifest_path) or not manifest_path.is_file():
            return None, "manifest_missing"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        valid_policies = (
            {"retention_days": SCRATCH_RETENTION_DAYS, "delete_on_complete": True},
            {"retention_source": "system_settings", "delete_on_complete": True},
        )
        if manifest.get("schema") != SCRATCH_MANIFEST_SCHEMA or manifest.get("owner") != "flowgate.ai-invoke":
            return None, "manifest_identity_invalid"
        if manifest.get("project_id") != project_id or manifest.get("run_id") != run_id:
            return None, "manifest_owner_mismatch"
        if manifest.get("scratch_path") != str(resolved) or manifest.get("policy") not in valid_policies:
            return None, "manifest_path_or_policy_mismatch"
        if execution_nonce is not None and (
                not execution_nonce or manifest.get("execution_nonce") != execution_nonce):
            return None, "execution_owner_mismatch"
        return manifest, "valid"
    except (OSError, RuntimeError, ValueError, TypeError, json.JSONDecodeError):
        return None, "manifest_unreadable"


def _mark_scratch_completed(project_id: str, run_id: str, scratch: Path, completed_at: str,
                            execution_nonce: str | None = None) -> bool:
    try:
        with storage_fs.journal_lock("ai-run", project_id, run_id):
            if storage_fs.journal_exists("ai-run", project_id, run_id):
                return False
            if not ai_run_identity.scratch_owner(project_id, run_id, execution_nonce):
                return False
            manifest, reason = _validate_scratch_manifest(project_id, run_id, scratch, execution_nonce)
            if manifest is None:
                _safe_scratch_log(project_id, run_id, scratch, "retained", reason)
                return False
            manifest["completed_at"] = completed_at
            target = scratch / SCRATCH_MANIFEST_NAME
            temporary = scratch / (SCRATCH_MANIFEST_NAME + ".update")
            temporary.write_text(json.dumps(manifest, ensure_ascii=True, sort_keys=True, separators=(",", ":")), encoding="utf-8")
            temporary.replace(target)
            return True
    except Exception as exc:
        _scratch_delete_failure(run_id, "mark_completed", exc)
        _safe_scratch_log(project_id, run_id, scratch, "retained", "manifest_update_failed")
        return False


def _delete_owned_scratch(project_id: str, run_id: str, scratch: Path,
                          execution_nonce: str | None = None) -> tuple[bool, str]:
    try:
        with storage_fs.journal_lock("ai-run", project_id, run_id):
            if not ai_run_identity.scratch_owner(project_id, run_id, execution_nonce):
                return False, "execution_owner_mismatch"
            manifest, reason = _validate_scratch_manifest(project_id, run_id, scratch, execution_nonce)
            if manifest is None:
                return False, reason
            # A previous failure is resumed only by the retained sweep's policy.
            if storage_fs.journal_exists("ai-run", project_id, run_id):
                return False, "delete_failed"
            record = _scratch_delete_record(project_id, run_id, scratch,
                manifest=manifest, reason="owned_delete",
                eligibility={"basis": "owned_manifest", "at": manifest.get("completed_at") or manifest.get("created_at")})
            _remove_journaled_scratch(project_id, run_id, record)
    except Exception as exc:
        _scratch_delete_failure(run_id, "owned_delete", exc)
        return False, "delete_failed"
    _safe_scratch_log(project_id, run_id, scratch, "deleted", "verified_absent")
    return True, "deleted"


def _scratch_delete_failure(run_id: str, stage: str, exc: BaseException) -> None:
    operation = "completion update" if stage == "mark_completed" else "delete"
    logger.warning("ai scratch %s failed: owner=ai-run id=%s stage=%s code=%s errno=%s winerror=%s path=%s",
        operation, run_id if _RUN_ID_RE.fullmatch(str(run_id)) else "<invalid>", stage,
        getattr(exc, "code", None) or type(exc).__name__, getattr(exc, "errno", None),
        getattr(exc, "winerror", None),
        str(run_id) if _RUN_ID_RE.fullmatch(str(run_id)) else "<outside-managed-root>")


def _scratch_path_key(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _scratch_delete_record(project_id: str, run_id: str, scratch: Path, *,
                           kind="delete", manifest=None, planned=None, reason: str,
                           eligibility: dict, target_identity=None) -> dict:
    chain = _scratch_chain_of(project_id, scratch.parent)
    root = chain[-1]
    eligibility = {**eligibility, "project_storage_root": os.path.abspath(chain[0])}
    record = storage_fs.new_journal_record("ai-run", kind, project_id, run_id,
        managed_root=root, target=scratch, manifest=manifest, planned=planned,
        completed_at=manifest.get("completed_at") if manifest else eligibility.get("finished_at"),
        reason=reason, eligibility=eligibility, target_identity=target_identity)
    if not _check_scratch_record_target(project_id, run_id, record):
        raise storage_fs.DeleteJournalError("target_missing")
    return storage_fs.write_journal(record, extra_roots=(
        storage_paths.get_storage_root() / "src", chain[0] / "src"))


def _check_scratch_record_target(project_id: str, run_id: str, record: dict) -> bool:
    """Validate the recorded Sp-to-target chain before treating a target as absent."""
    target, managed_root = Path(record["target"]), Path(record["managed_root"])
    chain = _scratch_chain_of(project_id, managed_root)
    root = chain[-1]
    if (not _RUN_ID_RE.fullmatch(run_id) or target.name != run_id
            or _scratch_path_key(target.parent) != _scratch_path_key(managed_root)
            or _scratch_path_key(managed_root) != _scratch_path_key(root)
            or record["eligibility"].get("project_storage_root") != os.path.abspath(chain[0])):
        raise storage_fs.DeleteJournalError("record_target_mismatch")
    for part in (*chain, target):
        if not storage_fs.path_present(part):
            return False
        if _svc()._is_reparse_or_symlink(part) or not part.is_dir():
            raise storage_fs.DeleteJournalError("unsafe_path")
    if not (storage_fs.same_identity(managed_root, record["root_identity"])
            and storage_fs.same_identity(target, record["target_identity"])):
        raise storage_fs.DeleteJournalError("identity_mismatch")
    return True


def _remove_journaled_scratch(project_id: str, run_id: str, record: dict) -> None:
    if _check_scratch_record_target(project_id, run_id, record):
        manifest_path = Path(record["target"]) / SCRATCH_MANIFEST_NAME
        if storage_fs.path_present(manifest_path):
            current = json.loads(manifest_path.read_text(encoding="utf-8"))
            expected = record.get("manifest")
            if expected is None:
                expected_nonce = (record.get("planned") or {}).get("execution_nonce")
                if not expected_nonce or current.get("execution_nonce") != expected_nonce:
                    raise storage_fs.DeleteJournalError("manifest_conflict")
            elif current != expected:
                raise storage_fs.DeleteJournalError("manifest_conflict")
        storage_fs.remove_managed_tree(record["target"], record["managed_root"])
    if storage_fs.path_present(record["target"]):
        raise storage_fs.DeleteJournalError("delete_incomplete")
    storage_fs.remove_journal("ai-run", project_id, run_id)


# 503daac8 introduced manifests on 2026-08-28. The run ID has only a date,
# so same-day directories cannot be classified safely as pre-manifest.
_MANIFEST_INTRODUCED_DATE = datetime(2026, 8, 28, tzinfo=timezone.utc).date()


def _aware_time(value: object) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(str(value))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except (TypeError, ValueError):
        return None


def _terminal_scratch_run(project_id: str, run_id: str, now: datetime) -> tuple[Optional[dict], str]:
    """Require a matching finished DB row and no in-memory or durable lease owner."""
    if _svc().is_run_live(run_id):
        return None, "live_run"
    try:
        if db_group_ai_leases.get_by_run_id(run_id) is not None:
            return None, "lease_present"
        row = db_ai_invoke_runs.get(run_id)
    except Exception:
        return None, "durable_state_unavailable"
    if row is None or row.get("project_id") != project_id or row.get("status") != "finished":
        return None, "terminal_record_missing"
    started = _aware_time(row.get("started_at"))
    finished = _aware_time(row.get("finished_at"))
    if started is None or finished is None or finished < started:
        return None, "terminal_time_invalid"
    if started.strftime("%Y%m%d") != run_id[4:12]:
        return None, "run_date_mismatch"
    if now - finished < scratch_retention.effective_retention():
        return None, "retention_active"
    return row, "terminal"


def _legacy_candidate(project_id: str, run_id: str, child: Path, now: datetime) -> tuple[bool, str]:
    """Classify only a pre-503daac8, manifest-absent direct managed child."""
    if not _RUN_ID_RE.fullmatch(run_id):
        return False, "invalid_run_id"
    try:
        run_date = datetime.strptime(run_id[4:12], "%Y%m%d").date()
        if run_date >= _MANIFEST_INTRODUCED_DATE:
            return False, "not_pre_manifest"
        chain = _scratch_chain_of(project_id, child.parent)
        root = chain[-1]
        if any(_svc()._is_reparse_or_symlink(part) for part in (*chain[1:], child)):
            return False, "reparse_or_symlink"
        root_resolved = root.resolve(strict=True)
        resolved = child.resolve(strict=True)
        if resolved.parent != root_resolved or child.parent.resolve(strict=True) != root_resolved:
            return False, "outside_or_nested"
        if not resolved.is_dir() or resolved.name != run_id:
            return False, "path_identity_mismatch"
        if any((resolved / name).exists() or (resolved / name).is_symlink() for name in (
            SCRATCH_MANIFEST_NAME, SCRATCH_MANIFEST_NAME + ".tmp",
            SCRATCH_MANIFEST_NAME + ".update",
        )):
            return False, "manifest_present_invalid"
        modified = datetime.fromtimestamp(child.stat().st_mtime, timezone.utc)
        if now - modified < scratch_retention.effective_retention():
            return False, "legacy_recently_modified"
    except (OSError, RuntimeError, ValueError):
        return False, "legacy_path_unverifiable"
    return True, "legacy_candidate"


def _delete_legacy_scratch(project_id: str, run_id: str, child: Path, now: datetime) -> tuple[bool, str]:
    """Recheck path, manifest absence, and durable state immediately before removal."""
    try:
        with storage_fs.journal_lock("ai-run", project_id, run_id):
            valid, reason = _legacy_candidate(project_id, run_id, child, now)
            if not valid:
                return False, reason
            row, reason = _terminal_scratch_run(project_id, run_id, now)
            if row is None:
                return False, reason
            if row.get("execution_nonce") or ai_run_identity.get_store()._fetch_one(
                    "SELECT run_id FROM ai_run_owners WHERE run_id = ?", [run_id]):
                return False, "legacy_owner_conflict"
            if storage_fs.journal_exists("ai-run", project_id, run_id):
                return False, "delete_failed"
            modified = datetime.fromtimestamp(child.stat().st_mtime, timezone.utc).isoformat()
            record = _scratch_delete_record(project_id, run_id, child, reason="legacy_terminal",
                eligibility={"basis": "legacy_mtime", "at": modified, "finished_at": row["finished_at"]})
            _remove_journaled_scratch(project_id, run_id, record)
    except Exception as exc:
        _scratch_delete_failure(run_id, "legacy_delete", exc)
        return False, "delete_failed"
    _safe_scratch_log(project_id, run_id, child, "deleted", "verified_legacy_terminal")
    return True, "deleted"


def _recorded_scratch_eligible(project_id: str, run_id: str, record: dict, now: datetime) -> bool:
    """Resume evidence only; never broaden the ordinary manifest/legacy validators."""
    if _svc().is_run_live(run_id) or db_group_ai_leases.get_by_run_id(run_id) is not None:
        return False
    row = db_ai_invoke_runs.get(run_id)
    if record["kind"] == "rollback":
        planned = record["planned"] or {}
        created = _aware_time(planned.get("created_at"))
        return (planned.get("owner") == "flowgate.ai-invoke" and planned.get("id") == run_id
                and ai_run_identity.scratch_owner(project_id, run_id, planned.get("execution_nonce"))
                and row is None and created is not None
                and now - created >= scratch_retention.effective_retention())
    manifest = record["manifest"]
    if manifest is not None and (not ai_run_identity.scratch_owner(
            project_id, run_id, manifest.get("execution_nonce"))
            or row is not None and row.get("execution_nonce") != manifest.get("execution_nonce")):
        return False
    if manifest is None:
        modified = _aware_time(record["eligibility"].get("at"))
        if (record["reason"] != "legacy_terminal" or record["eligibility"].get("basis") != "legacy_mtime"
                or datetime.strptime(run_id[4:12], "%Y%m%d").date() >= _MANIFEST_INTRODUCED_DATE
                or modified is None or now - modified < scratch_retention.effective_retention()):
            return False
        # The original mtime is authoritative after our own partial deletion.
        for name in (SCRATCH_MANIFEST_NAME, SCRATCH_MANIFEST_NAME + ".tmp", SCRATCH_MANIFEST_NAME + ".update"):
            if storage_fs.path_present(Path(record["target"]) / name):
                return False
        terminal, _ = _terminal_scratch_run(project_id, run_id, now)
        return (terminal is not None and not terminal.get("execution_nonce")
                and ai_run_identity.get_store()._fetch_one(
                    "SELECT run_id FROM ai_run_owners WHERE run_id = ?", [run_id]) is None)
    valid_policies = (
        {"retention_days": SCRATCH_RETENTION_DAYS, "delete_on_complete": True},
        {"retention_source": "system_settings", "delete_on_complete": True},
    )
    if (manifest.get("schema") != SCRATCH_MANIFEST_SCHEMA or manifest.get("owner") != "flowgate.ai-invoke"
            or manifest.get("project_id") != project_id or manifest.get("run_id") != run_id
            or manifest.get("scratch_path") != str(Path(record["target"]).resolve(strict=True))
            or manifest.get("policy") not in valid_policies
            or manifest.get("completed_at") != record["completed_at"]):
        return False
    completed = _aware_time(manifest.get("completed_at"))
    if completed is None:
        if manifest.get("completed_at") is not None:
            return False
        created = _aware_time(manifest.get("created_at"))
        terminal, _ = _terminal_scratch_run(project_id, run_id, now)
        finished = _aware_time(terminal.get("finished_at")) if terminal else None
        return created is not None and finished is not None and created <= finished
    # Completed manifests retain the existing sweep's authority without a DB row.
    # If a row exists, contradictory or active durable ownership blocks resumption.
    if row is not None:
        started, finished = _aware_time(row.get("started_at")), _aware_time(row.get("finished_at"))
        if (row.get("project_id") != project_id or row.get("status") != "finished"
                or started is None or finished is None or finished < started
                or started.strftime("%Y%m%d") != run_id[4:12]):
            return False
    return now - completed >= scratch_retention.effective_retention()


def _resume_pending_scratches(project_id: str, now: datetime) -> set[str]:
    entries = storage_fs.list_journals("ai-run", project_id)
    pending = {entry.record_id for entry in entries}
    for entry in entries:
        try:
            if entry.error:
                raise storage_fs.DeleteJournalError(entry.error)
            with storage_fs.journal_lock("ai-run", project_id, entry.record_id):
                record = storage_fs.read_journal("ai-run", project_id, entry.record_id)
                if not _check_scratch_record_target(project_id, entry.record_id, record):
                    storage_fs.remove_journal("ai-run", project_id, entry.record_id)
                    continue
                target = Path(record["target"])
                manifest_path = target / SCRATCH_MANIFEST_NAME
                if storage_fs.path_present(manifest_path):
                    if (_svc()._is_reparse_or_symlink(manifest_path) or not manifest_path.is_file()
                            or json.loads(manifest_path.read_text(encoding="utf-8")) != record["manifest"]):
                        raise storage_fs.DeleteJournalError("manifest_conflict")
                if _recorded_scratch_eligible(project_id, entry.record_id, record, now):
                    _remove_journaled_scratch(project_id, entry.record_id, record)
        except Exception as exc:
            _scratch_delete_failure(entry.record_id, "resume", exc)
    return pending


def _scratch_children(project_id: str):
    """What lies in the project's scratch roots, the earlier one included."""
    for chain in _scratch_chains(project_id):
        root = chain[-1]
        if root.is_dir() and not _svc()._is_reparse_or_symlink(root):
            yield from root.iterdir()


def _remove_empty_earlier_scratch(project_id: str) -> None:
    """``rmdir`` what is left empty of the earlier ``scratch`` folder: the project's root, then the folder itself."""
    chain = _scratch_chains(project_id)[1]
    parent = chain[-2]
    if _svc()._is_reparse_or_symlink(parent):
        return  # absent, or a link: nothing below it is touched
    for folder in (chain[-1], *(parent / name for name in _EARLIER_SHARED_FOLDERS), parent):
        storage_fs.remove_if_empty(folder)


def _cleanup_retained_scratches(project_id: str) -> None:
    """Sweep proven retained, crash orphan, and pre-manifest run scratch."""
    try:
        now = datetime.now(timezone.utc)
        pending = _resume_pending_scratches(project_id, now)
        for child in _scratch_children(project_id):
            run_id = child.name
            if run_id in pending:
                continue
            if not child.is_dir() or _svc()._is_reparse_or_symlink(child):
                _safe_scratch_log(project_id, run_id, child, "skipped", "not_owned_directory")
                continue
            manifest, reason = _validate_scratch_manifest(project_id, run_id, child)
            if manifest is None:
                if reason != "manifest_missing":
                    _safe_scratch_log(project_id, run_id, child, "skipped", reason)
                    continue
                valid, reason = _legacy_candidate(project_id, run_id, child, now)
                if valid:
                    row, reason = _terminal_scratch_run(project_id, run_id, now)
                    valid = row is not None
                if valid:
                    deleted, reason = _delete_legacy_scratch(project_id, run_id, child, now)
                    if deleted:
                        continue
                _safe_scratch_log(project_id, run_id, child, "skipped", reason)
                continue
            expected_nonce = manifest.get("execution_nonce")
            if not ai_run_identity.scratch_owner(project_id, run_id, expected_nonce):
                _safe_scratch_log(project_id, run_id, child, "retained", "execution_owner_mismatch")
                continue
            durable = db_ai_invoke_runs.get(run_id)
            if durable is not None and durable.get("execution_nonce") != expected_nonce:
                _safe_scratch_log(project_id, run_id, child, "retained", "record_owner_mismatch")
                continue
            completed = _aware_time(manifest.get("completed_at"))
            if completed is None:
                if manifest.get("completed_at") is not None:
                    _safe_scratch_log(project_id, run_id, child, "skipped", "completion_time_invalid")
                    continue
                created = _aware_time(manifest.get("created_at"))
                row, reason = _terminal_scratch_run(project_id, run_id, now)
                finished = _aware_time(row.get("finished_at")) if row else None
                if created is None or finished is None or created > finished:
                    reason = "orphan_evidence_mismatch" if row else reason
                    _safe_scratch_log(project_id, run_id, child, "skipped", reason)
                    continue
                # No manifest rewrite is needed: the durable terminal timestamp is
                # authoritative, and deletion still revalidates manifest identity.
            elif now - completed < scratch_retention.effective_retention():
                _safe_scratch_log(project_id, run_id, child, "retained", "retention_active")
                continue
            if _svc().is_run_live(run_id):
                _safe_scratch_log(project_id, run_id, child, "retained", "live_run")
                continue
            try:
                if db_group_ai_leases.get_by_run_id(run_id) is not None:
                    _safe_scratch_log(project_id, run_id, child, "retained", "lease_present")
                    continue
            except Exception:
                _safe_scratch_log(project_id, run_id, child, "retained", "durable_state_unavailable")
                continue
            deleted, delete_reason = _svc()._delete_owned_scratch(project_id, run_id, child, expected_nonce)
            if not deleted:
                _safe_scratch_log(project_id, run_id, child, "retained", delete_reason)
        _remove_empty_earlier_scratch(project_id)
    except Exception as exc:
        _scratch_delete_failure("", "sweep", exc)


# one AI-run scratch sweep per project at a time, off
# the caller's thread. Since 0090 a retained backlog is really deleted, so a sweep awaited inside
# start_run kept the request -- and the bootstrap's Graph recovery replay -- open for minutes.
# A request that finds its project already sweeping only asks for one more pass after it.
_run_sweep_lock = threading.Lock()
_run_sweeping: set[str] = set()
_run_sweep_again: set[str] = set()


def _claim_run_sweep(project_id: str) -> bool:
    with _run_sweep_lock:
        if project_id in _run_sweeping:
            _run_sweep_again.add(project_id)
            return False
        _run_sweeping.add(project_id)
        return True


def _run_claimed_sweep(project_id: str, sweep: Callable[[str], None]) -> None:
    """Sweep under the project's claim, again while a pass was asked for; always release."""
    try:
        while True:
            sweep(project_id)
            with _run_sweep_lock:
                if project_id not in _run_sweep_again:
                    _run_sweeping.discard(project_id)
                    return
                _run_sweep_again.discard(project_id)
    except BaseException:
        with _run_sweep_lock:
            _run_sweeping.discard(project_id)
            _run_sweep_again.discard(project_id)
        raise


def _run_sweep_in_background(project_id: str, sweep: Callable[[str], None]) -> None:
    try:
        _run_claimed_sweep(project_id, sweep)
    except Exception:
        logger.warning("ai-run scratch sweep failed for project %s", project_id, exc_info=True)


def request_run_scratch_sweep(project_id: str) -> threading.Thread | None:
    """Start the project's retained-scratch sweep on a daemon thread and return at once.

    The delete rules, ownership/lease checks and records are _cleanup_retained_scratches'
    own, unchanged. A thread that cannot start is only logged: the next request or the
    next boot sweeps again, never a synchronous fallback ('s sweep_on_issue shape).
    """
    sweep = _svc()._cleanup_retained_scratches
    if not _claim_run_sweep(project_id):
        return None
    thread = threading.Thread(target=_run_sweep_in_background, args=(project_id, sweep),
                              name="ai-run-scratch-sweep", daemon=True)
    try:
        thread.start()
    except Exception:
        with _run_sweep_lock:
            _run_sweeping.discard(project_id)
            _run_sweep_again.discard(project_id)
        logger.warning("ai-run scratch sweep could not start for project %s", project_id, exc_info=True)
        return None
    return thread


def startup_sweep_run_scratches() -> int:
    """Sweep all known projects after startup lease recovery, including inactive ones.

    Runs on the bootstrap's scratch sweep thread under the same per-project claim, so a
    project a request is already sweeping gets one more pass there instead of a second sweep.
    """
    projects = db_projects.list_projects()
    for project in projects:
        if _claim_run_sweep(project["project_id"]):
            _run_claimed_sweep(project["project_id"], _cleanup_retained_scratches)
    try:
        _remove_empty_earlier_scratch("_ai_evaluation")  # the folders of no project, also with no project left
    except Exception as exc:
        _scratch_delete_failure("", "sweep", exc)
    return len(projects)
