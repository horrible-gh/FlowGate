"""Specification TS: loading, result intake, overall comment and result finalization."""
from __future__ import annotations

import json
from typing import Optional

from flowgate.delivery.verify.runs.run_state import (
    _admission_lock, _http_error, _read_doc_content_or_empty, db_docs, db_test_runs, logger, now_iso,
    process_service, refuse_server_run_results, result_entry_case_ids, test_spec_service,
)
from flowgate.delivery.verify.runs.tsr_report import (
    assemble_tsr,
)
from flowgate.delivery.verify.runs.run_events import (
    _continuation_token_for_doc, _emit_finished, _maybe_notify_chain_failure,
)
from flowgate.delivery.verify.runs.test_gate import (
    _maybe_chain_auto_approve_tsr, continue_chain_after_test_gate,
)


# ── Specification TS: result intake, TSR test report, gate ─────────────────


def load_spec_ts(doc_id: str) -> tuple[dict, dict]:
    """Resolve a TS that may receive results, or raise the precise 4xx.

    The executable runner and this intake are the two sides of the contract boundary:
    a legacy TS is refused here exactly as a specification TS is refused by
    ``validate_and_create_run``.
    """
    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        raise _http_error(404, "doc_not_found", doc_id=doc_id)
    if process_service.is_group_disposed(doc.get("group_id")):
        raise _http_error(409, "group_disposed", doc_id=doc_id)
    if (doc.get("type_code") or "").upper() != "TS":
        raise _http_error(422, "no_test_cases", doc_id=doc_id, detail="document type is not TS")
    content = _read_doc_content_or_empty(doc)
    contract = test_spec_service.detect_contract_version(content)
    if contract == test_spec_service.CONTRACT_LEGACY:
        raise _http_error(
            422,
            "legacy_ts_requires_execution",
            doc_id=doc_id,
            contract_version=contract,
            detail=(
                "This TS has no test_contract_version marker, so it is a legacy executable "
                "TS: start a server test run instead of submitting results."
            ),
        )
    if contract != test_spec_service.CONTRACT_SPEC:
        raise _http_error(
            422, "unsupported_contract", doc_id=doc_id, contract_version=contract,
            detail=f"test_contract_version={contract!r} is not supported by this server.",
        )
    parsed = test_spec_service.parse_spec(content)
    if parsed["errors"]:
        raise _http_error(
            422, "invalid_spec", doc_id=doc_id,
            detail="; ".join(err["message"] for err in parsed["errors"][:10]),
            errors=parsed["errors"],
        )
    return doc, parsed


