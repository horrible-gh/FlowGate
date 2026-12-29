"""A chat places a bug (B) start card like a requirement (R) one; the kind tool is offered with the control tools.

- ``place_flow_cards`` accepts ``doc_type: "B"`` with the requirement card's rules: the start card of an empty Flow,
  alone, no roles / settings / after / links / join, gate omitted or false. It reuses the one unlinked bug document,
  else creates an empty one; an unlinked requirement document never stands in for it.
- ``convert_flow_root_kind`` (``kind_tools``) checks its input first and is hidden from a reading-mode chat.
"""
import os
from types import SimpleNamespace

import pytest

from flowgate.flow.card.documents import document_access, repository as card_lines
from flowgate.flow.graph.canvas.canvas import load_flow
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.store import definition_store
from flowgate.interaction.chat.control import kind_tools, service, tools
from flowgate.interaction.chat.session import integration
from testkit import seed
from testkit.seed import flow_graph

BASE = "https://example.invalid/flowgate/api/v1"


@pytest.fixture(autouse=True)
def agent_pepper_restored(monkeypatch):
    """The agent pepper id a placement may set lazily is put back as it was after the test."""
    key = "FLOWGATE_AGENT_PEPPER_ID"
    monkeypatch.setenv(key, os.environ.get(key, ""))
    if not os.environ[key]:
        monkeypatch.delenv(key)


@pytest.fixture
def empty_flow(flow, storage_root):
    """``flow`` with no document; its card documents go to this test's storage."""
    return flow


@pytest.fixture
def requirement_flow(empty_flow, admin_user):
    """``empty_flow`` with one approved requirement (R) document no card shows."""
    seed.documents.create_document(empty_flow, admin_user, type_code="R", title="Requirement", status="approved")
    return empty_flow


def refusal(call):
    with pytest.raises(GraphApiError) as caught:
        call()
    return caught.value


# ── placement ──

@pytest.mark.parametrize("which", ["requirement_flow", "empty_flow"])
def test_bug_card_is_placed_with_its_own_bug_document_and_work_follows_it(request, admin_user, which):
    flow = request.getfixturevalue(which)
    flow_id = flow["group_id"]
    before = document_access.flow_documents(flow_id)

    result = service.place(load_flow(flow_id), admin_user["user_id"], {"cards": [{"doc_type": "B"}]}, "ko")

    [card] = result["cards"]
    [node] = definition_store.draft(flow_id)["nodes"]
    assert (node["node_type"], node["doc_type"], node["palette_item_id"], node["label"]) == (
        "document", "B", "bug", "버그")
    assert card["doc_type"] == "B" and result["root"]["doc_type"] == "B" and result["gate"] is None
    [line] = card_lines.rows(flow_id)
    assert (line["slot"], line["doc_type"]) == ("requirement", "B")
    assert line["doc_id"] == card["requirement"]["doc_id"] == result["root"]["doc_id"]
    docs = document_access.flow_documents(flow_id)
    added = [d for d in docs if d["doc_id"] not in {b["doc_id"] for b in before}]
    assert [d["type_code"] for d in added] == ["B"] and added[0]["doc_id"] == line["doc_id"] and line["owned"]
    assert {d["doc_id"] for d in before} <= {d["doc_id"] for d in docs}       # a free R stays as it was
    assert kind_tools.marker(line["doc_id"]) in result["next"]
    work = service.place(load_flow(flow_id), admin_user["user_id"],
                         {"cards": [{}], "layout": {"direction": "horizontal"}}, "ko")
    assert work["after"] == card["node_key"]


def test_bug_card_reuses_the_one_free_bug_document(empty_flow, admin_user):
    flow_id = empty_flow["group_id"]
    bug = seed.documents.create_document(empty_flow, admin_user, type_code="B")

    result = service.place(load_flow(flow_id), admin_user["user_id"],
                           {"cards": [{"doc_type": "B", "label": "로그인 버그"}], "gate": False})

    assert result["cards"][0]["label"] == "로그인 버그"
    [line] = card_lines.rows(flow_id)
    assert line["doc_id"] == bug["doc_id"] and not line["owned"]
    assert [d["type_code"] for d in document_access.flow_documents(flow_id)] == ["B"]


def test_two_free_bug_documents_refuse_the_bug_card_with_their_type(empty_flow, admin_user):
    bugs = [seed.documents.create_document(empty_flow, admin_user, type_code="B")["doc_id"] for _ in range(2)]

    error = refusal(lambda: service.place(load_flow(empty_flow["group_id"]), admin_user["user_id"],
                                          {"cards": [{"doc_type": "B"}]}))

    assert (error.status, error.code) == (409, "chat_cards_requirement_ambiguous")
    assert error.params["doc_type"] == "B" and error.params["doc_ids"] == sorted(bugs)


@pytest.mark.parametrize("doc_type", ["R", "B"])
def test_existing_start_card_refuses_a_bug_card(empty_flow, admin_user, doc_type):
    flow_id = empty_flow["group_id"]
    existing = flow_graph.save_draft(empty_flow, admin_user, [flow_graph.root("r", doc_type=doc_type)])["keys"]["r"]

    error = refusal(lambda: service.place(load_flow(flow_id), admin_user["user_id"], {"cards": [{"doc_type": "B"}]}))

    assert (error.status, error.code) == (409, "chat_cards_start_exists")
    assert error.params["cards"][0]["node_key"] == existing


