"""Admission of a legacy TS run: contract checks and creation of the run row."""
from __future__ import annotations


from flowgate.delivery.verify.runs.run_state import (
    _admission_lock, _http_error, _read_doc_content, _read_doc_content_or_empty, db_docs, db_test_runs,
    process_service, storage_paths, test_spec_service,
)
from flowgate.delivery.verify.runs.ts_parser import (
    TestCaseParseError, parse_test_plan,
)
from flowgate.delivery.verify.runs.run_events import (
    _emit_started,
)


def validate_and_create_run(
    *,
    doc_id: str,
    runner_id: str,
    triggered_via: str,
    locale: str = "ko",
) -> dict:
    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        raise _http_error(404, "doc_not_found", doc_id=doc_id)
    if process_service.is_group_disposed(doc.get("group_id")):
        raise _http_error(409, "group_disposed", doc_id=doc_id)
    if (doc.get("type_code") or "").upper() != "TS":
        raise _http_error(
            422,
            "no_test_cases",
            doc_id=doc_id,
            detail="document type is not TS",
        )
    # the executable runner only ever sees a legacy TS. The contract
    # marker is read BEFORE the legacy parser, so a specification TS can never be half-parsed
    # as an executable one — it is refused here with the route that does accept it.
    _reject_non_legacy_contract(doc_id, _read_doc_content_or_empty(doc))
    _require_ts_admissible(doc, doc_id)
    return _admit_legacy_run(doc, doc_id, runner_id=runner_id, triggered_via=triggered_via,
                             locale=locale)


def _reject_non_legacy_contract(doc_id: str, content: str) -> None:
    contract = test_spec_service.detect_contract_version(content)
    if contract == test_spec_service.CONTRACT_LEGACY:
        return
    if contract == test_spec_service.CONTRACT_SPEC:
        raise _http_error(
            422,
            "spec_ts_not_executable",
            doc_id=doc_id,
            contract_version=contract,
            detail=(
                "This TS is a test specification (test_contract_version: 2). Use the "
                "test-spec Case/full execution endpoints, or submit ai/manual/external results "
                "through POST /documents/test-results. The legacy executable endpoint "
                "accepts contract 1 only."
            ),
        )
    raise _http_error(
        422,
        "unsupported_contract",
        doc_id=doc_id,
        contract_version=contract,
        detail=f"test_contract_version={contract!r} is not supported by this server.",
    )


def _require_ts_admissible(doc: dict, doc_id: str) -> None:
    """Approval gate for legacy executable TS documents only."""
    review_status = doc.get("doc_review_status")
    if review_status != "approved":
        # Re-run affordance: an approved TS that has
        # actually run moves to doc_review_status="pending_review" while its result awaits
        # review. If that result is rejected and the author revises the TS, the status becomes
        # "revised" and must remain re-runnable so the fixed command can produce fresh results.
        # A prior run bound to this doc proves approval was already cleared once when the first
        # run was admitted. Every other non-approved state (draft/rejected/…) still 409s. The
        # group_disposed (above) and run_in_progress (below) guards are unaffected.
        rerun_ok = review_status in {"pending_review", "revised"} and bool(
            db_test_runs.list_by_doc(doc_id)
        )
        if not rerun_ok:
            raise _http_error(
                409,
                "doc_not_approved",
                doc_id=doc_id,
                doc_review_status=review_status,
            )


def _admit_legacy_run(
    doc: dict, doc_id: str, *, runner_id: str, triggered_via: str, locale: str
) -> dict:
    # Fail fast at admission: without a source mirror the async worker can only
    # die with src_root_missing, which surfaces late and pathless (0152 outage).
    # : pass group_id so a git-integrated group resolves to its own
    # worktree (the work branch), not base(main). Must match _execute_run_inner's
    # resolution below — if the guard and the worker disagree on the folder, the
    # admission check passes against one tree while tests run in another.
    src_root_path = storage_paths.resolve_project_src_root(
        doc.get("project_id"),
        doc.get("branch") or "main",
        group_id=doc.get("group_id"),
    )
    if src_root_path is None or not src_root_path.is_dir():
        raise _http_error(
            422,
            "src_root_missing",
            doc_id=doc_id,
            detail=(
                f"project source mirror not found at {src_root_path}"
                if src_root_path is not None
                else "project row or project_name missing for src_root resolution"
            ),
        )

    content = _read_doc_content(doc)
    try:
        plan = parse_test_plan(content)
    except TestCaseParseError as exc:
        raise _http_error(422, exc.code, doc_id=doc_id, detail=exc.detail) from exc

    with _admission_lock:
        pending = db_test_runs.get_pending_failure_origin(doc_id)
        if pending is not None:
            raise _http_error(
                409, "failure_origin_pending", doc_id=doc_id, run_id=pending["run_id"]
            )
        running = db_test_runs.get_running_by_doc(doc_id)
        if running is not None:
            raise _http_error(
                409, "run_in_progress", doc_id=doc_id, run_id=running["run_id"]
            )
        run = db_test_runs.insert_run(
            doc_id=doc_id,
            revision_no=doc.get("revision_no") or 0,
            triggered_via=triggered_via,
            runner_id=runner_id,
            setup=plan["setup"],
            cases=plan["cases"],
            teardown=plan["teardown"],
            locale=locale,
        )

    _emit_started(doc, run)
    return _run_response(run)


def _run_response(run: dict) -> dict:
    return {
        "ok": True,
        "run_id": run["run_id"],
        "doc_id": run["doc_id"],
        "revision_no": run.get("revision_no"),
        "status": run.get("status"),
        "case_total": run.get("case_total"),
        "setup_total": run.get("setup_total") or 0,
        "teardown_total": run.get("teardown_total") or 0,
        "started_at": run.get("started_at"),
        "message": f"Test run {run['run_id']} started ({run.get('case_total', 0)} cases).",
    }
