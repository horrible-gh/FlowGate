"""Run admission (`admission.py`).

One question: **may this AI run start, and with what?** Provider resolution and
capability/pin checks, the group worktree guard, the group AI lease (acquire at start,
orphan reclamation at boot, manual force-release), token issue, the run object's
initialization, and `start_run` itself -- plus the per-hop policy `start_run` needs to
answer that question for a continuation hop: which provider this hop gets, which
override/note applies to it, how long it may run, how many restarts it may spend.

`start_run` knew all of this before too; the review's point is that it knew it *mixed
into* the registry, the oracles and the worker. Those are now separate modules this one
calls, so the file reads as one policy instead of a service prologue.
"""

from __future__ import annotations

import json
import threading
from flowgate.ai.providers.lifecycle import guard as provider_lifecycle_guard
import time
from pathlib import Path
from datetime import datetime, timedelta
from typing import Callable, Optional

from fastapi import HTTPException
from flowgate.workspace.project.templates import provision as template_provision
from flowgate.ai.invoke.repository import ai_run_identity
# Initialize recovery DB dependencies before callers can temporarily override connection.get_store.
from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as db_loops
from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused
from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.infra.db import connection as db_connection
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.workspace.document.repository import document_reviews as db_document_reviews
from flowgate.delivery.gate.repository import git_integration as db_git
from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.ai.invoke.repository import chat_ai_leases as db_chat_ai_leases
from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.interaction.chat.repository import user_chat_source_access as db_source_access
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.infra.db.connection import now_iso
from flowgate.delivery.gate.merge import review as git_service
from flowgate.ai.prompt import invoke_mention as invoke_mention_service
from flowgate.account.identity.tokens import service as token_service
from flowgate.flow.workplan.plan import attachment as work_plan_attachment_service
from flowgate.ai.providers import execution_policy as ai_execution_policy_service
from flowgate.account.settings.ai import service as ai_settings_service
from flowgate.ai.invoke import chat_run_hooks
from flowgate.flow.graph.ports import graph_execution_hooks
from flowgate.infra.storage import paths as storage_paths

# Neither `chain` nor `worker` is imported as a sibling module here (both are also
# local variable names in this file): chain.py itself reaches admission, and finalize.py
# (which chain.py reaches) reaches worker, so an admission -> chain or admission ->
# worker import would close a cycle. The one function this module used to reach on each
# (`_provider_brief`, `_absolute_cap_sec`) now lives on their real owner -- `oracle`
# (a pure formatter, §16) and `runtime` (the parameter block, §13) -- neither of which
# admission's own callers create a path back through.
from flowgate.ai.invoke.engine import carryover
from flowgate.ai.invoke.engine import oracle
from flowgate.ai.invoke.engine.providers import terminal
from flowgate.ai.invoke.engine.providers import api as provider_api
from flowgate.ai.invoke.engine import review
from flowgate.ai.invoke.engine.runtime import (
    CHAIN_MEMBER_HOP_KINDS,
    HOP_TIMEOUT_SEC,
    PROVIDER_UNAVAILABLE_CODE,
    PROVIDER_UNAVAILABLE_MESSAGE,
    RESTART_MAX_ATTEMPTS_DEFAULT,
    REVIEW_HOP_KIND,
    REVIEW_LOOP_SWEEP_GRACE_SEC,
    REVIEW_LOOP_ORPHAN_TTL_SEC,
    REWORK_HOP_KIND,
    STEP_TIMEOUT_MAX_SEC,
    STEP_TIMEOUT_MIN_SEC,
    WORK_HOP_KIND,
    HandoffGate,
    _absolute_cap_sec,
    _http_error,
    _note_issued_prompt,
    _note_issued_raw_token,
    _runs_lock,
    _svc,
    admission_run_id,
    logger,
    prompt_digest,
)


# 2026-09-23 incident (merge_id=100): a resolve_conflict mention
# duplicated every conflicted file's full content (chunks + raw_content) with no size cap,
# reaching ~3.94M chars and getting fast_fail'd by every provider ("Prompt is too long" /
# Codex's own 1,048,576-char input ceiling) only AFTER a token was spent launching each one.
# `raw_content` is gone now (token_routes._build_conflict_mention), but a large enough
# conflict set can still exceed what any provider will accept, so this catches that BEFORE
# a provider is launched rather than after. Conservative relative to Codex's known hard
# limit, leaving headroom for the task/instruction sections built around the chunks.
CONFLICT_MENTION_MAX_CHARS = 500_000

# work item 6 / the review: the worktree_unavailable 409 always went out in
# Korean with no locale branch. It reuses the same locale-dictionary pattern as
# remote_tool_service._ERROR_MESSAGES / _CUSTOM_ERROR_MESSAGES.
_WORKTREE_UNAVAILABLE_COPY = {
    "ko": (
        "이 그룹의 작업 폴더(워크트리)를 확인할 수 없어 AI 실행을 시작하지 않습니다 "
        "(원인: {cause}). 워크트리 없이 실행하면 작업이 원본 체크아웃(main)에 "
        "남습니다. 그룹 Git 상태를 복구한 뒤 다시 실행하십시오."
    ),
    "en": (
        "AI execution was not started because this group's working folder (worktree) "
        "could not be confirmed (cause: {cause}). Running without a worktree would leave "
        "the work in the original checkout (main). Recover the group's Git state and "
        "retry."
    ),
    "ja": (
        "このグループの作業フォルダ(worktree)を確認できないため、AI実行を開始しません"
        "(原因: {cause})。worktreeなしで実行すると、作業が元のチェックアウト(main)に"
        "残ります。グループのGit状態を復旧してから再実行してください。"
    ),
}

# Found while reviewing the earlier implementation (flagged by the generalised static guard): the
# run_id_collision 409 using the same _http_error helper was un-branched Korean too.
# It reuses the continuation_locale already received in the same function (start_run).
_RUN_ID_COLLISION_COPY = {
    "ko": "실행 번호 발급이 충돌했습니다. 다시 시도해 주세요.",
    "en": "Run-id issuance collided. Please try again.",
    "ja": "実行番号の発行が競合しました。もう一度お試しください。",
}

# the invoke path unifies every handoff-gate loss (claim-less open
# failure, seal() failure, post-commit open() failure, and a commit that raises or comes
# back ALREADY_CLEARED) behind this one code -- unlike the copy path (§9), which has three
# distinct codes for its own three outcomes.
_GATE_LOST_MESSAGE = (
    "The AI run's handoff gate could not be opened before its worker started; "
    "the run was aborted and cleaned up."
)


def _abort_handoff(run: dict, reason: str) -> None:
    """cleanup: gate abort, ``_runs`` removal, lease release, CH token revoke.

    Called ONLY by whichever side's ``HandoffGate.abort()`` call actually won the CAS
    -- never speculatively by the loser of a race, so this does not need
    to defend against being invoked twice by the SAME lost handoff. It is still written
    defensively idempotent (§10.2 "must be idempotent because both watchdog
    and admission can call it"): every step here already tolerates being re-run (``dict.pop`` with
    a default, ``token_service.revoke`` is its own idempotent no-op on an already-revoked
    token, and ``HandoffGate.abort()`` itself is a harmless no-op once the state is
    already ABORT).
    """
    logger.error(
        "ai_invoke_worker_gate_lost run_id=%s group_id=%s reason=%s",
        run.get("run_id"), run.get("group_id"), reason,
    )
    gate = run.get("handoff_gate")
    if gate is not None:
        gate.abort()
    run_id = run.get("run_id")
    with _runs_lock:
        _svc()._runs.pop(run_id, None)
    group_id = run.get("group_id")
    if group_id and run_id:
        try:
            db_group_ai_leases.release(
                group_id, run_id, reason=f"ai_invoke_worker_gate_lost_{reason}"
            )
        except Exception:
            logger.warning(
                "lease release failed during gate-lost abort for run %s", run_id, exc_info=True
            )
    # "CH token revocation depends on issue.source_access is not None, including edit
    # tokens." -- re-read the token row rather than trust a stashed value, so
    # this stays correct even if the run dict never carried source_access explicitly.
    token_id = run.get("token_id")
    if token_id:
        try:
            token_rec = db_tokens.get_by_id(token_id)
        except Exception:
            token_rec = None
        if token_rec is not None and token_rec.get("source_access") is not None:
            try:
                token_service.revoke(token_id, reason="ai_invoke_worker_gate_lost")
            except Exception:
                logger.warning(
                    "chat_token_revoke_failed run_id=%s token_id=%s reason=worker_gate_lost",
                    run_id, token_id, exc_info=True,
                )


def _is_group_worktree(project_id: str, group_id: str, root: Optional[Path]) -> bool:
    """Is *root* the group's OWN worktree, as opposed to the base project tree?

    ``resolve_project_src_root`` is fallback-first by design: when the worktree is
    missing it silently hands back the ordinary project-branch folder (main). The
    return value alone therefore cannot answer "did we get the worktree?", so this
    compares it against the path the group's ledger branch would occupy.
    """
    if root is None:
        return False
    try:
        state = db_git.get_state(group_id) or {}
        branch = (state.get("branch") or "").strip()
        project_name = git_service._project_name(project_id)
        if not branch or not project_name:
            return False
        expected = git_service.src_root(project_name, branch)
        return root.resolve() == expected.resolve()
    except Exception:  # noqa: BLE001 — an unanswerable comparison is a "no"
        return False


# #1 — the ONE action_scope that has no group of its own.
# `resolve_base_dirty` works in the project's BASE checkout by design; `start_ai_invoke`
# synthesizes `<project>.none.0000` purely so the run and lease rows have a key. Running the
# two group-worktree gates below against that phantom group was never right: outside a merge
# the self-heal INVENTED the group (a real `<project>_none_0000` branch, worktree and
# group_git_state row), and during a merge — exactly when the base checkout is dirty and the
# panel offers the AI-delegation button — ensure_worktree refuses, so every press died with
# 409 `worktree_unavailable` and the operator only ever saw the generic "could not start"
# toast. The live database has never held a single resolve_base_dirty token.
PROJECT_SCOPED_ACTION_SCOPES = frozenset({"resolve_base_dirty"})


def _is_project_scoped_run(action_scope: Optional[str], merge_id: Optional[int] = None) -> bool:
    """besides resolve_base_dirty, a resolve_conflict run for
    an ordinary Branch Manager merge (owner branch_merge) has no group either. It takes no
    group lease, demands no group worktree, and its token is minted group-less and bound
    to project + merge_id; the run keeps the synthetic `<project>.none.0000` key only as
    the row key, exactly like resolve_base_dirty."""
    if action_scope in PROJECT_SCOPED_ACTION_SCOPES:
        return True
    if action_scope == "resolve_conflict" and merge_id is not None:
        _owner_group, owner_project = git_service.merge_session_owner_args(merge_id)
        return bool(owner_project)
    return False


def _require_group_worktree(
    project_id: str, module: str, group_id: str, branch: str, locale: Optional[str] = None,
    action_scope: Optional[str] = None, merge_id: Optional[int] = None,
    graph_exec_id: Optional[str] = None,
):
    """Refuse to launch a run that would execute in the base tree.

    This is the root cause the requirement describes: AI workers sometimes work on the main branch
    instead of the one assigned to them. The remote CRUD endpoints have been gated since
    (remote_tool_service._resolve_root_for_mutation), but the invoked worker's
    *cwd* was not — it came from the fallback-first resolver, so a group whose
    worktree was missing got a CLI agent pointed straight at the base checkout, free
    to edit files there with its own tools. The TR work-scope check catches
    afterwards, at report time; this closes it at the front, before any work happens.

    Same shape as the remote-write gate on purpose: one synchronous ensure_worktree
    self-heal, then a 409 carrying the blocking cause. Non-integrated projects and
    group-less runs are untouched — they have no worktree to demand.
    """
    if graph_exec_id:
        from flowgate.flow.graph.ports import graph_execution_hooks
        return graph_execution_hooks.call("prepare_workspace", graph_exec_id, project_id, group_id)
    if not group_id or not project_id:
        return
    # A project-scoped run works in the base checkout on purpose — there is no group
    # worktree to demand, and demanding one either invents a junk group or blocks the
    # press outright.
    if _is_project_scoped_run(action_scope, merge_id):
        return
    try:
        cfg = db_git.get_config(project_id)
    except Exception:  # noqa: BLE001 — a config lookup failure must not block a run
        return
    if cfg is None or not cfg.get("enabled"):
        return  # non-integrated project: the base tree IS the source of truth

    root = storage_paths.resolve_project_src_root(project_id, branch, group_id=group_id)
    if _svc()._is_group_worktree(project_id, group_id, root):
        return
    try:
        if git_service.ensure_worktree(
            project_id, module or "default", group_id, trigger="ai_invoke_retry"
        ) == "ok":
            root = storage_paths.resolve_project_src_root(project_id, branch, group_id=group_id)
            if _svc()._is_group_worktree(project_id, group_id, root):
                return
    except Exception:  # noqa: BLE001 — ensure_worktree never raises, but be certain
        logger.warning("ensure_worktree retry failed for group %s", group_id, exc_info=True)

    # Still not there. Report WHY — "worktree unavailable" with no cause is what makes
    # this class of incident unfixable after the fact.
    try:
        state = db_git.get_state(group_id) or {}
        provision_error = state.get("provision_error")
        session = git_service.open_merge_session_of_project(project_id)
    except Exception:  # noqa: BLE001
        provision_error, session = None, None
    if session is not None:
        cause = "merge_conflict_open"
    elif provision_error:
        cause = "provision_failed"
    else:
        cause = "worktree_missing"
    logger.warning(
        "ai_invoke blocked for group %s — no group worktree (cause=%s, resolved=%s)",
        group_id, cause, root,
    )
    normalized_locale = template_provision.normalize_locale(locale)
    raise _http_error(
        409, "worktree_unavailable",
        _WORKTREE_UNAVAILABLE_COPY[normalized_locale].format(cause=cause),
        group_id=group_id, cause=cause, provision_error=provision_error,
    )

# the group worktree is synced to the current base
# HEAD exactly once, right before the group's FIRST raw source-capable AI
# invocation ever uses it. "safe skip" reasons need no action from the caller;
# anything else means the sync could not be trusted and the run must not launch.
_INITIAL_SYNC_SAFE_SKIP_REASONS = frozenset({
    "git_disabled", "already_synced", "legacy_source_history",
    # A config lookup failure reads as "not integrated" -- same contract as
    # _require_group_worktree's own get_config try/except (never blocks a run).
    "config_lookup_failed",
})

_INITIAL_SOURCE_SYNC_FAILED_COPY = {
    "ko": (
        "그룹 소스를 현재 기준 브랜치로 최초 동기화하지 못해 AI 실행을 시작하지 않습니다 "
        "(원인: {reason}). 잠시 후 다시 시도하거나 그룹 Git 상태를 확인하십시오."
    ),
    "en": (
        "AI execution was not started because the group's source could not be "
        "synced to the current base branch for the first time (reason: {reason}). "
        "Retry shortly or check the group's Git state."
    ),
    "ja": (
        "グループのソースを現在の基準ブランチへ初回同期できなかったため、AI実行を開始しません"
        "(原因: {reason})。しばらくしてから再試行するか、グループのGit状態を確認してください。"
    ),
}


def _worker_source_kind(token_rec: dict) -> str:
    """The raw tool_registry kind a worker token of this shape would receive.

    this must be the RAW kind_for_token/kind_for_step result,
    never resolve_registry()'s source_mode-adjusted advertising value — source
    mode gates advertising only and never gates permission, so a project on
    source_mode=local can still hand a worker real read/read_write source
    access through its cwd. token_rec only needs action_scope and doc_ref;
    kind_for_token asks for nothing else.
    """
    from flowgate.ai.source.tools import registry as tool_registry

    kind, _reason = tool_registry.kind_for_token(token_rec)
    return kind


def _ensure_initial_source_sync(
    project_id: str, module: str, group_id: str,
    action_scope: str, doc_ref: Optional[str], locale: Optional[str] = None,
    merge_id: Optional[int] = None,
) -> None:
    """Force the group worktree to the current base HEAD exactly once, before
    the group's FIRST raw source-capable (read/read_write) AI invocation
. Same shape as _require_group_worktree above
    on purpose: judge, delegate the actual git work, and block the run on any
    outcome that could not be trusted — nothing has been created yet (token,
    lease, scratch) when this raises, so the rollback stays trivial.

    A "none"-kind invocation (review/workflow_decide/chat/resolve_conflict/any
    other non new/edit scope) never consumes the sync — this call becomes a
    cheap no-op for it.
    """
    kind = _worker_source_kind({"action_scope": action_scope, "doc_ref": doc_ref})
    if kind not in {"read", "read_write"}:
        return
    # Same reason as _require_group_worktree above: there is no group worktree to sync for a
    # project-scoped run, and `resolve_base_dirty` is read_write so it would otherwise fall
    # straight into this gate.
    if _is_project_scoped_run(action_scope, merge_id):
        return
    result = git_service.ensure_initial_group_source_sync(project_id, module, group_id)
    if result.get("performed") or result.get("reason") in _INITIAL_SYNC_SAFE_SKIP_REASONS:
        return
    reason = result.get("reason") or "error"
    logger.warning(
        "ai_invoke blocked for group %s — initial source sync failed (reason=%s)",
        group_id, reason,
    )
    normalized_locale = template_provision.normalize_locale(locale)
    raise _http_error(
        409, "initial_source_sync_failed",
        _INITIAL_SOURCE_SYNC_FAILED_COPY[normalized_locale].format(reason=reason),
        group_id=group_id, reason=reason,
    )


def _record_orphaned_lease_run(lease_row: dict, end_reason: str) -> None:
    """Give a dead lease's run a durable end record, if it doesn't already have one
    (items 1-2). A lease row alone (group/run/token/timestamps) has
    no doc_ref or mode — both live on the token it was issued with — so this looks
    the token up. Best-effort: a run this cannot explain still gets its lease
    cleared by the caller either way, it just won't carry the extra explanation.
    """
    from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs

    run_id = str(lease_row.get("run_id") or "")
    if not run_id:
        return
    from flowgate.ai.invoke.repository import ai_run_identity
    identity_owner = ai_run_identity.get_store()._fetch_one(
        "SELECT * FROM ai_run_owners WHERE run_id = ?", [run_id])
    if identity_owner and any(identity_owner.get(key) != lease_row.get(key)
                              for key in ("project_id", "group_id")):
        raise ai_run_identity.RunIdentityConflict()
    if end_reason == "orphaned_by_restart":
        from flowgate.ai.roles import invocations
        invocations.orphan(run_id)
    existing = db_runs.get(run_id)
    if existing is not None:
        # A replay may follow a partial recovery that persisted the orphan run before
        # its loop UPDATE. Retry only that same restart outcome; never reinterpret a
        # normally finished or manually released run as a restart-orphaned loop.
        if end_reason == "orphaned_by_restart" and existing.get("end_reason") == end_reason:
            try:
                db_loops.stop_for_restart_orphan(run_id)
            except Exception:
                logger.warning(
                    "orphaned-lease review-loop stop failed for run %s", run_id, exc_info=True
                )
        return
    doc_ref, mode, issued_to = "", "single", None
    token_id = lease_row.get("token_id")
    if token_id:
        token = db_tokens.get_by_id(token_id)
        if token:
            doc_ref = token.get("doc_ref") or ""
            mode = "continuous" if token.get("continuation_target_seq") is not None else "single"
            issued_to = token.get("issued_to")
    stamp = now_iso()
    started = identity_owner["started_at"] if identity_owner else lease_row.get("acquired_at") or stamp
    db_runs.upsert({
        "execution_nonce": identity_owner["execution_nonce"] if identity_owner else None,
        "run_id": run_id,
        "group_id": lease_row["group_id"],
        "project_id": lease_row["project_id"],
        "doc_ref": doc_ref,
        "mode": mode,
        "outcome": "none",
        "end_reason": end_reason,
        "resumable": False,
        "started_at": started,
        "finished_at": stamp,
        "token_id": token_id,
        "issued_to": issued_to,
        "created_at": started,
        "updated_at": stamp,
    })
    if end_reason == "orphaned_by_restart":
        try:
            db_loops.stop_for_restart_orphan(run_id, at=stamp)
        except Exception:
            logger.warning(
                "orphaned-lease review-loop stop failed for run %s", run_id, exc_info=True
            )


