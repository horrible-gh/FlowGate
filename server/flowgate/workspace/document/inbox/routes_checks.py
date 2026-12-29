"""Submission checks of the inbound endpoint: the localized refusal copies, the design template check, the
TR scope summary, the origin provider name, disposed groups, converted roots and full-body edits, the
context-binding check, the change summary, the rejected-resubmission ids and the TS specification check.

Split out of ``routes.py``, which re-exports every name defined here.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi.responses import JSONResponse

from flowgate.workspace.document.workflow import process as process_service
from flowgate.workspace.project.templates import provision as template_provision
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.workspace.document.core.roots import live as live_root
from flowgate.ai.source import register_binding
from flowgate.delivery.report.commit import scope as tr_scope_service

from flowgate.workspace.document.inbox.routes_common import _fail, _help_url


# task 4-5 / the review: the unbranched-Korean workflow-head-type-mismatch
# 409 and the TR scope rejection notice's empty-value fallback.
_WORKFLOW_HEAD_MISMATCH_COPY = {
    "ko": (
        "이 그룹의 다음 단계는 {expected_head_type}입니다. 받은 타입 "
        "{submitted_type}은 받을 수 없습니다. 문서는 등록되지 않았습니다. "
        "doc_type을 {expected_head_type}로 바꿔 다시 제출하세요."
    ),
    "en": (
        "This group's next step is {expected_head_type}. The submitted type "
        "{submitted_type} cannot be accepted. The document was not registered. "
        "Change doc_type to {expected_head_type} and resubmit."
    ),
    "ja": (
        "このグループの次のステップは {expected_head_type} です。受け取ったタイプ "
        "{submitted_type} は受け付けられません。文書は登録されていません。doc_type を "
        "{expected_head_type} に変更して再提出してください。"
    ),
}

# refusal copy for a manual action:new submission of a
# type the SERVER assembles. head==submitted passed the Step 5.8 guard unchallenged, so
# this is its own check with its own sentence — the worker has to be told the run assembles
# the report, not that it picked the wrong type.
_SERVER_ASSEMBLED_NEW_COPY = {
    "ko": (
        "{doc_type}는 테스트 실행 결과로 서버가 조립하는 문서입니다. 직접 작성해 등록할 수 "
        "없습니다. 문서는 등록되지 않았습니다. 승인된 테스트시나리오(TS) 문서로 테스트를 "
        "실행하면 서버가 {doc_type}를 만들어 워크플로에 등록합니다."
    ),
    "en": (
        "{doc_type} is assembled by the server from a test run. It cannot be written and "
        "submitted by hand. The document was not registered. Run the test on the approved "
        "test-scenario (TS) document and the server will create the {doc_type} and register "
        "it in the workflow."
    ),
    "ja": (
        "{doc_type} はテスト実行の結果からサーバーが組み立てる文書です。手作業で作成して登録 "
        "することはできません。文書は登録されていません。承認済みのテストシナリオ(TS)文書で "
        "テストを実行すれば、サーバーが {doc_type} を作成してワークフローに登録します。"
    ),
}

_TR_SCOPE_FALLBACK_COPY = {
    "ko": "TR 작업범위 검증 반려",
    "en": "TR scope validation rejected",
    "ja": "TR作業範囲検証却下",
}

_DESIGN_TEMPLATE_SUBMISSION_COPY = {
    "ko": {
        "mismatch": "설계 문서가 활성 {type_code} 템플릿의 문서 구조와 맞지 않습니다. {details} 작성 전에 {help_path}에서 템플릿을 받고 그 절 이름과 순서를 따르세요.",
        "unavailable": "활성 {type_code} 템플릿을 확인할 수 없어 설계 문서를 안전하게 검증하지 못했습니다. 잠시 후 {help_path} 조회부터 다시 시도하세요.",
        "missing": "누락된 절: {items}.",
        "order": "순서가 어긋난 절: {items}.",
    },
    "en": {
        "mismatch": "The design document does not match the active {type_code} template structure. {details} Fetch the template from {help_path} before writing and follow its section names and order.",
        "unavailable": "The active {type_code} template could not be checked, so the design document cannot be validated safely. Retry by fetching {help_path}.",
        "missing": "Missing sections: {items}.",
        "order": "Sections out of order: {items}.",
    },
    "ja": {
        "mismatch": "設計文書が有効な {type_code} テンプレートの文書構造と一致しません。{details} 作成前に {help_path} からテンプレートを取得し、節名と順序に従ってください。",
        "unavailable": "有効な {type_code} テンプレートを確認できず、設計文書を安全に検証できません。{help_path} の取得から再試行してください。",
        "missing": "不足している節: {items}。",
        "order": "順序が異なる節: {items}。",
    },
}


def _design_template_submission_error(
    *, project: str, doc_type: str, locale: str, content: str
) -> Optional[JSONResponse]:
    """Reject a design body that does not follow the active help template outline."""
    normalized_locale = template_provision.normalize_locale(locale)
    help_path = f"/help/items/design_template/{doc_type}"
    copy = _DESIGN_TEMPLATE_SUBMISSION_COPY[normalized_locale]
    try:
        if not template_provision.is_design_type(doc_type):
            return None
        result = template_provision.validate_design_document_structure(
            project, doc_type, normalized_locale, content
        )
    except Exception:
        import LogAssist.log as logger
        logger.warning(
            f"[inbox] design template validation unavailable for {project}/{doc_type}"
        )
        return _fail(
            503,
            copy["unavailable"].format(type_code=doc_type, help_path=help_path),
            help_url=help_path,
        )
    if result.get("valid"):
        return None
    details: list[str] = []
    missing = list(result.get("missing") or [])
    out_of_order = list(result.get("out_of_order") or [])
    if missing:
        details.append(copy["missing"].format(items=", ".join(missing[:8])))
    if out_of_order:
        details.append(copy["order"].format(items=", ".join(out_of_order[:8])))
    return _fail(
        422,
        copy["mismatch"].format(
            type_code=doc_type, details=" ".join(details), help_path=help_path
        ),
        help_url=help_path,
    )


_TR_SCOPE_META_MAX_PATHS = 50
# the file-level manifest is the reviewer's SSOT for actual-vs-reported
# status, so it is NOT sliced to the 50-item UI limit above — that limit exists for
# display honesty ("n items" with a true count), not for the data a reviewer/verifier
# consumes. This is a safety ceiling against a pathological group, not a display cap.
_TR_SCOPE_FILE_MANIFEST_MAX = 2000


def _tr_scope_meta(result: dict) -> dict:
    """Trim a tr_scope verdict down to what documents.meta should carry.

    Keeps the verdict, stage, codes and assignment, plus a bounded slice of each path
    list with its true count so the UI can render "n items" honestly while the stored
    blob stays small. ``reported`` is also an input to later TR evaluations, so it keeps the
    parser's full supported maximum instead of the display-only 50-path limit. `notice`
    is never persisted — it only exists for a rejection, and a rejection has no document
    to persist onto.

    ``file_manifest`` is kept separate from the other path lists above: it
    carries every actual worktree path with its status and reporting_state (reported /
    prior-reported / unreported), and reviewer mention generation reads it directly off
    this same stored value rather than re-deriving it — so the reviewer prompt, the
    document detail payload and this meta all show the identical manifest. ``total`` and
    ``truncated`` stay honest even in the pathological case where the safety ceiling is hit.
    """
    def _slice(key: str, limit: int = _TR_SCOPE_META_MAX_PATHS) -> dict:
        values = list(result.get(key) or [])
        return {"count": len(values), "items": values[:limit]}

    manifest = list(result.get("file_manifest") or [])
    return {
        "verdict": result.get("verdict"),
        "stage": result.get("stage"),
        "codes": result.get("codes") or [],
        "branch": result.get("branch"),
        "scope_reason": result.get("scope_reason"),
        # the measurement basis travels with the verdict to the reviewer prompt.
        "scope_source": result.get("scope_source"),
        "attempt_id": result.get("attempt_id"),
        "input_commit": result.get("input_commit"),
        "attempt_error": result.get("attempt_error"),
        "reported": _slice("reported", tr_scope_service.MAX_ITEMS),
        "detected": _slice("detected"),
        "unconfirmed": _slice("unconfirmed"),
        "unreported": _slice("unreported"),
        "out_of_scope": _slice("out_of_scope"),
        "format_errors": _slice("format_errors"),
        "file_manifest": {
            "total": len(manifest),
            "truncated": len(manifest) > _TR_SCOPE_FILE_MANIFEST_MAX,
            "items": manifest[:_TR_SCOPE_FILE_MANIFEST_MAX],
        },
    }


def _resolve_origin_provider_name(run_id: Optional[str]) -> Optional[str]:
    """Snapshot the provider name for an AI run at document-creation time.

    ``documents.origin_provider_name`` (081_document_origin_snapshot.sql) is a
    point-in-time capture, not a live join to ``ai_providers`` — the same
    freeze-at-finalize contract ``ai_invoke_runs.provider_name`` already uses
    (076b), so a later provider rename/delete cannot change what a document
    reports it was written by. A run this process still tracks answers from
    memory (:func:`ai_invoke_service.get_run_record`); a run that finished in
    an earlier process falls back to the persisted ``ai_invoke_runs`` row —
    the same memory-then-DB order :func:`ai_invoke_service.get_run_detail`
    uses. Never raises: an unresolved name must not fail document creation.
    """
    if not run_id:
        return None
    try:
        from flowgate.ai.invoke import service as _ai_invoke

        run = _ai_invoke.get_run_record(run_id)
        if run is not None:
            provider = run.get("provider") or {}
            name = provider.get("name")
            if name:
                return name
        from flowgate.ai.invoke.repository import ai_invoke_runs as _db_ai_invoke_runs

        row = _db_ai_invoke_runs.get(run_id)
        if row:
            return row.get("provider_name")
    except Exception:
        import LogAssist.log as logger

        logger.warning(f"[inbox] origin provider name lookup failed for run {run_id}")
    return None


def _prior_tr_declared(group_id: str, exclude_doc_id: Optional[str] = None) -> list[str]:
    """Return the union of paths already reported by earlier mutating-type docs in this group.

    This used to hard-compare ``type_code == "TR"``, so a TS
    document's own declared changed-files were invisible to every other document's
    evaluate() call -- the same file could come back flagged "unconfirmed" for a
    sibling TR/TS submission even though a TS already reported it. Widened to the
    same tool_registry.MUTATING_STEP_TYPES membership used everywhere else in this
    gate, so T/TR/TSR/TS all feed and read the same declared-paths pool.
    """
    return tr_scope_service.group_declared_paths(group_id, exclude_doc_id)


def _disposed_group_fail(group_id: Optional[str], action: str) -> Optional[JSONResponse]:
    """Return a 409 _fail response when group_id's group has been disposed, else None.

    Action-bar hiding and the workflow/review/decision
    409 guards left the INBOX ingestion path open, so a document in a disposed
    group could still be created/edited via a direct inbox submission ("documents in a
    disposed group still get edited fine"). The action bar is UX-only and depends on SSE arriving; a
    stale tab or a worker holding a live token bypasses it entirely. This makes a
    disposed group's documents inert at the ingestion source — the authoritative
    block. Shares process_service.is_group_disposed (the same file-less DC marker the
    dashboard exclusion and the document-detail group_disposed flag key off), so it
    fails open (None) for live groups and on any lookup failure: legitimate work on a
    live group is never blocked.
    """
    if group_id and process_service.is_group_disposed(group_id):
        return _fail(409, f"{action} not allowed: the group has been disposed.")
    return None


def _converted_root_fail(doc: Optional[dict]) -> Optional[JSONResponse]:
    """Return a 409 ``root_superseded`` when doc is a root an R↔B conversion succeeded, else None.

    The old root is read-only history. The body is the flat one of the workflow decision routes (``error``,
    ``detail``, ``doc_id``, ``live_root_doc_id``) with the inbox envelope's own fields beside it.
    """
    refusal = live_root.converted_root_refusal(doc)
    if refusal is None:
        return None
    return JSONResponse(status_code=409, content={
        "ok": False, "http_status": 409, "error_message": refusal["detail"], "help_url": _help_url(), **refusal})


def _conversation_full_body_edit_fail(doc: Optional[dict]) -> Optional[JSONResponse]:
    """Return a 409 _fail when doc is an already-migrated conversation (CH), else None.

    Once conversations move to the authoritative ``conversation_turns`` table,
    inbox edits must not replace the entire body. Return the refusal using the existing
    worker envelope (``_fail``).

    Do not apply this to unmigrated conversations (``pending`` / ``in_progress`` / ``failed``): their
    file remains authoritative. The check is read-only, so ``dry_run`` returns the same 409.
    """
    # Avoid circular imports while loading the router.
    from flowgate.workspace.conversation.turns import turn as conversation_turn_service

    doc_id = str((doc or {}).get("doc_id") or "")
    if not conversation_turn_service.is_full_body_edit_blocked(
        (doc or {}).get("type_code"), doc_id
    ):
        return None
    return _fail(409, conversation_turn_service.full_body_edit_message(doc_id))


# ── Step 3: the one context-binding check ──────────
#
# The four handlers each carried their own two-or-three `token_rec[...] != ...` comparisons,
# in three different orders, and NONE of them compared the group. So a rejection could only
# ever be read as "some 403 happened here" — the review had to reason from source order to say
# which axis fired. They all call this now: the same four axes in the same fixed order
# (action, project, group, doc), the same 403 body with the axis named in it, and one row
# per rejection in the run's telemetry.


def _check_context_binding(
    *,
    action_handler: str,
    project: Any,
    doc: Optional[str],
    token_rec: dict,
    group: Optional[str] = None,
    prev_doc_id: Optional[str] = None,
    target_doc_id: Optional[str] = None,
    check_graph: bool = True,
) -> Optional[JSONResponse]:
    """Return None when the request may proceed, or the 403 to return.

    `group` is passed in only where the handler has already normalized one (new). Everywhere
    else it is determined solely from the DB ownership of the target document — never from a
    substring guessed out of the document id and never from the token. A failed target lookup
    therefore leaves the expected group unresolved and the group axis fails closed with this
    context-binding 403 before Step 5 can return a referential-integrity response.

    Token-side group resolution is independent: its `group_id` column is authoritative when
    present, with its own `doc_ref` lookup only for legacy tokens that lack that column.
    Two unresolved values are never equal here; that is what `canonical_context` guarantees.

    A Graph attempt token registers only while its run is running or paused and
    its attempt is active (a review verdict: also while its AI run is live and its execution runs with
    the current lease) — else 409 `graph_attempt_inactive` and a run event, before anything is numbered,
    stored or consumed. The judgement is made under the Stop gate's shared hold, kept for the rest of
    the handler (`_in_write_session`): a Stop's `stopping` cannot commit between it and the side effects.
    """
    from flowgate.flow.graph.ports import graph_source_hooks
    try:
        if check_graph:
            graph_source_hooks.require_writable(
                token_rec, "inbox_" + action_handler, report=action_handler == "review")
    except graph_source_hooks.GraphSourceError as exc:
        return _fail(409, exc.message, error={"code": exc.code, "details": exc.details})
    token_group = (token_rec.get("group_id") or "").strip() or register_binding.group_of_doc(
        token_rec.get("doc_ref")
    )
    if group is None:
        group = register_binding.group_of_doc(doc)

    axes, expected, actual, relaxed, group_db, group_resolved = register_binding.inbox_mismatches(
        action_handler=action_handler,
        project=project,
        group=group,
        doc=doc,
        token_rec=token_rec,
        token_kind=register_binding.token_kind(token_rec),
        api_run_bound=bool((token_rec.get("ai_run_id") or "").strip()),
    )

    # a `new` whose predecessor belongs to a different group is a group fault, and
    # it has to be caught here — before Step 5 would happily number a document into the group
    # the request named.
    if action_handler == "new" and "group" not in axes:
        prev_group = register_binding.group_of_doc(prev_doc_id)
        if prev_group is not None and prev_group != group:
            axes = sorted([*axes, "group"], key=register_binding.AXIS_ORDER.index)

    correlation_id = register_binding.new_correlation_id()
    if not axes:
        if relaxed:
            register_binding.log_relaxation(
                correlation_id=correlation_id,
                token_id=token_rec.get("token_id"),
                action_handler=action_handler,
                unjudged_axes=[] if group_db else ["group"],
            )
        return None

    record = register_binding.failure_record(
        boundary=register_binding.BOUNDARY_INBOX,
        axes=axes,
        run_context=expected,
        token_context=actual,
        correlation_id=correlation_id,
        run_id=(token_rec.get("ai_run_id") or "").strip() or None,
        ai_run_id=(token_rec.get("ai_run_id") or "").strip() or None,
        token_id=token_rec.get("token_id"),
        group_token_db=group_db,
        group_token_resolved=group_resolved,
        action_scope_request=action_handler,
        prev_doc_id_request=prev_doc_id,
        target_doc_id_request=target_doc_id,
        binding_relaxed=relaxed,
    )
    # Logs, and — when this token belongs to an API-provider run this process is still
    # running — appends to that run's live diagnostics, so the dispatch side and the inbox
    # side end up in one list and one table instead of two disagreeing stories.
    register_binding.record_for_run(record["telemetry"].get("run_id"), record)
    return _fail(
        403,
        register_binding.BINDING_MESSAGE,
        error=register_binding.forbidden_details(record),
    )


def _permission_denied(message: str) -> JSONResponse:
    """A 403 that is NOT a binding fault. Same top-level code, different reason, and never
    an axis — an RBAC refusal misfiled as a binding mismatch sends the next reader hunting
    for a token that was correct all along."""
    return _fail(403, message, error=register_binding.permission_denied_error(message))


def _build_change_summary(**kwargs) -> dict:
    """Change summary attached to the save response.

    **A failure here must never be raised as an error.** By the time this function is
    called, the save has already finished — the summary is a side dish. Turning a
    failure into a 500 makes the worker think the save itself failed and resubmit the
    same document — something that actually happens in unmanned continuous work. So
    whatever exception comes out, it all converges on the one shape
    ``{"changed": null, "error": "summary unavailable"}``.
    """
    try:
        from flowgate.workspace.document.core.lookup import change_summary as change_summary_service

        return change_summary_service.build(**kwargs)
    except Exception as exc:  # noqa: BLE001
        import LogAssist.log as logger

        logger.warning(f"[inbox] change summary failed (ignored): {exc}")
        return {"changed": None, "error": "summary unavailable"}


def _record_change_summary(doc_id: str, revision_no: int, summary: dict, actor_user_id: str | None) -> None:
    """Best-effort durable copy of the response summary; save success stays independent."""
    try:
        from flowgate.flow.workflow.pipeline import event_logger
        doc = db_docs.get_by_id(doc_id) or {}
        core = {key: summary.get(key) for key in
                ("changed", "lines_added", "lines_removed", "error") if key in summary}
        core.update({"doc_id": doc_id, "revision_no": revision_no})
        event_logger.log_event(
            event_type=event_logger.EVT_CHANGE_SUMMARY_RECORDED,
            project_id=doc.get("project_id") or "__SYSTEM__", actor_user_id=actor_user_id or "u-system",
            group_id=doc.get("group_id"), document_id=doc.get("id"), metadata=core,
        )
    except Exception as exc:  # noqa: BLE001
        import LogAssist.log as logger
        logger.warning(f"[inbox] change summary event failed (ignored): {exc}")


def _submitted_review_id(body: dict) -> Optional[Any]:
    """The `document_reviews` row a rejected resubmission says it is answering.

    Takes the whole body, not the value, because the FIELD'S ABSENCE is itself one of the
    three answers:

      * no `review_id` key → ``None``, the only input that puts record_rejection_response on
        its legacy latest-item policy. That policy exists for one reason — a rework mention
        minted before this field did — and nothing else may borrow it.
      * a value that can name a row → passed through VERBATIM, so the recorder receives
        exactly what the worker sent. The column is an integer and the mention prints one,
        but a body that round-tripped it as "244" names the same row;
        pipeline_service.rejection_review_key folds the two together.
      * a value that cannot name a row → UNIDENTIFIABLE_REVIEW_ID. A bool (``True`` is not
        row 1), a blank or whitespace-only string, an explicit null, a float, a list, or a
        non-numeric string (`document_reviews.id` is a positive integer, so
        "abc" cannot be one — even if some malformed stored history item also spells its
        `review_id` "abc"). The submission made a claim about which rejection it answers
        and the claim is broken; the recorder then records NOTHING. Folding these back to
        ``None`` — what the first cut of this function did — hands them the latest-item
        fallback, and one malformed value silently overwrites a different review row's
        answer.
    """
    from flowgate.flow.workflow.pipeline.service import (
        UNIDENTIFIABLE_REVIEW_ID,
        is_review_row_id,
    )

    if not isinstance(body, dict) or "review_id" not in body:
        return None
    value = body.get("review_id")
    if is_review_row_id(value):
        return value
    return UNIDENTIFIABLE_REVIEW_ID


def _submitted_rejection_id(body: dict) -> Optional[str]:
    """Return the explicit opaque rejection target, preserving legacy absence."""
    if not isinstance(body, dict) or "rejection_id" not in body:
        return None
    value = body.get("rejection_id")
    if isinstance(value, str):
        return value.strip() or None
    # An explicit malformed value must match nothing rather than borrow a fallback.
    return "__unidentifiable_rejection_id__"


def _attach_rejection_response(
    *,
    doc_id: str,
    response_text: Optional[str],
    review_id: Optional[Any],
    actor_user_id: str,
    revision_no: Optional[int],
    rejection_id: Optional[str] = None,
) -> None:
    """Compatibility seam retained for direct recorder-boundary unit tests.

    The inbox request path no longer calls this helper: rejected-resubmission validation
    prepares the updated history before storage and Step 7 writes it in the revision CAS.
    A blank response still records nothing; direct callers receive recorder failures
    unchanged.
    """
    if not response_text:
        return
    from flowgate.flow.workflow.pipeline.service import record_rejection_response

    return record_rejection_response(
        doc_id=doc_id,
        response_text=response_text,
        recorded_by=actor_user_id,
        revision_no=revision_no,
        review_id=review_id,
        rejection_id=rejection_id,
    )


def _spec_ts_submission_failure(raw: Optional[str], existing: Optional[str] = None, *,
                                card_scenario: bool = False) -> Optional[JSONResponse]:
    """400 for a TS body with no case a run can take, else None.

    A specification TS (test_contract_version: 2) must validate. A TS without the marker (legacy
    executable) must hold one or more ``## Test Cases`` blocks that parse: a description with no case block used to
    pass here as "legacy" and leave a scenario of zero cases. The refusal names each problem (case and field)
    and the TS authoring help, so the writer can fix it and send it again.

    ``existing``: the body an edit replaces (None: a new document, or not read). The TS help keeps the legacy
    grammar "only when revising an existing legacy executable TS"; a description or an empty body has no marker either,
    so a writer took it for a legacy TS and wrote legacy cases a card's approval and test run never take. A legacy
    body now replaces only a legacy body that holds cases; anything else is written as a specification.

    ``card_scenario``: the document is a TEST card's scenario line. The card's approval and its test run take a
    specification only, so a legacy body is refused there whatever it replaces -- a legacy scenario with cases was
    saved again as legacy, passed its review and was then refused by the approval on every run."""
    from flowgate.delivery.verify.runs import spec as test_spec_service

    text = raw or ""
    legacy_text = test_spec_service.detect_contract_version(text) == test_spec_service.CONTRACT_LEGACY
    if legacy_text and (card_scenario or (existing is not None and not (
            test_spec_service.detect_contract_version(existing) == test_spec_service.CONTRACT_LEGACY
            and test_spec_service.has_cases(existing)))):
        return _fail(
            400,
            ("A test card's scenario is saved as a specification only" if card_scenario else
             "TS is not a legacy executable TS") + ", so it cannot be written in the legacy grammar: write it as a "
            f"specification ({test_spec_service.CONTRACT_KEY}: {test_spec_service.CONTRACT_SPEC} in the frontmatter, "
            f"a '## {test_spec_service.SPEC_SECTION_NAMES[0]}' section and one or more '### TC-001: <title>' cases).",
            help_url="/flowgate/api/v1/help/items/authoring_guide/TS",
            error={
                "code": "invalid_spec",
                "details": {"reason": "invalid_spec", "errors": [
                    {"code": "legacy_not_revisable",
                     "message": ("A test card's scenario is a specification (test_contract_version: 2), never a "
                                 "legacy executable TS." if card_scenario else
                                 "Only a legacy executable TS with test cases is revised in the legacy grammar.")}]},
            },
        )
    errors = test_spec_service.case_errors(text)
    if not errors:
        return None
    legacy = test_spec_service.detect_contract_version(text) == test_spec_service.CONTRACT_LEGACY
    head = ("TS has no test case" if legacy
            else "Specification TS (test_contract_version: 2) is invalid")
    return _fail(
        400,
        head + ": " + "; ".join(err["message"] for err in errors[:10]),
        help_url="/flowgate/api/v1/help/items/authoring_guide/TS",
        error={
            "code": "invalid_spec",
            "details": {"reason": "invalid_spec", "errors": errors[:50]},
        },
    )
