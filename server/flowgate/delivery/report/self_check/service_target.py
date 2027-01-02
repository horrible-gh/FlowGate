"""Where a Self-check run executes and how a request is admitted: the TR document and draft
targets, the Graph attempt worktree, availability, the request checks, start / admission,
and the reads of a TR's or a draft owner's runs.

Every import of a higher layer (``workspace``, and the lazy ``ai`` / ``flow`` ones) of the
Self-check service is here, in this one module.

Split out of ``service.py``, which imports every name here back, so
``flowgate.delivery.report.self_check.service`` still exports them. This module must not
import ``service``.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from flowgate.workspace.document.repository import documents as db_documents
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.workspace.project.repository import projects as db_projects
from flowgate.delivery.report.repository import tr_self_check_runs as db_runs
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.report.self_check import progress as progress
from flowgate.delivery.report.self_check import policy as policy
from flowgate.delivery.report.self_check.service_view import SelfCheckError, _emit, _with_baseline, public
from flowgate.shared import locale as request_locale

# The logger of ``service.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.report.self_check.service")


_HOST_PATH = os.environ.get("PATH", "")


def _document(doc_id: str) -> dict:
    doc = db_documents.get_by_id(doc_id)
    if not doc or str(doc.get("type_code") or "").upper() != "TR":
        raise SelfCheckError(404, "selfcheck_document_unavailable")
    group = db_groups.get_by_id(doc["group_id"])
    if not group or group.get("deleted_at") or str(group.get("status") or "").upper() == "DISPOSED":
        raise SelfCheckError(409, "selfcheck_worktree_unavailable")
    return doc


def draft_target(token: dict) -> dict:
    """Admit a TR(new) worker token as the owner of pre-registration runs.

    The TR row does not exist yet, so the owner is the live token itself. The scope name
    alone is not enough: the token's sequence document must sit in the token's own
    project/group and its workflow head must be a pending TR -- the same head lookup that
    decides the token's source tools and help (remote_tool_service). Returns the target
    dict ``_start`` and ``_worktree`` take.

    a Graph attempt token is admitted the same way; where its run executes is
    added by ``_start`` (``_attempt_target``, under the Stop gate), so reading or cancelling
    its own runs does not depend on the attempt still being writable.
    """
    from flowgate.ai.source.tools import remote_tool as remote_tool_service  # lazy -- import cycle

    token_id, doc_ref = token.get("token_id"), token.get("doc_ref")
    project_id, group_id = token.get("project"), token.get("group_id")
    if token.get("action_scope") != "new" or not (token_id and doc_ref and project_id and group_id):
        raise SelfCheckError(403, "selfcheck_forbidden")
    doc = db_documents.get_by_id(doc_ref)
    if not doc or doc.get("project_id") != project_id or doc.get("group_id") != group_id:
        raise SelfCheckError(403, "selfcheck_forbidden")
    step_type, lookup_failed = remote_tool_service._worker_token_step_type_result(token)
    if lookup_failed or str(step_type or "").upper() != "TR":
        raise SelfCheckError(403, "selfcheck_forbidden")
    group = db_groups.get_by_id(group_id)
    if not group or group.get("deleted_at") or str(group.get("status") or "").upper() == "DISPOSED":
        raise SelfCheckError(409, "selfcheck_worktree_unavailable")
    return {"project_id": project_id, "group_id": group_id, "tr_doc_id": None,
            "owner_token_id": token_id, "draft_doc_ref": doc_ref}


def _attempt_target(token: dict | None, project_id: str, group_id: str) -> dict:
    """the Graph attempt fields of a run target.

    ``{}`` for an unmapped v0.1 token, whose run keeps the group worktree. A token mapped to
    a Graph attempt runs in that attempt's tree, resolved by the T-A helper
    ``graph_source_hooks.attempt_scope`` (active attempt, worktree mode, owner marker,
    ``marker.input_commit == row.input_commit``). A stopping run or an inactive attempt is
    refused first (``require_writable``, 409 ``graph_attempt_inactive``); an attempt whose
    tree cannot be resolved is 409 ``graph_worktree_unavailable`` with its reason. The group
    worktree is never used in its place.

    Called by ``_start`` inside its ``write_session``: the judgement's shared hold of the Stop
    gate is kept until the run's spawn is over (see ``_start``)."""
    from flowgate.flow.graph.ports import graph_source_hooks
    try:
        bound = graph_source_hooks.binding(token)
    except Exception as exc:
        # A failed mapping lookup does not prove a v0.1 token: refuse, never fall back.
        _log.warning("selfcheck: Graph attempt mapping lookup failed", exc_info=True)
        raise SelfCheckError(409, "selfcheck_worktree_unavailable",
                             details={"reason": "binding_lookup_failed"}) from exc
    if not bound:
        return {}
    try:
        graph_source_hooks.require_writable(token, "self_check")
        scope = graph_source_hooks.attempt_scope(token, project_id=project_id, group_id=group_id)
    except graph_source_hooks.GraphSourceError as exc:
        raise SelfCheckError(409, exc.code, exc.message, details=dict(exc.details)) from exc
    return {"attempt_id": scope["attempt_id"], "input_commit": scope["input_commit"],
            "attempt_token": token}


