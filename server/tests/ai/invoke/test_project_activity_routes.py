"""GET /ai-invoke/project-activity: the Graph run state and the live chat of each Flow of one project, no card data."""
import pytest

from flowgate.account.identity.auth.access_boundary import INVENTORY
from testkit import seed, wait
from testkit.seed import ai_invoke_activity

START = "/api/v1/ai-invoke/start"


@pytest.fixture
def project(admin_user):
    """A project whose id holds ``_``, the LIKE wildcard the run read must escape."""
    return seed.projects.create_project(admin_user, project_id="act_one")


@pytest.fixture
def lookalike(admin_user):
    """A Flow of another project whose id the unescaped pattern ``act_one.%`` would match."""
    return seed.flows.create_flow(seed.projects.create_project(admin_user, project_id="act1one"))


def number(flow):
    return flow["group_id"].rsplit(".", 1)[1]


def test_locked_run_and_live_chat_are_listed_per_flow(client, admin_user, body, project, flow, lookalike, provider,
                                                      provider_process):
    chat_flow, other_ai_flow = seed.flows.create_flow(project), seed.flows.create_flow(project)
    ai_invoke_activity.graph_run(flow, "running")
    ai_invoke_activity.graph_run(chat_flow, "idle")
    ai_invoke_activity.graph_run(lookalike, "running")
    conversation = seed.conversations.create_conversation(chat_flow, admin_user)
    note = seed.documents.create_document(other_ai_flow, admin_user, type_code="N", status="open")
    provider_process.runs_until_cancelled().runs_until_cancelled()
    for start in (body(action_scope="chat", group=number(chat_flow), doc_ref=conversation["doc_id"]),
                  body(group=number(other_ai_flow), doc_ref=note["doc_id"])):
        started = client.post(START, json=start)
        assert started.status_code == 200, started.json()
    wait.until(lambda: len(provider_process.calls) == 2, timeout=10, message="both AI runs did not start")

    response = client.get("/api/v1/ai-invoke/project-activity", params={"project_id": project["project_id"]})

    # the idle run, the AI run outside a chat and the other project's Flow are left out
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "flows": [
        {"group_id": flow["group_id"], "run_status": "running", "chat_running": False},
        {"group_id": chat_flow["group_id"], "run_status": None, "chat_running": True},
    ]}


@pytest.mark.parametrize("stored, reported", [
    ("running", "running"),
    ("paused", "paused"),
    ("stopping", "stopping"),
    ("stopped", "paused"),      # a row written before runs could go idle reads as paused
    ("idle", None),
    ("completed", None),        # an old completed row reads as idle
])
def test_run_status_is_reported_only_while_the_run_locks_its_flow(client, project, flow, stored, reported):
    ai_invoke_activity.graph_run(flow, stored)

    response = client.get("/api/v1/ai-invoke/project-activity", params={"project_id": project["project_id"]})

    assert response.status_code == 200, response.text
    expected = [{"group_id": flow["group_id"], "run_status": reported, "chat_running": False}] if reported else []
    assert response.json() == {"ok": True, "flows": expected}


def test_project_with_nothing_live_has_an_empty_list(client, project, flow, lookalike):
    ai_invoke_activity.graph_run(lookalike, "running")

    response = client.get("/api/v1/ai-invoke/project-activity", params={"project_id": project["project_id"]})

    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "flows": []}


def test_project_reader_gets_the_activity(api_client, project, flow, viewer):
    ai_invoke_activity.graph_run(flow, "paused")

    response = api_client(viewer).get("/api/v1/ai-invoke/project-activity",
                                      params={"project_id": project["project_id"]})

    assert response.status_code == 200, response.text
    assert [entry["group_id"] for entry in response.json()["flows"]] == [flow["group_id"]]


def test_activity_refuses_unknown_projects_bad_ids_outsiders_and_anonymous_callers(api_client, client, project,
                                                                                   outsider):
    unknown = client.get("/api/v1/ai-invoke/project-activity", params={"project_id": "nosuchproject"})
    bad = client.get("/api/v1/ai-invoke/project-activity", params={"project_id": "Bad Id!"})
    refused = api_client(outsider).get("/api/v1/ai-invoke/project-activity",
                                       params={"project_id": project["project_id"]})
    anonymous = api_client().get("/api/v1/ai-invoke/project-activity",
                                 params={"project_id": project["project_id"]})

    assert unknown.status_code == 404, unknown.text
    assert bad.status_code == 404, bad.text   # an id that is not a project id is answered as an unknown project
    assert refused.status_code == 403, refused.text
    assert anonymous.status_code == 401


def test_activity_route_is_classified_in_the_access_inventory():
    assert INVENTORY["GET /api/v1/ai-invoke/project-activity"] == "authenticated"