def _reclaim_orphan_lease_token(lease_row: dict, reason: str) -> None:
    """Best-effort revoke of a dead lease's still-active token.

    A lease alone only blocks re-entry into the group; the `token_id` it was issued
    with is a separate credential that otherwise survives a restart until its own
    TTL, letting a human replay it back into the same group. No-op when the lease
    carries no token_id, the token cannot be found, or the token is already
    consumed or revoked -- a consumed single-use token must never be flipped to
    revoked after the fact (that would rewrite a settled audit trail for a token
    nobody can replay anyway), and an already-revoked token must not draw a second
    `token_revoked` event. Whether an end record exists or was written for this
    victim's run plays no part in this decision; only the token's own
    consumed/revoked state does. Goes through token_service.revoke() (never
    db/tokens.py directly) so the existing workflow_events.token_revoked audit
    contract is preserved, and that call is itself idempotent under a race --
    including a race against a sibling process, decided by the atomic claim
    marker in db_tokens.revoke rather than any in-process lock (the earlier implementation
    review rev1).
    """
    token_id = lease_row.get("token_id")
    if not token_id:
        return
    token = db_tokens.get_by_id(token_id)
    if token is None:
        return
    if token.get("consumed_at") or token.get("revoked_at"):
        return
    token_service.revoke(token_id, reason=reason)


def _recover_graph_lease_row(store, row: dict) -> None:
    """One previous-process Graph execution: restart end record, then lease expiry."""
    from datetime import timezone
    from flowgate.workspace.project.repository import groups as db_groups

    group = db_groups.get_by_id(row["group_id"]) or {}
    # Include admitted requests: replay must not reuse their previous AI id.
    _svc()._record_orphaned_lease_run({
        "run_id": row["ai_run_id"], "group_id": row["group_id"],
        "project_id": group.get("project_id"), "acquired_at": row["created_at"],
    }, "orphaned_by_restart")
    if row["status"] == "running":
        stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        store._execute(
            "UPDATE graph_attempt_runs SET lease_expires_at = ? WHERE exec_id = ? "
            "AND status = 'running' AND ai_run_id = ? AND lease_token = ?",
            [stamp, row["exec_id"], row["ai_run_id"], row["lease_token"]])


def _startup_recover_graph_leases(held: frozenset = frozenset()) -> None:
    """Before traffic or handoff replay, retire the previous process's Graph owners.

    Graph workers have no group lease. Persist the same restart end record first,
    then expire their execution lease so the existing Graph recovery (including
    Stop) can fence/reset them without waiting for the heartbeat TTL. A run in
    this process's registry is never treated as a restart orphan.

    (step 2): a run whose remote Job is not settled
    (``held``) gets neither the end record nor the lease expiry; the remote supervisor
    resumes both once the Job is settled.
    """
    store = db_connection.get_store()
    if not store.table_exists("graph_attempt_runs"):
        return
    rows = store._fetch_all(
        "SELECT e.*, r.group_id FROM graph_attempt_runs e JOIN graph_runs r ON r.run_id = e.run_id "
        "WHERE e.status IN ('requested', 'running') AND e.ai_run_id IS NOT NULL", [])
    for row in rows:
        if ai_run_identity.foreign_run_id(row["ai_run_id"]):
            continue  # a v0.1 run on the shared DB is never this process's orphan
        if _svc().get_run_record(row["ai_run_id"]) is not None:
            continue
        if row["ai_run_id"] in held:
            continue
        try:
            _recover_graph_lease_row(store, row)
        except Exception:
            logger.warning("orphaned Graph execution recovery failed for %s", row["exec_id"], exc_info=True)


def _recover_orphan_group_lease_row(row: dict) -> None:
    """One reclaimed group lease: restart end record and orphan token revoke."""
    try:
        _svc()._record_orphaned_lease_run(row, "orphaned_by_restart")
    except Exception:
        logger.warning(
            "orphaned-lease end record failed for run %s", row.get("run_id"), exc_info=True
        )
    # Independent of the end-record write above: a victim
    # whose run already has a normal end record -- e.g. the process died after
    # persisting ai_invoke_runs but before releasing the lease -- still carries
    # an active orphan token that must be reclaimed here.
    try:
        _reclaim_orphan_lease_token(row, "orphaned_by_restart")
    except Exception:
        logger.warning(
            "orphaned-lease token revoke failed for run %s token %s",
            row.get("run_id"), row.get("token_id"), exc_info=True,
        )


def _restart_held_run_ids() -> Optional[frozenset]:
    """Runs whose restart recovery waits for their remote Job (None = unknown)."""
    from flowgate.ai.invoke.engine.providers import remote_supervisor
    try:
        return frozenset(remote_supervisor.held_run_ids())
    except Exception:
        logger.warning("[ai_invoke] remote restart holds unreadable", exc_info=True)
        return None


_startup_recovery_before: Optional[str] = None


def startup_recovery_started_at() -> Optional[str]:
    """The shared startup boundary; Graph only closes requests older than this instant."""
    return _startup_recovery_before


def _utc_instant(value):
    from datetime import timezone
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def review_loop_owner(loop_row: dict, *, now=None, include_recent: bool = True) -> Optional[str]:
    """Read-only sweeper ownership, optionally excluding the time-based grace."""
    from datetime import timezone

    held = _restart_held_run_ids()
    if held is None:
        return "remote_hold"
    instant = _utc_instant(now) if now is not None else datetime.now(timezone.utc)
    before = instant - timedelta(seconds=REVIEW_LOOP_SWEEP_GRACE_SEC) if include_recent else None
    return review_loop_owner_evidence(loop_row, held=held, before=before, now=instant)


def review_loop_owner_evidence(loop_row: dict, *, held, before, now=None,
                               remote_settled: bool = False) -> Optional[str]:
    """Read-only evidence: foreign, live_run, question_wait, handoff, remote_hold, group_lease,
    graph_lease, recent, or None. Never misidentify a normal execution as an orphan.

    before=None disables the startup-only recent check (also reusable by the TTL sweep).
    remote_settled is only for the supervisor's confirmed-settled hold release: its
    durable hold is marked resumed AFTER recovery, so that old hold must not protect itself.
    Unsettled remote work still protects the loop in that path.
    """
    from datetime import timezone
    from flowgate.ai.invoke.engine.providers import remote_supervisor
    run_id = loop_row["run_id"]
    if ai_run_identity.foreign_run_id(run_id):
        return "foreign"
    if _svc().is_run_live(run_id):
        return "live_run"
    try:
        # a loop parked at its hop boundary for its questions has no live run, lease or
        # hand-off by design; its open wait (attempt still active) owns it until the answers resume it.
        from flowgate.flow.card.settings.wait import question_loop as question_loop_wait
        if question_loop_wait.owns(run_id):
            return "question_wait"
    except Exception:
        logger.warning("review-loop question wait ownership unreadable for %s", run_id, exc_info=True)
        return "question_wait"
    try:
        from flowgate.flow.card.settings.review import stage as review_stage
        from flowgate.flow.graph.run.execution import store as ledger
        from flowgate.ai.invoke.engine import chain
        if review_stage.handoff_owned_by(run_id):
            return "handoff"
        store = db_connection.get_store()
        if store.table_exists("graph_attempt_runs") and any(
                ledger.handing_off(row["run_id"]) for row in store._fetch_all(
                    "SELECT DISTINCT run_id FROM graph_attempt_runs WHERE ai_run_id = ?", [run_id])):
            return "handoff"
        if store.table_exists("ai_invoke_paused_chains"):
            paused = db_paused.get_by_group(loop_row["group_id"])
            if paused and paused.get("stop_run_id") == run_id and chain._handoff_row_in_flight(paused):
                return "handoff"
    except Exception:
        logger.warning("review-loop hand-off ownership unreadable for %s", run_id, exc_info=True)
        return "handoff"
    try:
        remote = (remote_supervisor.run_has_unsettled_job(run_id) if remote_settled
                  else remote_supervisor.remote_alive(run_id))
        if run_id in held or remote:
            return "remote_hold"
    except Exception:
        logger.warning("review-loop remote ownership unreadable for %s", run_id, exc_info=True)
        return "remote_hold"
    instant = _utc_instant(now) if now is not None else datetime.now(timezone.utc)
    lease = db_group_ai_leases.get_by_run_id(run_id)
    # Same read-only expiry rule as run_reads._lease_held (expires_at > now).
    if lease and lease.get("expires_at"):
        try:
            if _utc_instant(lease["expires_at"]) > instant:
                return "group_lease"
        except ValueError:
            pass
    store = db_connection.get_store()
    if store.table_exists("graph_attempt_runs"):
        from flowgate.flow.graph.run.execution import store as ledger
        for row in store._fetch_all("SELECT status, lease_expires_at FROM graph_attempt_runs "
                                    "WHERE ai_run_id = ? AND status IN ('requested','running')", [run_id]):
            if row["status"] == "requested" or (row.get("lease_expires_at") and
                    _utc_instant(row["lease_expires_at"]) > _utc_instant(ledger.now())):
                return "graph_lease"
    if before is not None and loop_row.get("updated_at") and \
            _utc_instant(loop_row["updated_at"]) >= _utc_instant(before):
        return "recent"
    return None


# Only eligible rows from the immediately preceding sweep can be closed.
_review_loop_sweep_candidates: dict[tuple, str] = {}
_review_loop_sweep_lock = threading.Lock()


def sweep_unowned_review_loops(*, now=None) -> int:
    """Runtime-only, fail-closed recovery. Never write an AI end record or release leases."""
    global _review_loop_sweep_candidates
    from datetime import timezone
    count = 0
    with _review_loop_sweep_lock:
        previous, _review_loop_sweep_candidates = _review_loop_sweep_candidates, {}
        try:
            store = db_connection.get_store()
            if not store.table_exists("ai_invoke_document_review_loops"):
                return 0
            instant = _utc_instant(now) if now is not None else datetime.now(timezone.utc)
            held = _restart_held_run_ids()
            if held is None:
                logger.warning("[ai_invoke] review-loop sweep skipped: remote Job holds unknown")
                return 0
            for row in db_loops.list_active_unstopped():
                try:
                    if review_loop_owner_evidence(row, held=held,
                            before=instant - timedelta(seconds=REVIEW_LOOP_SWEEP_GRACE_SEC), now=instant):
                        continue
                    group = db_groups.get_by_id(row["group_id"]) or {}
                    owner = ai_run_identity.get_store()._fetch_one(
                        "SELECT * FROM ai_run_owners WHERE run_id = ?", [row["run_id"]])
                    if owner and (owner.get("group_id") != row["group_id"] or
                                  owner.get("project_id") != group.get("project_id")):
                        logger.warning("[ai_invoke] review-loop sweep identity conflict for %s", row["run_id"])
                        continue
                    if row.get("deadline_at") and _utc_instant(row["deadline_at"]) <= instant:
                        reason, detail = "total_timeout", review.UNOWNED_LOOP_DEADLINE_STOP_DETAIL
                    elif _utc_instant(row["updated_at"]) <= instant - timedelta(seconds=REVIEW_LOOP_ORPHAN_TTL_SEC):
                        reason, detail = "retry_exhausted", review.UNOWNED_LOOP_STOP_DETAIL
                    else:
                        continue
                    key = (row["run_id"], row["current_stage"], row["round_no"], row["updated_at"])
                    _review_loop_sweep_candidates[key] = reason
                    if previous.get(key) != reason:
                        continue
                    if db_runs.get(row["run_id"]) is None:
                        logger.warning("[ai_invoke] unowned review loop %s has no end record", row["run_id"])
                    count += bool(db_loops.stop_unowned(row["run_id"], stop_reason=reason,
                        detail=detail, expected_updated_at=row["updated_at"]))
                except Exception:
                    logger.warning("review-loop sweep failed for %s", row.get("run_id"), exc_info=True)
        except Exception:
            logger.warning("review-loop sweep scan failed", exc_info=True)
        if count:
            logger.warning("[ai_invoke] sweeper closed %d unowned review loop(s)", count)
    return count


def _close_orphan_review_loop(row: dict, *, held, before, remote_settled=False) -> bool:
    from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs
    from flowgate.workspace.project.repository import groups as db_groups
    from flowgate.ai.roles import invocations
    if row.get("stop_reason") is not None or row.get("current_stage") not in ("review", "rework"):
        return False
    if review_loop_owner_evidence(row, held=held, before=before, remote_settled=remote_settled):
        return False
    group = db_groups.get_by_id(row["group_id"]) or {}
    owner = ai_run_identity.get_store()._fetch_one(
        "SELECT * FROM ai_run_owners WHERE run_id = ?", [row["run_id"]])
    if owner and (owner.get("group_id") != row["group_id"] or
                  owner.get("project_id") != group.get("project_id")):
        raise ai_run_identity.RunIdentityConflict()
    # Identity validation and end persistence precede the terminal CAS. A failed write
    # leaves the loop available for retry; a normally completed hop's record is immutable.
    if db_runs.get(row["run_id"]) is None:
        stamp = now_iso()
        started = owner["started_at"] if owner else row["started_at"]
        invocations.orphan(row["run_id"])
        db_runs.upsert({
            "execution_nonce": owner["execution_nonce"] if owner else None,
            "run_id": row["run_id"], "group_id": row["group_id"],
            "project_id": group.get("project_id"), "doc_ref": row["doc_ref"],
            "mode": "single", "outcome": "none", "end_reason": "orphaned_by_restart",
            "resumable": False, "started_at": started, "finished_at": stamp,
            "created_at": started, "updated_at": stamp,
        })
    return db_loops.stop_for_restart_orphan(row["run_id"], detail=
        "review loop orphaned by server restart (no live run, hold or lease)")


def _startup_recover_orphan_review_loops(held, before, *, run_id=None,
                                        remote_settled=False) -> None:
    count = 0
    try:
        if not db_connection.get_store().table_exists("ai_invoke_document_review_loops"):
            return
        rows = [db_loops.get(run_id)] if run_id else db_loops.list_active_unstopped()
        for row in rows:
            if row is None:
                continue
            try:
                count += bool(_close_orphan_review_loop(row, held=held, before=before,
                                                       remote_settled=remote_settled))
            except Exception:
                logger.warning("orphaned review-loop recovery failed for %s", row["run_id"], exc_info=True)
    except Exception:
        logger.warning("orphaned review-loop startup scan failed", exc_info=True)
    if count:
        logger.warning("[ai_invoke] startup closed %d orphaned review loop(s)", count)


def resume_remote_held_recovery(run_id: str) -> list[dict]:
    """(step 4): the restart recovery that was held for
    ``run_id`` while its remote Job was alive, done now that the Job is settled.

    Group lease: released with the same restart end record and orphan token revoke the
    startup reclaim gives every other run. Graph: the same end record and execution lease
    expiry ``_startup_recover_graph_leases`` gives. Returns the Graph execution rows the
    caller hands to the Graph execution recovery.
    """
    lease = db_group_ai_leases.get_by_run_id(run_id)
    if lease:
        db_group_ai_leases.release(lease["group_id"], run_id, reason="orphaned_by_restart")
        _recover_orphan_group_lease_row(lease)
    store = db_connection.get_store()
    rows = []
    if store.table_exists("graph_attempt_runs"):
        rows = store._fetch_all(
            "SELECT e.*, r.group_id FROM graph_attempt_runs e JOIN graph_runs r ON r.run_id = e.run_id "
            "WHERE e.status IN ('requested', 'running') AND e.ai_run_id = ?", [run_id])
        for row in rows:
            _recover_graph_lease_row(store, row)
    held = _restart_held_run_ids()
    if held is not None:
        _startup_recover_orphan_review_loops(held - {run_id}, None, run_id=run_id,
                                            remote_settled=True)
    return rows


def startup_recover_leases() -> int:
    """Reclaim AI-run leases orphaned by a server restart.

    Called once from ``server/startup.py``, before the app accepts traffic. Every
    lease still on the table at that instant is dead: this process's own ``_runs``
    registry starts empty, so nothing it has admitted yet could hold one. Bound to
    the process's own start time so a multi-process deployment cannot reclaim a
    lease a sibling process is mid-admission on.
    """
    global _startup_recovery_before
    before = now_iso()
    _startup_recovery_before = before
    # (step 2): a run whose remote Job is not settled
    # keeps its leases (held); unknown holds keep every lease rather than free a live one.
    held = _restart_held_run_ids()
    if held is None:
        logger.warning("[ai_invoke] startup lease reclaim skipped: remote Job holds unknown")
        victims = []
    else:
        # v0.1 (aiv_) leases on the shared table are live v0.1 runs, not our orphans.
        victims = db_group_ai_leases.reclaim_orphaned(
            before, keep_run_ids=held,
            owns_run_id=lambda run_id: not ai_run_identity.foreign_run_id(run_id))
        victims += db_chat_ai_leases.reclaim_orphaned(
            before, keep_run_ids=held,
            owns_run_id=lambda run_id: not ai_run_identity.foreign_run_id(run_id))
    for row in victims:
        _recover_orphan_group_lease_row(row)
    if victims:
        logger.warning("[ai_invoke] startup reclaimed %d orphaned group lease(s)", len(victims))
    # work item 4: the same startup also recovers hop handoffs that were cut
    # off. It pairs with lease reclaim: one recovers the lock, the other the intent.
    if held is not None:
        _startup_recover_graph_leases(held)
        _startup_recover_orphan_review_loops(held, before)
    _svc().startup_recover_handoffs()
    # question items whose AI responder died with the previous process
    # become a visible 'failed / interrupted' the Q&A panel can re-dispatch, instead of a
    # 'dispatched' claim that would refuse the next dispatch forever.
    try:
        from flowgate.workspace.question import q as _q_service

        _q_service.startup_recover_question_responders()
    except Exception:
        logger.warning("question responder startup recovery failed", exc_info=True)
    return len(victims)