def record_spec_results(
    *,
    doc_id: str,
    runner_id: str,
    triggered_via: str,
    results=None,
    junit_xml: Optional[str] = None,
    source_identity: Optional[dict] = None,
    replace: bool = False,
    locale: str = "ko",
    chain_context: Optional[dict] = None,
    submitted_overall=None,
    execution_run_id: Optional[str] = None,
    execution_basis: Optional[dict] = None,
    execution_cases: Optional[list[dict]] = None,
    execution_live: Optional[dict] = None,
    overall_comment: Optional[str] = None,
) -> dict:
    """Validate and store one result submission for a valid specification TS (card approval follows results).

    Results arrive as an explicit payload (manual/external/AI-scratch/CI) and/or a JUnit
    XML report, and are mapped onto the TS by explicit Case ID. Unless ``replace`` is set,
    cases this submission does not mention keep the verdict (and evidence) of the previous
    submission for the same TS revision — manual results can follow the automated ones.

    Any ``overall`` a caller sends is ignored: the verdict is computed here from the
    required cases and the ignored claim is kept in result_meta for audit.

    every result is recorded under the Basis of the source it was
    made on. A server run passes the Basis it executed (``execution_basis``) and the live
    state it measured after executing (``execution_live``); a manual/external submission
    measures the live source once, here, before the admission lock. A TS whose Group has
    no worktree has nothing to measure and is recorded without a Basis.
    """
    doc, parsed = load_spec_ts(doc_id)
    from flowgate.delivery.verify.runs import basis as test_basis_service
    if execution_cases is not None:
        parsed = {**parsed, "cases": execution_cases}
    judged = None
    if execution_basis is not None:
        basis = execution_basis
        if execution_live is not None:
            judged = test_basis_service.judge(basis, execution_live)
    else:
        reference = db_test_runs.latest_spec_run(doc_id, doc.get("revision_no") or 0)
        reference_basis = test_spec_service.load_result_meta((reference or {}).get("result_meta")).get("test_basis")
        live_state = test_basis_service.run_live_state(doc, reference_basis, parsed["cases"])
        if live_state["live"] is None and not live_state["no_worktree"]:
            raise _http_error(409, "basis_unavailable", doc_id=doc_id,
                              basis_state=live_state["state"], reasons=live_state["reasons"])
        basis = live_state["live"]
        if basis is not None:
            probe = basis.get("probe") or {}
            basis = {key: value for key, value in basis.items() if key != "probe"}
            basis["binding"] = {"git_revision": probe.get("source_revision"),
                                "source_dirty": probe.get("source_dirty"),
                                "measured_at": now_iso(), "submission": triggered_via,
                                "project_id": doc.get("project_id"),
                                "group_id": doc.get("group_id")}
        if basis is not None and reference_basis:
            # Manual cases following an attempt's code cases keep the same source context.
            inherited = reference_basis.get("binding") or {}
            for key in ("execution_token_id", "group_basis_id"):
                if inherited.get(key):
                    basis["binding"][key] = inherited[key]
        judged = test_basis_service.judge(basis, live_state)
    if basis:
        # server authority outranks a caller's claim
        source_identity = test_basis_service.source_identity(basis)
    # approved reports remain editable; result changes are handled on regeneration.
    now = now_iso()
    normalized: list[dict] = []
    sources: list[str] = []
    try:
        if results not in (None, []):
            normalized.extend(test_spec_service.normalize_results(
                results, submitted_by=runner_id, now=now,
                default_source_identity=source_identity,
                default_origin="manual" if triggered_via == "ui" else "payload",
                # who recorded it: a person on the screen, otherwise the AI worker.
                actor_kind="human" if triggered_via == "ui" else "ai",
            ))
            sources.append("results")
        if junit_xml:
            normalized.extend(test_spec_service.parse_junit_xml(
                junit_xml, submitted_by=runner_id, now=now,
                default_source_identity=source_identity,
            ))
            sources.append("junit_xml")
    except test_spec_service.SpecResultError as exc:
        raise _http_error(422, exc.code, doc_id=doc_id, detail=exc.detail,
                          errors=exc.errors) from exc
    # A person's own entry on the screen is recorded under the authenticated user;
    # a server execution (even one started from the UI) is not a human self-check.
    human_entry = triggered_via == "ui" and execution_basis is None
    if human_entry:
        recorder = test_spec_service.human_result_by(runner_id, at=now)
        for row in normalized:
            row.update(result_by=dict(recorder), origin="manual", checked_by=runner_id)
    refused: list[dict] = []
    if execution_basis is None:
        # the official result of a Case the server runs comes from a
        # server run only -- never from a person's or a worker's own environment.
        normalized, refused = refuse_server_run_results(parsed["cases"], normalized)
        if refused and not normalized:
            raise _http_error(
                422, "automated_results_server_only", doc_id=doc_id,
                detail=("Results for automated Cases are produced by the server run only. "
                        "Start a run of the TS instead; submit results for ai/manual/external "
                        "Cases only."),
                refused_results=refused,
                entry_case_ids=result_entry_case_ids(parsed["cases"]),
            )
    from flowgate.delivery.verify.runs import evidence as test_evidence_service
    if not normalized:
        raise _http_error(
            422, "spec_results_required", doc_id=doc_id,
            detail="Submit at least one result (results[] and/or junit_xml).",
        )

    revision_no = doc.get("revision_no") or 0
    with _admission_lock:
        # Human self-check entries do not claim a server execution or its evidence.
        # Server executions (including UI-started runs) and tokens keep PASS checks.
        if not human_entry:
            test_evidence_service.validate_passes(doc, parsed["cases"], normalized, execution_run_id)
        pending = db_test_runs.get_pending_failure_origin(doc_id)
        if pending is not None:
            raise _http_error(
                409, "failure_origin_pending", doc_id=doc_id, run_id=pending["run_id"]
            )
        running = db_test_runs.get_running_by_doc(doc_id)
        if running is not None and running["run_id"] != execution_run_id:
            raise _http_error(409, "run_in_progress", doc_id=doc_id, run_id=running["run_id"])
        # Every case keeps its own last result, whatever source the newest record was made
        # on: each carried row keeps the Basis it was made on, so a source change between
        # two runs leaves the other cases as their previous result (marked stale), never NOT_RUN.
        previous_run = None if replace else db_test_runs.latest_spec_run(doc_id, revision_no)
        carried_signatures = None
        if previous_run is None and not replace:
            # a new revision of the scenario (its writer saved it again, a rework included) keeps the last record of
            # every case it did not change; a changed or new case starts not run (``current_case_rows``)
            earlier = db_test_runs.latest_spec_run(doc_id)
            if earlier is not None and int(earlier.get("revision_no") or 0) < int(revision_no):
                previous_run = earlier
                carried_signatures = {test_spec_service.case_id_key(case["case_id"]):
                                      test_spec_service.case_signature(case) for case in parsed["cases"]}
        record_basis_id = (basis or {}).get("basis_id")
        previous: dict = {}
        # the execution's own run is no earlier record -- a result kept from it is not "carried from" itself.
        carried_from = (previous_run or {}).get("run_id")
        if carried_from and carried_from == execution_run_id:
            carried_from = None
        if previous_run is not None:
            previous_basis_id = test_spec_service.load_result_meta(
                previous_run.get("result_meta")).get("basis_id")
            for stored in db_test_runs.list_cases(previous_run["run_id"]):
                if stored.get("case_status") is None:
                    continue
                row = test_spec_service.stored_case_to_row(stored)
                if row.get("result_origin") == "missing":
                    continue  # nothing was ever recorded for it — stays NOT_RUN
                if carried_signatures is not None and carried_signatures.get(
                        test_spec_service.case_id_key(row["case_id"])) != test_spec_service.case_signature(row):
                    continue  # changed in the new revision: its earlier record is no record of it
                previous[test_spec_service.case_id_key(row["case_id"])] = {
                    **row,
                    "carried_from_run_id": row.get("carried_from_run_id") or carried_from,
                }
            test_spec_service.fill_case_basis(list(previous.values()), previous_basis_id)
        mapped = test_spec_service.map_results(
            parsed["cases"], normalized, previous=previous,
            previous_run_id=carried_from, basis_id=record_basis_id,
        )
        # the verdict is on this record's source: a case result kept from another source
        # counts as NOT_RUN here, so only current-source passes open the gate.
        summary = test_spec_service.compute_overall(
            test_spec_service.current_source_rows(mapped["cases"], record_basis_id))
        if mapped["unmapped"] and summary["overall"] == "PASS":
            summary = {**summary, "overall": "BLOCKED", "gate_passed": False}
        overall = summary["overall"]
        if any(row.get("status") == "FAIL" for row in normalized):
            from flowgate.delivery.verify.runs.card_changes import reopen
            reopen(doc)
        meta = {
            "counts": summary["counts"],
            "required_counts": summary["required_counts"],
            "optional_counts": summary["optional_counts"],
            "gate_passed": summary["gate_passed"],
            "unmapped": mapped["unmapped"],
            "conflicts": mapped["conflicts"],
            "source_identity": test_spec_service.normalize_source_identity(source_identity),
            "result_sources": sources,
            "submitted_by": runner_id,
            "submission_channel": triggered_via,
            "replace": bool(replace),
            "previous_run_id": (previous_run or {}).get("run_id"),
            "stale_case_ids": [row["case_id"] for row in mapped["cases"]
                               if test_spec_service.case_basis_stale(row, record_basis_id)],
            "basis_id": (basis or {}).get("basis_id"),
            "test_basis": basis,
            # the server run this record came from (absent for an entry), and the
            # results this submission was not allowed to record.
            "execution_run_id": execution_run_id,
            "refused_results": refused,
        }
        if judged is not None:
            # The live source as measured for this record; finalize uses it, not a re-measure.
            meta["live_verdict"] = {"state": judged["state"], "reasons": judged["reasons"],
                                    "live_basis_id": judged["live_basis_id"]}
        if submitted_overall not in (None, ""):
            meta["ignored_submitted_overall"] = str(submitted_overall)[:32]
        if chain_context:
            meta["chain"] = chain_context
        comment_by = None
        if overall_comment is None:
            comment_run = previous_run or db_test_runs.latest_spec_run(doc_id)
            comment_meta = test_spec_service.load_result_meta((comment_run or {}).get("result_meta"))
            overall_comment = comment_meta.get("overall_comment")
            # a comment carried from the earlier record keeps the one who wrote it.
            comment_by = comment_meta.get("overall_comment_by")
        elif str(overall_comment).strip():
            comment_by = overall_comment_author(runner_id, triggered_via=triggered_via, at=now)
        if overall_comment and str(overall_comment).strip():
            # the AI's few lines over the whole run, shown under the scenario list.
            meta["overall_comment"] = str(overall_comment).strip()[:4000]
            if comment_by:
                meta["overall_comment_by"] = comment_by
        run = db_test_runs.insert_spec_run(
            doc_id=doc_id,
            revision_no=revision_no,
            triggered_via=triggered_via,
            runner_id=runner_id,
            rows=mapped["cases"],
            status="passed" if overall == "PASS" else "failed",
            overall=overall,
            result_meta=json.dumps(meta, ensure_ascii=False),
            case_passed=summary["counts"]["pass"],
            case_failed=summary["counts"]["fail"],
            error=test_spec_service.gate_error_code(overall),
            locale=locale,
            case_meta=[test_spec_service.case_row_to_meta(row) for row in mapped["cases"]],
        )
    return {"doc": doc, "run": run, "summary": summary, "mapped": mapped, "refused": refused}


