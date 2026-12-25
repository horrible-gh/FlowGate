"""A card's AI changes its Flow only while its Graph execution is its own (``mutation_policy``)."""
import pytest

from flowgate.ai.invoke import service as ai_invoke_service
from flowgate.flow.graph.run.execution import store as ledger
from flowgate.workspace.document.core import mutation_policy


def test_the_ai_of_an_execution_taken_from_it_may_not_change_the_flow(card_ai):
    flow_id, ai_run_id = card_ai["flow"]["group_id"], card_ai["ai_run_id"]
    worker = mutation_policy.MutationPrincipal(kind="worker", group_id=flow_id, run_id=ai_run_id)
    assert mutation_policy.assert_group_mutation_allowed(flow_id, worker, "document.edit") is None

    run = ai_invoke_service.get_run_record(ai_run_id)
    ledger.end(run["graph_exec_id"], run["graph_lease_token"])

    with pytest.raises(mutation_policy.MutationPolicyError) as refused:
        mutation_policy.assert_group_mutation_allowed(flow_id, worker, "document.edit")
    assert refused.value.status_code == 403
    error = refused.value.error
    assert (error["code"], error["group_id"], error["run_id"], error["operation"]) == (
        "GRAPH_EXECUTION_LEASE_LOST", flow_id, ai_run_id, "document.edit")
