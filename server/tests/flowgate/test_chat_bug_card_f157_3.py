"""F157-3: a chat places a bug (B) start card like a requirement (R) one; the kind tool and its help are wired.

- ``place_flow_cards`` accepts ``doc_type: "B"`` with the requirement card's rules: the start card of an empty Flow,
  alone, no roles / settings / after / links / join, gate omitted or false. It reuses the one unlinked bug document,
  else creates an empty one; an unlinked requirement document never stands in for it.
- ``convert_flow_root_kind`` (``kind_tools``) is offered with the chat control tools, hidden from a reading-mode
  chat, and its CLI section points to ``cards/state``, where the conversion address, the bug/requirement judgement
  rule and the kind-choice marker live in every language."""
import os

import pytest

from test_fg_card_settings import legacy_cards, db_path, env, decided, FA, FB, _doc, node, put_draft

pytestmark = pytest.mark.usefixtures("legacy_cards")

BASE = "https://example.invalid/flowgate/api/v1"
FLOW = "demo.test.0001"
LOCALES = ("ko", "en", "ja")
CHAT_MODES = ("chat.read", "chat.execute", "chat.edit", "chat.edit_once")


@pytest.fixture(autouse=True)
def restore_lazy_agent_pepper():
    key = "FLOWGATE_AGENT_PEPPER_ID"
    previous = os.environ.get(key)
    yield
    if previous is None:
        os.environ.pop(key, None)
    else:
        os.environ[key] = previous


def group(flow_id):
    from flowgate.flow.graph.canvas.canvas import load_flow
    return load_flow(flow_id)


# ── placement ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("flow_id", [FA, FB])
def test_place_one_bug_card_with_its_own_bug_document_and_work_follows(env, decided, flow_id):
    from flowgate.interaction.chat.control import kind_tools, service
    from flowgate.flow.card.documents import document_access, repository
    from flowgate.flow.graph.store import definition_store

    before = document_access.flow_documents(flow_id)
    result = service.place(group(flow_id), "u_kim", {"cards": [{"doc_type": "B"}]}, "ko")
    [card] = result["cards"]
    [stored] = definition_store.draft(flow_id)["nodes"]
    assert (stored["node_type"], stored["doc_type"], stored["palette_item_id"], stored["label"]) == (
        "document", "B", "bug", "버그")
    assert card["doc_type"] == "B" and result["root"]["doc_type"] == "B" and result["gate"] is None
    [line] = repository.rows(flow_id)
    assert (line["slot"], line["doc_type"]) == ("requirement", "B")
    assert line["doc_id"] == card["requirement"]["doc_id"] == result["root"]["doc_id"]
    docs = document_access.flow_documents(flow_id)
    added = [d for d in docs if d["doc_id"] not in {b["doc_id"] for b in before}]
    assert [d["type_code"] for d in added] == ["B"] and added[0]["doc_id"] == line["doc_id"] and line["owned"]
    assert {d["doc_id"] for d in before} <= {d["doc_id"] for d in docs}       # a free R stays as it was
    assert kind_tools.marker(line["doc_id"]) in result["next"]
    work = service.place(group(flow_id), "u_kim", {"cards": [{}]}, "ko")
    assert work["after"] == card["node_key"]


def test_place_bug_reuses_the_one_free_bug_document(env, decided):
    from flowgate.interaction.chat.control import service
    from flowgate.flow.card.documents import document_access, repository
    _doc(FB, 1, "B")
    result = service.place(group(FB), "u_kim", {"cards": [{"doc_type": "B", "label": "로그인 버그"}], "gate": False})
    assert result["cards"][0]["label"] == "로그인 버그"
    [line] = repository.rows(FB)
    assert line["doc_id"] == f"{FB}.0001-B" and not line["owned"]
    assert [d["type_code"] for d in document_access.flow_documents(FB)] == ["B"]


def test_two_free_bug_documents_refuse_with_their_type(env, decided):
    from flowgate.interaction.chat.control import service
    from flowgate.flow.graph.engine.errors import GraphApiError
    _doc(FB, 1, "B")
    _doc(FB, 2, "B")
    with pytest.raises(GraphApiError) as caught:
        service.place(group(FB), "u_kim", {"cards": [{"doc_type": "B"}]})
    assert (caught.value.status, caught.value.code) == (409, "chat_cards_requirement_ambiguous")
    assert caught.value.params["doc_type"] == "B"
    assert caught.value.params["doc_ids"] == [f"{FB}.0001-B", f"{FB}.0002-B"]


