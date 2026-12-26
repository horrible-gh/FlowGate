"""The role invocation record store: write points, the closing of a running record and the work-unit reads."""
import hashlib
import json
import re

import pytest

from flowgate.ai.roles import record_store
from testkit.seed.ai_roles import ended, invocation_record, refused_record

OUTCOME = {"result": "call_failed", "result_detail": "exit_nonzero", "ended_at": "2026-01-05T10:00:00.000+00:00",
           "confirmed_model_state": "unverifiable", "unverifiable_reason": "no_result"}


def result_of(inv_id):
    return record_store.get(inv_id)["result"]


def test_running_record_is_stored_and_listed_by_its_run(store):
    record = invocation_record()

    assert record_store.write_record(record) is True

    assert result_of(record["inv_id"]) == "running"
    assert [(row["inv_id"], row["launch_no"]) for row in record_store.by_run(record["ai_run_id"])] == [
        (record["inv_id"], 1)]


def test_record_written_again_is_not_duplicated(store):
    record = invocation_record()
    record_store.write_record(record)

    assert record_store.write_record(record) is True

    assert len(record_store.by_run(record["ai_run_id"])) == 1


def test_running_record_is_closed_by_the_ended_record_and_stays_closed(store):
    record = invocation_record()
    record_store.write_record(record)

    record_store.write_record(ended(record))
    record_store.write_record(ended(record, "call_failed"))

    stored = record_store.by_run(record["ai_run_id"])[0]
    assert stored["result"] == "succeeded" and stored["ended_at"] and stored["confirmed_model_state"] == "unverifiable"


def test_record_that_breaks_a_constraint_is_not_stored_and_does_not_raise(store):
    broken = invocation_record(origin_kind="non_card")

    assert record_store.write_record(broken) is False

    assert record_store.get(broken["inv_id"]) is None


def test_run_note_is_written_once_with_the_last_record(store):
    running = invocation_record()
    record_store.write_record(running)

    record_store.write_record(ended(running, run_end_reason="completed", run_stop_code="none"))

    row = record_store.by_run(running["ai_run_id"])[0]
    with store.transaction():
        again = record_store.annotate_run(running["inv_id"], "other", "other")
    assert (row["run_end_reason"], row["run_stop_code"]) == ("completed", "none") and again is False


def test_record_can_be_inserted_only_inside_a_transaction_with_known_columns(store):
    record = invocation_record()
    with store.transaction():
        assert record_store.insert(record) is True
        assert record_store.insert(record) is False
        with pytest.raises(ValueError):
            record_store.insert({**record, "inv_id": "x", "not_a_column": 1})


def test_running_record_is_finished_once(store):
    record = invocation_record()
    record_store.write_record(record)

    with store.transaction():
        first = record_store.finish(record["inv_id"], OUTCOME)
        again = record_store.finish(record["inv_id"], {**OUTCOME, "result": "succeeded"})

    assert (first, again) == (True, False)
    assert result_of(record["inv_id"]) == "call_failed"


def test_orphan_sweep_closes_only_the_running_records_of_its_run(store):
    mine = invocation_record(inv_id="mine-1", ai_run_id="run-mine", launch_no=1, create_seq=1)
    done = ended(invocation_record(inv_id="mine-2", ai_run_id="run-mine", launch_no=2, create_seq=2))
    other = invocation_record(inv_id="other-1", ai_run_id="run-other", create_seq=3)
    for record in (mine, done, other):
        record_store.write_record(record)

    with store.transaction():
        closed = record_store.finish_orphans("run-mine", OUTCOME)

    assert closed == 1
    assert [result_of(inv) for inv in ("mine-1", "mine-2", "other-1")] == ["call_failed", "succeeded", "running"]


def test_missing_chain_root_is_filled_once(store):
    record = invocation_record(chain_root_id=None)
    record_store.write_record(record)

    with store.transaction():
        first = record_store.fill_root(record["inv_id"], "inv-root")
        again = record_store.fill_root(record["inv_id"], "inv-other")

    assert (first, again) == (True, False)


# ââ work units âââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

@pytest.mark.parametrize("record,kind,parts", [
    ({"origin_kind": "card_assigned", "target_attempt_id": "a1", "target_stage": "result", "target_seq": "2"},
     "assignment", ["assignment", "a1", "result", 2]),
    ({"origin_kind": "card_assigned", "target_attempt_id": "a1", "target_stage": "result"},
     "assignment", ["assignment", "a1", "result", None]),
    ({"origin_kind": "card_legacy_attempt", "target_graph_run_id": "g", "target_node_key": "n",
      "target_attempt_id": "a1", "target_stage": "result"}, "legacy", ["legacy", "g", "n", "a1", "result"]),
    ({"origin_kind": "card_qa", "qa_item_id": "q1"}, "qa", ["qa", "q1"]),
    ({"origin_kind": "non_card", "ai_run_id": "r1", "inv_id": "i1"}, "run", ["run", "r1"]),
    ({"origin_kind": "non_card", "inv_id": "i1"}, "run", ["run", "i1"])])