def overall_comment_author(runner_id: str, *, triggered_via: str, at: str) -> dict:
    """who wrote the report's overall comment and when, kept beside it as ``overall_comment_by``.

    The same shape as a case's ``result_by`` (``{kind, name, id?, at}``). A person on the screen is resolved from the
    authenticated user. A chat writes as the AI on behalf of the person who called it, so its comment keeps
    the path and that person (``{kind: "ai", via: "chat", id, name, at}``) -- the comment alone tells who saved it from
    a chat, whatever record it sits on. Any other caller (a card AI) is the AI, shown without an internal ID.
    """
    if triggered_via == "ui" and runner_id:
        return test_spec_service.human_result_by(runner_id, at=at)
    caller = test_spec_service.chat_caller({"triggered_via": triggered_via, "runner_id": runner_id})
    if caller is not None and caller["id"]:
        return {"kind": "ai", "via": "chat", "id": caller["id"], "name": caller["name"], "at": at}
    return {"kind": "ai", "name": None, "at": at}


def save_overall_comment(*, doc_id: str, overall_comment: str, runner_id: str = "",
                         triggered_via: str = "token") -> dict:
    """store only the report's overall comment on the TS's newest result record.

    The report window sends ``{doc_id, results: [], overall_comment}`` with no result. That is
    not a result submission: no Basis is measured, nothing is mapped, no gate is applied and
    no new record is written. Verdict, counts and card state stay as they are; only
    ``result_meta.overall_comment`` of ``latest_spec_run`` changes, and the report is rebuilt
    through the existing regeneration path so the report view shows the new comment.
    """
    text = str(overall_comment or "").strip()
    if not text:
        raise _http_error(
            422, "spec_results_required", doc_id=doc_id,
            detail="Submit at least one result (results[] and/or junit_xml).",
        )
    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        raise _http_error(404, "doc_not_found", doc_id=doc_id)
    if process_service.is_group_disposed(doc.get("group_id")):
        raise _http_error(409, "group_disposed", doc_id=doc_id)
    if (doc.get("type_code") or "").upper() != "TS":
        raise _http_error(422, "no_test_cases", doc_id=doc_id, detail="document type is not TS")
    with _admission_lock:
        latest = db_test_runs.latest_spec_run(doc_id)
        if latest is None:
            raise _http_error(
                409, "overall_comment_no_run", doc_id=doc_id,
                detail="This TS has no result record yet. Record a result before the overall comment.",
            )
        meta = test_spec_service.load_result_meta(latest.get("result_meta"))
        meta["overall_comment"] = text[:4000]
        # the comment's own writer and time, not the newest case result's.
        meta["overall_comment_by"] = overall_comment_author(runner_id, triggered_via=triggered_via, at=now_iso())
        db_test_runs.set_run_result_meta(latest["run_id"], json.dumps(meta, ensure_ascii=False))
    tsr_doc_id = None
    report_error = None
    try:
        from flowgate.delivery.verify.runs.card_changes import regenerate
        tsr_doc_id = regenerate(doc)
    except Exception as exc:  # noqa: BLE001 -- the comment is saved; the report view reads the record
        logger.warning("TSR regeneration deferred after overall comment save: %s: %s",
                       doc_id, exc, exc_info=True)
        report_error = "report_regeneration_deferred"
    return {
        "ok": True,
        "doc_id": doc_id,
        "run_id": latest["run_id"],
        "overall_comment": meta["overall_comment"],
        "overall_comment_by": meta["overall_comment_by"],
        "tsr_doc_id": tsr_doc_id,
        "report_error": report_error,
    }