@pytest.mark.parametrize("doc_type", ["R", "B"])
def test_an_existing_start_card_refuses_a_bug_card(env, decided, doc_type):
    from flowgate.interaction.chat.control import service
    from flowgate.flow.graph.engine.errors import GraphApiError
    from flowgate.flow.graph.store import definition_store

    put_draft(env, FA, 0, [node("tmp_r", doc_type)])
    existing = definition_store.draft(FA)["nodes"][0]
    with pytest.raises(GraphApiError) as caught:
        service.place(group(FA), "u_kim", {"cards": [{"doc_type": "B"}]})
    assert (caught.value.status, caught.value.code) == (409, "chat_cards_start_exists")
    assert caught.value.params["cards"][0]["node_key"] == existing["node_key"]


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
def test_bug_card_shapes_follow_the_requirement_rules_without_touching_storage(monkeypatch, body, reason):
    from flowgate.interaction.chat.control import service
    from flowgate.flow.graph.engine.errors import GraphApiError
    monkeypatch.setattr(service, "_definition", lambda *_: pytest.fail("read on invalid request"))
    with pytest.raises(GraphApiError) as caught:
        service.place({"group_id": FA}, "u_kim", body)
    assert caught.value.status == 422
    assert caught.value.params["errors"][0]["reason"] == reason


def test_schema_and_guides_expose_the_bug_card():
    from flowgate.interaction.chat.control import service, tools
    assert service.WORK_TYPES == ("T", "TS", "N", "D", "P", "L", "DB")
    assert service.ROOT_DOC_TYPES == ("R", "B")
    enum = tools.PLACE_SCHEMA["properties"]["cards"]["items"]["properties"]["doc_type"]["enum"]
    assert enum == list(service.WORK_TYPES) + ["R", "B"]
    assert '{"cards": [{"doc_type": "B"}]}' in tools.REQUIREMENT_GUIDE
    # F157-3 item 4: the server makes the desktop Flow's requirement card; the designer no longer does.
    assert "designer when it first opens" not in tools.REQUIREMENT_GUIDE
    assert "「새 플로우」" in tools.REQUIREMENT_GUIDE and "gets none" in tools.REQUIREMENT_GUIDE
    assert '"doc_type": "B"' in tools.contract_place(BASE, "t")


# ── the kind tool ────────────────────────────────────────────────────────────

def test_marker_format_is_the_one_the_client_reads():
    from flowgate.interaction.chat.control import kind_tools
    assert kind_tools.marker("p.m.0001.0001-R", "B") == '<!--fg-kind-choice doc="p.m.0001.0001-R" suggest="B"-->'
    assert kind_tools.marker("d", "none") == '<!--fg-kind-choice doc="d" suggest="none"-->'
    assert kind_tools.marker("d") == '<!--fg-kind-choice doc="d" suggest="R|B|none"-->'
    with pytest.raises(ValueError):
        kind_tools.marker("d", "X")
    guide = kind_tools.JUDGE_GUIDE
    assert '<!--fg-kind-choice doc="<start card doc_id>" suggest="R|B|none"-->' in guide
    for phrase in ("요구사항 채워 넣어", "never change the card kind yourself", "graph revision", "버그로 바꿔",
                   "chat_read_mode_forbidden", "flow_owned_by_graph", "doc_type B"):
        assert phrase in guide, phrase


def test_the_kind_tool_is_offered_with_the_control_tools():
    from flowgate.interaction.chat.control import kind_tools, tools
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
    from types import SimpleNamespace
    from flowgate.interaction.chat.control import kind_tools
    from flowgate.flow.graph.engine.errors import GraphApiError
    caller = SimpleNamespace(scope=SimpleNamespace(chat_mode="read_only"), group={"group_id": FA}, token={})
    with pytest.raises(GraphApiError) as caught:
        kind_tools.change(caller, body)
    assert caught.value.status == 422 and caught.value.params["errors"][0] == {"field": field, "reason": reason}


