"""F91: a chat AI called from the mobile screen works in the chat alone -- for it the card surface does not exist.

The user fixes work from the phone by chatting. A chat called there must therefore never be told about cards, and
must never answer "cards are not available here" either: there is nothing to refuse because nothing names them.

* the browser says its screen on /ai-invoke/start (``client_device``); the value is fixed on the chat token
  (``tokens.client_device``, migration 225);
* the instructions of a mobile call carry no card sentence and select no card help leaf;
* help has no ``cards`` area for that token, and a direct read answers as a name that never existed;
* the AI tool list carries no card tool, and the card API answers exactly as an unknown address (404);
* a PC call (or a call that does not say) is unchanged.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("TESTING", "1")
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-testing-only-32c")
os.environ.setdefault("ALLOWED_ORIGIN", "http://localhost")
os.environ.setdefault("CONTEXT", "/flowgate")
os.environ.setdefault("DB_TYPE", "sqlite3")

_SERVER_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_SERVER_DIR))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from flowgate.account.identity.tokens import client_device  # noqa: E402
from flowgate.ai.prompt.blocks import mention  # noqa: E402
from flowgate.ai.prompt.blocks.matrix import MentionFacts, select_mention  # noqa: E402
from flowgate.interaction.help import loader  # noqa: E402

CHAT_MODES = ("chat.read", "chat.execute", "chat.edit", "chat.edit_once")
LOCALES = ("ko", "en", "ja")
BASE = "https://example.invalid/flowgate/api/v1"
FLOW = "demo.test.0091"
CHAT = FLOW + ".0002-CH"
CARD_WORD = re.compile("카드|カード|card", re.IGNORECASE)
MOBILE = {"action_scope": "chat", "client_device": "mobile", "token_id": "tok_m", "group_id": FLOW}
DESKTOP = {"action_scope": "chat", "client_device": "desktop", "token_id": "tok_d", "group_id": FLOW}
UNTOLD = {"action_scope": "chat", "client_device": None, "token_id": "tok_u", "group_id": FLOW}


# -- the judgement ------------------------------------------------------------------

def test_only_a_mobile_chat_token_has_no_card_surface():
    assert client_device.hides_cards(MOBILE)
    assert not client_device.hides_cards(DESKTOP)
    assert not client_device.hides_cards(UNTOLD)
    # a card worker's token is never a chat token, whatever it carries
    assert not client_device.hides_cards({"action_scope": "edit", "client_device": "mobile"})
    assert not client_device.hides_cards(None)


def test_a_run_is_judged_by_its_own_value_then_by_its_token(monkeypatch):
    assert client_device.run_hides_cards({"action_scope": "chat", "client_device": "mobile"})
    assert not client_device.run_hides_cards({"action_scope": "chat", "client_device": "desktop"})
    assert not client_device.run_hides_cards({"action_scope": "edit", "client_device": "mobile"})
    assert not client_device.run_hides_cards(None)
    from flowgate.account.identity.repository import tokens as db_tokens
    monkeypatch.setattr(db_tokens, "get_by_id", lambda token_id: MOBILE if token_id == "tok_m" else DESKTOP)
    assert client_device.run_hides_cards({"action_scope": "chat", "token_id": "tok_m"})
    assert not client_device.run_hides_cards({"action_scope": "chat", "token_id": "tok_d"})


# -- the start route and the token ---------------------------------------------------

@pytest.fixture()
def route(monkeypatch):
    from flowgate.ai.invoke import routes as ai_invoke_routes
    from flowgate.interaction.chat.runtime import start_requests as chat_start_requests

    chat_start_requests.clear()
    monkeypatch.setattr(ai_invoke_routes, "verify_bearer",
                        lambda request: {"_is_user_jwt": True, "issued_to": "u_kim", "is_admin": True})
    monkeypatch.setattr(ai_invoke_routes, "db_projects", SimpleNamespace(get_by_id=lambda project: {"id": project}))
    monkeypatch.setattr(ai_invoke_routes.ai_invoke_service, "get_run_record", lambda run_id: {"status": "running"})
    calls: list[dict] = []

    def start_run(**kw):
        calls.append(kw)
        return {"ok": True, "run_id": f"aiv2_20261205_{len(calls):06d}", "status": "running"}

    monkeypatch.setattr(ai_invoke_routes.ai_invoke_service, "start_run", start_run)
    app = FastAPI()
    app.include_router(ai_invoke_routes.router)
    client = TestClient(app, raise_server_exceptions=False)

    def start(**extra):
        body = {"project": "demo", "module": "test", "group": "0091", "doc_ref": CHAT,
                "action_scope": "chat", "mode": "single", "provider_id": "aip_opus", **extra}
        return client.post("/api/v1/ai-invoke/start", json=body, headers={"Authorization": "Bearer tok"})

    yield SimpleNamespace(start=start, calls=calls)
    chat_start_requests.clear()


@pytest.mark.parametrize("device", ["mobile", "desktop"])
def test_a_chat_start_hands_its_screen_to_start_run(route, device):
    res = route.start(client_device=device)
    assert res.status_code == 200, res.text
    assert route.calls[-1]["client_device"] == device


def test_a_chat_start_that_does_not_say_is_unchanged(route):
    res = route.start()
    assert res.status_code == 200, res.text
    assert route.calls[-1]["client_device"] is None


@pytest.mark.parametrize("extra", [
    {"client_device": "watch"},
    {"client_device": ""},
    {"client_device": "mobile", "action_scope": "edit"},
])
def test_an_unknown_screen_or_another_scope_is_refused_before_any_run(route, extra):
    res = route.start(**extra)
    assert res.status_code == 422, res.text
    assert "client_device" in res.text
    assert route.calls == []


def test_the_token_row_keeps_the_screen(monkeypatch):
    """The INSERT names the column and binds the value (one placeholder per column)."""
    from flowgate.account.identity.repository import tokens as db_tokens
    seen = {}

    class Store:
        def _execute(self, sql, params):
            seen["sql"], seen["params"] = sql, params

    monkeypatch.setattr(db_tokens, "get_store", lambda: Store())
    monkeypatch.setattr(db_tokens, "_invalidate_token_cache", lambda: None)
    monkeypatch.setattr(db_tokens, "get_by_id", lambda token_id: {"token_id": token_id})
    db_tokens.create({"token_id": "tok_1", "hash": "h", "pepper_id": "p", "project": "demo", "action_scope": "chat",
                      "issued_to": "u", "created_at": "t", "expires_at": "t", "client_device": "mobile"})
    columns = seen["sql"].split("(", 1)[1].split(")", 1)[0]
    assert columns.rstrip().endswith("client_device")
    assert seen["sql"].count("?") == len(seen["params"]) == len(columns.split(","))
    assert seen["params"][-1] == "mobile"


@pytest.mark.parametrize("dialect", ["sqlite", "postgres", "mysql"])
def test_migration_225_adds_the_column_in_every_dialect(dialect):
    sql = (_SERVER_DIR / "sql" / "migrations" / dialect / "225_tokens_client_device.sql").read_text(encoding="utf-8")
    assert re.search(r"ALTER TABLE tokens ADD COLUMN (IF NOT EXISTS )?client_device", sql)


# -- the instructions ----------------------------------------------------------------

@pytest.mark.parametrize("mode", CHAT_MODES)
@pytest.mark.parametrize("unanswered", [None, True])
def test_a_mobile_mention_selects_no_card_leaf(mode, unanswered):
    facts = MentionFacts(mode=mode, cards=False, unanswered=unanswered, current_run=unanswered,
                         attachment_request=True, question_policy=True)
    first, more = select_mention(facts)
    names = first + more
    assert not [name for name in names if name.startswith("cards/") or name == "documents/edit"]
    # everything else is what the PC call selects
    pc_first, pc_more = select_mention(MentionFacts(mode=mode, unanswered=unanswered, current_run=unanswered,
                                                    attachment_request=True, question_policy=True))
    assert first == pc_first
    assert list(more) == [name for name in pc_more if not (name.startswith("cards/") or name == "documents/edit")]
    assert "cards/state" in pc_more
    if mode in ("chat.edit", "chat.edit_once"):
        assert "documents/edit_by_id" in more      # documents are still edited directly


@pytest.mark.parametrize("mode", CHAT_MODES)
@pytest.mark.parametrize("locale", LOCALES)
def test_a_mobile_template_has_no_card_sentence_and_no_substitute(mode, locale):
    item = loader.read_json(f"{locale}/mention/{mode}")
    body = item["body"]
    assert item["card_lines"], "every chat template marks its card sentences"
    for entry in item["card_lines"]:
        assert body.count(entry) == 1
    stripped = mention.without_card_lines(item)
    assert not CARD_WORD.search(stripped), stripped
    # nothing is put in their place: the mobile template is the PC one minus the marked text
    rebuilt = body
    for entry in item["card_lines"]:
        rebuilt = rebuilt.replace(entry, "")
    assert stripped == rebuilt
    assert CARD_WORD.search(body)                 # the PC template still carries them
    assert stripped.startswith("{{task_block}}\n") and "{{help_more}}" in stripped and "{{materials}}" in stripped


def test_a_reworded_template_cannot_silently_keep_a_card_sentence():
    with pytest.raises(loader.HelpContentError):
        mention.without_card_lines({"body": "a\nb", "card_lines": ["\nc"]})
    with pytest.raises(loader.HelpContentError):
        mention.without_card_lines({"body": "a\nb\nb", "card_lines": ["\nb"]})


@pytest.mark.parametrize("locale", LOCALES)
def test_the_edit_once_mode_block_of_a_mobile_call_does_not_name_cards(locale):
    from flowgate.ai.prompt.blocks.blocks.chat_mode import current_mode_section
    text = current_mode_section(source_access="read_write", one_shot_claimed=True, locale=locale, cards=False)
    assert not CARD_WORD.search(text)
    assert CARD_WORD.search(current_mode_section(source_access="read_write", one_shot_claimed=True, locale=locale))


def test_the_legacy_mention_sections_of_a_mobile_call_keep_only_cardless_tools(monkeypatch):
    from flowgate.ai.invoke import chat_run_hooks

    def tool(name):
        return {"name": name, "description": name, "schema": {"type": "object"}, "handler": lambda run, data: None,
                "cli_mention": lambda base, token, name=name: "section of " + name}

    monkeypatch.setattr(chat_run_hooks, "_handlers", {
        chat_run_hooks.PROVIDE_CHAT_TOOLS: lambda run: [tool("read_flow_canvas"), tool("run_command"),
                                                        tool("request_attachment_upload")]})
    sections = chat_run_hooks.chat_mention_sections(BASE, "tok", keep=client_device.CARDLESS_TOOLS)
    assert sections and not any(CARD_WORD.search(text) or "canvas" in text for text in sections)
    assert any("run_command" in text for text in sections)
    assert len(chat_run_hooks.chat_mention_sections(BASE, "tok")) > len(sections)


# -- help ----------------------------------------------------------------------------

def _ctx(token):
    return {"principal_kind": "worker", "project": "demo", "group_id": FLOW, "doc_id": CHAT, "doc_type": "CH",
            "action_scope": "chat", "tool_kind": "read", "source_mode": "remote", "reason": None, "locale": "ko",
            "base_url": BASE, "registry": {"kind": "read", "tools": [], "notes": []}, "continuous": False,
            "token_rec": token}


CARD_HELP = ("cards", "cards/state", "cards/ai_options", "cards/place", "cards/topology", "cards/planning",
             "cards/run", "cards/roles", "cards/questions", "cards/recovery", "conversation/recovery",
             "documents/edit", "question/register")


@pytest.mark.parametrize("name", CARD_HELP)
def test_help_has_no_card_item_for_a_mobile_chat(name):
    from flowgate.interaction.help.visibility import decide_visibility
    decision = decide_visibility(name, _ctx(MOBILE))
    unknown = decide_visibility("cards/no_such_leaf", _ctx(DESKTOP))
    # the very answer a name that never existed gets: no "mobile" reason, nothing to explain
    assert not decision.visible and decision == unknown


@pytest.mark.parametrize("token", [DESKTOP, UNTOLD])
def test_help_is_unchanged_for_a_pc_chat(token):
    from flowgate.interaction.help.visibility import decide_visibility, visible_names
    for name in ("cards", "cards/state", "cards/place", "documents/edit"):
        assert decide_visibility(name, _ctx(token)).visible, name
    assert "cards" in visible_names(_ctx(token))


def test_the_help_index_of_a_mobile_chat_lists_no_cards_area_and_keeps_the_rest():
    from flowgate.interaction.help.visibility import decide_visibility, visible_names
    names = visible_names(_ctx(MOBILE))
    assert "cards" not in names
    assert [name for name in visible_names(_ctx(DESKTOP)) if name != "cards"] == names
    for name in ("conversation/turn", "conversation/read", "documents/edit_by_id", "documents/list",
                 "attachments/link"):
        assert decide_visibility(name, _ctx(MOBILE)).visible, name


@pytest.mark.parametrize("locale", LOCALES)
def test_the_chat_attachment_rules_do_not_name_cards(locale):
    item = loader.read_json(f"{locale}/attachments/request_rules")
    assert not any(CARD_WORD.search(text) for text in loader.strings(item))


# -- the AI tool list and the card API -------------------------------------------------

def test_a_mobile_run_is_offered_no_card_tool():
    from flowgate.interaction.chat.session import integration
    base = {"action_scope": "chat", "chat_command_access": "edit", "chat_command_capability": True}
    mobile = {tool["name"] for tool in integration.provide_chat_tools({**base, "client_device": "mobile"})}
    desktop = {tool["name"] for tool in integration.provide_chat_tools({**base, "client_device": "desktop"})}
    assert mobile == set(client_device.CARDLESS_TOOLS)
    assert mobile < desktop
    assert {"place_flow_cards", "start_flow_run", "read_flow_canvas"} <= desktop - mobile


@pytest.fixture()
def api(monkeypatch):
    from flowgate.account.identity.tokens import service as token_service
    from flowgate.flow.card.document_edit.chat import routes as card_document_routes
    from flowgate.flow.graph.read import routes as graph_read_routes
    from flowgate.interaction.chat.control import routes as control_routes

    tokens = {"mobile": MOBILE, "desktop": DESKTOP}

    def verify(raw):
        if raw not in tokens:
            raise RuntimeError("invalid")
        return dict(tokens[raw])

    monkeypatch.setattr(token_service, "verify", verify)
    app = FastAPI()
    app.include_router(control_routes.router)
    app.include_router(graph_read_routes.router)
    app.include_router(card_document_routes.router, prefix="/api/v2")
    client = TestClient(app, raise_server_exceptions=False)

    def call(method, path, token):
        return client.request(method, path, headers={"Authorization": "Bearer " + token})

    return call


CARD_API = [
    ("POST", f"/api/v2/chat/flows/{FLOW}/cards"),
    ("POST", f"/api/v2/chat/flows/{FLOW}/runs"),
    ("GET", f"/api/v2/chat/flows/{FLOW}/ai-options"),
    ("GET", f"/api/v2/chat/flows/{FLOW}/nodes/n1/roles"),
    ("PATCH", f"/api/v2/chat/flows/{FLOW}/nodes/n1/roles"),
    ("GET", f"/api/v2/chat/flows/{FLOW}/recovery-basis"),
    ("POST", f"/api/v2/chat/flows/{FLOW}/nodes/n1/retry"),
    ("POST", f"/api/v2/chat/flows/{FLOW}/restart"),
    ("POST", f"/api/v2/chat/flows/{FLOW}/nodes/n1/discard"),
    ("DELETE", f"/api/v2/chat/flows/{FLOW}/nodes/n1/discard"),
    ("GET", f"/api/v2/ai/flows/{FLOW}/canvas"),
    ("GET", f"/api/v2/ai/flows/{FLOW}/runs/current"),
    ("GET", f"/api/v2/chat/flows/{FLOW}/nodes/n1/slots/brief/document"),
    ("POST", f"/api/v2/chat/flows/{FLOW}/nodes/n1/slots/brief/document/revisions"),
    ("GET", "/api/v2/chat/questions"),
    ("POST", f"/api/v2/chat/questions/{CHAT}/items/q1/answers"),
]


@pytest.mark.parametrize("method,path", CARD_API)
def test_the_card_api_answers_a_mobile_chat_as_an_unknown_address(api, method, path):
    res = api(method, path, "mobile")
    unknown = api("GET", "/api/v2/chat/no/such/address", "mobile")
    assert unknown.status_code == 404
    # byte-identical to an address that never existed: no code, no reason, nothing about the screen
    assert (res.status_code, res.content) == (unknown.status_code, unknown.content)


@pytest.mark.parametrize("method,path", CARD_API)
def test_the_card_api_still_reaches_its_own_authorization_for_a_pc_chat(api, method, path):
    res = api(method, path, "desktop")
    unknown = api("GET", "/api/v2/chat/no/such/address", "desktop")
    assert (res.status_code, res.content) != (unknown.status_code, unknown.content)


def test_the_document_routes_by_doc_id_are_not_guarded():
    from flowgate.flow.card.document_edit.chat import routes as card_document_routes
    guarded = {route.path for route in card_document_routes.router.routes
               if any(dep.call is client_device.guard for dep in route.dependant.dependencies)}
    assert guarded == {"/chat" + card_document_routes.BASE, "/chat" + card_document_routes.BASE + "/revisions",
                       "/chat/questions", "/chat/questions/{doc_id}/items/{item_id}/answers"}
