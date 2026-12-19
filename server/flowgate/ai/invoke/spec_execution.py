"""Contract-2 execution orchestration on the existing test-run worker.

a run is admitted without asking whether a stored Basis still
matches the source -- by TS approval (inside the approval transaction), by [run again] or
by a single Case.

the run measures what it executes. Its preparing phase copies the
Group worktree into a disposable run root while fingerprinting the copied bytes (one read,
under the Group's source lock), and that Basis is kept on the run -- no Source Bundle, no
Basis on the TS. Cases execute in the copy through the shared process layer
(tr_self_check_executor). Finalizing records the result under the executed Basis and
measures the live source once to decide whether the result counts for it.

a Case runs its own ``run_command`` (any language, any framework) under
the TR Self-check command policy; the exit code is its verdict, a JUnit XML report it writes
to ``{junit}`` adds the per-test detail. A ``.py`` target saved without a command keeps the
pytest invocation it always had.
"""
from __future__ import annotations

import json
import posixpath
import shutil
import sys
import time
import threading
from pathlib import Path

from flowgate.workspace.document.repository import documents as db_docs
from flowgate.delivery.verify.repository import ts_runs as db_test_runs
from flowgate.infra.db.connection import now_iso
from flowgate.infra.process import process_runner
from flowgate.delivery.verify.runs import basis as test_basis_service, spec as test_spec_service
from flowgate.delivery.report.self_check import policy as command_policy


class AutomationRefResolver:
    resolve = staticmethod(test_basis_service.locator)


RUN_KIND = "spec_execution"
ADMISSION_APPROVAL = "approval"
ADMISSION_REQUEST = "request"

# a TEST card's code run (``flow.card.settings.ts_code_first``): the card it is bound to, in result_meta, and the
# fence operation its source is judged under.
GRAPH_CODE_RUN = "graph_code_run"
GRAPH_CODE_RUN_OPERATION = "test_code_run"

# Run phases, kept in result_meta.phase; "queued" is a running row not yet picked.
PHASE_QUEUED = "queued"
# admitted while the Group has no worktree; held off the worker until it is made.
PHASE_WORKTREE = "preparing_worktree"
PHASE_PREPARING = "preparing"
PHASE_EXECUTING = "executing"
PHASE_FINALIZING = "finalizing"
PHASE_FINISHED = "finished"


def automated_selection(cases: list[dict]) -> list[dict]:
    """Every automated Case the server runner can execute (Case or suite locator)."""
    return [case for case in cases if case.get("execution_mode") == "automated"
            and AutomationRefResolver.resolve(case)["capability"] in
            {"case_selectable", "suite_only"}]


def _select(all_cases: list[dict], case_id: str | None, doc_id: str) -> list[dict]:
    from flowgate.delivery.verify.runs import service as runner
    if case_id is not None:
        selected = [case for case in all_cases
                    if test_spec_service.case_id_key(case["case_id"]) ==
                    test_spec_service.case_id_key(case_id)]
        if not selected:
            raise runner._http_error(404, "case_not_found", case_id=case_id)
        capability = AutomationRefResolver.resolve(selected[0])["capability"]
        if capability != "case_selectable":
            raise runner._http_error(422, "case_not_selectable", case_id=case_id,
                                     capability=capability)
        return selected
    selected = automated_selection(all_cases)
    if not selected:
        raise runner._http_error(422, "no_automated_bindings", doc_id=doc_id)
    return selected


def check_automation_assets(doc: dict, selected: list[dict]) -> None:
    """Approval's light asset check (step 4): exists and is safe, nothing hashed.

    Raises ``ValueError("<code>: <case_id>: <path>")`` for the first Case whose test file
    is missing or unsafe in the Group worktree.
    """
    root = test_basis_service.source_root(doc)
    for case in selected:
        loc = AutomationRefResolver.resolve(case)
        for path in loc.get("tests") or ([loc["path"]] if loc.get("path") else []):
            try:
                test_basis_service.safe_asset_file(root, path)
            except ValueError as exc:
                raise ValueError(f"{exc}: {case['case_id']}: {path}") from exc


ATTEMPT_WORKTREE_PREPARE_FAILED = "attempt_worktree_prepare_failed"


def run_availability(doc: dict, execution_token: dict | None = None, *, prepare: bool = False) -> dict:
    """Use Self-check's managed tree resolver, without its TR/settings restrictions.

    ``prepare`` (a TEST card's code run on its attempt token): an attempt no AI of it has started in yet -- a two-stage
    card whose scenario a person wrote, or a new attempt handed the approved scenario -- has no attempt tree, since an
    AI's execution makes it when it starts and the code run now comes before any AI. It is made first, as that
    execution would make it (``graph_source_hooks.prepare``; an attempt already prepared: nothing). A preparation that
    fails is ``attempt_worktree_prepare_failed`` with its cause in ``run_block_detail``."""
    from flowgate.delivery.report.self_check import service as self_check
    from flowgate.flow.graph.ports import graph_source_hooks
    target = doc
    try:
        if execution_token and prepare:
            try:
                graph_source_hooks.prepare(execution_token, project_id=doc["project_id"], group_id=doc["group_id"])
            except graph_source_hooks.GraphSourceError as exc:
                details = exc.details if isinstance(exc.details, dict) else {}
                return {"run_available": False, "run_block_reason": ATTEMPT_WORKTREE_PREPARE_FAILED,
                        "run_block_detail": details.get("reason") or exc.code}
        if execution_token:
            scope = graph_source_hooks.attempt_scope(
                execution_token, project_id=doc["project_id"], group_id=doc["group_id"])
            if scope:
                target = {**doc, "attempt_id": scope["attempt_id"],
                          "input_commit": scope["input_commit"], "attempt_token": execution_token}
        self_check._worktree(target)
    except (self_check.SelfCheckError, graph_source_hooks.GraphSourceError):
        return {"run_available": False, "run_block_reason": "managed_worktree_missing"}
    return {"run_available": True, "run_block_reason": None}


