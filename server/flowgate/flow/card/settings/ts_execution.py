"""Complete a TS execution from recorded cases and the server report, never worker markdown."""
import sqlalchemy as sa

from flowgate.workspace.document.repository import documents
from flowgate.delivery.verify.repository import ts_runs as test_runs
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.engine.run.apply import load_context
from flowgate.flow.card.settings.runtime import run_reads, run_steps, question_reads
from flowgate.flow.card.settings.stages import assignment as stages
from flowgate.flow.card.settings import test_cycle
from flowgate.infra.db import tables
from flowgate.shared import locale as request_locale

_a = tables.graph_node_attempts.c
_x = tables.graph_attempt_runs.c


def report_ready(report):
    """The report is a finished result: every case of the newest run has its result and the v0.2 test gate opens
    (a recorded FAIL is finished, ``gates.tsr_refusal``)."""
    from flowgate.flow.card.completion import gates
    ts_id = report.get("target_id") or report.get("triggered_by")
    latest = test_runs.latest_by_doc(ts_id) if ts_id else None
    rows = test_runs.list_cases(latest["run_id"]) if latest else []
    cases = [r for r in rows if (r.get("kind") or "case") == "case"]
    return bool(cases and all(r.get("case_status") not in (None, "NOT_RUN", "PENDING") for r in cases)
                and gates.tsr_refusal(report) is None)


def _instant(value):
    from datetime import datetime, timezone
    moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def run_of_attempt(run, attempt_id) -> bool:
    """the test run was made during the attempt (created at or after its opening). A test run records its
    start to the second (``now_iso``) and an attempt its opening to the millisecond (``utc_now_ms``), so the opening is
    compared to the second. Unreadable times are no proof: the run is not the attempt's."""
    from flowgate.infra.db.connection import get_store
    of_attempt = sa.null() if attempt_id is None else _a.attempt_id == attempt_id    # ``== None`` would be IS NULL
    row = get_store()._fetch_one(sa.select(_a.created_at).where(of_attempt))
    if not row or not row.get("created_at") or not (run or {}).get("created_at"):
        return False
    try:
        return _instant(run["created_at"]) >= _instant(row["created_at"]).replace(microsecond=0)
    except (TypeError, ValueError):
        return False


