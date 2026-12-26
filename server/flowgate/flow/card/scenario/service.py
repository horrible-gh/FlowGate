"""Test card scenario service: the rules over the scenario tables (``scenario_store``).

Securing a card's scenario with its anchor document, a case's current state computed from its records, who may
write a run's result and when a code case passes, which reviews are accepted, the open cases a self-check returns
and the approval snapshots. Every route and the code case executor go through here; the store only reads and
writes rows. Nothing here writes a TS document body, a result record (``test_runs`` with case rows) or a TSR.
"""
from __future__ import annotations

import hashlib
import io
from typing import Callable, Optional

from fastapi import HTTPException

from flowgate.account.identity.repository.users import SYSTEM_USER_ID
from flowgate.delivery.verify.repository import scenario_store as store
from flowgate.delivery.verify.runs import basis as test_basis
from flowgate.delivery.verify.runs import spec as test_spec
from flowgate.flow.card.scenario.service_base import (  # noqa: F401 -- re-exported
    _ask_retests, _attachment, _attachment_id, _attempt_id, _cases_of, _changed_since, _definition, _keep, _kept, _Lost,
    _make_scenario, _previously_failed, _reconcile, _Replay, _replayed, _result_fields, _retested, _run_ended, _running, _runs_of, _same_case,
    _scenario_line, _snapshot_case, _test_card, _written_document, anchor_of, approvals_view, BASIS_UNAVAILABLE,
    card_ended, card_node, case_history, case_or_404, CASE_RUN_STALE, case_states, CODE_CASE_SERVER_ONLY,
    current_review, DEFINITION_CHANGED, DISPLAY_FIELDS, ENGINE_JOB_LOST, engine_progress, ensure_scenario,
    ensure_scenario_held, evidence_file, EXEC_KIND, EXEC_REQUIRED, GUIDE, KEY_CONFLICT, latest_run, left_broken,
    list_remarks, NOT_RUN, open_cases, open_remark_case_ids, OUTPUT_EVIDENCE_MISSING, owns, pass_kept, preview_evidence,
    record_approval, refuse, remark_scenario, removed_cases, request_sha, RERUN, RERUN_DEFINITION, rerun_due,
    RERUN_SOURCE, RERUN_UNVERIFIABLE, RESULT_STATES, RETEST_ANSWER_REQUIRED, RETEST_NONE, retested, REVIEW_FAIL,
    REVIEW_FAIL_NO_RUN, REVIEW_NONE, REVIEW_PASS, REVIEW_WAITING, run_basis_verdict, RUN_IN_PROGRESS, RUN_NOT_YOURS,
    run_or_404, runnable,
    scenario_document_written, scenario_or_404, scenario_view, spec_case, STALE_RUN, summary, unresolved_legacy,
    window_states)
from flowgate.flow.graph.ports import graph_source_hooks
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.workspace.document.repository import documents as db_docs

CASE_ALREADY_JUDGED = "case_already_judged"    # a card AI's run of a case whose verdict still stands


def register_cases(scenario: dict, items: list, *, by: Optional[str],
                   idempotency_key: Optional[str] = None, ask_retests: bool = False) -> list[dict]:
    """Register cases (several at once). A request sent again with its idempotency key gets the cases it stored,
    as they are now (also after they were changed); the key on another request is refused. Without a key, a label
    already registered with the same definition and title is returned as it is; with another, the request is refused
    and nothing is stored. ``ask_retests``: the caller has to say which failed case each new case tests again
    (``_ask_retests``)."""
    if not isinstance(items, list) or not items:
        raise refuse(422, "cases_required")
    sha = request_sha({"cases": items})
    kept = _kept(scenario["scenario_id"], "cases", idempotency_key, sha)
    if kept is not None:
        return _cases_of(kept)
    plan = []
    for item in items:
        if not isinstance(item, dict) or not str(item.get("case_label") or "").strip():
            raise refuse(422, "invalid_case", field="case_label")
        label = str(item["case_label"]).strip()
        existing = store.get_case_by_label(scenario["scenario_id"], label)
        if existing is not None and not _same_case(existing, item):
            raise refuse(409, "case_label_taken", case_label=label, case_id=existing["case_id"])
        plan.append((label, item, existing, _definition(item), _retested(scenario, item)))
    if ask_retests:
        _ask_retests(scenario, [(label, item) for label, item, existing, _, _ in plan if existing is None])
    out = []
    try:
        with get_store().transaction():
            for label, item, existing, definition, retested in plan:
                if existing is not None:
                    out.append({**existing, "reused": True})
                    continue
                try:
                    out.append(store.insert_case(
                        scenario["scenario_id"], case_label=label, definition=definition,
                        title=item.get("title") or "", category=item.get("category"),
                        order_no=int(item.get("order_no") or 0), created_by=by,
                        change_note=item.get("change_note"), retest_of=retested))
                except store.DuplicateKey:
                    raise refuse(409, "case_label_taken", case_label=label) from None
            if any(not row.get("reused") for row in out):
                store.bump_change_seq(scenario["scenario_id"])
            _keep(scenario["scenario_id"], "cases", idempotency_key, sha,
                  {"case_ids": [row["case_id"] for row in out]})
    except _Replay as replay:
        return _cases_of(replay.result)
    return out


