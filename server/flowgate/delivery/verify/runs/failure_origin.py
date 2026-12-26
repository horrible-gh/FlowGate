"""Failure origin branch: reopening the scenario after a failed run, also after a restart."""
from __future__ import annotations

from typing import Optional

from flowgate.account.identity.repository.users import known_user_id
from flowgate.delivery.verify.runs.run_state import (
    MAX_CODE_REWORK_CYCLES, db_docs, db_test_runs, engine_recipe_service, logger,
)
from flowgate.delivery.verify.runs.run_events import (
    _emit_auto_reopen_refresh, _maybe_notify_chain_failure,
)
from flowgate.delivery.verify.runs.run_view import (
    count_code_rework_cycles,
)


def resume_failure_origin_branch(doc: dict, run: dict) -> dict:
    """Continue the exact classified failed run; safe to replay after restart."""
    classification = run.get("failure_origin")
    if run.get("doc_id") != doc.get("doc_id") or not classification:
        return {"continued": False, "hold_reason": "failure_origin_target_mismatch"}
    if classification == "hold":
        db_test_runs.set_failure_origin_hold(run["run_id"], "failure_origin_hold")
        return {"continued": False, "hold_reason": "failure_origin_hold", "run_id": run["run_id"]}
    if classification == "product_defect" and count_code_rework_cycles(doc["doc_id"]) >= MAX_CODE_REWORK_CYCLES:
        db_test_runs.set_failure_origin_hold(run["run_id"], "test_code_rework_exhausted")
        return {"continued": False, "hold_reason": "test_code_rework_exhausted", "run_id": run["run_id"]}
    reason = (
        "test_run_product_defect_rework"
        if classification == "product_defect"
        else "test_run_test_defect_rework"
    )
    from flowgate.delivery.report.review import failure_origin_review as failure_origin_review_service

    rework_instruction = failure_origin_review_service.build_rework_instruction(
        classification=classification, doc=doc, run=run,
        items=db_test_runs.list_cases(run["run_id"]),
    )
    reopened = _auto_reopen_failed_scenario(doc, run, reason, rework_instruction=rework_instruction)
    if not reopened.get("auto_reopened") and reopened.get("auto_reopen_skipped") != "duplicate_completion":
        db_test_runs.set_failure_origin_hold(
            run["run_id"], "failure_origin_reopen_conflict:"
            + str(reopened.get("auto_reopen_skipped") or "unknown")
        )
        return {"continued": False, "hold_reason": "failure_origin_reopen_conflict", **reopened}
    return {"continued": True, "rework_kind": classification, **reopened}


def _handle_terminal_case_failure(doc: dict, run: dict, items: list[dict]) -> dict | None:
    """Classification precedes reopen for continuous CODE failures."""
    failure_kind = engine_recipe_service.classify_failure(run, items)
    recovery = engine_recipe_service.handle_run_failure(doc, run, items)
    auto_reopen = None
    if failure_kind == engine_recipe_service.CODE:
        if recovery == engine_recipe_service.CODE:
            db_test_runs.set_failure_origin_pending(run["run_id"])
            try:
                from flowgate.delivery.report.review import failure_origin_review as failure_origin_review_service
                failure_origin_review_service.dispatch_failure_origin_review(
                    doc=doc, run=run, issued_to=known_user_id(run.get("runner_id"), doc.get("owner_id")),
                    api_base_url="/flowgate/api/v1",
                )
            except Exception:
                logger.warning("failure-origin invocation issuance failed for %s", run.get("run_id"), exc_info=True)
                db_test_runs.set_failure_origin_hold(run["run_id"], "failure_origin_invoke_error")
            return {"classification_pending": True, "run_id": run["run_id"]}
        if recovery == "skip":
            auto_reopen = _auto_reopen_failed_scenario(doc, run, "test_run_code_failure")
        elif recovery == "error":
            db_test_runs.set_failure_origin_hold(run["run_id"], "failure_origin_recovery_error")
            _maybe_notify_chain_failure(
                doc, {**run, "error": "failure_origin_recovery_error"},
                auto_reopen={"auto_reopened": False, "hold_reason": "failure_origin_recovery_error"},
            )
            return {"hold_reason": "failure_origin_recovery_error", "run_id": run["run_id"]}
    if recovery not in ("repair", "escalated"):
        _maybe_notify_chain_failure(doc, run, auto_reopen=auto_reopen)
    return auto_reopen