GIT_DISABLED = "git_integration_disabled"
WORKTREE_PREPARE_FAILED = "worktree_prepare_failed"
WORKTREE_RETRY_DELAYS = (10, 30, 60)
_WARM_COOLDOWN_SEC = 60
_worktree_lock = threading.Lock()
_preparing_groups: set = set()
_warmed_at: dict = {}


def _git_enabled(project_id: str | None) -> bool:
    from flowgate.delivery.gate.repository import git_integration as db_git
    if not project_id:
        return False
    try:
        cfg = db_git.get_config(project_id)
    except Exception:  # noqa: BLE001 -- same reading as the AI admission gate
        return False
    return bool(cfg and cfg.get("enabled"))


def _warm_worktree(doc: dict) -> None:
    """Start making the Group worktree in the background; repeated calls are ignored."""
    from flowgate.delivery.gate.merge import review as git_service
    group_id = doc.get("group_id")
    if not group_id:
        return
    now = time.monotonic()
    with _worktree_lock:
        if group_id in _preparing_groups or now - _warmed_at.get(group_id, -_WARM_COOLDOWN_SEC) < _WARM_COOLDOWN_SEC:
            return
        _warmed_at[group_id] = now
    try:
        git_service.ensure_worktree_async(doc["project_id"], "", group_id)
    except Exception:  # noqa: BLE001 -- display path
        pass


def display_availability(doc: dict) -> dict:
    """The detail view's answer: only a project without Git integration cannot run.

    A missing worktree is not a refusal: ▶ admits the run and the server makes the
    worktree first. Reading the detail already starts making it.
    """
    if run_availability(doc)["run_available"]:
        return {"run_available": True, "run_block_reason": None, "worktree_ready": True}
    if not _git_enabled(doc.get("project_id")):
        return {"run_available": False, "run_block_reason": GIT_DISABLED, "worktree_ready": False}
    _warm_worktree(doc)
    return {"run_available": True, "run_block_reason": None, "worktree_ready": False}


def _worktree_cause(group_id: str) -> str:
    from flowgate.delivery.gate.repository import git_integration as db_git
    try:
        state = db_git.get_state(group_id) or {}
    except Exception:  # noqa: BLE001
        state = {}
    return str(state.get("provision_error") or "worktree_missing")


def _held_status(run_id: str) -> str | None:
    """'running' while the run still waits for its worktree, else the row's status."""
    run = db_test_runs.get_run(run_id) or {}
    status = run.get("status")
    if status == "running" and test_spec_service.load_result_meta(
            run.get("result_meta")).get("phase") != PHASE_WORKTREE:
        return "released"
    return status


def _finish_cancelled_hold(doc: dict, run_id: str) -> None:
    from flowgate.delivery.verify.runs import service as runner
    with runner._get_run_lock(run_id):
        merge_run_meta(run_id, phase=PHASE_FINISHED, worktree_wait=None)
        db_test_runs.cas_cancelling_to_cancelled(run_id, error="cancelled_by_user")
    runner._emit_finished(doc, db_test_runs.get_run(run_id) or {"run_id": run_id}, None)
    _stop_chain_without_result(doc, run_id)


def _release_held_run(doc: dict, run_id: str) -> None:
    from flowgate.delivery.verify.runs import service as runner
    with runner._get_run_lock(run_id):
        if _held_status(run_id) != "running":
            return
        merge_run_meta(run_id, phase=PHASE_QUEUED, worktree_wait=None)
        db_test_runs.release_run(run_id)
    runner._emit_phase(doc, {"run_id": run_id}, PHASE_QUEUED)


def _give_up_held_run(doc: dict, run_id: str, cause: str) -> None:
    """Three failures: no run happened. Cases stay waiting; the cause goes to the admins."""
    from flowgate.delivery.verify.runs import service as runner
    from flowgate.delivery.gate.repository import git_integration as db_git
    from flowgate.flow.workflow.repository import events as db_events
    with runner._get_run_lock(run_id):
        if _held_status(run_id) != "running":
            return
        merge_run_meta(run_id, phase=PHASE_FINISHED, worktree_wait=None,
                       prepare_refused={"error": WORKTREE_PREPARE_FAILED, "reasons": cause})
        db_test_runs.finish_run(run_id=run_id, status="failed", error=WORKTREE_PREPARE_FAILED)
    group_id, project_id = doc.get("group_id"), doc.get("project_id")
    try:
        state = db_git.get_state(group_id) or {}
        if not state.get("provision_error"):
            db_git.upsert_provision_failure(group_id, project_id, state.get("branch") or "",
                                            "test_run_prepare: " + cause)
        db_events.insert_event(doc["doc_id"], "test_run_worktree_prepare_failed",
                               note=json.dumps({"run_id": run_id, "cause": cause}, ensure_ascii=False))
    except Exception:  # noqa: BLE001 -- the run's terminal state is already written
        runner.logger.warning("recording worktree failure for %s failed", run_id, exc_info=True)
    runner._emit_finished(doc, db_test_runs.get_run(run_id) or {"run_id": run_id}, None)
    _stop_chain_without_result(doc, run_id)
    runner._unregister_active_run(run_id)


def _prepare_worktree(doc: dict, run_id: str) -> None:
    """Make the Group worktree for a held run, then hand the run to the worker.

    Nothing is waited for first: the worktree is made at once. A failure is retried
    after 10s, 30s and 1m before the run is given up.
    """
    from flowgate.delivery.verify.runs import service as runner
    from flowgate.delivery.gate.merge import review as git_service
    project_id, group_id = doc["project_id"], doc["group_id"]
    active = runner._register_active_run(run_id)
    delays = list(WORKTREE_RETRY_DELAYS)
    cause = "worktree_missing"
    with _worktree_lock:
        _preparing_groups.add(group_id)
    try:
        while True:
            status = _held_status(run_id)
            if status == "cancelling":
                _finish_cancelled_hold(doc, run_id)
                runner._unregister_active_run(run_id)
                return
            if status != "running":
                return
            git_service.ensure_worktree(project_id, "", group_id, trigger="test_run_prepare")
            if run_availability(doc)["run_available"]:
                _release_held_run(doc, run_id)
                return
            cause = _worktree_cause(group_id)
            if not delays:
                break
            merge_run_meta(run_id, worktree_wait="retry")
            active.cancel_event.wait(delays.pop(0))
        _give_up_held_run(doc, run_id, cause)
    except Exception:  # noqa: BLE001 -- a held run must never stay held
        runner.logger.warning("worktree prepare failed for %s", run_id, exc_info=True)
        _give_up_held_run(doc, run_id, "internal_error")
    finally:
        with _worktree_lock:
            _preparing_groups.discard(group_id)


