"""Git integration API: group merge conflict session, review gate and write-plan routes.

Split out of git_routes; the route paths and registration order are unchanged.
"""
from __future__ import annotations

from typing import Optional

from fastapi import Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.delivery.gate.merge import review as git_service
from flowgate.account.identity.tokens import service as token_service
from flowgate.delivery.report.commit import commit as tr_commit_service
from flowgate.delivery.gate.merge.review import GitServiceError

from flowgate.delivery.gate.git_routes_common import (
    _UUID_RE,
    _check_group_permission,
    _error_response,
    _guard,
    router,
    template_provision,
    verify_bearer,
)


# ── Conflict session ──────────────────────────────────────────────

@router.get("/groups/{group_id}/git/merge/{merge_id}/conflicts")
def get_merge_conflicts(group_id: str, merge_id: int, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.read")
    if denied:
        return denied
    try:
        return git_service.list_conflicts(group_id, merge_id)
    except GitServiceError as exc:
        return _guard(exc)


class ResolveSupersede(BaseModel):
    # : the resolver's explicit "the kept side already carries the
    # other side's changes" declaration. Checked (and recorded) by resolve_conflicts;
    # `side`/`reason` stay plain strings so a bad value comes back as that service's
    # 422 conflict_supersede_invalid instead of a generic validation error.
    model_config = ConfigDict(extra="forbid")

    side: str
    reason: str


class ResolveChunk(BaseModel):
    # one chunk's resolution -- the lines that replace marker block `chunk`
    # (1-based, file order, as the conflict mention numbers them). resolve_conflicts
    # assembles the file from these and validates it like a whole-file `content`.
    model_config = ConfigDict(extra="forbid")

    chunk: int
    content: str


class ResolveCompanion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str
    content: str


class ResolveFile(BaseModel):
    path: str
    # Exactly one of `content` (the whole resolved file) and `chunks` (every chunk of
    # the file, resolved) -- resolve_conflicts enforces the pairing with a 422.
    content: Optional[str] = None
    chunks: Optional[list[ResolveChunk]] = None
    # Must stay a declared field: ResolveFile is not extra="forbid", so an undeclared
    # `supersede` would be dropped silently before reaching resolve_conflicts.
    supersede: Optional[ResolveSupersede] = None
    companion_files: Optional[list[ResolveCompanion]] = None
    # F161-2: resolve by `git rm` (only a conflict one side deleted); alone, never with content.
    delete: Optional[bool] = None


class ResolveBody(BaseModel):
    # extra="forbid" rejects  any stray
    # auto_apply/write/approve field outright instead of silently ignoring it —
    # this endpoint has exactly two legitimate fields, files and complete, plus
    # (on the human route's subclass below) the [자동] checkbox itself.
    model_config = ConfigDict(extra="forbid")

    files: list[ResolveFile] = []
    complete: bool = False


class ResolveBodyHuman(ResolveBody):
    # The [자동] checkbox, sent ONLY on a human's own direct [해결 제출] (no AI
    # call). record_auto_authority — the one function allowed to write
    # session.auto_authority — is called from THIS route, never from
    # git_service.resolve_conflicts itself, so there is no path by which the
    # value can travel through the worker-token route below (whose body model,
    # plain ResolveBody, has no such field and forbids it as an extra key).
    auto: Optional[bool] = None


@router.post("/groups/{group_id}/git/merge/{merge_id}/resolve")
def post_merge_resolve(
    group_id: str,
    merge_id: int,
    body: ResolveBodyHuman,
    user=Depends(get_current_user),
):
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied:
        return denied
    try:
        if body.auto is not None:
            git_service.record_auto_authority(group_id, merge_id, bool(body.auto))
        return git_service.resolve_conflicts(
            group_id, merge_id,
            [f.model_dump() for f in body.files],
            bool(body.complete),
        )
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/groups/{group_id}/git/merge/{merge_id}/resolve-token")
def post_merge_resolve_token(
    group_id: str,
    merge_id: int,
    body: ResolveBody,
    request: Request,
):
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    if auth.get("_is_user_jwt"):
        return _error_response(403, "conflict_token_required", "A resolve_conflict worker token is required")
    if (
        auth.get("action_scope") != "resolve_conflict"
        or auth.get("group_id") != group_id
        or int(auth.get("merge_id") or -1) != int(merge_id)
    ):
        return _error_response(403, "conflict_token_scope_mismatch", "Token is not bound to this merge session")
    try:
        result = git_service.resolve_conflicts(
            group_id, merge_id,
            [f.model_dump() for f in body.files],
            bool(body.complete),
            resolver_run_id=auth.get("ai_run_id"),
        )
        # a TR conflict session ends the worker's job at `resolved_pending_review`,
        # not at `merged`: the commit is a person's press. Both are "this token is done".
        # a general merge session now ends the worker's job the same way, at
        # resolved_pending_review (this submission's job was resolving, not approving).
        if result.get("ok") and result.get("result", {}).get("status") in (
            "merged", "resolved_pending_review",
        ):
            token_service.consume(auth["token_id"], auth["project"])
        return result
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/groups/{group_id}/git/merge/{merge_id}/hold")
def post_merge_hold(group_id: str, merge_id: int, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied:
        return denied
    try:
        return git_service.hold_merge(group_id, merge_id)
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/groups/{group_id}/git/merge/{merge_id}/abort")
def post_merge_abort(group_id: str, merge_id: int, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied:
        return denied
    try:
        parked = git_service.tr_conflict_session(group_id)
        if parked and int(parked.get("merge_id") or -1) == int(merge_id):
            # same button and the same restore underneath, routed through the
            # service that owns the ledger so the abandoned attempt gets its log line.
            return tr_commit_service.abort_conflict_resolution(group_id, merge_id)
        return git_service.abort_merge(group_id, merge_id)
    except GitServiceError as exc:
        return _guard(exc)


# ── the earlier change the earlier implementation: abort failure visibility + administrator force cleanup ──

@router.get("/groups/{group_id}/git/merge/{merge_id}/force-cleanup")
def get_merge_force_cleanup(group_id: str, merge_id: int, user=Depends(get_current_user)):
    """Preview (read-only) of what the force cleanup would reset — the confirmation
    dialog's content: workspace path, target branch, HEAD it returns to, the paths whose
    uncommitted merge state is discarded and the last abort failure (git's reason)."""
    if not user.get("is_admin"):
        return _error_response(403, "forbidden", "administrator only")
    try:
        return git_service.force_cleanup_preview(group_id, merge_id)
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/groups/{group_id}/git/merge/{merge_id}/force-cleanup")
def post_merge_force_cleanup(group_id: str, merge_id: int, user=Depends(get_current_user)):
    """Administrator-only way out of a merge whose abort fails: the session's own managed
    target workspace is reset to the target branch HEAD and the session is closed
    ``aborted`` like an ordinary abort. The group branch and its commits are untouched."""
    if not user.get("is_admin"):
        return _error_response(403, "forbidden", "administrator only")
    try:
        return git_service.force_cleanup_merge(group_id, merge_id, actor=user.get("user_id"))
    except GitServiceError as exc:
        return _guard(exc)


@router.get("/projects/{project_id}/git/merge-abort-failures")
def get_merge_abort_failures(project_id: str, user=Depends(get_current_user)):
    """Open merge sessions of the project marked "정리 실패" (a failed abort or sweep
    cleanup) with git's one-line reason — administrator only."""
    if not user.get("is_admin"):
        return _error_response(403, "forbidden", "administrator only")
    try:
        return git_service.list_abort_failures(project_id)
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/groups/{group_id}/git/merge/{merge_id}/tr-commit")
def post_tr_conflict_commit(group_id: str, merge_id: int, user=Depends(get_current_user)):
    """Commit a TR conflict session whose files are all resolved (TR0019).

    Deliberately NOT part of `/resolve`. `/resolve` is reachable with the worker token an
    AI holds, and this press must not be: a revert's two sides are "delete what this TR
    did" and "the work that landed on top of it", so a marker-free file is not by itself
    evidence that the revert is right. A merge conflict already has this seam — the AI
    clears the markers, a person presses [병합] — and it matters more here, because after
    this commit the workflow strip will say the step is cancelled and nothing downstream
    re-examines that claim.
    """
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied:
        return denied
    try:
        return tr_commit_service.commit_conflict_resolution(group_id, merge_id)
    except GitServiceError as exc:
        return _guard(exc)


# ── General-merge review gate ────
# GET review / POST approve / POST reject / POST review-message are the four new
# windows the design [DEFERRED] left to this WP's logic design; all
# four require a human (project.git.merge) — a resolve_conflict worker token
# can reach /resolve and /resolve-token above, never these.

def _review_group_parts(group_id: str) -> tuple[str, Optional[str]]:
    parts = group_id.split(".")
    project_id = parts[0] if parts else group_id
    module = parts[1] if len(parts) > 1 else None
    return project_id, module


def _resolve_conflict_mention_builder(
    *, group_id: str, project_id: str, merge_id: int,
    request: Request, locale: str, messages: list[str],
    write_requested_by_human: bool = False, allow_test_edits: bool = False,
    review_conversation: bool = False,
):
    def _builder(raw_token: str, scratch_dir: str) -> Optional[str]:
        from flowgate.account.identity.tokens import routes as _token_routes
        from flowgate.ai.prompt import invoke_mention as invoke_mention_service

        base = _token_routes._build_mention_for_token(
            doc_ref="", group_id=group_id, project_id=project_id,
            scratch_dir=scratch_dir, raw_token=raw_token, request=request,
            ref_doc_ids=None, action_scope="resolve_conflict", locale=locale,
            continuous=False, merge_id=merge_id, continuous_review_mode=False,
            write_requested_by_human=write_requested_by_human,
            allow_test_edits=allow_test_edits,
            review_conversation=review_conversation,
        )
        if not base:
            return None
        kinds = _conflict_kinds_section(merge_id, locale)
        if kinds:
            base = base + invoke_mention_service.SECTION_SEPARATOR + kinds
        return invoke_mention_service.prepend_messages_section(base, messages, locale)
    return _builder


_CONFLICT_KINDS_TEXT = {
    "ko": ("충돌 종류", {"both": "양쪽 변경", "deleted_ours": "우리 쪽(HEAD) 삭제 · 상대 쪽 수정",
                      "deleted_theirs": "상대 쪽 삭제 · 우리 쪽(HEAD) 수정"},
           "한쪽 삭제 충돌은 남길지 지울지 정한다. 지우면 내용 대신 "
           "{\"path\": \"<경로>\", \"delete\": true}로 삭제로 해결을 보낸다."),
    "en": ("Conflict kinds", {"both": "changed on both sides", "deleted_ours": "deleted on ours (HEAD), modified on theirs",
                              "deleted_theirs": "deleted on theirs, modified on ours (HEAD)"},
           "For a one-side delete, decide whether to keep or delete the file. To delete it, send "
           "{\"path\": \"<path>\", \"delete\": true} instead of content."),
    "ja": ("衝突の種類", {"both": "両側で変更", "deleted_ours": "こちら側(HEAD)で削除・相手側で修正",
                       "deleted_theirs": "相手側で削除・こちら側(HEAD)で修正"},
           "片側削除の衝突は残すか消すかを決める。消す場合は内容の代わりに "
           "{\"path\": \"<パス>\", \"delete\": true} で削除による解決を送る。"),
}


def _conflict_kinds_section(merge_id: int, locale: Optional[str]) -> str:
    """F161-2: the open session files' conflict kinds for the resolver; "" when none is known."""
    from flowgate.delivery.gate.merge import conflict as conflict_service
    try:
        session = git_service.db_git.get_session(merge_id)
        kinds = git_service.db_git.session_context(session).get(conflict_service.CONFLICT_KINDS_KEY) or {}
        remaining = git_service.db_git.remaining_conflicts(merge_id)
    except Exception:  # noqa: BLE001 — guidance only
        return ""
    rows = [(path, kinds[path]) for path in remaining if path in kinds]
    if not rows:
        return ""
    header, labels, delete_line = _CONFLICT_KINDS_TEXT.get(locale or "", _CONFLICT_KINDS_TEXT["en"])
    lines = [f"- `{path}`: {kind} ({labels.get(kind, kind)})" for path, kind in rows]
    if any(kind in conflict_service.DELETE_RESOLVABLE_KINDS for _path, kind in rows):
        lines.append(delete_line)
    return f"## {header}\n---\n" + "\n".join(lines)


def _start_resolve_conflict_run(
    *, group_id: str, merge_id: int, request: Request, user_id: str,
    provider_id: Optional[str], provider_pinned: bool, messages: list[str],
    write_requested_by_human: bool = False, allow_test_edits: bool = False,
    review_conversation: bool = False, locale: Optional[str] = None,
) -> Optional[str]:
    """Kicks off a fresh resolve_conflict run bound to this merge session — the
    same mechanism [AI 호출] already uses, reused here for the [반려] retry run
    (D0006 §3.7), the review screen's propose-only conversation turn (§3.7/§3.9),
    and (flowgate.default.0481 T0008 item 1) its explicit [수정 적용] write turn.
    ``write_requested_by_human``/``allow_test_edits`` ride the run exactly like
    ``merge_id`` does — see ``admission.start_run``'s matching parameters — and
    are the run-start half of the anchored write-plan engine's bound contract
    (L0007 §2.5-§2.9, Q&A on 0009-TR)."""
    from flowgate.account.identity.tokens import routes as _token_routes
    from flowgate.ai.invoke import service as ai_invoke_service

    project_id, module = _review_group_parts(group_id)
    # work item 3-1/3-2 / the design: ONE normalization for this run. The
    # caller that already fixed the turn's start locale hands it down (so the pending row
    # and the run agree by construction); the [Reject] path still has none of its own and
    # falls back to this request's header -- now through the same normalizer, so an
    # unsupported value folds to ko instead of riding along as-is.
    locale = template_provision.normalize_locale(
        locale if locale is not None else request.headers.get("x-locale")
    )
    api_base_url = _token_routes._build_api_base(request)
    start = ai_invoke_service.start_run
    if not review_conversation and not write_requested_by_human:
        # F179-2: a person's resolve run ([반려], card merge AI); the server goes on with it while files are left.
        from flowgate.delivery.gate.merge import resolver_continue
        start = resolver_continue.human_started(
            start, provider_id=provider_id, user_id=user_id, locale=locale, messages=messages)
    result = start(
        project_id=project_id, module=module, group_id=group_id,
        doc_ref="", action_scope="resolve_conflict", mode="single",
        continuation_target_seq=None, continuation_review_mode=False,
        # work item 3-3 / the design: the worker reaches back for help and
        # tool prose with THIS token; `continuation_locale` is the existing carrier for
        # "the language this run started in", so a merge-review run gets it too.
        continuation_instruction_mode=None, continuation_locale=locale,
        issued_to=user_id, api_base_url=api_base_url,
        mention_builder=_resolve_conflict_mention_builder(
            group_id=group_id, project_id=project_id, merge_id=merge_id,
            request=request, locale=locale, messages=messages,
            write_requested_by_human=write_requested_by_human,
            allow_test_edits=allow_test_edits,
            review_conversation=review_conversation,
        ),
        provider_id=provider_id, provider_pinned=bool(provider_pinned),
        merge_id=merge_id,
        write_requested_by_human=bool(write_requested_by_human),
        allow_test_edits=bool(allow_test_edits),
    )
    return result.get("run_id")


@router.get("/groups/{group_id}/git/merge/{merge_id}/review")
def get_merge_review(group_id: str, merge_id: int, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.read")
    if denied:
        return denied
    try:
        return git_service.get_merge_review(group_id, merge_id)
    except GitServiceError as exc:
        return _guard(exc)


@router.get("/groups/{group_id}/git/merge/{merge_id}/review-diff")
def get_merge_review_diff(
    group_id: str, merge_id: int, path: str, user=Depends(get_current_user),
):
    denied = _check_group_permission(user, group_id, "project.git.read")
    if denied:
        return denied
    try:
        return git_service.read_merge_review_file_diff(group_id, merge_id, path)
    except GitServiceError as exc:
        return _guard(exc)


class RecoveryBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str
    recovery_version: str
    approval_attempt_id: Optional[str]


@router.get("/groups/{group_id}/git/merge/{merge_id}/recovery")
def get_merge_recovery(group_id: str, merge_id: int, user=Depends(get_current_user)):
    denied = _check_group_permission(user, group_id, "project.git.read")
    if denied:
        return denied
    try:
        return git_service.get_merge_recovery(group_id, merge_id)
    except GitServiceError as exc:
        return _guard(exc)


def _recovery_action(group_id, merge_id, body, action, user):
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied:
        return denied
    if not _UUID_RE.match(body.request_id or ""):
        return _error_response(400, "invalid_request_id", "request_id must be a UUID")
    if body.approval_attempt_id is not None and not _UUID_RE.match(body.approval_attempt_id):
        return _error_response(400, "invalid_attempt_id", "approval_attempt_id must be a UUID or null")
    try:
        return git_service.mutate_merge_recovery(
            group_id, merge_id, action, request_id=body.request_id,
            recovery_version=body.recovery_version, approval_attempt_id=body.approval_attempt_id,
            actor=user.get("user_id"),
        )
    except GitServiceError as exc:
        return _guard(exc)


@router.post("/groups/{group_id}/git/merge/{merge_id}/recovery/retry")
def post_merge_recovery_retry(group_id: str, merge_id: int, body: RecoveryBody, user=Depends(get_current_user)):
    return _recovery_action(group_id, merge_id, body, "retry", user)


@router.post("/groups/{group_id}/git/merge/{merge_id}/recovery/abort")
def post_merge_recovery_abort(group_id: str, merge_id: int, body: RecoveryBody, user=Depends(get_current_user)):
    return _recovery_action(group_id, merge_id, body, "abort", user)


class ApproveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attempt_id: str
    review_fingerprint: str


@router.post("/groups/{group_id}/git/merge/{merge_id}/approve")
def post_merge_review_approve(
    group_id: str, merge_id: int, body: ApproveBody, user=Depends(get_current_user),
):
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied:
        return denied
    if not _UUID_RE.match(body.attempt_id or ""):
        return _error_response(400, "invalid_attempt_id", "attempt_id must be a UUID")
    try:
        parked = git_service.tr_conflict_session(group_id)
        if parked and int(parked.get("merge_id") or -1) == int(merge_id):
            # a TR conflict is approved on the common review screen. The
            # fingerprint it showed travels into the TR commit, which still runs under its
            # own lock (TR commit and merge review apply never share one lock span) and
            # still writes the ledger through the service that owns it. `tr-commit` stays
            # as the compatibility alias of this branch.
            return tr_commit_service.commit_conflict_resolution(
                group_id, merge_id, review_fingerprint=body.review_fingerprint,
            )
        response = git_service.approve_merge_review(
            group_id, merge_id,
            attempt_id=body.attempt_id, review_fingerprint=body.review_fingerprint,
            authority="human",
        )
        from flowgate.delivery.gate.merge.finalize import recovery
        row = git_service.db_git.get_session(merge_id)
        if recovery.supported(row):
            result = response.get("result") or {}
            truth = recovery.replay_result(row)
            response["result"] = {**truth, **result}
            if isinstance(result.get("error"), str):
                response["result"]["error"] = {"code": result["error"]}
        return response
    except GitServiceError as exc:
        return _guard(exc)


class RejectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str
    provider_id: str
    provider_pinned: bool = False


@router.post("/groups/{group_id}/git/merge/{merge_id}/reject")
def post_merge_review_reject(
    group_id: str, merge_id: int, body: RejectBody, request: Request,
    user=Depends(get_current_user),
):
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied:
        return denied
    reason = (body.reason or "").strip()
    if not reason or len(reason) > 4000:
        return _error_response(400, "invalid_reason", "reason must be 1..4000 characters")
    if body.provider_pinned is not True:
        return _error_response(422, "provider_not_pinned", "provider_pinned must be true")
    user_id = user.get("user_id") or user.get("id") or user.get("email") or "unknown"
    try:
        return git_service.reject_merge_review(
            group_id, merge_id, reason=reason,
            provider_id=body.provider_id, provider_pinned=True,
            start_run=lambda first_message: _start_resolve_conflict_run(
                group_id=group_id, merge_id=merge_id, request=request, user_id=user_id,
                provider_id=body.provider_id, provider_pinned=True,
                messages=[first_message] if first_message else [],
            ),
        )
    except GitServiceError as exc:
        return _guard(exc)


class ReviewMessageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str
    provider_id: str
    provider_pinned: bool = False
    apply_requested: bool = False
    # only meaningful with apply_requested=true —
    # [테스트 편집 포함 재지시]. A propose-only or plain apply turn defaults this
    # to false, which is also what a missing/omitted value must mean (the server
    # fixes this, never the model's own plan — see _apply_write_plan_locked).
    allow_test_edits: bool = False


@router.post("/groups/{group_id}/git/merge/{merge_id}/review-message")
def post_merge_review_message(
    group_id: str, merge_id: int, body: ReviewMessageBody, request: Request,
    user=Depends(get_current_user),
):
    denied = _check_group_permission(user, group_id, "project.git.merge")
    if denied:
        return denied
    if body.provider_pinned is not True:
        return _error_response(422, "provider_not_pinned", "provider_pinned must be true")
    user_id = user.get("user_id") or user.get("id") or user.get("email") or "unknown"
    apply_requested = bool(body.apply_requested)
    allow_test_edits = bool(body.allow_test_edits) and apply_requested
    # work item 3-1: normalized ONCE here and handed to both halves, so the
    # locale pinned on the pending row and the locale the run is launched in cannot drift
    # apart. Deliberately read from the header only -- no body field, no second source.
    locale = template_provision.normalize_locale(request.headers.get("x-locale"))
    try:
        return git_service.send_review_message(
            group_id, merge_id, message=body.message,
            provider_id=body.provider_id, provider_pinned=True,
            apply_requested=apply_requested, allow_test_edits=allow_test_edits,
            locale=locale,
            start_run=lambda: _start_resolve_conflict_run(
                group_id=group_id, merge_id=merge_id, request=request, user_id=user_id,
                provider_id=body.provider_id, provider_pinned=True,
                messages=[body.message], locale=locale,
                write_requested_by_human=apply_requested,
                allow_test_edits=allow_test_edits,
                # (rejection 3): a question typed at the approval screen
                # is a conversation turn, not a resolver run. The reject route above is the
                # opposite -- it restores the conflict and wants a new resolution -- so it
                # deliberately does not pass this.
                review_conversation=True,
            ),
        )
    except GitServiceError as exc:
        return _guard(exc)


class WritePlanAnchor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body_base64: str
    expected_count: int


class WritePlanOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_id: str
    kind: str
    path: str
    purpose: str
    # `edit`-only fields
    expected_before_blob: Optional[str] = None
    anchor: Optional[WritePlanAnchor] = None
    replacement_bytes_base64: Optional[str] = None
    # `create_file`-only fields
    absent: Optional[bool] = None
    content_bytes_base64: Optional[str] = None
    mode: Optional[str] = None


class WritePlanBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str
    base_fingerprint: str
    operations: list[WritePlanOperation] = []
    held_test_operations: list[WritePlanOperation] = []


@router.post("/groups/{group_id}/git/merge/{merge_id}/write-plan-token")
def post_merge_write_plan_token(
    group_id: str, merge_id: int, body: WritePlanBody, request: Request,
):
    """flowgate.default.0481 T0008 item 1 / L0007 §2.5-§2.9, Q&A on 0009-TR: the
    ONLY channel by which a review-message write turn's AI run can change the
    source tree — the run's own toolset is read-only (SCOPE_BOUND_TOOLS demotes
    action_scope=resolve_conflict to "read"). Same worker-token shape as
    /resolve-token: bound to exactly this group_id/merge_id, never a human JWT.

    0009-TR rev3 (AI review finding 1): action_scope/group_id/merge_id alone
    bind a token to the MERGE, not to the specific pending write TURN — any
    still-valid resolve_conflict token issued for this merge (a stale/earlier
    run's token included) would otherwise be able to inject or overwrite the
    current human-authorized turn's plan. The token's own `ai_run_id` claim is
    forwarded so the service can require it match `pending_conversation_run_id`
    exactly.
    """
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    if auth.get("_is_user_jwt"):
        return _error_response(403, "conflict_token_required", "A resolve_conflict worker token is required")
    if (
        auth.get("action_scope") != "resolve_conflict"
        or auth.get("group_id") != group_id
        or int(auth.get("merge_id") or -1) != int(merge_id)
    ):
        return _error_response(403, "conflict_token_required", "A resolve_conflict worker token is required")
    try:
        return git_service.submit_review_write_plan(
            group_id, merge_id, plan=body.model_dump(exclude_none=True),
            ai_run_id=auth.get("ai_run_id"),
        )
    except GitServiceError as exc:
        return _guard(exc)