def _handle_setup_stage_failure(doc: dict, run: dict, items: list[dict]) -> dict | None:
    """Route a setup-stage abort — the run never reached a single test case.

    treats this as the canonical INFRA case, and for an unmanned chain
    that is still right: the recovery loop re-fires it up to the cap and owns the signal, so
    nothing is rewound while it is working (completion criterion 3).

    What that left uncovered is every manual run, and it is the only failure the reporter ever
    reproduced: 15 consecutive runs of test.test.0042.0006-TS on the preview server ended with
    error='setup_failed', case_passed=0, case_failed=0. handle_run_failure returns "skip" for a
    manual run, so nothing at all happened — the test-scenario instruction stayed approved, the strip
    stayed parked on the empty test-report slot and the action bar stayed empty. But the setup
    commands are authored in the TS document itself (its setup section), so a setup step that
    exits non-zero is a defect in the test scenario — exactly the document the user has to edit
    and re-approve. It gets the same rewind as a RED. the earlier implementation had put this branch out of
    scope; that exclusion is what made the feature invisible in practice.
    """
    recovery = engine_recipe_service.handle_run_failure(doc, run, items)
    if recovery in ("repair", "escalated"):
        return None                                # unmanned repair loop owns this failure
    auto_reopen = _auto_reopen_failed_scenario(doc, run, "test_run_setup_failure")
    # Gap A: surface the silent stop (best-effort).
    _maybe_notify_chain_failure(doc, run, auto_reopen=auto_reopen)
    return auto_reopen


def _auto_reopen_failed_scenario(
    doc: dict, run: dict, reason: str, rework_instruction: Optional[str] = None
) -> dict:
    """Send one failed test-scenario instruction back to its pre-approval state through the shared Time Machine."""
    try:
        from flowgate.flow.workflow.decision import rework as workflow_rework_service
        from flowgate.workspace.document.core.mutation_policy import system_principal

        actor_user_id = known_user_id(run.get("runner_id"), doc.get("owner_id"))
        auto_reopen = workflow_rework_service.auto_reopen_failed_ts(
            ts_doc_id=doc["doc_id"],
            target_seq=doc.get("seq"),
            actor_user_id=actor_user_id,
            reason=reason,
            run_id=run["run_id"],
            mutation_context=system_principal(
                user_id=actor_user_id,
                group_id=doc.get("group_id"),
                run_id=run["run_id"],
            ),
            rework_instruction=rework_instruction,
        )
    except Exception:
        logger.warning(
            "automatic TS reopen failed for run %s (ignored)",
            run.get("run_id"),
            exc_info=True,
        )
        auto_reopen = {
            "auto_reopened": False,
            "target_doc_id": doc.get("doc_id"),
            "target_seq": doc.get("seq"),
            "run_id": run.get("run_id"),
            "auto_reopen_skipped": "auto_reopen_error",
        }
    if not auto_reopen.get("auto_reopened"):
        # A skip is the one outcome that looks exactly like "the feature is not there":
        # the TS stays approved and nothing is emitted. A manual run carries no
        # continuation token, so the reason never reaches the failure feed either —
        # record it here so a silent no-op is always diagnosable from the server log.
        logger.warning(
            "automatic TS reopen skipped for run %s on %s: %s",
            run.get("run_id"),
            doc.get("doc_id"),
            auto_reopen.get("auto_reopen_skipped"),
        )
    else:
        # _emit_finished already broadcast this run's paired group_view_refresh BEFORE the
        # rewind ran, so every open browser has re-read the pre-rewind state: the TS still
        # renders as approved even though the row is now pending_review. That stale screen
        # is the whole visible feature, so the post-commit refresh belongs on BOTH paths —
        # the unmanned chain is watched too, and it never reloads by hand.
        _emit_auto_reopen_refresh(doc, run, auto_reopen)
    return auto_reopen


def _resume_failure_origin_after_restart() -> None:
    """Recover pending/classified CODE state without selecting a different failed run."""
    from flowgate.delivery.report.review import failure_origin_review as failure_origin_review_service

    for run in db_test_runs.list_failure_origin_recovery_candidates():
        doc = db_docs.get_by_id(run.get("doc_id"))
        if doc is None:
            continue
        if run.get("failure_origin"):
            resume_failure_origin_branch(doc, run)
            continue
        try:
            failure_origin_review_service.dispatch_failure_origin_review(
                doc=doc, run=run,
                issued_to=known_user_id(run.get("runner_id"), doc.get("owner_id")),
                api_base_url="/flowgate/api/v1",
            )
        except Exception:
            logger.warning("failure-origin restart issuance failed for %s", run.get("run_id"), exc_info=True)