def admission_blocker(doc_id: str) -> dict | None:
    """The run that keeps a new run out: one in progress, or a FAIL awaiting its origin."""
    running = db_test_runs.get_running_by_doc(doc_id)
    if running:
        return {"error": "run_in_progress", "run_id": running["run_id"]}
    pending = db_test_runs.get_pending_failure_origin(doc_id)
    if pending:
        return {"error": "failure_origin_pending", "run_id": pending["run_id"]}
    return None


def _insert_run(doc: dict, all_cases: list[dict], selected: list[dict], *, runner_id: str,
                locale: str, triggered_via: str, admission: str,
                chain_context: dict | None, phase: str = PHASE_QUEUED) -> dict:
    """Caller holds the admission lock and has checked ``admission_blocker``."""
    selected_ids = [case["case_id"] for case in selected]
    return db_test_runs.insert_run(
        doc_id=doc["doc_id"], revision_no=doc.get("revision_no") or 0,
        triggered_via=triggered_via, runner_id=runner_id,
        cases=[{"kind": "case", "case_no": case["case_id"],
                "title": case["title"], "cmd": "",
                "expect": case.get("expected") or ""} for case in selected],
        locale=locale, contract_version=2,
        result_meta=json.dumps({"run_kind": RUN_KIND, "admission": admission,
                                "phase": phase, "basis_id": None, "test_basis": None,
                                "selected_case_ids": selected_ids, "spec_cases": all_cases,
                                "chain": chain_context}, ensure_ascii=False),
    )


def merge_run_meta(run_id: str, **updates) -> dict:
    """Read-modify-write of one run's result_meta under the admission lock.

    The worker, a chain attaching to the run and the report bookkeeping all write here;
    merging keeps one writer from dropping another's keys (the chain context above all).
    """
    from flowgate.delivery.verify.runs import service as runner
    with runner._admission_lock:
        current = db_test_runs.get_run(run_id) or {}
        meta = test_spec_service.load_result_meta(current.get("result_meta"))
        meta.update(updates)
        db_test_runs.set_run_result_meta(run_id, json.dumps(meta, ensure_ascii=False))
    return meta


def admit_on_approval(doc: dict, parsed: dict, selected: list[dict], *, runner_id: str,
                      locale: str) -> dict:
    """Queue the approved TS's automated Cases and open its report (step 5).

    Called inside the approval's DB transaction and admission lock, after the TS row was
    updated: a failure here rolls the approval back with it, so there is never an approved
    TS without its run or a run without its approval. Nothing here touches the source.
    """
    from flowgate.delivery.verify.runs import service as runner
    from flowgate.delivery.verify.runs import spec_results  # noqa: PLC0415
    run = _insert_run(doc, parsed["cases"], selected, runner_id=runner_id, locale=locale,
                      triggered_via="ui", admission=ADMISSION_APPROVAL, chain_context=None)
    tsr_doc_id = (None if spec_results.writes_no_report(doc)     # a test card's scenario writes no report (TSR)
                  else runner.open_execution_tsr(doc, parsed["cases"], run, locale=locale))
    return {"run": db_test_runs.get_run(run["run_id"]) or run, "tsr_doc_id": tsr_doc_id,
            "selected_case_ids": [case["case_id"] for case in selected]}


ANY_RUN = object()


def attach_chain(doc: dict, chain_context: dict, *, run_id=ANY_RUN) -> dict | None:
    """Hand an unmanned chain to the server run its TS approval already started.

    the chain reaches the TSR head after the approval queued a run. Instead of
    refusing ``run_in_progress`` the chain rides that run (its context goes into the run's
    meta, so the recorded result carries it). A run that already PASSed the gate for this
    revision is attached as ``finished``. Anything else is not attachable: a new run starts.

    ``run_id`` narrows the run in progress the chain may ride: by default any; a run id
    rides only that run (the caller holds its run lock); None rides none.
    """
    from flowgate.delivery.verify.runs import service as runner
    doc_id = doc["doc_id"]
    with runner._admission_lock:
        running = db_test_runs.get_running_by_doc(doc_id)
        if running and run_id is not ANY_RUN and running["run_id"] != run_id:
            running = None
        if running and running.get("contract_version") == test_spec_service.CONTRACT_SPEC:
            meta = merge_run_meta(running["run_id"], chain=chain_context)
            return {**runner._run_response(running), "attached": True,
                    "basis_id": meta.get("basis_id"),
                    "selected_case_ids": meta.get("selected_case_ids") or []}
    latest = db_test_runs.latest_by_doc(doc_id)
    if (latest and latest.get("contract_version") == test_spec_service.CONTRACT_SPEC
            and latest.get("status") == "passed" and latest.get("overall") == "PASS"
            and (latest.get("revision_no") or 0) == (doc.get("revision_no") or 0)):
        tsr = runner._active_tsr_for_ts(doc)
        if tsr and runner.tsr_gate_state(tsr).get("passed"):
            meta = test_spec_service.load_result_meta(latest.get("result_meta"))
            return {**runner._run_response(latest), "attached": True, "finished": True,
                    "tsr_doc_id": tsr["doc_id"], "basis_id": meta.get("basis_id"),
                    "selected_case_ids": []}
    return None


_attach_chain = attach_chain


def _stop_chain_without_result(doc: dict, run_id: str) -> None:
    """A run that ended without recording a result still answers its chain.

    A prepare refusal or an execution error records no result, so the result path never
    reaches the test gate. A chain riding this run would wait forever: tell the human why it
    stopped and let the gate relabel the parked chain as blocked.
    """
    from flowgate.delivery.verify.runs import service as runner
    finished = db_test_runs.get_run(run_id) or {"run_id": run_id}
    if not test_spec_service.load_result_meta(finished.get("result_meta")).get("chain"):
        return
    try:
        runner._maybe_notify_chain_failure(doc, {**finished, "triggered_via": "token"})
        runner.continue_chain_after_test_gate(doc, None)
    except Exception:  # noqa: BLE001 -- the run's terminal state is already written
        runner.logger.warning("chain stop after %s failed", run_id, exc_info=True)


