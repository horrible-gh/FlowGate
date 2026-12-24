"""Run events sent to the screen, and the notice of a failed chain."""
from __future__ import annotations

import json
from typing import Optional

import sqlalchemy as sa

from flowgate.account.identity.repository.users import SYSTEM_USER_ID
from flowgate.delivery.verify.runs.run_state import (
    _broadcast, db_docs, db_test_runs, logger, test_spec_service,
)
from flowgate.delivery.verify.runs.tsr_report import (
    _settle_execution_tsr,
)
from flowgate.infra.db import tables

_w = tables.workflow_events.c


def _continuation_token_for_doc(doc: dict, run: Optional[dict] = None) -> Optional[dict]:
    """Return the consumed unmanned-chain token, never an ordinary/manual token."""
    if run is not None and run.get("triggered_via") in ("ui", "chat"):
        return None
    try:
        from flowgate.account.identity.repository import tokens as db_tokens

        token_rec = db_tokens.get_latest_consumed_by_scope_doc_ref(
            "test_run", doc["doc_id"]
        )
        if token_rec is not None and token_rec.get("continuation_target_seq") is not None:
            return token_rec
    except Exception:
        logger.warning("test-run continuation lookup failed", exc_info=True)
    return None


def _maybe_notify_chain_failure(
    doc: dict, run: dict, *, auto_reopen: Optional[dict] = None
) -> None:
    """Emit one persistent failure signal for an unmanned-chain terminal run."""
    try:
        from flowgate.flow.workflow.pipeline import event_logger

        token_rec = _continuation_token_for_doc(doc, run)
        if token_rec is None:
            return
        actor_user_id = token_rec.get("issued_to") or SYSTEM_USER_ID
        doc_row = db_docs.get_by_id(doc["doc_id"]) or {}
        # Worker completion may be delivered twice. Keep the persistent failure feed
        # once-per-run even when the state-transition hook correctly no-ops the duplicate.
        try:
            from flowgate.infra.db.connection import get_store

            event_run_id = run.get("run_id")
            existing = get_store()._fetch_one(
                sa.select(_w.id)
                .where(_w.event_type == "continuous_work_failed",
                       _w.metadata.like(f'%"run_id": "{event_run_id}"%'))
                .order_by(_w.id.desc()).limit(1)
            )
            if existing is not None:
                return
        except Exception:
            pass
        extra = None
        target_seq = token_rec.get("continuation_target_seq")
        if auto_reopen is not None:
            target_seq = auto_reopen.get("target_seq")
            extra = {
                "auto_reopened": bool(auto_reopen.get("auto_reopened")),
                "target_doc_id": auto_reopen.get("target_doc_id") or doc.get("doc_id"),
                "auto_reopen_skipped": auto_reopen.get("auto_reopen_skipped"),
            }
        event_logger.log_continuous_work_failed(
            project_id=doc.get("project_id"),
            actor_user_id=actor_user_id,
            document_id=doc_row.get("id"),
            doc_id=doc["doc_id"],
            group_id=doc.get("group_id"),
            run_id=run.get("run_id"),
            case_passed=run.get("case_passed"),
            case_failed=run.get("case_failed"),
            error=run.get("error"),
            target_seq=target_seq,
            extra=extra,
        )
    except Exception:
        logger.warning(
            "continuous_work_failed signal failed for run %s (ignored)",
            run.get("run_id"), exc_info=True,
        )


def _emit_auto_reopen_refresh(doc: dict, run: dict, result: dict) -> None:
    """Refresh every watching browser only after the rework transaction committed.

    Carries the reason code (not a rendered sentence) so the client localizes the
    "returned to the pre-approval step" notice from its own locale bundle.
    """
    _broadcast(
        "group_view_refresh",
        doc,
        {
            "group_id": doc.get("group_id"),
            "reason": "test_run_code_failure_auto_reopen",
            "doc_id": result.get("target_doc_id") or doc.get("doc_id"),
            "target_seq": result.get("target_seq"),
            "run_id": run.get("run_id"),
        },
    )




