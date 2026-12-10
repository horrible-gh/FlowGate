"""Run start guards for admission: the prompt-size cap, the handoff-gate abort, the group
worktree guard and the first source sync of a group before its first AI run.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable, Optional
from flowgate.workspace.project.templates import provision as template_provision
from flowgate.delivery.gate.repository import git_integration as db_git
from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.delivery.gate.merge import review as git_service
from flowgate.account.identity.tokens import service as token_service
from flowgate.infra.storage import paths as storage_paths

from flowgate.ai.invoke.engine import review
from flowgate.ai.invoke.engine.runtime import (
    HandoffGate,
    _http_error,
    _runs_lock,
    _svc,
    logger,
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


# F175-3/F175-10: the 409 start_cancelled of a chat press stopped while it is admitted.
START_CANCELLED_MESSAGE = "This AI call was stopped before it started."


def _require_group_worktree(
    project_id: str, module: str, group_id: str, branch: str, locale: Optional[str] = None,
    action_scope: Optional[str] = None, merge_id: Optional[int] = None,
    graph_exec_id: Optional[str] = None, should_stop: Optional[Callable[[], bool]] = None,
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

    F175-10: ``should_stop`` is handed to ensure_worktree; its 'cancelled' (a stop seen once the shared base
    checkout is ready, or before the Group's provision job is started or joined) ends with 409 start_cancelled.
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
    outcome = None
    try:
        outcome = git_service.ensure_worktree(
            project_id, module or "default", group_id, trigger="ai_invoke_retry",
            **({"should_stop": should_stop} if should_stop is not None else {}),
        )
        if outcome == "ok":
            root = storage_paths.resolve_project_src_root(project_id, branch, group_id=group_id)
            if _svc()._is_group_worktree(project_id, group_id, root):
                return
    except Exception:  # noqa: BLE001 — ensure_worktree never raises, but be certain
        logger.warning("ensure_worktree retry failed for group %s", group_id, exc_info=True)
    if outcome == "cancelled":
        raise _http_error(409, "start_cancelled", START_CANCELLED_MESSAGE)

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
    merge_id: Optional[int] = None, should_stop: Optional[Callable[[], bool]] = None,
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
    if should_stop is None:
        result = git_service.ensure_initial_group_source_sync(project_id, module, group_id)
    else:
        result = git_service.ensure_initial_group_source_sync(project_id, module, group_id, should_stop=should_stop)
    if result.get("reason") == "cancelled":
        # F175-10: stopped between the sync's git commands (marker not written, G released).
        raise _http_error(409, "start_cancelled", START_CANCELLED_MESSAGE)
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