def admit(doc_id: str, *, case_id: str | None, runner_id: str, locale: str,
           triggered_via: str = "ui", chain_context: dict | None = None,
           execution_token: dict | None = None, graph_code_run: dict | None = None) -> dict:
    """[Run again] / Case run / chain hand-off.

    The stored Basis is not asked: the run measures the source when it prepares. The
    remaining conditions are the existing ones -- valid TS, report not approved, no run
    in progress, no FAIL awaiting its origin review.
    """
    from flowgate.delivery.verify.runs import service as runner
    doc, parsed = runner.load_spec_ts(doc_id)
    paired = runner._active_tsr_for_ts(doc)
    # Approval does not lock execution; changed results reopen only the report.
    if chain_context is not None and case_id is None:
        attached = attach_chain(doc, chain_context)
        if attached is not None:
            return attached
    all_cases = parsed["cases"]
    selected = _select(all_cases, case_id, doc_id)
    # a TEST card's code run makes its attempt tree first when no AI of the attempt made it (``run_availability``)
    availability = run_availability(doc, execution_token, prepare=bool(execution_token and graph_code_run))
    hold = False
    if not availability["run_available"]:
        if not _git_enabled(doc.get("project_id")):
            raise runner._http_error(409, GIT_DISABLED, doc_id=doc_id)
        if execution_token:
            detail = availability.get("run_block_detail")
            raise runner._http_error(409, availability["run_block_reason"], doc_id=doc_id,
                                     **({"reason": detail} if detail else {}))
        hold = True
    with runner._admission_lock:
        blocker = admission_blocker(doc_id)
        if blocker:
            raise runner._http_error(409, blocker["error"], run_id=blocker["run_id"])
        run = _insert_run(doc, all_cases, selected, runner_id=runner_id, locale=locale,
                          triggered_via=triggered_via, admission=ADMISSION_REQUEST,
                          chain_context=chain_context,
                          phase=PHASE_WORKTREE if hold else PHASE_QUEUED)
        if hold:
            db_test_runs.hold_run(run["run_id"])
        if (execution_token and execution_token.get("token_id")) or graph_code_run:
            meta = test_spec_service.load_result_meta(run.get("result_meta"))
            if execution_token and execution_token.get("token_id"):
                meta["execution_token_id"] = execution_token["token_id"]
            if graph_code_run:
                meta[GRAPH_CODE_RUN] = graph_code_run      # the TEST card this run hands on when it ends
            db_test_runs.set_run_result_meta(run["run_id"], json.dumps(meta, ensure_ascii=False))
            run = db_test_runs.get_run(run["run_id"])
        try:
            from flowgate.delivery.verify.runs import spec_results  # noqa: PLC0415
            if not spec_results.writes_no_report(doc):   # a test card's scenario writes no report (TSR)
                runner.open_execution_tsr(doc, all_cases, run, locale=locale)
        except Exception:  # noqa: BLE001 -- the run still records; finalize assembles the report
            runner.logger.warning("opening the report for %s failed", run["run_id"], exc_info=True)
    runner._emit_started(doc, run)
    if hold:
        runner._emit_phase(doc, run, PHASE_WORKTREE)
        threading.Thread(target=_prepare_worktree, args=(doc, run["run_id"]), daemon=True,
                         name="test-run-worktree").start()
    return {**runner._run_response(run), "basis_id": None, "phase": PHASE_WORKTREE if hold else PHASE_QUEUED,
            "selected_case_ids": [case["case_id"] for case in selected]}


class ExecutionRootResolver:
    @staticmethod
    def prepare(doc: dict, run: dict, cases: list[dict]) -> tuple[dict, Path, Path]:
        """Run root and run Basis in one read.

        Under this Group's source lock (holder ``run_prepare``; writes of the same Group
        wait, other Groups do not) the worktree is copied into the run's disposable root
        while every copied byte is hashed. The fingerprint of those bytes is the run's
        Basis: what runs is exactly what was measured, uncommitted and untracked work
        included, and a live change after the copy never reaches the run. The lock covers
        the copy only, never the execution. Nothing is stored on the TS; the caller keeps
        the Basis on the run. Refusals are ``ValueError("<code>: <detail>")``.
        """
        from flowgate.infra.git.locks import manager as lock_manager
        from flowgate.delivery.verify.runs import service as runner
        revision = run.get("revision_no") or 0
        current_doc = db_docs.get_by_id(doc["doc_id"]) or doc
        if (current_doc.get("revision_no") or 0) != revision:
            raise ValueError("ts_changed_before_execution")
        scratch = runner._scratch_dir(doc, run["run_id"])
        root = scratch / "source"
        if not runner._remove_scratch(scratch):
            raise ValueError("basis_capture_failed:scratch_cleanup_failed")
        scratch.mkdir(parents=True, exist_ok=True)
        try:
            project_id, group_id = current_doc.get("project_id"), current_doc.get("group_id")
            lock = None
            if project_id and group_id:
                outcome, ctx = lock_manager.acquire_group(project_id, group_id,
                                                          holder_kind="run_prepare",
                                                          mode="run_prepare")
                if not outcome.ok:
                    raise ValueError("basis_capture_failed:source_busy")
                lock = (ctx, outcome.lock_key)
            try:
                run_meta = test_spec_service.load_result_meta(run.get("result_meta"))
                token_id = run_meta.get("execution_token_id")
                source = None
                if token_id:
                    from flowgate.account.identity.repository import tokens
                    from flowgate.flow.graph.ports import graph_source_hooks
                    token = tokens.get_by_id(token_id)
                    if not token or token.get("doc_ref") != doc["doc_id"] or token.get("group_id") != group_id:
                        raise ValueError("basis_capture_failed:execution_token_binding_changed")
                    # A TEST card's code run is the server's, not an AI's write: it runs while no AI works
                    # (the Graph run may be idle meanwhile), as a person's own-token registration does.
                    graph_source_hooks.require_writable(
                        token, GRAPH_CODE_RUN_OPERATION if run_meta.get(GRAPH_CODE_RUN) else "test_run")
                    source = graph_source_hooks.source_root(token)
                try:
                    group_basis = test_basis_service.resolve(current_doc, cases) if source is not None else None
                except test_basis_service.BasisUnverifiable as exc:
                    raise ValueError("basis_capture_failed:" + exc.code) from exc
                basis = test_basis_service.measure_run(current_doc, cases, root,
                    run_id=run["run_id"], **({"source": source} if source is not None else {}))
                if source is not None:
                    basis["binding"].update(execution_token_id=token_id,
                                            group_basis_id=group_basis["basis_id"])
            finally:
                if lock is not None:
                    lock_manager.release(*lock)
        except Exception:
            runner._remove_scratch(scratch)
            raise
        return basis, root, scratch