def force_release_group_lease(group_id: str) -> dict:
    """Manually release a group's lease from the blocked screen.

    Refuses (and leaves the lease untouched) when the lease's run is still live —
    the same :func:`is_run_live` gate everything else uses, so this can never cut
    off a run that is actually working. Only a lease whose run this process cannot
    find, or has already finished, is orphaned and eligible.
    """
    lease = db_group_ai_leases.get(group_id)
    if lease is None:
        raise _http_error(404, "lease_not_found", "No AI run lease is held for this group.",
                          group_id=group_id)
    run_id = str(lease.get("run_id") or "")
    if _svc().is_run_live(run_id):
        raise _http_error(409, "run_still_live",
                          "This group's AI run is still active; it cannot be force-released.",
                          group_id=group_id, run_id=run_id)
    released = db_group_ai_leases.release(group_id, run_id, reason="manual_force_release")
    if released:
        try:
            _svc()._record_orphaned_lease_run(lease, "orphaned_by_manual_release")
        except Exception:
            logger.warning("orphaned-lease end record failed for run %s", run_id, exc_info=True)
    return {"ok": True, "group_id": group_id, "run_id": run_id, "released": bool(released)}


def _continuation_docs_target(
    doc_ref: str,
    target_item_seq: Optional[int],
    *,
    pending_only: bool = True,
    continuation_instruction_mode: Optional[str] = None,
    # only the N/T item_seqs the ai_direct chain selected for server
    # auto-handling are excluded from the worker's document count — an unselected ai_direct
    # N/T is still a real worker document and must stay counted.
    continuation_auto_approve_item_seqs: Optional[list] = None,
    _sequence: Optional[dict] = None,
    _items: Optional[list[dict]] = None,
) -> Optional[int]:
    """docs_target in the workflow item_seq coordinate system.

    ``continuation_target_seq`` lives in the workflow-sequence item_seq space, which is
    unrelated to the group document seq space (item_seq turns sparse after
    edit_workflow_pending renumbers the pending tail past max_item_seq). The former
    ``target - get_group_max_seq()`` subtraction mixed the two spaces, yielding
    arbitrary targets (the reported 0/9 and 4/3). Count instead the sequence items up
    to the target that will land as worker-visible documents. In ``auto_approved``, N/T
    instruction heads are server-created drafts and remain excluded; in ``ai_direct``
    they are independent worker documents and are counted UNLESS the chain selected that
    exact item_seq for server auto-handling.

    ``pending_only=True`` counts only unrealized slots (start-of-run admission).
    The to-end resolution paths pass False: the whole freshly-decided sequence is the
    run's scope regardless of what has been realized by the time of the query.
    ``target_item_seq=None`` means "no upper bound" (to-end).
    Returns None when the doc has no decided workflow sequence.
    """
    from flowgate.flow.workflow.decision.service import (
        has_work_plan_instruction_document,
        is_auto_handled_step,
    )

    # Internal request-scope callers may pass the sequence snapshot they already
    # read. None remains the default sentinel, so ordinary calls always read
    # current DB truth and no state crosses a request boundary.
    seq = _sequence if _sequence is not None else db_wfseq.get_sequence_for_member_doc(doc_ref)
    if seq is None:
        return None
    items = _items if _items is not None else db_wfseq.get_sequence_items(seq["id"]) or []
    count = 0
    for item in items:
        item_seq = item.get("item_seq")
        if (
            target_item_seq is not None
            and item_seq is not None
            and int(item_seq) > int(target_item_seq)
        ):
            continue
        if pending_only and item.get("result_doc_id") is not None:
            continue
        if is_auto_handled_step(
            head_type=item.get("type"),
            item_seq=item_seq,
            instruction_mode=continuation_instruction_mode,
            auto_approve_item_seqs=continuation_auto_approve_item_seqs,
            source_doc_id=item.get("source_doc_id"),
            has_instruction_document=has_work_plan_instruction_document(item),
        ):
            continue
        count += 1
    return count


# ── Start ───────────────────────────────────────────────────────

def list_runtime_providers(project_id: str, user_id: Optional[str] = None) -> dict:
    """Safe effective-provider view for ordinary document readers. The default is the
    caller's own default AI when this project can run it (the earlier change the discussion )."""
    effective = (ai_settings_service.resolve_effective(project_id, user_id) if user_id
                 else ai_settings_service.resolve_effective(project_id))
    # the caller's own runnable (remote CLI, Agent-assigned) AI are
    # offered after the system AI -- the chat composer, card settings and start dialogs all
    # read this list. The caller's default may be one of them.
    personal = ai_settings_service.personal_selectable(user_id)
    # flowgate.v02test.0025: in the caller's display order (AI 관리 list) when they saved one. Only
    # the order of this list changes -- the default and every fallback chain stay as they were.
    providers = ai_settings_service.apply_user_order(user_id, (effective.get("providers") or []) + personal)
    # flowgate.v02test.0096: each brief says whose AI it is ("user" = the caller's own, "system" = a system AI), so
    # the composer's AI picker can group 내 AI / 시스템 AI. Display only; nothing secret rides on it.
    personal_ids = {p.get("id") for p in personal}
    return {
        "ok": True,
        "project": project_id,
        "providers": [{**oracle._provider_brief(provider),
                       "owner": "user" if provider.get("id") in personal_ids else "system"}
                      for provider in providers],
        "default_provider_id": (ai_settings_service.personal_default_id(user_id, personal)
                                or effective.get("default_provider_id")),
        # the only metadata endpoint every execution
        # dialog already calls, so this is the SSOT for the client-side max/min instead of
        # a screen fetching /system/settings (system.settings.manage-gated, out of reach
        # for an ordinary document reader).
        "execution_policy": ai_execution_policy_service.execution_policy_payload(user_id),
    }


def resolve_pinned_provider_name(project_id: str, provider_id: Optional[str]) -> Optional[str]:
    """The provider name a mention may claim, or None when it must not claim one.

    the worker mention is built BEFORE the run picks a provider, and
    `_worker` may fall through the whole chain. Naming chain[0] in the mention would
    therefore be a guess that reads like a server-confirmed fact. A name is only
    returned when the effective chain collapses to exactly ONE provider — an explicit
    UI pin (start_run's `chain = [selected]`), or a project with a single enabled
    provider — because only then is fallback structurally impossible.

    Finding 4: the value is the provider's display NAME, not a model id. `api_model` exists
    for exec_type='api' only; a CLI provider's model is buried in cli_command flags that
    differ per kind, so there is no model string the server reliably knows. The name is
    user-authored, unique per scope, and present for both exec types.

    Never raises: an unusable answer here must not fail the run (start_run validates the
    pin for real, and a missing name only costs a badge)."""
    try:
        chain = ai_settings_service.resolve_effective(project_id).get("providers") or []
    except Exception:  # noqa: BLE001
        return None
    if provider_id:
        selected = next((p for p in chain if p.get("id") == provider_id), None)
        return (selected or {}).get("name") or None
    if len(chain) == 1:
        return chain[0].get("name") or None
    return None


def _record_lease_admission_rejected(
    *, group_id: str, project_id: str, doc_ref: str, action_scope: str,
    chain_id: Optional[str], issued_to: str, provider_id: Optional[str],
    active: dict, handoff_allowed: bool, admission_stage: str,
    requested_run_id: Optional[str] = None,
) -> None:
    """Durable snapshot of a 409 `run_in_progress` rejection (the earlier change
    ) -- the requested/blocking identity a future forensic reconstruction
    needs, taken from data `start_run` already holds so this adds no new lookups.
    Best-effort: a write failure here must never turn this 409 into
    anything else, so this only logs a warning and lets the caller's raise proceed.

    ``requested_run_id`` (the earlier implementation-): the acquire_race stage already minted a
    run_id (db_group_ai_leases.acquire()'s losing candidate) before this rejection fires,
    so it is known and must be reconstructible from the durable event. pre_acquire fires
    before any run_id is minted, so it always passes None here -- that stays NULL by design,
    not by omission.

    ``requested_token_id`` is always NULL: `start_run` mints its token AFTER a lease is
    successfully acquired (never before), so no requesting token exists yet at either
    rejection stage. The key is still present (lists it as a minimum field) so a
    reader never has to guess whether it was omitted or genuinely absent.

    Provider identity ("if available", allows provider_id/provider_name): the
    requesting side already has its resolved provider_id in the ``provider_id`` argument,
    so its name is resolved the same way `resolve_pinned_provider_name` names a mention
    (chain lookup by id). The blocking side has no provider_id on the lease row itself --
    only `token_id` -- so it is looked up one hop further via the blocking token's stored
    provider_id (0164 DB0005 `tokens.provider_id`). Either lookup failing (deleted token,
    provider no longer in the effective chain) leaves the *_provider_name NULL rather than
    guessing -- the earlier implementation forbids inventing values that no longer exist.

    Both call sites fire outside any DB transaction (`acquire()`'s transaction has
    already closed by then), but the append is still routed through
    `db_connection.after_commit` for the same reason `group_ai_leases._append_event`
    is: inside a PostgreSQL transaction a failed forensic INSERT aborts the whole
    transaction, so catching its exception would not be enough to keep the caller's
    own outcome intact.
    """
    def _write() -> None:
        _write_lease_admission_rejected(
            group_id=group_id, project_id=project_id, doc_ref=doc_ref,
            action_scope=action_scope, chain_id=chain_id, issued_to=issued_to,
            provider_id=provider_id, active=active, handoff_allowed=handoff_allowed,
            admission_stage=admission_stage, requested_run_id=requested_run_id,
        )

    if not db_connection.after_commit(_write):
        _write()


def _write_lease_admission_rejected(
    *, group_id: str, project_id: str, doc_ref: str, action_scope: str,
    chain_id: Optional[str], issued_to: str, provider_id: Optional[str],
    active: dict, handoff_allowed: bool, admission_stage: str,
    requested_run_id: Optional[str],
) -> None:
    """Build and append the rejection event. Never raises -- see the caller."""
    try:
        from flowgate.ai.invoke.repository import group_ai_lease_events as db_lease_events

        requested_provider_name = (
            resolve_pinned_provider_name(project_id, provider_id) if provider_id else None
        )
        blocking_token_id = active.get("token_id")
        blocking_provider_id = None
        if blocking_token_id:
            # Best-effort, like resolve_pinned_provider_name above: this is enrichment on
            # top of the required event, so a token-store lookup failure must not cost the
            # durable rejection event itself.
            try:
                blocking_token_row = db_tokens.get_by_id(blocking_token_id)
            except Exception:  # noqa: BLE001
                blocking_token_row = None
            blocking_provider_id = (blocking_token_row or {}).get("provider_id")
        blocking_provider_name = (
            resolve_pinned_provider_name(project_id, blocking_provider_id)
            if blocking_provider_id else None
        )

        db_lease_events.append(
            event_type="lease_admission_rejected",
            group_id=group_id,
            project_id=project_id,
            run_id=requested_run_id,
            chain_id=chain_id,
            action_scope=action_scope,
            lease_generation=active.get("generation"),
            reason="group_lease_active",
            requested={
                "group_id": group_id, "project_id": project_id, "doc_ref": doc_ref,
                "action_scope": action_scope, "requested_run_id": requested_run_id,
                "requested_chain_id": chain_id, "requested_token_id": None,
                "requested_worker_id": issued_to, "requested_provider_id": provider_id,
                "requested_provider_name": requested_provider_name,
                "requested_at": now_iso(),
            },
            blocking={
                "blocking_run_id": active.get("run_id"), "blocking_token_id": blocking_token_id,
                "blocking_chain_id": active.get("chain_id"),
                "blocking_action_scope": active.get("action_scope"),
                "blocking_worker_id": active.get("worker_identity"),
                "blocking_provider_id": blocking_provider_id,
                "blocking_provider_name": blocking_provider_name,
                "lease_state": active.get("state"),
                "lease_generation": active.get("generation"), "lease_acquired_at": active.get("acquired_at"),
                "lease_heartbeat_at": active.get("heartbeat_at"), "lease_expires_at": active.get("expires_at"),
                "lease_owner_identity": active.get("worker_identity"),
            },
            detail={"handoff_allowed": handoff_allowed, "admission_stage": admission_stage},
        )
    except Exception:  # noqa: BLE001
        logger.warning(
            "lease_admission_rejected forensic append failed for group %s", group_id, exc_info=True,
        )


def _refuse_frozen_group(group_id: str) -> None:
    """unit 6b (D 3.7, L 2.10 ai_run_start): a Group frozen for a final
    approval (freeze claim from F1 until the approval commits or is released) starts
    no AI run. Judged on the durable claim; a claim that cannot be read refuses too."""
    from flowgate.infra.db import operation_job as db_jobs
    from flowgate.infra.db import request_cache as _request_cache
    try:
        _request_cache.invalidate()
        claim = db_jobs.get_group_freeze_claim(group_id)
    except Exception:
        raise _http_error(503, "store_error", "The group's approval state could not be read.",
                          reason_code="freeze_claim_unreadable", retryable=True)
    if claim is not None:
        raise _http_error(409, "group_frozen_for_approval",
                          "This group is frozen for a final approval in progress.",
                          job_id=claim.get("job_id"), state=claim.get("state"),
                          retryable=False)


def _card_register_refusal(run: dict, provider_id) -> Optional[str]:
    """F138: why the final fence refused a card run's personal AI (its owner's cause), else None (a system row,
    a non-card run). Never raises: an unreadable owner check is told as ``owner_check_unreadable``."""
    if not ai_settings_service.run_is_card(run):
        return None
    try:
        reason = ai_settings_service.card_personal_refusal(run.get("project_id"), provider_id)
    except Exception:  # noqa: BLE001 -- the refusal stands; only its reason is unknown
        logger.warning("ai-invoke: card AI owner lookup failed at the final fence", exc_info=True)
        reason = "owner_check_unreadable"
    return None if reason in (None, "not_a_personal_ai") else reason


def _register_run(run: dict, chain: list[dict]) -> None:
    """Final admission fence, before loop INSERT and worker registration (0116 C-2)."""
    group_id, run_id = run["group_id"], run["run_id"]
    with provider_lifecycle_guard, _runs_lock:
        from flowgate.ai.providers.repository import ai_providers
        from flowgate.infra.db import request_cache

        request_cache.invalidate()
        required = {p["id"] for p in chain}
        loop = run.get("document_review_loop") or {}
        required.update(pid for pid in (loop.get("reviewer_provider_id"),
                                       loop.get("rework_provider_id")) if pid)
        for pid in sorted(required):
            # a system row, or the requester's own row -- never another user's AI (approved (B):
            # refused, not replaced). F138: a card run also takes its card's personal AI when
            # that AI's owner may work in the project (ai_settings_service.run_runnable_row).
            row = ai_providers.get_runnable_row(pid, run.get("issued_to"))
            if row is None and ai_settings_service.run_is_card(run):
                row = ai_settings_service.card_personal_row(run.get("project_id"), pid)
            if row is None or not row.get("enabled"):
                card_reason = _card_register_refusal(run, pid)
                run["handoff_gate"].abort()
                try:
                    db_group_ai_leases.release(
                        group_id, run_id, reason="admission_provider_unavailable")
                finally:
                    token_service.revoke(run["token_id"], reason="admission_provider_unavailable")
                raise _http_error(422, PROVIDER_UNAVAILABLE_CODE, PROVIDER_UNAVAILABLE_MESSAGE,
                                  **_card_refusal_detail({pid: card_reason} if card_reason else {}, pid))
        run["chain_provider_ids"] = [p["id"] for p in chain]
        # The durable loop row is created before the worker can finish; a successful start never
        # exposes memory-only loop state. Roll admission back if persistence fails.
        if run.get("document_review_loop") is not None:
            try:
                _svc()._insert_document_review_loop(run)
            except Exception:
                db_group_ai_leases.release(
                    group_id, run_id, reason="admission_rollback_review_loop_persist_failed"
                )
                try:
                    token_service.revoke(run["token_id"], reason="document_review_loop_persist_failed")
                except Exception:
                    logger.warning("review-loop token rollback failed for %s", run_id, exc_info=True)
                raise _http_error(500, "document_review_loop_persist_failed", "Could not persist document review loop state.")
        if run.get("action_scope") == "resolve_conflict":
            from flowgate.flow.card.merge import auto_resolve
            auto_resolve.bind_run(run)
        _svc()._runs[run_id] = run


def _bind_review_loop_first_hop(run: dict, *, holds_group_lease: bool) -> None:
    """Bind a document review loop's FIRST token to the run's register context.

    A review loop keeps
    run["action_scope"] at the loop's start scope ("review") -- the scope oracle, the
    completion oracle and the retry gates read it -- while its first token is whatever the
    stage-aware issue_builder minted for the starting stage: review, or edit when the loop
    starts with rework. Left alone, worker._run_register_context seeds the register context
    lazily from run["action_scope"] at the first /inbox call, so the CLI edit boundary
    (agent_adapter.check_boundary -> worker._bind_register_context) refused a correct edit
    token with 403 axis=action. The first hop never passes the stage-transition block or the
    reissue branch of worker._prepare_retry_token (which binds every later token), so this is
    its only initialization point: register_context and current_token_id move to the first
    token here, run["action_scope"] stays untouched.

    The loop's target document is pinned: a first token naming another document
    of the same project/group is refused like one outside the group, never adopted.

    The group lease moves with the token (rejection rej_01M6Q2T0KPHYGK8M finding 1). start_run
    activated it with the RUN's scope ("review"), which is right for a review-first loop but
    not for one that starts with rework: its first token is edit, and
    mutation_policy.assert_group_mutation_allowed's owner match (token scope == lease scope)
    refused that token's very first write with 403 GROUP_AI_RUN_OWNER_MISMATCH. The lease
    therefore takes the verified token's own scope here -- the same re-pointing
    worker._prepare_retry_token does for every later hop (update_token). Only a run that
    actually holds a group lease does this (``holds_group_lease``: not project-scoped, no
    Graph execution); a Graph execution has an execution lease and gets no group-lease write.

    Fail closed: a token that cannot be verified, that would leave the run's project/group/
    document, or whose lease cannot be re-pointed refuses the start -- the handoff gate is
    aborted, the lease released and the unused token revoked, as the loop-persist rollback in
    _register_run does -- before the run is registered or a worker thread exists.
    """
    group_id, run_id = run.get("group_id"), run.get("run_id")
    bound = False
    try:
        bound = bool(_svc()._adopt_continuation_token(
            run, run.get("raw_token"), pinned_doc=str(run.get("doc_ref") or ""),
        ))
        if bound and holds_group_lease:
            db_group_ai_leases.update_token(
                group_id, run_id, run.get("token_id"),
                action_scope=(run.get("register_context") or {}).get("action"),
            )
    except Exception:
        logger.warning("ai-invoke %s: review-loop first-hop binding raised", run_id, exc_info=True)
        bound = False
    if bound:
        return
    logger.error("ai-invoke %s: review-loop first token could not be bound to the run", run_id)
    gate = run.get("handoff_gate")
    if gate is not None:
        gate.abort()
    if holds_group_lease:
        try:
            db_group_ai_leases.release(
                group_id, run_id, reason="admission_rollback_review_loop_context_init_failed"
            )
        except Exception:
            logger.warning("review-loop lease rollback failed for %s", run_id, exc_info=True)
    try:
        token_service.revoke(run["token_id"], reason="document_review_loop_context_init_failed")
    except Exception:
        logger.warning("review-loop token rollback failed for %s", run_id, exc_info=True)
    raise _http_error(500, "document_review_loop_context_init_failed",
                      "Could not bind the document review loop's first token to its run.")


from flowgate.ai.roles import invocations as role_invocations