def test_a_reading_mode_chat_is_refused_and_nothing_is_converted(monkeypatch):
    from types import SimpleNamespace
    from flowgate.interaction.chat.control import kind_tools
    from flowgate.flow.graph.engine.errors import GraphApiError
    from flowgate.workspace.document.core.roots import conversion
    monkeypatch.setattr(conversion, "execute_root_conversion", lambda *a: pytest.fail("converted"))
    monkeypatch.setattr(kind_tools, "_start_doc_id", lambda *a: pytest.fail("read"))
    caller = SimpleNamespace(scope=SimpleNamespace(chat_mode="read_only", user_id="u", project_id="p"),
                             group={"group_id": FA}, token={})
    with pytest.raises(GraphApiError) as caught:
        kind_tools.change(caller, {"new_type": "B"})
    assert (caught.value.status, caught.value.code) == (403, "chat_read_mode_forbidden")


def test_reading_mode_runs_are_not_offered_the_kind_tool(monkeypatch):
    from flowgate.interaction.chat.session import integration
    from flowgate.interaction.chat.control import kind_tools
    from flowgate.account.identity.tokens import client_device
    monkeypatch.setattr(client_device, "run_hides_cards", lambda run: False)
    reading = [t["name"] for t in integration.provide_chat_tools({"chat_command_access": None})]
    editing = [t["name"] for t in integration.provide_chat_tools({"chat_command_access": "edit"})]
    assert kind_tools.TOOL not in reading and kind_tools.TOOL in editing


@pytest.mark.parametrize("can_write", [False, True])
def test_the_legacy_cli_section_points_to_cards_state(can_write):
    from flowgate.ai.prompt import prompt_selection as selection
    from flowgate.interaction.chat.control import kind_tools
    [tool] = selection.select_chat_guidance([dict(d) for d in kind_tools.descriptors()],
                                            selection.ChatSituation(can_write, False, False))
    assert tool["prompt_visible"]
    text = tool["cli_mention"](BASE, "secret-token")
    assert text.endswith(BASE + "/help/items/cards/state") and "never reading mode" in text
    assert "{flow_id}" not in text and "secret-token" not in text


# ── help ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("locale", LOCALES)
def test_cards_state_names_the_conversion_address_rule_and_marker(locale):
    from flowgate.interaction.help import loader
    from flowgate.interaction.help.fill import fill
    item, applied, _ = loader.load_item("cards/state", locale)
    assert applied == locale
    assert item["request"]["root_kind"] == "{{route:cards.root_kind}}"
    assert 'suggest="R|B|none"-->' in item["request"]["kind_judgement"]
    assert "<!--fg-kind-choice doc=" in item["request"]["kind_judgement"]
    assert "root_kind" in item["request"]["kind_judgement"]
    assert "chat_read_mode_forbidden" in item["response"] and "flow_owned_by_graph" in item["errors"]
    content, _ = fill(item, loader.definition("cards/state"), {"flow_id": FLOW}, loader.read_json("routes"), BASE)
    assert content["request"]["root_kind"] == f"POST https://example.invalid/flowgate/api/v2/chat/flows/{FLOW}/root-kind"


@pytest.mark.parametrize("locale", LOCALES)
def test_cards_place_lists_the_bug_card(locale):
    from flowgate.interaction.help import loader
    item, applied, _ = loader.load_item("cards/place", locale)
    assert applied == locale and "B=" in item["request"]["details"]


def test_the_help_route_is_the_chat_root_kind_route():
    from flowgate.interaction.help import loader
    from flowgate.interaction.chat.control.routes import router
    served = {(m, r.path) for r in router.routes for m in getattr(r, "methods", ())}
    route = loader.read_json("routes")["cards.root_kind"]
    assert route["api"] == "v2/chat" and (route["method"], "/api/v2/chat" + route["path"]) in served


def test_the_help_catalog_still_validates():
    from flowgate.interaction.help import loader
    loader.validate_catalog()


@pytest.mark.parametrize("mode", CHAT_MODES)
@pytest.mark.parametrize("locale", LOCALES)
def test_every_chat_mention_template_carries_one_kind_line_as_a_card_line(locale, mode):
    from flowgate.interaction.help import loader
    from flowgate.ai.prompt.blocks import mention
    item = loader.read_json(f"{locale}/mention/{mode}")
    line = item["card_lines"][-1]                     # right after the F137 discard line
    assert item["body"].count(line) == 1
    assert line not in mention.without_card_lines(item)
    if mode == "chat.read":
        assert "cards/state" not in line and ("R/B" in line or "▾" in line)
    else:
        assert "kind_judgement" in line and "root_kind" in line and "cards/state" in line