# Prepare refusals end the run under their own error, no Case started: the run could
# not copy and measure its source (source busy or changed mid-copy, a limit, an automated
# test file missing or not an asset) or the TS changed while queued. None of them is a
# FAIL (step 6).
_PREPARE_REFUSALS = {"test_asset_not_captured", "basis_capture_failed",
                     "automation_asset_missing", "product_source_or_invalid_test_asset",
                     "test_asset_path_case_mismatch", "ts_changed_before_execution",
                     "source_root_missing"}


def _python(env: dict) -> str:
    return shutil.which("python", path=env.get("PATH")) or sys.executable


def _env_path(env: dict) -> str:
    return next((value for key, value in env.items() if key.upper() == "PATH"), "")


def command_env(env: dict, root: Path) -> dict:
    """A run_command Case's env: the spec run's env with the controlled PATH of ``root`` (also
    built again where the queued command starts, ``command_requests`` ``testrun``)."""
    path_value, _ = command_policy.controlled_path(root, _env_path(env))
    out = {key: value for key, value in env.items() if key.upper() != "PATH"}
    out["PATH"] = path_value
    return out


def _queued_case(argv: list[str], cwd: Path, env_ref: str, timeout: int, active):
    """One Case process registered on the command queue (test card line) and waited
    for; a cancel of the run cancels it (``_set_current_control``)."""
    from flowgate.delivery.verify.runs import service as runner
    from flowgate.infra.process import command_limits, command_queue, command_requests
    queued = command_queue.enqueue(command_limits.TEST, argv, cwd, env_ref=env_ref, timeout_seconds=timeout)
    handle = command_requests.QueueHandle(queued["run_id"])
    if active is not None:
        runner._set_current_control(active, handle)
    try:
        return command_requests.outcome(command_queue.wait(
            handle.run_id, cancelled=(lambda: active.cancel_event.is_set()) if active is not None else None))
    finally:
        if active is not None:
            runner._clear_current_control(active, handle)


def _not_run(result) -> str | None:
    """Why a queued Case never gave a result (refused, could not start, interrupted), else None."""
    from flowgate.infra.process import command_requests
    if result.refusal is not None:
        return command_requests.refusal_text(result.refusal)
    if result.spawn_failed:
        return "process owner unavailable: " + (result.stderr_tail or result.error_code or "")
    if result.unfinished and not result.timed_out and not result.cancelled:
        return str(result.error_code or "command_failed")
    return None


# The end of a code Case's output its 「actual result」 shows (the evidence file keeps it whole).
ACTUAL_OUTPUT_CHARS = 1000
ACTUAL_CHARS = 4000


def _with_output(actual: str, output: str) -> str:
    """A code Case's 「actual result」 with the output the command printed (``_shown_output``: the stream its
    output evidence file holds) after its exit line; a long output keeps its end and says it was cut. No output: as is."""
    if not output:
        return actual[:ACTUAL_CHARS]
    if len(output) > ACTUAL_OUTPUT_CHARS:
        part = (f"\noutput (last {ACTUAL_OUTPUT_CHARS} of {len(output)} chars, truncated):\n"
                + output[-ACTUAL_OUTPUT_CHARS:])
    else:
        part = "\noutput:\n" + output
    return actual[:ACTUAL_CHARS - len(part)] + part


def _shown_output(raw: bytes | None, text: str) -> str:
    """The output a code Case's 「actual result」 shows -- the bytes of the stream its output evidence
    file keeps, decoded as UTF-8 with each byte that is not UTF-8 written ``\\xNN`` (nothing is dropped, so
    a stream with any byte shows something). Without bytes (a run that kept none): the stream's text tail."""
    if raw is None:
        return text or ""
    return bytes(raw).decode("utf-8", "backslashreplace")


def _execution_ms(outcome) -> int:
    """How long a queued Case command ran -- its worker's measure from the process start
    (``command_runs.duration_ms``), never the wait in the queue. 0 when no process ran."""
    return int(getattr(outcome, "duration_ms", None) or 0)


def _command_args(loc: dict, junit_path: Path) -> list[str]:
    """run_command arguments with the placeholders filled; ``{target}`` is cwd-relative."""
    command = loc["command"]
    folder = command["cwd"]
    path = loc.get("path") or ""
    target = path if folder == "." or not path else posixpath.relpath(path, folder)
    node = loc.get("node") or ""
    args = []
    for arg in command["args"]:
        if arg == test_basis_service.PLACEHOLDER_NODE and not node:
            continue
        args.append(arg.replace(test_basis_service.PLACEHOLDER_TARGET, target)
                    .replace(test_basis_service.PLACEHOLDER_NODE, node)
                    .replace(test_basis_service.PLACEHOLDER_JUNIT, str(junit_path)))
    return args


def _automatic_timeout(active) -> int:
    """A Case saved before its own time limit existed: the value its card had (else the default)."""
    from flowgate.delivery.verify.runs import service as runner
    run_id = getattr(active, "run_id", None)
    run = db_test_runs.get_run(run_id) if run_id else None
    doc = db_docs.get_by_id(run["doc_id"]) if run else None
    return runner.automatic_case_timeout(doc) if doc else test_spec_service.CASE_TIMEOUT_DEFAULT


