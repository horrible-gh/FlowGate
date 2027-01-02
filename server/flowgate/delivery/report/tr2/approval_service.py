"""Strong TR2 approval: one source lock, one Git commit, one outer DB finalize."""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from flowgate.workspace.document.repository import documents as db_docs
from flowgate.delivery.gate import run_folders
from flowgate.delivery.gate.repository import git_integration as db_git
from flowgate.delivery.report.repository import tr2_approval_attempts as db_attempts
from flowgate.delivery.report.repository import tr_commit_ledger as db_ledger
from flowgate.delivery.report.repository import tr_history_recovery as db_recovery
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.infra.db.connection import after_commit, get_store, in_transaction, now_iso
from flowgate.delivery.report.tr2 import precheck as tr2_precheck, service as tr2
from flowgate.delivery.report.tr2 import command_admission as admission
from flowgate.delivery.report.tr2.apply_adapter import adapter
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.verify.runs import command as test_command_service
from flowgate.workspace.document.core.mutation_policy import assert_group_mutation_allowed
from flowgate.infra.storage import paths as storage_paths
from flowgate.flow.workflow.pipeline.event_logger import log_state_changed
from flowgate.flow.workflow.pipeline.transition_rules import check_permission, get_doc_review_rule

log = logging.getLogger(__name__)
COMMAND_TIMEOUT_SEC = 600
GATE_TIMEOUT_SEC = 3600
ATTEMPT_STALE_SEC = 600
HEARTBEAT_SEC = 30


def _raise(code: str, loc: str = "approval", **details):
    raise tr2.Tr2ValidationError(code, loc, details)


def _backup_root(doc: dict) -> Path:
    return (storage_paths.get_storage_root(doc["project_id"]) /
            "tr2_approval_backups" / doc["project_id"] / doc["group_id"]).resolve()


def _git(root: Path, args: list[str]):
    return git_service._run_git(args, cwd=root)


def _head(root: Path) -> str:
    proc = _git(root, ["rev-parse", "HEAD"])
    sha = (proc.stdout or "").strip()
    if proc.returncode != 0 or len(sha) != 40:
        _raise("tr2_git_unavailable", "HEAD")
    return sha


def _clean(root: Path) -> bool:
    return git_service.probe_worktree_pending_changes(root) is False


def _check_commands(doc: dict, spec: dict) -> list[dict]:
    return admission.require_admitted(
        admission.classify_gate_commands(doc["project_id"], spec["gate"]["commands"]))


def _queued_command(cmd: str, root: Path, timeout: int, attempt_id: str, doc: dict,
                    locale: str = "ko") -> tuple[bool, int | None, str]:
    """``(timed out, exit code, combined output)`` of one gate command, as ``run_command`` gave it.
    registered on the command queue (Self-check line) and waited for. Its temp folder is a run folder of
    ``doc``'s Flow, removed when it ends."""
    from flowgate.infra.process import command_limits, command_queue, command_requests
    argv, cwd = command_requests.shell_request(cmd, root)
    tmp = run_folders.make(doc["project_id"], doc["group_id"], "tr2", attempt_id)
    try:
        result = command_requests.outcome(command_queue.run(
            command_limits.SELFCHECK, argv, cwd,
            env_ref=command_requests.env_ref("child", tmp=str(tmp), locale=locale),
            timeout_seconds=timeout, source_ref=f"tr2:{attempt_id}"))
    finally:
        run_folders.remove(tmp)
    output = result.stdout_tail + result.stderr_tail
    if result.refusal is not None:
        output = command_requests.refusal_text(result.refusal, locale)
    elif result.unfinished and not output:
        output = result.error_code or "command_failed"
    return result.timed_out, None if result.timed_out or result.unfinished else result.exit_code, output


