"""The migration of a test card's document-era scenario (F198-4 design 3.6): every revision's cases, the result records'
own cells as runs, the reviews (a carried cell's on the run it was carried from), the evidence by its attempt, the
remarks and the approval. Its counts match the records it read, a second pass adds nothing, a TS on no card stays,
and the old case routes and revision lookups leave the moved TS."""
import pytest

from flowgate.delivery.verify.repository import scenario_store, ts_case_remarks, ts_runs
from flowgate.delivery.verify.runs import evidence, spec
from flowgate.flow.card.scenario import migration, service
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.seed import delivery_verify, flow_card
from testkit.seed import scenario_migration as legacy

BODY_1 = """---
test_contract_version: 2
---

# Card scenario

## Test Specification

### TC-001: list page
- procedure: open the page
- expected: a list
- check: manual
- checker: ai

### TC-002: unit tests
- procedure: run the tests
- expected: exit 0
- check: code
- run_command: pytest -q tests/test_a.py

### TC-003: export
- procedure: export the list
- expected: a file
- check: manual
- checker: human
"""
BODY_2 = BODY_1.replace("- expected: a list", "- expected: a sorted list").split("### TC-003")[0].rstrip() + "\n"
TABLES = ("test_scenarios", "test_cases", "test_case_versions", "test_case_runs", "test_case_reviews",
          "test_case_evidence", "test_scenario_approvals")


def _reviewed(verdict, hour, note=""):
    return {"review_result": verdict, "review_note": note, "reviewed_by": "reviewer",
            "reviewed_at": f"2026-12-10T0{hour}:00:00+09:00"}


@pytest.fixture
def flow(card_flow):
    return card_flow


@pytest.fixture
def card(flow, admin_user):
    return flow_card.test_card(flow, admin_user)


@pytest.fixture
def ts(flow, card, admin_user):
    """Revision 1 has TC-001..003, revision 2 changes TC-001 and drops TC-003. Record A: TC-001 and TC-003 recorded and
    reviewed. Execution of TC-002 and its record B: TC-002 run, TC-001 / TC-003 carried from A, TC-001's review copied
    and TC-003 reviewed again. Record C (revision 2): TC-001 not run but judged, TC-002 carried from B and reviewed.
    Record D: TC-002 carried from a record that is gone. Evidence: TC-002 output and TC-001 log of attempt 1, TC-003
    input of an attempt that never was, and a TC-009 log whose case no revision holds."""
    doc = legacy.card_ts(flow, card, admin_user, [BODY_1, BODY_2], approved=True)
    a = legacy.record(doc, 1, [legacy.cell("TC-001", "PASS", **_reviewed("pass", 1)),
                               legacy.cell("TC-002", result_origin="missing"),
                               legacy.cell("TC-003", "FAIL", **_reviewed("fail", 1, "wrong file"))])
    run = legacy.execution(doc, 1, ["TC-002"], exit_codes={"TC-002": 0})
    b = legacy.record(doc, 1, [
        legacy.cell("TC-001", "PASS", carried_from_run_id=a["run_id"], **_reviewed("pass", 1)),
        legacy.cell("TC-002", "PASS"),
        legacy.cell("TC-003", "FAIL", carried_from_run_id=a["run_id"], **_reviewed("fail", 2, "still wrong"))],
        execution=run)
    legacy.record(doc, 2, [legacy.cell("TC-001", result_origin="missing", **_reviewed("fail", 3, "not run")),
                           legacy.cell("TC-002", "PASS", carried_from_run_id=b["run_id"], **_reviewed("pass", 3))])
    legacy.record(doc, 2, [legacy.cell("TC-001", result_origin="missing"),
                           legacy.cell("TC-002", "PASS", carried_from_run_id="trun_gone", **_reviewed("pass", 4))])
    legacy.evidence(flow, doc, admin_user, "TC-002", "output", 1, "TC-002-output.txt")
    legacy.evidence(flow, doc, admin_user, "TC-001", "log", 1, "TC-001-log.txt")
    legacy.evidence(flow, doc, admin_user, "TC-003", "input", 2, "TC-003-input.txt")
    legacy.evidence(flow, doc, admin_user, "TC-009", "log", 1, "TC-009-log.txt")
    legacy.remark(doc, "TC-001")
    return doc


