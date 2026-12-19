"""The test scenario store (migration 243): unique keys, definition history, runs, evidence links, approvals."""
import pytest

from flowgate.delivery.verify.repository import scenario_store as db
from flowgate.delivery.verify.repository import ts_case_remarks as remarks
from flowgate.infra.db import connection, dialect

CODE = {"check_method": "code", "checker": "ai", "run_command": "pytest -q tests/test_a.py", "expected": "exit 0"}
MANUAL = {"check_method": "manual", "checker": "human", "case_procedure": "open the page", "expected": "a list"}


@pytest.fixture
def scenario(store):
    row, created = db.insert_scenario(flow_id="flow-1", node_key="n1", anchor_doc_id="p.m.0001.0001-TS",
                                      created_via="card_cycle", title="login")
    assert created
    return row


@pytest.fixture
def case(scenario):
    return db.insert_case(scenario["scenario_id"], case_label="TC-001", definition=CODE, title="runs")


def test_a_card_has_one_scenario(scenario):
    again, created = db.insert_scenario(flow_id="flow-1", node_key="n1", anchor_doc_id="p.m.0001.0002-TS",
                                        created_via="human")

    assert created is False and again["scenario_id"] == scenario["scenario_id"]
    assert again["anchor_doc_id"] == "p.m.0001.0001-TS" and again["change_seq"] == 0
    assert db.get_scenario_for_card("flow-1", "n1")["scenario_id"] == scenario["scenario_id"]


def test_an_anchor_document_anchors_one_scenario(scenario):
    with pytest.raises(db.DuplicateKey):
        db.insert_scenario(flow_id="flow-1", node_key="n2", anchor_doc_id="p.m.0001.0001-TS",
                           created_via="card_cycle")

    assert db.get_scenario_for_card("flow-1", "n2") is None
    assert db.get_scenario_by_anchor("p.m.0001.0001-TS")["scenario_id"] == scenario["scenario_id"]


def _lose_the_race(patch, table, winner):
    """Another transaction stores ``winner`` and commits between the caller's first read and its own INSERT, and
    plain reads keep replaying the caller's earlier snapshot (MySQL REPEATABLE READ): they no longer see the
    winner's key, only a current read does."""
    insert, plain_one = db._insert, db._one
    stale = {"test_scenarios": "flow_id = ? AND node_key = ?",
             "test_case_runs": "case_id = ? AND idempotency_key = ?"}[table]

    def insert_after_the_winner(name, row, savepoint):
        if name == table:
            assert insert(name, winner, savepoint + "_w")
        return insert(name, row, savepoint)

    patch.setattr(db, "_insert", insert_after_the_winner)
    patch.setattr(db, "_one", lambda sql, params: None if stale in sql else plain_one(sql, params))


def _scenario_row(**values):
    row = {"scenario_id": "tsn_winner", "title": "", "created_via": "card_cycle", "change_seq": 0,
           "approved_snapshot_id": None, "migrated_from": None, "created_at": "2026-12-19T00:00:00",
           "updated_at": "2026-12-19T00:00:00"}
    row.update(values)
    return row


def test_a_card_lost_to_a_concurrent_call_returns_the_winner_scenario(store, monkeypatch):
    with monkeypatch.context() as patch, store.transaction():
        _lose_the_race(patch, "test_scenarios",
                       _scenario_row(flow_id="flow-1", node_key="n1", anchor_doc_id="p.m.0001.0001-TS"))
        assert db.get_scenario_for_card("flow-1", "n1") is None
        row, created = db.insert_scenario(flow_id="flow-1", node_key="n1", anchor_doc_id="p.m.0001.0002-TS",
                                          created_via="card_cycle")

    assert created is False and row["scenario_id"] == "tsn_winner"
    assert row["anchor_doc_id"] == "p.m.0001.0001-TS"


def test_an_anchor_taken_concurrently_by_another_card_still_refuses(store, monkeypatch):
    with monkeypatch.context() as patch:
        _lose_the_race(patch, "test_scenarios",
                       _scenario_row(flow_id="flow-1", node_key="n2", anchor_doc_id="p.m.0001.0001-TS"))
        with pytest.raises(db.DuplicateKey):
            db.insert_scenario(flow_id="flow-1", node_key="n1", anchor_doc_id="p.m.0001.0001-TS",
                               created_via="card_cycle")

    assert db.get_scenario_for_card("flow-1", "n1") is None
    assert db.get_scenario_by_anchor("p.m.0001.0001-TS")["scenario_id"] == "tsn_winner"


