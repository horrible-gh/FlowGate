"""Read views of a test run: time settings, run shape, embeds and the test document description."""
from __future__ import annotations

from typing import Optional

from flowgate.delivery.verify.runs.run_state import (
    _read_doc_content_or_empty, db_docs, db_test_runs, result_entry_case_ids, test_spec_service,
    ts_contract_version,
)
from flowgate.delivery.verify.runs.tsr_report import (
    _active_tsr_for_ts,
)
from flowgate.delivery.verify.runs.test_gate import (
    tsr_gate_state,
)
from flowgate.delivery.verify.runs.spec_results import (
    load_spec_ts,
)


def execution_time_settings(doc: dict, cases: Optional[list] = None) -> dict:
    """TS execution budget only; never used while writing a scenario.

    One worker handles all cases. Its budget is seconds per judgement multiplied
    by the current non-automatic case count (minimum one).
    Review and restart counts remain independent.

    ``auto_case_timeout_sec`` is the card's code run time (⚙ "Code run time"): the limit of a
    code case saved without its own ``timeout_sec`` (a case's own value wins). No stored value =
    the runner's own ``code_case_timeout_sec`` (my settings), else ``CASE_TIMEOUT_DEFAULT``.
    ``ai_judge_run_sec`` is the manual check time of one judgement; × the count = the AI check limit.
    """
    from flowgate.flow.card.documents import repository as documents
    from flowgate.flow.card.settings import fields, repository as settings, run_defaults
    stored = {}
    if doc.get("group_id"):
        keys = {row["node_key"] for row in documents.rows(doc["group_id"])
                if row.get("doc_id") == doc.get("doc_id") and row.get("slot") == "scenario"}
        if len(keys) > 1:
            raise RuntimeError("test_card_settings_ambiguous")
        if keys:
            stored = settings.values(doc["group_id"], next(iter(keys)))
    if cases is None:
        if ts_contract_version(doc) == test_spec_service.CONTRACT_SPEC:
            _, parsed = load_spec_ts(doc["doc_id"])
            cases = parsed["cases"]
        else:
            cases = []
    runs = max(1, sum(c.get("execution_mode") != "automated" for c in cases))
    # The card's value, else the runner's own default, else the system's.
    own = run_defaults.for_flow(doc.get("group_id"))
    seconds = fields.seconds_value(stored, "ai_judge_run_sec", own["ai_judge_run_sec"])
    code_default = own.get("code_case_timeout_sec", test_spec_service.CASE_TIMEOUT_DEFAULT)
    return {"auto_case_timeout_sec": fields.seconds_value(stored, "auto_case_timeout_sec", code_default),
            "ai_judge_run_sec": seconds, "ai_judge_runs": runs,
            "ai_judge_timeout_sec": seconds * runs}


def automatic_case_timeout(doc: dict) -> int:
    """The limit of a case without its own ``timeout_sec``: its card's code run time, else the runner's default, else the system's."""
    return execution_time_settings(doc, cases=[])["auto_case_timeout_sec"]