def _attempt_worktree(target: dict) -> Path:
    """The attempt tree of an attempt target, resolved again (after the Group lock) by the
    same helper. Any failure, or an attempt / input that is no longer the admitted one, is
    ``selfcheck_worktree_unavailable`` -- no group fallback."""
    from flowgate.flow.graph.ports import graph_source_hooks
    details = {"attempt_id": target["attempt_id"]}
    try:
        scope = graph_source_hooks.attempt_scope(target["attempt_token"], project_id=target["project_id"],
                                                 group_id=target["group_id"])
    except graph_source_hooks.GraphSourceError as exc:
        raise SelfCheckError(409, "selfcheck_worktree_unavailable",
                             details={**details, "reason": exc.details.get("reason") or exc.code}) from exc
    if not scope or (scope["attempt_id"], scope["input_commit"]) != (target["attempt_id"], target["input_commit"]):
        raise SelfCheckError(409, "selfcheck_worktree_unavailable", details={**details, "reason": "attempt_changed"})
    try:
        path = Path(scope["root"]).resolve(strict=True)
        if not path.is_dir():
            raise OSError("not a directory")
        return path
    except OSError as exc:
        raise SelfCheckError(409, "selfcheck_worktree_unavailable",
                             details={**details, "reason": "worktree_missing"}) from exc


def _worktree(doc: dict) -> Path:
    if doc.get("attempt_id"):
        return _attempt_worktree(doc)
    root, reason = git_service.effective_src_root_ex(doc["project_id"], doc["group_id"])
    if reason != "worktree" or not root:
        raise SelfCheckError(409, "selfcheck_worktree_unavailable")
    try:
        path = Path(root).resolve(strict=True)
        if not path.is_dir():
            raise OSError("not a directory")
        return path
    except OSError as exc:
        raise SelfCheckError(409, "selfcheck_worktree_unavailable") from exc


def available(doc_id: str) -> bool:
    try:
        doc = _document(doc_id)
        if not db_projects.tr_self_check_enabled(doc["project_id"]):
            return False
        _worktree(doc)
        return True
    except Exception:
        return False


def availability(doc_id: str) -> str:
    """Structured admission for a TR edit worker; ``available`` hides the reason, this keeps it.

    Returns one of: available, managed_worktree_missing, self_check_disabled,
    self_check_unavailable, recovery_incomplete.
    """
    try:
        doc = db_documents.get_by_id(doc_id)
        if not doc or str(doc.get("type_code") or "").upper() != "TR":
            return "self_check_unavailable"
        if not db_projects.tr_self_check_enabled(doc["project_id"]):
            return "self_check_disabled"
        try:
            _document(doc_id)
            _worktree(doc)
        except SelfCheckError:
            return "managed_worktree_missing"
        if db_runs.has_group_recovery_incomplete(doc["project_id"], doc["group_id"]):
            return "recovery_incomplete"
        return "available"
    except Exception:
        return "self_check_unavailable"


def is_canonical_run(run: dict) -> bool:
    """True for a TR edit run: Self-check is its only test/verification execution path."""
    if not run or run.get("action_scope") != "edit" or not run.get("doc_ref"):
        return False
    try:
        doc = db_documents.get_by_id(run["doc_ref"])
    except Exception:
        return False
    return bool(doc) and str(doc.get("type_code") or doc.get("type") or "").upper() == "TR"


#: The request fields (help_catalog.SELF_CHECK_REQUEST_FIELDS describes the same set).
#: ``parallel_share`` -- the processors (workers) the run wishes to use, default 1.
REQUEST_FIELDS = frozenset({"program", "args", "cwd", "timeout_seconds", "parallel_share"})


