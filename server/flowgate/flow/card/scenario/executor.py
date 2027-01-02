"""Code case executor of a test card scenario (F198-4 design 3.7).

Starting code case runs opens one engine job: a ``test_runs`` row of kind ``scenario_execution`` with no case rows,
carrying only the run ids it executes and their definition versions. The existing worker picks it like any run and
hands it here. The job uses the engine as it is -- queue, worktree copy and Basis measurement under the Group's
source lock, the command policy and the process queue -- and writes each result to its case run and the run's
evidence (``service.judge_code_run``), never to ``test_run_cases`` or a result record (``insert_spec_run``). The job
is not history: it only queues, cancels and tells a run left by a restart (``service._reconcile``).
"""
from __future__ import annotations

import json
import posixpath
from pathlib import Path
from typing import Optional

from flowgate.delivery.verify.repository import scenario_store as store
from flowgate.delivery.verify.repository import ts_runs as db_test_runs
from flowgate.delivery.verify.runs import basis as test_basis
from flowgate.delivery.verify.runs import service as runs_service
from flowgate.delivery.verify.runs import spec as test_spec
from flowgate.flow.card.scenario import service
from flowgate.workspace.document.attachments.errors import AttachmentError
from flowgate.workspace.document.repository import documents as db_docs

PHASE_QUEUED, PHASE_PREPARING, PHASE_EXECUTING, PHASE_FINISHED = "queued", "preparing", "executing", "finished"


def _meta(job: dict) -> dict:
    return test_spec.load_result_meta(job.get("result_meta"))


def is_job(run: dict) -> bool:
    return _meta(run).get("run_kind") == service.EXEC_KIND


def active_job(scenario: dict) -> Optional[dict]:
    """The scenario's engine job still queued or running: one at a time per scenario."""
    running = db_test_runs.get_running_by_doc(scenario["anchor_doc_id"])
    return running if running and is_job(running) else None


def open_job(scenario: dict, doc: dict, *, runner_id: str, locale: str, token: Optional[dict]) -> dict:
    """The engine job of a code case run request (the caller binds its runs in the same transaction)."""
    job = db_test_runs.insert_run(doc_id=doc["doc_id"], revision_no=doc.get("revision_no") or 0,
                                  triggered_via="token" if token else "ui", runner_id=runner_id, cases=[],
                                  locale=locale)
    meta = {"run_kind": service.EXEC_KIND, "scenario_id": scenario["scenario_id"], "phase": PHASE_QUEUED,
            "exec_ids": [], "definition_versions": {},
            "execution_token_id": (token or {}).get("token_id")}
    db_test_runs.set_run_result_meta(job["run_id"], json.dumps(meta, ensure_ascii=False))
    return db_test_runs.get_run(job["run_id"])


def bind_job(job: dict, runs: list[dict]) -> None:
    meta = _meta(db_test_runs.get_run(job["run_id"]) or job)
    meta["exec_ids"] = [run["exec_id"] for run in runs]
    meta["definition_versions"] = {run["exec_id"]: run["definition_version"] for run in runs}
    db_test_runs.set_run_result_meta(job["run_id"], json.dumps(meta, ensure_ascii=False))


def _set_phase(job_id: str, phase: str, **more) -> None:
    current = db_test_runs.get_run(job_id) or {}
    meta = _meta(current)
    meta.update(phase=phase, **more)
    db_test_runs.set_run_result_meta(job_id, json.dumps(meta, ensure_ascii=False))


def _end(run: dict, state: str, **result) -> None:
    """End one run of the job; the scenario's change number goes up with every run that ended."""
    if store.finish_run(run["exec_id"], state=state, **result) is not None:
        store.bump_change_seq(run["scenario_id"])


def _close_left(job_id: str, state: str, reason: Optional[str] = None) -> None:
    for run in store.list_engine_job_runs(job_id):
        if run["state"] == "running":
            _end(run, state, **({"broken_reason": reason} if reason else {}))