def _card_refusal_detail(card_refusals: dict, provider_id) -> dict:
    """F138: why a card's personal AI was refused (ai_disabled / personal_not_runnable / owner_inactive /
    owner_no_project_access ...), for the failure detail. Empty for every other refusal."""
    reason = card_refusals.get(provider_id)
    return {"requested_provider_id": provider_id, "reason": reason} if reason else {}


def _refuse_unavailable_stored_provider(provider_id, doc_ref, item_seq, origin, graph_exec_id, card_reason=None):
    # F138: a card run's refused personal AI names its owner's cause (owner_no_project_access, ...) instead of
    # the generic stored_provider_not_selectable, so the card [상세] tells the real reason.
    detail = {
        "requested_provider_id": provider_id,
        "stored_provider_id": provider_id,
        "selected_provider_source": "stored_sequence",
        "doc_ref": doc_ref,
        "stored_provider_item_seq": item_seq,
        "reason": card_reason or "stored_provider_not_selectable",
    }
    exc = _http_error(422, PROVIDER_UNAVAILABLE_CODE, PROVIDER_UNAVAILABLE_MESSAGE, **detail)
    logger.warning("stored provider admission refused: %s", detail, extra=detail)
    refusal_origin = dict(origin or {})
    refusal_origin["requested_ai_id"] = provider_id
    # The journal stores the refusal message, so include its structured context there.
    # Keep the public unavailable message unchanged and use the existing dedup marker.
    role_invocations.refused(
        refusal_origin,
        _http_error(422, PROVIDER_UNAVAILABLE_CODE, json.dumps(exc.detail, ensure_ascii=False)),
        graph_exec_id,
    )
    exc._role_refusal_recorded = True
    raise exc


