"""A TEST card's code Cases are run by FlowGate, never handed to its AI one by one.

The result stage of a TEST card runs every code (automated) Case of its scenario in one server run, in the
scenario's order: each Case's PASS / FAIL / BLOCKED is recorded and the next Case runs (``spec_execution.execute``).
Only what that run leaves -- the ai / manual / external Cases -- goes to the card's AI; with nothing left the report
is taken as written and no AI is called.

- two-stage card (its scenario approved first): the result stage's opening waits for the code run before it asks
  the AI (``hold``, from ``assignment.act_result_stage``) -- the run the scenario's approval queued, or one admitted
  here.
- one-stage card: the AI writes or corrects the scenario, saves it and ends without recording any Case result. When
  it ends the code run is admitted (``ts_execution.finish`` -> ``start_code_run``), so every code result comes before
  any ai / manual one, and the run's end hands only the Cases left to the AI (``resume``). A scenario with no code
  Case runs nothing first: its end goes straight on to ``resume`` (``hand_off_due``), which asks the AI for its Cases
  in a request of their own -- once: that request's job carries ``CASES_LEFT``, and its end is judged as before.
  A scenario written before the run and never run (``prewritten``) asks no writer at all: the opening holds for the
  code run as a two-stage card does, and the AI is asked only for the Cases left.
- the code run's end (``spec_execution._after_graph_code_run`` -> ``after_code_run``) goes on with the card: the report
  is taken when every Case has its result, else the AI is asked for the Cases left (``resume``).

An attempt no AI has started in yet (a two-stage card whose scenario a person wrote, a new attempt handed the approved
scenario) has no attempt tree: the admission makes it first, as an AI's execution would (``spec_execution.admit``).
A run is bound to its card by ``graph_code_run`` in its result meta. An attempt runs its code Cases at most
``MAX_CODE_RUNS`` times; after that the card goes on as before (a Case left unrecorded fails the stage). A code run
that cannot be admitted fails the result stage with ``test_code_run_refused:<code>``: nothing loops and nothing is
handed to the AI that the AI must not do.

While the server runs a card's code Cases its Graph run is worked on (``working``, read by ``settle.working`` through
``card_settings_ports.code_run_working``): a running run stays running -- it does not go idle (nor complete) between the
stage's opening and the admission, while the run is queued or runs, nor between the run's end and the card's next
step. The opening expects the run (``expect``, in its guard, before the settlement that follows it) until its end has
handed the card on (``resume`` / ``fail``, before their settlement); a test run bound to the Graph run that is queued or
runs counts as well (``bound_running``), so a long run stays working after the expectation's TTL, which only ends an
expectation whose job never ran (a rolled-back opening, a restart).
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Optional

from flowgate.workspace.document.repository import documents
from flowgate.delivery.verify.repository import ts_runs as test_runs
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.card.settings.runtime import run_reads, run_steps
from flowgate.shared import locale as request_locale

_log = logging.getLogger(__name__)

NONE, RUNNING, DONE, NEEDED, SPENT = "none", "running", "done", "needed", "spent"
MAX_CODE_RUNS = 3
REFUSED, FAILED = "test_code_run_refused", "test_code_run_failed"
_OPEN = (None, "", "NOT_RUN", "PENDING")
# the job flag of the AI request for the Cases left (``resume`` -> ``act_result_stage(code_first=False)``): its mention
# hands over the Cases still without a result, and its end is never handed off again (``hand_off_due``)
CASES_LEFT = "cases_left"

# the code runs a card's result stage waits for, in-process: ``(graph run, node, attempt)`` -> deadline (``working``)
_clock = time.monotonic
EXPECT_TTL_SEC = 120          # the gaps it covers (opening -> admission, run end -> hand-on) take seconds
_expected: dict[tuple, float] = {}
_expected_lock = threading.Lock()


def _expect_key(bound: dict) -> tuple:
    return bound["run_id"], bound["node_key"], bound["attempt_id"]


def expect(bound: dict) -> None:
    """The card's result stage waits for its code run (in the opening's guard, before its settlement): the Graph run
    is worked on until the run's end has handed the card on (``expected_done``). Expectations past their time go here:
    a read (``working``) drops none."""
    with _expected_lock:
        clock = _clock()
        for key in [key for key, until in _expected.items() if until <= clock]:
            del _expected[key]
        _expected[_expect_key(bound)] = clock + EXPECT_TTL_SEC


def expected_done(bound: dict) -> None:
    with _expected_lock:
        _expected.pop(_expect_key(bound), None)


def bound_running(run_id: str) -> bool:
    """A test run bound to a card of the Graph run ``run_id`` is queued, runs or is being cancelled."""
    from flowgate.ai.invoke import spec_execution                                      # noqa: PLC0415
    from flowgate.delivery.verify.runs import spec                                     # noqa: PLC0415
    return any((spec.load_result_meta(run.get("result_meta")).get(spec_execution.GRAPH_CODE_RUN) or {})
               .get("run_id") == run_id
               for run in test_runs.list_active_with_meta(spec_execution.GRAPH_CODE_RUN))


def working(run_id: str, unreadable: bool = False) -> bool:
    """``card_settings_ports.code_run_working``: the server runs a TEST card's code Cases for the Graph run -- expected
    by a card's opening and not handed on yet, or a bound test run still queued / running. A failed read answers
    ``unreadable`` (False: the run is judged as before). A read only: an expectation past its time counts for nothing
    and stays where it is."""
    with _expected_lock:
        clock = _clock()
        if any(key[0] == run_id and until > clock for key, until in _expected.items()):
            return True
    try:
        return bound_running(run_id)
    except Exception:  # noqa: BLE001 -- the caller says what an unreadable run counts as
        _log.warning("code run read failed run=%s", run_id, exc_info=True)
        return unreadable


def code_cases(ts: Optional[dict]) -> list[dict]:
    """The code Cases of a written specification TS the server can run (``automated_selection``); [] for none, a TS
    that is no specification or one that does not parse."""
    if not ts:
        return []
    from flowgate.ai.invoke import spec_execution                                      # noqa: PLC0415
    from flowgate.delivery.verify.runs import service as runner, spec                  # noqa: PLC0415
    content = runner._read_doc_content_or_empty(ts)
    if spec.detect_contract_version(content) != spec.CONTRACT_SPEC:
        return []
    parsed = spec.parse_spec(content)
    if parsed.get("errors"):
        return []
    return spec_execution.automated_selection(parsed["cases"])


def case_statuses(run: Optional[dict]) -> dict:
    """``{case id key: stored status}`` of a test run's Cases."""
    from flowgate.delivery.verify.runs import spec                                     # noqa: PLC0415
    if not run:
        return {}
    return {spec.case_id_key(row["case_no"]): row.get("case_status")
            for row in test_runs.list_cases(run["run_id"])
            if (row.get("kind") or "case") == "case" and row.get("case_no")}


