"""``POST /api/v1/groups`` with ``with_requirement: true`` makes the Flow and its requirement (R) start card in one
request: the same card the chat's R placement makes (a ``document`` / ``R`` / palette ``requirement`` card on the
draft with its own R document on the requirement line). Without it no card is made. A failure of the card fails the
create: the guarded card save leaves nothing and the just created Flow is soft-deleted."""
import pytest

from flowgate.flow.card.documents import document_access, repository as card_lines
from flowgate.flow.graph.canvas.flow_default_names import default_title
from flowgate.flow.graph.store import definition_store
from flowgate.workspace.project.repository import groups
from testkit.fakes.flow_workflow_requirement import failing_requirement_card  # noqa: F401  (fixture)


def create(client, project, with_requirement=None, locale=None, title="New Flow"):
    body = {"project_id": project["project_id"], "title": title}
    if with_requirement is not None:
        body["with_requirement"] = with_requirement
    return client.post("/api/v1/groups", json=body, headers={"x-locale": locale} if locale else {})


def stored(flow_id):
    return (definition_store.draft(flow_id) or {"nodes": [], "edges": []}, document_access.flow_documents(flow_id),
            list(card_lines.rows(flow_id)))


def listed_ids(client, project):
    response = client.get(f"/api/v1/groups?project_id={project['project_id']}")
    assert response.status_code == 200, response.text
    return [g["group_id"] for g in response.json()["groups"]]


@pytest.mark.parametrize("locale", ["ko", None])
def test_with_requirement_answers_with_the_requirement_card_already_there(client, project, locale):
    response = create(client, project, with_requirement=True, locale=locale)

    assert response.status_code == 201, response.text
    result = response.json()
    draft, docs, rows = stored(result["group_id"])
    [node] = draft["nodes"]
    assert (node["node_type"], node["doc_type"], node["palette_item_id"], node["label"]) == (
        "document", "R", "requirement", "요구사항")
    assert draft["edges"] == []
    [line] = rows
    assert line["slot"] == "requirement" and line["node_key"] == node["node_key"]
    [doc] = docs
    assert str(doc["type_code"]).upper() == "R" and doc["doc_id"] == line["doc_id"]
    assert result["requirement"] == {"node_key": node["node_key"], "doc_type": "R", "doc_id": doc["doc_id"],
                                     "label": "요구사항", "draft_version": 1}


def test_requirement_card_title_follows_the_request_locale(client, project):
    response = create(client, project, with_requirement=True, locale="en")

    assert response.status_code == 201, response.text
    [node] = stored(response.json()["group_id"])[0]["nodes"]
    assert node["label"] == default_title("root", "en", doc_type="R")


@pytest.mark.parametrize("with_requirement", [None, False])
def test_create_without_with_requirement_makes_no_card(client, project, with_requirement):
    response = create(client, project, with_requirement=with_requirement)

    assert response.status_code == 201, response.text
    assert "requirement" not in response.json()
    draft, docs, rows = stored(response.json()["group_id"])
    assert draft["nodes"] == [] and docs == [] and rows == []


def test_refused_requirement_card_fails_the_create_and_leaves_no_flow(client, project, failing_requirement_card):
    failing_requirement_card.refuse(409, "draft_conflict")

    response = create(client, project, with_requirement=True)

    assert response.status_code == 409, response.text
    assert "draft_conflict" in response.text
    [flow_id] = failing_requirement_card.flow_ids
    assert groups.get_by_id(flow_id)["deleted_at"]
    assert flow_id not in listed_ids(client, project)
    draft, docs, rows = stored(flow_id)
    assert draft["nodes"] == [] and docs == [] and rows == []


def test_unexpected_requirement_card_failure_is_a_500_and_the_flow_is_rolled_back(client, project,
                                                                                failing_requirement_card):
    failing_requirement_card.crash()

    response = create(client, project, with_requirement=True, title="Rolled back")

    assert response.status_code == 500, response.text
    assert "flow_requirement_card_failed" in response.text
    [flow_id] = failing_requirement_card.flow_ids
    assert groups.get_by_id(flow_id)["deleted_at"]
    assert flow_id not in listed_ids(client, project)