def update_case(case: dict, body: dict, *, by: Optional[str]) -> dict:
    """Change a case. Definition fields need ``expected_definition_version`` (a concurrent change is refused) and
    raise the version; display fields and ``retest_of`` (``_retested``; empty: none) keep it. No case can be made
    optional: ``required`` is an unknown field."""
    if case["state"] != "active":
        raise refuse(409, "case_removed", case_id=case["case_id"])
    raw = {("case_procedure" if key == "procedure" else key): value for key, value in body.items()}
    definition_change = {key: raw[key] for key in store.DEFINITION_FIELDS if key in raw}
    unknown = set(raw) - set(store.DEFINITION_FIELDS) - set(DISPLAY_FIELDS) - {
        "expected_definition_version", "change_note", "retest_of"}
    if unknown:
        raise refuse(422, "unknown_field", fields=sorted(unknown))
    linked = case.get("retest_of") or None
    retest_of = _retested(scenario_or_404(case["scenario_id"]), {**case, "retest_of": raw["retest_of"]},
                          case["case_id"]) if "retest_of" in raw else linked
    with get_store().transaction():
        if definition_change:
            expected = raw.get("expected_definition_version")
            if expected is None:
                raise refuse(422, "expected_definition_version_required")
            values = _definition(definition_change, case)
            if all(case.get(key) == values[key] for key in store.DEFINITION_FIELDS):
                definition_change = {}
            else:
                updated = store.update_case_definition(
                    case["case_id"], expected_version=int(expected), definition=values,
                    title=raw.get("title"), changed_by=by, change_note=raw.get("change_note"))
                if updated is None:
                    raise refuse(409, "definition_version_conflict", case_id=case["case_id"],
                                 definition_version=(store.get_case(case["case_id"]) or {}).get("definition_version"))
        display = {key: raw[key] for key in DISPLAY_FIELDS if key in raw}
        if display:
            store.update_case_display(case["case_id"], updated_by=by, **display)
        if retest_of != linked:
            store.set_case_retest(case["case_id"], retest_of, updated_by=by)
        if definition_change or display or retest_of != linked:
            store.bump_change_seq(case["scenario_id"])
    return store.get_case(case["case_id"])


def remove_case(case: dict, *, by: Optional[str]) -> dict:
    if case["state"] == "removed":
        return case
    if _running(case):
        raise refuse(409, RUN_IN_PROGRESS, case_id=case["case_id"], exec_id=_running(case)["exec_id"])
    with get_store().transaction():
        row = store.set_case_state(case["case_id"], "removed", by=by)
        store.bump_change_seq(case["scenario_id"])
    return row


def reorder(scenario: dict, case_ids: list, *, by: Optional[str]) -> list[dict]:
    if not isinstance(case_ids, list) or not case_ids:
        raise refuse(422, "case_ids_required")
    known = {row["case_id"] for row in store.list_cases(scenario["scenario_id"], include_removed=True)}
    missing = [case_id for case_id in case_ids if case_id not in known]
    if missing:
        raise refuse(404, "case_not_found", case_ids=missing)
    with get_store().transaction():
        for order_no, case_id in enumerate(case_ids, start=1):
            store.update_case_display(case_id, order_no=order_no, updated_by=by)
        store.bump_change_seq(scenario["scenario_id"])
    return store.list_cases(scenario["scenario_id"])


def _refuse_judged(scenario: dict, cases: list[dict]) -> None:
    """A card AI starts no new run of a case whose pass / fail stands on the current definition and source: the new
    run would take the verdict off the case. Once either changed since the judged run it may run the case again.
    A person or a chat always may."""
    reviewed = [case for case in cases if store.list_reviews(case["case_id"])]
    if not reviewed:
        return
    states = case_states(scenario, reviewed, measure=True)
    judged = [case["case_id"] for case in reviewed if states[case["case_id"]]["run_state"] in ("done", "skipped")
              and states[case["case_id"]]["review_result"] in (REVIEW_PASS, REVIEW_FAIL)
              and states[case["case_id"]]["basis_state"] != test_basis.STALE
              and not rerun_due(states[case["case_id"]])]
    if judged:
        raise refuse(409, CASE_ALREADY_JUDGED, case_ids=judged)