def attempt_record(ts: Optional[dict], attempt_id: Optional[str]) -> Optional[dict]:
    """The scenario's newest test run when it was made in ``attempt_id`` for the scenario's current revision and has
    ended; else None."""
    from flowgate.flow.card.settings.ts_execution import run_of_attempt                # noqa: PLC0415
    latest = test_runs.latest_by_doc(ts["doc_id"]) if ts else None
    if (not latest or latest.get("status") in ("running", "cancelling")
            or int(latest.get("revision_no") or 0) != int(ts.get("revision_no") or 0)
            or not attempt_id or not run_of_attempt(latest, attempt_id)):
        return None
    return latest


def recorded_case_ids(ts: Optional[dict], attempt_id: Optional[str]) -> set:
    """The case id keys this attempt has a result for (the newest record of the current revision)."""
    record = attempt_record(ts, attempt_id)
    return {key for key, status in case_statuses(record).items() if status not in _OPEN}


def code_runs(ts_doc_id: str, attempt_id: Optional[str]) -> int:
    """How many code runs this attempt has admitted for the scenario."""
    from flowgate.ai.invoke import spec_execution                                      # noqa: PLC0415
    from flowgate.delivery.verify.runs import spec                                     # noqa: PLC0415
    return sum(1 for run in test_runs.list_by_doc(ts_doc_id)
               if (spec.load_result_meta(run.get("result_meta")).get(spec_execution.GRAPH_CODE_RUN) or {})
               .get("attempt_id") == attempt_id)


