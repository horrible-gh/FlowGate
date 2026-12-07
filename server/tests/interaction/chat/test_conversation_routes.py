"""POST /api/v1/conversations: creating a standalone chat (CH) in a Flow."""
import pytest

from testkit import seed
from testkit.seed import interaction_chat

BAD_FIELDS = [
    pytest.param({"title": None}, id="title-null"),
    pytest.param({"title": "   "}, id="title-blank"),
    pytest.param({"title": "x" * 101}, id="title-too-long"),
    pytest.param({"title": "bad\ttitle"}, id="title-control-char"),
    pytest.param({"project_id": ""}, id="project-empty"),
    pytest.param({"group_id": 7}, id="group-not-text"),
    pytest.param({"auto_title": "yes"}, id="auto-title-not-bool"),
    pytest.param({"client_request_id": "short"}, id="request-id-short"),
]


def body_of(flow, **fields):
    return {"project_id": flow["project_id"], "group_id": flow["group_id"], "title": "Release notes", **fields}


def test_create_answers_201_with_the_new_chat_and_repeats_make_their_own(client, flow):
    first = client.post("/api/v1/conversations", json=body_of(flow))
    second = client.post("/api/v1/conversations", json=body_of(flow))

    assert first.status_code == second.status_code == 201, first.text
    body = first.json()
    assert body["ok"] is True and body["type_code"] == "CH" and body["title"] == "Release notes"
    assert body["project_id"] == flow["project_id"] and body["group_id"] == flow["group_id"]
    assert body["doc_id"].startswith(flow["group_id"] + ".") and body["doc_id"].endswith("-CH")
    assert body["status"] == "approved" and second.json()["doc_id"] != body["doc_id"]


def test_create_again_with_the_same_intent_answers_the_first_chat(client, flow):
    intent = {"client_request_id": "press-0001-abcdef"}
    first = client.post("/api/v1/conversations", json=body_of(flow, **intent))
    again = client.post("/api/v1/conversations", json=body_of(flow, **intent))

    assert first.status_code == 201 and again.status_code == 200
    assert again.json()["doc_id"] == first.json()["doc_id"] and again.json()["replayed"] is True


@pytest.mark.parametrize("who, status", [("anonymous_client", 401), ("outsider_client", 403)])
def test_create_refuses_callers_without_the_right(request, flow, who, status):
    caller = request.getfixturevalue(who)

    response = caller.post("/api/v1/conversations", json=body_of(flow))

    assert response.status_code == status, response.text


@pytest.mark.parametrize("change", BAD_FIELDS)
def test_create_with_a_bad_field_is_a_422(client, flow, change):
    response = client.post("/api/v1/conversations", json={**body_of(flow), **change})

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "conversation_invalid_request"


def test_create_with_a_body_that_is_not_an_object_is_a_422(client):
    response = client.post("/api/v1/conversations", json=["not", "an", "object"])

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "conversation_invalid_request"


@pytest.mark.parametrize("place, status", [("unknown_project", 404), ("unknown_flow", 404), ("foreign_flow", 422)])
def test_create_in_a_place_that_does_not_fit_is_refused(client, flow, admin_user, place, status):
    other = seed.projects.create_project(admin_user)
    change = {"unknown_project": {"project_id": "noproject"},
              "unknown_flow": {"group_id": f"{flow['project_id']}.none.9999"},
              "foreign_flow": {"project_id": other["project_id"]}}[place]

    response = client.post("/api/v1/conversations", json={**body_of(flow), **change})

    assert response.status_code == status, response.text
    if place == "foreign_flow":
        assert response.json()["error"]["code"] == "conversation_invalid_request"


def test_create_in_a_disposed_flow_is_a_conflict(client, flow):
    interaction_chat.dispose_flow(flow)

    response = client.post("/api/v1/conversations", json=body_of(flow))

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conversation_group_disposed"
