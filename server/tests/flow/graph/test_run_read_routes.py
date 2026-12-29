"""Read routes of runs: ``GET /flows/{flow_id}/runs`` (page of the Flow's runs), ``GET /runs/{run_id}``,
``GET /runs/{run_id}/command-result``, ``GET /flows/{flow_id}/runs/revision-adoption`` (the pre-confirm assessment) and
``GET /flows/{flow_id}/nodes/{node_key}/ai-invocations``."""
import pytest

from flowgate.flow.card.settings import repository as card_settings
from flowgate.flow.card.settings.runtime import run_reads
from flowgate.flow.graph.engine.run import service_read
from flowgate.flow.graph.store import definition_store, run_store
from testkit import questions, seed
from testkit.seed import flow_card_review, flow_graph, interaction_chat, question_attempts as attempts
from testkit.seed.graph_test_cards import graph_cards  # noqa: F401 (fixture)


@pytest.fixture
def line(flow, admin_user, held_ai):
    return flow_graph.working_line(flow, admin_user, 2)


def runs_path(flow):
    return f"/api/v1/flows/{flow['group_id']}/runs"


def test_run_list_of_a_flow_without_runs_is_empty(client, flow):
    response = client.get(runs_path(flow))

    assert response.status_code == 200, response.json()
    body = response.json()
    assert (body["total"], body["items"], body["limit"], body["offset"]) == (0, [], 20, 0)


def test_run_list_pages_the_flow_runs(client, flow, admin_user, line):
    run = flow_graph.start(flow, admin_user)

    first = client.get(runs_path(flow), params={"limit": 1})
    beyond = client.get(runs_path(flow), params={"limit": 1, "offset": 1})

    assert first.status_code == 200, first.json()
    assert first.json()["total"] == 1
    assert [item["run_id"] for item in first.json()["items"]] == [run["run_id"]]
    assert beyond.json()["items"] == [] and beyond.json()["offset"] == 1


@pytest.mark.parametrize("params, field", [
    ({"limit": "0"}, "limit"),
    ({"limit": "101"}, "limit"),
    ({"limit": "x"}, "limit"),
    ({"offset": "-1"}, "offset"),
])
def test_run_list_with_an_invalid_page_is_refused(client, flow, params, field):
    response = client.get(runs_path(flow), params=params)

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert [item["field"] for item in error["params"]["errors"]] == [field]


def test_run_list_is_refused_without_credentials_permission_or_flow(api_client, client, flow, outsider):
    assert api_client().get(runs_path(flow)).status_code == 401
    assert api_client(outsider).get(runs_path(flow)).status_code == 403
    assert client.get(f"/api/v1/flows/{flow['group_id']}x/runs").status_code == 404


def test_run_read_answers_the_run_with_its_cards(client, flow, admin_user, line):
    run = flow_graph.start(flow, admin_user)

    response = client.get(f"/api/v1/runs/{run['run_id']}")

    assert response.status_code == 200, response.json()
    body = response.json()["run"]
    assert body["run_id"] == run["run_id"] and body["status"] == "running"
    assert {node["node_key"] for node in body["node_runs"]} == set(line["keys"].values())
    assert body["open_node_keys"] == [line["keys"]["a"]]


def raised_questions(client, run_id):
    """``{node_key: raised_questions}`` of the run read's cards."""
    response = client.get(f"/api/v1/runs/{run_id}")
    assert response.status_code == 200, response.json()
    return {node["node_key"]: node["raised_questions"] for node in response.json()["run"]["node_runs"]}


def test_run_read_tells_the_questions_a_card_ai_asked_on_another_document(client, card_ai, admin_user):
    root = card_ai["root_doc_id"]
    (item_id,) = flow_graph.ai_question(root, admin_user, card_ai["ai_run_id"])
    asked = [{"item_id": item_id, "doc_id": root, "doc_type": "R"}]

    before = raised_questions(client, card_ai["run_id"])
    answered = client.post(f"/api/v1/q/{root}/items/{item_id}/answers", json={"body": "Port 9100."})
    after = raised_questions(client, card_ai["run_id"])

    assert answered.status_code == 200, answered.json()
    assert before.pop(card_ai["key"]) == asked and set(map(tuple, before.values())) <= {()}
    assert after[card_ai["key"]] == asked


def test_run_read_leaves_out_the_questions_no_ai_of_the_card_asked(client, card_ai, admin_user):
    root = card_ai["root_doc_id"]
    questions.ask({"doc_id": root}, admin_user, "Is this in scope?")
    flow_graph.ai_question(root, admin_user, "aiv_another_run")

    assert raised_questions(client, card_ai["run_id"])[card_ai["key"]] == []