def start_runs(scenario: dict, case_ids: Optional[list], actor: dict, *, idempotency_key: Optional[str] = None,
               token: Optional[dict] = None, locale: str = "ko", open_cases_only: bool = False) -> list[dict]:
    """Start one run per case (``case_ids``, or with ``open_cases_only`` every case a self-check sends back now).
    A manual case run is the caller's to record; the code cases run on the server as one engine job
    (``executor``), whose runs only the server ends.

    Everything that decides is read again under the admission lock: the request kept for the idempotency key (sent
    again, it gets the runs it started, also after they ended; the key on another request is refused), the cases
    and their current definition, the open cases, a running run of a case and the scenario's engine job."""
    if not open_cases_only and (not isinstance(case_ids, list) or not case_ids):
        raise refuse(422, "case_ids_required")
    selection = {"open_cases": True} if open_cases_only else {"case_ids": list(dict.fromkeys(case_ids))}
    sha = request_sha(selection)
    doc = anchor_of(scenario)
    attempt_id = _attempt_id(token, doc)
    from flowgate.delivery.verify.runs.run_state import _admission_lock
    with _admission_lock:
        kept = _kept(scenario["scenario_id"], "runs", idempotency_key, sha)
        if kept is not None:
            return _runs_of(kept)
        ids = ([item["case_id"] for item in open_cases(scenario)] if open_cases_only else selection["case_ids"])
        if not ids:
            raise refuse(422, "no_open_cases")
        cases = []
        for case_id in ids:
            case = case_or_404(case_id)
            if case["scenario_id"] != scenario["scenario_id"]:
                raise refuse(404, "case_not_found", case_id=case_id)
            if case["state"] != "active":
                raise refuse(409, "case_removed", case_id=case_id)
            _reconcile(case)
            cases.append(case)
        replayed = [_replayed(case, idempotency_key) for case in cases]
        if all(replayed):
            return [{**run, "replayed": True} for run in replayed]
        code = [case for case, done in zip(cases, replayed) if not done and case["check_method"] == "code"]
        manual = [case for case, done in zip(cases, replayed) if not done and case["check_method"] != "code"]
        for case in code + manual:
            running = _running(case)
            if running:
                raise refuse(409, RUN_IN_PROGRESS, case_id=case["case_id"], exec_id=running["exec_id"])
        if actor.get("card"):
            _refuse_judged(scenario, code + manual)
        if manual and actor["kind"] == "external" and any(case.get("checker") != "external" for case in manual):
            raise refuse(403, "external_checker_only")
        if code and actor["kind"] == "external":
            raise refuse(403, CODE_CASE_SERVER_ONLY)
        for case in code:
            runnable(case)
        started: dict[str, dict] = {}
        try:
            with get_store().transaction():
                if code:
                    from flowgate.flow.card.scenario import executor
                    busy = executor.active_job(scenario)
                    if busy:
                        raise refuse(409, RUN_IN_PROGRESS, engine_job_id=busy["run_id"])
                    job = executor.open_job(scenario, doc, runner_id=actor.get("user_id") or SYSTEM_USER_ID,
                                            locale=locale, token=token)
                    for case in code:
                        run, _ = store.insert_run(
                            case["case_id"], definition_version=case["definition_version"], actor_kind="server",
                            actor_name=actor.get("name"), actor_ref=actor.get("ref"), attempt_id=attempt_id,
                            idempotency_key=idempotency_key, engine_job_id=job["run_id"])
                        started[case["case_id"]] = run
                    executor.bind_job(job, [started[case["case_id"]] for case in code])
                for case in manual:
                    run, _ = store.insert_run(case["case_id"], definition_version=case["definition_version"],
                                              actor_kind=actor["kind"], actor_name=actor.get("name"),
                                              actor_ref=actor.get("ref"), attempt_id=attempt_id,
                                              idempotency_key=idempotency_key)
                    started[case["case_id"]] = run
                store.bump_change_seq(scenario["scenario_id"])
                out = [started.get(case["case_id"]) or {**done, "replayed": True}
                       for case, done in zip(cases, replayed)]
                _keep(scenario["scenario_id"], "runs", idempotency_key, sha,
                      {"exec_ids": [run["exec_id"] for run in out]})
        except _Replay as replay:
            return _runs_of(replay.result)
    return out


