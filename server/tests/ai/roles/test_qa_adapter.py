"""The automatic question responder's adapter: which role asked, who answers, and where the answer is traced to."""
import pytest

from flowgate.ai.roles import qa_adapter
from testkit.seed import ai_roles as roles_seed

NODE = {"node_key": "node-1"}


def record(inv_role, launch_no, **fields):
    return roles_seed.invocation_record(inv_role=inv_role, launch_no=launch_no, **fields)


@pytest.mark.parametrize("run,asked_by_instruction,expected", [
    ({"invocations": [record("execution", 1), record("review", 3), record("instruction", 2)]}, False, "review"),
    ({"invocations": [record("execution", 1)]}, True, "execution"),
    ({"invocation_origin": {"role": "review"}}, False, "review"),
    ({"invocation_origin": {"role": "qa_response"}}, False, "execution"),
    ({"document_review_loop": True, "hop_kind": "review"}, False, "review"),
    ({"document_review_loop": True, "hop_kind": "revise"}, True, "execution"),
    ({}, True, "instruction"),
    ({}, False, "execution")])
def test_asking_role_follows_the_latest_launch_then_the_origin_then_the_loop_then_the_asker(
        run, asked_by_instruction, expected):
    assert qa_adapter.asking_role(run, asked_by_instruction) == expected


def test_asking_role_reads_the_journal_of_a_run_that_carries_no_records(store):
    from flowgate.ai.roles import record_store

    record_store.write_record(record("instruction", 1, ai_run_id="run-q", inv_id="q-1"))
    record_store.write_record(record("review", 2, ai_run_id="run-q", inv_id="q-2"))

    assert qa_adapter.asking_role({"run_id": "run-q"}) == "review"


def test_card_with_roles_answers_nobody_when_the_asker_is_unknown(flow, admin_user, provider):
    roles_seed.account_roles(admin_user, review=provider["id"])
    node = roles_seed.cards(flow, admin_user)[0]

    result = qa_adapter.candidates(flow["group_id"], node, None)

    assert result == ([], "asker_unknown", True, "qa_new")
    assert qa_adapter.choose(flow["group_id"], node, None) == (None, "default", "asker_unknown", True, "qa_new")


def test_unreadable_card_settings_pick_nobody(store, roles_unreadable):
    picks, reason, tail, card_class = qa_adapter.candidates("no-flow", {"node_key": "n", "node_type": "custom"}, "aip_x")

    assert picks == [] and tail is False and reason == "card_settings_unreadable" and card_class is None


def test_legacy_card_without_another_enabled_ai_has_no_independent_responder(store):
    result = qa_adapter.candidates("no-flow", {"node_key": "n", "node_type": "custom"}, "aip_x")

    assert result == ([], "no_independent_responder", True, "qa_legacy")


# ââ origin âââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

def item(**fields):
    return {"id": "item-1", "question_id": "q-1", "asker_ai_run_id": "run-a", "asker_actual_provider_id": "aip_x",
            "anchor_doc_id": "doc-1", **fields}


def origin_of(run, source="card_review_role", card_class="qa_new", **item_fields):
    return qa_adapter.origin("flow-roles", NODE, item(**item_fields), run, source, card_class, "aip_y")


def test_origin_traces_the_answer_to_the_launch_that_asked(store):
    asking = record("execution", 1, ai_run_id="run-a", actual_ai_id="aip_x", inv_id="a-1",
                    origin_kind="card_assigned", target_doc_id="doc-1", target_doc_revision_no=4)
    later = record("execution", 2, ai_run_id="run-a", actual_ai_id="aip_x", inv_id="a-2",
                   origin_kind="card_assigned", target_doc_id="doc-1", target_doc_revision_no=5)

    origin = origin_of({"run_id": "run-a", "invocations": [asking, later]})

    assert origin["target_unresolved_reason"] is None
    assert origin["qa"] == {"item_id": "item-1", "question_id": "q-1", "asker_ai_run_id": "run-a",
                            "asker_inv_id": "a-2", "card_class": "qa_new"}
    assert (origin["target"]["graph_run_id"], origin["target"]["attempt_id"], origin["target"]["stage"]) == (
        "graph-run-1", "attempt-1", "result")
    assert (origin["target"]["doc_id"], origin["target"]["doc_revision_no"]) == ("doc-1", 5)
    assert (origin["origin_kind"], origin["purpose"], origin["requested_ai_id"], origin["role_source"]) == (
        "card_qa", "qa_response", "aip_y", "card_review_role")


def test_origin_prefers_the_launches_of_the_provider_that_asked(store):
    other = record("execution", 2, ai_run_id="run-a", actual_ai_id="aip_other", inv_id="a-other")
    asking = record("execution", 1, ai_run_id="run-a", actual_ai_id="aip_x", inv_id="a-own")

    origin = origin_of({"run_id": "run-a", "invocations": [asking, other]})

    assert origin["qa"]["asker_inv_id"] == "a-own"


def test_origin_reads_the_journal_when_the_asker_is_another_run(flow, store):
    from flowgate.ai.roles import record_store

    record_store.write_record(record("execution", 1, ai_run_id="run-a", actual_ai_id="aip_x", inv_id="a-db"))

    origin = origin_of({"run_id": "run-other"})

    assert origin["target_unresolved_reason"] is None and origin["qa"]["asker_inv_id"] == "a-db"


def test_origin_with_a_default_answerer_names_the_default_chain(store):
    assert origin_of({"run_id": "run-a"}, source="default")["role_source"] == "default_chain"


def test_origin_without_a_launch_of_the_asker_says_the_record_is_missing(store):
    origin = origin_of({"run_id": "run-a", "invocations": []})

    assert origin["target_unresolved_reason"] == "asker_record_missing"
    assert origin["qa"]["asker_inv_id"] is None and origin["target"]["graph_run_id"] is None


def test_origin_of_a_launch_for_another_card_is_a_target_mismatch(store):
    asking = record("execution", 1, ai_run_id="run-a", actual_ai_id="aip_x", target_node_key="node-2",
                    origin_kind="card_assigned")

    origin = origin_of({"run_id": "run-a", "invocations": [asking]})

    assert origin["target_unresolved_reason"] == "asker_target_mismatch" and origin["qa"]["asker_inv_id"] is None


def test_origin_ignores_launches_that_are_not_card_work(store):
    from flowgate.ai.roles import record_store  # noqa: F401

    qa_launch = record("execution", 1, ai_run_id="run-a", actual_ai_id="aip_x", origin_kind="card_qa",
                       target_group_id="flow-roles")

    origin = origin_of({"run_id": "run-a", "invocations": [qa_launch]})

    assert origin["target_unresolved_reason"] == "asker_record_missing"