def _emit_started(doc: dict, run: dict) -> None:
    if run.get("contract_version") == test_spec_service.CONTRACT_SPEC:
        from flowgate.flow.workflow.repository import events as db_events
        meta = test_spec_service.load_result_meta(run.get("result_meta"))
        db_events.insert_event(doc["doc_id"], "test_spec_execution_started",
                               note=json.dumps({"run_id": run["run_id"],
                                                "basis_id": meta.get("basis_id"),
                                                "case_ids": meta.get("selected_case_ids"),
                                                "actor": run.get("runner_id")}, ensure_ascii=False))
    items = db_test_runs.list_cases(run["run_id"])
    _broadcast(
        "test_run_started",
        doc,
        {
            "doc_id": doc["doc_id"],
            "run_id": run["run_id"],
            "case_total": run.get("case_total"),
            "setup_total": run.get("setup_total")
            if run.get("setup_total") is not None
            else len([item for item in items if (item.get("kind") or "") in {"setup", "service", "wait"}]),
            "teardown_total": run.get("teardown_total")
            if run.get("teardown_total") is not None
            else len([item for item in items if (item.get("kind") or "") == "teardown"]),
        },
    )


def _emit_stage_finished(
    doc: dict,
    run: dict,
    stage: str,
    *,
    ok: bool,
    total: int,
    failed: int,
    duration_ms: int,
    failed_step: Optional[str] = None,
) -> None:
    payload = {
        "doc_id": doc["doc_id"],
        "run_id": run["run_id"],
        "stage": stage,
        "ok": ok,
        "steps_total": total,
        "steps_failed": failed,
        "duration_ms": duration_ms,
    }
    if failed_step:
        payload["failed_step"] = failed_step
    _broadcast("test_stage_finished", doc, payload)


def _emit_case_finished(doc: dict, run: dict, case: dict, idx: int, total: int) -> None:
    _broadcast(
        "test_case_finished",
        doc,
        {
            "doc_id": doc["doc_id"],
            "run_id": run["run_id"],
            "case_no": case.get("case_no"),
            "case_title": case.get("case_title"),
            "case_index": idx,
            "case_total": total,
            "result": case.get("result"),
            "exit_code": case.get("exit_code"),
            "duration_ms": case.get("duration_ms"),
        },
    )


def _emit_phase(doc: dict, run: dict, phase: str) -> None:
    """queued → preparing → executing → finalizing, as it happens."""
    _broadcast("test_run_phase", doc, {"doc_id": doc["doc_id"], "run_id": run["run_id"],
                                       "phase": phase})


def _emit_finished(doc: dict, run: dict, tsr_doc_id: Optional[str]) -> None:
    if run.get("contract_version") == test_spec_service.CONTRACT_SPEC:
        _settle_execution_tsr(doc, db_test_runs.get_run(run["run_id"]) or run)
        from flowgate.flow.workflow.repository import events as db_events
        meta = test_spec_service.load_result_meta(run.get("result_meta"))
        kind = meta.get("run_kind")
        event = ("test_spec_execution_cancelled" if run.get("status") == "cancelled" else
                 "test_spec_execution_completed" if kind == "spec_execution" else
                 "test_spec_result_recorded")
        db_events.insert_event(doc["doc_id"], event,
                               note=json.dumps({"run_id": run["run_id"],
                                                "basis_id": meta.get("basis_id"),
                                                "tsr_doc_id": tsr_doc_id,
                                                "overall": run.get("overall"),
                                                "status": run.get("status"),
                                                "actor": run.get("runner_id")}, ensure_ascii=False))
    _broadcast(
        "test_run_finished",
        doc,
        {
            "doc_id": doc["doc_id"],
            "run_id": run["run_id"],
            "status": run.get("status"),
            "case_total": run.get("case_total"),
            "case_passed": run.get("case_passed"),
            "case_failed": run.get("case_failed"),
            "error": run.get("error"),
            "tsr_doc_id": tsr_doc_id,
        },
    )
    _broadcast(
        "group_view_refresh",
        doc,
        {"group_id": doc.get("group_id"), "reason": "test_run_finished"},
    )