def _case_timeout(case: dict | None, active) -> int:
    """the seconds this Case's command may run -- the Case's own ``timeout_sec``."""
    if case and case.get("timeout_sec") not in (None, ""):
        return test_spec_service.case_timeout(case)
    return test_spec_service.case_timeout({}, _automatic_timeout(active))


class ExistingRunnerAdapter:
    @staticmethod
    def run_pytest(nodeid: str, root: Path, scratch: Path, active,
                   case: dict | None = None, cwd: Path | None = None) -> tuple[str, str, int | None, str, int]:
        """One pytest node in the run root (or in ``cwd``, a checked folder inside it, with ``nodeid`` relative to
        it), through the command queue (test card line).

        Process ownership, timeout, cancel and output tails are the queue's controller's
        (the layer TR Self-check and Chat use); the command, its environment and what the
        result means stay the spec run's own. The last value is the command's execution time in ms
        (``_execution_ms``); the output and its evidence file stay as they were.
        """
        from flowgate.delivery.verify.runs import service as runner
        from flowgate.infra.process import command_requests
        junit_path = scratch / ("junit_" + str(abs(hash(nodeid))) + ".xml")
        # Server secrets filtered out, project variables kept. The
        # same env is built again where the command starts (``testrun`` env builder).
        port = runner._allocate_port()
        env = process_runner.child_env(runner._execution_env(port, scratch),
                                       policy=process_runner.CHILD_ENV_POLICY_DEFAULT)
        argv = [_python(env), "-m", "pytest", nodeid, "-q", "-p", "no:cacheprovider",
                "--junitxml=" + str(junit_path)]
        timeout = _case_timeout(case, active)
        outcome = _queued_case(argv, cwd or root, command_requests.env_ref(
            "testrun", port=port, scratch=str(scratch), root=str(root), command=None), timeout, active)
        reason = _not_run(outcome)
        if reason is not None:
            return "error", "", None, reason, _execution_ms(outcome)
        output = outcome.stdout_tail + outcome.stderr_tail
        if outcome.timed_out:
            result = "timeout"
        else:
            result = "pass" if outcome.exit_code == 0 else "fail"
        xml = junit_path.read_text(encoding="utf-8") if junit_path.is_file() else ""
        return result, xml, outcome.exit_code, output[-4000:], _execution_ms(outcome)

    @staticmethod
    def run_command(case: dict, loc: dict, root: Path, scratch: Path, active, *,
                    submitted_by: str, source_identity: dict | None) -> dict:
        """One Case's run_command in the run root; returns its result.

        The command is resolved and checked again in the run's copy by the TR Self-check
        command policy (deny list, operators, inline code, launcher rules, cwd inside the
        root) and runs without a shell through tr_self_check_executor, with the spec run's
        environment, timeout and cancel. Exit 0 is PASS, any other exit FAIL; a timeout, a
        refused command or a process that could not start is BLOCKED. A JUnit XML report
        written to ``{junit}`` is read as evidence and a failed test in it is a FAIL.
        """
        from flowgate.delivery.verify.runs import service as runner
        from flowgate.infra.process import command_requests
        command = loc["command"]
        junit_path = scratch / ("junit_" + str(abs(hash(case["case_id"]))) + ".xml")
        args = _command_args(loc, junit_path)
        shown = " ".join([command["program"], *args])
        # A command naming no test file is its own source.
        source = (loc["path"] + ("::" + loc["node"] if loc.get("node") else "")) if loc.get("path") else shown
        base = {"case_id": case["case_id"], "execution_mode": "automated",
                "source_name": source[:500],
                "source_identity": source_identity or {}, "checked_by": submitted_by}

        def blocked(actual: str, log: str = "") -> dict:
            evidence = [{"kind": "structured", "value": f"command: {shown} (cwd {command['cwd']})"}]
            if log:
                evidence.append({"kind": "log", "value": log[-4000:]})
            return {**base, "status": "BLOCKED", "actual": actual, "evidence": evidence}

        port = runner._allocate_port()
        env = process_runner.child_env(runner._execution_env(port, scratch),
                                       policy=process_runner.CHILD_ENV_POLICY_DEFAULT)
        path_value, _ = command_policy.controlled_path(root, _env_path(env))
        try:
            cwd = command_policy.validate_cwd(root, command["cwd"])
            resolved = command_policy.resolve_command(command["program"], args, root, path_value)
        except command_policy.PolicyError as exc:
            return blocked("command refused: " + exc.code)
        argv = [resolved.executable, *resolved.argv_prefix, *args]
        timeout = _case_timeout(case, active)
        # the env (``command_env``) is built again where the queued command starts
        outcome = _queued_case(argv, cwd, command_requests.env_ref(
            "testrun", port=port, scratch=str(scratch), root=str(root), path=True, command=None), timeout, active)
        base["duration_ms"] = _execution_ms(outcome)
        reason = _not_run(outcome)
        if reason is not None:
            return blocked(reason)
        base["exit_code"] = None if outcome.timed_out else outcome.exit_code
        # stderr when the command wrote any, else stdout; the bytes decide when the run kept them
        stdout_raw, stderr_raw = command_requests.output_raw(outcome)
        use_stderr = bool(stderr_raw) if stderr_raw is not None else bool(outcome.stderr_tail)
        base["stderr_tail"] = (outcome.stderr_tail if use_stderr else outcome.stdout_tail) or ""
        # the same stream as written, for the output evidence file; ``execute`` takes it off the result
        base["output_raw"] = stderr_raw if use_stderr else stdout_raw
        # what the 「actual result」 shows of it: those same bytes, readable (``shown_output``)
        shown_output = _shown_output(base["output_raw"], base["stderr_tail"])
        output = (outcome.stdout_tail + outcome.stderr_tail)[-4000:]
        if outcome.timed_out:
            return blocked(f"timeout after {timeout}s", output)
        status = "PASS" if outcome.exit_code == 0 else "FAIL"
        actual = f"exit {outcome.exit_code}"
        evidence = [{"kind": "structured",
                     "value": f"command: {shown} (cwd {command['cwd']}) exit={outcome.exit_code}"}]
        if junit_path.is_file():
            try:
                tests = test_spec_service.parse_junit_xml(
                    junit_path.read_text(encoding="utf-8"), submitted_by=submitted_by,
                    now=now_iso(), default_source_identity=source_identity)
            except test_spec_service.SpecResultError as exc:
                evidence.append({"kind": "text", "value": "junit report unreadable: " + exc.detail})
            else:
                failed = [item for item in tests if item["status"] == "FAIL"]
                if failed:
                    status = "FAIL"
                actual += f", junit {len(tests) - len(failed)}/{len(tests)} passed"
                if failed:
                    actual += ": " + (failed[0].get("actual") or failed[0].get("source_name") or "")
                evidence.extend(item["evidence"][0] for item in tests[:10])
        if output:
            evidence.append({"kind": "log", "value": output})
        # The output shown is the stream the Case's output evidence file keeps, from its bytes.
        return {**base, "status": status, "actual": _with_output(actual, shown_output),
                "evidence": evidence}


