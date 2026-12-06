"""F157-2: the desktop 「새 플로우」 create makes the Flow and its requirement (R) start card in one server request.

``POST /api/v1/groups`` with ``with_requirement: true`` places the same card the chat's R placement makes (a
``document`` / ``R`` / palette ``requirement`` card on the Graph draft with its own R document on the requirement line)
before it answers. Without it (mobile / API / chat creates) no card is made. A failure of the card fails the create:
the guarded card save leaves nothing and the just created Flow is soft-deleted.
"""
import pytest
from fastapi import HTTPException

from test_fg_card_settings import legacy_cards, db_path, env  # noqa: F401 -- fixtures

pytestmark = pytest.mark.usefixtures("legacy_cards")

USER = {"user_id": "u_kim", "is_admin": 0}


class _Request:
    def __init__(self, locale=None):
        self.headers = {"x-locale": locale} if locale else {}


@pytest.fixture()
def create(env, monkeypatch):
    from flowgate.flow.workflow.pipeline import routes as workflow

    monkeypatch.setattr(workflow, "_project_permissions", lambda _user, _pid: {"project.group.manage"})

    def _create(with_requirement=None, locale=None, title="New Flow F157"):
        fields = {"project_id": "flowgate", "module": "v02", "title": title}
        if with_requirement is not None:
            fields["with_requirement"] = with_requirement
        return workflow.create_group_endpoint(workflow.GroupCreateRequest(**fields), current_user=USER,
                                              request=_Request(locale))
    return _create


def _state(flow_id):
    from flowgate.flow.card.documents import document_access, repository
    from flowgate.flow.graph.store import definition_store
    return definition_store.draft(flow_id), document_access.flow_documents(flow_id), repository.rows(flow_id)


@pytest.mark.parametrize("locale, label", [("ko", "요구사항"), (None, "요구사항")])
def test_with_requirement_answers_with_the_requirement_card_already_there(create, locale, label):
    result = create(with_requirement=True, locale=locale)
    flow_id = result["group_id"]
    draft, docs, rows = _state(flow_id)
    [stored] = draft["nodes"]
    assert (stored["node_type"], stored["doc_type"], stored["palette_item_id"], stored["label"]) == (
        "document", "R", "requirement", label)
    assert draft["edges"] == []
    [line] = rows
    assert line["slot"] == "requirement" and line["node_key"] == stored["node_key"]
    [doc] = docs
    assert str(doc["type_code"]).upper() == "R" and doc["doc_id"] == line["doc_id"]
    assert result["requirement"] == {"node_key": stored["node_key"], "doc_type": "R", "doc_id": doc["doc_id"],
                                     "label": label, "draft_version": 1}


def test_the_card_title_follows_the_request_locale(create):
    from flowgate.flow.graph.canvas.flow_default_names import default_title

    result = create(with_requirement=True, locale="en")
    [stored] = _state(result["group_id"])[0]["nodes"]
    assert stored["label"] == default_title("root", "en", doc_type="R")


@pytest.mark.parametrize("with_requirement", [None, False])
def test_without_with_requirement_no_card_is_made(create, with_requirement):
    result = create(with_requirement=with_requirement)
    draft, docs, rows = _state(result["group_id"])
    assert "requirement" not in result
    assert (draft or {"nodes": []})["nodes"] == [] and docs == [] and rows == []


def test_a_failed_requirement_card_fails_the_create_and_leaves_no_flow(create, monkeypatch):
    from flowgate.flow.graph.engine import graph_service
    from flowgate.flow.graph.engine.errors import GraphApiError
    from flowgate.workspace.project.repository import groups as db_groups

    created = []
    real_create = db_groups.create
    monkeypatch.setattr(db_groups, "create", lambda data: created.append(data["group_id"]) or real_create(data))

    def refuse(*_args, **_kwargs):
        raise GraphApiError(409, "draft_conflict", {"why": "test"})
    monkeypatch.setattr(graph_service, "write_draft", refuse)

    with pytest.raises(HTTPException) as caught:
        create(with_requirement=True)
    assert caught.value.status_code == 409
    assert caught.value.detail["code"] == "draft_conflict"
    [flow_id] = created
    assert db_groups.get_by_id(flow_id)["deleted_at"]
    assert flow_id not in [g["group_id"] for g in db_groups.list_groups(project_id="flowgate")]
    draft, docs, rows = _state(flow_id)
    assert (draft or {"nodes": []})["nodes"] == [] and docs == [] and rows == []


def test_an_unexpected_failure_is_a_500_and_the_flow_is_rolled_back(create, monkeypatch):
    from flowgate.interaction.chat.control import requirement
    from flowgate.workspace.project.repository import groups as db_groups

    def boom(*_args, **_kwargs):
        raise RuntimeError("storage down")
    monkeypatch.setattr(requirement, "place", boom)

    with pytest.raises(HTTPException) as caught:
        create(with_requirement=True, title="Rolled back F157")
    assert caught.value.status_code == 500
    assert caught.value.detail["code"] == "flow_requirement_card_failed"
    assert "Rolled back F157" not in [g["title"] for g in db_groups.list_groups(project_id="flowgate")]