def _validate_request(request: dict) -> tuple[str, list[str], str, int]:
    if not isinstance(request, dict) or set(request) - REQUEST_FIELDS:
        raise SelfCheckError(422, "selfcheck_invalid_request")
    program = request.get("program")
    args = request.get("args", [])
    cwd = request.get("cwd", ".")
    timeout = request.get("timeout_seconds", 300)
    if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout < 1:
        raise SelfCheckError(422, "selfcheck_invalid_timeout")
    try:
        policy.validate_program(program)
        policy.validate_args(program, args)
    except policy.PolicyError as exc:
        raise SelfCheckError(422, exc.code) from exc
    return program, args, cwd, timeout


def _requested_share(request: dict) -> int:
    """the request's ``parallel_share`` (default 1). The same for every program."""
    try:
        return policy.validate_share(request.get("parallel_share"))
    except policy.PolicyError as exc:
        raise SelfCheckError(422, "selfcheck_invalid_share") from exc


def start(doc_id: str, request: dict, requested_by: str | None = None, token: dict | None = None) -> dict:
    """``token``: the caller's verified token -- a Graph attempt token's run executes
    in its attempt tree; without one, or for an unmapped token, the group worktree."""
    doc = _document(doc_id)
    target = {"project_id": doc["project_id"], "group_id": doc["group_id"], "tr_doc_id": doc_id,
              "caller_token": token}
    return _start(target, request, requested_by)


def start_draft(token: dict, request: dict) -> dict:
    """Run Self-check for a TR that is not registered yet; the TR(new) token owns the run."""
    target = {**draft_target(token), "caller_token": token}
    return _start(target, request, token.get("issued_to"))


def _start(target: dict, request: dict, requested_by: str | None) -> dict:
    """One admission path for TR-bound and draft runs (same policy and worktree; 0053 1-B: the
    request is queued, no G lock).

    a Graph attempt token's run (``_attempt_target``) is taken from its attempt tree.
    Its writability (``require_writable``) is judged under the Stop gate's shared hold inside a
    ``write_session``, and that hold is kept while the snapshot is taken and the queued row is
    stored (0053 1-B: no G, no attempt W, no spawn here). A Stop's ``stopping`` or the runtime's
    invalidation of the attempt (both take the gate exclusively) therefore commits either before
    the judgement, which refuses with nothing created, or after the request is queued (the
    Stop's scope close then cancels it: ``owned_cancel_runs`` includes queued runs). The token
    judged is the caller's (``caller_token``, set by ``start`` / ``start_draft``); a target that
    already carries an attempt is judged again with its token."""
    from flowgate.flow.graph.ports import graph_source_hooks
    token = target.get("caller_token") or target.get("attempt_token")
    with graph_source_hooks.write_session():
        judged = _attempt_target(token, target["project_id"], target["group_id"])
        if target.get("attempt_id") and judged.get("attempt_id") != target["attempt_id"]:
            raise SelfCheckError(409, "selfcheck_worktree_unavailable",
                                 details={"attempt_id": target["attempt_id"], "reason": "attempt_changed"})
        try:
            owner = progress.admission_owner(token, target["project_id"], target["group_id"])
            return _admit({**target, **judged, "progress_owner": owner}, request, requested_by)
        except db_runs.ProgressOwnerClosedError as exc:
            raise SelfCheckError(409, "selfcheck_owner_scope_closed") from exc