def _original_review_and_tag_counts(doc):
    """What the document path recorded: original result cells, cells with a review result, tagged evidence files."""
    records = [run for run in ts_runs.list_by_doc(doc["doc_id"]) if int(run.get("contract_version") or 0) == 2
               and spec.load_result_meta(run.get("result_meta")).get("run_kind") not in ("initialization",
                                                                                         "spec_execution")]
    rows = [spec.stored_case_to_row(s) for run in records for s in ts_runs.list_cases(run["run_id"])]
    original = sum(1 for row in rows if row["status"] in ("PASS", "FAIL", "BLOCKED")
                   and row.get("result_origin") != "missing" and not row.get("carried_from_run_id"))
    reviewed = sum(1 for row in rows if row["review_result"] in ("pass", "fail"))
    return original, reviewed, len(evidence.tagged(doc))


def _count(store, table, scenario_id):
    return store._fetch_one(f"SELECT COUNT(*) AS n FROM {table} WHERE scenario_id = ?", [scenario_id])["n"]


def test_the_moved_counts_match_the_original_cells_reviews_and_tags(store, ts):
    original, reviewed, tags = _original_review_and_tag_counts(ts)

    moved = migration.migrate_ts(ts["doc_id"])

    assert moved["status"] == "migrated"
    sid, counts = moved["scenario_id"], moved["record"]["counts"]
    assert (original, reviewed, tags) == (3, 7, 4)
    assert _count(store, "test_case_runs", sid) == counts["runs"] == counts["original_cells"] == original
    assert _count(store, "test_case_reviews", sid) + counts["review_copies"] == counts["review_cells"] == reviewed
    assert _count(store, "test_case_evidence", sid) == counts["tags"] == tags
    assert (counts["reviews"], counts["review_copies"], counts["bound"], counts["unbound"]) == (6, 1, 2, 2)
    assert counts["tag_only_cases"] == ["TC-009"] and len(counts["evidence_without_case"]) == 1
    assert len(counts["unresolved_reviews"]) == 1 and counts["remarks"] == 1
    assert scenario_store.get_scenario(sid)["migrated_from"]["counts"]["runs"] == original


def test_every_revision_gives_the_cases_their_versions_and_removals(ts):
    sid = migration.migrate_ts(ts["doc_id"])["scenario_id"]

    scenario = scenario_store.get_scenario(sid)
    cases = {case["case_label"]: case for case in scenario_store.list_cases(sid, include_removed=True)}
    assert scenario["anchor_doc_id"] == ts["doc_id"] and scenario["created_via"] == "migration"
    assert {label: (case["state"], case["definition_version"]) for label, case in cases.items()} == {
        "TC-001": ("active", 2), "TC-002": ("active", 1), "TC-003": ("removed", 1), "TC-009": ("removed", 1)}
    versions = {label: scenario_store.list_case_versions(case["case_id"]) for label, case in cases.items()}
    assert [(v["expected"], v["source_revision"]) for v in versions["TC-001"]] == [
        ("a list", {"first": 1, "last": 1}), ("a sorted list", {"first": 2, "last": 2})]
    assert versions["TC-002"][0]["source_revision"] == {"first": 1, "last": 2}
    assert scenario_store.list_approvals(sid)[0]["approval_kind"] == "migrated"


def test_reviews_and_evidence_go_to_the_run_they_were_written_for(ts):
    sid = migration.migrate_ts(ts["doc_id"])["scenario_id"]
    cases = {case["case_label"]: case for case in scenario_store.list_cases(sid, include_removed=True)}
    run_of = {label: scenario_store.list_runs(case["case_id"]) for label, case in cases.items()}

    assert [(r["definition_version"], r["outcome"]) for r in run_of["TC-001"]] == [(1, "pass")]
    assert [(r["actor_kind"], r["exit_code"]) for r in run_of["TC-002"]] == [("server", 0)]
    first, = run_of["TC-003"]
    assert [(r["exec_id"], r["note"]) for r in scenario_store.list_reviews(cases["TC-003"]["case_id"])] == [
        (first["exec_id"], "wrong file"), (first["exec_id"], "still wrong")]
    carried, lost = scenario_store.list_reviews(cases["TC-002"]["case_id"])
    assert carried["exec_id"] == run_of["TC-002"][0]["exec_id"]
    assert lost["exec_id"] is None and lost["legacy_record"]["unresolved"] is True
    passed, not_run = scenario_store.list_reviews(cases["TC-001"]["case_id"])
    assert passed["exec_id"] == run_of["TC-001"][0]["exec_id"]
    assert (not_run["exec_id"], not_run["definition_version"], not_run["verdict"]) == (None, 2, "fail")
    state = service.case_states(scenario_store.get_scenario(sid), [cases["TC-001"]])[cases["TC-001"]["case_id"]]
    assert state["review_result"] == service.REVIEW_FAIL_NO_RUN

    files = {label: scenario_store.list_case_evidence(case["case_id"]) for label, case in cases.items()}
    assert [(e["exec_id"], e["created_by_kind"]) for e in files["TC-002"]] == [(run_of["TC-002"][0]["exec_id"],
                                                                                "server")]
    assert [e["exec_id"] for e in files["TC-001"]] == [run_of["TC-001"][0]["exec_id"]]
    assert [(e["link_state"], e["legacy_tag"]["attempt"]) for e in files["TC-003"]] == [("unbound", 2)]
    tag_only = service.case_history(cases["TC-009"])
    assert cases["TC-009"]["state"] == "removed" and not tag_only["versions"][0]["restored"]
    assert [(e["link_state"], e["legacy_tag"]["case_id"]) for e in tag_only["unbound_evidence"]] == [
        ("unbound", "TC-009")]
    assert len(ts_case_remarks.list_by_scenario(sid, cases["TC-001"]["case_id"])) == 1


