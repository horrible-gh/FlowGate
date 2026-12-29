"""An AI start whose document is converted (R <-> B) after admission read it and before the Flow's lease is taken.

``worktree_prepare_hold`` stops the start between those two steps, so the conversion always commits in that window.
"""
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

from testkit import seed, wait
from testkit.fakes.flow_graph import ai_starts  # noqa: F401  (fixture)
from testkit.seed import flow_card, flow_graph

START = "/api/v1/ai-invoke/start"
EDIT = {"action_scope": "edit", "continuation_restart_max_attempts": 0}      # one provider call per run


@pytest.fixture
def root(flow, admin_user):
    """A filed requirement root: a conversion copies its body, so the file has to exist."""
    return flow_card.standalone_document(flow, admin_user, title="Requirement", type_code="R")


@pytest.fixture
def child(flow, admin_user, root):
    """A child document of ``root``: the conversion keeps the old root as history (a succession)."""
    return seed.documents.create_document(flow, admin_user, type_code="N", seq=90, triggered_by=root["doc_id"])


@pytest.fixture
def start_across(client, body, root, worktree_prepare_hold):
    """``start_across(step)``: start an AI run on ``root``, run ``step`` once the start has read the document and
    still has no lease, then let the start go on; returns the start's response."""
    def run(step):
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(client.post, START, json=body(doc_ref=root["doc_id"], **EDIT))
            try:
                wait.until(worktree_prepare_hold.reached.is_set, timeout=10,
                           message="the start never reached the worktree step")
                step()
            finally:
                worktree_prepare_hold.release.set()
            return pending.result(timeout=20)
    return run


def convert(client, root):
    response = client.patch(f"/api/v1/documents/{root['doc_id']}/root-type", json={"new_type": "B"})
    assert response.status_code == 200, response.text


def live_root(flow):
    (doc_id,) = flow_card.root_documents(flow)
    return doc_id


def assert_nothing_started(response, flow, root, provider_process):
    from flowgate.ai.invoke.repository import group_ai_leases

    assert response.status_code == 409, response.text
    answer = response.json()
    assert (answer["code"], answer["doc_id"], answer["live_root_doc_id"]) == (
        "root_superseded", root["doc_id"], live_root(flow))
    assert group_ai_leases.get_active(flow["group_id"]) is None
    assert seed.tokens.count_in_project(flow["project_id"]) == 0
    assert provider_process.calls == []


def test_a_root_converted_by_succession_before_the_lease_is_refused(client, flow, root, child, provider,
                                                                    provider_process, start_across):
    response = start_across(lambda: convert(client, root))

    assert_nothing_started(response, flow, root, provider_process)


def test_a_root_whose_row_the_conversion_removed_before_the_lease_is_refused(client, flow, root, provider,
                                                                             provider_process, start_across):
    """A root with no child changes its number: the row the start read is gone."""
    response = start_across(lambda: convert(client, root))

    assert flow_card.document(root["doc_id"]) is None
    assert_nothing_started(response, flow, root, provider_process)


def test_a_start_on_an_already_converted_root_is_refused(client, body, flow, root, child, provider,
                                                         provider_process):
    convert(client, root)

    response = client.post(START, json=body(doc_ref=root["doc_id"], **EDIT))

    assert_nothing_started(response, flow, root, provider_process)


def test_the_live_root_starts_right_after_the_refusal(client, body, flow, root, child, provider, provider_process,
                                                      start_across, finished):
    """The refused start gave the Flow back, so the next one does not meet ``run_in_progress``."""
    assert start_across(lambda: convert(client, root)).status_code == 409

    response = client.post(START, json=body(doc_ref=live_root(flow), **EDIT))

    assert response.status_code == 200, response.text
    finished(response.json()["run_id"])
    assert len(provider_process.calls) == 1


@pytest.fixture
def waiting_execution(client, flow, admin_user, root, child, provider, ai_starts):  # noqa: F811
    """The AI execution the first card of a running Graph asked for; no start has taken it (``ai_starts`` launches
    nothing). ``root`` was converted before the Graph was confirmed: a confirmed Flow refuses a conversion."""
    from flowgate.flow.graph.run.execution import scheduling

    convert(client, root)
    flow_graph.assign_ai_roles(admin_user, provider)
    flow_graph.confirm(flow, admin_user, [flow_graph.root("b", doc_type="B"), flow_graph.card("a")], [("b", "a")])
    (request,) = scheduling.requests(flow_graph.start(flow, admin_user)["run_id"])
    assert request["ai_run_id"] is None
    return request["exec_id"]


def test_a_card_start_on_a_converted_root_gives_its_execution_back(flow, admin_user, root, provider,
                                                                   provider_process, waiting_execution):
    """Refused right after its admission claimed the execution: the claim is released and another start may take it."""
    from flowgate.ai.invoke import service
    from flowgate.ai.invoke.repository import group_ai_leases
    from flowgate.flow.graph.run.execution import scheduling, store as ledger

    tokens = seed.tokens.count_in_project(flow["project_id"])

    with pytest.raises(HTTPException) as refused:
        service.start_run(
            project_id=flow["project_id"], module=flow.get("module") or "none", group_id=flow["group_id"],
            doc_ref=root["doc_id"], action_scope="edit", mode="single", continuation_target_seq=None,
            continuation_review_mode=False, continuation_instruction_mode=None, continuation_locale=None,
            issued_to=admin_user["user_id"], api_base_url="http://testserver", provider_id=provider["id"],
            mention_builder=lambda token, scratch: "Write the report.", graph_exec_id=waiting_execution)

    detail = refused.value.detail
    assert (refused.value.status_code, detail["code"], detail["doc_id"], detail["live_root_doc_id"]) == (
        409, "root_superseded", root["doc_id"], live_root(flow))
    execution = ledger.get(waiting_execution)
    assert (execution["status"], execution["ai_run_id"], execution["lease_token"]) == ("requested", None, None)
    assert not scheduling.starting(waiting_execution)
    assert group_ai_leases.get_active(flow["group_id"]) is None
    assert seed.tokens.count_in_project(flow["project_id"]) == tokens and provider_process.calls == []
    assert scheduling.admit(waiting_execution, "aiv_next_start", flow["group_id"]) == execution["attempt_id"]


def test_a_root_only_replaced_on_its_card_still_starts(flow, root, child, provider, provider_process, start_across,
                                                       finished):
    """``superseded_by`` without the conversion mark is a card document replacement, not a converted root."""
    from flowgate.workspace.document.repository import documents

    response = start_across(lambda: documents.update(root["doc_id"], {"superseded_by": child["doc_id"]}))

    assert response.status_code == 200, response.text
    finished(response.json()["run_id"])
    assert len(provider_process.calls) == 1