def _pytest_results(case: dict, loc: dict, xml: str, exit_code, output: str, *, run: dict,
                    identity: dict, selected_ids: set, results: list) -> list[dict]:
    """The legacy pytest node's results (appended to ``results``); returns the mapped ones."""
    if xml:
        parsed = test_spec_service.parse_junit_xml(
            xml, submitted_by=run.get("runner_id") or "system", now=now_iso(),
            default_source_identity=identity,
        )
        if loc["capability"] == "case_selectable" and len(parsed) == 1:
            parsed[0]["case_id"] = case["case_id"]
        for item in parsed:
            if not item.get("case_id") or not any(
                test_spec_service.case_id_key(item["case_id"]) ==
                test_spec_service.case_id_key(selected_id) for selected_id in selected_ids
            ):
                item["case_id"] = None  # Preserve as unmapped evidence; never run manual/external.
        results.extend(parsed)
        return [item for item in parsed if item.get("case_id")]
    blocked = {"case_id": case["case_id"], "status": "BLOCKED",
               "actual": "pytest produced no JUnit report",
               "evidence": [{"kind": "log", "value":
                             ("pytest exit=" + str(exit_code) + "\n" + output)[-4000:]}],
               "execution_mode": "automated"}
    results.append(blocked)
    return [blocked]


def _enter_phase(doc: dict, run: dict, phase: str) -> None:
    from flowgate.delivery.verify.runs import service as runner
    merge_run_meta(run["run_id"], phase=phase)
    runner._emit_phase(doc, run, phase)


def _record_basis(doc: dict, run: dict, basis: dict) -> dict:
    """Keep the run's Basis on the run (step 4) and leave an audit event."""
    from flowgate.flow.workflow.repository import events as db_events
    binding = basis.get("binding") or {}
    execution_root = {"kind": "disposable_copy", "basis_id": basis["basis_id"],
                      "source": basis.get("source"), "binding": binding,
                      "source_identity": test_basis_service.source_identity(basis),
                      "disposable": True}
    merge_run_meta(run["run_id"], basis_id=basis["basis_id"], test_basis=basis,
                   execution_root=execution_root)
    db_events.insert_event(doc["doc_id"], "test_spec_basis_created", note=json.dumps({
        "basis_id": basis["basis_id"], "ts_revision_no": basis.get("ts_revision_no"),
        "run_id": run["run_id"], "source": basis["source"],
        "git_revision": binding.get("git_revision"), "source_dirty": binding.get("source_dirty"),
        "metrics": binding.get("metrics"),
        "manifest_hash": basis["test_assets"]["manifest_hash"],
    }, ensure_ascii=False))
    return execution_root