@role_invocations.admission
@graph_execution_hooks.admission
def start_run(
    *,
    project_id: str,
    module: Optional[str],
    group_id: str,
    doc_ref: str,
    action_scope: str,
    mode: str,
    continuation_target_seq: Optional[int],
    continuation_review_mode: bool,
    continuation_instruction_mode: Optional[str],
    continuation_locale: Optional[str],
    issued_to: str,
    api_base_url: str,
    mention_builder: Callable[[str, str], Optional[str]],
    continuation_to_end: bool = False,
    provider_id: Optional[str] = None,
    requested_ai_group_id: Optional[str] = None,
    continuation_reworker_provider_id: Optional[str] = None,
    provider_pinned: Optional[bool] = None,
    issue_builder: Optional[Callable[[], dict]] = None,
    merge_id: Optional[int] = None,
    completion_oracle: Optional[Callable[[], bool]] = None,
    # Internal Q-answer policy only: bounded independent startup candidates and an
    # item-owner CAS probe. Ordinary explicit provider choices stay single-provider.
    responder_startup_policy: Optional[dict] = None,
    # item_seq (as str, JSON-body keys) -> provider_id, chosen in
    # ContinuousWorkDialog's per-step override table. Session-scoped — this run's start
    # request is the only place it lives; never persisted (Q&A: session-scoped o1).
    continuation_provider_overrides: Optional[dict] = None,
    # handoff-note tab values — a common note for every hop and/or item_seq -> note
    # overrides for individual hops. Never persisted (the design: session-scoped, like the
    # provider overrides above).
    continuation_default_note: Optional[str] = None,
    continuation_note_overrides: Optional[dict] = None,
    # an unmanned continuous chain is made of a fresh run per hop.
    # These internal handoff values keep display progress at chain lifetime while
    # docs_target/docs_reached retain their existing per-run judging semantics.
    chain_id: Optional[str] = None,
    chain_docs_target: Optional[int] = None,
    chain_docs_reached: Optional[int] = None,
    # the ai_direct chain's per-item_seq N/T auto-approve selection. Rides
    # the run (session-scoped, like the provider/note overrides above) so every hop's
    # provider resolution / docs_target counting / worker item_seq folding agrees with the
    # SAME selection the user made once at the start of the chain.
    continuation_auto_approve_item_seqs: Optional[list] = None,
    # + the earlier implementation: THIS RUN's wall-clock budget in seconds,
    # picked either in ContinuousWorkDialog's duration section (a continuous hop) or in
    # AiInvokeDialog's time section (a single rejection rework). The `continuation_` prefix is
    # a misnomer kept on purpose — renaming it would move a route field, this argument, an
    # ai_invoke_paused_chains column and a client prop at once, which the earlier implementation rules out of
    # scope. Read it as "the run's budget pick", not as "continuous only".
    # Session-scoped like the provider/note overrides above — never persisted outside the
    # paused-chain row a continuous pause snapshots it into. None (or a value outside
    # STEP_TIMEOUT_MIN_SEC..STEP_TIMEOUT_MAX_SEC) falls back to the mode's own default:
    # HOP_TIMEOUT_SEC for continuous, the per-document formula for single.
    continuation_step_timeout_sec: Optional[int] = None,
    # flowgate.default.0443 T0002 (R0001): the dialog's "재시작 횟수" pick — how many times
    # a no-output hop retries on the SAME step-assigned provider (never a different one).
    # Session-scoped like the fields above; None or an unrecognized value falls back to
    # RESTART_MAX_ATTEMPTS_DEFAULT.
    continuation_restart_max_attempts: Optional[int] = None,
    # a Graph node's card setting (restarts) for its single 'new' run --
    # the no-output restarts on the SAME provider, resolved exactly like the continuous pick
    # above. None (every other caller) keeps a single run one-shot, as before.
    node_restart_max_attempts: Optional[int] = None,
    graph_exec_id: Optional[str] = None,
    graph_attempt_id: Optional[str] = None,
    # (P-1): a card call's origin (purpose, role, assignment target) kept on the run memory
    # for the role invocation record. Internal only; no route passes it.
    invocation_origin: Optional[dict] = None,
    # 0414 P0007: the [검수] tab's two session-scoped maps — mode-aware worker item_seq ->
    # review count, and -> reviewer provider_id. They ride the RUN (never a token), exactly
    # like the provider/note maps, and are snapshotted into the paused row so a resume or a
    # hop handoff keeps reviewing with the same selection (DB0009).
    continuation_review_count_overrides: Optional[dict] = None,
    continuation_reviewer_overrides: Optional[dict] = None,
    document_review_loop: Optional[dict] = None,
    # Present only for a fresh top-level review route request. Internal review-loop hops
    # omit it, which keeps their REVIEW<->REWORK handoff semantics outside this gate.
    review_intent: Optional[str] = None,
    # A single-request acknowledgement. It is intentionally never persisted or forwarded.
    capability_warning_ack: Optional[bool] = None,
    # a chat call's own account of how the browser picked provider_id
    # (user_pick / stored / last_answered / default_fallback; validated by the route). Recorded
    # on the run only -- provider selection never reads it.
    client_provider_origin: Optional[str] = None,
    # a chat call's screen (mobile / desktop; validated by the route). Fixed on the chat token and kept on
    # the run record; flowgate.account.identity.tokens.client_device reads it.
    client_device: Optional[str] = None,
    # only meaningful for
    # action_scope="resolve_conflict" — whether THIS hop is the merge review's
    # explicit [수정 적용] conversation turn (vs. the ordinary resolve/[반려] retry/
    # propose-only question runs that share the same action_scope), and whether
    # the human additionally chose [테스트 편집 포함 재지시]. Both ride the run the
    # same way merge_id already does (never persisted outside this row), and are
    # the run-start half of the bound write-plan contract (Q&A on the earlier implementation) — the
    # other half, `write_plan` itself, arrives later via `record_run_write_plan`
    # once the worker's write-plan submission endpoint is called.
    write_requested_by_human: bool = False,
    allow_test_edits: bool = False,
    # work / review / rework. A review or rework hop makes no document, so
    # the chain counters do not move for it — this is what lets a card say WHAT is running
    # instead of reporting a frozen progress number.
    hop_kind: str = WORK_HOP_KIND,
) -> dict:
    """Admit and launch a run. mention_builder(raw_token, scratch_dir) builds the
    worker mention through the exact token_routes path so the prompt the AI reads
    is byte-identical to the copy-mention flow (the raw token never leaves the
    server — it is consumed only as the run's FLOWGATE_TOKEN env).

    completion_oracle (0248 B0001): a caller-supplied "did the work land?" predicate for
    runs whose result is NOT a new document, so the document-reach oracle cannot see it.
    The Q&A [Request AI answer] run writes an answer row onto an existing document — under
    the document oracle it would settle as outcome='none' (docs_reached 0 < docs_target 1)
    no matter how well the worker did. Supplying an oracle switches the run to that scoped
    judge and pins docs_target to 0, mirroring the resolve_conflict branch below.

    0259 B0001: that opt-in is now only an OVERRIDE. A scope that produces no document gets
    its default judge from `_SCOPE_PROBES` here in the engine, so forgetting to pass one no
    longer silently falls back to the unreachable document oracle."""
    from flowgate.flow.workflow.decision.service import (
        normalize_continuation_auto_approve_item_seqs,
        normalize_continuation_instruction_mode,
    )

    project_scoped = _is_project_scoped_run(action_scope, merge_id)
    if not project_scoped and group_id:
        try:
            claim = git_service.get_branch_merge_group_claim(group_id)
        except Exception as exc:
            raise _http_error(
                500,
                "branch_merge_claim_query_failed",
                f"failed to query branch merge claim for group '{group_id}': {exc}",
                group_id=group_id,
            ) from exc
        if claim is not None:
            raise _http_error(
                409,
                "branch_merge_claim_active",
                f"group '{group_id}' has an active branch merge claim",
                group_id=group_id,
                claim=claim,
            )
    requested_continuation_instruction_mode = continuation_instruction_mode
    # stage selection precedes provider-chain selection. In particular,
    # an unaddressed rejection starts with the fixed rework provider, never the reviewer.
    graph_loop_state = None
    author_revision = False
    if document_review_loop is not None:
        graph_loop_state = graph_execution_hooks.call("loop_state", graph_exec_id) if graph_exec_id else None
        if graph_loop_state:
            document_review_loop = dict(graph_loop_state["loop"])
            initial_stage = document_review_loop["current_stage"]
        else:
            document_review_loop = dict(document_review_loop)
            document_review_loop.update(_svc().compute_review_baseline(doc_ref))
            if document_review_loop.get("answer_rework") and document_review_loop.get("rework_provider_id"):
                # F57 ⓪ rule 1: the writer reworks with its questions' answers first (``execution._loop_baseline``)
                document_review_loop["starts_with_rework"] = True
            initial_stage = (
                REWORK_HOP_KIND if document_review_loop["starts_with_rework"] else REVIEW_HOP_KIND
            )
        # WP-4: a loop with no rework AI (its author revises) is refused in rework and stores its
        # reviewer in the row's rework column; the run carries the fact for its checkpoints (``review_loop_author_revision``).
        author_revision = review.admit_author_revision_loop(document_review_loop, initial_stage)
        provider_id = review.resolve_loop_provider(document_review_loop, initial_stage)
        provider_pinned = True
    continuation_instruction_mode = normalize_continuation_instruction_mode(
        requested_continuation_instruction_mode
    )
    continuation_auto_approve_item_seqs = normalize_continuation_auto_approve_item_seqs(
        continuation_auto_approve_item_seqs
    )
    effective = ai_settings_service.resolve_effective(project_id)
    # explicit choices may name the requester's own runnable AI;
    # the unpinned fallback chain below is narrowed back to system AI.
    try:
        personal = ai_settings_service.personal_selectable(issued_to)
    except Exception:  # noqa: BLE001 -- fail closed: an unreadable own-AI list selects none of them
        logger.warning("ai-invoke: own AI lookup failed for the requester", exc_info=True)
        personal = []
    chain = (effective.get("providers") or []) + personal
    # F138: a card run names its card's AI, and several people place cards in one Flow run. A personal
    # AI the card names is admitted by ITS OWNER's project access (not by who started the run); it is
    # appended only when named, so nobody else's AI is ever offered and the fallback chain is untouched.
    card_run = ai_settings_service.is_card_run(graph_exec_id, invocation_origin)
    card_refusals: dict = {}

    def _admit_card_ai(pid) -> None:
        if (not card_run or not isinstance(pid, str) or not pid
                or any(p.get("id") == pid for p in chain)):
            return
        try:
            reason = ai_settings_service.card_personal_refusal(project_id, pid)
            entry = ai_settings_service.card_personal_provider(project_id, pid) if reason is None else None
        except Exception:  # noqa: BLE001 -- fail closed
            logger.warning("ai-invoke: card AI owner lookup failed", exc_info=True)
            reason, entry = "owner_check_unreadable", None
        if entry is not None:
            chain.append(entry)
        elif reason != "not_a_personal_ai":
            card_refusals[pid] = reason

    if card_run:
        named = [provider_id, continuation_reworker_provider_id,
                 (document_review_loop or {}).get("reviewer_provider_id"),
                 (document_review_loop or {}).get("rework_provider_id")]
        named += list((responder_startup_policy or {}).get("provider_ids") or [])
        for overrides in (continuation_provider_overrides, continuation_reviewer_overrides):
            if isinstance(overrides, dict):
                named += list(overrides.values())
        for pid in named:
            _admit_card_ai(pid)
    selectable_chain = chain
    chain_source = effective.get("source")
    selected_provider_source = (
        "review_loop" if document_review_loop is not None else "project_default"
    )
    # A per-step override names this exact hop and remains the highest tier. the earlier implementation
    # deliberately removes every startup fallback tail from an explicit choice: a provider
    # that cannot start fails visibly instead of silently switching to a more expensive one.
    step_override_provider = None
    if mode == "continuous" and continuation_provider_overrides:
        step_override_provider = _svc()._resolve_continuation_hop_override(
            doc_ref,
            continuation_provider_overrides,
            chain,
            continuation_instruction_mode=continuation_instruction_mode,
            continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        )

    stored_provider_id = None
    stored_provider_name = None
    stored_provider_item_seq = None
    if (
        mode == "continuous"
        and not step_override_provider
        and not (provider_pinned and provider_id)
    ):
        stored_provider_id, stored_provider_name, stored_provider_item_seq = _svc().stored_hop_provider(
            doc_ref,
            continuation_instruction_mode=continuation_instruction_mode,
            continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        )
    _admit_card_ai(stored_provider_id)
    stored_provider_active = bool(
        stored_provider_id
        and any(provider.get("id") == stored_provider_id for provider in chain)
    )

    if responder_startup_policy is not None:
        if mode != "single" or action_scope != "edit" or completion_oracle is None or issue_builder is None:
            raise _http_error(422, "invalid_responder_startup_policy", "Q-answer startup policy required.")
        enabled = {provider.get("id"): provider for provider in chain}
        provider_ids = responder_startup_policy["provider_ids"]
        if not responder_startup_policy.get("retry_without_answer"):
            provider_ids = list(dict.fromkeys(provider_ids))
        chain = [enabled[pid] for pid in provider_ids if pid in enabled]
        selected_provider_source = "question_responder"
    elif step_override_provider:
        selected = next(
            (provider for provider in chain if provider.get("id") == step_override_provider),
            None,
        )
        chain = [selected] if selected else []
        selected_provider_source = "step_override"
    elif mode == "continuous" and provider_pinned and provider_id:
        selected = next((provider for provider in chain if provider.get("id") == provider_id), None)
        if selected is None:
            raise _http_error(
                422, PROVIDER_UNAVAILABLE_CODE,
                PROVIDER_UNAVAILABLE_MESSAGE,
                **_card_refusal_detail(card_refusals, provider_id),
            )
        chain = [selected]
        selected_provider_source = "force_all"
    elif stored_provider_id:
        if not stored_provider_active:
            _refuse_unavailable_stored_provider(
                stored_provider_id, doc_ref, stored_provider_item_seq,
                invocation_origin, graph_exec_id,
                card_reason=card_refusals.get(stored_provider_id),
            )
        # An unpinned run still follows the persisted sequence assignment.
        selected = next(
            (provider for provider in chain if provider.get("id") == stored_provider_id),
            None,
        )
        chain = [selected] if selected else []
        selected_provider_source = "stored_sequence"
    elif provider_id:
        selected = next((provider for provider in chain if provider.get("id") == provider_id), None)
        if selected is None:
            raise _http_error(
                422, PROVIDER_UNAVAILABLE_CODE,
                PROVIDER_UNAVAILABLE_MESSAGE,
                **_card_refusal_detail(card_refusals, provider_id),
            )
        chain = [selected]
        selected_provider_source = (
            "review_loop" if document_review_loop is not None else "request"
        )
    elif mode == "continuous":
        hop_provider = _svc()._resolve_continuation_hop_provider(
            project_id,
            doc_ref,
            continuation_instruction_mode=continuation_instruction_mode,
            continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        )
        if hop_provider:
            selected = next(
                (provider for provider in chain if provider.get("id") == hop_provider),
                None,
            )
            if selected is not None:
                chain = [selected]
                selected_provider_source = "document_type"

    if chain is selectable_chain:
        # No tier named a provider: this is the fallback chain, which stays system AI only.
        chain = [p for p in chain if p.get("owner_scope") != "user"]
    if not chain:
        # "no provider was ever registered" used to be indistinguishable
        # from "the registered ones are all switched off" — both read as
        # no_enabled_provider, and the operator of a fresh install was sent to a
        # settings screen to toggle rows that do not exist. An install that skipped
        # the provider seed is a normal path now, so it gets its own code and the
        # command that fixes it.
        # source == "disabled" is excluded: that project turned AI off on purpose, so
        # "nothing is registered" would be a misleading thing to tell its operator.
        if chain_source != "disabled" and not effective.get("registered_count"):
            raise _http_error(
                409, "no_provider_registered",
                "No AI provider is registered. Register one in AI settings, "
                "or run the installer's provider step: ./setup-ai.sh "
                "(Windows: .\\setup-ai.ps1)",
            )
        raise _http_error(
            409, "no_enabled_provider",
            "No enabled AI provider for this project. Configure providers in AI settings.",
        )

    # Capability is checked only after the final provider resolution tier is known and before
    # any lease, token, run record, or worker side effect. This is the server authority: UI
    # badges are advisory and a caller cannot supply its own capability map.
    from flowgate.ai.providers.provider_capability import capability_finding
    doc_type = (db_docs.get_by_id(doc_ref) or {}).get("type")
    capability_warning = capability_finding(doc_ref, doc_type, chain[0])
    if capability_warning is not None:
        detail = {
            "code": (
                "provider_capability_restricted"
                if mode == "continuous" else "provider_capability_confirmation_required"
            ),
            "message": "The selected provider cannot modify source or run tests.",
            **capability_warning,
            "provider_resolution": (
                "override" if step_override_provider else
                "stored_step" if stored_provider_active else
                "pinned" if provider_pinned and provider_id else
                "selected" if provider_id else "effective_default"
            ),
        }
        # Continuous execution is never forceable. A single run accepts only literal True
        # on this request; no acknowledgement survives to a later run or hop.
        if mode == "continuous" or capability_warning_ack is not True:
            raise HTTPException(status_code=422, detail=detail)

    # (rejection 1-2) - a PROJECT-scoped run has no group of its own, so it
    # must not take a GROUP lease. `group_ai_leases.group_id` is a foreign key into `groups`
    # and the synthetic `<project>.none.0000` key has no row there, so the INSERT below died
    # with `FOREIGN KEY constraint failed` on every live press. `start_ai_invoke` does not
    # roll back on a raw IntegrityError, so the press answered 500 (the generic "could not
    # start" toast) AND left behind the project lease it had already taken, which turned
    # every retry for the next two minutes into "this project's AI cleanup is running".
    # The unit suites never saw it: their in-memory lease store has no foreign keys.
    # Admission for these runs is the PROJECT lease (`project_ai_leases`, taken by the route
    # before it calls in here); every other group-lease call in the run's life (heartbeat,
    # release, handoff, update_token) already no-ops on a missing row.
    # (Deliberately ASCII: the 0430 census caps this file's Korean lines and it is full.)
    project_scoped = _is_project_scoped_run(action_scope, merge_id)
    read_chat = False
    if action_scope == "chat" and not graph_exec_id:
        source_access, deferred = token_service._resolve_chat_source_access(issued_to, project_id, group_id)
        read_chat = source_access == "read" and not deferred
        if not read_chat:
            graph_execution_hooks.call("chat_source_refusal", group_id, continuation_locale)
    if not project_scoped:
        _refuse_frozen_group(group_id)
    # Durable lease admission is authoritative. Memory remains only a UI/live-process signal.
    active = (db_chat_ai_leases.get_active(doc_ref) if read_chat else
              None if project_scoped else db_group_ai_leases.get_active(group_id))
    handoff_allowed = bool(
        active
        and not graph_exec_id
        and active.get("state") == "releasing"
        and chain_id
        and active.get("chain_id") == chain_id
    )
    if active is not None and not handoff_allowed:
        if read_chat:
            raise _http_error(409, "run_in_progress", "A read chat is already running for this conversation.",
                              run_id=active["run_id"], doc_ref=doc_ref, lease_scope="conversation")
        _record_lease_admission_rejected(
            group_id=group_id, project_id=project_id, doc_ref=doc_ref, action_scope=action_scope,
            chain_id=chain_id, issued_to=issued_to,
            provider_id=(chain[0].get("id") if chain else provider_id),
            active=active, handoff_allowed=handoff_allowed, admission_stage="pre_acquire",
        )
        raise _http_error(409, "run_in_progress", "An AI run is already in progress for this group.",
                          run_id=active["run_id"])
    # Claim the Graph launcher before preparing its worktree. A duplicate must
    # lose admission before it can touch or fail the winner's workspace.
    from uuid import uuid4
    from flowgate.ai.invoke.repository import ai_run_identity
    from flowgate.ai.invoke.engine.runtime import admission_identity
    execution_nonce = str(uuid4())
    started_at = now_iso()

    def claim_identity():
        ai_run_identity.claim({"run_id": run_id, "execution_nonce": execution_nonce,
                               "project_id": project_id, "group_id": group_id,
                               "started_at": started_at})
        admission_identity.set({"run_id": run_id, "execution_nonce": execution_nonce,
                                "project_id": project_id, "group_id": group_id,
                                "started_at": started_at, "action_scope": action_scope,
                                "graph_exec_id": graph_exec_id, "graph_attempt_id": graph_attempt_id})

    if graph_exec_id:
        run_id = _svc()._next_run_id()
        claim_identity()
        graph_attempt_id = graph_execution_hooks.call("admit", graph_exec_id, run_id, group_id, graph_attempt_id)
    # refuse before minting a token / creating scratch — a run that would
    # execute in the base tree must not start at all, and failing here keeps the
    # rollback trivial (nothing has been created yet). The doc's branch is only the
    # fallback-branch hint; the guard itself is about the group worktree.
    graph_source_root = None
    if not read_chat:
        graph_source_root = _svc()._require_group_worktree(
            project_id, module, group_id,
            (db_docs.get_by_id(doc_ref) or {}).get("branch") or "main",
            locale=template_provision.normalize_locale(continuation_locale),
            action_scope=action_scope,
            **({"graph_exec_id": graph_exec_id} if graph_exec_id else {}),
            **({"merge_id": merge_id} if project_scoped and merge_id is not None else {}),
        )
    # force the group worktree to the current
    # configured base HEAD exactly once, before the group's FIRST raw
    # source-capable (read/read_write) AI invocation ever uses it. Placed here
    # — after the worktree is confirmed to exist, before any token/lease is
    # minted — so a sync failure blocks the run with nothing yet to unwind.
    if not graph_exec_id and not read_chat:
        _svc()._ensure_initial_source_sync(
            project_id, module, group_id, action_scope, doc_ref,
            locale=continuation_locale,
            **({"merge_id": merge_id} if project_scoped and merge_id is not None else {}),
        )

    baseline_seq = db_docs.get_group_max_seq(group_id)
    # The -1 sentinel is accepted only at the original pre-decision admission. Once
    # kickoff resolves it, this internal flag preserves the run-to-end intent.
    target_to_end = mode == "continuous" and (
        continuation_target_seq == -1 or continuation_to_end is True
    )
    scope_oracle_run = oracle._uses_scope_oracle(action_scope, mode, completion_oracle)
    if completion_oracle is not None:
        # Scoped-oracle run: success is judged by the caller's predicate, not by documents.
        docs_target = 0
    elif action_scope in ("workflow_decide", "resolve_conflict"):
        docs_target = 0
    elif mode == "continuous" and continuation_review_mode:
        # follow-up proposal 2: review mode is the pre-flight Q-registration phase —
        # mention_service._CONTINUOUS_REVIEW_TEXT tells the worker NOT to create the next
        # document, so a review-mode hop that only registers a Q (or the "no blockers" ack
        # Q) always reaches this doc_ref with docs_reached=0. Targeting >=1 document made
        # that hop indistinguishable from "the hop ran and left nothing" (0359's no-output
        # retry), which reopened wasted attempts and a false "continuous work failed" alert for
        # every review-mode hop. Forcing the target to 0, like the other non-document
        # scopes above, judges it "complete" on 0 reached and never opens a retry.
        docs_target = 0
    elif scope_oracle_run:
        # this scope's token cannot register a document, so targeting one made
        # success unreachable. Its default scope oracle is built below (it needs the token).
        docs_target = 0
    elif mode == "single":
        docs_target = 1
    else:
        # the target is a workflow item_seq, never a group
        # document seq — derive docs_target from the sequence's pending worker items.
        target = int(continuation_target_seq or 0)
        resolved_target = _continuation_docs_target(
            doc_ref,
            target,
            continuation_instruction_mode=continuation_instruction_mode,
            continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        )
        if resolved_target is None:
            message = f"continuous run requires a decided workflow sequence on {doc_ref}"
            raise HTTPException(status_code=422, detail={
                "code": "validation_failed",
                "message": message,
                "errors": [{"loc": "continuation_target_seq", "msg": message}],
            })
        docs_target = resolved_target
        if docs_target <= 0:
            message = f"no pending worker step at or below workflow item_seq {target}"
            raise HTTPException(status_code=422, detail={
                "code": "validation_failed",
                "message": message,
                "errors": [{"loc": "continuation_target_seq", "msg": message}],
            })

    # Allocate and lease before token issuance/worker spawn. The DB primary key makes two
    # concurrent starts atomic across processes; an acquiring lease self-reclaims on expiry.
    if not graph_exec_id:
        run_id = _svc()._next_run_id()
        claim_identity()
    lease_chain_id = chain_id or run_id
    lease = None
    def acquire_lease(**kwargs):
        if read_chat:
            return db_chat_ai_leases.acquire(doc_id=doc_ref, **kwargs)
        return graph_execution_hooks.call("legacy_acquire", db_group_ai_leases.acquire, **kwargs)

    if not project_scoped and not graph_exec_id:
        try:
            lease = acquire_lease(
                group_id=group_id,
                project_id=project_id,
                run_id=run_id,
                chain_id=lease_chain_id,
                action_scope=action_scope,
                worker_identity=issued_to,
            )
        except db_group_ai_leases.RunIdCollision:
            # work item 7: two runs minted the same today-serial in the
            # instant -- genuinely rare even without the floor in _next_run_id, and that floor
            # makes it rarer still. One retry with a freshly minted id is enough for something
            # this rare; a second hit is a real systemic problem, so it surfaces as a clean
            # 409 instead of retrying forever or falling through as a raw DB error.
            run_id = _svc()._next_run_id()
            execution_nonce = str(uuid4())
            claim_identity()
            lease_chain_id = chain_id or run_id
            try:
                lease = acquire_lease(
                    group_id=group_id,
                    project_id=project_id,
                    run_id=run_id,
                    chain_id=lease_chain_id,
                    action_scope=action_scope,
                    worker_identity=issued_to,
                )
            except db_group_ai_leases.RunIdCollision:
                raise _http_error(
                    409, "run_id_collision",
                    _RUN_ID_COLLISION_COPY[template_provision.normalize_locale(continuation_locale)],
                )
        if lease is None or lease.get("run_id") != run_id:
            # acquire itself already captured the blocking row at the exact
            # instant it decided to conflict -- reuse THAT snapshot instead of calling
            # get_active() here, which runs its own recover_expired() sweep and can reclaim
            # (and null out) the very blocker lease in the window between acquire()'s
            # failure and this line. Only fall back to a fresh lookup for the pathological
            # case where acquire() had no row to snapshot at all.
            active = lease if lease is not None else (
                (db_chat_ai_leases.get_active(doc_ref) if read_chat else db_group_ai_leases.get_active(group_id)) or {})
            if read_chat:
                raise _http_error(409, "run_in_progress", "A read chat is already running for this conversation.",
                                  run_id=active.get("run_id"), doc_ref=doc_ref, lease_scope="conversation")
            _record_lease_admission_rejected(
                group_id=group_id, project_id=project_id, doc_ref=doc_ref, action_scope=action_scope,
                chain_id=lease_chain_id, issued_to=issued_to,
                provider_id=(chain[0].get("id") if chain else provider_id),
                active=active, handoff_allowed=False, admission_stage="acquire_race",
                requested_run_id=run_id,
            )
            raise _http_error(409, "run_in_progress", "An AI run is already in progress for this group.",
                              run_id=active.get("run_id"))

    if not project_scoped and not graph_exec_id:
        admission_run_id.set(run_id)

    # The group lease is the serialization point: this check runs only after this request
    # owns it and before token issuance. Thus two concurrent normal starts cannot both
    # observe NONE, while reruns remain possible without a UNIQUE(doc_id, revision_no).
    issue = None
    try:
        review_admission_superseded_review_id: Optional[int] = None
        if action_scope == "review" and review_intent is not None:
            doc = db_docs.get_by_id(doc_ref) or {}
            revision_no = int(doc.get("revision_no") or 0)
            completed = db_document_reviews.get_latest_for_revision(doc_ref, revision_no)
            if completed is not None and review_intent == "normal":
                if not project_scoped and not graph_exec_id:
                    db_group_ai_leases.release(
                        group_id, run_id, reason="review_admission_completed"
                    )
                raise _http_error(
                    409, "review_already_completed",
                    "This document revision has already been reviewed; use rerun to review it again.",
                    review_id=completed.get("id"), revision_no=revision_no,
                )
            if completed is not None and review_intent == "rerun":
                # Reuse the row observed while holding the admission lease. Re-querying at
                # registration time would let a concurrent append change what this rerun means.
                review_admission_superseded_review_id = int(completed["id"])
            if completed is None and review_intent == "rerun":
                if not project_scoped and not graph_exec_id:
                    db_group_ai_leases.release(
                        group_id, run_id, reason="review_admission_no_completed_review"
                    )
                raise _http_error(
                    409, "review_rerun_not_available",
                    "This document revision has no completed review to rerun.",
                    revision_no=revision_no,
                )

        if document_review_loop is not None and issue_builder is not None:
            # tell the (possibly stage-aware) issue_builder which stage this hop is —
            # a loop that starts_with_rework must mint an edit-scoped token on its very first hop,
            # not a review-scoped one. See the matching comment on ai_invoke_routes._issue_review.
            issue_builder.loop_stage = initial_stage
        if issue_builder is not None:
            # hand the run identity to the builder so the token it mints carries
            # ai_run_id. the review measured 1,346 continuous tokens with an EMPTY ai_run_id — every
            # one of them was issued through this branch, which never passed it, so there was no
            # bridge from a dead hop's token back to the run that died. Builders that do not accept
            # the keyword (review / sequence_edit / test_run) keep being called with no arguments.
            try:
                issue = _call_issue_builder(issue_builder, run_id)
            except work_plan_attachment_service.PreInstructionAttachmentError as exc:
                # a rework issue_builder (issue_rework_request) already revoked
                # the token it minted before re-raising — this only has the group lease left to
                # give back, mirroring the mention_unavailable/run_lease_lost cleanups below.
                if not project_scoped and not graph_exec_id:
                    db_group_ai_leases.release(
                        group_id, run_id, reason="admission_rollback_pre_instruction_attachment_invalid"
                    )
                raise _http_error(
                    409, exc.code,
                    "WorkPlan pre-instruction attachment is not valid for this step.",
                    source_doc_id=exc.source_doc_id,
                )
            except HTTPException:
                # (review rej_01M4HRWSVP3M0BSH finding 3): a builder may refuse the
                # run before minting anything — the Q responder builder does when its durable
                # item claim fails (a person answered first). Nothing was issued, so only the
                # group lease acquired above has to be given back before the refusal surfaces.
                if not project_scoped and not graph_exec_id:
                    db_group_ai_leases.release(
                        group_id, run_id, reason="admission_rollback_issue_builder_refused"
                    )
                raise
            mention = issue.get("mention")
        else:
            issue = token_service.issue(
                project=project_id,
                # A project-scoped run has no group, and `tokens.group_id` is a foreign key
                # into `groups`: minting this token against the synthetic `<project>.none.0000`
                # key violated it the same way the group lease above did. The remote source
                # tools already document and take the group-less path for these tokens
                # (remote_tool_service._resolve_root / _resolve_root_for_mutation).
                group_id=None if project_scoped else group_id,
                action_scope=action_scope,
                doc_ref=doc_ref,
                issued_to=issued_to,
                continuation_target_seq=continuation_target_seq if mode == "continuous" else None,
                continuation_review_mode=bool(mode == "continuous" and continuation_review_mode),
                continuation_instruction_mode=continuation_instruction_mode if mode == "continuous" else None,
                # work item 3-4: a merge-review conversation run is `single`, so this
                # dropped the language the reviewer started the turn in and the worker's help /
                # tool prose came back in the server default. Only the LOCALE widens -- the other
                # continuation_* fields stay continuous-only, because they describe a chain hop
                # and a resolve_conflict run is not one.
                continuation_locale=(
                    continuation_locale
                    if (mode == "continuous" or action_scope == "resolve_conflict")
                    else None
                ),
                merge_id=merge_id if action_scope == "resolve_conflict" else None,
                provider_id=provider_id,
                ai_run_id=run_id,
                continuation_auto_approve_item_seqs=(
                    continuation_auto_approve_item_seqs if mode == "continuous" else None
                ),
                client_device=client_device if action_scope == "chat" else None,
            )
            mention = mention_builder(issue["raw_token"], issue["scratch_dir"])
        if not mention:
            # No prompt ⇒ nothing to launch. Discard the token and its acquiring lease.
            try:
                token_service.revoke(issue["token_id"], reason="ai_invoke_mention_unavailable")
            except Exception:
                logger.warning("token revoke failed after mention_unavailable", exc_info=True)
            if not project_scoped and not graph_exec_id:
                db_group_ai_leases.release(group_id, run_id, reason="admission_rollback_mention_unavailable")
            raise _http_error(409, "mention_unavailable",
                              "Could not build a worker mention for this document.")

        if action_scope == "resolve_conflict":
            _mention_chars = len(mention)
            if _mention_chars > CONFLICT_MENTION_MAX_CHARS:
                # Refuse before the token is spent on a provider that will only reject it
                # after launch. No tail truncation here — a silently dropped conflict chunk
                # would let a resolution look complete while missing part of the merge.
                try:
                    token_service.revoke(issue["token_id"], reason="ai_invoke_conflict_prompt_too_large")
                except Exception:
                    logger.warning("token revoke failed after conflict_prompt_too_large", exc_info=True)
                if not project_scoped and not graph_exec_id:
                    db_group_ai_leases.release(
                        group_id, run_id, reason="admission_rollback_conflict_prompt_too_large"
                    )
                raise _http_error(
                    409, "conflict_prompt_too_large",
                    "This merge conflict's resolve prompt is too large for any provider to accept. "
                    "Split the merge into smaller commits or resolve part of it manually, then retry.",
                    prompt_chars=_mention_chars, limit_chars=CONFLICT_MENTION_MAX_CHARS,
                )

        if isinstance(issue, dict) and issue.get("token_id"):
            admission_identity.get()["token_id"] = issue["token_id"]
        if read_chat:
            # Settings may change while admission is in progress. Never let that
            # widen the authority of a run admitted without the group mutation lease.
            if issue.get("source_access") != "read" or issue.get("command_access") or issue.get("one_shot_claimed"):
                token_service.revoke(issue["token_id"], reason="chat_mode_changed_during_admission")
                raise _http_error(409, "chat_mode_changed", "Chat mode changed; retry admission.")
            card_running = bool(graph_execution_hooks.call("chat_read_observation", group_id))
            card_running = card_running or bool(db_group_ai_leases.get_active(group_id))
            db_chat_ai_leases.observe(run_id, doc_ref, group_id, card_running)

        lease = (
            db_group_ai_leases.activate(
                group_id, run_id, issue.get("token_id"), action_scope, issued_to,
                _svc().RUN_TIMEOUT_CAP_SEC,
            )
            if not project_scoped and not graph_exec_id else None
        )
        if not project_scoped and not graph_exec_id and lease is None:
            try:
                token_service.revoke(issue["token_id"], reason="ai_invoke_lease_lost")
            except Exception:
                logger.warning("token revoke failed after lease loss", exc_info=True)
            raise _http_error(409, "run_lease_lost", "The AI run lease could not be activated.")
    except Exception:
        # Only this request's still-acquiring lease may be released. Named failure paths
        # can have already revoked/released it; repeating those operations is harmless.
        current = None
        if not project_scoped and not graph_exec_id:
            try:
                current = (db_chat_ai_leases.get_by_run_id(run_id) if read_chat
                           else db_group_ai_leases.get_active(group_id))
            except Exception:
                logger.warning("admission rollback lease lookup failed run_id=%s group_id=%s",
                               run_id, group_id, exc_info=True)
        owns_acquiring = bool(current and current.get("run_id") == run_id
                              and current.get("state") == "acquiring")
        if project_scoped or graph_exec_id or owns_acquiring:
            if isinstance(issue, dict) and issue.get("token_id"):
                try:
                    token_service.revoke(issue["token_id"], reason="ai_invoke_admission_rollback")
                except Exception:
                    logger.warning("admission token rollback failed run_id=%s", run_id, exc_info=True)
            if owns_acquiring:
                try:
                    db_group_ai_leases.release(
                        group_id, run_id, reason="admission_rollback_pre_activation_failure"
                    )
                except Exception:
                    logger.warning("admission lease rollback failed run_id=%s group_id=%s",
                                   run_id, group_id, exc_info=True)
        raise
    # the handoff-note tab's common note and/or this hop's
    # individual note are prepended here, at the single point every hop's prompt (built by
    # whichever of the three builders ran above) has already converged into one string — see
    # for why the builders themselves are never touched. Unlike the provider
    # override, an individual note does NOT replace the common one: the design treats them as
    # stackable ("what this is for" + "what you take on"), so both are adopted when present.
    # A resolution failure must not stall the hop (same contract as the provider override).
    # work item 5: where this hop's user message came from, and what the final
    # prompt became, ride on the run. The text is not kept — only kind, length and hash.
    message_image_context = getattr(mention, "image_context", None)
    prompt_audit: dict = {
        "prompt_message_source": "none",
        "prompt_common_default_applied": False,
        "prompt_user_message_length": 0,
        "prompt_user_message_sha256": None,
    }
    if mode == "continuous" or (mode == "single" and action_scope == "new"):
        try:
            mention = _inject_hop_notes(
                mention,
                doc_ref,
                default_note=(continuation_default_note if mode == "continuous" else None),
                note_overrides=(continuation_note_overrides if mode == "continuous" else None),
                instruction_mode=continuation_instruction_mode,
                auto_approve_item_seqs=continuation_auto_approve_item_seqs,
                fold_worker_item_seq=(mode == "continuous"),
                locale=continuation_locale,
                audit=prompt_audit,
            )
        except work_plan_attachment_service.PreInstructionAttachmentError as exc:
            # a stored pre-instruction attachment that no longer validates
            # must stop the hop before the AI is invoked — same fail-closed shape as
            # mention_unavailable above, reusing its exact token+lease cleanup.
            try:
                token_service.revoke(
                    issue["token_id"], reason="ai_invoke_pre_instruction_attachment_invalid"
                )
            except Exception:
                logger.warning(
                    "token revoke failed after pre_instruction_attachment_invalid", exc_info=True
                )
            if not project_scoped and not graph_exec_id:
                db_group_ai_leases.release(
                    group_id, run_id, reason="admission_rollback_pre_instruction_attachment_invalid"
                )
            raise _http_error(
                409, exc.code,
                "WorkPlan pre-instruction attachment is not valid for this step.",
                source_doc_id=exc.source_doc_id,
            )
    # (R3): a follow-up run on the same document after a run
    # that left a retained scratch gets that run's drafts COPIED into its own token scratch
    # (and a prompt note), after every ownership / time cross-check in carryover.py. Before
    # the digest below, so the audit hash matches what the worker actually reads.
    carryover_record = None
    if not project_scoped and not graph_exec_id and mode == "single":
        mention, carryover_record = carryover.carry_into_new_run(
            project_id=project_id, group_id=group_id, doc_ref=doc_ref, issued_to=issued_to,
            run_id=run_id, action_scope=action_scope, issue=issue, mention=mention,
            run_live=_svc().is_run_live,
        )
    _prompt_final_length, _prompt_final_sha256 = prompt_digest(mention)

    oracle_scope = action_scope if scope_oracle_run else None
    if scope_oracle_run:
        # After issue() (the judge target comes from the token) but before the worker is
        # launched below, so the baseline cannot include the work this run is about to do.
        # a review loop's first hop is judged by ITS stage's
        # scope (review rows / document revision), which is the admission scope for every
        # loop the UI starts today; the worker re-makes the judge at each later hop.
        if document_review_loop is not None:
            oracle_scope = oracle.loop_stage_oracle_scope(initial_stage, action_scope)
        completion_oracle = oracle._scope_oracle(oracle_scope, issue.get("token_id"), doc_ref)

    # the retained-scratch sweep runs on its own thread; a
    # request -- or the bootstrap's Graph recovery replay -- never waits for a backlog.
    _svc().request_run_scratch_sweep(project_id)
    # the chain identity/counters this hop inherits. `run_id` is allocated
    # once, above, and stays the hop's own id — the CHAIN id is what travels hop to hop.
    if mode == "continuous":
        chain_id = chain_id or run_id
        if chain_docs_target is None:
            chain_docs_target = docs_target
        if chain_docs_reached is None:
            chain_docs_reached = 0
    else:
        # A single run is a degenerate one-hop chain. Returning the same payload
        # shape keeps clients simple without changing the run counters' meaning.
        #
        # chain counter: unless the CALLER named a chain. A review/rework hop is
        # mode="single" but belongs to a running chain, and overwriting chain_id with its own
        # run_id would break the lease handoff (which requires a matching chain_id) and reset
        # the miniplayer's progress to 0. An ordinary single run passes none of these three
        # and still resolves to exactly the values above, so nothing existing moves.
        chain_id = chain_id or run_id
        if chain_docs_target is None:
            chain_docs_target = docs_target
        if chain_docs_reached is None:
            chain_docs_reached = 0
    admission_identity.get()["token_id"] = issue.get("token_id")
    scratch = _svc()._create_scratch(project_id, run_id, execution_nonce)
    admission_identity.get()["scratch_dir"] = str(scratch)

    doc = db_docs.get_by_id(doc_ref) or {}
    # (guard): bind this directory to its run's
    # DB-unique token, document, group and requester, so a later run can prove a retained
    # scratch is the one its row names before carrying anything out of it (carryover.py).
    carryover.bind_run_scratch(
        project_id, run_id, scratch, group_id=group_id, doc_ref=doc_ref, issued_to=issued_to,
        token_id=(issue or {}).get("token_id"),
    )
    # : same group-worktree routing as the test runner — the invoked AI's
    # cwd and the pollution diff must watch the tree the group's CRUD writes to.
    source_root = graph_source_root if graph_exec_id else storage_paths.resolve_project_src_root(
        project_id, doc.get("branch") or "main", group_id=group_id
    )

    # started_at is part of the immutable pre-admission identity.
    # what THIS hop's review selection resolves to, answered in the start
    # response rather than after the fact — "I picked a reviewer, did it take?" has to be
    # answerable while the run is going, not once it is over (the earlier implementation task 3's reasoning
    # for the instruction mode, applied to the same class of question).
    review_count_overrides = (
        continuation_review_count_overrides if mode == "continuous" else None
    )
    reviewer_overrides = (
        continuation_reviewer_overrides if mode == "continuous" else None
    )
    hop_item_seq = (
        continuation_hop_item_seq(
            doc_ref,
            continuation_instruction_mode=continuation_instruction_mode,
            continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        )
        if mode == "continuous" else None
    )
    hop_review_count = review.resolve_review_count(
        review_count_overrides, hop_item_seq, doc_ref
    )
    hop_reviewer_provider_id = (
        review.resolve_reviewer(reviewer_overrides, hop_item_seq, project_id, doc_ref)
        if hop_review_count else None
    )
    if document_review_loop is not None:
        if not (graph_loop_state and document_review_loop.get("deadline_at")):
            document_review_loop.update({
                "round_no": 1,
                "current_stage": initial_stage,
                "stop_reason": None,
                "stop_detail": None,
                "attempts_used": 0,
                "started_at": started_at,
                "deadline_at": _deadline_iso(started_at, int(document_review_loop["total_timeout_sec"])),
            })
        # the loop's own per-stage budget (rework's
        # user-picked `rework_timeout_sec`, clamped to the loop's total deadline) replaces
        # the generic per-hop formula for this run's FIRST hop. The in-process stage
        # switch inside worker._worker applies the same formula on every later hop of this
        # single audited chain.
        # (A2): a loop resumed after its questions (Graph replay) carries its
        # deadline; the time it spent parked is moved out of it, so its first hop is not cut short by the wait.
        loop_now = datetime.fromisoformat(started_at)
        timeout_sec = review.loop_stage_timeout_sec(
            document_review_loop, document_review_loop["current_stage"], loop_now,
            question_wait_sec=(review.loop_question_wait_sec((graph_loop_state or {}).get("review_run_ids"), loop_now)
                               if graph_loop_state else 0),
        )
    else:
        timeout_sec = _resolve_timeout_sec(
            mode, docs_target, target_to_end, continuation_step_timeout_sec, hop_kind
        )
    test_execution_budget = None
    if action_scope == "test_run" and not document_review_loop:
        from flowgate.delivery.verify.runs import service as test_run_service
        test_doc = test_run_service.db_docs.get_by_id(doc_ref)
        if test_doc is not None:
            test_execution_budget = test_run_service.execution_time_settings(test_doc)
            timeout_sec = test_execution_budget["ai_judge_timeout_sec"]
    chat_timeout_sec = None
    if action_scope == "chat":
        from flowgate.interaction.chat.runtime import settings as chat_settings_service
        chat_timeout_sec = chat_settings_service.execution_limits_safe(issued_to)["timeout_seconds"]
        timeout_sec = chat_timeout_sec
    # only a Graph node's own single 'new' run opens the no-output retry
    # path with its card's restart pick; every other single run stays one-shot.
    node_restart_open = (
        mode == "single" and action_scope == "new" and node_restart_max_attempts is not None
    )
    run = {
        "test_execution_budget": test_execution_budget,
        "graph_exec_id": graph_exec_id,
        "graph_attempt_id": graph_attempt_id,
        "invocation_origin": dict(invocation_origin) if invocation_origin else None,
        "graph_review_run_ids": (graph_loop_state or {}).get("review_run_ids") or [],
        "run_id": run_id,
        "execution_nonce": execution_nonce,
        "status": "running",
        "mode": mode,
        "project_id": project_id,
        "requested_ai_group_id": requested_ai_group_id,
        "continuation_reworker_provider_id": continuation_reworker_provider_id,
        "module": module,
        "group_id": group_id,
        "doc_ref": doc_ref,
        "docs_target": docs_target,
        # chain-lifetime progress, carried across the per-hop runs an
        # unmanned continuous chain is made of (docs_* stay per-hop judging values).
        "chain_id": chain_id,
        "chain_docs_target": int(chain_docs_target or 0),
        "chain_docs_reached": int(chain_docs_reached or 0),
        "chain_docs_accounted": False,
        "baseline_seq": baseline_seq,
        "timeout_sec": timeout_sec,
        "chat_timeout_policy": action_scope == "chat",
        "chat_timeout_sec": chat_timeout_sec,
        # [hop budget]: the wall-clock the budget actually lands on. Until now the
        # limit appeared in NO response at all, so "did it die on the clock?" could only be
        # answered by re-deriving the formula from logs — which is exactly the work the review had
        # to do (and got wrong on its first pass).
        "deadline_at": _deadline_iso(started_at, timeout_sec) if timeout_sec else None,
        # ── the earlier implementation: two clocks, kept apart by name ───────────────────────
        # `timeout_sec` / `deadline_at` above keep their exact stored meaning and are
        # read from here on as the NO-PROGRESS threshold: the EARLIEST this run may be
        # stopped, and only if it shows nothing new for that long. The ceiling below is
        # the latest it can possibly run, progress or not. Both live in memory on
        # purpose — the column and the migration belong to the earlier implementation.
        "absolute_cap_sec": chat_timeout_sec if action_scope == "chat" else _absolute_cap_sec(),
        "absolute_deadline_at": (_deadline_iso(started_at, chat_timeout_sec) if chat_timeout_sec else None) if action_scope == "chat" else _deadline_iso(started_at, _absolute_cap_sec()),
        "stall_anchor_mono": None,     # start of the current no-progress window
        "last_progress_mono": None,    # None = nothing was ever observed to move
        "last_progress_at": None,
        "last_progress_signal": None,
        "progress_observations": 0,
        # a separate, weaker liveness watermark -- document/source progress
        # AND subprocess churn both write here, but only document/source resets
        # `stall_anchor_mono` above. Diagnostics/UI read this, never the watchdog gate.
        "last_activity_at": None,
        "last_activity_signal": None,
        "activity_observations": 0,
        "watchdog_kill": None,         # raw, monotonic, process-local
        # 3-1: the durable reading of the above, resolved once at finalize.
        # These two are what the row, the detail response and the next rework prompt read.
        "timeout_kind": None,
        "timeout_diagnosis": None,
        "stdout_tail": None,
        "stderr_tail": None,
        "provider": None,
        "provider_id": None,
        # Immutable selection evidence. provider_id/provider may move during fallback.
        "requested_provider_id": chain[0].get("id") if chain else None,
        "attempt_no": 0,
        "fallback_history": [],
        "register_errors": [],
        "tool_call_misses": 0,
        "turn_limit_exhausted": False,
        "oracle_mismatch": False,
        "started_at": started_at,
        "started_mono": time.monotonic(),
        "attempt_started_mono": time.monotonic(),
        "cancel_event": threading.Event(),
        "proc": None,
        "timed_out": False,
        "end_reason": None,
        "exit_code": None,
        "last_message": None,
        "last_message_received": False,
        "outcome": None,
        "docs_reached": 0,
        "reached_doc_ids": [],
        "source_dirty": None,
        "source_dirty_files": [],
        "scratch_dir": str(scratch),
        # the token-owned scratch this hop's own token issue was
        # minted with -- the SSOT the CLI worker's FLOWGATE_SCRATCH env and any /inbox
        # doc_path submission must agree on. Distinct from "scratch_dir" above (the
        # run-internal scratch: TMP/TEMP/TMPDIR, provider output, retained diagnostics),
        # which keeps its existing meaning untouched.
        "token_scratch_dir": issue["scratch_dir"],
        "message_image_context": message_image_context,
        "scratch_retained": None,
        "duration_ms": None,
        "finished_at": None,
        "dirty_baseline": _svc()._git_status_paths(source_root),
        "source_root": str(source_root) if source_root else None,
        # a chat run's start content as an isolated-index Git
        # tree. finalize diffs it against the end tree, so the run's change summary is
        # measured by FlowGate -- never reported by the model. None for every other scope.
        # no longer taken here. Hashing the whole worktree inside this
        # request (twice: here and again in the chat start hook) kept /ai-invoke/start from
        # answering within the browser's 30s on a cold file cache; the browser reported
        # "could not call the AI" and the run went on unseen. The worker takes it after the
        # gate opens and before any provider starts (worker._prepare_chat_start_tree).
        "source_start_tree": None,
        # the conversation head this chat run started from. Its command
        # and change rows are anchored after it until the run's reply turn lands, and
        # stay there when the run ends without one. None for every other scope.
        "chat_start_seq": _chat_start_seq(action_scope, doc_ref),
        "lease_scope": "conversation" if read_chat else "group",
        "observed_during_card_run": db_chat_ai_leases.observation(run_id) if read_chat else False,
        "api_base_url": api_base_url,
        # ( 2/3.3): operator_api_base is a one-time sanitized snapshot
        # of this same value, taken here at run start. transport_api_base starts empty
        # -- it is filled once, by whichever of the six mediated self-HTTP calls opens
        # first inside THIS hop (ai_invoke/provider_api.py's _sanitize_diagnostic_base).
        "operator_api_base": provider_api._sanitize_diagnostic_base(api_base_url),
        "transport_api_base": None,
        # which _resolve_transport_api_base branch produced
        # transport_api_base above -- set together with it, at the same hop-first-wins
        # call sites in worker.py.
        "transport_fallback_kind": None,
        "last_tool_name": None,
        "last_tool_status": None,
        "last_tool_error": None,
        "api_turns_used": None,
        "model_http_calls": 0,
        "model_last_http_status": None,
        "tool_calls_received": 0,
        "tool_calls_executed": 0,
        "chain_source": chain_source,
        "selected_provider_source": selected_provider_source,
        "client_provider_origin": client_provider_origin,
        "client_device": client_device if action_scope == "chat" else None,
        "fallback_allowed": selected_provider_source == "project_default",
        "action_scope": action_scope,
        # The settings marker is cleared before the worker starts. Keep the winning
        # token's identity so Graph reads can report the mode after that commit.
        "chat_edit_once_token_id": issue["token_id"] if issue.get("one_shot_claimed") else None,
        # Top-level review provenance while the run is live. Finished review provenance
        # remains append-only in document_reviews via review_run_id and row ordering.
        "review_intent": review_intent,
        "review_admission_superseded_review_id": review_admission_superseded_review_id,
        # did the ENGINE plant this run's completion oracle, or did the
        # caller hand one in? Computed at the top of start_run and, until now, discarded —
        # which left `completion_oracle is not None` an unconditional retry block for every
        # scoped run. That is the fourth gate the review did not name.
        "scope_oracle_run": scope_oracle_run,
        # which judge the CURRENT hop is measured by and
        # for which token it took its baseline. The worker re-makes the judge at each loop
        # hop (oracle.refresh_hop_oracle) and finalize reads these to tell a hop-fresh
        # verdict from a stale one before it lets a run scratch be deleted.
        "oracle_scope": oracle_scope,
        "oracle_hop_kind": (
            initial_stage if document_review_loop is not None else hop_kind
        ) if scope_oracle_run else None,
        "oracle_token_id": issue.get("token_id") if scope_oracle_run else None,
        # what was (or was not, and why) carried into this
        # run's token scratch — counts and reasons only, never file contents.
        "carryovers": [carryover_record] if carryover_record else [],
        "target_to_end": target_to_end,
        "continuation_instruction_mode": (
            continuation_instruction_mode if mode == "continuous" else None
        ),
        # the per-item_seq N/T auto-approve selection rides the run the same
        # way instruction_mode does, so every hop's provider/note/docs-target logic re-reads
        # the SAME selection the user made once at the start of the chain.
        "continuation_auto_approve_item_seqs": (
            continuation_auto_approve_item_seqs if mode == "continuous" else None
        ),
        # ── the earlier implementation items 2/3/5: values for judging this hop after the fact ───────
        # The mode as the request sent it / as the server read it / whether normalisation
        # actually fired. Keeping the three apart is what separates "the user picked
        # auto_approved" from "the entry point omitted it and the server chose instead".
        "continuation_instruction_mode_requested": (
            requested_continuation_instruction_mode if mode == "continuous" else None
        ),
        "continuation_instruction_mode_normalized": (
            continuation_instruction_mode if mode == "continuous" else None
        ),
        "continuation_instruction_mode_fallback_applied": bool(
            mode == "continuous"
            and _instruction_mode_fallback_applied(requested_continuation_instruction_mode)
        ),
        # The document type of the slot this hop's worker actually filled, plus the item_seq
        # of N/T the server auto-handled. advance_workflow reports it (not every builder does).
        "worker_document_type": issue.get("worker_document_type"),
        "auto_handled_item_seqs": list(issue.get("auto_handled_item_seqs") or []),
        # How the handoff note resolved, plus its length/hash. The text is not stored.
        **prompt_audit,
        "prompt_final_length": _prompt_final_length,
        "prompt_final_sha256": _prompt_final_sha256,
        # the retry rebuilds this hop's prompt from scratch when the token
        # has to be reissued, and a prompt is only correct in the locale the chain chose.
        "continuation_locale": (
            continuation_locale
            if (mode == "continuous" or action_scope == "resolve_conflict")
            else None
        ),
        # (Q153 opt-1): the per-step override map rides on the run so each
        # re-spawned hop can re-apply it (it never touches a token; it is session-scoped).
        "continuation_provider_overrides": (
            continuation_provider_overrides if mode == "continuous" else None
        ),
        # retry code never replays the priority tiers. The finalized chain head is
        # the single source of truth for this hop, regardless of whether it came from a step
        # override, a human pin, a stored row, a header default, or a doc-type assignment.
        # a scope-oracle rework run needs the same head on the record, or
        # `_retry_provider_chain` returns [] and the loop ends as
        # "providers_exhausted_for_retry" with every gate above it already open. The 0435
        # contract is untouched: attempt 1 retries exactly once on THIS provider and
        # never switches to another. `_stop_reason_text` reads the name back for the human
        # sentence.
        "continuation_selected_provider_id": (
            chain[0].get("id")
            if chain and (
                mode == "continuous"
                or oracle._scope_oracle_retry_open(mode, action_scope, scope_oracle_run)
                or oracle._review_hop_recovery_open(mode, action_scope, scope_oracle_run, hop_kind)
                or node_restart_open
            )
            else None
        ),
        "continuation_selected_provider_name": (
            chain[0].get("name")
            if chain and (
                mode == "continuous"
                or oracle._scope_oracle_retry_open(mode, action_scope, scope_oracle_run)
                or oracle._review_hop_recovery_open(mode, action_scope, scope_oracle_run, hop_kind)
                or node_restart_open
            )
            else None
        ),
        # the handoff-note bundle rides the run forward the same way the
        # provider override map does, so a re-spawned hop (_maybe_auto_resume_hop ->
        # _spawn_auto_resume) can re-apply it. Session-scoped — never persisted on a token.
        "continuation_note_overrides": (
            continuation_note_overrides if mode == "continuous" else None
        ),
        "continuation_default_note": (
            continuation_default_note if mode == "continuous" else None
        ),
        # the budget PICK rides the run forward the same way the
        # provider/note selections do, so a re-spawned hop (auto-resume, or a resume after a
        # user pause) re-applies the same choice instead of silently falling back to
        # HOP_TIMEOUT_SEC. Session-scoped — never persisted outside a paused-chain snapshot.
        #
        # no longer blanked on a single run. This read
        # `continuation_step_timeout_sec if mode == "continuous" else None`, so a single run
        # forgot the ORIGIN of its own budget the instant it started — get_run_record showed
        # a 4-hour timeout_sec with nothing to say where it came from. The value only ever
        # LEAVES this dict through continuous-chain code (_maybe_auto_resume_hop /
        # _spawn_auto_resume / _apply_stop_row), and _apply_stop_row returns on
        # `mode != "continuous"` at its first line, so a single run still writes no
        # ai_invoke_paused_chains row and still queues no auto-resume hop. Keeping the value
        # is a record of the user's pick, not a new execution path.
        "continuation_step_timeout_sec": continuation_step_timeout_sec,
        # flowgate.default.0443 T0002 (R0001): the dialog's "재시작 횟수" pick, carried
        # the same way the budget pick above is — read by attempts_max below and by every
        # pause/resume/handoff snapshot that already threads continuation_step_timeout_sec.
        "continuation_restart_max_attempts": (
            continuation_restart_max_attempts if mode == "continuous" else None
        ),
        # defect ③: the header default provider pin rides the run too. Without it a
        # re-spawned hop that has NO per-step override lost the user's chosen default and fell
        # back to the doc-type assignment / project default chain — contradicting the
        # "default: <name>" tag every ContinuousWorkDialog row promises. Session-scoped like the
        # override map; never persisted on a token.
        "continuation_base_provider_id": (provider_id if mode == "continuous" else None),
        "continuation_provider_pinned": (
            bool(provider_pinned and provider_id) if mode == "continuous" else False
        ),
        # keep the requester on the record so the global active list
        # (active_all) can filter runs per user, and §2.1: the continuation target for
        # the paused-row snapshot (None = to-end, resolved again at resume time).
        "issued_to": issued_to,
        "continuation_target_seq": (
            None if target_to_end or mode != "continuous" else continuation_target_seq
        ),
        "pause_requested": False,
        "user_paused": False,
        "raw_token": issue["raw_token"],
        "merge_id": merge_id,
        "write_requested_by_human": (
            bool(write_requested_by_human) if action_scope == "resolve_conflict" else None
        ),
        "allow_test_edits": (
            bool(allow_test_edits) if action_scope == "resolve_conflict" else None
        ),
        "write_plan": None,
        "completion_oracle": completion_oracle,
        "responder_startup_policy": responder_startup_policy,
        # ── the earlier implementation /: what the no-output retry loop needs to open attempt 2 ──
        # The token ID (was: only the raw token, so the retry could not ask whether the token
        # was still usable), the mention it was handed, and the builder that can mint a fresh
        # one for the SAME head when the old token is spent.
        "token_id": issue.get("token_id"),
        "mention": mention,
        "issue_builder": issue_builder,
        # Which workflow slot this hop is filling — rides the run into the record, the
        # notification and the stop row so "where did the chain die?" has an answer.
        "hop_item_seq": hop_item_seq,
        # 0414 P0007 / L0008 §2.9: the two [검수] maps ride the run hop to hop, exactly like
        # the provider/note maps above. Dropped at ANY carrier, the chain reviews its first
        # step and then silently stops reviewing — the failure shape the earlier implementation names.
        "continuation_review_count_overrides": review_count_overrides,
        "continuation_reviewer_overrides": reviewer_overrides,
        "document_review_loop": document_review_loop,
        "review_loop_author_revision": author_revision,      # WP-4: read by the loop's checkpoint
        "hop_kind": hop_kind,
        "hop_review_count": hop_review_count,
        "hop_reviewer_provider_id": hop_reviewer_provider_id,
        "hop_reviewer_provider_name": review._provider_name_of(project_id, hop_reviewer_provider_id),
        "attempts_used": 0,
        # a continuous hop resolves the user's
        # "재시작 횟수" pick via _resolve_restart_max_attempts instead of the fixed
        # NO_OUTPUT_MAX_ATTEMPTS constant.
        # a record/display value — the real ceiling is the
        # `attempts_used >= NO_OUTPUT_MAX_ATTEMPTS` comparison in `_retry_eligible`. Leaving
        # this at 1 for a scope-oracle rework run would make `ai_invoke_runs` and the screen
        # say one thing while the engine does another. continuation_restart_max_attempts is
        # None outside continuous mode, so _resolve_restart_max_attempts falls back to
        # reproducing the previous fixed NO_OUTPUT_MAX_ATTEMPTS(2) behavior for it.
        # an engine-spawned review hop follows the
        # same restart pick as work and rework. With no pick, the resolver still returns 2,
        # preserving the earlier implementation's first-attempt-plus-one-retry default. A pick of -1 remains
        # bounded by the retry budget/recheck guards; a pick of 0 makes the hop one-shot.
        "attempts_max": (
            _resolve_restart_max_attempts(node_restart_max_attempts) if node_restart_open
            else _resolve_restart_max_attempts(continuation_restart_max_attempts)
            if mode == "continuous"
            or oracle._scope_oracle_retry_open(mode, action_scope, scope_oracle_run)
            or oracle._review_hop_recovery_open(mode, action_scope, scope_oracle_run, hop_kind)
            else 1
        ),
        "retry_block_reason": None,
        # read by worker._retry_eligible (a Graph node's restart pick).
        "node_restart_open": node_restart_open,
        "last_message_seen": None,
        "stop_code": None,
        "stop_reason": None,
        "resumable": False,
        # Tagged by the inbox self-chain (mark_chain_stop) when IT is the one that stopped
        # the chain; the engine's own classification still wins for cancel/timeout/pause.
        "inbox_stop_code": None,
        "failure_signal_sent": False,
        # the chat commit point. The AI's reply turn records the
        # message (chat_commit_service.record_message); the run end writes the outcome.
        "chat_commit_message": None,
        "chat_commit": None,
    }
    # the chat run start port -- command
    # capability and the conversation head the run starts from. Chat-only and never
    # refuses the run. No-op when nothing is registered. the earlier change: the start-tree
    # snapshot moved to the worker (chat_run_hooks.chat_run_prepare), off this request.
    chat_run_hooks.chat_run_start(run)
    # every run gets a handoff gate. The worker thread must not run its
    # real body (in particular the ai_invoke_started broadcast, the earlier implementation) until this
    # opens -- see worker._worker()'s own gate wait at its very top.
    gate = HandoffGate()
    run["handoff_gate"] = gate
    _note_issued_raw_token(run, run.get("raw_token"))
    _note_issued_prompt(run, mention)
    if document_review_loop is not None:
        # the loop's first token is bound to the run before the
        # run is registered or its worker exists (see _bind_review_loop_first_hop).
        _bind_review_loop_first_hop(
            run, holds_group_lease=bool(not project_scoped and not graph_exec_id),
        )
    _register_run(run, chain)

    thread = threading.Thread(
        target=_svc()._worker,
        args=(run, chain, mention),
        daemon=True,
        name=f"ai-invoke-{run_id}",
    )
    thread.start()

    # branch on claim presence only through issue.one_shot_claimed; do not create
    # two worker implementations. Every non-chat and every chat read_only/edit run has
    # one_shot_claimed falsy and takes the direct-open branch below; only a chat
    # edit_once run that actually won the claim CAS carries seal/commit/open.
    if issue.get("one_shot_claimed"):
        if not gate.seal():
            # (b): the worker's own PENDING wait already won CAS
            # PENDING -> ABORT and already ran abort_handoff itself -- do not repeat it
            # (§10.1 "only the CAS winner cleans up instead of admitting").
            raise _http_error(500, "ai_invoke_worker_gate_lost", _GATE_LOST_MESSAGE)
        try:
            commit_outcome = db_source_access.commit(issued_to, run["project_id"], run["group_id"], issue["token_id"], now_iso())
        except Exception:
            # Admission itself hits the failure here, so admission itself claims ABORT
            # and runs cleanup (unlike the two races above, where the worker got there
            # first). token_service.revoke (inside _abort_handoff) performs the
            # edit_once rollback as its own §4.4 side effect -- no separate rollback call.
            if gate.abort():
                _abort_handoff(run, "commit_exception")
            raise _http_error(500, "ai_invoke_worker_gate_lost", _GATE_LOST_MESSAGE) from None
        if commit_outcome == "ALREADY_CLEARED":
            # A user PATCH or the stale-recovery sweep cleared the marker first. The
            # copy path (§9) has its own 409 chat_one_shot_claim_superseded for this;
            # the invoke path unifies every gate-loss cause behind one code (§10.1).
            if gate.abort():
                _abort_handoff(run, "claim_already_cleared")
            raise _http_error(500, "ai_invoke_worker_gate_lost", _GATE_LOST_MESSAGE)
        if not gate.open_after_seal():
            logger.error(
                "one_shot_consumed_without_handoff run_id=%s token_id=%s",
                run_id, issue["token_id"],
            )
            # (c): the SEALED watchdog inside the worker thread already won
            # CAS SEALED -> ABORT and already ran abort_handoff itself.
            raise _http_error(500, "ai_invoke_worker_gate_lost", _GATE_LOST_MESSAGE)
    else:
        if not terminal.open_successor_gate(gate):
            if gate.abort():
                _abort_handoff(run, "predecessor_terminalized")
            # (a): the worker's own PENDING wait already won CAS
            # PENDING -> ABORT and already ran abort_handoff itself.
            raise _http_error(500, "ai_invoke_worker_gate_lost", _GATE_LOST_MESSAGE)

    return {
        "ok": True,
        "run_id": run_id,
        "status": "running",
        "lease_scope": run["lease_scope"],
        "observed_during_card_run": run["observed_during_card_run"],
        "mode": mode,
        "group_id": group_id,
        # (rejection 1) - the run identity keys the browser gates on, on
        # the ONE payload that still omitted them. The `ai_invoke_started` SSE frame ships
        # them (worker._worker) and so does GET /ai-invoke/{run_id} (diagnostics.get_status),
        # so a caller that adopts its OWN start response - the only way to show a run before
        # the first SSE frame arrives - built an entry with action_scope=None. That entry is
        # not `isScreenOwnedRun`, so MainPanel covers the dialog that started the run and no
        # surface says the call began; the operator sees a press that changes nothing. Ship
        # these from all three places or from none.
        # (Deliberately ASCII: the 0430 census caps this file's Korean lines and it is full.)
        "project_id": run["project_id"],
        "action_scope": action_scope,
        "merge_id": merge_id,
        "doc_ref": doc_ref,
        "docs_target": docs_target,
        "chain_id": run["chain_id"],
        "chain_docs_target": run["chain_docs_target"],
        "chain_docs_reached": run["chain_docs_reached"],
        "continuation_instruction_mode": (
            continuation_instruction_mode if mode == "continuous" else None
        ),
        "continuation_auto_approve_item_seqs": (
            continuation_auto_approve_item_seqs if mode == "continuous" else None
        ),
        # work item 3: the start response already answers it — the requested and
        # normalised mode (and whether normalisation fired), this hop's real worker slot and
        # document type, and the N/T the server handled with no worker. If these were only
        # known after the run, "the N/T vanished" could never be checked while it runs.
        "continuation_instruction_mode_requested": run[
            "continuation_instruction_mode_requested"
        ],
        "continuation_instruction_mode_normalized": run[
            "continuation_instruction_mode_normalized"
        ],
        "continuation_instruction_mode_fallback_applied": run[
            "continuation_instruction_mode_fallback_applied"
        ],
        "hop_item_seq": run["hop_item_seq"],
        # start response: the selection as stored, plus what it resolved to for THIS
        # hop. docs_target above is deliberately untouched — review rounds are not documents,
        # so a reviewed chain and an unreviewed one report the same target.
        "continuation_review_count_overrides": run["continuation_review_count_overrides"],
        "continuation_reviewer_overrides": run["continuation_reviewer_overrides"],
        "hop_kind": run["hop_kind"],
        "hop_review_count": run["hop_review_count"],
        "hop_reviewer_provider_id": run["hop_reviewer_provider_id"],
        "hop_reviewer_provider_name": run["hop_reviewer_provider_name"],
        "worker_document_type": run["worker_document_type"],
        "auto_handled_item_seqs": run["auto_handled_item_seqs"],
        "provider": oracle._provider_brief(chain[0]),
        "selected_provider_source": run["selected_provider_source"],
        "fallback_allowed": run["fallback_allowed"],
        "warnings": [capability_warning] if capability_warning is not None else [],
        "attempt_no": 1,
        "started_at": run["started_at"],
        # [hop budget]: the budget and its wall-clock deadline travel with every
        # start / status / finish payload, so nobody has to reconstruct them from logs again.
        "timeout_sec": run["timeout_sec"],
        "deadline_at": run["deadline_at"],
        "document_review_loop": _svc().document_review_loop_payload(run),
    }