def test_run_read_keeps_the_questions_of_the_earlier_attempts_of_a_card(client, graph_cards, admin_user):  # noqa: F811
    cards = graph_cards
    key, run_id = cards.keys["next"], cards.run_id
    root = seed.documents.create_document(cards.flow, admin_user, type_code="N")
    report = seed.documents.create_document(cards.flow, admin_user, type_code="N")
    earlier = attempts.earlier_run(cards)
    attempts.opened(cards, "next", "att_0", ai_run_id="aiv_0", run_id=earlier)
    attempts.invalidated(cards, "att_0", "stage_reopen")
    attempts.opened(cards, "next", "att_1", ai_run_id="aiv_1")
    attempts.wrote(cards, "next", "att_1", report)
    (oldest,) = flow_graph.ai_question(root["doc_id"], admin_user, "aiv_0")
    (old,) = flow_graph.ai_question(root["doc_id"], admin_user, "aiv_1")
    (on_report,) = questions.ask(report, admin_user, "Is the table complete?")
    questions.ask(root, admin_user, "Who reads this?")

    attempts.invalidated(cards, "att_1", "user_stop")
    attempts.opened(cards, "next", "att_2", ai_run_id="aiv_2")
    raised = raised_questions(client, run_id)

    assert [(item["item_id"], item["doc_id"], item["doc_type"]) for item in raised.pop(key)] == [
        (oldest, root["doc_id"], "N"), (old, root["doc_id"], "N"), (on_report, report["doc_id"], "N")]
    assert set(map(tuple, raised.values())) <= {()}
    # The card does not wait for them: only the runs of its present attempt are asked for that.
    assert run_store.ai_runs_of_node(run_id, key) == ["aiv_2"]
    assert key not in service_read.question_nodes(run_id, cards.flow_id)


def test_a_card_waits_for_no_question_that_ended_with_its_earlier_attempt(client, graph_cards, admin_user):  # noqa: F811
    cards, key = graph_cards, graph_cards.keys["next"]
    doc_id = interaction_chat.write_instruction(cards.flow, key)["doc_id"]
    flow_card_review.judged_by_node({"run_id": cards.run_id, "node_key": key}, "instruction_review", doc_id)

    def ask(ai_run_id):
        questions.fail(flow_graph.ai_question(doc_id, admin_user, ai_run_id)[0], "no_independent_responder")

    def waits():
        nodes = client.get(f"/api/v1/runs/{cards.run_id}").json()["run"]["node_runs"]
        node = next(node for node in nodes if node["node_key"] == key)
        return node["question"], [wait["seq"] for wait in node["question_wait"]], node["question_state"]

    attempts.opened(cards, "next", "att_1", ai_run_id="aiv_1")
    ask("aiv_1")
    attempts.invalidated(cards, "att_1", "user_stop")
    assert waits() == (True, [1], "awaiting_human")                   # stopped only: still to be answered

    attempts.opened(cards, "next", "att_2", ai_run_id="aiv_2")
    assert waits() == (False, [], None)
    ask("aiv_2")
    assert waits() == (True, [2], "awaiting_human")


def test_run_read_is_refused_without_credentials_permission_or_run(api_client, client, flow, outsider, admin_user,
                                                                   line):
    run = flow_graph.start(flow, admin_user)

    assert api_client().get(f"/api/v1/runs/{run['run_id']}").status_code == 401
    assert api_client(outsider).get(f"/api/v1/runs/{run['run_id']}").status_code == 403
    assert client.get(f"/api/v1/runs/{run['run_id']}x").status_code == 404


