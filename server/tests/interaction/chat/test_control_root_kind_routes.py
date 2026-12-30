"""The chat's start card kind conversion (``kind_tools``, ``POST /api/v2/chat/flows/{flow_id}/root-kind``) runs the
Inspector badge's own conversion on the real documents store.

- an execute / edit / edit-once chat converts an unassigned Flow's root R -> B and back; the body follows, the old id
  goes; a reading-mode chat is refused and nothing moves;
- a confirmed (Graph) Flow converts too, its old root kept as history; while it works it is refused with
  ``flow_ai_running`` and nothing moves;
- an edit chat that holds the group's AI lease converts while it runs (its run is the lease owner); a caller whose
  run does not hold the lease is refused by the lease (423 ``GROUP_AI_RUN_LOCKED``), as the badge is.
"""
from types import SimpleNamespace

import pytest

from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.interaction.chat.control import kind_tools
from flowgate.workspace.document.repository import documents
from testkit import seed
from testkit.seed import flow_graph
from testkit.seed import flow_graph_release as states

BODY = "# Login fails\n\nbody preserved\n"


def as_bug(doc_id):
    return doc_id[:-1] + "B"


def caller(flow, user, mode="edit", token=None):
    return SimpleNamespace(scope=SimpleNamespace(user_id=user["user_id"], project_id=flow["project_id"], chat_mode=mode),
                           group={"group_id": flow["group_id"], "project_id": flow["project_id"]},
                           token=token or {}, run=None)


def body_of(client, doc_id):
    response = client.get(f"/api/v1/documents/{doc_id}/content")
    assert response.status_code == 200, response.text
    return response.json()["content"]


@pytest.fixture
def root(client, flow, admin_user, storage_root):
    """The unassigned Flow's requirement root (an ``R`` document) with a body."""
    doc = seed.documents.create_document(flow, admin_user, type_code="R", title="Requirement")
    saved = client.patch(f"/api/v1/documents/{doc['doc_id']}/content", json={"content": BODY})
    assert saved.status_code == 200, saved.text
    return doc["doc_id"]


def test_chat_converts_the_start_document_like_the_badge_and_back(client, flow, admin_user, root):
    out = kind_tools.change(caller(flow, admin_user), {"new_type": "B", "doc_id": root})
    same = kind_tools.change(caller(flow, admin_user, "execute"), {"new_type": "B", "doc_id": as_bug(root)})
    as_bug_body = body_of(client, as_bug(root))
    back = kind_tools.change(caller(flow, admin_user, "edit_once"), {"new_type": "R"})   # default: the one root

    assert (out["changed"], out["doc_id"], out["doc_type"], out["old_doc_id"]) == (True, as_bug(root), "B", root)
    assert out["conversion"]["old_type"] == "R" and out["conversion"]["new_type"] == "B"
    assert as_bug(root) in out["next"]
    assert "body preserved" in as_bug_body
    assert (same["changed"], same["doc_id"]) == (False, as_bug(root))
    assert (back["changed"], back["doc_id"], back["doc_type"]) == (True, root, "R")
    assert documents.get_by_id(as_bug(root)) is None and documents.get_by_id(root)["type_code"] == "R"
    assert "body preserved" in body_of(client, root)


def test_an_edit_chat_converts_the_start_card_of_a_confirmed_flow(client, api_client, live_chat, flow, chat, admin_user,
                                                                   root):
    flow_graph.linear(flow, admin_user)
    run = live_chat(flow, chat, mode="edit")

    response = api_client(token=run.token).post(f"/api/v2/chat/flows/{flow['group_id']}/root-kind",
                                                json={"new_type": "B"})        # default: the start card's document

    assert response.status_code == 200, response.text
    answer = response.json()
    assert (answer["changed"], answer["doc_id"], answer["old_doc_id"]) == (True, as_bug(root), root)
    assert answer["conversion"]["mode"] == "succession"
    assert documents.get_by_id(root)["superseded_by"] == as_bug(root)
    assert "body preserved" in body_of(client, as_bug(root))


def test_a_confirmed_flow_at_work_is_refused_with_its_own_code(flow, admin_user, root):
    flow_graph.linear(flow, admin_user)
    states.held(flow_graph.start(flow, admin_user)["run_id"], "running")
    before = documents.get_by_id(root)

    with pytest.raises(GraphApiError) as caught:
        kind_tools.change(caller(flow, admin_user), {"new_type": "B", "doc_id": root})

    assert (caught.value.status, caught.value.code) == (409, "flow_ai_running")
    assert caught.value.params["doc_id"] == root
    assert documents.get_by_id(root) == before and documents.get_by_id(as_bug(root)) is None


def test_document_of_another_flow_is_not_found(project, flow, admin_user, root):
    other = seed.flows.create_flow(project)

    with pytest.raises(GraphApiError) as caught:
        kind_tools.change(caller(other, admin_user), {"new_type": "B", "doc_id": root})

    assert (caught.value.status, caught.value.code) == (404, "document_not_found")
    assert documents.get_by_id(root)["type_code"] == "R"


def test_reading_mode_chat_is_refused_and_nothing_is_converted(api_client, live_chat, flow, chat, root):
    reader_client = api_client(token=live_chat(flow, chat, mode="read_only").token)

    response = reader_client.post(f"/api/v2/chat/flows/{flow['group_id']}/root-kind", json={"new_type": "B"})

    assert response.status_code == 403, response.text
    assert response.json()["error"]["code"] == "chat_read_mode_forbidden"
    assert documents.get_by_id(root)["type_code"] == "R" and documents.get_by_id(as_bug(root)) is None


def test_lease_owner_chat_converts_and_a_run_without_the_lease_is_refused(api_client, live_chat, flow, chat,
                                                                          admin_user, root):
    run = live_chat(flow, chat, mode="edit")
    other = caller(flow, admin_user, token={"token_id": "tok_other", "ai_run_id": "air_other"})

    with pytest.raises(GraphApiError) as caught:
        kind_tools.change(other, {"new_type": "B", "doc_id": root})
    left = documents.get_by_id(root)["type_code"]
    principal = kind_tools.lease_principal(
        caller(flow, admin_user, token={"token_id": run.record["token_id"], "ai_run_id": run.run_id}))
    response = api_client(token=run.token).post(f"/api/v2/chat/flows/{flow['group_id']}/root-kind",
                                                json={"new_type": "B", "doc_id": root})

    assert kind_tools.lease_principal(other) is None
    assert (caught.value.status, caught.value.code) == (423, "GROUP_AI_RUN_LOCKED")
    assert left == "R"
    assert (principal.kind, principal.run_id, principal.action_scope) == ("worker", run.run_id, "chat")
    assert response.status_code == 200, response.text
    assert response.json()["changed"] is True and response.json()["doc_id"] == as_bug(root)
    assert documents.get_by_id(as_bug(root))["type_code"] == "B"