def finalize_spec_results(doc: dict, run: dict, *, locale: str = "ko") -> dict:
    """Assemble/refresh the TSR for a recorded submission and apply the gate.

    TSR existence and the test gate are separate facts: the report is written
    for every submission, PASS or not; only an overall PASS lets the TSR be approved and
    the workflow move on. FAIL goes to failure-origin review on an unmanned chain; BLOCKED
    and NOT_RUN are holds for a human.

    (finalizing): the result stays recorded under the Basis it was made
    on. Its live verdict (measured when it was recorded, else measured here, outside the
    admission lock) decides the rest: valid applies the gate; stale (the source moved after
    execution) or unverifiable still rewrites the report -- marked not valid for the current
    source -- but opens no gate, resumes no chain and leaves a stop notice for a human.
    """
    from flowgate.delivery.verify.runs import basis as test_basis_service
    run_id = run["run_id"]
    tsr_doc_id: Optional[str] = None
    report_error: Optional[str] = None
    meta = test_spec_service.load_result_meta(run.get("result_meta"))
    judged = meta.get("live_verdict")
    if judged is None:
        run_basis = meta.get("test_basis") or (
            {"basis_id": meta["basis_id"]} if meta.get("basis_id") else None)
        measured = test_basis_service.verdict(db_docs.get_by_id(doc["doc_id"]), run_basis)
        judged = {"state": measured["state"], "reasons": measured["reasons"],
                  "live_basis_id": measured["live_basis_id"]}
        meta["live_verdict"] = judged
        db_test_runs.set_run_result_meta(run_id, json.dumps(meta, ensure_ascii=False))
        run = {**run, "result_meta": json.dumps(meta, ensure_ascii=False)}
    valid = judged["state"] == test_basis_service.VALID
    if writes_no_report(doc):
        # a test card's scenario: no report (TSR) is written and no test gate or chain is
        # moved -- the card's execution AI, its self-check and its review AI take the cases from here
        finished = db_test_runs.get_run(run_id) or run
        _emit_finished(doc, finished, None)
        overall = finished.get("overall")
        return {"tsr_doc_id": None, "overall": overall, "gate_passed": overall == "PASS" and valid,
                "failure_origin": None, "continuation": None,
                **({} if valid else {"stale": True, "basis_state": judged["state"],
                                     "basis_reasons": judged["reasons"]})}
    if not process_service.is_group_disposed(doc.get("group_id")):
        with _admission_lock:
            try:
                tsr_doc_id = assemble_tsr(
                    doc, run, db_test_runs.list_cases(run_id), locale=locale, run_chain=False
                )
                db_test_runs.set_run_tsr_doc(run_id, tsr_doc_id)
            except Exception as exc:  # noqa: BLE001 — recorded as a distinct terminal error
                logger.warning("TSR assembly failed for %s: %s", run_id, exc, exc_info=True)
                report_error = "report_assembly_failed"
                db_test_runs.mark_spec_report_failed(run_id)
    finished = db_test_runs.get_run(run_id) or run
    _emit_finished(doc, finished, tsr_doc_id)
    overall = finished.get("overall")
    outcome: dict = {
        "tsr_doc_id": tsr_doc_id,
        "overall": overall,
        "gate_passed": overall == "PASS" and report_error is None and valid,
        "failure_origin": None,
        "continuation": None,
    }
    if not valid:
        # : not a verdict on the current source -- stop for a human, who
        # runs again. No failure-origin review (nothing failed on the current source).
        outcome.update({"stale": True, "basis_state": judged["state"],
                        "basis_reasons": judged["reasons"]})
        _maybe_notify_chain_failure(doc, {**finished, "error": "basis_" + judged["state"]})
        return outcome
    if report_error is not None:
        outcome["error"] = report_error
        _maybe_notify_chain_failure(doc, finished)
        outcome["continuation"] = continue_chain_after_test_gate(doc, finished)
        return outcome
    if overall == "PASS":
        if tsr_doc_id:
            _maybe_chain_auto_approve_tsr(doc, tsr_doc_id)
        outcome["continuation"] = continue_chain_after_test_gate(doc, finished)
    elif overall == "FAIL":
        outcome["failure_origin"] = _handle_spec_failure(doc, finished)
    else:
        outcome["continuation"] = continue_chain_after_test_gate(doc, finished)
        if (outcome["continuation"] or {}).get("action") != "resumed_for_result_entry":
            # a chain resumed for manual/external entry did not stop.
            _maybe_notify_chain_failure(doc, finished)
    return outcome