def _prepare(doc: dict, job: dict, cases: list[dict]) -> tuple[dict, Path, Path, dict]:
    """The run root and its Basis in one read under the Group's source lock (``ExecutionRootResolver.prepare``),
    and, for a run in a card attempt's tree, each case's Group worktree Basis at that moment."""
    from flowgate.infra.git.locks import manager as lock_manager
    from flowgate.delivery.verify.runs import service as runner
    scratch = runner._scratch_dir(doc, job["run_id"])
    root = scratch / "source"
    if not runner._remove_scratch(scratch):
        raise ValueError("basis_capture_failed:scratch_cleanup_failed")
    scratch.mkdir(parents=True, exist_ok=True)
    group_ids: dict = {}
    try:
        project_id, group_id = doc.get("project_id"), doc.get("group_id")
        lock = None
        if project_id and group_id:
            outcome, ctx = lock_manager.acquire_group(project_id, group_id, holder_kind="run_prepare",
                                                      mode="run_prepare")
            if not outcome.ok:
                raise ValueError("basis_capture_failed:source_busy")
            lock = (ctx, outcome.lock_key)
        try:
            token_id = _meta(job).get("execution_token_id")
            source = None
            if token_id:
                from flowgate.account.identity.repository import tokens
                from flowgate.flow.graph.ports import graph_source_hooks
                from flowgate.ai.invoke import spec_execution
                token = tokens.get_by_id(token_id)
                if not token or token.get("doc_ref") != doc["doc_id"] or token.get("group_id") != group_id:
                    raise ValueError("basis_capture_failed:execution_token_binding_changed")
                graph_source_hooks.require_writable(token, spec_execution.GRAPH_CODE_RUN_OPERATION)
                source = graph_source_hooks.source_root(token)
                try:
                    group_ids = {key: live["basis_id"] for key, live in test_basis.case_live(doc, cases).items()}
                except test_basis.BasisUnverifiable as exc:
                    raise ValueError("basis_capture_failed:" + exc.code) from exc
            run_basis = test_basis.measure_run(doc, cases, root, run_id=job["run_id"],
                                               **({"source": source} if source is not None else {}))
            run_basis["binding"]["line"] = service.line_now(
                store.get_scenario(str(_meta(job).get("scenario_id") or "")), doc)
            if source is not None:
                run_basis["binding"].update(execution_token_id=token_id, flow_tree=test_basis.source_now(doc))
        finally:
            if lock is not None:
                lock_manager.release(*lock)
    except Exception:
        runner._remove_scratch(scratch)
        raise
    return run_basis, root, scratch, group_ids


def _file(run: dict, case: dict, name: str, data, kind: str, user: dict) -> Optional[str]:
    """One server evidence file of a run; a failed upload is no evidence (the pass rule then breaks the run). Returns
    why the attachment store refused the file (``evidence_limit``), None when it is kept or failed otherwise."""
    try:
        service.store_evidence(run, filename=f"{case['case_label']}-{run['exec_id'][-8:]}-{name}",
                               data=data if isinstance(data, bytes) else str(data).encode("utf-8"),
                               kind=kind, created_by_kind="server", user=user)
        return None
    except Exception as exc:  # noqa: BLE001 -- the run still ends; a missing output keeps it from passing
        from flowgate.delivery.verify.runs import service as runner
        runner.logger.warning("scenario evidence upload failed for %s", run["exec_id"], exc_info=True)
        return (exc.details.get("reason") or exc.code) if isinstance(exc, AttachmentError) else None