def test_the_same_judgement_on_two_unrun_cases_stays_with_each_case(flow, card, admin_user):
    doc = legacy.card_ts(flow, card, admin_user, [BODY_1])
    judged = _reviewed("fail", 1, "not run")
    legacy.record(doc, 1, [legacy.cell("TC-001", result_origin="missing", **judged),
                           legacy.cell("TC-003", result_origin="missing", **judged)])
    legacy.record(doc, 1, [legacy.cell("TC-001", result_origin="missing", **judged)])

    moved = migration.migrate_ts(doc["doc_id"])

    sid, counts = moved["scenario_id"], moved["record"]["counts"]
    cases = {case["case_label"]: case for case in scenario_store.list_cases(sid) if case["case_label"] != "TC-002"}
    assert {label: [(r["exec_id"], r["definition_version"], r["verdict"], r["note"])
                    for r in scenario_store.list_reviews(case["case_id"])] for label, case in cases.items()} == {
        "TC-001": [(None, 1, "fail", "not run")], "TC-003": [(None, 1, "fail", "not run")]}
    assert (counts["review_cells"], counts["reviews"], counts["review_copies"]) == (3, 2, 1)
    states = service.case_states(scenario_store.get_scenario(sid), list(cases.values()))
    assert {label: states[case["case_id"]]["review_result"] for label, case in cases.items()} == {
        "TC-001": service.REVIEW_FAIL_NO_RUN, "TC-003": service.REVIEW_FAIL_NO_RUN}


def test_a_second_pass_adds_nothing_and_a_ts_on_no_card_keeps_its_records(store, flow, ts, admin_user):
    free = delivery_verify.create_ts(flow, admin_user, BODY_2)
    legacy.record(free, 0, [legacy.cell("TC-001", "PASS")])
    assert ts_runs.latest_spec_run(ts["doc_id"]) is not None
    migration.migrate_ts(ts["doc_id"])
    before = {table: store._fetch_one(f"SELECT COUNT(*) AS n FROM {table}", [])["n"] for table in TABLES}

    results = {row["doc_id"]: row for row in migration.migrate_all()}

    assert results[ts["doc_id"]] == {"doc_id": ts["doc_id"], "status": "skipped", "reason": "already_migrated"}
    assert results[free["doc_id"]]["reason"] == "not_on_card"
    assert {table: store._fetch_one(f"SELECT COUNT(*) AS n FROM {table}", [])["n"] for table in TABLES} == before
    assert ts_runs.latest_spec_run(ts["doc_id"]) is None
    assert ts_runs.latest_spec_run(free["doc_id"]) is not None


def test_the_old_case_routes_refuse_a_moved_ts_and_name_the_scenario_api(flow, ts, admin_user, api_client):
    client = api_client(admin_user)
    free = delivery_verify.create_ts(flow, admin_user, BODY_2)
    sid = migration.migrate_ts(ts["doc_id"])["scenario_id"]
    base = f"/api/v1/documents/{ts['doc_id']}/test-spec"

    answers = [client.get(f"{base}/case-reviews"),
               client.post(f"{base}/case-reviews", json={"results": [{"case_id": "TC-001", "result": "pass"}]}),
               client.post("/api/v1/documents/test-results",
                           json={"doc_id": ts["doc_id"], "results": [{"case_id": "TC-001", "status": "PASS"}]}),
               client.post(f"{base}/cases/TC-001/run")]
    listing = client.get(f"{base}/evidence")

    for answer in answers:
        assert answer.status_code == 409, answer.text
        assert answer.json()["error"] == "scenario_is_api_only"
        assert answer.json()["scenario"] == f"/flowgate/api/v1/test-scenarios/{sid}"
    assert listing.status_code == 409 and listing.json()["detail"]["scenario_id"] == sid
    assert client.get(f"/api/v1/documents/{free['doc_id']}/test-spec/case-reviews").status_code == 200
