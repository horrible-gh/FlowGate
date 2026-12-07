"""The AI Graph read routes ``GET /api/v2/ai/flows/{flow_id}/canvas`` and ``.../runs/current``: only a live worker or
chat token bound to the Flow's running AI run reads, a card's AI only its own card; anything else is refused before the
Flow is read."""
import pytest

from flowgate.ai.invoke.engine import runtime
from flowgate.flow.graph.run.execution import store as ledger
from testkit import seed, wait
from testkit.seed import documents, flow_graph, tokens


@pytest.fixture
def worker_token(flow, admin_user):
    """A live edit token of a document of the Flow that no AI run holds."""
    document = documents.create_document(flow, admin_user)
    return tokens.issue_worker_token(document, admin_user)["raw_token"]


@pytest.fixture
def card_ai(project, storage_root, admin_user, ai_executor):
    """A Flow whose run started the real AI of card ``a`` (``root -> a``); the AI execution is held running, so its
    token is live and bound to the run. The executor fake stands in for the provider launch, so the card's execution
    is acquired here for the AI run as that launch (``run.execution.service.launch``) acquires it.
    Returns ``{"flow", "run_id", "key", "root_doc_id", "token", "ai_run_id"}``."""
    flow = seed.flows.create_flow(project)
    ai_executor.hold()
    line = flow_graph.working_line(flow, admin_user, 1)
    run = flow_graph.start(flow, admin_user)
    wait.until(lambda: ai_executor.calls, timeout=10, message="the card's AI never started")
    started = ai_executor.calls[0]["run"]
    started["graph_lease_token"] = ledger.acquire(started["graph_exec_id"], started["run_id"])
    yield {"flow": flow, "run_id": run["run_id"], "key": line["keys"]["a"], "root_doc_id": line["root_doc_id"],
           "token": started["raw_token"], "ai_run_id": started["run_id"]}
    ai_executor.release()
    wait.until(lambda: not runtime.is_run_live(started["run_id"]), timeout=10)


def ai_get(api_client, card_ai, resource, flow_id=None, **params):
    flow_id = flow_id or card_ai["flow"]["group_id"]
    return api_client(token=card_ai["token"]).get(f"/api/v2/ai/flows/{flow_id}/{resource}", params=params)


def test_the_card_ai_reads_its_own_card_of_the_executed_revision(api_client, card_ai):
    response = ai_get(api_client, card_ai, "canvas")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["flow_id"] == card_ai["flow"]["group_id"]
    assert body["scope"]["kind"] == "node" and body["scope"]["node_key"] == card_ai["key"]
    assert body["view"]["mode"] == "revision"
    assert [node["node_key"] for node in body["nodes"]] == [card_ai["key"]]
    node = body["nodes"][0]
    assert node["editable"] == {"structure": False, "position": False, "title": False}
    assert node["card_name"] and body["flow_name"]
    assert body["graph"] is None and body["edges"] == []


def test_the_card_ai_reads_only_its_own_node_run_of_the_current_run(api_client, card_ai):
    response = ai_get(api_client, card_ai, "runs/current")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["scope"]["kind"] == "node" and body["scope"]["attempt_id"]
    assert body["run"]["run_id"] == card_ai["run_id"] and body["run"]["status"] == "running"
    assert [row["node_key"] for row in body["run"]["node_runs"]] == [card_ai["key"]]
    assert body["run"]["open_node_keys"] == [card_ai["key"]]

def test_the_card_ai_sees_the_running_cause_the_person_sees(api_client, client, card_ai):
    person = client.get(f"/api/v1/flows/{card_ai['flow']['group_id']}/runs/current")
    assert person.status_code == 200, person.json()
    mine = next(row for row in person.json()["run"]["node_runs"] if row["node_key"] == card_ai["key"])

    current = ai_get(api_client, card_ai, "runs/current").json()["run"]["node_runs"][0]
    drawn = ai_get(api_client, card_ai, "canvas").json()["nodes"][0]["node_run"]

    assert mine["node_running"] is True and mine["node_running_cause"]
    assert current["node_running_cause"] == drawn["node_running_cause"] == mine["node_running_cause"]


def test_the_card_ai_cannot_read_another_flow(api_client, project, card_ai):
    other = seed.flows.create_flow(project)

    canvas = ai_get(api_client, card_ai, "canvas", flow_id=other["group_id"])
    current = ai_get(api_client, card_ai, "runs/current", flow_id=other["group_id"])

    assert (canvas.status_code, current.status_code) == (403, 403)
    assert canvas.json()["error"]["code"] == current.json()["error"]["code"] == "flow_access_denied"


def test_the_card_ai_cannot_read_the_latest_definition(api_client, card_ai):
    response = ai_get(api_client, card_ai, "canvas", view="latest")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "flow_access_denied"


def test_another_token_of_the_same_ai_run_is_not_its_bound_token(api_client, admin_user, card_ai):
    flow = card_ai["flow"]
    document = {"project_id": flow["project_id"], "group_id": flow["group_id"], "doc_id": card_ai["root_doc_id"]}
    stray = tokens.issue_worker_token(document, admin_user, ai_run_id=card_ai["ai_run_id"])["raw_token"]

    response = api_client(token=stray).get(f"/api/v2/ai/flows/{flow['group_id']}/canvas")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "token_binding_mismatch"


def test_a_read_without_a_token_is_unauthorized(api_client, flow):
    assert api_client().get(f"/api/v2/ai/flows/{flow['group_id']}/canvas").status_code == 401
    assert api_client().get(f"/api/v2/ai/flows/{flow['group_id']}/runs/current").status_code == 401


def test_a_person_access_token_is_not_an_ai_token(client, flow):
    canvas = client.get(f"/api/v2/ai/flows/{flow['group_id']}/canvas")
    current = client.get(f"/api/v2/ai/flows/{flow['group_id']}/runs/current")

    assert (canvas.status_code, current.status_code) == (401, 401)
    assert canvas.json()["error"]["code"] == "unauthorized"


def test_an_unknown_token_is_unauthorized(api_client, flow):
    stranger = api_client(token="fgw_not_a_real_token")

    canvas = stranger.get(f"/api/v2/ai/flows/{flow['group_id']}/canvas")
    current = stranger.get(f"/api/v2/ai/flows/{flow['group_id']}/runs/current")

    assert (canvas.status_code, current.status_code) == (401, 401)


def test_a_token_no_running_ai_run_holds_reads_nothing(api_client, flow, worker_token):
    worker = api_client(token=worker_token)

    canvas = worker.get(f"/api/v2/ai/flows/{flow['group_id']}/canvas")
    current = worker.get(f"/api/v2/ai/flows/{flow['group_id']}/runs/current")

    assert (canvas.status_code, current.status_code) == (409, 409), canvas.json()
    assert canvas.json()["ok"] is False and canvas.json()["error"]["code"] == "run_finished"
    assert current.json()["error"]["code"] == "run_finished"


@pytest.mark.parametrize("params", [{"color": "red"}, {"view": "draft", "limit": "1"}])
def test_an_unknown_canvas_query_is_refused(api_client, flow, worker_token, params):
    response = api_client(token=worker_token).get(f"/api/v2/ai/flows/{flow['group_id']}/canvas", params=params)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_the_current_run_read_takes_no_view(api_client, flow, worker_token):
    response = api_client(token=worker_token).get(f"/api/v2/ai/flows/{flow['group_id']}/runs/current",
                                                  params={"view": "latest"})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"