def scenario_only(doc: dict) -> bool:
    """``doc`` is a test card's scenario run in the card's own cycle (``test_cycle.scenario_only``). Unreadable: False
    (the report is written as before)."""
    try:
        from flowgate.flow.card.settings import test_cycle  # noqa: PLC0415 — the card owns the cycle
        return test_cycle.scenario_only(doc)
    except Exception:  # noqa: BLE001
        logger.warning("test card cycle not judged for %s", (doc or {}).get("doc_id"), exc_info=True)
        return False


def writes_no_report(doc: dict) -> bool:
    """``doc`` is a test card's scenario (``test_cycle.on_test_card``): no report (TSR) is written for it. Not judged:
    no report either, only a warning."""
    try:
        from flowgate.flow.card.settings import test_cycle  # noqa: PLC0415 — the card owns the cycle
        return test_cycle.on_test_card(doc)
    except Exception:  # noqa: BLE001
        logger.warning("test card not judged for %s: no report written", (doc or {}).get("doc_id"), exc_info=True)
        return True


def current_case_rows(doc: dict, parsed: Optional[dict] = None) -> tuple[Optional[dict], list[dict]]:
    """``(record, rows)``: every case of the scenario's current body, in its order, with its last record -- the record
    of the current revision, else the newest of an earlier revision for a case the new revision did not change (as the
    next record carries it, ``record_spec_results``). A case with none reads not run. Each row has ``execution``
    and ``review_result``; ``required`` is the current case's. ``record`` is the result record the rows were read
    from (None: no case was recorded yet)."""
    if parsed is None:
        _doc, parsed = load_spec_ts(doc["doc_id"])
    revision_no = int(doc.get("revision_no") or 0)
    record = db_test_runs.latest_spec_run(doc["doc_id"], revision_no)
    same_revision = record is not None
    if record is None:
        earlier = db_test_runs.latest_spec_run(doc["doc_id"])
        if earlier is not None and int(earlier.get("revision_no") or 0) < revision_no:
            record = earlier
    stored: dict = {}
    if record is not None:
        basis_id = test_spec_service.load_result_meta(record.get("result_meta")).get("basis_id")
        rows = [test_spec_service.stored_case_to_row(s) for s in db_test_runs.list_cases(record["run_id"])
                if (s.get("kind") or "case") == "case"]
        for row in test_spec_service.fill_case_basis(rows, basis_id):
            stored[test_spec_service.case_id_key(row["case_id"])] = row
    out: list[dict] = []
    for case in parsed["cases"]:
        row = stored.get(test_spec_service.case_id_key(case["case_id"]))
        if row is not None and (same_revision or test_spec_service.case_signature(row)
                                == test_spec_service.case_signature(case)):
            out.append({**row, "required": bool(case.get("required"))})
            continue
        out.append({"case_id": case["case_id"], "title": case.get("title") or "",
                    "required": bool(case.get("required")), "status": "NOT_RUN", "skip_reason": "",
                    "execution": "not_run", "review_result": "not_run", "review_note": "",
                    "result_origin": "missing", "basis_id": None})
    return record, out