def _finish(job: dict, run: dict, case: dict, *, status: str, exit_code, duration_ms, output: str,
            output_raw, actual: str, fields: dict) -> None:
    """The result of one executed code case on its run (3.2): its files first (the output, then the exit log), then
    the pass rule."""
    from flowgate.delivery.verify.runs import evidence as legacy_evidence
    user = {"user_id": job.get("runner_id"), "is_admin": True}
    tail = (output or "")[-4000:]
    if status == "BLOCKED":
        if tail:
            _file(run, case, "error.log", tail, "log", user)
        store.finish_run(run["exec_id"], state="broken", broken_reason=(actual or "blocked")[:500], actual=actual,
                         exit_code=exit_code, duration_ms=duration_ms, output_tail=tail, **fields)
        return
    if output_raw is not None:
        kept = legacy_evidence.output_bytes(output_raw)
    else:
        text = "\n".join(tail.splitlines()[-200:]).strip()
        kept = (text + "\n").encode("utf-8") if text else b""
    # The output first, whatever the exit: it is the run's evidence (exit 0 its pass, else the failure it shows) and
    # takes the scenario's last free evidence place before the logs.
    refused = _file(run, case, "output.txt", kept or f"exit code: {exit_code}\n".encode("utf-8"), "output", user)
    _file(run, case, "exit.txt", f"exit code: {exit_code} · duration: {duration_ms} ms\n", "log", user)
    state, outcome, reason = service.judge_code_run(run["exec_id"], exit_code=exit_code,
                                                    failed_tests=status == "FAIL")
    if refused and reason == service.OUTPUT_EVIDENCE_MISSING:
        reason = f"{reason}: {refused}"
    finished = store.finish_run(run["exec_id"], state=state, outcome=outcome, broken_reason=reason, actual=actual,
                                exit_code=exit_code, duration_ms=duration_ms, output_tail=tail, **fields)
    service.resolve_remarks_of_success(finished)


def pytest_place(root: Path, case: dict, loc: dict) -> tuple[Path, str]:
    """Where a code case run by its target alone (``automation_ref``, no ``run_command``) runs (2.1): in its
    ``run_cwd`` -- checked as a run_command's cwd is, by its text and on disk inside the run root -- with the target
    relative to it; in the run root without one. A ``run_cwd`` outside the root is ``ValueError(<code>)``."""
    from flowgate.delivery.report.self_check import policy as command_policy
    folder = str(case.get("run_cwd") or "").strip()
    node = "::" + loc["node"] if loc.get("node") else ""
    if not folder or folder == ".":
        return root, loc["path"] + node
    folder = test_basis.run_command("pytest", folder)["cwd"]
    try:
        cwd = command_policy.validate_cwd(root, folder)
    except command_policy.PolicyError as exc:
        raise ValueError(exc.code) from exc
    return cwd, posixpath.relpath(loc["path"], folder) + node


def _execute_case(doc: dict, job: dict, run: dict, case: dict, root: Path, scratch: Path, active, run_basis: dict,
                  group_ids: dict, missing: set) -> None:
    from flowgate.ai.invoke.spec_execution import ExistingRunnerAdapter
    spec = service.spec_case(case, run["definition_version"])
    case_basis = test_basis.case_basis(doc, run_basis, spec)
    if group_ids.get(case["case_id"]):
        case_basis["binding"]["group_case_basis_id"] = group_ids[case["case_id"]]
    binding = case_basis.get("binding") or {}
    fields = {"basis_id": case_basis["basis_id"], "basis_detail": case_basis,
              "source_commit": binding.get("git_revision"), "source_dirty": binding.get("source_dirty")}
    gap = test_basis.case_missing_assets(spec, missing)
    if gap:
        store.finish_run(run["exec_id"], state="broken", broken_reason="automation_asset_missing: " + ", ".join(gap),
                         **fields)
        return
    loc = test_basis.locator(spec)
    if loc.get("command"):
        outcome = ExistingRunnerAdapter.run_command(
            spec, loc, root, scratch, active, submitted_by=job.get("runner_id") or "system",
            source_identity=test_basis.source_identity(run_basis))
        if active.cancel_event.is_set():
            return
        _finish(job, run, case, status=outcome["status"], exit_code=outcome.get("exit_code"),
                duration_ms=int(outcome.get("duration_ms") or 0), output=outcome.get("stderr_tail") or "",
                output_raw=outcome.pop("output_raw", None), actual=outcome.get("actual") or "", fields=fields)
        return
    if loc["capability"] not in ("case_selectable", "suite_only"):
        store.finish_run(run["exec_id"], state="broken", broken_reason="case_not_runnable: " + loc["capability"],
                         **fields)
        return
    try:
        cwd, nodeid = pytest_place(root, spec, loc)
    except ValueError as exc:
        store.finish_run(run["exec_id"], state="broken", broken_reason="command refused: " + str(exc), **fields)
        return
    result, _, exit_code, output, duration_ms = ExistingRunnerAdapter.run_pytest(nodeid, root, scratch, active,
                                                                                 case=spec, cwd=cwd)
    if active.cancel_event.is_set():
        return
    status = {"pass": "PASS", "fail": "FAIL"}.get(result, "BLOCKED")
    actual = f"exit {exit_code}" if status != "BLOCKED" else (result if result != "error" else output[-500:])
    _finish(job, run, case, status=status, exit_code=exit_code, duration_ms=int(duration_ms or 0), output=output,
            output_raw=None, actual=actual, fields=fields)