def state(ts: Optional[dict], attempt_id: Optional[str]) -> str:
    """``NONE`` (no code Case to run), ``RUNNING`` (a run of the scenario is in progress), ``DONE`` (this attempt's
    newest record of the current revision has every code Case's result), ``SPENT`` (the attempt used its code runs)
    or ``NEEDED``."""
    from flowgate.delivery.verify.runs import spec                                     # noqa: PLC0415
    codes = code_cases(ts)
    if not codes:
        return NONE
    latest = test_runs.latest_by_doc(ts["doc_id"])
    if latest and latest.get("status") in ("running", "cancelling"):
        return RUNNING
    recorded = recorded_case_ids(ts, attempt_id)
    if all(spec.case_id_key(case["case_id"]) in recorded for case in codes):
        return DONE
    if code_runs(ts["doc_id"], attempt_id) >= MAX_CODE_RUNS:
        return SPENT
    return NEEDED


def prewritten(ts: Optional[dict]) -> bool:
    """A one-stage card's scenario written before its run (a person's or a chat's) and never run: a specification with
    Cases and no test run yet. Its opening asks no AI to write or confirm it -- the code Cases run first (``hold``) and
    the AI is asked only for the Cases left (``CASES_LEFT``, ``assignment.act_result_stage``). A scenario that has
    run (a later attempt, a rerun after its review) still goes to the writer first, who may correct it."""
    from flowgate.delivery.verify.runs import service as runner, spec                  # noqa: PLC0415
    if not ts or test_runs.latest_by_doc(ts["doc_id"]):
        return False
    content = runner._read_doc_content_or_empty(ts)
    if spec.detect_contract_version(content) != spec.CONTRACT_SPEC:
        return False
    parsed = spec.parse_spec(content)
    return not parsed.get("errors") and bool(parsed.get("cases"))


def cases_left_request(job: Optional[dict]) -> bool:
    """The AI request (its job) was made for the Cases left after the code Cases (``CASES_LEFT``)."""
    return bool((job or {}).get(CASES_LEFT))


def _entry_cases_open(ts: Optional[dict], attempt_id: Optional[str]) -> bool:
    """The written specification TS has an ai / manual / external Case this attempt has no result for."""
    from flowgate.delivery.verify.runs import service as runner, spec                  # noqa: PLC0415
    if not ts:
        return False
    content = runner._read_doc_content_or_empty(ts)
    if spec.detect_contract_version(content) != spec.CONTRACT_SPEC:
        return False
    parsed = spec.parse_spec(content)
    if parsed.get("errors"):
        return False
    recorded = recorded_case_ids(ts, attempt_id)
    return any(spec.case_check(case)[0] != "code" and spec.case_id_key(case["case_id"]) not in recorded
               for case in parsed["cases"])


def hand_off_due(ts: Optional[dict], attempt_id: Optional[str], ended_job: Optional[dict]) -> bool:
    """``ts_execution.finish``: a one-stage writer's scenario request (not the request for the Cases left) ended on a
    scenario with no code Case to run, and some ai / manual / external Case is still without a result. Nothing runs
    first, so those Cases go to a request of their own (``start_code_run`` -> ``resume``) instead of failing the stage
    with ``test_case_results_missing``. The end of that request is judged as before: nothing loops."""
    from flowgate.flow.card.settings.stages import assignment as stages                # noqa: PLC0415
    if cases_left_request(ended_job) or not stages.one_stage_test_attempt(attempt_id):
        return False
    return state(ts, attempt_id) == NONE and _entry_cases_open(ts, attempt_id)