def shape_run(run: dict, *, include_cases: bool = False) -> dict:
    from flowgate.ai.invoke.engine.provenance import to_api_payload

    failure_origin_provider = to_api_payload({
        "ai_run_id": run.get("failure_origin_ai_run_id"),
        "actual_provider_id": run.get("failure_origin_actual_provider_id"),
        "actual_provider_name": run.get("failure_origin_actual_provider_name"),
    })
    out = {
        "run_id": run.get("run_id"),
        "revision_no": run.get("revision_no"),
        "status": run.get("status"),
        "triggered_via": run.get("triggered_via"),
        "runner_id": run.get("runner_id"),
        "case_total": run.get("case_total"),
        "case_passed": run.get("case_passed"),
        "case_failed": run.get("case_failed"),
        "error": run.get("error"),
        "tsr_doc_id": run.get("tsr_doc_id"),
        "failure_origin": run.get("failure_origin"),
        "failure_origin_comment": run.get("failure_origin_comment"),
        "failure_origin_provider": failure_origin_provider,
        "code_rework_cycle": count_code_rework_cycles(run.get("doc_id"))
        if run.get("failure_origin") else None,
        # expose the recorded execution root so a "ran in main" report
        # can be checked against the run itself, not just the assembled TSR.
        "source_root": run.get("source_root"),
        "source_root_kind": run.get("source_root_kind"),
        "port": run.get("port"),
        "started_at": run.get("started_at"),
        "finished_at": run.get("finished_at"),
        "created_at": run.get("created_at"),
        # NULL/absent for every legacy executable run; 2 for a specification-TS
        # result record, whose verdict is `overall` (server-computed) — never `status` alone.
        "contract_version": run.get("contract_version"),
        "overall": run.get("overall"),
    }
    caller = test_spec_service.chat_caller(run)
    if caller is not None:
        # A run or record made through a chat names the person who called it.
        out["chat_caller"] = {"id": caller["id"], "name": caller["name"]}
    if run.get("contract_version") == test_spec_service.CONTRACT_SPEC:
        meta = test_spec_service.load_result_meta(run.get("result_meta"))
        out["gate_passed"] = run.get("overall") == "PASS"
        out["summary"] = {
            key: meta.get(key)
            for key in ("counts", "required_counts", "optional_counts")
        }
        out["unmapped"] = meta.get("unmapped") or []
        out["conflicts"] = meta.get("conflicts") or []
        out["source_identity"] = meta.get("source_identity") or {}
        out["result_sources"] = meta.get("result_sources") or []
        out["basis_id"] = meta.get("basis_id")
        out["test_basis"] = meta.get("test_basis")
        out["run_kind"] = meta.get("run_kind")
        out["execution_root"] = meta.get("execution_root")
        if meta.get("run_kind") == "spec_execution":
            # queued/preparing/executing/finalizing/finished, how it was admitted
            # (approval or request) and why it did not run when it was refused.
            out["phase"] = meta.get("phase")
            out["admission"] = meta.get("admission")
            out["selected_case_ids"] = meta.get("selected_case_ids") or []
            out["reported_case_ids"] = meta.get("reported_case_ids") or []
            out["prepare_refused"] = meta.get("prepare_refused")
            out["worktree_wait"] = meta.get("worktree_wait")
    if include_cases:
        items = [_shape_case_item(case) for case in db_test_runs.list_cases(run["run_id"])]
        out["setup"] = [item for item in items if item["kind"] in {"setup", "service", "wait"}]
        out["cases"] = [item for item in items if item["kind"] == "case"]
        out["teardown"] = [item for item in items if item["kind"] == "teardown"]
    return out


def _shape_case_item(case: dict) -> dict:
    shaped = {
        "step_no": case.get("case_no"),
        "kind": case.get("kind") or "case",
        "case_no": case.get("case_no"),
        "case_title": case.get("case_title"),
        "cmd": case.get("cmd"),
        "expect": case.get("expect"),
        "result": case.get("result"),
        "exit_code": case.get("exit_code"),
        "duration_ms": case.get("duration_ms"),
        "output_tail": case.get("output_tail"),
        "finished_at": case.get("finished_at"),
        # exposed as-is (already human-readable strings
        # produced by _evaluate_case_assertion); NULL for legacy (assert-less) cases.
        "assert_mode": case.get("assert_mode"),
        "actual": case.get("actual"),
        "comparison_result": case.get("comparison_result"),
    }
    if case.get("case_status") is not None:
        # a specification-TS case — the four-state verdict plus its evidence.
        row = test_spec_service.stored_case_to_row(case)
        shaped["case_status"] = row["status"]
        for key in (
            "category", "requirement", "required", "precondition", "input", "procedure",
            "check_points", "automation_ref", "run_command", "evidence", "defect_ref",
            "execution_mode",
            "checked_by", "checked_at", "note", "source_name", "source_identity",
            "result_origin", "mapping_conflict", "result_count", "carried_from_run_id",
            "content", "check", "checker", "result", "skip_reason", "result_by", "basis_id",
        ):
            shaped[key] = row.get(key)
    return shaped


def shown_basis_id(run: Optional[dict], live_basis_id: Optional[str]) -> Optional[str]:
    """The source a shown record's case results are judged on: the live one as last measured, else (no memo of
    a measurement: a restart, an evicted cache) the source the record itself was made on. A source difference
    the record already holds (a result carried from another source, its ``stale_case_ids``) is shown whether the
    measurement memo is there or not; with neither Basis nothing is judged."""
    return live_basis_id or test_spec_service.load_result_meta((run or {}).get("result_meta")).get("basis_id")