def test_a_run_key_used_by_a_concurrent_call_returns_the_winner_run(store, case, monkeypatch):
    winner = {"exec_id": "tcx_winner", "case_id": case["case_id"], "scenario_id": case["scenario_id"],
              "definition_version": 1, "actor_kind": "server", "state": "running", "idempotency_key": "k1",
              "started_at": "2026-12-19T00:00:00"}

    with monkeypatch.context() as patch, store.transaction():
        _lose_the_race(patch, "test_case_runs", winner)
        run, created = db.insert_run(case["case_id"], definition_version=1, actor_kind="ai", idempotency_key="k1")

    assert created is False and run["exec_id"] == "tcx_winner" and run["actor_kind"] == "server"
    assert [row["exec_id"] for row in db.list_runs(case["case_id"])] == ["tcx_winner"]


@pytest.mark.parametrize("engine, suffix", [(dialect.MYSQL, " FOR UPDATE"), (dialect.POSTGRESQL, ""),
                                            (dialect.SQLITE, "")])
def test_the_winner_is_read_with_a_locking_read_on_mysql_only(store, monkeypatch, engine, suffix):
    seen = []
    with monkeypatch.context() as patch:
        patch.setattr(connection.FlowGateStore, "dialect", property(lambda self: engine))
        patch.setattr(store, "_fetch_one", lambda sql, params=None: seen.append(sql))
        db._current_one("SELECT * FROM test_case_runs WHERE case_id = ? AND idempotency_key = ?", ["tc_1", "k1"])

    assert seen == ["SELECT * FROM test_case_runs WHERE case_id = ? AND idempotency_key = ?" + suffix]


def test_the_change_number_goes_up(scenario):
    assert db.bump_change_seq(scenario["scenario_id"]) == 1
    assert db.bump_change_seq(scenario["scenario_id"]) == 2
    assert db.bump_change_seq("tsn_missing") is None


def test_a_case_label_is_unique_in_its_scenario_also_once_removed(scenario, case):
    db.set_case_state(case["case_id"], "removed", by="u1")

    with pytest.raises(db.DuplicateKey):
        db.insert_case(scenario["scenario_id"], case_label="TC-001", definition=MANUAL)
    other, _ = db.insert_scenario(flow_id="flow-1", node_key="n2", anchor_doc_id="p.m.0001.0003-TS",
                                  created_via="card_cycle")
    elsewhere = db.insert_case(other["scenario_id"], case_label="TC-001", definition=MANUAL)

    assert elsewhere["case_label"] == "TC-001" and elsewhere["case_id"] != case["case_id"]
    assert db.list_cases(scenario["scenario_id"]) == []
    removed = db.list_cases(scenario["scenario_id"], include_removed=True)
    assert [(row["case_id"], row["state"], row["removed_by"]) for row in removed] == [
        (case["case_id"], "removed", "u1")]


def test_a_definition_change_adds_a_version_and_a_display_change_does_not(case):
    assert case["definition_version"] == 1 and case["required"] == 1

    changed = db.update_case_definition(case["case_id"], expected_version=1,
                                        definition={**CODE, "run_cwd": "server"}, changed_by="ai", change_note="cwd")
    stale = db.update_case_definition(case["case_id"], expected_version=1, definition=CODE)
    shown = db.update_case_display(case["case_id"], title="runs in server", required=False)

    assert changed["definition_version"] == 2 and changed["run_cwd"] == "server"
    assert stale is None
    assert shown["definition_version"] == 2 and shown["title"] == "runs in server" and shown["required"] == 0
    versions = db.list_case_versions(case["case_id"])
    assert [(row["definition_version"], row["run_cwd"], row["change_note"]) for row in versions] == [
        (1, None, None), (2, "server", "cwd")]
    assert db.get_case_version(case["case_id"], 1)["run_command"] == CODE["run_command"]


def test_a_case_refuses_an_unknown_check_method(scenario):
    with pytest.raises(ValueError):
        db.insert_case(scenario["scenario_id"], case_label="TC-009", definition={"check_method": "eyes"})


def test_a_run_ends_once_and_its_key_stores_it_once(case):
    run, created = db.insert_run(case["case_id"], definition_version=1, actor_kind="server", idempotency_key="k1")
    again, created_again = db.insert_run(case["case_id"], definition_version=1, actor_kind="server",
                                         idempotency_key="k1")

    done = db.finish_run(run["exec_id"], state="done", outcome="pass", exit_code=0, basis_detail={"files": 1})
    late = db.finish_run(run["exec_id"], state="broken", broken_reason="late")

    assert created and not created_again and again["exec_id"] == run["exec_id"]
    assert run["state"] == "running" and run["scenario_id"] == case["scenario_id"]
    assert done["state"] == "done" and done["outcome"] == "pass" and done["basis_detail"] == {"files": 1}
    assert done["finished_at"] and late is None
    assert [row["exec_id"] for row in db.list_runs(case["case_id"], definition_version=1)] == [run["exec_id"]]