def _run_validation(root: Path, commands: list[dict], attempt_id: str, doc: dict, locale: str = "ko") -> dict:
    if not commands:
        return {"status": "skipped_no_commands", "commands": []}
    deadline = time.monotonic() + GATE_TIMEOUT_SEC
    results = []
    for item in commands:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {"status": "failed", "reason": "gate_timeout", "commands": results}
        stop = threading.Event()
        def heartbeat():
            while not stop.wait(HEARTBEAT_SEC):
                try:
                    db_attempts.update(attempt_id, heartbeat_at=now_iso())
                except Exception:
                    log.warning("TR2 heartbeat failed for %s", attempt_id, exc_info=True)
        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()
        start = time.monotonic()
        try:
            timed_out, exit_code, output = _queued_command(
                item["command"], root, max(1, min(COMMAND_TIMEOUT_SEC, int(remaining))), attempt_id, doc, locale)
        except Exception as exc:
            timed_out, exit_code, output = False, None, str(exc)
        finally:
            stop.set()
            thread.join(timeout=1)
        record = {**item, "exit_code": exit_code, "timed_out": timed_out,
                  "elapsed_seconds": round(time.monotonic() - start, 3),
                  "output_tail": output[-4000:]}
        results.append(record)
        db_attempts.update(attempt_id, validation_json={"status": "running", "commands": results})
        if timed_out or exit_code != 0:
            return {"status": "failed", "reason": "timeout" if timed_out else "exit_code",
                    "commands": results}
    return {"status": "passed", "commands": results}


def _commit_exact(locked, checked: dict, attempt_id: str) -> tuple[str, list[str]]:
    tr2_precheck.assert_source_lock(locked)
    paths = tr2.target_set(checked["spec"])
    if not paths or not checked["spec"]["edits"]:
        _raise("tr2_spec_invalid", "edit_spec.edits")
    status = _git(locked.root, ["status", "--porcelain", "-z", "--untracked-files=all"])
    if status.returncode != 0:
        _raise("tr2_commit_failed", "git_status")
    changed = set()
    entries = (status.stdout or "").split("\0")
    for entry in entries:
        if entry:
            changed.add(entry[3:])
    if changed != set(paths):
        _raise("tr2_commit_failed", "unexpected_paths", expected=paths, actual=sorted(changed))
    if _git(locked.root, ["add", "--", *paths]).returncode != 0:
        _raise("tr2_commit_failed", "git_add")
    staged = _git(locked.root, ["diff", "--cached", "--name-only", "-z"])
    if staged.returncode != 0 or set(filter(None, staged.stdout.split("\0"))) != set(paths):
        _raise("tr2_commit_failed", "staged_paths")
    subject = f"feat(tr2): approve {checked['document']['doc_id'].rsplit('.', 1)[-1]}"
    cfg = db_git.get_config(locked.project_id) or {}
    proc = git_service._run_git(
        [*git_service._GIT_IDENT, "commit", "-m", subject], cwd=locked.root,
        author_env=git_service._author_env_from_cfg(cfg))
    if proc.returncode != 0:
        _raise("tr2_commit_failed", "git_commit", reason=(proc.stderr or "")[-500:])
    sha = _head(locked.root)
    db_attempts.update(attempt_id, commit_sha=sha,
                       commit_json={"commit_sha": sha, "subject": subject, "paths": paths})
    return sha, paths


def _compensate(locked, attempt: dict, checked: dict | None) -> None:
    """Reset only our exact HEAD while holding the project lock; verify both trees."""
    sha = attempt.get("commit_sha")
    parent = attempt.get("pre_apply_head_sha")
    if not sha or not parent or _head(locked.root) != sha:
        _raise("tr2_recovery_required", "git_head")
    parent_check = _git(locked.root, ["rev-parse", "HEAD^"])
    if parent_check.returncode != 0 or (parent_check.stdout or "").strip() != parent:
        _raise("tr2_recovery_required", "git_parent")
    if not _clean(locked.root):
        _raise("tr2_recovery_required", "worktree_dirty")
    if _git(locked.root, ["reset", "--hard", parent]).returncode != 0:
        _raise("tr2_recovery_required", "git_reset")
    if _head(locked.root) != parent or not _clean(locked.root):
        _raise("tr2_recovery_required", "git_verify")
    if checked is None:
        journal = json.loads(attempt.get("precheck_json") or "{}")
        spec = journal.get("spec")
        if not isinstance(spec, dict) or tr2.spec_fingerprint(spec) != attempt["spec_fingerprint"]:
            _raise("tr2_recovery_required", "stored_spec")
    else:
        spec = checked["spec"]
    if tr2.target_fingerprint(spec, locked.root) != attempt["baseline_fingerprint"]:
        _raise("tr2_recovery_required", "baseline_fingerprint")