def binding(flow_id: str, run_id: str, node_key: str, attempt_id: str, issued_to: str,
            project_id: Optional[str], ts: dict, locale: Optional[str] = None) -> dict:
    """What a code run keeps of the card it is run for (``graph_code_run``)."""
    return {"flow_id": flow_id, "run_id": run_id, "node_key": node_key, "attempt_id": attempt_id,
            "issued_to": issued_to or "", "project_id": project_id or ts.get("project_id") or "",
            "ts_doc_id": ts["doc_id"], "locale": locale or "ko"}


def hold(ctx, node: dict, a: dict, issued_to: str, instruction_doc_id: Optional[str]) -> bool:
    """Inside the result stage's guard (``act_result_stage``, a two-stage card's AI): True when the stage waits for
    its code run (admitted, or attached to the scenario's running one, after the commit) instead of asking the AI now."""
    ts = documents.get_by_id(instruction_doc_id) if instruction_doc_id else None
    if state(ts, a["attempt_id"]) not in (NEEDED, RUNNING):
        return False
    bound = binding(ctx.flow_id, ctx.run_id, node["node_key"], a["attempt_id"], issued_to, ctx.project_id, ts)
    expect(bound)                                        # the settlement after this opening finds the run working
    ctx.jobs.append(lambda: start_code_run(bound))
    return True


def start_code_run(bound: dict) -> None:
    """Post-commit: run the card's code Cases -- wait for the scenario's running run, or admit one. Nothing left to
    run: the card goes on at once (``resume``). A run that cannot be admitted fails the result stage."""
    ts = documents.get_by_id(bound["ts_doc_id"])
    now = state(ts, bound["attempt_id"])
    if now == RUNNING:
        if _attach(bound):
            return                                       # its end goes on with the card
        now = state(ts, bound["attempt_id"])
    if now != NEEDED:
        resume(bound)
        return
    from flowgate.account.identity.repository.users import SYSTEM_USER_ID              # noqa: PLC0415
    from flowgate.ai.invoke import spec_execution                                      # noqa: PLC0415
    try:
        token = _execution_token(bound)
        spec_execution.admit(bound["ts_doc_id"], case_id=None, runner_id=bound["issued_to"] or SYSTEM_USER_ID,
                             locale=bound.get("locale") or "ko", triggered_via="token",
                             execution_token=token, graph_code_run=bound)
    except Exception as exc:  # noqa: BLE001 -- the stage records why, never a silent wait
        detail = getattr(exc, "detail", None)
        code = (detail.get("error") or detail.get("code")) if isinstance(detail, dict) else None
        reason = detail.get("reason") if isinstance(detail, dict) else None
        _log.warning("code run of flow=%s node=%s not admitted: %s", bound["flow_id"], bound["node_key"], exc)
        # ``<code>:<reason>`` when the refusal names one (an attempt tree not made: ``group_input_missing`` ...)
        fail(bound, REFUSED + ":" + str(code or type(exc).__name__) + (":" + str(reason) if reason else ""))


def _attach(bound: dict) -> bool:
    """Bind the scenario's running run to the card (its end goes on with it); False when it ended meanwhile."""
    from flowgate.ai.invoke import spec_execution                                      # noqa: PLC0415
    from flowgate.delivery.verify.runs import service as runner                        # noqa: PLC0415
    running = test_runs.get_running_by_doc(bound["ts_doc_id"])
    if not running:
        return False
    with runner._get_run_lock(running["run_id"]):        # the run reads its meta at its end under this lock
        current = test_runs.get_run(running["run_id"]) or {}
        if current.get("status") not in ("running", "cancelling"):
            return False
        spec_execution.merge_run_meta(running["run_id"], **{spec_execution.GRAPH_CODE_RUN: bound})
    return True