def execute(run: dict) -> None:
    from flowgate.delivery.verify.runs import service as runner
    run_id = run["run_id"]
    doc = db_docs.get_by_id(run["doc_id"])
    if doc is None:
        db_test_runs.finish_run(run_id=run_id, status="failed", error="doc_not_found")
        return
    meta = test_spec_service.load_result_meta(run.get("result_meta"))
    if meta.get("phase") == PHASE_WORKTREE:
        return  # still held for its worktree; released runs are picked again
    spec_cases = meta["spec_cases"]
    selected_ids = set(meta["selected_case_ids"])
    active = runner._register_active_run(run_id)
    scratch = None
    try:
        if runner._bail_if_cancelled(run_id, doc, active):
            return
        _enter_phase(doc, run, PHASE_PREPARING)
        try:
            basis, root, scratch = ExecutionRootResolver.prepare(doc, run, spec_cases)
        except ValueError as exc:
            code, _, reasons = str(exc).partition(":")
            if code.strip() not in _PREPARE_REFUSALS:
                raise
            # Not run at all: the run could not copy and measure its source. The terminal
            # write takes the run lock a binding chain holds, so the chain's token exists
            # whenever its context does (test_run_service.hand_chain_to_server_run).
            with runner._get_run_lock(run_id):
                merge_run_meta(run_id, phase=PHASE_FINISHED,
                               prepare_refused={"error": code.strip(), "reasons": reasons.strip()})
                db_test_runs.finish_run(run_id=run_id, status="failed", error=code.strip())
            runner._emit_finished(doc, db_test_runs.get_run(run_id) or run, None)
            _stop_chain_without_result(doc, run_id)
            return
        _record_basis(doc, run, basis)
        executed_identity = test_basis_service.source_identity(basis)
        if runner._bail_if_cancelled(run_id, doc, active):
            return
        _enter_phase(doc, run, PHASE_EXECUTING)
        results = []
        executed_nodes = set()
        titles = {test_spec_service.case_id_key(case["case_id"]): case.get("title")
                  for case in spec_cases}
        reported_ids: list[str] = []
        # test files missing from the source block only the Cases that need them
        missing = test_basis_service.missing_assets(basis)
        for case in spec_cases:
            if case["case_id"] not in selected_ids or active.cancel_event.is_set():
                continue
            loc = AutomationRefResolver.resolve(case)
            gap = test_basis_service.case_missing_assets(case, missing)
            if gap:
                # Not run: its file is missing. BLOCKED with the paths, and the next Case runs.
                exit_code, output, output_raw, duration_ms = None, "", None, 0
                outcome = {"case_id": case["case_id"], "status": "BLOCKED", "execution_mode": "automated",
                           "actual": "automation_asset_missing: " + ", ".join(gap),
                           "evidence": [{"kind": "structured",
                                         "value": "test asset missing from the source: " + ", ".join(gap)}]}
                results.append(outcome)
                node_results = [outcome]
            elif loc.get("command"):
                # One Case, one command: its verdict belongs to this Case only.
                outcome = ExistingRunnerAdapter.run_command(
                    case, loc, root, scratch, active, submitted_by=run.get("runner_id") or "system",
                    source_identity=executed_identity)
                if active.cancel_event.is_set():
                    break
                exit_code = outcome.get("exit_code")
                output = outcome.get("stderr_tail") or ""
                output_raw = outcome.pop("output_raw", None)     # bytes: never kept in the run's results
                duration_ms = int(outcome.get("duration_ms") or 0)
                results.append(outcome)
                node_results = [outcome]
            else:
                nodeid = loc["path"] + ("::" + loc["node"] if loc.get("node") else "")
                if nodeid in executed_nodes:
                    continue
                executed_nodes.add(nodeid)
                _, xml, exit_code, output, duration_ms = ExistingRunnerAdapter.run_pytest(
                    nodeid, root, scratch, active, case=case)
                output_raw = None     # its output file stays the text tail as before (only the duration is recorded separately)
                if active.cancel_event.is_set():
                    break
                node_results = _pytest_results(case, loc, xml, exit_code, output, run=run,
                                               identity=executed_identity,
                                               selected_ids=selected_ids, results=results)
            from flowgate.delivery.verify.runs import evidence as test_evidence_service
            for item in node_results:
                # One value, the command's execution time, for the case row (the report)
                # and the evidence summary alike; the queue wait is not in it.
                test_evidence_service.record_execution(doc, run, item["case_id"], exit_code,
                                                       duration_ms, output, output_raw)
                if item.get("status") == "PASS" and exit_code != 0:
                    item["status"] = "FAIL"
            if node_results:
                # the Case result is kept and shown before the remaining Cases run.
                reported_ids.extend(item["case_id"] for item in node_results)
                merge_run_meta(run_id, reported_case_ids=reported_ids)
                runner.record_execution_progress(doc, run_id, node_results)
            # one Case-finished event per Case as its result arrives.
            for index, item in enumerate(node_results, start=len(reported_ids) - len(node_results) + 1):
                runner._emit_case_finished(doc, run, {
                    "case_no": item["case_id"],
                    "case_title": titles.get(test_spec_service.case_id_key(item["case_id"])),
                    "result": item.get("status"), "exit_code": exit_code,
                }, index, len(selected_ids))
        _enter_phase(doc, run, PHASE_FINALIZING)
        # finalizing step 3: measure the live source once, before any lock. The
        # result is recorded under the executed Basis either way; this decides its gate.
        live = None
        if results and not active.cancel_event.is_set():
            live = test_basis_service.run_live_state(db_docs.get_by_id(doc["doc_id"]), basis, spec_cases)
        with runner._get_run_lock(run_id):
            if active.cancel_event.is_set():
                merge_run_meta(run_id, phase=PHASE_FINISHED)
                runner._finalize_cancelled(run_id, doc)
                return
            # A chain may have attached while this run executed: read its context now.
            live_meta = merge_run_meta(run_id, phase=PHASE_FINISHED)
            chain = live_meta.get("chain")
            finished_execution = False
            if results:
                with runner._admission_lock:
                    recorded = runner.record_spec_results(
                        doc_id=doc["doc_id"], runner_id=run["runner_id"],
                        # A chain-carried result is the chain's (its token decides resume).
                        triggered_via="token" if chain else run["triggered_via"],
                        results=results,
                        locale=run.get("locale") or "ko", execution_run_id=run_id,
                        execution_basis=basis, execution_cases=spec_cases,
                        execution_live=live, chain_context=chain,
                    )
                    db_test_runs.finish_run(run_id=run_id, status="passed",
                                            case_passed=len(results), case_failed=0)
                    finished_execution = True
                    # The live verdict travels in the record: finalize does not measure again.
                    runner.finalize_spec_results(recorded["doc"], recorded["run"],
                                                 locale=run.get("locale") or "ko")
            if not finished_execution:
                db_test_runs.finish_run(run_id=run_id, status="passed", case_passed=0,
                                        case_failed=0)
        runner._emit_finished(doc, db_test_runs.get_run(run_id) or run, None)
    except Exception as exc:
        runner.logger.warning("spec execution failed for %s: %s", run_id, exc, exc_info=True)
        with runner._get_run_lock(run_id):
            try:
                merge_run_meta(run_id, phase=PHASE_FINISHED)
            except Exception:  # noqa: BLE001 -- the terminal write below matters more
                pass
            db_test_runs.finish_run(run_id=run_id, status="failed", error="spec_execution_error")
        runner._emit_finished(doc, db_test_runs.get_run(run_id) or run, None)
        _stop_chain_without_result(doc, run_id)
    finally:

        if scratch:
            runner._remove_scratch(scratch)
        runner._unregister_active_run(run_id)
        _after_graph_code_run(doc, run_id)


def _after_graph_code_run(doc: dict, run_id: str) -> None:
    """The run has ended: a TEST card's code run hands its card on (``ts_code_first.after_code_run``) -- the report
    taken when every Case has its result, else the AI for the Cases left. Any other run: nothing. The card side is
    reached through the run end hook port (``run_end_hooks``, registered by the card settings); it never raises."""
    from flowgate.ai.invoke import run_end_hooks
    finished = db_test_runs.get_run(run_id) or {}
    if finished.get("status") in ("running", "cancelling"):
        return
    if not test_spec_service.load_result_meta(finished.get("result_meta")).get(GRAPH_CODE_RUN):
        return
    run_end_hooks.test_code_run_ended(finished)