def test_run_read_with_a_malformed_canvas_client_id_is_refused(client, flow, admin_user, line):
    run = flow_graph.start(flow, admin_user)

    response = client.get(f"/api/v1/runs/{run['run_id']}", headers={"x-canvas-client-id": "a/b"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_command_result_answers_the_latest_command_of_the_run(client, flow, admin_user, line):
    run = flow_graph.start(flow, admin_user, mode="full")

    response = client.get(f"/api/v1/runs/{run['run_id']}/command-result")

    assert response.status_code == 200, response.json()
    result = response.json()["command_result"]
    assert result["run_id"] == run["run_id"]
    assert result["command_seq"] >= 1


def test_command_result_of_a_command_the_run_never_had_is_not_found(client, flow, admin_user, line):
    run = flow_graph.start(flow, admin_user)

    response = client.get(f"/api/v1/runs/{run['run_id']}/command-result", params={"command_seq": "99999"})

    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "command_not_found" and error["params"]["command_seq"] == 99999


def command_result(client, run_id):
    response = client.get(f"/api/v1/runs/{run_id}/command-result")
    assert response.status_code == 200, response.json()
    return response.json()["command_result"]


def outcomes(result, keys):
    """``{alias: outcome}`` of the cards of ``keys`` the command touched."""
    alias_of = {key: alias for alias, key in keys.items()}
    return {alias_of[node["node_key"]]: node["outcome"] for node in result["nodes"]}


def discard(client, flow, key, method="post"):
    response = getattr(client, method)(f"/api/v1/flows/{flow['group_id']}/nodes/{key}/discard")
    assert response.status_code == 200 and response.json()["changed"] is True, response.json()


@pytest.fixture
def failed_cards(flow, admin_user, ai_starts):
    """``(run_id, keys)``: a run whose two AI cards ``a`` and ``b`` both failed to start."""
    flow_graph.assign_ai_roles(admin_user, seed.providers.register_provider())
    seed.documents.create_document(flow, admin_user, type_code="R", title="Requirement")
    keys = flow_graph.confirm(flow, admin_user, [flow_graph.root("r"), flow_graph.card("a"), flow_graph.card("b")],
                              [("r", "a"), ("r", "b")])["keys"]
    ai_starts.fail_next().fail_next()
    return flow_graph.start(flow, admin_user, mode="full")["run_id"], keys


def test_command_result_counts_only_the_failed_card_that_is_not_discarded(client, flow, failed_cards):
    run_id, keys = failed_cards
    before = command_result(client, run_id)

    discard(client, flow, keys["a"])
    one_left = command_result(client, run_id)
    discard(client, flow, keys["b"])
    none_left = command_result(client, run_id)

    assert outcomes(before, keys) == {"a": "failed", "b": "failed"} and before["counts"]["failed"] == 2
    assert outcomes(one_left, keys) == {"a": "discarded", "b": "failed"}
    assert one_left["counts"] == {"done": 0, "failed": 1, "waiting": 0}
    assert one_left["state"] == "failed" and one_left["failure"]["node_key"] == keys["b"]
    assert outcomes(none_left, keys) == {"a": "discarded", "b": "discarded"}
    assert none_left["counts"] == {"done": 0, "failed": 0, "waiting": 0}
    assert none_left["state"] != "failed" and none_left["failure"] is None
    told = [message for message in before["messages"] if message["error"]]
    assert told and all(message in none_left["messages"] for message in told)


def test_command_result_counts_a_card_again_once_its_discard_is_taken_back(client, flow, failed_cards):
    run_id, keys = failed_cards
    discard(client, flow, keys["a"])
    gone = command_result(client, run_id)

    discard(client, flow, keys["a"], "delete")
    back = command_result(client, run_id)

    assert outcomes(gone, keys)["a"] == "discarded"
    assert outcomes(back, keys)["a"] == "failed" and back["counts"]["failed"] == 2


def test_command_result_keeps_a_card_done_before_its_discard(client, flow, admin_user):
    keys = flow_graph.confirm(flow, admin_user, [flow_graph.root("r"), flow_graph.gate("a"), flow_graph.gate("b")],
                              [("r", "a"), ("a", "b")])["keys"]
    for alias in ("a", "b"):
        for field, value in (("auto_approve", False), ("merge_mode", "hold")):
            card_settings.put(flow["group_id"], keys[alias], field, value, admin_user["user_id"])
    run_id = flow_graph.start(flow, admin_user, mode="full")["run_id"]
    if flow_graph.node_states(run_id)[keys["a"]] != "open":
        flow_graph.start(flow, admin_user, mode="full")
    confirmed = client.post(f"/api/v1/runs/{run_id}/nodes/{keys['a']}/gate-decision",
                            json={"decision": "confirm", "request_id": "confirm-a"})
    assert confirmed.status_code == 200, confirmed.text

    for alias in ("a", "b"):
        card_settings.put(flow["group_id"], keys[alias], "discarded", True, admin_user["user_id"])
    result = command_result(client, run_id)

    assert outcomes(result, keys)["a"] == "done" and outcomes(result, keys).get("b", "discarded") == "discarded"
    assert result["counts"] == {"done": 1, "failed": 0, "waiting": 0}


def test_command_result_does_not_count_the_ai_a_discard_stopped_as_a_failure(client, flow, admin_user):
    keys = flow_graph.working_line(flow, admin_user, 1)["keys"]
    run_id = flow_graph.start(flow, admin_user, mode="full")["run_id"]
    execution = flow_graph.running_execution(run_id, keys["a"])

    discard(client, flow, keys["a"])
    flow_graph.end_execution(execution)
    run_reads.settle_graph_run(flow["group_id"])
    result = command_result(client, run_id)

    assert flow_graph.run_row(run_id)["status"] == "idle"
    assert outcomes(result, keys) == {"a": "discarded"}, result["failures"]
    assert (result["counts"]["failed"], result["failure"]) == (0, None) and result["state"] != "failed"


@pytest.mark.parametrize("command_seq", ["0", "x", "-3"])
def test_command_result_with_a_seq_that_is_not_positive_is_refused(client, flow, admin_user, line, command_seq):
    run = flow_graph.start(flow, admin_user)

    response = client.get(f"/api/v1/runs/{run['run_id']}/command-result", params={"command_seq": command_seq})

    assert response.status_code == 422
    assert response.json()["error"]["params"]["errors"] == [{"field": "command_seq", "reason": "not_positive_integer"}]


def test_command_result_is_refused_without_credentials_or_permission(api_client, flow, outsider, admin_user, line):
    run = flow_graph.start(flow, admin_user)
    path = f"/api/v1/runs/{run['run_id']}/command-result"

    assert api_client().get(path).status_code == 401
    assert api_client(outsider).get(path).status_code == 403


def test_revision_adoption_without_a_run_is_adoptable(client, flow, admin_user):
    flow_graph.linear(flow, admin_user, 1)

    response = client.get(f"{runs_path(flow)}/revision-adoption")

    assert response.status_code == 200, response.json()
    assert response.json()["adoptable"] is True and response.json()["target"] is None


def test_revision_adoption_while_the_run_is_running_tells_the_refusal(client, flow, admin_user, line):
    run = flow_graph.start(flow, admin_user)

    response = client.get(f"{runs_path(flow)}/revision-adoption")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["adoptable"] is False
    assert body["error"]["code"] == "run_already_active" and body["error"]["status"] == 409
    assert body["error"]["params"]["run_id"] == run["run_id"] and body["error"]["message"]


def test_a_newer_revision_with_an_added_card_is_adoptable_and_the_next_command_adopts_it(client, flow, admin_user,
                                                                                          keep_saved_draft):
    # An idle run takes a Canvas save at once; this case is a confirmed revision the run has not taken (a save
    # whose adoption was refused), so here the save keeps its draft.
    first = flow_graph.linear(flow, admin_user, 1)
    run = flow_graph.start(flow, admin_user)
    record = definition_store.revision(flow["group_id"], first["revision_no"])
    body = {"draft_version": 0,
            "nodes": [dict(node, client_key=None) for node in record["nodes"]]
            + [{"client_key": "tmp_b", "node_type": "custom", "label": "Added"}],
            "edges": [dict(edge, client_key=None) for edge in record["edges"]]}
    saved = client.put(f"/api/v1/flows/{flow['group_id']}/graph/draft", json=body).json()
    confirmed = client.post(f"/api/v1/flows/{flow['group_id']}/graph/revisions",
                            json={"draft_version": saved["draft_version"], "base_revision_no": first["revision_no"]})
    assert confirmed.status_code == 201, confirmed.json()

    assessment = client.get(f"{runs_path(flow)}/revision-adoption")
    command = client.post(runs_path(flow), json={"mode": "full"})

    assert assessment.status_code == 200, assessment.json()
    assert assessment.json()["adoptable"] is True and assessment.json()["target"] == "revision"
    assert command.status_code == 201, command.json()
    assert command.json()["run"]["run_id"] == run["run_id"]
    assert command.json()["run"]["revision_no"] == confirmed.json()["revision_no"]


def test_revision_adoption_is_refused_without_credentials_permission_or_flow(api_client, client, flow, outsider):
    assert api_client().get(f"{runs_path(flow)}/revision-adoption").status_code == 401
    assert api_client(outsider).get(f"{runs_path(flow)}/revision-adoption").status_code == 403
    assert client.get(f"/api/v1/flows/{flow['group_id']}x/runs/revision-adoption").status_code == 404
    malformed = client.get(f"{runs_path(flow)}/revision-adoption", headers={"x-canvas-client-id": "?"})
    assert malformed.status_code == 422


def test_ai_invocations_of_a_card_without_any_are_an_empty_page(client, flow, admin_user):
    keys = flow_graph.linear(flow, admin_user, 1)["keys"]

    response = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{keys['a']}/ai-invocations")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["node_key"] == keys["a"] and body["invocations"] == [] and body["next_cursor"] is None


@pytest.mark.parametrize("params, field", [
    ({"limit": "0"}, "query.limit"),
    ({"limit": "two"}, "query.limit"),
    ({"before_seq": "3"}, "query.before_inv_id"),
    ({"color": "red"}, "query.color"),
])
def test_ai_invocations_with_an_invalid_query_are_refused(client, flow, params, field):
    response = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/gn_a/ai-invocations", params=params)

    assert response.status_code == 422
    assert field in [item["field"] for item in response.json()["error"]["params"]["errors"]]


def test_ai_invocations_are_refused_without_credentials_permission_or_flow(api_client, client, flow, outsider):
    path = f"/api/v1/flows/{flow['group_id']}/nodes/gn_a/ai-invocations"

    assert api_client().get(path).status_code == 401
    assert api_client(outsider).get(path).status_code == 403
    assert client.get(f"/api/v1/flows/{flow['group_id']}x/nodes/gn_a/ai-invocations").status_code == 404