def _rollback(locked, attempt: dict, checked: dict | None, error: Exception) -> None:
    attempt_id = attempt["attempt_id"]
    db_attempts.update(attempt_id, phase="rollback")
    try:
        current = db_attempts.by_id(attempt_id)
        # A process can fail between `git commit` and journaling its SHA. The
        # project lock excludes a foreign writer, but verify the direct parent
        # before treating this HEAD as our commit.
        if not current.get("commit_sha") and current.get("pre_apply_head_sha"):
            head = _head(locked.root)
            if head != current["pre_apply_head_sha"]:
                parent = _git(locked.root, ["rev-parse", "HEAD^"])
                if parent.returncode != 0 or (parent.stdout or "").strip() != current["pre_apply_head_sha"]:
                    _raise("tr2_recovery_required", "unknown_git_head")
                current = db_attempts.update(attempt_id, commit_sha=head)
        if current.get("commit_sha"):
            _compensate(locked, current, checked)
        else:
            bundle = current.get("backup_bundle_id")
            if not bundle:
                _raise("tr2_recovery_required", "backup_bundle_id")
            if checked is None:
                journal = json.loads(current.get("precheck_json") or "{}")
                spec = journal.get("spec")
                if not isinstance(spec, dict) or tr2.spec_fingerprint(spec) != current["spec_fingerprint"]:
                    _raise("tr2_recovery_required", "stored_spec")
            else:
                spec = checked["spec"]
            tr2_precheck.restore_locked(locked, spec, current["baseline_fingerprint"],
                                        _backup_root(db_docs.get_by_id(current["tr2_doc_id"])),
                                        bundle, restart=True)
            if _git(locked.root, ["reset", "--mixed", "HEAD"]).returncode != 0 or not _clean(locked.root):
                _raise("tr2_recovery_required", "worktree_cleanup")
        code = error.code if isinstance(error, tr2.Tr2ValidationError) else "tr2_apply_failed"
        db_attempts.finish(attempt_id, state="failed", result_code="recovered_rollback",
                           error_code=code, error_detail=str(error))
    except Exception as recovery_error:
        db_attempts.finish(attempt_id, state="recovery_required", result_code="failed",
                           error_code="tr2_recovery_required", error_detail=str(recovery_error))
        _raise("tr2_recovery_required", "rollback", reason=str(recovery_error))


def _stale(row: dict) -> bool:
    try:
        stamp = datetime.fromisoformat(str(row["heartbeat_at"]).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - stamp).total_seconds() > ATTEMPT_STALE_SEC
    except (ValueError, TypeError):
        return True


def _recover_stale(locked, row: dict) -> None:
    phase = row["phase"]
    if phase in {"created", "precheck", "snapshot"}:
        db_attempts.finish(row["attempt_id"], state="failed", result_code="recovered_no_write")
        return
    if row.get("commit_sha"):
        doc = db_docs.get_by_id(row["tr2_doc_id"])
        ledger = db_ledger.get_by_id(row["ledger_row_id"]) if row.get("ledger_row_id") else None
        reachable = _git(locked.root, ["merge-base", "--is-ancestor", row["commit_sha"], "HEAD"])
        if (doc and doc.get("doc_review_status") == "approved" and ledger
                and int(doc.get("revision_no") or 0) == int(row["document_revision"])
                and ledger.get("state") == "live"
                and ledger.get("doc_id") == row["tr2_doc_id"]
                and ledger.get("group_id") == row["group_id"]
                and ledger.get("commit_sha") == row["commit_sha"]
                and reachable.returncode == 0):
            db_attempts.finish(row["attempt_id"], state="succeeded", result_code="succeeded")
            return
        if (doc and get_doc_review_rule(doc.get("doc_review_status") or "", "approve") == "approved"
                and not ledger):
            _rollback(locked, row, None, RuntimeError("stale Git commit"))
            return
    elif phase in {"apply", "validation", "commit", "rollback"}:
        _rollback(locked, row, None, RuntimeError("stale approval"))
        return
    db_attempts.finish(row["attempt_id"], state="recovery_required", result_code="failed",
                       error_code="tr2_recovery_required", error_detail="stale state contradiction")
    _raise("tr2_recovery_required", "stale_attempt")