def _execution_token(bound: dict) -> dict:
    """A test-run token of the scenario mapped to the card's attempt: the run executes the attempt's source."""
    from flowgate.account.identity.repository import tokens                            # noqa: PLC0415
    from flowgate.account.identity.repository.users import SYSTEM_USER_ID              # noqa: PLC0415
    from flowgate.account.identity.tokens import service as token_service              # noqa: PLC0415
    from flowgate.flow.graph.store import run_store                                    # noqa: PLC0415
    issue = token_service.issue(project=bound["project_id"], group_id=bound["flow_id"], action_scope="test_run",
                                doc_ref=bound["ts_doc_id"], issued_to=bound["issued_to"] or SYSTEM_USER_ID)

    def body() -> None:
        if run_store.active_attempt_id(bound["run_id"], bound["node_key"]) != bound["attempt_id"]:
            raise RuntimeError("attempt_not_active")
        run_store.map_token(issue["token_id"], bound["run_id"], bound["node_key"], "result",
                            map_kind=run_store.MAP_ATTEMPT)

    try:
        with_flow_guard(bound["flow_id"], body)
    except Exception:
        token_service.revoke(issue["token_id"], reason="graph_code_run_not_started")
        raise
    return tokens.get_by_id(issue["token_id"])


def after_code_run(run: dict) -> None:
    """``spec_execution`` -- a code run bound to a card ended. A person's cancel leaves the card to a command;
    anything else goes on with it."""
    from flowgate.ai.invoke import spec_execution                                      # noqa: PLC0415
    from flowgate.delivery.verify.runs import spec                                     # noqa: PLC0415
    bound = spec.load_result_meta(run.get("result_meta")).get(spec_execution.GRAPH_CODE_RUN)
    if not bound:
        return
    if run.get("status") == "cancelled":
        # the card waits for a command; the run no longer works on it and is judged again (idle, not left running)
        expected_done(bound)
        run_reads.settle_graph_run(bound["flow_id"])
        return
    if state(documents.get_by_id(bound["ts_doc_id"]), bound["attempt_id"]) in (NEEDED, SPENT):
        # the run ended without the code Cases' results (it could not prepare its source, or broke): the card
        # stops with the run's error instead of handing code Cases to the AI or running them again by itself
        fail(bound, FAILED + ":" + str(run.get("error") or "results_missing"))
        return
    resume(bound)


def _stopped(bound: dict) -> Optional[str]:
    """Why the card's run takes no step now (a person stopped it), else None."""
    from flowgate.flow.graph.store import run_store                                    # noqa: PLC0415
    run = run_store.run_by_id(bound["run_id"]) or {}
    return "run_stopped" if run.get("idle_reason") == "stopped" else None


def _guarded(bound: dict, body) -> bool:
    """``body`` in the Flow guard while the binding's attempt is still the node's active one -- judged under the
    Stop gate's hold, an idle run included (nothing worked while the code run ran); False when refused."""
    active = run_reads.active_run(bound["flow_id"])
    if not active or active["run_id"] != bound["run_id"]:
        return False
    from flowgate.flow.graph.engine.nodes import dispatch as node_dispatch            # noqa: PLC0415
    with node_dispatch.attempt_hold(bound["run_id"], bound["node_key"], bound["attempt_id"], "test_code_run",
                                    idle_ok=True, also=lambda: _stopped(bound)) as owned:
        if not owned:
            return False
        with_flow_guard(bound["flow_id"], body)
    return True


def _owned(bound: dict):
    """In the guard: ``(run row, node run row, assignment)`` of the card's result stage the binding was made for,
    or None."""
    from flowgate.flow.card.settings.stages import assignment as stages                # noqa: PLC0415
    active = run_reads.active_run(bound["flow_id"])
    if not active or active["run_id"] != bound["run_id"]:
        return None
    key, attempt = bound["node_key"], bound["attempt_id"]
    row = run_reads.node_run(active["run_id"], key)
    if (not row or row.get("status") != "open" or row.get("stage") != stages.RESULT or row.get("result_doc_id")
            or run_reads.active_attempt_id(active["run_id"], key) != attempt):
        return None
    a = stages.store.read(attempt, stages.RESULT, 0)
    if not a or a.get("actor") != stages.AI or a.get("stage_state") == stages.FAILED:
        return None
    return active, row, a