def record_result(run: dict, body: dict, actor: dict, *, idempotency_key: Optional[str] = None,
                  token: Optional[dict] = None) -> dict:
    """A manual case run's result: done + pass / fail, broken, or skipped with its reason. A code case run is the
    server's (``code_case_server_only``); only the run's starter or a person with the anchor document's permission
    records it (``owns``). The source the run was made on is measured once and kept on the run (``_measure_case``).
    Sent again with its idempotency key the result is given back as stored; without a key only the very same result
    is (another one on an ended run is ``run_finished``)."""
    case = case_or_404(run["case_id"])
    if case["check_method"] == "code" or run["actor_kind"] == "server":
        raise refuse(409, CODE_CASE_SERVER_ONLY, exec_id=run["exec_id"])
    if not owns(run, case, actor, attempt_id=_attempt_id(token, anchor_of(scenario_or_404(run["scenario_id"])))):
        raise refuse(403, RUN_NOT_YOURS, exec_id=run["exec_id"])
    fields = _result_fields(body)
    state, outcome = fields["state"], fields["outcome"]
    if state not in RESULT_STATES:
        raise refuse(422, "invalid_result", field="state", allowed=list(RESULT_STATES))
    if state == "done" and outcome not in store.OUTCOMES:
        raise refuse(422, "invalid_result", field="outcome", allowed=list(store.OUTCOMES))
    if state == "skipped" and not str(fields["skip_reason"] or "").strip():
        raise refuse(422, "skip_reason_required")
    if state == "broken" and not str(fields["broken_reason"] or "").strip():
        raise refuse(422, "broken_reason_required")
    sha = request_sha({"exec_id": run["exec_id"], **fields})
    if _kept(run["scenario_id"], "result", idempotency_key, sha) is not None:
        return {**store.get_run(run["exec_id"]), "replayed": True}
    if run["state"] != "running":
        if not idempotency_key and all(run.get(key) == value for key, value in fields.items()):
            return {**run, "replayed": True}
        raise refuse(409, "run_finished", exec_id=run["exec_id"], state=run["state"])
    if int(case["definition_version"]) != int(run["definition_version"]):
        if store.finish_run(run["exec_id"], state="broken", broken_reason=DEFINITION_CHANGED) is not None:
            store.bump_change_seq(run["scenario_id"])
        raise refuse(409, DEFINITION_CHANGED, exec_id=run["exec_id"])
    measured = _measure_case(anchor_of(scenario_or_404(run["scenario_id"])), case, run)
    try:
        with get_store().transaction():
            finished = store.finish_run(run["exec_id"], state=state, outcome=outcome, actual=fields["actual"],
                                        skip_reason=fields["skip_reason"], broken_reason=fields["broken_reason"],
                                        **measured)
            if finished is None:
                raise refuse(409, "run_finished", exec_id=run["exec_id"])
            store.bump_change_seq(run["scenario_id"])
            resolve_remarks_of_success(finished)
            _keep(run["scenario_id"], "result", idempotency_key, sha, {"exec_id": run["exec_id"]})
    except _Replay:
        return {**store.get_run(run["exec_id"]), "replayed": True}
    return finished


def resolve_remarks_of_success(run: Optional[dict]) -> None:
    """A case that failed or was broken ran again and succeeded (``run``, just ended): its open remarks are resolved,
    whoever ran it. A remark on a case that never failed stays: the case itself is to be fixed."""
    from flowgate.delivery.verify.repository import ts_case_remarks as db_remarks
    if not run or run["state"] != "done" or run.get("outcome") != "pass" or not db_remarks.available():
        return
    left = [row for row in db_remarks.list_by_scenario(run["scenario_id"], run["case_id"])
            if (row.get("state") or "open") != "resolved"]
    if not left:
        return
    runs = [row for row in store.list_runs(run["case_id"]) if row["state"] != "cancelled"]
    if not _previously_failed(store.get_case(run["case_id"]), run["exec_id"], runs, store.list_reviews(run["case_id"])):
        return
    for row in left:
        db_remarks.update(row["remark_id"], state="resolved")


def _refuse_unrecordable(case: dict) -> None:
    if case["state"] != "active":
        raise refuse(409, "case_removed", case_id=case["case_id"])
    _reconcile(case)
    running = _running(case)
    if running:
        raise refuse(409, RUN_IN_PROGRESS, case_id=case["case_id"], exec_id=running["exec_id"])


def record_code_broken(scenario: dict, case_id: str, body: dict, actor: dict, *,
                       idempotency_key: Optional[str] = None) -> dict:
    """A person's own judgement that a code case is broken, with its reason: one ended run of the case that no engine
    job ran, kept with the source measured now (``_measure_case``) so it stands like any other run. Only a person
    records it and only as broken; every other caller and result is the server's (``code_case_server_only``). A case
    that is running is refused (``run_in_progress``); a manual case is recorded on its own run (``record_result``)."""
    case = case_or_404(case_id)
    if case["check_method"] != "code":
        raise refuse(409, "code_case_only", case_id=case_id)
    if actor["kind"] != "human" or body.get("state") != "broken":
        raise refuse(409, CODE_CASE_SERVER_ONLY, case_id=case_id)
    reason = body.get("broken_reason")
    reason = reason.strip() if isinstance(reason, str) else ""
    if not reason:
        raise refuse(422, "broken_reason_required")
    sha = request_sha({"case_id": case_id, "state": "broken", "broken_reason": reason})
    kept = _kept(scenario["scenario_id"], "result", idempotency_key, sha)
    if kept is not None:
        return {**store.get_run(kept["exec_id"]), "replayed": True}
    _refuse_unrecordable(case)
    measured = _measure_case(anchor_of(scenario), case,
                             {"actor_kind": "human", "scenario_id": scenario["scenario_id"]})
    from flowgate.delivery.verify.runs.run_state import _admission_lock
    with _admission_lock:
        now = case_or_404(case_id)
        _refuse_unrecordable(now)
        if int(now["definition_version"]) != int(case["definition_version"]):
            raise refuse(409, DEFINITION_CHANGED, case_id=case_id)
        try:
            with get_store().transaction():
                run, _ = store.insert_run(case_id, definition_version=case["definition_version"], actor_kind="human",
                                          actor_name=actor.get("name"), actor_ref=actor.get("ref"), state="broken",
                                          broken_reason=reason, finished_at=now_iso(), **measured)
                store.bump_change_seq(scenario["scenario_id"])
                _keep(scenario["scenario_id"], "result", idempotency_key, sha, {"exec_id": run["exec_id"]})
        except _Replay as replay:
            return {**store.get_run(replay.result["exec_id"]), "replayed": True}
    return run