def finish(work):
    if (work.get("mode") != "single" or work.get("document_review_loop")
            or work.get("end_reason") != "exited"
            or work.get("stop_code") not in (None, "report_server_generated", "question_pending")):
        return False
    flow_id = work.get("group_id")
    attempt = run_reads.attempt_of_ai_run(work)
    if not attempt:
        return False
    nodes = [n for n in run_reads.nodes_of_ai_run(flow_id, work.get("run_id"))
             if n.get("doc_type") == "TS" or n.get("node_type") == "test"]
    if not nodes:
        return False
    # A real unresolved user question is not a report-write refusal.
    if question_reads.open_questions_of_ai_run(flow_id, work.get("run_id")):
        return False
    jobs = []
    handled = returned = False

    def commit():
        nonlocal handled, returned
        active = run_reads.active_run(flow_id)
        if not active:
            return
        for node in nodes:
            key = node["node_key"]
            row = run_reads.node_run(active["run_id"], key)
            if (not row or row.get("status") != "open" or row.get("stage") != "result"
                    or not run_reads.attempt_owns(active["run_id"], key, attempt, "test_execution_finish")):
                continue
            from flowgate.infra.db.connection import get_store
            latest_work = get_store()._fetch_one(
                sa.select(_x.exec_id, _x.request_json)
                .where(_x.attempt_id == attempt, _x.kind == 'write', _x.assignment_stage == 'result')
                .order_by(_x.created_at.desc(), _x.exec_id.desc()).limit(1))
            if not latest_work or latest_work["exec_id"] != work.get("graph_exec_id"):
                continue
            assignment = stages.store.read(attempt, stages.RESULT, 0)
            if not assignment or assignment.get("actor") != stages.AI:
                continue
            handled = True
            from flowgate.delivery.verify.runs import service as runner
            ts = documents.get_by_id(row.get("instruction_doc_id"))
            plan = stages.stage_plan(attempt)
            if test_cycle.direct_plan(plan):
                if _finish_direct(active, node, assignment, attempt, ts, plan, work, jobs) == RETURNED:
                    returned = True
                continue
            from flowgate.flow.card.settings import ts_code_first
            import json
            ended_job = (json.loads(latest_work.get("request_json") or "{}") or {}).get("job")
            if (ts_code_first.state(ts, attempt) in (ts_code_first.NEEDED, ts_code_first.RUNNING)
                    or ts_code_first.hand_off_due(ts, attempt, ended_job)):
                # the writer saved code Cases it did not (and must not) run: FlowGate runs them all now, in order,
                # and the run's end takes the report or asks the AI for the Cases left (``ts_code_first``). A one-stage
                # writer's scenario without code Cases has nothing to run: its Cases go to the AI's next request.
                bound = ts_code_first.binding(flow_id, active["run_id"], key, attempt, work.get("issued_to") or "",
                                              ts.get("project_id"), ts, work.get("continuation_locale"))
                ts_code_first.expect(bound)                 # the run stays working until the code run hands it on
                jobs.append(lambda bound=bound: ts_code_first.start_code_run(bound))
                continue
            reason = "test_case_results_missing"
            report = None
            try:
                latest = test_runs.latest_by_doc(ts["doc_id"]) if ts else None
                if latest and not run_of_attempt(latest, attempt):
                    # the run was made before this attempt (a rerun AI that ended without running the test):
                    # an earlier attempt's results never become this attempt's report or open its review.
                    latest = None
                if latest and latest.get("status") not in ("running", "cancelling"):
                    if int(latest.get("revision_no") or 0) == int(ts.get("revision_no") or 0):
                        # Rebuild even after a rejected worker TSR upload; the results are authoritative.
                        reason = "report_assembly_failed"
                        report_id = runner.assemble_tsr(ts, latest, test_runs.list_cases(latest["run_id"]),
                                                        locale=request_locale.normalize(latest.get("locale")),
                                                        run_chain=False)
                        test_runs.set_run_tsr_doc(latest["run_id"], report_id)
                        report = documents.get_by_id(report_id)
                        # a recorded FAIL is a written report that goes to its review, never a failed stage.
                        # The gate stands only on the run linked just above: a result of the live source that is not
                        # this run (an A-B-A return) is ``test_report_run_mismatch``, a case left unrecorded on it is
                        # ``test_case_results_missing``.
                        from flowgate.flow.card.completion import gates
                        reason = gates.tsr_refusal(report)
                        rows = test_runs.list_cases(latest["run_id"])
                        if reason is None and (not rows or any(
                                r.get("case_status") in (None, "NOT_RUN", "PENDING")
                                for r in rows if (r.get("kind") or "case") == "case")):
                            reason = "test_case_results_missing"
                if reason:
                    stages.fail(assignment, reason)
                    run_steps.set_dispatch_error(active["run_id"], key, reason)
                    continue
                ctx = load_context(active, ts.get("project_id"), work.get("issued_to"), jobs)
                plan = stages.stage_plan(attempt) or {"instruction_type": "TS", "result_type": "TSR"}
                error = stages.take_written_result(ctx, node, assignment, work.get("issued_to") or "", report, plan,
                    author={"author": "ai", "provider_id": assignment.get("provider_id")})
                if error:
                    stages.fail(assignment, error)
                    run_steps.set_dispatch_error(active["run_id"], key, error)
            except Exception:
                stages.fail(assignment, reason or "test_report_completion_failed")
                run_steps.set_dispatch_error(active["run_id"], key, reason or "test_report_completion_failed")
                import logging
                logging.getLogger(__name__).exception("TS report completion failed for %s", key)
    with_flow_guard(flow_id, commit)
    for job in jobs:
        job()
    if handled and not returned:           # a self-check return keeps the run working on the AI it asked
        run_reads.settle_graph_run(flow_id)
    return handled


RETURNED, TAKEN, FAILED = "returned", "taken", "failed"


def _finish_direct(active, node, assignment, attempt, ts, plan, work, jobs) -> str:
    """The end of the execution AI's request in the card's own cycle. The self-check: a case not done or skipped on
    the current source returns the work to the execution AI with those cases (no review, no review count), up to the
    card's ``restart``. Every case done or skipped: the scenario is the stage's result and goes to its review."""
    key = node["node_key"]
    issued_to = work.get("issued_to") or ""
    error = None
    try:
        left = test_cycle.open_cases(ts) if ts else None
        if left is None:
            error = "test_case_results_missing"
        elif left:
            if not test_cycle.may_return(work.get("group_id"), key, attempt):

                error = test_cycle.SELF_CHECK_FAILED
            else:
                ctx = load_context(active, ts.get("project_id"), issued_to, jobs)
                error = stages.act_result_stage(ctx, node, assignment, issued_to, ts["doc_id"], plan,
                                                self_check=[c["case_id"] for c in left])
                if not error:
                    return RETURNED
        else:
            ctx = load_context(active, ts.get("project_id"), issued_to, jobs)
            error = stages.take_written_result(ctx, node, assignment, issued_to, ts, plan,
                                               author={"author": "ai", "provider_id": assignment.get("provider_id")})
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).exception("test card self-check failed for %s", key)
        error = error or "test_report_completion_failed"
    if error:
        stages.fail(assignment, error)
        run_steps.set_dispatch_error(active["run_id"], key, error)
        return FAILED
    return TAKEN