def test_work_unit_follows_the_origin_of_the_record(record, kind, parts):
    assert record_store.unit_key(record) == (kind, parts)


def test_unknown_origin_has_no_work_unit():
    with pytest.raises(ValueError):
        record_store.unit_key({"origin_kind": "mystery"})


def test_unit_hash_is_the_sha256_of_the_compact_json_array():
    parts = ["qa", "nÃ¤me", 3]

    expected = hashlib.sha256(json.dumps(parts, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()

    assert record_store.unit_key_hash(parts) == expected
    assert record_store.unit_key_hash(parts) != record_store.unit_key_hash(["qa", "nÃ¤me", 4])


def test_create_seq_only_grows_and_respects_the_floors():
    first = record_store.issue_create_seq()
    floor = first + 10_000_000_000
    floored = record_store.issue_create_seq(floor)

    assert floored >= floor and record_store.issue_create_seq() > floored


@pytest.fixture
def unit(store):
    """Three launches and one refused start of one work unit, written in creation order."""
    records = [
        invocation_record(inv_id="u1", create_seq=10, ai_run_id="run-u1", purpose="result_write"),
        invocation_record(inv_id="u2", create_seq=20, ai_run_id="run-u2", purpose="result_review_round"),
        refused_record(inv_id="u-refused", create_seq=25, purpose="result_write_retry"),
        invocation_record(inv_id="u3", create_seq=30, ai_run_id="run-u3", purpose="result_rework",
                          graph_exec_id="exec-1")]
    for record in records:
        assert record_store.write_record(record) is True
    return records[0]["unit_key_hash"]


def test_unit_reads_give_its_first_last_and_largest_records(unit):
    assert record_store.first(unit)["inv_id"] == "u1"
    assert record_store.max_create_seq(unit) == 30
    assert record_store.latest(unit, 30)["inv_id"] == "u-refused"
    assert record_store.latest(unit, 10) is None
    assert record_store.max_create_seq(record_store.unit_key_hash(["none"])) is None


def test_latest_can_skip_refused_starts_and_filter_by_purpose(unit):
    assert record_store.latest(unit, 30, launched_only=True)["inv_id"] == "u2"
    assert record_store.latest(unit, 31, ["result_write", "result_rework"])["inv_id"] == "u3"
    assert record_store.latest(unit, 31, ["instruction_write"]) is None
    assert record_store.latest(unit, 31, []) is None


def test_node_records_are_paged_newest_first(unit):
    newest = record_store.for_node("flow-roles", "node-1", 2)
    page = record_store.page_for_node("flow-roles", "node-1", 2, before_seq=25, before_inv_id="u-refused")

    assert [row["inv_id"] for row in newest] == ["u3", "u-refused"]
    assert [row["inv_id"] for row in page] == ["u2", "u1"]
    assert record_store.page_for_node("flow-roles", "node-1", 5, 10, "u1") == []


def test_records_are_found_by_execution_and_by_graph_run(unit):
    assert [row["inv_id"] for row in record_store.by_exec("exec-1")] == ["u3"]
    assert [row["inv_id"] for row in record_store.for_graph_run("graph-run-1")] == ["u1", "u2", "u-refused", "u3"]
    assert record_store.by_exec("no-exec") == []


def test_a_missing_target_finds_no_record_that_has_none(store):
    no_target = dict.fromkeys(("inv_role", "purpose", "target_group_id", "target_graph_run_id", "target_node_key",
                               "target_attempt_id", "target_stage"))
    for record in (invocation_record(target_node_key=None), invocation_record(target_graph_run_id=None),
                   invocation_record(origin_kind="non_card", **no_target)):
        assert record_store.write_record(record) is True

    for group_id, node_key in (("flow-roles", None), (None, "node-1"), (None, None)):
        assert record_store.for_node(group_id, node_key, 10) == []
        assert record_store.page_for_node(group_id, node_key, 10) == []
    assert record_store.for_graph_run(None) == []


def test_launch_output_is_stored_once_and_read_back(store):
    record_store.write_record(invocation_record(inv_id="u1", ai_run_id="run-u1"))
    output = {"inv_id": "u1", "ai_run_id": "run-u1", "launch_no": 1, "body": "first answer", "stderr_tail": None,
              "stdout_tail": None, "register_errors_json": None, "detail": None,
              "created_at": "2026-01-05T09:00:00.000+00:00"}

    stored = record_store.write_output(output)
    again = record_store.write_output({**output, "body": "second answer"})

    assert (stored, again) == (True, True)
    assert record_store.outputs_for(["u1", "u1", "missing"])["u1"]["body"] == "first answer"
    assert record_store.outputs_for([]) == {}


def test_provider_fingerprint_is_a_keyed_hex_digest_when_a_key_exists(store):
    first = record_store.provider_fingerprint('["cli","custom","x"]')

    assert first is None or re.fullmatch(r"[0-9a-f]{64}", first)
    assert record_store.provider_fingerprint('["cli","custom","x"]') == first