def _normalized_instruction_mode(mode: Optional[str]) -> str:
    from flowgate.flow.workflow.decision.service import (
        normalize_continuation_instruction_mode,
    )

    return normalize_continuation_instruction_mode(mode)


def _instruction_mode_fallback_applied(mode: Optional[str]) -> bool:
    from flowgate.flow.workflow.decision.service import (
        instruction_mode_fallback_applied,
    )

    return instruction_mode_fallback_applied(mode)


# ── the earlier implementation: hop budget, run identity, prompt reuse ───────────────────────

def _resolve_timeout_sec(
    mode: str,
    docs_target: int,
    target_to_end: bool,
    continuation_step_timeout_sec: Optional[int] = None,
    hop_kind: str = WORK_HOP_KIND,
) -> int:
    """The run's time budget ([hop budget]).

    A continuous run IS one hop (re-spawns a worker per step), so scaling its
    budget by how many slots are still ahead — the old min(3600 × slots_left, 14400) — handed
    the LAST hop the SMALLEST budget, which is backwards. the review cleared this of causing
    the reported incident (that hop had 2h and used 2m25s) but kept it as a live hazard: TR
    hops of 74 minutes were measured. Fixed per hop now.

    that fixed per-hop budget became a user pick (30-240 minutes,
    ContinuousWorkDialog duration section) instead of always HOP_TIMEOUT_SEC.

    (R5) / the earlier implementation: the pick is no longer continuous-only. The single-run
    formula min(RUN_TIMEOUT_BASE_SEC × max(1, docs_target), RUN_TIMEOUT_CAP_SEC) bottoms out
    at exactly 3600 for a rejection rework — its docs_target is 1 and the max(1, …) floor
    pins it there — so every rework got precisely one hour and no screen could ask for more
    (264/264 measured runs had timeout_sec=3600; NR §2 lost two of them at the 3603s boundary
    and a third quit at 59.6 minutes). So the explicit pick is read FIRST, above the mode
    branch:

        an in-range explicit pick is this run's budget, whatever the mode;
        otherwise the previous order stands — continuous ⇒ HOP_TIMEOUT_SEC,
        target_to_end ⇒ RUN_TIMEOUT_CAP_SEC, else the per-document formula.

    The bounds stay STEP_TIMEOUT_MIN_SEC..STEP_TIMEOUT_MAX_SEC — the same pair
    ai_invoke_routes validates against (422) and the same list both dialogs offer — so the
    screen, the route and the engine cannot drift apart. The no-pick default is deliberately
    untouched: 3600 was never the defect, "cannot choose" was.
    """
    # an explicit in-range pick outranks the mode branch below,
    # whatever the mode — a single rejection rework otherwise bottoms out at exactly
    # 3600 and no screen can ask for more.
    if (
        continuation_step_timeout_sec is not None
        and STEP_TIMEOUT_MIN_SEC <= continuation_step_timeout_sec <= STEP_TIMEOUT_MAX_SEC
    ):
        return int(continuation_step_timeout_sec)
    # a review/rework hop is mode="single" but belongs to the chain, so it
    # takes the chain's per-hop budget rather than the single-run formula.
    if mode == "continuous" or hop_kind in CHAIN_MEMBER_HOP_KINDS:
        return HOP_TIMEOUT_SEC
    if target_to_end:
        return _svc().RUN_TIMEOUT_CAP_SEC
    return min(_svc().RUN_TIMEOUT_BASE_SEC * max(1, docs_target), _svc().RUN_TIMEOUT_CAP_SEC)