def _unavailable(state: Optional[str], reasons: list) -> HTTPException:
    return refuse(409, BASIS_UNAVAILABLE, basis_state=state or test_basis.UNVERIFIABLE, reasons=list(reasons or []))


def run_source(run: dict) -> tuple[Optional[dict], bool]:
    """``(token, bound)`` of the source a run was made on: the card token that started it and whether that token
    works in a card attempt's own tree. A run started in an attempt whose token is gone has no source to measure."""
    token = None
    if run["actor_kind"] in ("ai", "server") and run.get("actor_ref"):
        from flowgate.account.identity.repository import tokens
        token = tokens.get_by_id(run["actor_ref"])
    bound = bool(token) and bool(graph_source_hooks.binding(token))
    if run.get("attempt_id") and not bound:
        raise _unavailable(test_basis.UNVERIFIABLE, [test_basis.REASON_UNMEASURABLE + ":execution_source_unavailable"])
    return token, bound


def _measure_case(doc: dict, case: dict, run: dict) -> dict:
    """The run fields of the Basis of one manual case, measured once on the source the run was made on (3.2, the
    manual submission rule of ``record_spec_results``): the Group worktree, or for a run started in a card attempt
    its own tree, kept with the Group worktree's Basis of that moment so the verdict follows ``case_verdict``. A
    source that cannot be measured is refused (``basis_unavailable``); only a Group without a worktree records the
    result without a Basis."""
    spec = spec_case(case)
    group = test_basis.case_live_states(doc, [spec])[case["case_id"]]
    token, bound = run_source(run)
    extra = {}
    if bound:
        if group["live"] is None:
            raise _unavailable(group["state"], group["reasons"])
        try:
            root = graph_source_hooks.source_root(token)
            live = test_basis.case_live(doc, [spec], source=root)[case["case_id"]]
        except test_basis.BasisUnverifiable as exc:
            raise _unavailable(test_basis.UNVERIFIABLE, [str(exc)]) from exc
        except Exception as exc:  # noqa: BLE001 -- a lost attempt tree fails closed
            raise _unavailable(test_basis.UNVERIFIABLE, [
                test_basis.REASON_UNMEASURABLE + ":execution_source_unavailable"]) from exc
        extra = {"execution_token_id": token["token_id"], "group_case_basis_id": group["live"]["basis_id"],
                 "flow_tree": test_basis.source_now(doc)}
    elif group["live"] is None:
        if not group["no_worktree"]:
            raise _unavailable(group["state"], group["reasons"])
        return {}
    else:
        live = group["live"]
    probe = live.get("probe") or {}
    detail = {key: value for key, value in live.items() if key != "probe"}
    detail["binding"] = {"git_revision": probe.get("source_revision"), "source_dirty": probe.get("source_dirty"),
                         "measured_at": now_iso(), "submission": "manual", "project_id": doc.get("project_id"),
                         "group_id": doc.get("group_id"), "product_source": probe.get("product_source"),
                         "line": line_now(store.get_scenario(run["scenario_id"]), doc), **extra}
    return {"basis_id": live["basis_id"], "basis_detail": detail, "source_commit": probe.get("source_revision"),
            "source_dirty": probe.get("source_dirty")}


def cancel_run(run: dict) -> dict:
    """Cancel a running run. The last running run of an engine job cancels the job too."""
    if run["state"] != "running":
        return {**run, "replayed": True}
    finished = store.finish_run(run["exec_id"], state="cancelled")
    if finished is None:
        return store.get_run(run["exec_id"])
    store.bump_change_seq(run["scenario_id"])
    job_id = run.get("engine_job_id")
    if job_id and not any(row["state"] == "running" for row in store.list_engine_job_runs(job_id)):
        from flowgate.delivery.verify.runs import service as runner
        try:
            runner.request_cancel(job_id)
        except HTTPException:
            pass
    return finished


