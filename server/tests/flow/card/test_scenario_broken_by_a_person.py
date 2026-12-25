"""A person records a code case as broken: what the record keeps, what becomes of an earlier pass, what is refused."""
import pytest

from flowgate.delivery.verify.repository import scenario_store
from flowgate.flow.card.scenario import service
from flowgate.infra.db.connection import now_iso
from flowgate.workspace.document.repository import documents
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401 -- fixtures
from testkit.fakes.flow_card_scenario import scenario_sources  # noqa: F401 -- fixture
from testkit.seed import flow_card, tokens
from testkit.seed import help as help_seed

CODE = {"check_method": "code", "run_command": "pytest -q tests/test_a.py", "expected": "exit 0"}
MANUAL = {"check_method": "manual", "checker": "human", "procedure": "open the page", "expected": "a list"}
BROKEN = {"state": "broken", "broken_reason": "the total is wrong"}


@pytest.fixture
def scenario(card_flow, admin_user):
    card = flow_card.test_card(card_flow, admin_user)
    row, _ = service.ensure_scenario(card_flow["group_id"], card["node_key"], by=admin_user["user_id"])
    return row


@pytest.fixture
def client(api_client, admin_user):
    return api_client(admin_user)


def _case(scenario, definition):
    case, = service.register_cases(scenario, [{"case_label": "TC-001", "title": "total", **definition}], by="ai")
    return case["case_id"]


def _current(client, scenario):
    view = client.get(f"/api/v1/test-scenarios/{scenario['scenario_id']}")
    assert view.status_code == 200, view.text
    return view.json()["cases"][0]["current"]


def _passed(client, scenario, case_id):
    """The server's passing run of the code case on the current source, passed in a review; its run id."""
    source = service._measure_case(documents.get_by_id(scenario["anchor_doc_id"]), service.case_or_404(case_id),
                                   {"actor_kind": "human", "scenario_id": scenario["scenario_id"]})
    run, _ = scenario_store.insert_run(case_id, definition_version=1, actor_kind="server", state="done",
                                       outcome="pass", exit_code=0, finished_at=now_iso(), **source)
    reviewed = client.post(f"/api/v1/test-scenarios/{scenario['scenario_id']}/reviews", json={"results": [
        {"case_id": case_id, "exec_id": run["exec_id"], "verdict": "pass"}]})
    assert reviewed.status_code == 200, reviewed.text
    return run["exec_id"]


def test_a_person_records_a_passed_code_case_as_broken_and_the_pass_leaves_the_current_result(
        scenario, client, scenario_sources):
    scenario_sources()
    case_id = _case(scenario, CODE)
    first = _passed(client, scenario, case_id)
    assert _current(client, scenario)["review_result"] == "pass"

    done = client.post(f"/api/v1/test-cases/{case_id}/result",
                       json={"state": "broken", "broken_reason": "  the total is wrong "})

    assert done.status_code == 200, done.text
    run = done.json()["run"]
    assert (run["state"], run["broken_reason"], run["actor_kind"]) == ("broken", "the total is wrong", "human")
    assert run["actor_name"] and run["finished_at"] and run["engine_job_id"] is None
    current = _current(client, scenario)
    assert (current["run_state"], current["exec_id"]) == ("broken", run["exec_id"])
    assert current["review_result"] == "waiting"
    assert [row["exec_id"] for row in scenario_store.list_runs(case_id)] == [first, run["exec_id"]]



def test_the_record_keeps_the_source_it_was_made_on_and_a_request_sent_again_records_once(
        scenario, client, scenario_sources):
    scenario_sources()
    case_id = _case(scenario, CODE)
    sent = [client.post(f"/api/v1/test-cases/{case_id}/result", json=BROKEN, headers={"Idempotency-Key": "k-1"})
            for _ in range(2)]

    assert [reply.status_code for reply in sent] == [200, 200], sent[1].text
    first, again = (reply.json()["run"] for reply in sent)
    assert first["source_commit"] == "rev-f1" and first["basis_id"]
    assert again["exec_id"] == first["exec_id"] and again["replayed"] is True
    other = client.post(f"/api/v1/test-cases/{case_id}/result", json={**BROKEN, "broken_reason": "another"},
                        headers={"Idempotency-Key": "k-1"})
    assert other.status_code == 409 and other.json()["error"] == service.KEY_CONFLICT
    assert len(scenario_store.list_runs(case_id)) == 1


@pytest.mark.parametrize("body", [{"state": "broken"}, {"state": "broken", "broken_reason": "  "}])
def test_a_record_without_a_reason_is_refused(scenario, client, body):
    case_id = _case(scenario, CODE)
    refused = client.post(f"/api/v1/test-cases/{case_id}/result", json=body)
    assert refused.status_code == 422 and refused.json()["error"] == "broken_reason_required"
    assert scenario_store.list_runs(case_id) == []


@pytest.mark.parametrize("body", [
    {"state": "done", "outcome": "pass"}, {"state": "done", "outcome": "fail"},
    {"state": "skipped", "skip_reason": "not needed"}])
def test_a_person_records_no_other_result_on_a_code_case(scenario, client, body):
    case_id = _case(scenario, CODE)
    refused = client.post(f"/api/v1/test-cases/{case_id}/result", json=body)
    assert refused.status_code == 409 and refused.json()["error"] == service.CODE_CASE_SERVER_ONLY
    assert scenario_store.list_runs(case_id) == []


def test_a_card_ai_a_chat_and_an_external_tool_are_refused(scenario, client, api_client, admin_user, card_flow):
    case_id = _case(scenario, CODE)
    anchor = documents.get_by_id(scenario["anchor_doc_id"])
    card_ai = api_client(token=tokens.issue_worker_token(anchor, admin_user, action_scope="test_run")["raw_token"])
    chat = api_client(token=help_seed.chat_token(card_flow, admin_user, mode="execute"))
    for reply in (card_ai.post(f"/api/v1/test-cases/{case_id}/result", json=BROKEN),
                  chat.post(f"/api/v1/test-cases/{case_id}/result", json=BROKEN),
                  client.post(f"/api/v1/test-cases/{case_id}/result", json={**BROKEN, "external": True})):
        assert reply.status_code == 409 and reply.json()["error"] == service.CODE_CASE_SERVER_ONLY, reply.text

    assert scenario_store.list_runs(case_id) == []


def test_a_running_case_is_refused_until_its_run_ends(scenario, client):
    case_id = _case(scenario, CODE)
    run = client.post(f"/api/v1/test-cases/{case_id}/runs", json={}).json()["runs"][0]
    refused = client.post(f"/api/v1/test-cases/{case_id}/result", json=BROKEN)
    assert refused.status_code == 409 and refused.json()["error"] == service.RUN_IN_PROGRESS
    assert scenario_store.get_run(run["exec_id"])["state"] == "running"


def test_a_direct_check_and_a_removed_case_are_refused(scenario, client):
    manual = _case(scenario, MANUAL)
    refused = client.post(f"/api/v1/test-cases/{manual}/result", json=BROKEN)
    assert refused.status_code == 409 and refused.json()["error"] == "code_case_only"
    code, = service.register_cases(scenario, [{"case_label": "TC-002", "title": "sum", **CODE}], by="ai")
    assert client.post(f"/api/v1/test-cases/{code['case_id']}/remove").status_code == 200
    refused = client.post(f"/api/v1/test-cases/{code['case_id']}/result", json=BROKEN)
    assert refused.status_code == 409 and refused.json()["error"] == "case_removed"