def record_case_reviews(*, doc_id: str, results, reviewer: str) -> dict:
    """The review AI's result (pass / fail) and finding (note) of the scenario's cases, kept on the record the cases are read
    from now (``current_case_rows``). A ``fail`` names its finding; a case not carried out (execution not_run / broken) is
    never passed. Nothing is run and no record is made: a case run again later starts not judged."""
    doc, parsed = load_spec_ts(doc_id)
    if not isinstance(results, list) or not results:
        raise _http_error(422, "case_review_results_required", doc_id=doc_id,
                          detail="Send results: [{case_id, result: pass|fail, note}].")
    with _admission_lock:
        running = db_test_runs.get_running_by_doc(doc_id)
        if running is not None:
            raise _http_error(409, "run_in_progress", doc_id=doc_id, run_id=running["run_id"])
        record, rows = current_case_rows(doc, parsed)
        if record is None:
            raise _http_error(409, "case_results_missing", doc_id=doc_id,
                              detail="No case of this scenario has been run yet.")
        by_key = {test_spec_service.case_id_key(row["case_id"]): row for row in rows}
        errors: list[dict] = []
        wanted: dict = {}
        for index, item in enumerate(results, start=1):
            ref = f"results[{index}]"
            if not isinstance(item, dict):
                errors.append({"code": "invalid_result", "message": f"{ref}: each result must be an object."})
                continue
            raw_id = str(item.get("case_id") or "").strip()
            key = test_spec_service.case_id_key(test_spec_service.normalize_case_id(raw_id)) if raw_id else ""
            row = by_key.get(key)
            result = str(item.get("result") or "").strip().lower()
            note = test_spec_service._clip(item.get("note"), test_spec_service.MAX_REVIEW_NOTE_CHARS).strip()
            if row is None:
                errors.append({"code": "unknown_case_id", "message": f"{ref}: no case {raw_id!r} in this scenario.",
                               "case_id": raw_id or None})
            elif key in wanted:
                errors.append({"code": "duplicate_case_id", "message": f"{ref}: {raw_id} is given twice.",
                               "case_id": raw_id})
            elif result not in ("pass", "fail"):
                errors.append({"code": "invalid_review_result", "message": f"{ref}: result must be pass or fail.",
                               "case_id": raw_id})
            elif result == "fail" and not note:
                errors.append({"code": "review_note_required", "message": f"{ref}: a fail names its finding (note).",
                               "case_id": raw_id})
            elif result == "pass" and row.get("execution") not in ("done", "skipped"):
                errors.append({"code": "case_not_executed", "case_id": raw_id, "execution": row.get("execution"),
                               "message": f"{ref}: {raw_id} was not carried out ({row.get('execution')}); "
                                          "it cannot pass."})
            else:
                wanted[key] = (row["case_id"], result, note)
        if errors:
            raise _http_error(422, "invalid_case_reviews", doc_id=doc_id, errors=errors)
        at = now_iso()
        stored_rows = {test_spec_service.case_id_key(s.get("case_no") or ""): s
                       for s in db_test_runs.list_cases(record["run_id"]) if (s.get("kind") or "case") == "case"}
        for key, (case_id, result, note) in wanted.items():
            stored = stored_rows.get(key)
            if stored is None:
                continue
            try:
                meta = json.loads(stored.get("case_meta") or "{}")
            except (TypeError, ValueError):
                meta = {}
            meta = meta if isinstance(meta, dict) else {}
            meta.update(review_result=result, review_note=note, reviewed_by=reviewer, reviewed_at=at)
            db_test_runs.set_case_meta(record["run_id"], stored["case_no"], json.dumps(meta, ensure_ascii=False))
    return {"ok": True, **case_review_view(doc_id)}