def judge_code_run(exec_id: str, *, exit_code: Optional[int], failed_tests: bool = False) -> tuple:
    """``(state, outcome, broken_reason)`` of a code case run that executed (3.2): exit 0 with the server's
    output file on this very run passes; exit 0 without it is broken; any other exit fails."""
    if exit_code is None:
        return "broken", None, "no_exit_code"
    if exit_code != 0:
        return "done", "fail", None
    output = [row for row in store.list_run_evidence(exec_id)
              if row["kind"] == "output" and row["created_by_kind"] == "server" and row["state"] == "active"]
    if not output:
        return "broken", None, OUTPUT_EVIDENCE_MISSING
    return "done", ("fail" if failed_tests else "pass"), None


def store_evidence(run: dict, *, filename: str, data: bytes, kind: str, created_by_kind: str,
                   user: dict) -> dict:
    """One evidence file of a run, kept in the Flow attachment store. The same bytes of the same kind from the same
    kind of author on the same run are the evidence already there; the same bytes as another kind's file or another
    author's (the server's output after an AI's reference file) are their own evidence."""
    if kind not in store.EVIDENCE_KINDS:
        raise refuse(422, "invalid_evidence_kind", allowed=list(store.EVIDENCE_KINDS))
    sha = hashlib.sha256(data).hexdigest()
    found = store.find_run_evidence(run["exec_id"], sha, kind=kind, created_by_kind=created_by_kind)
    if found is not None:
        return {**found, "reused": True}
    from starlette.datastructures import UploadFile
    from flowgate.workspace.document.attachments import flow
    scenario = scenario_or_404(run["scenario_id"])
    part = UploadFile(filename=filename, file=io.BytesIO(data))
    try:
        saved = flow.upload(scenario["flow_id"], part, user, "keep_both", test_evidence={
            "scenario_id": run["scenario_id"], "case_id": run["case_id"], "exec_id": run["exec_id"], "kind": kind})
    finally:
        part.file.close()
    with get_store().transaction():
        row = store.insert_evidence(run["case_id"], attachment_id=_attachment_id(saved["key"]), kind=kind,
                                    created_by_kind=created_by_kind, exec_id=run["exec_id"], content_sha256=sha,
                                    created_by=user.get("user_id"))
        store.bump_change_seq(run["scenario_id"])
    return {**row, "key": saved["key"]}


def upload_evidence(run: dict, *, filename: str, data: bytes, kind: str, actor: dict,
                    idempotency_key: Optional[str] = None, token: Optional[dict] = None) -> dict:
    """An evidence file an AI, a person or an external tool sends for a run it may add to (``owns``). A code case
    run takes reference files only: its output (the pass evidence) is the server's. Sent again with its idempotency
    key the evidence it stored is given back; the key on another file is refused."""
    case = case_or_404(run["case_id"])
    if case["check_method"] == "code" and kind == "output":
        raise refuse(409, CODE_CASE_SERVER_ONLY, exec_id=run["exec_id"])
    if actor["kind"] == "external" and case["check_method"] == "code":
        raise refuse(403, CODE_CASE_SERVER_ONLY, exec_id=run["exec_id"])
    if not owns(run, case, actor, attempt_id=_attempt_id(token, anchor_of(scenario_or_404(run["scenario_id"])))):
        raise refuse(403, RUN_NOT_YOURS, exec_id=run["exec_id"])
    sha = request_sha({"exec_id": run["exec_id"], "kind": kind, "filename": filename,
                       "content_sha256": hashlib.sha256(data).hexdigest()})
    kept = _kept(run["scenario_id"], "evidence", idempotency_key, sha)
    if kept is not None:
        return {**store.get_evidence(kept["evidence_id"]), "replayed": True}
    row = store_evidence(run, filename=filename, data=data, kind=kind, created_by_kind=actor["kind"],
                         user={"user_id": actor.get("user_id"), "is_admin": actor.get("is_admin", False)})
    try:
        with get_store().transaction():
            _keep(run["scenario_id"], "evidence", idempotency_key, sha, {"evidence_id": row["evidence_id"]})
    except _Replay as replay:
        return {**store.get_evidence(replay.result["evidence_id"]), "replayed": True}
    return row