def mark_stale_rows(rows: list[dict], run: Optional[dict], live_basis_id: Optional[str]) -> list[dict]:
    """Mark each case result made on another source than the one it is judged on (``basis_stale``,
    ``shown_basis_id``: the live source, else the record's own).

    A row stored before per-case Bases was made on its record's Basis.
    """
    record_basis_id = test_spec_service.load_result_meta((run or {}).get("result_meta")).get("basis_id")
    judged_on = shown_basis_id(run, live_basis_id)
    for row in test_spec_service.fill_case_basis(rows, record_basis_id):
        row["basis_stale"] = test_spec_service.case_basis_stale(row, judged_on)
    return rows


def load_test_run_embed(doc_id: str) -> tuple[Optional[dict], list[dict]]:
    try:
        runs = db_test_runs.list_by_doc(doc_id) or db_test_runs.list_by_tsr_doc(doc_id)  # a report (TSR) is read with the runs that wrote it
    except Exception:
        return None, []
    history = [shape_run(row, include_cases=False) for row in runs]
    latest = shape_run(runs[0], include_cases=True) if runs else None
    return latest, history


def load_group_test_run(group_id: Optional[str]) -> dict:
    """Group-wide "a test is running right now" signal for the document detail payload.

    The per-document ``test_run`` embed above only ever describes the
    document being fetched, so a sibling document's action bar had no way to know a run
    was in flight and stayed fully clickable. This block is computed from the group the
    fetched document belongs to, exactly like the workflow head fields next to it, so
    every tab of the group receives the same answer.

    a query failure returns ``active=None``, not ``active=False``. The
    client (DocHeader.vue's ``groupTestRunActive``) only treats a strict boolean as an
    answer and otherwise reports "unconfirmed", which MainPanel then fail-closes to locked.
    Answering ``False`` here was indistinguishable from "confirmed: no run in this group" —
    a transient DB error mid-run would unlock every sibling document's action bar for as
    long as the error persisted, defeating the whole point of this display-only extra.
    """
    try:
        row = db_test_runs.get_active_by_group(group_id or "")
    except Exception:  # noqa: BLE001 - a display-only extra must never break document GET
        return {"active": None, "run_id": None, "doc_id": None, "status": None}
    if not row:
        return {"active": False, "run_id": None, "doc_id": None, "status": None}
    return {
        "active": True,
        "run_id": row.get("run_id"),
        "doc_id": row.get("doc_id"),
        "status": row.get("status"),
    }


def spec_result_response(run_id: str, outcome: dict) -> dict:
    """The 201 body for a recorded specification result (UI route and inbox alike)."""
    run = db_test_runs.get_run(run_id) or {"run_id": run_id}
    shaped = shape_run(run, include_cases=True)
    overall = shaped.get("overall")
    counts = (shaped.get("summary") or {}).get("counts") or {}
    refused = test_spec_service.load_result_meta(run.get("result_meta")).get("refused_results") or []
    refused_note = (
        f" Refused {len(refused)} result(s) for automated Cases (server run only): "
        + ", ".join(str(item.get("case_id")) for item in refused) + "."
        if refused else ""
    )
    return {
        "ok": True,
        "run_id": run_id,
        "doc_id": run.get("doc_id"),
        "contract_version": shaped.get("contract_version"),
        "overall": overall,
        "gate_passed": bool(outcome.get("gate_passed")),
        "status": shaped.get("status"),
        "tsr_doc_id": outcome.get("tsr_doc_id"),
        "summary": shaped.get("summary"),
        "unmapped": shaped.get("unmapped"),
        "conflicts": shaped.get("conflicts"),
        "cases": shaped.get("cases"),
        "failure_origin": outcome.get("failure_origin"),
        "continuation_action": (outcome.get("continuation") or {}).get("action"),
        "refused_results": refused,
        "message": (
            f"Recorded {counts.get('total', 0)} TS cases: PASS {counts.get('pass', 0)}, "
            f"FAIL {counts.get('fail', 0)}, BLOCKED {counts.get('blocked', 0)}, "
            f"NOT_RUN {counts.get('not_run', 0)}. Server-computed overall: {overall}."
            f"{refused_note}"
        ),

    }


