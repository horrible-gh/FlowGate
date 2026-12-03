"""F137: a chat AI finds how to discard a card in every chat mode.

The compact chat mention lists help leaf names only, so the discard addresses live in ``cards/state`` (a leaf every
chat mode already selects and whose rollout evidence already exists) and each chat mention template names it on one
line. Before this, the discard guidance only reached the legacy CLI mention, which the compact mention never reaches,
and a chat AI answered that help had no discard."""
from __future__ import annotations

import json

import pytest

from flowgate.ai.prompt.blocks import mention
from flowgate.ai.prompt.blocks.matrix import MentionFacts, migrated_leaves, select_mention
from flowgate.interaction.help import loader, render
from flowgate.interaction.help.fill import fill

CHAT_MODES = ("chat.read", "chat.execute", "chat.edit", "chat.edit_once")
LOCALES = ("ko", "en", "ja")
BASE = "https://example.invalid/flowgate/api/v1"
FLOW = "demo.test.0001"


def _ctx(locale):
    return {"principal_kind": "worker", "project": "demo", "group_id": FLOW,
            "doc_id": FLOW + ".0002-CH", "doc_type": "CH", "action_scope": "chat",
            "tool_kind": "read", "source_mode": "remote", "reason": None, "locale": locale,
            "base_url": BASE, "registry": {"kind": "read", "tools": [], "notes": []},
            "continuous": False, "token_rec": {}}


@pytest.fixture(autouse=True)
def policy(monkeypatch):
    from flowgate.workspace.question import policy as question_policy
    monkeypatch.setattr(question_policy, "text", lambda *a, **k: "")


@pytest.mark.parametrize("mode", CHAT_MODES)
def test_every_chat_mode_selects_cards_state_as_a_required_leaf(mode):
    first, more = select_mention(MentionFacts(mode=mode))
    assert "cards/state" in first + more
    assert "cards/state" in migrated_leaves(MentionFacts(mode=mode))


def test_the_rollout_evidence_still_covers_every_chat_mode():
    """No new leaf: the compact mention keeps its verified record and does not fall back to the legacy text."""
    rollout = loader.read_json("mention_rollout")
    for mode in CHAT_MODES:
        facts = MentionFacts(mode=mode, attachment_request=True, question_policy=True)
        first, more = select_mention(facts)
        items = rollout[mode]["verification"]["items"]
        assert set(first + more + mention.transition_leaves(mode)) <= set(items), mode


@pytest.mark.parametrize("locale", LOCALES)
def test_cards_state_names_both_discard_addresses(locale):
    item, applied, _ = loader.load_item("cards/state", locale)
    assert applied == locale
    assert item["request"]["discard"] == "{{route:cards.discard}}"
    assert item["request"]["discard_cancel"] == "{{route:cards.discard_cancel}}"
    content, _ = fill(item, loader.definition("cards/state"), {"flow_id": FLOW},
                      loader.read_json("routes"), BASE)
    url = f"https://example.invalid/flowgate/api/v2/chat/flows/{FLOW}/nodes/{{node_key}}/discard"
    assert content["request"]["discard"] == "POST " + url
    assert content["request"]["discard_cancel"] == "DELETE " + url
    assert "graph_discard_done_node" in content["errors"]
    assert not mention.unresolved_context("cards/state", content, mention.unbound_for("chat.read"))


@pytest.mark.parametrize("locale", LOCALES)
def test_help_http_serves_the_discard_addresses_for_this_flow(locale):
    items, unavailable = render.build_bulk(["cards/state"], _ctx(locale))
    assert not unavailable
    request = items[0]["content"]["request"]
    assert request["discard"].startswith("POST ") and f"/api/v2/chat/flows/{FLOW}/nodes/" in request["discard"]
    assert request["discard_cancel"].startswith("DELETE ")


def test_the_help_routes_are_the_chat_discard_routes():
    from flowgate.interaction.chat.control.routes import router
    served = {(m, r.path) for r in router.routes for m in getattr(r, "methods", ())}
    routes = loader.read_json("routes")
    for name in ("cards.discard", "cards.discard_cancel"):
        route = routes[name]
        assert route["api"] == "v2/chat"
        assert (route["method"], "/api/v2/chat" + route["path"]) in served, name


@pytest.mark.parametrize("mode", CHAT_MODES)
@pytest.mark.parametrize("locale", LOCALES)
def test_every_chat_mention_template_points_discard_to_cards_state(mode, locale):
    body = loader.read_json(f"{locale}/mention/{mode}")["body"]
    line = next(text for text in body.splitlines() if "discard" in text)
    assert "cards/state" in line
    assert body.index("{{help_more}}") < body.index(line)
    json.dumps(body)  # stays a plain string asset


@pytest.mark.parametrize("can_write", [False, True])
def test_the_legacy_cli_section_points_discard_to_cards_state(can_write):
    """The legacy CLI mention (fallback) carries a help pointer, not a second Bearer or a raw ``{flow_id}``."""
    from flowgate.ai.prompt import prompt_selection as selection
    from flowgate.interaction.chat.control import discard_tools
    selected = selection.select_chat_guidance([dict(d) for d in discard_tools.descriptors()],
                                              selection.ChatSituation(can_write, False, False))
    discard = next(tool for tool in selected if tool["name"] == discard_tools.DISCARD_TOOL)
    assert discard["prompt_visible"]
    text = discard["cli_mention"](BASE, "secret-token")
    assert text.endswith(BASE + "/help/items/cards/state")
    assert "{flow_id}" not in text and "secret-token" not in text