def request_evidence_delete(evidence: dict, user: dict) -> dict:
    """A person asks to delete an evidence file through the evidence delete request flow (``delete_requests``, the
    same pending request and decisions as a TS evidence file, keyed by the scenario's anchor document and the file's
    attachment key). Its approval box is shown in the Flow's chat (``conversation_turns.recent_chat``), after the turns
    there now. The evidence waits as ``delete_requested``: an approved delete removes the file and the row becomes
    ``deleted``; a rejected or expired request makes it ``active`` again (``delete_requests._settle``)."""
    if evidence["state"] != "active":
        raise refuse(409, "evidence_not_active", state=evidence["state"])
    scenario = scenario_or_404(evidence["scenario_id"])
    doc = anchor_of(scenario)
    attachment = _attachment(evidence)
    case = store.get_case(evidence["case_id"]) or {}
    from flowgate.delivery.verify.runs import delete_requests
    from flowgate.workspace.conversation.repository import conversation_turns
    from flowgate.workspace.document.attachments import flow
    from flowgate.workspace.document.attachments.requests import settings as request_settings
    chat = conversation_turns.recent_chat(scenario["flow_id"], user.get("user_id"))
    try:
        request = delete_requests.ask_for_scenario_evidence(
            doc, flow.key(attachment), attachment, requested_by=user.get("user_id"), card_name=scenario.get("title"),
            case_label=case.get("case_label"), kind=evidence["kind"],
            retention_days=int(request_settings.effective(doc["project_id"])["request_retention_days"]),
            chat_doc_id=chat, chat_head_seq=conversation_turns.current_head_seq(chat) if chat else None)
    except delete_requests.DeleteRequestError as exc:
        raise refuse(exc.status, exc.code, **exc.details) from exc
    row = store.set_evidence_state(evidence["evidence_id"], ("active",), "delete_requested")
    if row is None:
        raise refuse(409, "evidence_not_active", state=(store.get_evidence(evidence["evidence_id"]) or {}).get("state"))
    store.bump_change_seq(evidence["scenario_id"])
    return {"evidence": row, "request": request}


# ── reviews (3.3) ──────────────────────────────────────────────────────────────────────────────────────────────────

def record_reviews(scenario: dict, items: list, *, reviewer_kind: str, reviewer_name: Optional[str],
                   review_round_ref: Optional[str] = None, claim: Optional[Callable[[], None]] = None) -> list[dict]:
    """The reviewer's verdicts on cases, all or none. A verdict on a run names the case's latest run of its
    current definition (``stale_run`` otherwise); a case with no such run takes a 「no run」 fail with no run
    (``exec_required`` when it has one). A verdict keeps no note (one sent is dropped): a fail's reason is a remark
    on the case. Nothing is judged while a case runs, and a run is judged only while it stands for the source
    measured now (``case_run_stale``: the source changed or cannot be measured). Each verdict keeps the source it was
    given on (``_judged_sources``). The judged runs are held while the verdicts are stored, so verdicts on one run are
    stored one after another; ``claim`` runs then, before the first of them, and what it raises stores none."""
    if not isinstance(items, list) or not items:
        raise refuse(422, "results_required")
    plan = []
    for item in items:
        if not isinstance(item, dict):
            raise refuse(422, "invalid_review")
        case = case_or_404(str(item.get("case_id") or ""))
        if case["scenario_id"] != scenario["scenario_id"] or case["state"] != "active":
            raise refuse(404, "case_not_found", case_id=case["case_id"])
        verdict, exec_id = item.get("verdict"), item.get("exec_id")
        if verdict not in store.VERDICTS:
            raise refuse(422, "invalid_review", case_id=case["case_id"], field="verdict")
        _reconcile(case)
        if _running(case):
            raise refuse(409, RUN_IN_PROGRESS, case_id=case["case_id"])
        latest = latest_run(case)
        if exec_id:
            if latest is None or latest["exec_id"] != exec_id:
                raise refuse(409, STALE_RUN, case_id=case["case_id"], exec_id=exec_id,
                             latest_exec_id=latest["exec_id"] if latest else None)
            if latest["state"] == "broken" and verdict == "pass":
                raise refuse(422, "broken_run_not_passable", case_id=case["case_id"], exec_id=exec_id)
        else:
            if latest is not None:
                raise refuse(409, EXEC_REQUIRED, case_id=case["case_id"], latest_exec_id=latest["exec_id"])
            if verdict != "fail":
                raise refuse(422, "no_run_verdict_fail_only", case_id=case["case_id"])
        plan.append((case, verdict, exec_id or None, latest if exec_id else None))
    _judge_sources(scenario, [(case, run) for case, _, _, run in plan if run is not None])
    sources = _judged_sources(scenario, [run for *_, run in plan])
    out = []
    with get_store().transaction():
        store.hold_runs(exec_id for _, _, exec_id, _ in plan if exec_id)
        if claim is not None:
            claim()
        for (case, verdict, exec_id, _run), judged_source in zip(plan, sources):
            out.append(store.insert_review(case["case_id"], definition_version=case["definition_version"],
                                           verdict=verdict, reviewer_kind=reviewer_kind, exec_id=exec_id,
                                           note=None, reviewer_name=reviewer_name,
                                           review_round_ref=review_round_ref, judged_source=judged_source))
    return out