# What one case shows: its execution (``execution``) and result (``review_result``) with what they rest on.
CASE_VIEW_KEYS = ("case_id", "title", "required", "status", "skip_reason", "execution", "review_result", "review_note",
                  "reviewed_by", "reviewed_at", "actual", "evidence", "result_origin", "basis_id")


def case_review_view(doc_id: str) -> dict:
    """The scenario's cases on its current body, each with its execution and result (``current_case_rows``)."""
    doc, parsed = load_spec_ts(doc_id)
    record, rows = current_case_rows(doc, parsed)
    return {"doc_id": doc_id, "revision_no": int(doc.get("revision_no") or 0),
            "run_id": (record or {}).get("run_id"),
            "cases": [{key: row.get(key) for key in CASE_VIEW_KEYS} for row in rows]}


def _handle_spec_failure(doc: dict, run: dict) -> dict:
    """A required case FAILed: reuse the existing failure-origin review.

    On an unmanned chain the dedicated classifier decides product_defect (product rework),
    test_defect (test automation / mapping / evidence rework) or hold (human) — the same
    three branches, the same no-weakening constraint. A manual submission leaves the FAIL
    report in front of the human who entered it; nothing is reopened behind their back.
    """
    token_rec = _continuation_token_for_doc(doc, run)
    if token_rec is None:
        return {"routed": "human", "run_id": run["run_id"]}
    db_test_runs.set_failure_origin_pending(run["run_id"])
    try:
        from flowgate.delivery.report.review import failure_origin_review as failure_origin_review_service

        failure_origin_review_service.dispatch_failure_origin_review(
            doc=doc, run=run,
            issued_to=token_rec.get("issued_to") or run.get("runner_id") or "system",
            api_base_url="/flowgate/api/v1",
        )
    except Exception:
        logger.warning("failure-origin invocation issuance failed for %s", run["run_id"],
                       exc_info=True)
        db_test_runs.set_failure_origin_hold(run["run_id"], "failure_origin_invoke_error")
        _maybe_notify_chain_failure(doc, {**run, "error": "failure_origin_invoke_error"})
        return {"routed": "hold", "run_id": run["run_id"], "hold_reason": "failure_origin_invoke_error"}
    return {"routed": "failure_origin_review", "run_id": run["run_id"]}