def scenario_report(ts_doc_id: Optional[str], rows: list[dict], run: Optional[dict],
                    live_basis_id: Optional[str] = None) -> dict:
    """what the report shows -- the recorded case results tallied, and the AI's comment.

    ``rows`` are result rows (``stored_case_to_row`` / ``map_results``). Nothing is read from
    the report document's text. ``evidence`` counts stay zero until attachments carry the
    ``test_evidence`` tag.
    """
    from flowgate.delivery.verify.runs import remark as test_remark_service
    if ts_doc_id:
        from flowgate.delivery.verify.runs.card_changes import current_rows
        current_doc = db_docs.get_by_id(ts_doc_id)
        latest = db_test_runs.latest_spec_run(ts_doc_id)
        if current_doc and latest:
            run = latest
            rows = current_rows(current_doc, latest, db_test_runs.list_cases(latest["run_id"]))
    rows = mark_stale_rows(rows, run, live_basis_id)

    try:
        remarks = test_remark_service.counts_by_case(ts_doc_id) if ts_doc_id else {}
    except Exception:  # noqa: BLE001 -- display-only
        remarks = {}
    from flowgate.delivery.verify.runs import evidence as test_evidence_service
    evidence_doc = db_docs.get_by_id(ts_doc_id) if ts_doc_id else None
    evidence = test_spec_service.evidence_counts(
        item["test_evidence"] for item in test_evidence_service.tagged(evidence_doc)
        if item["test_evidence"]["attempt"] == test_evidence_service.attempt_for(
            ts_doc_id, item["test_evidence"]["case_id"])
    ) if evidence_doc and evidence_doc.get("group_id") else {}
    cases = []
    for row in rows:
        key = test_spec_service.case_id_key(row.get("case_id") or "")
        tally = remarks.get(key) or {}
        cases.append({
            "case_id": row.get("case_id"),
            "title": row.get("title") or "",
            "check": row.get("check"),
            "checker": row.get("checker"),
            "result": test_spec_service.case_result_of(row.get("status")),
            "result_by": row.get("result_by"),
            "result_at": row.get("checked_at") or None,
            "skip_reason": row.get("skip_reason") or "",
            # the result was made on an earlier source: shown as the previous result.
            "stale": bool(row.get("basis_stale")),
            "open_remarks": int(tally.get("open") or 0),
            "resolved_remarks": int(tally.get("resolved") or 0),
            "evidence": evidence.get(key) or {"input": 0, "log": 0, "output": 0, "total": 0},
        })
    meta = test_spec_service.load_result_meta((run or {}).get("result_meta"))
    return {
        "run_id": (run or {}).get("run_id"),
        "counts": test_spec_service.case_result_counts(rows),
        "overall_comment": meta.get("overall_comment") or None,
        # who wrote the comment and when ({kind, name, at}); none for a comment saved before it was kept.
        "overall_comment_by": (meta.get("overall_comment_by") or None) if meta.get("overall_comment") else None,
        "cases": cases,
    }