def retry_state(doc: dict) -> dict:
    """Whether the latest failed/stale attempt may be retried, decided by the server.

    A retry is an ordinary approval request whose ``request_key`` is derived from the
    attempt it retries, so repeated clicks replay one retry attempt instead of starting
    new rounds. Non-retryable failures need a new revision; a recovery_required,
    running or succeeded attempt is never retried.
    """
    from flowgate.delivery.report.tr2.errors import TR2_ERRORS
    latest = db_attempts.latest_by_doc(doc["doc_id"])
    state = {"allowed": False, "reason": None, "mode": None,
             "attempt_id": latest["attempt_id"] if latest else None,
             "error_code": latest.get("error_code") if latest else None,
             "request_key": None}
    if latest is None:
        return {**state, "reason": "no_attempt"}
    if db_attempts.recovery_required(doc["doc_id"]):
        return {**state, "reason": "recovery_required"}
    if get_doc_review_rule(doc.get("doc_review_status") or "", "approve") != "approved":
        return {**state, "reason": "review_status"}
    if latest["state"] == "in_progress":
        if not _stale(latest):
            return {**state, "reason": "in_progress"}
        mode = "recover_stale"
    elif latest["state"] == "failed":
        spec = TR2_ERRORS.get(latest.get("error_code") or "")
        if spec is None or not spec.retryable:
            return {**state, "reason": "not_retryable"}
        if int(latest["document_revision"]) != int(doc.get("revision_no") or 0):
            return {**state, "reason": "revision_changed"}
        mode = "new_attempt"
    else:
        return {**state, "reason": latest["state"]}
    return {**state, "allowed": True, "mode": mode,
            "request_key": f"retry:{latest['attempt_id']}"}


def _replay(row: dict) -> dict:
    state = row["state"]
    if state == "succeeded":
        doc = db_docs.get_by_id(row["tr2_doc_id"])
        if doc and doc.get("doc_review_status") == "approved":
            return doc
        _raise("tr2_history_invariant_error", "attempt_replay")
    if state == "failed":
        _raise(row.get("error_code") or "tr2_precheck_failed", "attempt_replay",
               attempt_id=row["attempt_id"])
    _raise("tr2_recovery_required" if state == "recovery_required" else "tr2_in_progress",
           "attempt_replay", attempt_id=row["attempt_id"])


