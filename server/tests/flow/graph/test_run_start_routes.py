"""``POST /flows/{flow_id}/runs`` (start a run or continue the Flow's run with a step / full command) and the
command request registry routes (``GET .../runs/commands/{id}``, ``POST .../runs/commands/{id}/void``)."""
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from flowgate.workspace.document.core import service as document_service
from flowgate.workspace.document.workflow import process
from flowgate.workspace.project.repository import groups
from testkit import seed
from testkit.seed import flow_graph


def command_id():
    return str(uuid.uuid4())


@pytest.fixture
def line(flow, admin_user, held_ai):
    return flow_graph.working_line(flow, admin_user, 2)


def test_start_opens_the_start_card_and_answers_the_running_run(client, flow, line):
    response = client.post(f"/api/v1/flows/{flow['group_id']}/runs", json={"revision_no": line["revision_no"], "mode": "full"})

    assert response.status_code == 201, response.json()
    run = response.json()["run"]
    assert run["status"] == "running" and run["flow_id"] == flow["group_id"]
    assert run["revision_no"] == line["revision_no"] and run["mode"] == "full"
    assert run["open_node_keys"] == [line["keys"]["a"]]
    assert {node["node_key"] for node in run["node_runs"]} == set(line["keys"].values())


def test_start_without_a_body_uses_the_latest_revision_and_a_full_command(client, flow, line):
    response = client.post(f"/api/v1/flows/{flow['group_id']}/runs")

    assert response.status_code == 201, response.json()
    assert response.json()["run"]["revision_no"] == line["revision_no"]
    assert response.json()["run"]["mode"] == "full"


def test_start_without_credentials_is_refused(api_client, flow, line):
    response = api_client().post(f"/api/v1/flows/{flow['group_id']}/runs", json={})

    assert response.status_code == 401


def test_start_by_a_user_without_write_permission_is_refused(api_client, client, outsider, flow, line):
    response = api_client(outsider).post(f"/api/v1/flows/{flow['group_id']}/runs", json={})

    assert response.status_code == 403
    assert client.get(f"/api/v1/flows/{flow['group_id']}/runs/current").json()["run"] is None


@pytest.mark.parametrize("body, field", [
    ({"revision_no": 0}, "revision_no"),
    ({"revision_no": "1"}, "revision_no"),
    ({"mode": "all"}, "mode"),
    ({"command_request_id": "not-a-uuid"}, "command_request_id"),
    ([1, 2], "body"),
])
def test_start_with_an_invalid_body_is_refused(client, flow, line, body, field):
    response = client.post(f"/api/v1/flows/{flow['group_id']}/runs", json=body)

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert field in [item["field"] for item in error["params"]["errors"]]


def test_start_on_a_flow_without_a_confirmed_graph_is_refused(client, flow):
    response = client.post(f"/api/v1/flows/{flow['group_id']}/runs", json={})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "flow_unassigned"


def test_start_of_a_missing_revision_is_not_found(client, flow, line):
    response = client.post(f"/api/v1/flows/{flow['group_id']}/runs", json={"revision_no": line["revision_no"] + 5})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "revision_not_found"


def test_start_on_a_missing_flow_is_not_found(client, flow):
    response = client.post(f"/api/v1/flows/{flow['group_id']}x/runs", json={})

    assert response.status_code == 404


def test_second_start_while_the_run_is_running_is_refused(client, flow, line, admin_user):
    run = flow_graph.start(flow, admin_user)

    response = client.post(f"/api/v1/flows/{flow['group_id']}/runs", json={})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "run_already_active" and error["params"]["run_id"] == run["run_id"]


@pytest.mark.parametrize("change, code", [
    (lambda flow, user: groups.set_archive(flow["group_id"], True, user["user_id"]), "flow_archived"),
    (lambda flow, user: process.dispose_group(flow["group_id"], "other", "Dropped"), "flow_disposed"),
])
def test_start_on_an_archived_or_disposed_flow_is_refused(client, flow, line, admin_user, change, code):
    change(flow, admin_user)

    response = client.post(f"/api/v1/flows/{flow['group_id']}/runs", json={})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == code


def test_start_with_an_undecided_policy_is_refused(client, flow, line, undecided_policy):
    undecided_policy("completion")

    response = client.post(f"/api/v1/flows/{flow['group_id']}/runs", json={})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "run_policy_undecided"
    assert "completion" in [item["policy"] for item in error["params"]["undecided_policies"]]
    assert client.get(f"/api/v1/flows/{flow['group_id']}/runs/current").json()["run"] is None


def test_start_after_the_bound_root_document_is_gone_is_refused(client, flow, line, admin_user):
    binding = line["root_binding"]
    document_service.delete_document(binding["doc_id"], admin_user["user_id"])

    response = client.post(f"/api/v1/flows/{flow['group_id']}/runs", json={})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "root_binding_lost"
    assert (error["params"]["node_key"], error["params"]["doc_id"]) == (line["keys"]["r"], binding["doc_id"])


