"""CRUD for TS remote test execution runs."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_t = tables.test_runs.c
_c = tables.test_run_cases.c
_d = tables.documents.c


def _today_key() -> str:
    return datetime.fromisoformat(now_iso()).strftime("%Y%m%d")


def next_run_id() -> str:
    date_key = _today_key()
    row = get_store()._fetch_one(
        sa.select(sa.func.count().label("cnt")).select_from(tables.test_runs)
        .where(_t.run_id.like(f"trun_{date_key}_%"))
    )
    return f"trun_{date_key}_{(row['cnt'] if row else 0) + 1:06d}"


def get_run(run_id: str) -> Optional[dict]:
    return get_store()._fetch_one(sa.select(tables.test_runs).where(_t.run_id == run_id))


def get_running_by_doc(doc_id: str) -> Optional[dict]:
    # 'cancelling' is still an active row (the kill/cleanup hasn't
    # landed yet) — the concurrent-run gate must keep 409-ing until the terminal
    # 'cancelled' row appears. Only 'cancelled' — not 'running'/'cancelling' — allows
    # a fresh admission.
    return get_store()._fetch_one(
        sa.select(tables.test_runs).where(_t.doc_id == doc_id, _t.status.in_(["running", "cancelling"]))
        .order_by(_t.created_at.desc()).limit(1)
    )


def get_active_by_group(group_id: str) -> Optional[dict]:
    """The most recent still-running/cancelling run of ANY document in a group.

    (rejection: every OTHER document of the group must go inert too):
    ``get_running_by_doc`` answers the per-document admission gate, so it can only lock
    the tab the run was started from. The action bar has to go inert on every document of
    the group, so the same 'running'/'cancelling' predicate is asked group-wide here.
    """
    if not group_id:
        return None
    return get_store()._fetch_one(
        sa.select(tables.test_runs).join(tables.documents, _d.doc_id == _t.doc_id)
        .where(_d.group_id == group_id, _t.status.in_(["running", "cancelling"]))
        .order_by(_t.created_at.desc()).limit(1)
    )


def insert_run(
    *,
    doc_id: str,
    revision_no: int,
    triggered_via: str,
    runner_id: str,
    setup: list[dict] | None = None,
    cases: list[dict],
    teardown: list[dict] | None = None,
    locale: str | None = None,
    contract_version: int | None = None,
    result_meta: str | None = None,
) -> dict:
    store = get_store()
    run_id = next_run_id()
    now = now_iso()
    setup = setup or []
    teardown = teardown or []
    with store.transaction():
        store._execute(
            sa.insert(tables.test_runs).values(
                run_id=run_id, doc_id=doc_id, revision_no=revision_no, status="running",
                triggered_via=triggered_via, runner_id=runner_id, case_total=len(cases), case_passed=0,
                case_failed=0, error=None, picked_at=None, started_at=now, finished_at=None, port=None,
                locale=locale, created_at=now)
        )
        if contract_version is not None:
            store._execute(
                sa.update(tables.test_runs).where(_t.run_id == run_id)
                .values(contract_version=contract_version, result_meta=result_meta)
            )
        for item in [*setup, *cases, *teardown]:
            store._execute(
                sa.insert(tables.test_run_cases).values(
                    run_id=run_id,
                    kind=item.get("kind") or "case",
                    case_no=item["case_no"],
                    case_title=item.get("title") or "",
                    cmd=item["cmd"],
                    expect=item.get("expect") or "",
                    assert_mode=item.get("assert_mode"),
                    result=None, exit_code=None, duration_ms=None, output_tail=None, actual=None,
                    comparison_result=None, finished_at=None,
                )
            )
    run = get_run(run_id)  # type: ignore[assignment]
    if run is not None:
        run["setup_total"] = len(setup)
        run["teardown_total"] = len(teardown)
    return run  # type: ignore[return-value]


_SPEC_RESULT_TO_LEGACY = {"PASS": "pass", "FAIL": "fail"}


def insert_spec_run(
    *,
    doc_id: str,
    revision_no: int,
    triggered_via: str,
    runner_id: str,
    rows: list[dict],
    status: str,
    overall: str,
    result_meta: str,
    case_passed: int,
    case_failed: int,
    error: Optional[str],
    locale: Optional[str],
    case_meta: list[str],
) -> dict:
    """Record one specification-TS result submission as a terminal run.

    A contract-2 run never executes anything on this server, so it is born terminal:
    ``status`` is passed/failed, ``picked_at`` is stamped, and TestRunWorker's
    ``status='running' AND picked_at IS NULL`` pick can never select it. The per-case
    verdict lives in ``case_status`` (PASS/FAIL/BLOCKED/NOT_RUN); the legacy ``result``
    column only carries the two values its CHECK allows (pass/fail) and stays NULL for
    BLOCKED/NOT_RUN, so every legacy reader keeps reading a valid row.
    """
    store = get_store()
    run_id = next_run_id()
    now = now_iso()
    with store.transaction():
        store._execute(
            sa.insert(tables.test_runs).values(
                run_id=run_id, doc_id=doc_id, revision_no=revision_no, status=status,
                triggered_via=triggered_via, runner_id=runner_id, case_total=len(rows),
                case_passed=case_passed, case_failed=case_failed, error=error, picked_at=now, started_at=now,
                finished_at=now, port=None, locale=locale, created_at=now, contract_version=2, overall=overall,
                result_meta=result_meta)
        )
        for row, meta in zip(rows, case_meta):
            store._execute(
                sa.insert(tables.test_run_cases).values(
                    run_id=run_id,
                    kind="case",
                    case_no=row["case_id"],
                    case_title=row.get("title") or "",
                    cmd="",
                    expect=row.get("expected") or "",
                    assert_mode=None,
                    result=_SPEC_RESULT_TO_LEGACY.get(row.get("status") or ""),
                    exit_code=None, duration_ms=None, output_tail=None,
                    actual=row.get("actual") or None,
                    comparison_result=None,
                    finished_at=row.get("checked_at") or None,
                    case_status=row.get("status") or "NOT_RUN",
                    case_meta=meta,
                )
            )
    return get_run(run_id)  # type: ignore[return-value]


def _run_kind(row: dict) -> Optional[str]:
    import json
    try:
        meta = json.loads(row.get("result_meta") or "{}")
    except (TypeError, ValueError):
        return None
    return meta.get("run_kind") if isinstance(meta, dict) else None


def _is_initialization(row: dict) -> bool:
    """a zero-result initialization run left by approvals before 0684.

    Kept as history, never read as an attempt, a recent failure or a result.
    """
    return _run_kind(row) == "initialization"


def scenario_anchor(doc_id: str) -> bool:
    """``doc_id`` anchors a test card's scenario: its records live in the scenario tables, and the revision records
    kept before its migration are history read by the migration only. The revision lookups serve a v0.1 TS only."""
    from flowgate.delivery.verify.repository import scenario_store
    return bool(doc_id) and scenario_store.get_scenario_by_anchor(doc_id) is not None


def latest_spec_run(doc_id: str, revision_no: Optional[int] = None) -> Optional[dict]:
    """Newest contract-2 result record for a TS (optionally for one TS revision). None for a test card's scenario
    (``scenario_anchor``).

    an execution run (``run_kind=spec_execution``) is not a result record -- its
    results are recorded as a run of their own -- so a just-admitted or live run never
    hides the earlier record its report keeps for the Cases it does not run.
    """
    if scenario_anchor(doc_id):
        return None
    if revision_no is None:
        rows = get_store()._fetch_all(
            sa.select(tables.test_runs).where(_t.doc_id == doc_id, _t.contract_version == 2)
            .order_by(_t.created_at.desc(), _t.run_id.desc())
        )
    else:
        rows = get_store()._fetch_all(
            sa.select(tables.test_runs)
            .where(_t.doc_id == doc_id, _t.contract_version == 2, _t.revision_no == revision_no)
            .order_by(_t.created_at.desc(), _t.run_id.desc())
        )
    return next((row for row in rows
                 if _run_kind(row) not in ("initialization", "spec_execution")), None)


def latest_by_doc(doc_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.test_runs).where(_t.doc_id == doc_id)
        .order_by(_t.created_at.desc(), _t.run_id.desc()).limit(1)
    )


def latest_by_tsr_doc(tsr_doc_id: str) -> Optional[dict]:
    # The column is nullable and ``== None`` would match a stored NULL: a missing report id matches no row.
    reported = sa.null() if tsr_doc_id is None else _t.tsr_doc_id == tsr_doc_id
    return get_store()._fetch_one(
        sa.select(tables.test_runs).where(reported)
        .order_by(_t.created_at.desc(), _t.run_id.desc()).limit(1)
    )


def list_by_tsr_doc(tsr_doc_id: str) -> list[dict]:
    """the runs that wrote the report ``tsr_doc_id``, newest first (as ``list_by_doc`` orders a TS's runs)."""
    # Same as latest_by_tsr_doc: a missing report id matches no row.
    reported = sa.null() if tsr_doc_id is None else _t.tsr_doc_id == tsr_doc_id
    return get_store()._fetch_all(
        sa.select(tables.test_runs).where(reported).order_by(_t.created_at.desc(), _t.run_id.desc())
    )


def set_run_tsr_doc(run_id: str, tsr_doc_id: str) -> None:
    get_store()._execute(
        sa.update(tables.test_runs).where(_t.run_id == run_id).values(tsr_doc_id=tsr_doc_id)
    )


def set_execution_case_result(*, case_row_id: int, status: str, actual: Optional[str],
                              case_meta: str) -> None:
    """one Case result of a live execution run, kept as it arrives.

    The run's Case row carries it until the run records its result record, so the report
    and the views show a finished Case while the remaining Cases still run.
    """
    get_store()._execute(
        sa.update(tables.test_run_cases).where(_c.id == case_row_id)
        .values(case_status=status, result=_SPEC_RESULT_TO_LEGACY.get(status), actual=actual,
                case_meta=case_meta, finished_at=now_iso())
    )


def set_case_meta(run_id: str, case_no: str, case_meta: str) -> int:
    """the stored meta of one case row of a result record (the review AI's result is kept in it). Rows changed."""
    return get_store()._execute_affected(
        sa.update(tables.test_run_cases)
        .where(_c.run_id == run_id, _c.case_no == case_no, _c.kind == "case")
        .values(case_meta=case_meta)
    )


def mark_spec_report_failed(run_id: str) -> None:
    """A specification result whose TSR could not be written is not a gate pass
    (applied to 0549): terminal failed with a distinct error."""
    get_store()._execute(
        sa.update(tables.test_runs).where(_t.run_id == run_id, _t.contract_version == 2)
        .values(status="failed", error="report_assembly_failed")
    )


def set_run_result_meta(run_id: str, result_meta: str) -> None:
    get_store()._execute(
        sa.update(tables.test_runs).where(_t.run_id == run_id).values(result_meta=result_meta)
    )


def list_by_doc(doc_id: str) -> list[dict]:
    return get_store()._fetch_all(
        sa.select(tables.test_runs).where(_t.doc_id == doc_id)
        .order_by(_t.created_at.desc(), _t.run_id.desc())
    )


def get_pending_failure_origin(doc_id: str) -> Optional[dict]:
    """Latest failed CODE run awaiting the dedicated classifier."""
    return get_store()._fetch_one(
        sa.select(tables.test_runs)
        .where(_t.doc_id == doc_id, _t.status == "failed", _t.failure_origin.is_(None),
               _t.error == "failure_origin_pending")
        .order_by(_t.created_at.desc(), _t.run_id.desc()).limit(1)
    )


def set_failure_origin_pending(run_id: str) -> None:
    get_store()._execute(
        sa.update(tables.test_runs)
        .where(_t.run_id == run_id, _t.status == "failed", _t.failure_origin.is_(None))
        .values(error="failure_origin_pending")
    )


def store_failure_origin(*, run_id: str, reviewer_id: str, classification: str,
                         findings_json: str, comment: Optional[str],
                         reviewed_at: str, ai_run_id: Optional[str] = None,
                         actual_provider_id: Optional[str] = None,
                         actual_provider_name: Optional[str] = None) -> None:
    """Atomically persist the classification and the classifier-run snapshot."""
    get_store()._execute(
        sa.update(tables.test_runs)
        .where(_t.run_id == run_id, _t.status == "failed", _t.failure_origin.is_(None))
        .values(failure_origin=classification, failure_origin_reviewer_id=reviewer_id,
                failure_origin_findings=findings_json, failure_origin_comment=comment,
                failure_origin_reviewed_at=reviewed_at, failure_origin_ai_run_id=ai_run_id,
                failure_origin_actual_provider_id=actual_provider_id,
                failure_origin_actual_provider_name=actual_provider_name, error=None)
    )


def set_failure_origin_hold(run_id: str, reason: str) -> None:
    get_store()._execute(
        sa.update(tables.test_runs).where(_t.run_id == run_id, _t.status == "failed").values(error=reason)
    )


def list_failure_origin_recovery_candidates() -> list[dict]:
    """Newest durable classification state per TS for cold-start recovery."""
    rows = get_store()._fetch_all(
        sa.select(tables.test_runs)
        .where(_t.status == "failed",
               sa.or_(_t.error == "failure_origin_pending",
                      sa.and_(_t.failure_origin.is_not(None),
                              sa.or_(_t.error.is_(None), _t.error == "failure_origin_pending"))))
        .order_by(_t.created_at.desc(), _t.run_id.desc())
    )
    seen: set[str] = set()
    result = []
    for row in rows:
        if row["doc_id"] not in seen:
            seen.add(row["doc_id"])
            result.append(row)
    return result


def list_cases(run_id: str) -> list[dict]:
    return get_store()._fetch_all(
        sa.select(tables.test_run_cases).where(_c.run_id == run_id).order_by(_c.id)
    )


def pick_next_running() -> Optional[dict]:
    store = get_store()
    row = store._fetch_one(
        sa.select(tables.test_runs).where(_t.status == "running", _t.picked_at.is_(None))
        .order_by(_t.created_at, _t.run_id).limit(1)
    )
    if row is None:
        return None
    picked_at = now_iso()
    store._execute(
        sa.update(tables.test_runs).where(_t.run_id == row["run_id"], _t.picked_at.is_(None))
        .values(picked_at=picked_at)
    )
    return get_run(row["run_id"])


def hold_run(run_id: str) -> None:
    """Keep a running row off the worker (its Group worktree is being made)."""
    get_store()._execute(
        sa.update(tables.test_runs).where(_t.run_id == run_id, _t.picked_at.is_(None))
        .values(picked_at=now_iso())
    )


def release_run(run_id: str) -> None:
    """Hand a held running row back to the worker."""
    get_store()._execute(
        sa.update(tables.test_runs).where(_t.run_id == run_id, _t.status == "running").values(picked_at=None)
    )


def mark_case_finished(
    *,
    case_id: int,
    result: str,
    exit_code: Optional[int],
    duration_ms: int,
    output_tail: str,
    actual: Optional[str] = None,
    comparison_result: Optional[str] = None,
) -> None:
    get_store()._execute(
        sa.update(tables.test_run_cases).where(_c.id == case_id)
        .values(result=result, exit_code=exit_code, duration_ms=duration_ms, output_tail=output_tail,
                actual=actual, comparison_result=comparison_result, finished_at=now_iso())
    )


def update_case_observation(
    *,
    case_id: int,
    exit_code: Optional[int] = None,
    duration_ms: Optional[int] = None,
    output_tail: Optional[str] = None,
) -> None:
    get_store()._execute(
        sa.update(tables.test_run_cases).where(_c.id == case_id)
        .values(exit_code=exit_code, duration_ms=duration_ms, output_tail=output_tail)
    )


def set_run_port(run_id: str, port: int) -> None:
    get_store()._execute(
        sa.update(tables.test_runs).where(_t.run_id == run_id).values(port=port)
    )


def set_run_source_root(run_id: str, source_root: str, source_root_kind: str) -> None:
    """Record the tree this run actually executed in.

    *source_root* is storage-root-relative; *source_root_kind* is 'worktree' or the
    reason the run fell back to the base project-branch tree. Written once, right
    after resolution, so the evidence exists even if the run later dies mid-way.
    """
    get_store()._execute(
        sa.update(tables.test_runs).where(_t.run_id == run_id)
        .values(source_root=source_root, source_root_kind=source_root_kind)
    )


def finish_run(
    *,
    run_id: str,
    status: str,
    case_passed: int = 0,
    case_failed: int = 0,
    tsr_doc_id: Optional[str] = None,
    error: Optional[str] = None,
) -> None:
    """Terminal write for a natural completion (setup_failed/passed/failed).

    Gated to rows still 'running' (risk 2): once a cancel has moved a run to
    'cancelling'/'cancelled', a racing natural completion must not resurrect it as
    passed/failed. This WHERE clause is a real guard at the SQL level regardless of
    FlowGateStore._execute's missing affected-row count — it just does not by itself
    tell the caller which side won a race. Callers that need to branch on the outcome
    must serialize with test_run_service._get_run_lock(run_id) around this call.

    a contract-2 run linked to the report it opened at admission keeps that
    link when it finishes without assembling one (``tsr_doc_id`` None keeps the column).
    """
    get_store()._execute(
        sa.update(tables.test_runs).where(_t.run_id == run_id, _t.status == "running")
        .values(status=status, case_passed=case_passed, case_failed=case_failed,
                tsr_doc_id=sa.func.coalesce(tsr_doc_id, _t.tsr_doc_id), error=error, finished_at=now_iso())
    )


def cas_running_to_cancelling(run_id: str) -> None:
    """Conditional 'running'→'cancelling' write. Caller must hold the per-run lock
    (test_run_service._get_run_lock) to use this as a true CAS — see finish_run."""
    get_store()._execute(
        sa.update(tables.test_runs).where(_t.run_id == run_id, _t.status == "running")
        .values(status="cancelling")
    )


def cas_cancelling_to_cancelled(run_id: str, *, error: str = "cancelled_by_user") -> None:
    """Conditional 'cancelling'→'cancelled' terminal write. Same locking caveat as
    cas_running_to_cancelling; safe to call twice (second call is a no-op)."""
    get_store()._execute(
        sa.update(tables.test_runs).where(_t.run_id == run_id, _t.status == "cancelling")
        .values(status="cancelled", error=error, finished_at=now_iso())
    )


def list_active_with_meta(key: str) -> list[dict]:
    """Queued, running or cancelling runs whose result meta has the JSON key ``key`` (a superset: the caller reads the
    meta itself)."""
    return get_store()._fetch_all(
        sa.select(_t.run_id, _t.doc_id, _t.status, _t.result_meta)
        .where(_t.status.in_(["running", "cancelling"]), _t.result_meta.like(f'%"{key}"%')))


def list_active_spec_runs() -> list[dict]:
    """Contract-2 runs still queued, running or cancelling (startup reap bookkeeping)."""
    return get_store()._fetch_all(
        sa.select(tables.test_runs).where(_t.contract_version == 2, _t.status.in_(["running", "cancelling"]))
        .order_by(_t.created_at, _t.run_id)
    )


def mark_orphaned_running() -> int:
    """Startup reap: 'running' rows the crashed process never
    finished become failed/orphaned_by_restart as before; 'cancelling' rows — a
    cancel was accepted but cleanup never landed before the restart — become
    cancelled/cancelled_by_restart rather than being left stuck mid-cancel forever.
    Runs single-threaded at startup before the worker starts, so no lock is needed.
    """
    rows = get_store()._fetch_all(
        sa.select(_t.run_id).where(_t.status == "running")
    )
    for row in rows:
        finish_run(
            run_id=row["run_id"],
            status="failed",
            case_passed=0,
            case_failed=0,
            error="orphaned_by_restart",
        )
    cancelling_rows = get_store()._fetch_all(
        sa.select(_t.run_id).where(_t.status == "cancelling")
    )
    for row in cancelling_rows:
        cas_cancelling_to_cancelled(row["run_id"], error="cancelled_by_restart")
    return len(rows) + len(cancelling_rows)

def latest_spec_result(doc_id: str, revision_no: int, basis_id: str) -> Optional[dict]:
    import json
    if scenario_anchor(doc_id):
        return None
    rows = get_store()._fetch_all(
        sa.select(tables.test_runs)
        .where(_t.doc_id == doc_id, _t.contract_version == 2, _t.revision_no == revision_no,
               _t.overall.is_not(None))
        .order_by(_t.created_at.desc(), _t.run_id.desc())
    )
    for row in rows:
        try:
            meta = json.loads(row.get("result_meta") or "{}")
        except (TypeError, ValueError):
            continue
        if meta.get("run_kind") == "initialization":
            continue  # zero results is no result
        if meta.get("basis_id") == basis_id and not meta.get("stale"):
            return row
    return None