def _resolve_restart_max_attempts(continuation_restart_max_attempts: Optional[int]) -> int:
    """Total attempts allowed for one hop (0443 R0001 "재시작 횟수").

    The dialog picks a RESTART count, not a total-attempts count — this converts it: N
    restarts == N+1 total attempts, and -1 stays -1 (the "될 때까지" unlimited sentinel
    _retry_eligible/_retry_provider_chain both check for explicitly). An unset or
    unrecognized value falls back to RESTART_MAX_ATTEMPTS_DEFAULT, which reproduces the
    fixed NO_OUTPUT_MAX_ATTEMPTS(2) behavior this feature replaces. The bound is read from
    ai_execution_policy_service (SSOT) instead of a frozen literal, so raising the setting
    also widens what a read accepts — the earlier change the earlier implementation
    """
    restart_count = continuation_restart_max_attempts
    choices = ai_execution_policy_service.stored_repeat_count_choices(allow_zero=True)
    if isinstance(restart_count, bool) or restart_count not in choices:
        restart_count = RESTART_MAX_ATTEMPTS_DEFAULT
    if restart_count == -1:
        return -1
    return int(restart_count) + 1


def _deadline_iso(started_at: str, timeout_sec: int) -> Optional[str]:
    """started_at + timeout_sec, in the same ISO/timezone shape now_iso() produces."""
    try:
        return (
            datetime.fromisoformat(started_at) + timedelta(seconds=int(timeout_sec))
        ).isoformat(timespec="seconds")
    except Exception:
        return None


