"""CRUD for TS remote test execution runs."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from flowgate.infra.db.connection import get_store, now_iso


def _today_key() -> str:
    return datetime.fromisoformat(now_iso()).strftime("%Y%m%d")


def next_run_id() -> str:
    date_key = _today_key()
    row = get_store()._fetch_one(
        "SELECT COUNT(*) AS cnt FROM test_runs WHERE run_id LIKE ?",
        [f"trun_{date_key}_%"],
    )
    return f"trun_{date_key}_{(row['cnt'] if row else 0) + 1:06d}"


def get_run(run_id: str) -> Optional[dict]:
    return get_store()._fetch_one("SELECT * FROM test_runs WHERE run_id = ?", [run_id])


def get_running_by_doc(doc_id: str) -> Optional[dict]:
    # 'cancelling' is still an active row (the kill/cleanup hasn't
    # landed yet) — the concurrent-run gate must keep 409-ing until the terminal
    # 'cancelled' row appears. Only 'cancelled' — not 'running'/'cancelling' — allows
    # a fresh admission.
    return get_store()._fetch_one(
        "SELECT * FROM test_runs WHERE doc_id = ? AND status IN ('running', 'cancelling') "
        "ORDER BY created_at DESC LIMIT 1",
        [doc_id],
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
        "SELECT tr.* FROM test_runs tr JOIN documents d ON d.doc_id = tr.doc_id "
        "WHERE d.group_id = ? AND tr.status IN ('running', 'cancelling') "
        "ORDER BY tr.created_at DESC LIMIT 1",
        [group_id],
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
            "INSERT INTO test_runs "
            "(run_id, doc_id, revision_no, status, triggered_via, runner_id, "
            "case_total, case_passed, case_failed, error, picked_at, started_at, "
            "finished_at, port, locale, created_at) "
            "VALUES (?, ?, ?, 'running', ?, ?, ?, 0, 0, NULL, NULL, ?, NULL, NULL, ?, ?)",
            [run_id, doc_id, revision_no, triggered_via, runner_id, len(cases), now, locale, now],
        )
        if contract_version is not None:
            store._execute(
                "UPDATE test_runs SET contract_version = ?, result_meta = ? WHERE run_id = ?",
                [contract_version, result_meta, run_id],
            )
        for item in [*setup, *cases, *teardown]:
            store._execute(
                "INSERT INTO test_run_cases "
                "(run_id, kind, case_no, case_title, cmd, expect, assert_mode, result, "
                "exit_code, duration_ms, output_tail, actual, comparison_result, finished_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, NULL, NULL, NULL, NULL)",
                [
                    run_id,
                    item.get("kind") or "case",
                    item["case_no"],
                    item.get("title") or "",
                    item["cmd"],
                    item.get("expect") or "",
                    item.get("assert_mode"),
                ],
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
            "INSERT INTO test_runs "
            "(run_id, doc_id, revision_no, status, triggered_via, runner_id, "
            "case_total, case_passed, case_failed, error, picked_at, started_at, "
            "finished_at, port, locale, created_at, contract_version, overall, result_meta) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, 2, ?, ?)",
            [
                run_id, doc_id, revision_no, status, triggered_via, runner_id, len(rows),
                case_passed, case_failed, error, now, now, now, locale, now, overall,
                result_meta,
            ],
        )
        for row, meta in zip(rows, case_meta):
            store._execute(
                "INSERT INTO test_run_cases "
                "(run_id, kind, case_no, case_title, cmd, expect, assert_mode, result, "
                "exit_code, duration_ms, output_tail, actual, comparison_result, finished_at, "
                "case_status, case_meta) "
                "VALUES (?, 'case', ?, ?, '', ?, NULL, ?, NULL, NULL, NULL, ?, NULL, ?, ?, ?)",
                [
                    run_id,
                    row["case_id"],
                    row.get("title") or "",
                    row.get("expected") or "",
                    _SPEC_RESULT_TO_LEGACY.get(row.get("status") or ""),
                    row.get("actual") or None,
                    row.get("checked_at") or None,
                    row.get("status") or "NOT_RUN",
                    meta,
                ],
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
            "SELECT * FROM test_runs WHERE doc_id = ? AND contract_version = 2 "
            "ORDER BY created_at DESC, run_id DESC",
            [doc_id],
        )
    else:
        rows = get_store()._fetch_all(
            "SELECT * FROM test_runs WHERE doc_id = ? AND contract_version = 2 AND revision_no = ? "
            "ORDER BY created_at DESC, run_id DESC",
            [doc_id, revision_no],
        )
    return next((row for row in rows
                 if _run_kind(row) not in ("initialization", "spec_execution")), None)


def latest_by_doc(doc_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        "SELECT * FROM test_runs WHERE doc_id = ? ORDER BY created_at DESC, run_id DESC LIMIT 1",
        [doc_id],
    )


def latest_by_tsr_doc(tsr_doc_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        "SELECT * FROM test_runs WHERE tsr_doc_id = ? ORDER BY created_at DESC, run_id DESC LIMIT 1",
        [tsr_doc_id],
    )


def list_by_tsr_doc(tsr_doc_id: str) -> list[dict]:
    """the runs that wrote the report ``tsr_doc_id``, newest first (as ``list_by_doc`` orders a TS's runs)."""
    return get_store()._fetch_all(
        "SELECT * FROM test_runs WHERE tsr_doc_id = ? ORDER BY created_at DESC, run_id DESC",
        [tsr_doc_id],
    )


def set_run_tsr_doc(run_id: str, tsr_doc_id: str) -> None:
    get_store()._execute(
        "UPDATE test_runs SET tsr_doc_id = ? WHERE run_id = ?", [tsr_doc_id, run_id]
    )


def set_execution_case_result(*, case_row_id: int, status: str, actual: Optional[str],
                              case_meta: str) -> None:
    """one Case result of a live execution run, kept as it arrives.

    The run's Case row carries it until the run records its result record, so the report
    and the views show a finished Case while the remaining Cases still run.
    """
    get_store()._execute(
        "UPDATE test_run_cases SET case_status = ?, result = ?, actual = ?, case_meta = ?, "
        "finished_at = ? WHERE id = ?",
        [status, _SPEC_RESULT_TO_LEGACY.get(status), actual, case_meta, now_iso(), case_row_id],
    )


def set_case_meta(run_id: str, case_no: str, case_meta: str) -> int:
    """the stored meta of one case row of a result record (the review AI's result is kept in it). Rows changed."""
    return get_store()._execute_affected(
        "UPDATE test_run_cases SET case_meta = ? WHERE run_id = ? AND case_no = ? AND kind = 'case'",
        [case_meta, run_id, case_no],
    )


def mark_spec_report_failed(run_id: str) -> None:
    """A specification result whose TSR could not be written is not a gate pass
    (applied to 0549): terminal failed with a distinct error."""
    get_store()._execute(
        "UPDATE test_runs SET status = 'failed', error = 'report_assembly_failed' "
        "WHERE run_id = ? AND contract_version = 2",
        [run_id],
    )


def set_run_result_meta(run_id: str, result_meta: str) -> None:
    get_store()._execute(
        "UPDATE test_runs SET result_meta = ? WHERE run_id = ?", [result_meta, run_id]
    )


def list_by_doc(doc_id: str) -> list[dict]:
    return get_store()._fetch_all(
        "SELECT * FROM test_runs WHERE doc_id = ? ORDER BY created_at DESC, run_id DESC",
        [doc_id],
    )


def get_pending_failure_origin(doc_id: str) -> Optional[dict]:
    """Latest failed CODE run awaiting the dedicated classifier."""
    return get_store()._fetch_one(
        "SELECT * FROM test_runs WHERE doc_id = ? AND status = 'failed' "
        "AND failure_origin IS NULL AND error = 'failure_origin_pending' "
        "ORDER BY created_at DESC, run_id DESC LIMIT 1",
        [doc_id],
    )


def set_failure_origin_pending(run_id: str) -> None:
    get_store()._execute(
        "UPDATE test_runs SET error = 'failure_origin_pending' "
        "WHERE run_id = ? AND status = 'failed' AND failure_origin IS NULL",
        [run_id],
    )


def store_failure_origin(*, run_id: str, reviewer_id: str, classification: str,
                         findings_json: str, comment: Optional[str],
                         reviewed_at: str, ai_run_id: Optional[str] = None,
                         actual_provider_id: Optional[str] = None,
                         actual_provider_name: Optional[str] = None) -> None:
    """Atomically persist the classification and the classifier-run snapshot."""
    get_store()._execute(
        "UPDATE test_runs SET failure_origin = ?, failure_origin_reviewer_id = ?, "
        "failure_origin_findings = ?, failure_origin_comment = ?, "
        "failure_origin_reviewed_at = ?, failure_origin_ai_run_id = ?, "
        "failure_origin_actual_provider_id = ?, "
        "failure_origin_actual_provider_name = ?, error = NULL "
        "WHERE run_id = ? AND status = 'failed' AND failure_origin IS NULL",
        [
            classification, reviewer_id, findings_json, comment, reviewed_at,
            ai_run_id, actual_provider_id, actual_provider_name, run_id,
        ],
    )


def set_failure_origin_hold(run_id: str, reason: str) -> None:
    get_store()._execute(
        "UPDATE test_runs SET error = ? WHERE run_id = ? AND status = 'failed'",
        [reason, run_id],
    )


def list_failure_origin_recovery_candidates() -> list[dict]:
    """Newest durable classification state per TS for cold-start recovery."""
    rows = get_store()._fetch_all(
        "SELECT * FROM test_runs WHERE status = 'failed' AND "
        "(error = 'failure_origin_pending' OR "
        "(failure_origin IS NOT NULL AND (error IS NULL OR error = 'failure_origin_pending'))) "
        "ORDER BY created_at DESC, run_id DESC"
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
        "SELECT * FROM test_run_cases WHERE run_id = ? ORDER BY id ASC",
        [run_id],
    )


def pick_next_running() -> Optional[dict]:
    store = get_store()
    row = store._fetch_one(
        "SELECT * FROM test_runs WHERE status = 'running' AND picked_at IS NULL "
        "ORDER BY created_at ASC, run_id ASC LIMIT 1"
    )
    if row is None:
        return None
    picked_at = now_iso()
    store._execute(
        "UPDATE test_runs SET picked_at = ? WHERE run_id = ? AND picked_at IS NULL",
        [picked_at, row["run_id"]],
    )
    return get_run(row["run_id"])


def hold_run(run_id: str) -> None:
    """Keep a running row off the worker (its Group worktree is being made)."""
    get_store()._execute(
        "UPDATE test_runs SET picked_at = ? WHERE run_id = ? AND picked_at IS NULL",
        [now_iso(), run_id],
    )


def release_run(run_id: str) -> None:
    """Hand a held running row back to the worker."""
    get_store()._execute(
        "UPDATE test_runs SET picked_at = NULL WHERE run_id = ? AND status = 'running'",
        [run_id],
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
        "UPDATE test_run_cases SET result = ?, exit_code = ?, duration_ms = ?, "
        "output_tail = ?, actual = ?, comparison_result = ?, finished_at = ? WHERE id = ?",
        [result, exit_code, duration_ms, output_tail, actual, comparison_result, now_iso(), case_id],
    )


def update_case_observation(
    *,
    case_id: int,
    exit_code: Optional[int] = None,
    duration_ms: Optional[int] = None,
    output_tail: Optional[str] = None,
) -> None:
    get_store()._execute(
        "UPDATE test_run_cases SET exit_code = ?, duration_ms = ?, output_tail = ? "
        "WHERE id = ?",
        [exit_code, duration_ms, output_tail, case_id],
    )


def set_run_port(run_id: str, port: int) -> None:
    get_store()._execute(
        "UPDATE test_runs SET port = ? WHERE run_id = ?",
        [port, run_id],
    )


def set_run_source_root(run_id: str, source_root: str, source_root_kind: str) -> None:
    """Record the tree this run actually executed in.

    *source_root* is storage-root-relative; *source_root_kind* is 'worktree' or the
    reason the run fell back to the base project-branch tree. Written once, right
    after resolution, so the evidence exists even if the run later dies mid-way.
    """
    get_store()._execute(
        "UPDATE test_runs SET source_root = ?, source_root_kind = ? WHERE run_id = ?",
        [source_root, source_root_kind, run_id],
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
        "UPDATE test_runs SET status = ?, case_passed = ?, case_failed = ?, "
        "tsr_doc_id = COALESCE(?, tsr_doc_id), error = ?, finished_at = ? "
        "WHERE run_id = ? AND status = 'running'",
        [status, case_passed, case_failed, tsr_doc_id, error, now_iso(), run_id],
    )


def cas_running_to_cancelling(run_id: str) -> None:
    """Conditional 'running'→'cancelling' write. Caller must hold the per-run lock
    (test_run_service._get_run_lock) to use this as a true CAS — see finish_run."""
    get_store()._execute(
        "UPDATE test_runs SET status = 'cancelling' WHERE run_id = ? AND status = 'running'",
        [run_id],
    )


def cas_cancelling_to_cancelled(run_id: str, *, error: str = "cancelled_by_user") -> None:
    """Conditional 'cancelling'→'cancelled' terminal write. Same locking caveat as
    cas_running_to_cancelling; safe to call twice (second call is a no-op)."""
    get_store()._execute(
        "UPDATE test_runs SET status = 'cancelled', error = ?, finished_at = ? "
        "WHERE run_id = ? AND status = 'cancelling'",
        [error, now_iso(), run_id],
    )


def list_active_with_meta(key: str) -> list[dict]:
    """Queued, running or cancelling runs whose result meta has the JSON key ``key`` (a superset: the caller reads the
    meta itself)."""
    return get_store()._fetch_all(
        "SELECT run_id, doc_id, status, result_meta FROM test_runs WHERE status IN ('running', 'cancelling') "
        "AND result_meta LIKE ?", [f'%"{key}"%'])


def list_active_spec_runs() -> list[dict]:
    """Contract-2 runs still queued, running or cancelling (startup reap bookkeeping)."""
    return get_store()._fetch_all(
        "SELECT * FROM test_runs WHERE contract_version = 2 "
        "AND status IN ('running', 'cancelling') ORDER BY created_at ASC, run_id ASC"
    )


def mark_orphaned_running() -> int:
    """Startup reap: 'running' rows the crashed process never
    finished become failed/orphaned_by_restart as before; 'cancelling' rows — a
    cancel was accepted but cleanup never landed before the restart — become
    cancelled/cancelled_by_restart rather than being left stuck mid-cancel forever.
    Runs single-threaded at startup before the worker starts, so no lock is needed.
    """
    rows = get_store()._fetch_all(
        "SELECT run_id FROM test_runs WHERE status = 'running'"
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
        "SELECT run_id FROM test_runs WHERE status = 'cancelling'"
    )
    for row in cancelling_rows:
        cas_cancelling_to_cancelled(row["run_id"], error="cancelled_by_restart")
    return len(rows) + len(cancelling_rows)

def latest_spec_result(doc_id: str, revision_no: int, basis_id: str) -> Optional[dict]:
    import json
    if scenario_anchor(doc_id):
        return None
    rows = get_store()._fetch_all(
        "SELECT * FROM test_runs WHERE doc_id = ? AND contract_version = 2 "
        "AND revision_no = ? AND overall IS NOT NULL "
        "ORDER BY created_at DESC, run_id DESC", [doc_id, revision_no],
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
