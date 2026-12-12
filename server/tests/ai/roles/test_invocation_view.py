"""The invocation list of a card: query parsing, keyset paging and the fields shown for each launch."""
import pytest

from flowgate.ai.roles import invocation_view, record_store
from testkit.seed.ai_roles import ended, invocation_record, refused_record

FLOW, NODE = "flow-roles", "node-1"


def store_all(*records):
    for record in records:
        assert record_store.write_record(record) is True


def listed(**kwargs):
    return invocation_view.payload(FLOW, NODE, **kwargs)


@pytest.mark.parametrize("params,expected", [
    ({}, {"limit": 50, "before_seq": None, "before_inv_id": None}),
    ({"limit": "5", "before_seq": "7", "before_inv_id": "inv-x"}, {"limit": 5, "before_seq": 7, "before_inv_id": "inv-x"}),
    ({"limit": "200"}, {"limit": 200, "before_seq": None, "before_inv_id": None})])
def test_query_values_are_read_with_their_defaults(params, expected):
    values, errors = invocation_view.query(params)

    assert errors == [] and values == expected


@pytest.mark.parametrize("params,errors", [
    ({"foo": "1"}, [{"field": "query.foo", "reason": "unknown_field"}]),
    ({"limit": "abc"}, [{"field": "query.limit", "reason": "not_an_integer"}]),
    ({"limit": "0"}, [{"field": "query.limit", "reason": "out_of_range"}]),
    ({"limit": "201"}, [{"field": "query.limit", "reason": "out_of_range"}]),
    ({"before_seq": "-3", "before_inv_id": "x"}, [{"field": "query.before_seq", "reason": "out_of_range"}]),
    ({"before_seq": "3"}, [{"field": "query.before_inv_id", "reason": "required"}]),
    ({"before_inv_id": "x"}, [{"field": "query.before_seq", "reason": "required"}])])
def test_every_query_problem_is_reported(params, errors):
    assert invocation_view.query(params)[1] == errors


def test_card_without_records_lists_nothing(store):
    assert listed() == {"flow_id": FLOW, "node_key": NODE, "available": True, "invocations": [], "next_cursor": None}


def test_records_are_paged_newest_first_with_a_cursor_to_the_rest(store):
    store_all(*(invocation_record(inv_id=f"v{n}", create_seq=n, ai_run_id=f"run-v{n}") for n in (1, 2, 3)))

    first = listed(limit=2)
    second = listed(limit=2, **first["next_cursor"])

    assert [item["inv_id"] for item in first["invocations"]] == ["v3", "v2"]
    assert first["next_cursor"] == {"before_seq": 2, "before_inv_id": "v2"}
    assert [item["inv_id"] for item in second["invocations"]] == ["v1"] and second["next_cursor"] is None


def test_launch_is_shown_with_its_allowlisted_fields_and_no_provider_when_none_was_called(store):
    record = ended(invocation_record())
    store_all(record)

    item = listed()["invocations"][0]

    assert item["role"] == "execution" and item["purpose"] == "result_write" and item["result"] == "succeeded"
    assert item["target"] == {"flow_id": FLOW, "graph_run_id": "graph-run-1", "node_key": NODE,
                              "attempt_id": "attempt-1", "stage": "result", "seq": None, "doc_id": None,
                              "doc_revision_no": None}
    assert item["assignment_ref"] is None and item["qa"] is None and item["actual_ai"] is None
    assert item["provider_match"] == "not_called"
    assert item["confirmed_model"] == {"state": "unverifiable", "values": [], "truncated": False, "coverage": None,
                                       "calls": None, "bad_lines": None, "reason": "custom_command"}
    assert item["compare"] == {"status": "not_called", "mismatch_found": False, "reconciled": False}
    assert item["link"] == {"kind": "root", "prev_inv_id": None, "recorded_prev_inv_id": None}
    assert item["chain_root_id"] == record["inv_id"] and item["model_call_failure"] is None


@pytest.mark.parametrize("requested,match", [("aip_x", "same"), ("aip_y", "different")])
def test_requested_and_actual_ai_are_compared(store, requested, match):
    store_all(invocation_record(requested_ai_id=requested, actual_ai_id="aip_x", actual_ai_name="AI X",
                                provider_exec_type="cli", provider_kind="custom"))

    item = listed()["invocations"][0]

    assert item["provider_match"] == match and item["actual_ai"] == {"id": "aip_x", "name": "AI X"}
    assert item["provider_config"] == {"exec_type": "cli", "kind": "custom", "shell_kind": None,
                                       "config_state": "unknown"}


def test_provider_config_of_a_record_whose_ai_is_gone_is_provider_missing(store):
    store_all(invocation_record(actual_ai_id="aip_gone", provider_exec_type="cli", provider_fingerprint="a" * 64))

    assert listed()["invocations"][0]["provider_config"]["config_state"] == "provider_missing"


def test_assigned_and_question_launches_show_their_references(store):
    store_all(
        invocation_record(inv_id="assigned", create_seq=1, ai_run_id="run-a", origin_kind="card_assigned",
                          target_stage="result", target_seq=0),
        invocation_record(inv_id="question", create_seq=2, ai_run_id="run-q", origin_kind="card_qa",
                          inv_role="qa_response", purpose="qa_response", qa_item_id="item-1",
                          qa_question_id="q-1", qa_card_class="qa_new"))

    items = {item["inv_id"]: item for item in listed()["invocations"]}

    assert items["assigned"]["assignment_ref"] == {"attempt_id": "attempt-1", "stage": "result", "seq": 0}
    assert items["question"]["qa"] == {"item_id": "item-1", "question_id": "q-1", "asker_ai_run_id": None,
                                       "asker_inv_id": None, "card_class": "qa_new"}
    assert items["question"]["assignment_ref"] is None


def test_failed_model_call_is_shown_with_its_call_and_turn(store):
    store_all(ended(invocation_record(), "call_failed", model_call_failure_kind="model_http_error",
                    model_call_no=1, model_turn_no=2, model_http_status=500))

    assert listed()["invocations"][0]["model_call_failure"] == {
        "kind": "model_http_error", "call_no": 1, "turn_no": 2, "http_status": 500}


def test_previous_call_skips_a_start_that_was_refused_at_admission(store):
    launched = invocation_record(inv_id="first", create_seq=1, ai_run_id="run-1")
    refused = refused_record(inv_id="refused", create_seq=2, purpose="result_write_retry")
    retry = invocation_record(inv_id="retry", create_seq=3, ai_run_id="run-3", purpose="result_write_retry",
                              link_kind="stage_retry", prev_inv_id="refused")
    store_all(launched, refused, retry)

    item = listed()["invocations"][0]

    assert item["inv_id"] == "retry"
    assert item["link"] == {"kind": "stage_retry", "prev_inv_id": "first", "recorded_prev_inv_id": "refused"}
    assert item["chain_root_id"] == "first"