def _admit(target: dict, request: dict, requested_by: str | None) -> dict:
    """``_start`` past the attempt judgement (0053 1-B): queue the request and return at once.

    The request is checked as before (enabled, request contract, share, managed worktree,
    program resolution, cwd), then ``tr_self_check_queue.enqueue`` takes the worktree snapshot
    (uncommitted changes included), stores the ``queued`` row and wakes a queue worker. No Group
    lock (G) or attempt W is taken: the run executes in its snapshot. There is no "one run per
    Group" refusal and no host-capacity refusal -- the request waits in the queue. A Graph
    attempt's snapshot is taken inside ``_start``'s ``write_session``, so it is never taken from
    an attempt that is already stopping."""
    from flowgate.delivery.report.self_check import queue as queue
    project_id = target["project_id"]
    if not db_projects.tr_self_check_enabled(project_id):
        raise SelfCheckError(403, "selfcheck_disabled")
    program, args, relative_cwd, timeout = _validate_request(request)
    from flowgate.delivery.report.self_check import quota as quota
    limits = quota.resolve(target.get("caller_token") or target.get("attempt_token"), target)
    if quota.allowance(limits, request_locale.current_locale())["remaining"] == 0:
        raise SelfCheckError(409, "selfcheck_quota_exhausted")
    target = {**target, "verify_limits": limits}
    timeout = min(request.get("timeout_seconds", limits["run_timeout_sec"]), limits["run_timeout_sec"])
    share = _requested_share(request)
    root = _worktree(target)
    path_value, _ = policy.controlled_path(root, _HOST_PATH)
    try:
        command = policy.resolve_command(program, args, root, path_value)
        policy.validate_cwd(root, relative_cwd)
    except policy.PolicyError as exc:
        raise SelfCheckError(422, exc.code) from exc
    try:
        row = queue.enqueue(target, program=program, args=args, relative_cwd=relative_cwd,
                            timeout=timeout, share=share, command=command, path_value=path_value,
                            root=root, requested_by=requested_by)
    except db_runs.SelfCheckQuotaExhausted as exc:
        raise SelfCheckError(409, exc.code) from exc
    except db_runs.DraftOwnerClosedError as exc:
        # The TR registered (or the token was revoked) after draft_target admitted it.
        raise SelfCheckError(403, "selfcheck_forbidden", "draft owner token is no longer open") from exc
    result = public(row)
    result["queue"] = {"position": db_runs.queue_position(row["self_check_run_id"]),
                       "card_key": row.get("queue_key")}
    return result


def read(doc_id: str, run_id: str, baseline_run_id: str | None = None) -> dict:
    _document(doc_id)
    row = db_runs.get_run_for_doc(run_id, doc_id)
    if row is None:
        raise SelfCheckError(404, "selfcheck_run_not_found")
    return _with_baseline(row, baseline_run_id)


def list_runs(doc_id: str, limit: int = 20) -> list[dict]:
    _document(doc_id)
    return [public(row) for row in db_runs.list_by_doc(doc_id, limit=min(max(1, limit), 100))]


def read_draft(token: dict, run_id: str, baseline_run_id: str | None = None) -> dict:
    target = draft_target(token)
    row = db_runs.get_run_for_owner(run_id, target["owner_token_id"])
    if row is None:
        raise SelfCheckError(404, "selfcheck_run_not_found")
    return _with_baseline(row, baseline_run_id)


def list_draft_runs(token: dict, limit: int = 20) -> list[dict]:
    target = draft_target(token)
    return [public(row) for row in db_runs.list_by_owner(target["owner_token_id"], limit=min(max(1, limit), 100))]


def list_group_draft_runs(group_id: str, limit: int = 20) -> tuple[str, list[dict]]:
    """``(project_id, runs)``: a group's unlinked draft runs, for a console user."""
    group = db_groups.get_by_id(group_id)
    if not group:
        raise SelfCheckError(404, "selfcheck_draft_group_not_found")
    project_id = group["project_id"]
    rows = db_runs.list_drafts_by_group(project_id, group_id, limit=min(max(1, limit), 100))
    return project_id, [public(row) for row in rows]


def group_project(group_id: str) -> str:
    group = db_groups.get_by_id(group_id)
    if not group:
        raise SelfCheckError(404, "selfcheck_draft_group_not_found")
    return group["project_id"]


def link_draft_runs(token: dict, tr_doc_id: str | None) -> int:
    """Attach a TR(new) token's draft runs to the TR that token just registered.

    Called from token consumption, the one point every registration path (inbox new, the
    API provider's register_document) passes with the created doc id. Anything that is not
    a TR of the token's own project/group links nothing. Returns the number of linked runs.
    """
    token_id = token.get("token_id")
    if token.get("action_scope") != "new" or not token_id or not tr_doc_id:
        return 0
    doc = db_documents.get_by_id(tr_doc_id)
    if (not doc or str(doc.get("type_code") or "").upper() != "TR"
            or doc.get("project_id") != token.get("project") or doc.get("group_id") != token.get("group_id")):
        return 0
    linked = db_runs.link_owner_runs(token_id, tr_doc_id, doc["project_id"], doc["group_id"])
    if linked:
        for row in db_runs.list_by_doc(tr_doc_id, limit=100):
            if row.get("owner_token_id") == token_id:
                _emit(row)
    return linked