def describe_test_document(doc: dict) -> dict:
    """Structured view model for the TS/TSR document body (UI).

    TS: the contract, the parsed specification (with validation errors) and the newest
    result record. TSR: the result record the report was assembled from. A legacy document
    answers ``contract_version: 1`` and the client keeps rendering its Markdown body.
    """
    type_code = (doc.get("type_code") or "").upper()
    if type_code == "TS":
        content = _read_doc_content_or_empty(doc)
        contract = test_spec_service.detect_contract_version(content)
        out: dict = {"kind": "TS", "doc_id": doc["doc_id"], "contract_version": contract,
                     "doc_title": doc.get("title") or "",
                     "intro": test_spec_service.brief_parts(content)[1]}
        if contract == test_spec_service.CONTRACT_SPEC:
            from flowgate.ai.invoke.spec_execution import display_availability
            out.update(display_availability(doc))
            parsed = test_spec_service.parse_spec(content)
            latest = db_test_runs.latest_spec_run(doc["doc_id"])
            out.update({
                "title": parsed["title"],
                "intro": test_spec_service.spec_intro(content),
                "cases": parsed["cases"],
                "errors": parsed["errors"],
                "latest_result": shape_run(latest, include_cases=True) if latest else None,
                "doc_review_status": doc.get("doc_review_status"),
            })
            # The report this TS feeds: once it is approved, new results are refused
            # (record_spec_results → tsr_already_approved), so the screen must know too.
            try:
                active_tsr = _active_tsr_for_ts(doc)
            except Exception:  # noqa: BLE001 — display-only
                active_tsr = None
            out["tsr_doc_id"] = (active_tsr or {}).get("doc_id")
            out["tsr_review_status"] = (active_tsr or {}).get("doc_review_status")
            history = db_test_runs.list_by_doc(doc["doc_id"])
            out["run_history"] = [shape_run(item) for item in history
                                  if item.get("contract_version") == test_spec_service.CONTRACT_SPEC][:30]
            # the newest server run's own outcome for the action bar's
            # state -- a prepare refusal or a cancel leaves no result record behind.
            out["last_execution"] = next(
                (shaped for shaped in out["run_history"] if shaped.get("run_kind") == "spec_execution"),
                None,
            )
            # the Cases [enter results] offers; the rest are run.
            out["result_entry_case_ids"] = result_entry_case_ids(parsed["cases"])
            running = db_test_runs.get_running_by_doc(doc["doc_id"])
            # with its Cases, so a Case the live run already reported shows its result.
            out["active_run"] = (shape_run(running, include_cases=True) if running and
                                 running.get("contract_version") == test_spec_service.CONTRACT_SPEC
                                 else None)
            out["run_phase"] = (out["active_run"] or {}).get("phase")
            # PENDING is a display state -- the Cases the live run has not reported.
            out["pending_case_ids"] = []
            if out["active_run"] is not None:
                reported = {test_spec_service.case_id_key(case_id) for case_id in
                            out["active_run"].get("reported_case_ids") or []}
                out["pending_case_ids"] = [
                    case_id for case_id in out["active_run"].get("selected_case_ids") or []
                    if test_spec_service.case_id_key(case_id) not in reported
                ]
            from flowgate.delivery.verify.runs import basis as test_basis_service
            # what each Case can run is the locator's answer, Basis or not.
            out["case_capabilities"] = {
                case["case_id"]: test_basis_service.locator(case)["capability"]
                for case in parsed["cases"]
            }
            # the seconds each code case may run -- its own limit, else its card's code
            # run time (``auto_case_timeout_sec``), else the runner's / system default.
            code_cases = [case for case in parsed["cases"] if case.get("execution_mode") == "automated"]
            fallback = None
            if any(case.get("timeout_sec") in (None, "") for case in code_cases):
                try:
                    fallback = automatic_case_timeout(doc)
                except Exception:  # noqa: BLE001 -- a display path; the default applies
                    fallback = None
            out["case_timeouts"] = {
                case["case_id"]: test_spec_service.case_timeout(case, fallback)
                for case in code_cases
            }
            # a display path. The Basis shown is the one the newest
            # result of this revision was made on; it is judged against the memo of the last
            # measurement only -- this request never hashes the source. No fitting memo is
            # "unchecked" (basis_valid null), not stale.
            revision = doc.get("revision_no") or 0
            reference = db_test_runs.latest_spec_run(doc["doc_id"], revision)
            if reference is not None:
                basis = test_spec_service.load_result_meta(reference.get("result_meta")).get(
                    "test_basis")
                state = test_basis_service.run_live_state(doc, basis, parsed["cases"], memo=True)
                judged = test_basis_service.judge(basis, state)
                if state["live"] is not None:
                    effective_run = db_test_runs.latest_spec_result(
                        doc["doc_id"], revision, state["live"]["basis_id"])
                elif state["no_worktree"]:
                    effective_run = db_test_runs.latest_spec_result(doc["doc_id"], revision, None)
                elif state["state"] == test_basis_service.UNCHECKED:
                    effective_run = reference  # provisional: shown, not judged (basis_valid null)
                else:
                    effective_run = None
                out["test_basis"] = basis
                out["basis_valid"] = (None if judged["state"] == test_basis_service.UNCHECKED
                                      else judged["state"] == test_basis_service.VALID)
                out["basis_verdict"] = {"state": judged["state"], "reasons": judged["reasons"],
                                        "live_basis_id": (state["live"] or {}).get("basis_id")}
                out["basis_source"] = test_basis_service.source_summary(basis)
                out["effective_run_id"] = (effective_run or {}).get("run_id")
                out["stale_previous_result"] = (
                    shape_run(reference, include_cases=True)
                    if effective_run is None or effective_run["run_id"] != reference["run_id"]
                    else None
                )
                live_basis_id = (state["live"] or {}).get("basis_id")
                effective_rows = mark_stale_rows(
                    [test_spec_service.stored_case_to_row(row)
                     for row in db_test_runs.list_cases(effective_run["run_id"])]
                    if effective_run else test_spec_service.map_results(parsed["cases"], [])["cases"],
                    effective_run, live_basis_id,
                )
                out["effective_result"] = {
                    # a case result kept from an earlier source is no verdict on this one.
                    "summary": test_spec_service.compute_overall(
                        test_spec_service.current_source_rows(
                            effective_rows, shown_basis_id(effective_run, live_basis_id))),
                    "cases": effective_rows,
                }
                automated = [case for case in parsed["cases"]
                             if case.get("execution_mode") == "automated"]
                completed = sum(1 for row in effective_rows if row.get("case_id") in
                                {case["case_id"] for case in automated}
                                and row.get("result_origin") != "missing")
                out["progress"] = {"automated_total": len(automated),
                                   "automated_completed": completed}
            # the scenario list's own numbers (the valid result, else nothing run yet).
            shown_run = (db_test_runs.get_run(out["effective_run_id"])
                         if out.get("effective_run_id") else None)
            out["scenario_report"] = scenario_report(
                doc["doc_id"],
                (out.get("effective_result") or {}).get("cases")
                or test_spec_service.map_results(parsed["cases"], [])["cases"],
                shown_run,
                live_basis_id=out.get("basis_verdict", {}).get("live_basis_id"),
            )
        return out
    if type_code == "TSR":
        run = db_test_runs.latest_by_tsr_doc(doc["doc_id"])
        contract = (run or {}).get("contract_version") or test_spec_service.CONTRACT_LEGACY
        out = {"kind": "TSR", "doc_id": doc["doc_id"], "contract_version": contract,
               "target_ts": doc.get("target_id")}
        if contract == test_spec_service.CONTRACT_SPEC and run is not None:
            out["report"] = shape_run(run, include_cases=True)
            out["gate"] = tsr_gate_state(doc, memo=True)
            out["doc_review_status"] = doc.get("doc_review_status")
            target = db_docs.get_by_id(doc.get("target_id")) if doc.get("target_id") else None
            if target:
                ts_view = describe_test_document(target)
                for key in ("test_basis", "basis_valid", "basis_verdict", "basis_source",
                            "effective_result",
                            "stale_previous_result", "run_history", "active_run", "progress",
                            "pending_case_ids", "last_execution", "run_available", "run_block_reason",
                            "run_phase"):
                    out[key] = ts_view.get(key)
                # the TSR body offers [run again] only while its TS may run.
                out["ts_review_status"] = ts_view.get("doc_review_status")
                from flowgate.delivery.verify.runs import basis as test_basis_service
                out["source_identity"] = (test_basis_service.source_identity(ts_view["test_basis"])
                                          if ts_view.get("test_basis") else None)
                out["test_asset_identity"] = (ts_view.get("test_basis") or {}).get("test_assets")
                # the report is the scenario list of its TS (same data as the TS view).
                out["scenario_report"] = ts_view.get("scenario_report")
            if out.get("scenario_report") is None:
                out["scenario_report"] = scenario_report(
                    doc.get("target_id"),
                    [test_spec_service.stored_case_to_row(row)
                     for row in db_test_runs.list_cases(run["run_id"])],
                    run,
                )
        return out
    return {"kind": type_code, "doc_id": doc.get("doc_id"), "contract_version": None}


def count_code_rework_cycles(doc_id: Optional[str]) -> int:
    """History-derived consecutive PRODUCT_DEFECT count since the latest PASS."""
    if not doc_id:
        return 0
    count = 0
    for candidate in db_test_runs.list_by_doc(doc_id):
        if candidate.get("status") == "passed":
            break
        if candidate.get("failure_origin") == "product_defect":
            count += 1
    return count