def _call_issue_builder(issue_builder: Callable, run_id: str) -> dict:
    """Call a token issuer, handing it the run identity when it can take one.

    The contract gained `ai_run_id`, but four of the five builders in the codebase mint a
    single-shot token that has no run worth pointing at, and existing tests call them bare.
    So inspect rather than force: a builder that declares the keyword gets it, the rest are
    called exactly as before.
    """
    try:
        import inspect

        params = inspect.signature(issue_builder).parameters
        accepts = "ai_run_id" in params or any(
            p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
    except (TypeError, ValueError):
        accepts = False
    return issue_builder(ai_run_id=run_id) if accepts else issue_builder()


def _hop_item_seq_or_none(doc_ref: str) -> Optional[int]:
    """Which workflow slot this hop is filling — best effort.

    None when the sequence is not decided yet (a workflow_decide run). The null rides through
    to the record, the event and the notification rather than suppressing any of them."""
    try:
        return _svc()._next_incomplete_item_seq(doc_ref)
    except Exception:
        logger.warning("ai-invoke hop item_seq lookup failed for %s", doc_ref, exc_info=True)
        return None


def _inject_hop_notes(
    mention: Optional[str],
    doc_ref: str,
    *,
    default_note: Optional[str],
    note_overrides: Optional[dict],
    instruction_mode: Optional[str],
    locale: Optional[str],
    auto_approve_item_seqs: Optional[list] = None,
    fold_worker_item_seq: bool = True,
    audit: Optional[dict] = None,
) -> Optional[str]:
    """Prepend the common note plus the effective step note for continuous and single runs.

    The note is read from the row the AI worker actually fills, and from that row ONLY.
    re-rejection ("why is the TR/NR mention using T/N's?"): a pair fallback made an
    auto-approved NR hop speak the sentence written for N. Each row carries its own note now
    (work_plan_sequence_service.attach_auto_rows), so the fold picks the row and the row picks
    the note. A present override key wins even when its value normalizes to empty: that empty
    string is the user's tombstone and suppresses the stored note. Only an absent key falls
    back to the note stored on the row. Continuous hops use the mode-aware N/T -> NR/TR fold;
    a single new hop writes the current head directly and therefore does not fold.

    pass ``audit`` and it reports whether this hop's user message
    resolved from (a) a step override, (b) the common default, (c) the stored sequence
    note fallback, or (d) nothing — plus that string's length and sha256. This is exactly
    the structural gap the review pinned down: a session-scoped handoff note is persisted
    nowhere, so what the user remembers typing could be neither proved nor disproved.
    """
    if not mention:
        return mention

    notes: list[str] = []
    common_applied = bool(default_note and default_note.strip())
    if common_applied:
        notes.append(default_note.strip())

    hop_note: Optional[str] = None
    hop_source: Optional[str] = None
    item_seq: Optional[int] = None
    # rej_01M338WJ83A3JTZJ finding 1: this used to be one try/except shared with the note
    # fallback below, so a sequence/head lookup exception collapsed item_seq to None — the
    # exact same value a workflow_decide run (genuinely no sequence yet) produces without
    # ever raising. §5's fail-closed pre-instruction check below could not tell "nothing to
    # check" from "we don't know", and a note-only failure contract ("must not stall the
    # hop") got applied to a safety check it was never meant to cover. Split so only THIS
    # lookup's failure is tracked — the note fallback right after stays exactly as
    # permissive as before.
    item_seq_lookup_failed = False
    try:
        seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
        head = db_wfseq.get_effective_head(seq["id"]) if seq is not None else None
        if head:
            item_seq = (
                _hop_worker_item_seq(
                    seq["id"],
                    head,
                    continuation_instruction_mode=instruction_mode,
                    continuation_auto_approve_item_seqs=auto_approve_item_seqs,
                )
                if fold_worker_item_seq
                else head.get("item_seq")
            )
    except Exception:  # noqa: BLE001 — captured; §5 fail-closed check below acts on this
        logger.warning(
            "continuation hop item_seq resolution failed for %s", doc_ref, exc_info=True
        )
        item_seq_lookup_failed = True

    try:
        override_present = False
        override_value = None
        if item_seq is not None and isinstance(note_overrides, dict):
            if str(item_seq) in note_overrides:
                override_present = True
                override_value = note_overrides[str(item_seq)]
            elif item_seq in note_overrides:
                override_present = True
                override_value = note_overrides[item_seq]

        if override_present:
            from flowgate.flow.workplan.plan.sequence import normalize_note

            hop_note = normalize_note(override_value) or None
            hop_source = "override"
        elif item_seq is not None:
            hop_note = resolve_stored_step_note(doc_ref, item_seq)
            hop_source = "stored_note" if hop_note else None
    except Exception:  # noqa: BLE001 — a note lookup failure must not stall the hop
        logger.warning("continuation hop note resolution failed for %s", doc_ref, exc_info=True)

    if hop_note:
        notes.append(hop_note)
    elif hop_source == "override":
        # An empty override is the user's tombstone: it means "wipe the stored note", so
        # it is recorded as "an override applied" but contributes no text.
        hop_source = "override_tombstone"
    try:
        if notes:
            mention = invoke_mention_service.prepend_messages_section(mention, notes, locale)
    except Exception:  # noqa: BLE001 — a note failure must not stall the hop
        logger.warning("continuation hop note injection failed for %s", doc_ref, exc_info=True)
    # pre-instruction is resolved from the SAME row the note came from
    # (item_seq above), but — unlike the note — a stored attachment reference that fails
    # validation is not swallowed here: PreInstructionAttachmentError propagates out of this
    # function so the hop stops before the AI is invoked ('s fail-closed contract).
    if item_seq_lookup_failed:
        # rej_01M338WJ83A3JTZJ finding 1: we could not determine which sequence row this hop
        # fills, so we cannot tell "this row has no pre-instruction" from "it might have one
        # and we failed to read it". A stable, dedicated code reuses the exact same
        # token-revoke + lease-release + 409 cleanup every other PreInstructionAttachmentError
        # already gets at both call sites (admission.start_run, worker._prepare_retry_token) —
        # see the "except PreInstructionAttachmentError" blocks that wrap calls into this
        # function.
        raise work_plan_attachment_service.PreInstructionAttachmentError(
            "pre_instruction_sequence_lookup_failed", None
        )
    if item_seq is not None:
        try:
            item = _sequence_item_by_seq(doc_ref, item_seq)
        except work_plan_attachment_service.PreInstructionAttachmentError:
            raise
        except Exception as exc:  # noqa: BLE001 — re-raised below as a stable fail-closed code
            logger.warning(
                "sequence item re-lookup failed for %s item_seq=%s", doc_ref, item_seq,
                exc_info=True,
            )
            raise work_plan_attachment_service.PreInstructionAttachmentError(
                "pre_instruction_sequence_lookup_failed", None
            ) from exc
        pre = work_plan_attachment_service.resolve_pre_instruction(item)
        if pre:
            mention = invoke_mention_service.prepend_pre_instruction_section(
                mention, text=pre.get("text"), attachment=pre.get("attachment"), locale=locale,
            )
    if audit is not None:
        sources = []
        if hop_source:
            sources.append(hop_source)
        if common_applied:
            sources.append("common_default")
        applied = "\n\n".join(notes)
        length, digest = prompt_digest(applied)
        audit.update({
            "prompt_message_source": "+".join(sources) or "none",
            "prompt_common_default_applied": common_applied,
            "prompt_user_message_length": length,
            "prompt_user_message_sha256": digest,
        })
    return mention


def _sequence_item_by_seq(doc_ref: str, item_seq: int) -> Optional[dict]:
    """Return one sequence-row by item_seq — None means "no such row", nothing else.

    rej_01M338WJ83A3JTZJ finding 1: this used to degrade a DB lookup exception to the same
    None a genuinely absent row returns, so its one caller (the §5 fail-closed pre-instruction
    check in :func:`_inject_hop_notes`) could not distinguish "this row has no pre-instruction"
    from "we could not read the row that might have one" — the former is safe to proceed on,
    the latter is exactly what §5 requires stopping the hop for. Exceptions now propagate; the
    caller is responsible for turning them into a stable fail-closed error.
    """
    seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
    if seq is None:
        return None
    for item in db_wfseq.get_sequence_items(seq["id"]) or []:
        if item.get("item_seq") == item_seq:
            return item
    return None


def resolve_stored_step_note(doc_ref: str, item_seq: int) -> Optional[str]:
    """Return one normalized sequence-row note; lookup failures degrade to no note."""
    try:
        seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
        if seq is None:
            return None
        for item in db_wfseq.get_sequence_items(seq["id"]) or []:
            if item.get("item_seq") == item_seq:
                from flowgate.flow.workplan.plan.sequence import normalize_note

                return normalize_note(item.get("note")) or None
    except Exception:  # noqa: BLE001 — prompt enrichment must never stop execution
        logger.warning("stored step note resolution failed for %s", doc_ref, exc_info=True)
    return None


def _resolve_continuation_hop_provider(
    project_id: str,
    doc_ref: str,
    *,
    continuation_instruction_mode: Optional[str] = None,
    continuation_auto_approve_item_seqs: Optional[list] = None,
) -> Optional[str]:
    """Return the doc-type-assigned provider for the worker hop, or the default-chain tier.

    A head only folds to its paired report type when it is server auto-handled — either
    every N/T under ``auto_approved``, or the specific item_seqs selected under ``ai_direct``
. Every other N/T, and TS in either mode, is worker-authored and resolves
    its own head type. Never raises: lookup gaps fall
    through.
    """
    try:
        seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
        if seq is None:
            return None
        head = db_wfseq.get_effective_head(seq["id"])
        if not head:
            return None
        head_type = (head.get("type") or "").upper()
        from flowgate.flow.workflow.decision.service import (
            AUTO_REPORT_MAP,
            has_work_plan_instruction_document,
            is_auto_handled_step,
        )

        fold_to_report = is_auto_handled_step(
            head_type=head_type,
            item_seq=head.get("item_seq"),
            instruction_mode=continuation_instruction_mode,
            auto_approve_item_seqs=continuation_auto_approve_item_seqs,
            source_doc_id=head.get("source_doc_id"),
            has_instruction_document=has_work_plan_instruction_document(head),
        )
        worker_type = AUTO_REPORT_MAP.get(head_type, head_type) if fold_to_report else head_type
        # Preserve the legacy auto-approved preference: report assignment first, raw N/T
        # assignment second. Non-folded heads resolve only their own worker-authored type.
        assigned = ai_settings_service.resolve_doctype_provider(project_id, worker_type)
        if assigned is None and fold_to_report and worker_type != head_type:
            assigned = ai_settings_service.resolve_doctype_provider(project_id, head_type)
        return assigned
    except Exception:  # noqa: BLE001 — a resolution failure must not stall the hop
        logger.warning("continuation hop provider resolution failed for %s", doc_ref,
                       exc_info=True)
        return None


def _paired_report_row(items: list[dict], head: dict) -> Optional[dict]:
    """Return the first paired worker report after an N/T head.

    TSR is server-assembled and never has a provider, so TS intentionally has no provider
    fallback candidate here.
    """
    from flowgate.flow.workflow.decision.service import AUTO_REPORT_MAP

    head_item_seq = head.get("item_seq")
    report_type = AUTO_REPORT_MAP.get((head.get("type") or "").upper())
    if head_item_seq is None or not report_type or report_type == "TSR":
        return None
    return next(
        (
            item
            for item in sorted(items or [], key=lambda i: i.get("item_seq") or 0)
            if (item.get("item_seq") or -1) > head_item_seq
            and (item.get("type") or "").upper() == report_type
        ),
        None,
    )


def _hop_worker_item_seq(
    seq_id: int,
    head: dict,
    *,
    continuation_instruction_mode: Optional[str] = None,
    continuation_auto_approve_item_seqs: Optional[list] = None,
) -> Optional[int]:
    """Return the item_seq of the slot this worker fills.

    A server auto-handled N/T head — every one under ``auto_approved``, or the specific
    item_seqs selected under ``ai_direct`` — folds to the paired NR/TR slot.
    Every other N/T head, and TS in both modes, is an independent worker hop and retains its
    own item_seq. Missing or unknown modes normalize
    to the legacy ``auto_approved`` behavior.
    """
    head_item_seq = head.get("item_seq")
    head_type = (head.get("type") or "").upper()
    from flowgate.flow.workflow.decision.service import (
        AUTO_REPORT_MAP,
        has_work_plan_instruction_document,
        is_auto_handled_step,
    )

    fold_to_report = is_auto_handled_step(
        head_type=head_type,
        item_seq=head_item_seq,
        instruction_mode=continuation_instruction_mode,
        auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        source_doc_id=head.get("source_doc_id"),
        has_instruction_document=has_work_plan_instruction_document(head),
    )
    if not fold_to_report or head_item_seq is None:
        return head_item_seq
    report = _paired_report_row(db_wfseq.get_sequence_items(seq_id) or [], head)
    return report.get("item_seq") if report is not None else head_item_seq


def _hop_worker_rows(
    seq_id: int,
    head: dict,
    *,
    continuation_instruction_mode: Optional[str] = None,
    continuation_auto_approve_item_seqs: Optional[list] = None,
) -> list[dict]:
    """Return provider/note candidates in worker-row then paired-row priority order."""
    worker_item_seq = _hop_worker_item_seq(
        seq_id,
        head,
        continuation_instruction_mode=continuation_instruction_mode,
        continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
    )
    rows = db_wfseq.get_sequence_items(seq_id) or []
    worker = next((row for row in rows if row.get("item_seq") == worker_item_seq), None)
    candidates = [worker] if worker is not None else []
    if head.get("item_seq") != worker_item_seq:
        candidates.append(head)
    else:
        report = _paired_report_row(rows, head)
        if report is not None:
            candidates.append(report)
    return candidates


def continuation_hop_item_seq(
    doc_ref: str,
    *,
    continuation_instruction_mode: Optional[str] = None,
    continuation_auto_approve_item_seqs: Optional[list] = None,
) -> Optional[int]:
    """Resolve the mode-aware sequence slot used by every per-step bundle lookup."""
    try:
        seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
        if seq is None:
            return None
        head = db_wfseq.get_effective_head(seq["id"])
        if not head:
            return None
        return _hop_worker_item_seq(
            seq["id"],
            head,
            continuation_instruction_mode=continuation_instruction_mode,
            continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        )
    except Exception:  # noqa: BLE001 — caller decides whether a missing binding is fatal
        logger.warning("continuation hop item_seq resolution failed for %s", doc_ref,
                       exc_info=True)
        return None


def stored_hop_provider(
    doc_ref: str,
    *,
    continuation_instruction_mode: Optional[str] = None,
    continuation_auto_approve_item_seqs: Optional[list] = None,
) -> tuple[Optional[str], Optional[str], Optional[int]]:
    """Return the provider stored on the worker row, falling back to the head row."""
    try:
        seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
        if seq is None:
            return None, None, None
        head = db_wfseq.get_effective_head(seq["id"])
        if not head:
            return None, None, None
        candidates = _hop_worker_rows(
            seq["id"],
            head,
            continuation_instruction_mode=continuation_instruction_mode,
            continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        )
        for row in candidates:
            if row and row.get("provider_id"):
                return (
                    row.get("provider_id"),
                    row.get("provider_display_name"),
                    row.get("item_seq"),
                )
        return None, None, None
    except Exception:  # noqa: BLE001 — stored preference resolution must never stall a hop
        logger.warning("stored continuation hop provider resolution failed for %s", doc_ref,
                       exc_info=True)
        return None, None, None


def _resolve_continuation_hop_override(
    doc_ref: str,
    overrides: dict,
    chain: list[dict],
    *,
    continuation_instruction_mode: Optional[str] = None,
    continuation_auto_approve_item_seqs: Optional[list] = None,
) -> Optional[str]:
    """Return the explicit provider override for this mode-aware worker item_seq.

    String JSON keys and integer keys are both accepted. Once an entry binds to this hop it
    is an explicit user choice: an unavailable provider or an unresolvable binding fails
    visibly and must never fall through to a stored or project-default provider.

    A `workflow_decide` pre-decision hop has no sequence yet — `continuation_provider_overrides`
    describing later steps arrives ahead of the slots it targets, since the client sends this
    field regardless of `preDecision` state. That is not a binding failure: there is no hop to
    bind to yet, so the override is inapplicable here and simply applies once its slot exists
    on a later hop. Only a sequence that already exists but still fails to resolve an item_seq
    is a genuine binding failure worth failing visibly for.
    """
    if db_wfseq.get_sequence_for_member_doc(doc_ref) is None:
        return None
    item_seq = continuation_hop_item_seq(
        doc_ref,
        continuation_instruction_mode=continuation_instruction_mode,
        continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
    )
    if item_seq is None:
        raise _http_error(
            409, "provider_override_binding_failed",
            "Could not bind per-step provider overrides to the current workflow hop.",
        )
    provider_id = overrides.get(str(item_seq), overrides.get(item_seq))
    if not provider_id:
        return None
    if not any(p.get("id") == provider_id for p in chain):
        raise _http_error(
            422, PROVIDER_UNAVAILABLE_CODE,
            PROVIDER_UNAVAILABLE_MESSAGE,
        )
    return provider_id


def _resolve_continuation_hop_note(
    doc_ref: str,
    overrides: dict,
    *,
    continuation_instruction_mode: Optional[str] = None,
    continuation_auto_approve_item_seqs: Optional[list] = None,
) -> Optional[str]:
    """Return the individual note for the same mode-aware item_seq as the provider override.

    Keeping both resolvers on `_hop_worker_item_seq` preserves the the design constraint that a
    visible row's provider and note always address the same hop. Failures degrade to no note.
    """
    try:
        seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
        if seq is None:
            return None
        head = db_wfseq.get_effective_head(seq["id"])
        if not head:
            return None
        item_seq = _hop_worker_item_seq(
            seq["id"],
            head,
            continuation_instruction_mode=continuation_instruction_mode,
            continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        )
        if item_seq is None:
            return None
        note = overrides.get(str(item_seq), overrides.get(item_seq))
        if not note or not str(note).strip():
            return None
        return str(note).strip()
    except Exception:  # noqa: BLE001 — a resolution failure must not stall the hop
        logger.warning("continuation hop note resolution failed for %s", doc_ref, exc_info=True)
        return None


def _chat_start_seq(action_scope: Optional[str], doc_ref: Optional[str]) -> Optional[int]:
    """conversation head seq at chat run admission; never raises."""
    if action_scope != "chat":
        return None
    from flowgate.interaction.chat.runtime import activity_anchor as chat_activity_anchor_service

    return chat_activity_anchor_service.run_start_seq(doc_ref)


def _chat_start_tree(action_scope: Optional[str], source_root) -> Optional[str]:
    """start-tree snapshot for chat runs only; never raises.

    called from the worker (worker._prepare_chat_start_tree) when no
    chat prepare port is registered -- never from admission any more."""
    if action_scope != "chat":
        return None
    try:
        from flowgate.interaction.chat.runtime import run_changes as chat_run_changes_service

        return chat_run_changes_service.start_snapshot(action_scope, source_root)
    except Exception:
        logger.warning("chat run start-tree snapshot failed", exc_info=True)
        return None