def resume(bound: dict) -> None:
    """The card's code Cases are run (or it has none: ``hand_off_due``): take the report when every Case has its
    result, else ask the AI for the Cases left (its job carries ``CASES_LEFT``). A card that moved on (another attempt,
    a Stop, a result) is left alone."""
    from flowgate.flow.card.settings.stages import assignment as stages                # noqa: PLC0415
    from flowgate.flow.graph.engine.run.apply import load_context                      # noqa: PLC0415
    flow_id = bound["flow_id"]
    jobs: list = []
    went_on = settle = False

    def body() -> None:
        nonlocal went_on, settle
        owned = _owned(bound)
        if owned is None:
            return
        active, row, a = owned
        went_on = True
        attempt = bound["attempt_id"]
        ctx = load_context(active, bound.get("project_id"), bound["issued_to"], jobs)
        node = ctx.node_rows.get(bound["node_key"]) or run_reads.node_of_key(flow_id, bound["node_key"])
        plan = stages.stage_plan(attempt) or {"instruction_type": "TS", "result_type": "TSR"}
        ts = documents.get_by_id(row.get("instruction_doc_id") or bound["ts_doc_id"])
        report = _assembled_report(ts, attempt)
        if report is not None:
            error = stages.take_written_result(ctx, node, a, bound["issued_to"], report, plan)
        else:
            _wake(ctx)                          # the AI is asked on a running run, where its execution acquires
            error = stages.act_result_stage(ctx, node, a, bound["issued_to"], row.get("instruction_doc_id"), plan,
                                            code_first=False)
        if error:
            stages.fail(a, error)
            run_steps.set_dispatch_error(active["run_id"], bound["node_key"], error)
        # a report taken or a failure is judged again; an AI asked for the Cases left keeps the run working
        settle = report is not None or bool(error)

    try:
        _guarded(bound, body)
        for job in jobs:
            job()
    finally:
        expected_done(bound)                    # handed on: what the card does next keeps the run working, or not
    if went_on and settle:
        run_reads.settle_graph_run(flow_id)


def _wake(ctx) -> None:
    """In the guard: an idle run (nothing worked while the code run ran) goes running before the AI for the Cases left
    is requested, as a person's approval wakes it (``command.wake_approval``). A stopped run stays as it is."""
    from flowgate.flow.graph.run import run_state as engine                            # noqa: PLC0415
    run = ctx.run
    if run.get("status") != engine.IDLE or run.get("idle_reason") == "stopped":
        return
    if engine.set_run_status(ctx.run_id, engine.IDLE, engine.RUNNING) == 1:
        run["idle_reason"] = None
        engine.emit_run_status(ctx, engine.IDLE, engine.RUNNING, "work_resumed", "test_code_run")


def _assembled_report(ts: Optional[dict], attempt_id: str) -> Optional[dict]:
    """The report assembled from this attempt's record when every Case has its result and its gate opens (a FAIL is
    a finished result) -- the result the stage takes, no AI asked; else None (Cases left for the AI)."""
    from flowgate.flow.card.completion import gates                                    # noqa: PLC0415
    from flowgate.delivery.verify.runs import service as runner                        # noqa: PLC0415
    record = attempt_record(ts, attempt_id)
    statuses = case_statuses(record)
    if not statuses or any(status in _OPEN for status in statuses.values()):
        return None
    report_id = runner.assemble_tsr(ts, record, test_runs.list_cases(record["run_id"]),
                                    locale=request_locale.normalize(record.get("locale")), run_chain=False)
    test_runs.set_run_tsr_doc(record["run_id"], report_id)
    report = documents.get_by_id(report_id)
    return report if report is not None and gates.tsr_refusal(report) is None else None


def fail(bound: dict, reason: str) -> None:
    """The card's result stage fails with ``reason`` (its card shows it; a command runs it again)."""
    from flowgate.flow.card.settings.stages import assignment as stages                # noqa: PLC0415
    failed = False

    def body() -> None:
        nonlocal failed
        owned = _owned(bound)
        if owned is None:
            return
        active, _row, a = owned
        stages.fail(a, reason)
        run_steps.set_dispatch_error(active["run_id"], bound["node_key"], reason)
        failed = True

    try:
        _guarded(bound, body)
    finally:
        expected_done(bound)
    if failed:
        run_reads.settle_graph_run(bound["flow_id"])