def approve(*, doc_id: str, actor_user_id: str, user_permissions: set[str],
            mutation_principal, expected_revision: int | None = None,
            request_key: str | None = None, locale: str = "ko",
            expected_command_admission_fingerprint: str | None = None, completion_hook=None,
            decision_check=None, finalize_guard=None) -> dict:
    """``completion_hook`` (the earlier change the earlier implementation, T-1 — the v0.2 card completion's TR2 effect,
    ``flowgate.flow.card.completion.own_effects``): called with the approved document inside the finalize transaction, after
    the ledger and the review CAS; it writes the v0.2 completion (its record and its own document event, the system as
    the actor), so no person's state change is logged for it (``log_state_changed`` is skipped). It may raise to roll
    the finalize back (the source change is then rolled back as any finalize failure is). None: as before."""
    if in_transaction():
        _raise("tr2_nested_transaction")
    doc = db_docs.get_by_id(doc_id)
    if not doc or doc.get("type_code") != "TR2":
        _raise("tr2_workflow_conflict", "doc_id")
    if mutation_principal is None:
        _raise("tr2_principal_required")
    if not check_permission(user_permissions, ("document.approve",)):
        from flowgate.flow.workflow.pipeline.service import PermissionError
        raise PermissionError("Insufficient permissions: document.approve is required")
    if request_key is not None and (not isinstance(request_key, str) or not request_key or len(request_key) > 64):
        _raise("tr2_spec_invalid", "request_key")
    if request_key:
        replay = db_attempts.by_request_key(request_key)
        if replay:
            if replay["tr2_doc_id"] != doc_id:
                _raise("tr2_workflow_conflict", "request_key")
            if replay["state"] != "in_progress" or not _stale(replay):
                return _replay(replay)
    assert_group_mutation_allowed(doc["group_id"], mutation_principal, "tr2_approve")
    if decision_check is not None:
        decision_check()
    with tr2_precheck.source_lock(doc["project_id"], doc["group_id"], request_key=request_key) as locked:
        # delete-vs-approval: the document may disappear while this request waits for
        # the mutex. Re-read before creating an attempt, backup, or source mutation.
        doc = db_docs.get_by_id(doc_id)
        if (not doc or doc.get("type_code") != "TR2"
                or doc.get("project_id") != locked.project_id
                or doc.get("group_id") != locked.group_id):
            _raise("tr2_workflow_conflict", "doc_id")
        if db_recovery.has_unresolved(doc["group_id"]):
            _raise("tr_history_recovery_required", "history_recovery")
        if request_key:
            replay = db_attempts.by_request_key(request_key)
            if replay and replay["state"] != "in_progress":
                return _replay(replay)
        # (RC3): a reopen whose commit cancel was blocked leaves this TR2's
        # previous approval commit live. Approving on top of it would commit again over the
        # already-applied source; only a successful cancel retry clears the state.
        if tr2.revert_pending(doc):
            _raise("tr2_revert_pending", "tr_commit", reason="commit_cancel_blocked")
        if db_attempts.recovery_required(doc_id):
            _raise("tr2_recovery_required", "prior_attempt")
        active = db_attempts.in_progress(doc_id)
        if active:
            if not _stale(active):
                _raise("tr2_in_progress", "prior_attempt", attempt_id=active["attempt_id"])
            _recover_stale(locked, active)
            if request_key and active.get("request_key") == request_key:
                return _replay(db_attempts.by_id(active["attempt_id"]))
        doc = db_docs.get_by_id(doc_id)
        if doc.get("doc_review_status") == "approved":
            success = db_attempts.latest_success(doc_id)
            if success and success["document_revision"] == int(doc.get("revision_no") or 0):
                return doc
            _raise("tr2_history_invariant_error", "approved_without_attempt")
        # no new apply attempt. The replay, stale-attempt recovery and the already
        # applied revision above still run, so an interrupted apply is rolled back cleanly.
        from flowgate.delivery.report.tr2 import retirement
        if retirement.is_retired():
            retirement.refuse("approval")
        if decision_check is None and get_doc_review_rule(doc.get("doc_review_status") or "", "approve") != "approved":
            _raise("tr2_workflow_conflict", "review_status")
        revision = int(doc.get("revision_no") or 0)
        if expected_revision is not None and expected_revision != revision:
            _raise("tr2_spec_changed", "revision_no")
        prior = db_attempts.latest_success(doc_id)
        if prior and int(prior["document_revision"]) >= revision:
            _raise("tr2_history_revision_required", "revision_no")
        body = tr2.load_current(doc)
        spec = tr2.canonicalize(tr2.validate(body, doc=doc))["edit_spec"]
        fingerprint = tr2.spec_fingerprint(spec)
        baseline = body.get("baseline_fingerprint")
        if not isinstance(baseline, str) or not tr2._SOURCE_HEX.fullmatch(baseline):
            _raise("tr2_history_invariant_error", "baseline_fingerprint")
        attempt = db_attempts.create(doc=doc, actor_user_id=actor_user_id,
                                     spec_fingerprint=fingerprint,
                                     baseline_fingerprint=baseline, request_key=request_key)
        attempt_id = attempt["attempt_id"]
        checked = None
        mutated = False
        finalized = False
        try:
            db_attempts.update(attempt_id, phase="precheck")
            checked = tr2_precheck.authoritative_precheck(
                doc_id, locked, expected_revision=revision,
                expected_spec_fingerprint=fingerprint)
            gate_admission = admission.classify_gate_commands(
                doc["project_id"], checked["spec"]["gate"]["commands"])
            if (expected_command_admission_fingerprint is not None and
                    gate_admission["fingerprint"] != expected_command_admission_fingerprint):
                _raise("tr2_spec_changed", "command_admission_fingerprint")
            commands = admission.require_admitted(gate_admission)
            head = _head(locked.root)
            db_attempts.update(attempt_id, pre_apply_head_sha=head,
                               live_fingerprint=checked["evaluation"]["live_fingerprint"],
                               precheck_json={"targets": tr2.target_set(spec), "commands": commands,
                                              "command_admission_fingerprint": gate_admission["fingerprint"],
                                              "gate_admission": admission.public_admission(gate_admission),
                                              "spec": checked["spec"]})
            db_attempts.update(attempt_id, phase="snapshot")
            bundle = adapter.create_backup(spec, locked.root, _backup_root(doc), baseline=baseline)
            db_attempts.update(attempt_id, backup_bundle_id=bundle, phase="apply")
            mutated = True
            applied = adapter.apply_all(spec, locked.root, _backup_root(doc), bundle)
            db_attempts.update(attempt_id, phase="validation", apply_json=applied)
            validation = _run_validation(locked.root, commands, attempt_id, doc, locale)
            db_attempts.update(attempt_id, validation_json=validation)
            if validation["status"] == "failed":
                _raise("tr2_validation_failed", "gate", reason=validation.get("reason"))
            db_attempts.update(attempt_id, phase="commit")
            sha, paths = _commit_exact(locked, checked, attempt_id)
            db_attempts.update(attempt_id, phase="finalize")
            def finalize():
                with get_store().transaction():
                    if decision_check is not None:
                        decision_check()
                    fresh = db_docs.get_by_id(doc_id)
                    if not fresh or int(fresh.get("revision_no") or 0) != revision:
                        _raise("tr2_spec_changed", "revision_no")
                    fresh_review_status = fresh.get("doc_review_status") or ""
                    if decision_check is None and get_doc_review_rule(fresh_review_status, "approve") != "approved":
                        _raise("tr2_spec_changed", "review_status",
                               current_review_status=fresh_review_status)
                    fresh_body = tr2.load_current(fresh)
                    fresh_spec = tr2.canonicalize(tr2.validate(fresh_body, doc=fresh))["edit_spec"]
                    if tr2.spec_fingerprint(fresh_spec) != fingerprint:
                        _raise("tr2_spec_changed", "spec_fingerprint")
                    ledger = db_ledger.record_commit(group_id=doc["group_id"], doc_id=doc_id,
                                                     commit_sha=sha,
                                                     commit_subject=f"feat(tr2): approve {doc_id.rsplit('.', 1)[-1]}")
                    if not ledger or not ledger.get("id"):
                        _raise("tr2_history_invariant_error", "ledger")
                    if not db_docs.update_review_cas(doc_id, revision, fresh_review_status,
                                                     {"doc_review_status": "approved"}):
                        _raise("tr2_spec_changed", "review_cas")
                    next_head = tr2.effective_head_for(doc_id)
                    if next_head and next_head.get("result_doc_id") == doc_id:
                        _raise("tr2_workflow_conflict", "workflow_progression")
                    if completion_hook is not None:
                        completion_hook(db_docs.get_by_id(doc_id))
                    else:
                        log_state_changed(project_id=doc["project_id"], actor_user_id=actor_user_id,
                                          from_state=f"review:{fresh_review_status}",
                                          to_state="review:approved",
                                          group_id=doc["group_id"], document_id=doc.get("id"),
                                          action_code="review_approve")
                    db_attempts.finish(attempt_id, state="succeeded", result_code="succeeded",
                                       ledger_row_id=ledger["id"],
                                       ledger_json={"id": ledger["id"], "commit_sha": sha})
                    def notify():
                        from flowgate.flow.workflow.decision import rework as workflow_rework_service
                        workflow_rework_service.clear_return_point_if_complete(doc["group_id"], doc)
                    after_commit(notify)
                    after_commit(lambda: test_command_service.reflect_tr2_validation_success(
                        doc["project_id"], doc_id, attempt_id, sha, validation["commands"]))
            # Graph decisions acquire their Flow guard before the finalize transaction.
            # A rejected CAS rolls back this finalize and uses the existing source compensation.
            if finalize_guard is not None:
                finalize_guard(finalize)
            else:
                finalize()
            finalized = True
            return db_docs.get_by_id(doc_id)
        except Exception as exc:
            if finalized:
                raise
            if mutated:
                _rollback(locked, db_attempts.by_id(attempt_id), checked, exc)
            else:
                code = exc.code if isinstance(exc, tr2.Tr2ValidationError) else "tr2_precheck_failed"
                db_attempts.finish(attempt_id, state="failed", result_code="failed",
                                   error_code=code, error_detail=str(exc))
            raise