def test_repeated_command_request_is_answered_once(client, flow, line):
    cid = command_id()
    first = client.post(f"/api/v1/flows/{flow['group_id']}/runs", json={"mode": "step", "command_request_id": cid})
    again = client.post(f"/api/v1/flows/{flow['group_id']}/runs", json={"mode": "step", "command_request_id": cid})

    assert first.status_code == 201 and again.status_code == 201, again.json()
    assert first.json()["command"]["replayed"] is False and again.json()["command"]["replayed"] is True
    assert again.json()["command"]["run_id"] == first.json()["run"]["run_id"]
    assert again.json()["command"]["command_seq"] == first.json()["command"]["command_seq"]


def test_command_request_reused_with_another_mode_is_a_conflict(client, flow, line):
    cid = command_id()
    assert client.post(f"/api/v1/flows/{flow['group_id']}/runs", json={"mode": "step", "command_request_id": cid}).status_code == 201

    response = client.post(f"/api/v1/flows/{flow['group_id']}/runs", json={"mode": "full", "command_request_id": cid})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "command_request_conflict"


def test_voided_command_request_is_refused_when_it_arrives(client, flow, line):
    cid = command_id()
    voided = client.post(f"/api/v1/flows/{flow['group_id']}/runs/commands/{cid}/void")

    response = client.post(f"/api/v1/flows/{flow['group_id']}/runs", json={"command_request_id": cid})

    assert voided.status_code == 200 and voided.json()["voided"] is True
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "command_request_voided"
    assert client.get(f"/api/v1/flows/{flow['group_id']}/runs/current").json()["run"] is None


def test_command_lookup_tells_an_accepted_command(client, flow, line):
    cid = command_id()
    started = client.post(f"/api/v1/flows/{flow['group_id']}/runs", json={"mode": "full", "command_request_id": cid}).json()

    response = client.get(f"/api/v1/flows/{flow['group_id']}/runs/commands/{cid}")

    assert response.status_code == 200
    body = response.json()
    assert body["found"] is True and body["run_id"] == started["run"]["run_id"]
    assert body["mode"] == "full" and body["cause"] == "user_start"


def test_command_lookup_of_an_unknown_or_voided_request(client, flow, line):
    unknown, voided = command_id(), command_id()
    client.post(f"/api/v1/flows/{flow['group_id']}/runs/commands/{voided}/void")

    assert client.get(f"/api/v1/flows/{flow['group_id']}/runs/commands/{unknown}").json()["found"] is False
    assert client.get(f"/api/v1/flows/{flow['group_id']}/runs/commands/{voided}").json()["voided"] is True


def test_void_of_an_accepted_command_keeps_it(client, flow, line):
    cid = command_id()
    client.post(f"/api/v1/flows/{flow['group_id']}/runs", json={"command_request_id": cid})

    response = client.post(f"/api/v1/flows/{flow['group_id']}/runs/commands/{cid}/void")

    assert response.status_code == 200
    assert response.json()["voided"] is False and response.json()["found"] is True


@pytest.mark.parametrize("method, suffix", [("get", ""), ("post", "/void")])
def test_command_routes_refuse_anonymous_outsider_and_malformed_ids(api_client, client, outsider, flow, line,
                                                                    method, suffix):
    path = f"/api/v1/flows/{flow['group_id']}/runs/commands/{command_id()}{suffix}"

    assert getattr(api_client(), method)(path).status_code == 401
    assert getattr(api_client(outsider), method)(path).status_code == 403
    malformed = getattr(client, method)(f"/api/v1/flows/{flow['group_id']}/runs/commands/not-a-uuid{suffix}")
    assert malformed.status_code == 422
    assert malformed.json()["error"]["code"] == "invalid_request"


def test_same_command_request_sent_at_once_runs_once(client, flow, line):
    cid = command_id()
    body = {"mode": "step", "command_request_id": cid}

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: client.post(f"/api/v1/flows/{flow['group_id']}/runs", json=body), range(2)))

    assert [response.status_code for response in responses] == [201, 201], [r.json() for r in responses]
    commands = [response.json()["command"] for response in responses]
    assert sorted(command["replayed"] for command in commands) == [False, True]
    assert len({(command["run_id"], command["command_seq"]) for command in commands}) == 1
    starts = [change for change in flow_graph.run_status_changes(commands[0]["run_id"]) if change[2] == "user_start"]
    assert len(starts) == 1


def test_void_by_another_writer_of_a_voided_request_is_a_conflict(api_client, client, flow, line):
    cid = command_id()
    assert client.post(f"/api/v1/flows/{flow['group_id']}/runs/commands/{cid}/void").json()["voided"] is True

    response = api_client(seed.users.create_admin()).post(f"/api/v1/flows/{flow['group_id']}/runs/commands/{cid}/void")

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "command_request_conflict" and error["params"]["command_request_id"] == cid
    assert client.get(f"/api/v1/flows/{flow['group_id']}/runs/commands/{cid}").json()["voided"] is True
