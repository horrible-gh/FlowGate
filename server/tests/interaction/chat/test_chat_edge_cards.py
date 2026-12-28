"""The level high on the card runs of a chat: a work card starts only behind the cards of every missing step."""
import pytest

from flowgate.interaction.chat.repository import chat_edge_calls
from testkit.seed import chat_edge, flow_graph, flow_workflow

CODE = "chat_edge_step_missing"


@pytest.fixture
def high(admin_user):
    """Named before ``worker_client``, whose call keeps the level it starts with."""
    chat_edge.pick(admin_user, "high")


@pytest.fixture
def root_doc(worktree_flow, admin_user):
    """The Flow's requirement with a written body."""
    return flow_workflow.filed_document(worktree_flow, admin_user, type_code="R")


@pytest.fixture
def flows(flow_id):
    return f"/api/v2/chat/flows/{flow_id}"


def place(worker, flows, *types, **scope) -> list[str]:
    response = worker.post(f"{flows}/cards", json={
        "cards": [{"label": f"Card {kind}", "doc_type": kind} for kind in types], "layout": {"direction": "horizontal"},
        **scope})
    assert response.status_code == 201, response.text
    return [card["node_key"] for card in response.json()["cards"]]


def at_work(flow_id) -> str:
    """The Flow's run goes on, also when its first card waits for a person; its id."""
    from flowgate.flow.graph.store import run_store

    run = run_store.current_run(flow_id)
    if run["status"] == run_store.IDLE:
        run_store.set_run_status(run["run_id"], run_store.IDLE, run_store.RUNNING)
    return run["run_id"]


def refusal_of(response) -> tuple:
    error = response.json()["error"]
    return response.status_code, error["code"], error["params"].get("missing_steps"), error["params"].get("node_keys")


def test_a_work_card_alone_is_placed_but_not_started(high, worker_client, edit_run, flows, flow_id, root_doc):
    from flowgate.flow.graph.store import definition_store

    [work] = place(worker_client, flows, "T")

    refused = worker_client.post(f"{flows}/runs", json={"allow_instruction_ai": True})

    assert refusal_of(refused) == (409, CODE, ["investigation", "design"], [work])
    assert definition_store.latest_revision_no(flow_id) is None
    assert chat_edge_calls.get(edit_run.record["token_id"])["blocked_action"] == "card_run"


def test_a_work_card_behind_the_missing_steps_runs_and_nothing_brings_it_forward(high, worker_client, flows, flow_id,
                                                                                root_doc):
    investigation, design, work = place(worker_client, flows, "N", "D", "T")

    started = worker_client.post(f"{flows}/runs", json={"allow_instruction_ai": True})
    at_work(flow_id)        # a discard then opens what is below
    retried = worker_client.post(f"{flows}/nodes/{work}/retry", json={})
    restarted = worker_client.post(f"{flows}/restart", json={})
    discarded = worker_client.post(f"{flows}/nodes/{investigation}/discard", json={})
    deleted = worker_client.request("DELETE", f"{flows}/nodes/{design}", json={})
    last = worker_client.post(f"{flows}/nodes/{work}/discard", json={})

    assert started.status_code == 201, started.text
    for refused in (retried, discarded, deleted):
        assert refusal_of(refused) == (409, CODE, ["investigation", "design"], [work]), refused.text
    assert (restarted.status_code, restarted.json()["error"]["code"]) == (422, "invalid_request"), restarted.text
    assert last.status_code == 200, last.text


def test_starting_again_a_flow_whose_work_card_has_no_step_before_it_is_refused(
        high, worker_client, edit_run, worktree_flow, admin_user, flows, flow_id, root_doc):
    from flowgate.flow.graph.store import run_store

    [work] = place(worker_client, flows, "T")
    flow_graph.confirm_stored(worktree_flow, admin_user)
    run_id = flow_graph.start(worktree_flow, admin_user)["run_id"]      # by a person, whom no level stops

    refused = worker_client.post(f"{flows}/restart", json={})

    assert refusal_of(refused) == (409, CODE, ["investigation", "design"], [work]), refused.text
    assert run_store.current_run(flow_id)["run_id"] == run_id
    assert chat_edge_calls.get(edit_run.record["token_id"])["blocked_action"] == "card_run"


def test_taking_back_the_discard_of_a_work_card_that_misses_a_step_is_refused(
        high, worker_client, worktree_flow, admin_user, flows, flow_id, root_doc):
    from flowgate.flow.graph.run import discard

    _, work, _ = place(worker_client, flows, "N", "T", "N")
    flow_graph.confirm_stored(worktree_flow, admin_user)
    flow_graph.start(worktree_flow, admin_user)
    at_work(flow_id)

    discarded = worker_client.post(f"{flows}/nodes/{work}/discard", json={})
    at_work(flow_id)
    taken_back = worker_client.request("DELETE", f"{flows}/nodes/{work}/discard", json={})

    assert discarded.status_code == 200, discarded.text
    assert refusal_of(taken_back) == (409, CODE, ["investigation", "design"], [work]), taken_back.text
    assert work in discard.discarded(flow_id)


@pytest.mark.parametrize("types", [("T",), ("N", "D", "T")], ids=["alone", "behind-the-steps"])
def test_a_subflow_with_a_work_card_runs_only_with_the_missing_steps_inside(
        high, worker_client, worktree_flow, admin_user, flows, flow_id, root_doc, types):
    from flowgate.flow.graph.store import definition_store

    keys = flow_graph.drawn(worktree_flow, admin_user, ["r s b"])
    *_, work = place(worker_client, flows, *types, subflow=keys["s"])

    response = worker_client.post(f"{flows}/runs", json={"allow_instruction_ai": True, "subflow": keys["s"]})

    if types == ("T",):
        assert refusal_of(response) == (409, CODE, ["investigation", "design"], [work]), response.text
        assert definition_store.latest_revision_no(flow_id) is None
    else:
        assert response.status_code == 201, response.text


def test_an_investigation_card_alone_runs(high, worker_client, flows, root_doc):
    place(worker_client, flows, "N")

    started = worker_client.post(f"{flows}/runs", json={"allow_instruction_ai": True})

    assert started.status_code == 201, started.text


def test_an_answered_question_wakes_the_run_without_opening_the_next_card(flow, admin_user, storage_root):
    from flowgate.flow.card.settings.runtime import question_reads
    from flowgate.flow.graph.store import run_store

    keys = flow_graph.working_line(flow, admin_user, 2)["keys"]
    flow_graph.start(flow, admin_user)
    run = run_store.current_run(flow["group_id"])
    before = {row["node_key"]: row["status"] for row in run_store.node_runs(run["run_id"])}
    assert run_store.set_run_status(run["run_id"], run_store.RUNNING, run_store.IDLE, "waiting") == 1

    assert question_reads.wake_graph_run(flow["group_id"]) is True

    after = {row["node_key"]: row["status"] for row in run_store.node_runs(run["run_id"])}
    assert after == before and before[keys["b"]] == "pending"
    assert run_store.current_run(flow["group_id"])["status"] == run_store.RUNNING