def test_evidence_with_a_run_is_bound_to_it(case):
    run, _ = db.insert_run(case["case_id"], definition_version=1, actor_kind="server")

    evidence = db.insert_evidence(case["case_id"], exec_id=run["exec_id"], attachment_id=7, kind="output",
                                  created_by_kind="server", content_sha256="a" * 64)

    assert evidence["link_state"] == "bound" and evidence["exec_id"] == run["exec_id"]
    assert [row["evidence_id"] for row in db.list_run_evidence(run["exec_id"])] == [evidence["evidence_id"]]
    assert db.find_run_evidence(run["exec_id"], "a" * 64)["evidence_id"] == evidence["evidence_id"]
    assert db.list_unbound_evidence(case["case_id"]) == []


def test_evidence_without_a_run_is_unbound_legacy_evidence_only(case):
    run, _ = db.insert_run(case["case_id"], definition_version=1, actor_kind="server")

    legacy = db.insert_evidence(case["case_id"], attachment_id=8, kind="log", created_by_kind="server",
                                legacy_tag={"case_id": "TC-001", "kind": "log"})
    with pytest.raises(ValueError):
        db.insert_evidence(case["case_id"], attachment_id=9, kind="log", created_by_kind="ai")

    assert legacy["link_state"] == "unbound" and legacy["exec_id"] is None
    assert legacy["legacy_tag"] == {"case_id": "TC-001", "kind": "log"}
    assert [row["evidence_id"] for row in db.list_unbound_evidence(case["case_id"])] == [legacy["evidence_id"]]
    assert db.list_run_evidence(run["exec_id"]) == []


def test_evidence_is_bound_only_to_a_run_of_its_own_case(scenario, case):
    other = db.insert_case(scenario["scenario_id"], case_label="TC-002", definition=MANUAL)
    run, _ = db.insert_run(other["case_id"], definition_version=1, actor_kind="human")

    with pytest.raises(ValueError):
        db.insert_evidence(case["case_id"], exec_id=run["exec_id"], attachment_id=7, kind="file",
                           created_by_kind="human")
    assert db.list_case_evidence(case["case_id"]) == []


def test_the_table_refuses_a_bound_row_without_a_run(store, scenario, case):
    with pytest.raises(Exception):
        with store.transaction():
            store._execute(
                "INSERT INTO test_case_evidence (evidence_id, scenario_id, case_id, exec_id, link_state, "
                "attachment_id, kind, created_by_kind, state, created_at) "
                "VALUES ('tce_x', ?, ?, NULL, 'bound', 1, 'log', 'server', 'active', '2026-12-19T00:00:00')",
                [scenario["scenario_id"], case["case_id"]])
    assert db.get_evidence("tce_x") is None


def test_a_review_without_a_run_and_one_on_a_run_are_both_kept(case):
    run, _ = db.insert_run(case["case_id"], definition_version=1, actor_kind="server")

    no_run = db.insert_review(case["case_id"], definition_version=1, verdict="fail", reviewer_kind="ai",
                              note="not run")
    on_run = db.insert_review(case["case_id"], definition_version=1, verdict="pass", reviewer_kind="ai",
                              exec_id=run["exec_id"])

    assert no_run["exec_id"] is None and on_run["exec_id"] == run["exec_id"]
    assert {row["review_id"] for row in db.list_reviews(case["case_id"])} == {no_run["review_id"],
                                                                                on_run["review_id"]}
    assert [row["review_id"] for row in db.list_run_reviews(run["exec_id"])] == [on_run["review_id"]]


def test_an_approval_snapshot_becomes_the_scenario_latest(scenario, case):
    cases = [{"case_id": case["case_id"], "definition_version": 1, "exec_id": None, "review_id": None,
              "required": True}]

    snapshot = db.insert_approval(scenario["scenario_id"], change_seq=3, approval_kind="human", cases=cases,
                                  approved_by="u1")

    assert snapshot["cases"] == cases and snapshot["change_seq"] == 3
    assert db.get_scenario(scenario["scenario_id"])["approved_snapshot_id"] == snapshot["snapshot_id"]
    assert [row["snapshot_id"] for row in db.list_approvals(scenario["scenario_id"])] == [snapshot["snapshot_id"]]


def test_a_remark_keeps_its_columns_and_gains_the_scenario_key(scenario, case):
    remark = remarks.insert(doc_id="p.m.0001.0001-TS", case_id="TC-001", author_kind="human", author_name="kim",
                            phase="case_write", body="unclear")

    keyed = remarks.set_scenario_keys(remark["remark_id"], scenario_id=scenario["scenario_id"],
                                      scenario_case_id=case["case_id"])

    assert keyed["doc_id"] == "p.m.0001.0001-TS" and keyed["case_id"] == "TC-001" and keyed["body"] == "unclear"
    assert [row["remark_id"] for row in remarks.list_by_scenario(scenario["scenario_id"], case["case_id"])] == [
        remark["remark_id"]]
    assert remarks.list_by_doc("p.m.0001.0001-TS", "TC-001")[0]["scenario_case_id"] == case["case_id"]
