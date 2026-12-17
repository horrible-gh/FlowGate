"""Per-case Basis on the paths that read a stored record: the v0.2 report approval, the unmanned chain's result
entry and the case / report windows with no measurement memo.

The record is stored as ``record_spec_results`` stores it (``map_results`` with the earlier record carried, each
case keeping the Basis it was made on): case 1 recorded on source A, then case 2 alone on source B.
"""
import json

import pytest

from flowgate.delivery.verify.repository import ts_runs
from flowgate.delivery.verify.runs import basis as test_basis
from flowgate.delivery.verify.runs import run_view
from flowgate.delivery.verify.runs import service as test_run_service
from flowgate.delivery.verify.runs import spec as test_spec
from flowgate.delivery.verify.runs.test_gate import _awaits_result_entry
from flowgate.flow.card.completion import gates, run_records
from flowgate.flow.card.settings.runtime import auto_approval

from testkit.fakes.card_test_report import source  # noqa: F401  (fixture)
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401  (fixtures)
from testkit.seed.card_test_report import SCENARIO, SOURCE_A, SOURCE_B, card  # noqa: F401  (fixture)


def _result(case_id, status):
    return {"case_id": case_id, "status": status, "origin": "payload"}


def _record_after_one_case(scenario, report, *, first_basis, second, extra_meta=None):
    """Case 1 PASS on ``first_basis``, then ``second`` (case 2's status) alone on SOURCE_B: the second record."""
    cases = test_spec.parse_spec(SCENARIO)["cases"]
    first = test_spec.map_results(cases, [_result("TC-001", "PASS")], basis_id=first_basis)["cases"]
    carried = {test_spec.case_id_key(row["case_id"]): row for row in first if row["result_origin"] != "missing"}
    rows = test_spec.map_results(cases, [_result("TC-002", second)], previous=carried,
                                 previous_run_id="run-first", basis_id=SOURCE_B)["cases"]
    summary = test_spec.compute_overall(test_spec.current_source_rows(rows, SOURCE_B))
    meta = {"basis_id": SOURCE_B, "test_basis": {"basis_id": SOURCE_B},
            "stale_case_ids": [row["case_id"] for row in rows if test_spec.case_basis_stale(row, SOURCE_B)],
            **(extra_meta or {})}
    run = ts_runs.insert_spec_run(
        doc_id=scenario["doc_id"], revision_no=int(scenario.get("revision_no") or 0), triggered_via="ui",
        runner_id=scenario["owner_id"], rows=rows, status="passed" if summary["overall"] == "PASS" else "failed",
        overall=summary["overall"], result_meta=json.dumps(meta), case_passed=summary["counts"]["pass"],
        case_failed=summary["counts"]["fail"], error=test_spec.gate_error_code(summary["overall"]), locale="ko",
        case_meta=[test_spec.case_row_to_meta(row) for row in rows])
    if report is not None:
        ts_runs.set_run_tsr_doc(run["run_id"], report["doc_id"])
    return run, summary


def test_a_fail_on_b_with_a_required_case_only_passed_on_a_is_no_finished_report(card, source):
    source["basis_id"] = SOURCE_B
    run, summary = _record_after_one_case(card["scenario"], card["report"], first_basis=SOURCE_A, second="FAIL")
    assert summary["overall"] == "FAIL"
    stored = {row["case_no"]: row["case_status"] for row in ts_runs.list_cases(run["run_id"])}
    assert stored == {"TC-001": "PASS", "TC-002": "FAIL"}              # the carried PASS stays stored as PASS

    gate = test_run_service.tsr_gate_state(card["report"])
    assert (gate["overall"], gate["recorded"], gate["run_id"]) == ("FAIL", True, run["run_id"])
    assert run_records.case_results_complete(run["run_id"]) is False   # case 1 was never run on B
    assert gates.tsr_refusal(card["report"]) == "test_case_results_missing"
    with pytest.raises(gates.GateRefused):
        auto_approval.completion_gates(card["report"])


def test_a_fail_on_b_with_every_case_recorded_on_b_is_a_finished_report(card, source):
    source["basis_id"] = SOURCE_B
    run, _ = _record_after_one_case(card["scenario"], card["report"], first_basis=SOURCE_B, second="FAIL")

    assert run_records.case_results_complete(run["run_id"]) is True
    assert gates.tsr_refusal(card["report"]) is None
    auto_approval.completion_gates(card["report"])


def test_a_manual_pass_carried_from_a_is_asked_again_on_b(card, source):
    source["basis_id"] = SOURCE_B
    run, summary = _record_after_one_case(
        card["scenario"], card["report"], first_basis=SOURCE_A, second="PASS",
        extra_meta={"execution_run_id": "tr-server-run", "live_verdict": {"state": "valid", "reasons": []}})
    assert summary["overall"] == "NOT_RUN"                             # case 1 is not run on B

    assert _awaits_result_entry(card["scenario"], ts_runs.get_run(run["run_id"])) is True


def _no_memo(monkeypatch):
    """No measurement memo (a restart, an evicted cache): the display path measures nothing."""
    monkeypatch.setattr(test_basis, "run_live_state", lambda doc, basis, cases=None, *, memo=False: {
        "live": None, "state": test_basis.UNCHECKED, "reasons": [], "no_worktree": False})


def test_both_windows_keep_the_recorded_source_difference_without_a_memo(card, source, monkeypatch):
    source["basis_id"] = SOURCE_B
    _record_after_one_case(card["scenario"], card["report"], first_basis=SOURCE_A, second="PASS")
    _no_memo(monkeypatch)

    ts_view = run_view.describe_test_document(card["scenario"])
    assert ts_view["basis_verdict"]["live_basis_id"] is None
    shown = {case["case_id"]: (case["result"], case["stale"]) for case in ts_view["scenario_report"]["cases"]}
    assert shown == {"TC-001": ("pass", True), "TC-002": ("pass", False)}
    assert ts_view["effective_result"]["summary"]["overall"] == "NOT_RUN"

    report_view = run_view.describe_test_document(card["report"])
    shown = {case["case_id"]: (case["result"], case["stale"]) for case in report_view["scenario_report"]["cases"]}
    assert shown == {"TC-001": ("pass", True), "TC-002": ("pass", False)}


def test_one_source_shows_no_previous_result_without_a_memo(card, source, monkeypatch):
    source["basis_id"] = SOURCE_B
    _record_after_one_case(card["scenario"], card["report"], first_basis=SOURCE_B, second="PASS")
    _no_memo(monkeypatch)

    cases = run_view.describe_test_document(card["scenario"])["scenario_report"]["cases"]
    assert not any(case["stale"] for case in cases)
