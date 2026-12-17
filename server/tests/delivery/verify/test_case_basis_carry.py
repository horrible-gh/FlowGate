"""Per-case results keep their own Basis: a one-case run leaves the other cases' results in place."""
import json

from flowgate.delivery.verify.runs import spec as test_spec


CASES = [
    {"case_id": "TC-1", "title": "one", "required": True, "execution_mode": "automated"},
    {"case_id": "TC-2", "title": "two", "required": True, "execution_mode": "automated"},
]


def _result(case_id, status="PASS"):
    return {"case_id": case_id, "status": status, "origin": "payload"}


def _carry(rows):
    """What the next submission carries: the stored rows by case key (as record_spec_results builds it)."""
    return {test_spec.case_id_key(row["case_id"]): row for row in rows if row["result_origin"] != "missing"}


def test_case_results_carry_their_own_basis_across_a_source_change():
    first = test_spec.map_results(CASES, [_result("TC-1")], basis_id="A")["cases"]
    assert [row["status"] for row in first] == ["PASS", "NOT_RUN"]
    assert first[0]["basis_id"] == "A" and first[1]["basis_id"] is None

    second = test_spec.map_results(CASES, [_result("TC-2")], previous=_carry(first),
                                   previous_run_id="run-1", basis_id="B")["cases"]
    # case 1 is not NOT_RUN: its previous result stays, on its own source.
    assert [row["status"] for row in second] == ["PASS", "PASS"]
    assert second[0]["result_origin"] == "carried" and second[0]["basis_id"] == "A"
    assert second[1]["basis_id"] == "B"
    assert test_spec.case_basis_stale(second[0], "B") is True
    assert test_spec.case_basis_stale(second[1], "B") is False
    # the gate: an old source's pass is no pass on this source.
    summary = test_spec.compute_overall(test_spec.current_source_rows(second, "B"))
    assert summary["overall"] == "NOT_RUN" and summary["gate_passed"] is False
    # the stored rows themselves are untouched.
    assert second[0]["status"] == "PASS"


def test_unchanged_source_keeps_the_carried_result_current():
    first = test_spec.map_results(CASES, [_result("TC-1")], basis_id="A")["cases"]
    second = test_spec.map_results(CASES, [_result("TC-2")], previous=_carry(first),
                                   previous_run_id="run-1", basis_id="A")["cases"]
    assert not any(test_spec.case_basis_stale(row, "A") for row in second)
    summary = test_spec.compute_overall(test_spec.current_source_rows(second, "A"))
    assert summary["overall"] == "PASS" and summary["gate_passed"] is True


def test_rows_without_a_case_basis_take_their_records_basis():
    rows = [{"case_id": "TC-1", "status": "PASS", "result_origin": "payload"},
            {"case_id": "TC-2", "status": "NOT_RUN", "result_origin": "missing"}]
    test_spec.fill_case_basis(rows, "A")
    assert rows[0]["basis_id"] == "A" and rows[1].get("basis_id") is None
    assert test_spec.case_basis_stale(rows[1], "B") is False  # no result is never "previous"


def test_no_live_basis_marks_nothing_stale():
    rows = test_spec.map_results(CASES, [_result("TC-1")], basis_id="A")["cases"]
    assert not any(test_spec.case_basis_stale(row, None) for row in rows)


def test_case_basis_survives_storage():
    row = test_spec.map_results(CASES, [_result("TC-1")], basis_id="A")["cases"][0]
    stored = {"case_no": row["case_id"], "case_title": row["title"], "expect": "", "case_status": row["status"],
              "actual": "", "case_meta": test_spec.case_row_to_meta(row)}
    assert test_spec.stored_case_to_row(stored)["basis_id"] == "A"


def _stored(rows):
    return [{"case_no": row["case_id"], "case_title": row["title"], "expect": "", "case_status": row["status"],
             "actual": "", "case_meta": test_spec.case_row_to_meta(row)} for row in rows]


def _a_then_b():
    first = test_spec.map_results(CASES, [_result("TC-1")], basis_id="A")["cases"]
    return test_spec.map_results(CASES, [_result("TC-2")], previous=_carry(first),
                                 previous_run_id="run-1", basis_id="B")["cases"]


def test_a_stored_record_reads_a_carried_result_as_not_run_on_its_own_source():
    rows = test_spec.record_rows_on_source(_stored(_a_then_b()), "B")
    assert [row["status"] for row in rows] == ["NOT_RUN", "PASS"]
    # a record of one source reads every result as recorded.
    first = test_spec.map_results(CASES, [_result("TC-1")], basis_id="B")["cases"]
    same = test_spec.map_results(CASES, [_result("TC-2")], previous=_carry(first), basis_id="B")["cases"]
    assert [row["status"] for row in test_spec.record_rows_on_source(_stored(same), "B")] == ["PASS", "PASS"]


def test_with_no_live_basis_a_row_is_judged_on_its_records_basis():
    from flowgate.delivery.verify.runs import run_view

    run = {"result_meta": json.dumps({"basis_id": "B", "stale_case_ids": ["TC-1"]})}
    rows = run_view.mark_stale_rows([test_spec.stored_case_to_row(s) for s in _stored(_a_then_b())], run, None)
    assert [row["basis_stale"] for row in rows] == [True, False]
    # a measured live source still decides when there is one.
    rows = run_view.mark_stale_rows([test_spec.stored_case_to_row(s) for s in _stored(_a_then_b())], run, "A")
    assert [row["basis_stale"] for row in rows] == [False, True]