def _judged_sources(scenario: dict, runs: list[Optional[dict]]) -> list[Optional[dict]]:
    """The source each verdict is given on now (``scenario_store.insert_review``), for the run it judges or None. What
    cannot be measured is left empty and refuses no verdict."""
    doc = db_docs.get_by_id(scenario["anchor_doc_id"])
    flow_tree = test_basis.source_now(doc) if doc else None
    if flow_tree is None:
        return [None] * len(runs)
    ended = card_ended(scenario)
    line = line_now(scenario, doc)
    trees: dict = {}

    def attempt_tree(run: Optional[dict]) -> Optional[dict]:
        token_id = _token_of(run) if run else None
        if token_id not in trees:
            try:
                root = (test_basis.run_tree(doc, run["basis_detail"], graph_source_hooks.judged_source) if run else
                        graph_source_hooks.open_card_source(scenario["flow_id"], scenario["node_key"],
                                                            project_id=doc["project_id"]))
                trees[token_id] = root and test_basis.source_now(doc, root)
            except Exception:  # noqa: BLE001 -- a tree that cannot be found is not measured
                trees[token_id] = None
        return trees[token_id]

    def judged(run: Optional[dict]) -> dict:
        if ended if run is None else _run_ended(run, ended):
            return {"run_tree": None, "flow_tree": flow_tree, "attempt": False}
        if run is not None and not _token_of(run):
            return {"run_tree": flow_tree, "flow_tree": flow_tree, "attempt": False}
        tree = attempt_tree(run)
        return {"run_tree": tree, "flow_tree": flow_tree, "attempt": tree is not None}

    return [{**judged(run), "line": line} for run in runs]


def line_now(scenario: Optional[dict], doc: dict) -> Optional[dict]:
    """``{branch, commit}`` of the line the scenario's card is on, now; None on the Flow's own branch or when it cannot
    be told: kept with a run and a verdict, as the branch goes once its line is joined."""
    try:
        branch = scenario and graph_source_hooks.card_line(scenario["flow_id"], scenario["node_key"])
    except Exception:  # noqa: BLE001 -- no run and no verdict is refused for want of it
        return None
    return {"branch": branch, "commit": test_basis.branch_commit(doc, branch=branch)} if branch else None


def _token_of(run: dict) -> Optional[str]:
    """The card token of the attempt whose tree the run was made on; None for a run made on the Flow's tree."""
    return ((run.get("basis_detail") or {}).get("binding") or {}).get("execution_token_id")


def _judge_sources(scenario: dict, pairs: list[tuple[dict, dict]]) -> None:
    """A verdict is a decision: the source is measured now (3.1) and a run that no longer stands for it (the source
    changed or cannot be measured) is not judged (``case_run_stale``); it is run again first."""
    if not pairs:
        return
    doc = anchor_of(scenario)
    lives = test_basis.case_live_states(doc, [spec_case(case) for case, _ in pairs])
    ended = card_ended(scenario)
    for case, run in pairs:
        judged = run_basis_verdict(doc, run, case, lives[case["case_id"]], memo=False, card_ended=ended)
        if judged["state"] != test_basis.VALID:
            raise refuse(409, CASE_RUN_STALE, case_id=case["case_id"], exec_id=run["exec_id"],
                         basis_state=judged["state"], reasons=judged["reasons"])


# ── remarks (the remark table under the scenario keys) ────────────────────────────────────────────────────────────

def add_remark(scenario: dict, case: dict, payload: dict, *, author_kind: str, author_name: str) -> dict:
    from flowgate.delivery.verify.repository import ts_case_remarks as db_remarks
    if not db_remarks.available():
        raise refuse(503, "remarks_unavailable")
    try:
        remark = test_spec.normalize_remark(payload, author_kind=author_kind, author_name=author_name)
    except test_spec.SpecResultError as exc:
        raise refuse(422, exc.code, message=exc.detail) from exc
    with get_store().transaction():
        row = db_remarks.insert(doc_id=scenario["anchor_doc_id"], case_id=case["case_label"],
                                author_kind=remark["author_kind"], author_name=remark["author_name"],
                                phase=remark["phase"], body=remark["text"])
        row = db_remarks.set_scenario_keys(row["remark_id"], scenario_id=scenario["scenario_id"],
                                           scenario_case_id=case["case_id"]) or row
    return test_spec.shape_remark(row)


def update_remark(remark_id: str, payload: dict, *, resolved_by: str = "") -> dict:
    from flowgate.delivery.verify.repository import ts_case_remarks as db_remarks
    current = db_remarks.get(remark_id)
    if current is None or not current.get("scenario_id"):
        raise refuse(404, "remark_not_found", remark_id=remark_id)
    state, reply = payload.get("state"), payload.get("ai_reply")
    if state is None and reply is None:
        raise refuse(422, "invalid_remark", message="state or ai_reply is required.")
    try:
        if state is not None:
            state = test_spec.normalize_remark_state(state)
    except test_spec.SpecResultError as exc:
        raise refuse(422, exc.code, message=exc.detail) from exc
    if reply is not None:
        reply = test_spec.normalize_remark_reply(reply)
    if state == "resolved" and resolved_by:
        reply = test_spec.normalize_remark_reply(resolved_by)
    return test_spec.shape_remark(db_remarks.update(remark_id, state=state, ai_reply=reply) or current)
