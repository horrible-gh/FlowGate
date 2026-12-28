"""Project-control remote tool — processing pipeline.

Orchestrates the 7-step pipeline for the remote tool API defined by
(message format) and  (storage):

  ① Authentication → 401 unauthorized        (not logged: subject unidentified)
  ② Permission     → 403 forbidden            (logged as denied)
  ③ Path validation → 422 invalid_request     (logged as error)
  ④ Request validity → 422 invalid_request     (logged as error)
  ⑤ Execute operation → 404 / 409 / 413 / 503  (logged per result)
  ⑥ History logging (both success and failure, after authentication passes)
  ⑦ Completion ment (on mutating-op success) → 200 response

adds `patch` (exact old_string/new_string edit), `stat`
(metadata only) and a byte window (`offset`/`length`) on `read`.

The router is thin and delegates everything here. This module owns the the plan
common envelope, the fail-fast error ordering, op-logging timing
, and the completion-ment condition.

Branch resolution note: the operation target is the project
*source root* `src_root(project_name, branch)`. the plan carries no branch in the
request and DB0007's grant has no branch column, so branch is taken from
`project_settings.branch` (default 'main') — the only spec-available source,
matching file_transfer_routes._get_src_root.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from fastapi import HTTPException

from flowgate.ai.source.repository import remote_tool_grants as db_grants
from flowgate.workspace.project.repository import projects as db_projects
from flowgate.infra.storage.paths import src_root
from flowgate.shared import ai_run_ports

# The pipeline is split by responsibility into the ``remote_tool_*`` modules below. Every name this
# module used to define is re-exported here, so ``flowgate.ai.source.tools.remote_tool`` keeps its API.
from flowgate.ai.source.tools.remote_tool_common import (  # noqa: F401
    ERROR_CODE_BY_STATUS,
    OP_SCOPE,
    OPS,
    RESULT_BY_STATUS,
    _GREP_FILE_SKIP_BYTES,
    _JST,
    _MAX_CONFLICT_FILES,
    _MAX_DIFF_BYTES,
    _MAX_LOG_COUNT,
    _MAX_READ_BYTES,
    _MAX_WRITE_BYTES,
    _MUTATING_OPS,
    _OpError,
    _PATH_VALIDATE_SINGLE_FIELD_OPS,
    _SCAN_EXCLUDE_DIRS,
    _SELF_SCOPED_WORK_TYPES,
    _STAT_SAMPLE_BYTES,
    _WORKER_GRANT_PREFIX,
    document_write_ports,
    graph_source_hooks,
)
from flowgate.ai.source.tools.remote_tool_auth import (  # noqa: F401
    _SCOPES_BY_KIND,
    _authenticate,
    _is_worker_grant,
    _reconcile_worker_grant_scopes,
    _scopes_for_worker_token,
    _worker_grant_from_flowgate_token,
    _worker_grant_still_valid,
    _worker_token_for_grant,
    _worker_token_step_type,
    _worker_token_step_type_result,
)
from flowgate.ai.source.tools.remote_tool_validate import (  # noqa: F401
    _ALLOWED_FIELDS,
    _present_path_fields,
    _require_str,
    _safe_target_ref,
    _valid_commit_sha,
    _validate_allowed_fields,
    _validate_encoding,
    _validate_guard_fields,
    _validate_line_selector,
    _validate_max_int,
    _validate_paths,
    _validate_ref,
    _validate_required,
)
from flowgate.ai.source.tools.remote_tool_git import (  # noqa: F401
    _exec_diff,
    _exec_log,
    _exec_merge_preview,
    _exec_resolve_base_dirty,
    _exec_show,
    _merge_base,
    _rev_parse,
)
from flowgate.ai.source.tools.remote_tool_read import (  # noqa: F401
    _contains_only_lf_newline,
    _detect_dominant_eol,
    _exec_read,
    _exec_stat,
    _is_utf8_encoding,
    _leading_continuation_len,
    _slice_by_lines,
    _trim_incomplete_trailing_sequence,
    _utf8_sequence_len,
)
from flowgate.ai.source.tools.remote_tool_write import (  # noqa: F401
    _add_write_report,
    _atomic_write_bytes,
    _exec_patch,
    _exec_write,
    _judge_content,
    _raise_on_base_mismatch,
    _write_changes_nothing,
)
from flowgate.ai.source.tools.remote_tool_delete import (  # noqa: F401
    _clear_readonly_and_retry,
    _delete_file,
    _delete_tree,
    _exec_move,
    _exec_remove,
)
from flowgate.ai.source.tools.remote_tool_scan import (  # noqa: F401
    _exec_glob,
    _exec_grep,
    _is_excluded,
    _iter_files,
)
from flowgate.ai.source.tools.remote_tool_ref import (  # noqa: F401
    _exec_ref_glob,
    _exec_ref_grep,
    _exec_ref_read,
    _exec_ref_stat,
    _git_ref_output,
)
from flowgate.ai.source.tools.remote_tool_envelope import (  # noqa: F401
    _CONTINUATION_MESSAGES,
    _CUSTOM_ERROR_MESSAGES,
    _ERROR_MESSAGES,
    _continuation,
    _envelope,
    _fail_envelope,
    _locale_for_grant,
    _log,
    _log_targets,
    _op_error_message,
)

_logger = logging.getLogger(__name__)


# ── Source-root resolution ────────────────────────────────────────────────────

def _fallback_project_root(grant: dict) -> Optional[Path]:
    """The ordinary project-branch source folder (no worktree), or None (→ 503).

    Branch comes from project_settings.branch (default 'main') — the only
    spec-available source."""
    project_id = grant.get("project")
    row = db_projects.get_by_id(project_id)
    project_name = (row.get("project_name") or "").strip() if row else ""
    if not project_name:
        return None
    settings = db_projects.get_settings(project_id)
    branch = (settings.get("branch") or "main").strip() if settings else "main"
    return src_root(project_name, branch).resolve()


def _read_worktree_expected_reasons(git_service) -> frozenset:
    """SRC_ROOT_* fallback reasons that mean an integrated group's worktree was
    *expected* but could not be resolved.

    The benign reasons are deliberately excluded: SRC_ROOT_NO_GROUP (legacy
    grant with no group context) and SRC_ROOT_INTEGRATION_OFF (project is not
    git-integrated) are ordinary fallback-first outcomes, so a read that lands on
    the base tree for either of them stays silent and untouched.
    """
    return frozenset({
        git_service.SRC_ROOT_NO_STATE,
        git_service.SRC_ROOT_UNREGISTERED,
        git_service.SRC_ROOT_NO_BRANCH,
        git_service.SRC_ROOT_NO_PROJECT_NAME,
        git_service.SRC_ROOT_DIR_MISSING,
        git_service.SRC_ROOT_DIR_BROKEN,
        git_service.SRC_ROOT_ERROR,
    })


def _attempt_source_root(grant: dict, op: str):
    token = _worker_token_for_grant(grant)
    try:
        if op in {"write", "patch", "remove", "move"}:
            # a write / remove of a stopping run's or an inactive attempt's token is refused
            # (409 graph_attempt_inactive, recorded) before its source root is resolved; reads keep their path.
            graph_source_hooks.require_writable(token, "source_" + op)
        if op == "resolve_base_dirty":
            graph_source_hooks.reject_group_source(token, op)
        return graph_source_hooks.source_root(
            token, project_id=grant.get("project"), group_id=grant.get("group_id"))
    except graph_source_hooks.GraphSourceError as exc:
        raise _OpError(409, details={"code": exc.code, **exc.details}, message=exc.message) from exc


def _resolve_src_root(grant: dict, op: str = "read") -> Optional[Path]:
    """Resolve the project source root for the grant, or None (→ 503).

    A resolve-conflict worker is bound to the root of its original merge
    session.  The grant does not duplicate that context: it is recovered from
    the backing worker token so legacy and ordinary grants retain the existing
    group-worktree/fallback behaviour.

    a grant that carries a group_id is routed to that group's git worktree
    when the project is git-integrated and the worktree is registered (the earlier implementation
    §2.2). Everything else — no group on the grant (legacy rows), no config,
    disabled integration, missing worktree — falls back to the ordinary
    project-branch folder exactly as before (fallback-first principle). Used by
    read/grep/glob; write/remove use _resolve_root_for_mutation (0205 L §2.3).

    the read path used to return the base tree with no
    self-heal and no trace, so a worker that read source in the window before its
    group worktree was provisioned (the first-group timing gap, the review)
    silently read `main` and began editing on top of that state — the very
    "it keeps working on the main branch" symptom of the regression. Reads must NEVER be blocked (that
    would break legacy and non-integrated access), but when an integrated group
    falls back for a reason that means the worktree was *expected*, we now mirror
    the write gate: one synchronous ensure_worktree self-heal retry, and if it is
    still unresolved a warning is logged so this is no longer the one traceless
    fallback path. Benign fallbacks (legacy grant / integration off) stay silent.
    """
    attempt_root = _attempt_source_root(grant, op)
    if attempt_root is not None:
        return attempt_root
    project_id = grant.get("project")
    group_id = grant.get("group_id")
    token_rec = _worker_token_for_grant(grant)
    merge_id = token_rec.get("merge_id") if token_rec else None
    if token_rec and token_rec.get("action_scope") == "resolve_conflict" and merge_id:
        try:
            from flowgate.delivery.gate.merge import review as git_service
            # a branch merge's token has no group — its root is the attempt's
            # managed workspace, addressed by project.
            owner_group, owner_project = git_service.merge_session_owner_args(
                merge_id, str(token_rec.get("group_id") or group_id),
            )
            if owner_project:
                if owner_project != (token_rec.get("project") or project_id):
                    raise ValueError("resolve token project does not own this merge")
                return git_service.resolve_conflict_src_root(None, int(merge_id), project_id=owner_project)
            return git_service.resolve_conflict_src_root(str(token_rec.get("group_id") or group_id), int(merge_id))
        except Exception as exc:
            raise _OpError(404, details={"reason": "conflict_session_not_found"}) from exc
    if not group_id:
        # resolve_base_dirty deliberately has no group; its source tools depend on
        # this project-root fallback as well as legacy pre-group tokens.
        return _fallback_project_root(grant)   # legacy grant — silent fallback
    try:
        from flowgate.delivery.gate.merge import review as git_service  # lazy — import cycle

        wt, reason = git_service.effective_src_root_ex(project_id, group_id)
        if wt is not None:
            return wt
        if reason in _read_worktree_expected_reasons(git_service):
            # Provisioning-timing window: one self-heal retry (symmetric with
            # _resolve_root_for_mutation), then re-resolve. ensure_worktree is
            # idempotent and never raises fatally; on failure we keep serving the
            # base tree so the read still succeeds.
            module = grant.get("module") or "default"
            try:
                if git_service.ensure_worktree(
                    project_id, module, group_id, trigger="remote_read_retry"
                ) == "ok":
                    wt = git_service.effective_src_root(project_id, group_id)
                    if wt is not None:
                        return wt
            except Exception:
                pass
            _logger.warning(
                "remote read fell back to base tree for group %s (op=%s, "
                "reason=%s) — worktree expected but unresolved after self-heal; "
                "serving base checkout (read not blocked)",
                group_id, op, reason,
            )
    except Exception:
        pass  # resolution problems must never break the fallback path
    return _fallback_project_root(grant)


def _mutation_block_message(
    op: str, group_id: str, cause: str, blocking_group_id: Optional[str],
    provision_error: Optional[str],
) -> str:
    """Human-readable reason a write/remove was blocked (0205 P scenario 5)."""
    if cause == "merge_conflict_open":
        why = f"unresolved merge of group '{blocking_group_id}'"
    elif cause == "provision_failed":
        why = f"worktree provisioning failed: {provision_error}"
    else:
        why = "worktree missing"
    return (
        f"git worktree unavailable for group '{group_id}' — {op} blocked (cause: {why})"
    )


def _resolve_root_for_mutation(grant: dict, op: str) -> Optional[Path]:
    """Source root for a write/remove, with the silent base fallback REMOVED
    (0205 L §2.3 / P scenario 5).

    A worker whose group worktree is unavailable used to have its edits land in
    the base checkout — outside git management — which is exactly how the 0203
    tangle spread. Now the write is REJECTED (409) with the blocking cause, after
    one synchronous self-heal ensure_worktree retry. Legacy grants (no group_id)
    and non-integrated projects still fall back, unchanged.
    """
    attempt_root = _attempt_source_root(grant, op)
    if attempt_root is not None:
        return attempt_root
    project_id = grant.get("project")
    group_id = grant.get("group_id")
    if not group_id:
        # resolve_base_dirty deliberately has no group; mutation routing depends on
        # this project-root fallback as well as legacy pre-group tokens.
        return _fallback_project_root(grant)   # legacy grant — unchanged

    from flowgate.delivery.gate.merge import review as git_service  # lazy — import cycle
    from flowgate.delivery.gate.repository import git_integration as db_git

    try:
        claim = git_service.get_branch_merge_group_claim(group_id)
    except Exception as exc:
        raise _OpError(
            500,
            details={"group_id": group_id, "cause": "branch_merge_claim_query_failed", "error": str(exc)},
            message=f"failed to query branch merge claim for group '{group_id}': {exc}",
        ) from exc
    if claim is not None:
        if not (grant and grant.get("action_scope") == "resolve_conflict" and str(grant.get("merge_id")) == str(claim.get("merge_id"))):
            raise _OpError(
                409,
                details={
                    "group_id": group_id, "cause": "branch_merge_claim_active",
                    "claim": claim,
                },
                message=f"git worktree for group '{group_id}' has an active branch merge claim — mutation blocked",
            )

    wt = git_service.effective_src_root(project_id, group_id)
    if wt is not None:
        return wt

    cfg = db_git.get_config(project_id)
    if cfg is None or not cfg.get("enabled"):
        return _fallback_project_root(grant)   # non-integrated project — unchanged

    # Self-heal: one synchronous ensure_worktree retry (WRITE_GATE_PROVISION_RETRY=1).
    module = grant.get("module") or "default"
    try:
        if git_service.ensure_worktree(
            project_id, module, group_id, trigger="remote_write_retry"
        ) == "ok":
            wt = git_service.effective_src_root(project_id, group_id)
            if wt is not None:
                return wt
    except Exception:
        pass

    # Still unavailable — reject with the cause (priority: open session, then a
    # recorded provisioning failure, else a bare missing worktree).
    session = git_service.open_merge_session_of_project(project_id)
    state = db_git.get_state(group_id)
    provision_error = state.get("provision_error") if state else None
    if session is not None:
        cause, blocking = "merge_conflict_open", session.get("group_id")
    elif provision_error:
        cause, blocking = "provision_failed", None
    else:
        cause, blocking = "worktree_missing", None
    raise _OpError(
        409,
        details={
            "group_id": group_id, "cause": cause,
            "blocking_group_id": blocking, "provision_error": provision_error,
        },
        message=_mutation_block_message(op, group_id, cause, blocking, provision_error),
    )



# ── ⑤ Execution ───────────────────────────────────────────────────────────────

def _execute(op: str, body: dict, root: Path, grant: Optional[dict] = None) -> tuple[dict, Optional[int]]:
    """Run the operation. Returns (response_extra_fields, bytes_processed)."""
    if body.get("ref") is not None:
        committed = {"read": _exec_ref_read, "grep": _exec_ref_grep, "glob": _exec_ref_glob, "stat": _exec_ref_stat}
        if op in committed:
            return committed[op](body, root)
    if op == "read":
        return _exec_read(body, root)
    if op == "diff":
        return _exec_diff(body, root)
    if op == "log":
        return _exec_log(body, root)
    if op == "show":
        return _exec_show(body, root)
    if op == "merge_preview":
        return _exec_merge_preview(body, root)
    if op == "write":
        return _exec_write(body, root)
    if op == "move":
        return _exec_move(body, root)
    if op == "remove":
        return _exec_remove(body, root)
    if op == "grep":
        return _exec_grep(body, root)
    if op == "glob":
        return _exec_glob(body, root)
    if op == "patch":
        return _exec_patch(body, root)
    if op == "stat":
        return _exec_stat(body, root)
    if op == "resolve_base_dirty":
        return _exec_resolve_base_dirty(body, grant or {})
    raise _OpError(422)  # unreachable (op validated earlier)


_RUN_LEDGER_OPS = frozenset({"write", "patch", "move", "remove"})


def _execute_recorded(op: str, body: dict, root: Path, grant: Optional[dict],
                      token: Optional[dict]) -> tuple[dict, Optional[int]]:
    """:func:`_execute`, with a source mutation noted for the run that made it.

    A chat run's "run change" lists only the writes made with that run's own token
    (``run_source_ledger``), never what other runs changed in the shared worktree.
    """
    if op not in _RUN_LEDGER_OPS:
        return _execute(op, body, root, grant)
    from flowgate.ai.invoke import run_source_ledger

    if not run_source_ledger.active():
        return _execute(op, body, root, grant)
    paths = [body.get("source_path"), body.get("target_path")] if op == "move" else [body.get("path")]
    with run_source_ledger.recording(token, root, paths):
        return _execute(op, body, root, grant)


def _default_target_ref(grant: dict, root: Path) -> str:
    """an omitted ``target_ref``
    compares against the token group's work base -- the same start point
    update-from-base and new worktrees use -- not a hard-coded ``origin/main``.
    A project-level token keeps the project base meaning.  ``origin/main`` remains
    only as the last resort for a non-Git context."""
    from flowgate.delivery.gate.merge import review as git_service
    try:
        project_id = grant.get("project")
        group_id = grant.get("group_id")
        ref = None
        if project_id and group_id:
            ref = git_service.resolve_group_work_base_ref(project_id, group_id)
        if not ref and project_id:
            cfg = git_service.db_git.get_config(project_id)
            if cfg and cfg.get("enabled"):
                ref = (cfg.get("base_branch") or "main").strip() or "main"
        if ref:
            candidate = git_service._worktree_start_point(root, ref)
            if _safe_target_ref(candidate):
                return candidate
    except Exception:
        logging.getLogger(__name__).warning("default target_ref resolution failed", exc_info=True)
    return "origin/main"


# ── Pipeline entry ─────────────────────────────────────────────────────────────

def handle(operation: str, raw_token: Optional[str], body: Optional[dict]) -> tuple[int, dict]:
    """Run the full pipeline. Returns (http_status, response_envelope).

    Fail-fast order: 401 ▶ 403 ▶ 422 ▶ 404 ▶ 409 ▶ 413 ▶ 503.
    """
    op = operation
    body = body if isinstance(body, dict) else {}

    grant = _authenticate(raw_token)
    if grant is None:
        return 401, _fail_envelope(op, 401)

    locale = _locale_for_grant(grant)
    if op not in OP_SCOPE:
        return 422, _fail_envelope(op, 422, locale)

    log_path, log_pattern = _log_targets(op, body)
    unchanged = False
    try:
        # A document-only attempt always reports the source boundary, even for
        # document kinds without CRUD scopes. This grants no additional scope.
        attempt_root = _attempt_source_root(grant, op)
        if OP_SCOPE[op] not in db_grants.get_scopes(grant["grant_id"]):
            raise _OpError(403)
        _validate_paths(op, body)
        _validate_allowed_fields(op, body)
        _validate_required(op, body)

        if attempt_root is not None:
            root = attempt_root
        elif op in _MUTATING_OPS:
            # Always run the existing resolver first. It owns the long-standing
            # branch-merge claim, worktree self-heal and non-Git base fallback contracts.
            root = _resolve_root_for_mutation(grant, op)
        else:
            root = _resolve_src_root(grant, op)
        if root is None:
            raise _OpError(503)
        if op in {"diff", "log", "merge_preview"} and "target_ref" not in body:
            body = {**body, "target_ref": _default_target_ref(grant, root)}

        attempt_token = _worker_token_for_grant(grant)
        attempt_bound = graph_source_hooks.binding(attempt_token)
        refusal = (ai_run_ports.chat_edge_source_refusal(attempt_token)
                   if op in {"write", "patch", "remove", "move"} else None)
        if refusal is not None:
            _log(grant, op, log_path, log_pattern, status=refusal["status"])
            return refusal["status"], _envelope(False, op, error={
                "code": refusal["code"], "message": refusal["message"],
                "details": {"missing_steps": refusal["missing_steps"]}})
        if op == "write" and attempt_token and attempt_token.get("action_scope") == "chat":
            unchanged = _write_changes_nothing(body, root)
        guarded_group_mutation = (
            op in {"write", "patch", "remove", "move"} and bool(grant.get("group_id"))
        )
        if op in {"write", "patch", "remove", "move"} and attempt_bound:
            with graph_source_hooks.mutation(attempt_token) as attempt_root:
                extra, nbytes = _execute_recorded(op, body, attempt_root, grant, attempt_token)
        elif guarded_group_mutation:
            # TR2 ownership exists only for Git-managed group worktrees. A non-integrated
            # project with a group_id intentionally keeps the pre-0641 base fallback path.
            from flowgate.delivery.gate.repository import git_integration as db_git
            cfg = db_git.get_config(grant["project"])
            git_group_worktree = bool(cfg and cfg.get("enabled"))

            if git_group_worktree:
                from flowgate.delivery.report.tr2 import file_policy as tr2_policy
                recursive = op == "remove" and body.get("recursive", False) is True
                try:
                    with tr2_policy.general_source_mutation(
                        grant["project"],
                        grant["group_id"],
                        exact_paths=(
                            [body["source_path"], body["target_path"]] if op == "move"
                            else [] if recursive else [body["path"]]
                        ),
                        recursive_paths=[body["path"]] if recursive else [],
                        allow_missing_leaf=True,
                    ) as mutation:
                        # Re-run the legacy mutation resolver while holding the Group
                        # lock and require it to identify the same live worktree.
                        locked_root = _resolve_root_for_mutation(grant, op)
                        if Path(locked_root).resolve() != mutation.root:
                            raise _OpError(
                                409,
                                details={
                                    "reason": "worktree_changed",
                                    "group_id": grant["group_id"],
                                },
                            )
                        extra, nbytes = _execute_recorded(op, body, mutation.root, grant, attempt_token)
                except tr2_policy.Tr2FilePolicyError as exc:
                    status = 409 if exc.code in {
                        tr2_policy.TR2_MANAGED_FILE,
                        tr2_policy.SOURCE_MUTATION_BUSY,
                        tr2_policy.SOURCE_WORKTREE_UNAVAILABLE,
                    } else 422
                    raise _OpError(
                        status,
                        details=exc.details,
                        message=(
                            "TR2-managed source paths can only be changed through TR2"
                            if exc.code == tr2_policy.TR2_MANAGED_FILE
                            else "source mutation path is not allowed"
                        ),
                    ) from exc
            else:
                # Important compatibility branch: group_id alone never opts a non-Git
                # project into TR2 ownership semantics.
                extra, nbytes = _execute_recorded(op, body, root, grant, attempt_token)
        else:
            extra, nbytes = _execute_recorded(op, body, root, grant, attempt_token)
    except graph_source_hooks.GraphSourceError as exc:
        _log(grant, op, log_path, log_pattern, status=409)
        return 409, _envelope(False, op, error={"code": exc.code, "message": exc.message, "details": exc.details})
    except _OpError as exc:
        _log(grant, op, log_path, log_pattern, status=exc.status)
        if exc.details is not None or exc.message is not None:
            policy_code = (exc.details or {}).get("code")
            if policy_code in {"TR2_MANAGED_FILE", "SOURCE_PATH_ALIAS_NOT_ALLOWED",
                               "graph_git_required", "graph_worktree_unavailable",
                               "graph_attempt_source_unsupported"}:
                code = policy_code
            else:
                code = ERROR_CODE_BY_STATUS[exc.status]
            error = {
                "code": code,
                "message": _op_error_message(exc, locale),
            }
            if exc.details is not None:
                error["details"] = exc.details
            return exc.status, _envelope(False, op, error=error)
        return exc.status, _fail_envelope(op, exc.status, locale)
    except HTTPException as exc:
        if exc.status_code == 409 and exc.detail == "card_document_edit_required":
            _log(grant, op, log_path, log_pattern, status=409)
            return 409, _envelope(False, op, error={
                "code": "card_document_edit_required",
                "message": "Use the card document revision endpoint to edit this body.",
            })
        status = exc.status_code if exc.status_code in ERROR_CODE_BY_STATUS else 503
        _log(grant, op, log_path, log_pattern, status=status)
        return status, _fail_envelope(op, status, locale)
    except OSError:
        _log(grant, op, log_path, log_pattern, status=503)
        return 503, _fail_envelope(op, 503, locale)
    except Exception:
        _log(grant, op, log_path, log_pattern, status=503)
        return 503, _fail_envelope(op, 503, locale)

    if op in _RUN_LEDGER_OPS and not unchanged:
        ai_run_ports.chat_edge_source_changed(attempt_token)
    _log(grant, op, log_path, log_pattern, status=200, bytes_processed=nbytes)
    if op in _MUTATING_OPS:
        _emit_explorer_refresh(grant, op)
    continuation = _continuation(grant, locale) if op in _MUTATING_OPS else None
    return 200, _envelope(True, op, extra=extra, continuation=continuation)

def _emit_explorer_refresh(grant: dict, op: str) -> None:
    """Best-effort file_explorer_refresh broadcast after a worker source mutation
    (2-d). Scoped to the worker's project (and group when known) so
    the operator's explorer re-fetches the tree / change list / dirty markers."""
    try:
        from flowgate.infra.events.publisher import (
            FlowEvent,
            broadcast_event_threadsafe,
        )
        from flowgate.infra.events.event_types import EventType

        broadcast_event_threadsafe(FlowEvent(
            event_type=EventType.FILE_EXPLORER_REFRESH,
            payload={"operation": op, "source": "remote_worker"},
            audience="*",
            project=grant.get("project"),
            group_id=grant.get("group_id"),
            doc_id=None,
        ))
    except Exception:
        pass