@pytest.mark.parametrize("body,reason", [
    ({"cards": [{"doc_type": "B"}, {}]}, "requirement_must_be_alone"),
    ({"cards": [{"doc_type": "B"}, {"doc_type": "R"}]}, "requirement_must_be_alone"),
    ({"cards": [{"doc_type": "B", "roles": {}}]}, "not_applicable_to_requirement"),
    ({"cards": [{"doc_type": "B", "settings": {}}]}, "not_applicable_to_requirement"),
    ({"cards": [{"doc_type": "B"}], "gate": True}, "requirement_has_no_gate"),
    ({"cards": [{"doc_type": "B"}], "after": "gn_x"}, "not_applicable_to_requirement"),
    ({"cards": [{"doc_type": "B"}], "links": []}, "not_applicable_to_requirement"),
    ({"cards": [{"doc_type": "B"}], "join": "gn_x"}, "not_applicable_to_requirement"),
    ({"cards": [{"doc_type": "X"}]}, "not_one_of:T,TS,N,D,P,L,DB,R,B"),
])
def test_bug_card_shapes_follow_the_requirement_rules_and_write_nothing(empty_flow, admin_user, body, reason):
    error = refusal(lambda: service.place({"group_id": empty_flow["group_id"]}, admin_user["user_id"], body))

    assert error.status == 422 and error.params["errors"][0]["reason"] == reason
    assert definition_store.draft(empty_flow["group_id"]) is None


def test_schema_and_guides_expose_the_bug_card():
    enum = tools.PLACE_SCHEMA["properties"]["cards"]["items"]["properties"]["doc_type"]["enum"]

    assert service.WORK_TYPES == ("T", "TS", "N", "D", "P", "L", "DB")
    assert service.ROOT_DOC_TYPES == ("R", "B")
    assert enum == list(service.WORK_TYPES) + ["R", "B"]
    assert '{"cards": [{"doc_type": "B"}]}' in tools.REQUIREMENT_GUIDE
    # The server makes the desktop Flow's requirement card; the designer no longer does.
    assert "designer when it first opens" not in tools.REQUIREMENT_GUIDE
    assert "「새 플로우」" in tools.REQUIREMENT_GUIDE and "gets none" in tools.REQUIREMENT_GUIDE
    assert '"doc_type": "B"' in tools.contract_place(BASE, "t")


# ── the kind tool ──

def test_kind_choice_marker_has_the_shape_the_client_reads():
    assert kind_tools.marker("p.m.0001.0001-R", "B") == '<!--fg-kind-choice doc="p.m.0001.0001-R" suggest="B"-->'
    assert kind_tools.marker("d", "none") == '<!--fg-kind-choice doc="d" suggest="none"-->'
    assert kind_tools.marker("d") == '<!--fg-kind-choice doc="d" suggest="R|B|none"-->'
    with pytest.raises(ValueError):
        kind_tools.marker("d", "X")
    guide = kind_tools.JUDGE_GUIDE
    assert '<!--fg-kind-choice doc="<start card doc_id>" suggest="R|B|none"-->' in guide
    for phrase in ("요구사항 채워 넣어", "never change the card kind yourself", "버그로 바꿔", "without asking them to confirm",
                   "chat_read_mode_forbidden", "right-click menu", "the reason, not the code", "flow_ai_running",
                   "flow_test_running", "flow_merging", "flow_question_open", "Never tell the user a document number",
                   "doc_type B"):
        assert phrase in guide, phrase
    for gone in ("graph revision", "flow_owned_by_graph"):
        assert gone not in guide, gone


def test_kind_tool_is_offered_with_the_control_tools():
    [tool] = [t for t in tools.descriptors() if t["name"] == kind_tools.TOOL]

    assert tool["schema"]["properties"]["new_type"]["enum"] == ["R", "B"]
    assert tool["schema"]["required"] == ["new_type"] and callable(tool["handler"])


@pytest.mark.parametrize("body,field,reason", [
    ({}, "new_type", "not_one_of:R,B"),
    ({"new_type": "T"}, "new_type", "not_one_of:R,B"),
    ({"new_type": "B", "extra": 1}, "extra", "unknown_field"),
    ({"new_type": "B", "doc_id": ""}, "doc_id", "not_a_doc_id"),
    ([], "body", "not_an_object"),
])
def test_kind_tool_input_is_checked_before_anything_else(body, field, reason):
    caller = SimpleNamespace(scope=SimpleNamespace(chat_mode="read_only"), group={"group_id": "p.m.0001"}, token={})

    error = refusal(lambda: kind_tools.change(caller, body))

    assert error.status == 422 and error.params["errors"][0] == {"field": field, "reason": reason}


def test_reading_mode_runs_are_not_offered_the_kind_tool():
    reading = [t["name"] for t in integration.provide_chat_tools({"chat_command_access": None})]
    editing = [t["name"] for t in integration.provide_chat_tools({"chat_command_access": "edit"})]

    assert kind_tools.TOOL not in reading and kind_tools.TOOL in editing