def execute(job: dict) -> None:
    """Run the code cases of one engine job (the worker's ``execute_run`` hands it here)."""
    from flowgate.ai.invoke.spec_execution import _PREPARE_REFUSALS
    from flowgate.delivery.verify.runs import service as runner
    job_id = job["run_id"]
    doc = db_docs.get_by_id(job["doc_id"])
    active = runner._register_active_run(job_id)
    active.locale = job.get("locale")
    scratch = None
    try:
        if doc is None:
            _close_left(job_id, "broken", "anchor_document_missing")
            db_test_runs.finish_run(run_id=job_id, status="failed", error="doc_not_found")
            return
        if runner._bail_if_cancelled(job_id, doc, active):
            _close_left(job_id, "cancelled")
            return
        _set_phase(job_id, PHASE_PREPARING)
        pairs = []
        for exec_id in _meta(job).get("exec_ids") or []:
            run = store.get_run(exec_id)
            if run is None or run["state"] != "running":
                continue
            case = store.get_case(run["case_id"])
            if case is None or case["state"] != "active" or int(case["definition_version"]) != int(
                    run["definition_version"]):
                _end(run, "broken", broken_reason=service.DEFINITION_CHANGED)
                continue
            pairs.append((run, case))
        if not pairs:
            db_test_runs.finish_run(run_id=job_id, status="passed")
            return
        try:
            run_basis, root, scratch, group_ids = _prepare(
                doc, job, [service.spec_case(case, run["definition_version"]) for run, case in pairs])
        except ValueError as exc:
            code, _, reasons = str(exc).partition(":")
            if code.strip() not in _PREPARE_REFUSALS:
                raise
            # Not run at all: every run of the job is broken with the refusal and its cause, none of its cases ran.
            _close_left(job_id, "broken", ": ".join(part for part in (code.strip(), reasons.strip()) if part))
            with runner._get_run_lock(job_id):
                _set_phase(job_id, PHASE_FINISHED, prepare_refused={"error": code.strip(), "reasons": reasons.strip()})
                db_test_runs.finish_run(run_id=job_id, status="failed", error=code.strip())
            return
        _set_phase(job_id, PHASE_EXECUTING, basis_id=run_basis["basis_id"])
        missing = test_basis.missing_assets(run_basis)
        for run, case in pairs:
            if active.cancel_event.is_set():
                break
            current = store.get_run(run["exec_id"])
            if current is None or current["state"] != "running":
                continue                    # cancelled on its own meanwhile
            fresh = store.get_case(case["case_id"])
            if fresh is None or fresh["state"] != "active" or int(fresh["definition_version"]) != int(
                    run["definition_version"]):
                _end(run, "broken", broken_reason=service.DEFINITION_CHANGED)
                continue
            _execute_case(doc, job, current, case, root, scratch, active, run_basis, group_ids, missing)
            store.bump_change_seq(run["scenario_id"])
        with runner._get_run_lock(job_id):
            if active.cancel_event.is_set():
                _close_left(job_id, "cancelled")
                _set_phase(job_id, PHASE_FINISHED)
                runner._finalize_cancelled(job_id, doc)
                return
            _set_phase(job_id, PHASE_FINISHED)
            db_test_runs.finish_run(run_id=job_id, status="passed")
    except Exception:
        runner.logger.warning("scenario code run failed for %s", job_id, exc_info=True)
        _close_left(job_id, "broken", "engine_error")
        with runner._get_run_lock(job_id):
            db_test_runs.finish_run(run_id=job_id, status="failed", error="scenario_execution_error")
    finally:
        _close_left(job_id, "broken", service.ENGINE_JOB_LOST)
        if scratch:
            runner._remove_scratch(scratch)
        runner._unregister_active_run(job_id)


# the worker hands a job of this kind here
runs_service.RUN_KIND_EXECUTORS[service.EXEC_KIND] = execute
