"""Source path of a project, slug suggestions and the next action of a Flow."""
import pytest

from testkit import seed


def test_source_path_of_a_project_is_returned(client, project):
    response = client.get(f"/api/v1/project/{project['project_id']}/source-path")

    assert response.status_code == 200
    assert response.json()["ok"] is True and response.json()["project"] == project["project_id"]
    assert "source_path" in response.json()


@pytest.mark.parametrize("project_id, status", [("ghost-project", 404), ("BAD ID", 404)])
def test_source_path_of_an_unusable_project_is_refused(client, project_id, status):
    response = client.get(f"/api/v1/project/{project_id}/source-path")

    assert response.status_code == status


def test_source_path_without_credentials_is_refused(api_client, project):
    guest_client = api_client()

    response = guest_client.get(f"/api/v1/project/{project['project_id']}/source-path")

    assert response.status_code == 401


def test_romanize_suggests_a_slug_for_a_name(client):
    response = client.post("/api/v1/slug/romanize", json={"text": "Hello World"})

    assert response.status_code == 200
    assert "hello" in response.json()["suggested"]


def test_romanize_suggests_a_slug_for_a_korean_name(client):
    response = client.post("/api/v1/slug/romanize", json={"text": "결제 포털"})

    assert response.status_code == 200
    assert isinstance(response.json()["suggested"], str)


def test_romanize_without_text_is_refused(client):
    response = client.post("/api/v1/slug/romanize", json={})

    assert response.status_code == 422


def test_next_action_of_an_empty_flow_has_no_candidates(client, flow):
    response = client.get(f"/api/v1/group/{flow['group_id']}/next-action")

    assert response.status_code == 200
    assert response.json()["group_id"] == flow["group_id"] and response.json()["candidates"] == []


def test_next_action_offers_the_documents_that_follow_the_last_one(client, admin_user, flow):
    document = seed.documents.create_document(flow, admin_user, type_code="T")

    response = client.get(f"/api/v1/group/{flow['group_id']}/next-action")

    assert response.status_code == 200
    body = response.json()
    assert body["last_action"]["event_type"]
    assert [item["action_code"] for item in body["candidates"]] == ["create_tr"]
    assert body["candidates"][0]["prev_doc_id"] == document["doc_id"]


@pytest.mark.parametrize("group_id, status", [("no.such.group", 404), ("BAD ID", 404)])
def test_next_action_of_an_unusable_group_is_refused(client, group_id, status):
    response = client.get(f"/api/v1/group/{group_id}/next-action")

    assert response.status_code == status


def test_next_action_without_credentials_is_refused(api_client, flow):
    guest_client = api_client()

    response = guest_client.get(f"/api/v1/group/{flow['group_id']}/next-action")

    assert response.status_code == 401
