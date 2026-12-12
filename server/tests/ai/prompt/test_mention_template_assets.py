"""The mention template assets and rollout: contracts per mode and locale, gates, help selection of a live chat token."""
import pytest

from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.prompt import invoke_mention
from flowgate.ai.prompt.blocks import mention as templates
from flowgate.ai.prompt.blocks.compose import compose
from flowgate.ai.prompt.blocks.matrix import MentionFacts, migrated_leaves, select_mention, transition_leaves
from flowgate.interaction.help import loader, visibility

BASE = "http://testserver/flowgate/api/v1"
LOCALES = ("ko", "en", "ja")
OPTIONAL = {"source_tools", "cards/ai_options"}
ROLLOUT = loader.read_json("mention_rollout")
DISABLED = [mode for mode in templates.MODES if not ROLLOUT.get(mode, {}).get("enabled")]
ENABLED = [mode for mode in templates.MODES if ROLLOUT.get(mode, {}).get("enabled")]


@pytest.mark.parametrize("locale", LOCALES)
@pytest.mark.parametrize("mode", templates.MODES)
def test_every_mode_has_a_ready_asset_in_every_locale(mode, locale):
    asset, applied, reasons = loader.load_mention(mode, locale)

    assert asset is not None and applied == locale and not reasons


@pytest.mark.parametrize("locale", LOCALES)
@pytest.mark.parametrize("mode", templates.MODES)
def test_asset_puts_the_task_first_and_the_materials_last_and_fills_every_required_value(mode, locale):
    asset, applied, reasons = loader.load_mention(mode, locale)
    assert applied == locale and not reasons
    body = asset["body"]
    assert body.startswith("{{task_block}}\n") and body.count("{{task_block}}") == 1
    assert body.endswith("{{materials}}")
    spec = loader.definition("mention/" + mode)
    routes = loader.read_json("routes")
    values = {name: "value-" + name for name in spec["required"]}
    values.update(base_url="https://example.invalid/api/v1", materials="{{token}} original text")

    text = templates.render_body(body, spec, values, routes)

    assert text.startswith(values["task_block"] + "\n") and text.endswith(values["materials"])
    assert values["doc_id"] in text
    assert "GET https://example.invalid/api/v1/help" in text
    for name in spec["required"]:
        with pytest.raises(loader.HelpContentError, match="missing_values:" + name):
            templates.render_body(body, spec, {key: value for key, value in values.items() if key != name}, routes)


def test_a_zero_value_keeps_its_line_and_an_original_field_is_never_expanded():
    spec = {"required": ["doc_id"], "placeholders": {"doc_id": "neutral", "revision_no": "neutral",
                                                     "materials": "original", "workspace": "system"}}

    text = templates.render_body(
        "id={{doc_id}}\nrevision={{revision_no}}\nworkspace={{workspace}}\n{{materials}}", spec,
        {"doc_id": "D", "revision_no": 0, "materials": "{{workspace}} user text", "base_url": "base"}, {})

    assert text == "id=D\nrevision=0\n{{workspace}} user text"


@pytest.mark.parametrize("locale", LOCALES)
@pytest.mark.parametrize("mode", DISABLED)
def test_a_switched_off_mode_returns_the_legacy_text_byte_for_byte_and_logs_nothing(mode, locale, caplog):
    legacy = compose(["opaque {doc_id}", "keep {{token}}"], kind="first_write", locale=locale)

    with caplog.at_level("WARNING", logger=templates.logger.name):
        result = templates.render_mention(legacy, facts=MentionFacts(mode, "first_write"), values={}, context={},
                                          locale=locale)

    assert result.text == legacy and result.fallback_reason == "switch_disabled"
    assert not caplog.text


def test_an_unsupported_mode_is_logged_without_any_value(caplog):
    legacy = compose(["A"], kind="new", locale="en")

    with caplog.at_level("WARNING", logger=templates.logger.name):
        result = templates.render_mention(legacy, facts=MentionFacts(mode="bogus"), values={"token": "secret-tok"},
                                          context={}, locale="en")

    assert result.fallback_reason == "unsupported_mode"
    assert "mode=bogus" in caplog.text and "reason=unsupported_mode" in caplog.text
    assert "secret-tok" not in caplog.text


@pytest.mark.parametrize("mode", ENABLED)
def test_a_switched_on_mode_carries_a_complete_passing_verification(mode):
    record = ROLLOUT[mode]["verification"]

    assert record["passed"] is True and record["mode"] == mode and record["checked_at"]
    assert templates.probe_covers(record["token_mode"], mode)
    assert set(transition_leaves(mode)) <= set(record["items"])
    assert all(row.get(key) is True for row in record["items"].values() for key in ("visible", "response", "context"))


def test_chat_slots_of_a_route_are_unbound_in_chat_but_missing_context_elsewhere():
    content = {"url": "/flows/f/nodes/{node_key}/basis"}

    assert templates.unresolved_context("cards/recovery", content) is True
    assert templates.unresolved_context("cards/recovery", content, templates.unbound_for("chat.read")) is False
    assert templates.unresolved_context("cards/recovery", {"url": "/docs/{doc_id}"},
                                        templates.unbound_for("chat.read")) is True


def test_help_selection_of_a_live_chat_token_keeps_every_required_leaf(chat_token):
    context = visibility.resolve_context(token_service.verify(chat_token["raw_token"]), "en", BASE)
    facts = MentionFacts(mode="chat.read", unanswered=False, current_run=False)
    selected_first, selected_more = select_mention(facts)

    first, more, locale = templates.help_selection(facts, context, "en")

    assert locale == "en"
    assert set(migrated_leaves(facts)) <= set(first + more)
    assert set(selected_first + selected_more) - set(first + more) <= OPTIONAL
    assert first == tuple(name for name in selected_first if name in first)


def test_chat_mention_of_a_live_token_opens_with_the_task_block_in_korean(flow, conversation, admin_user, chat_token):
    text = invoke_mention.build_conversation_mention(
        doc_id=conversation["doc_id"], project=flow["project_id"], module="none", group_name=flow["group_id"],
        raw_token=chat_token["raw_token"], token_id=chat_token["token_id"], api_base_url=BASE,
        user_id=admin_user["user_id"], source_access="read", locale="ko")

    assert text.splitlines()[0] == "## \uc9c0\uae08 \ud560 \uc77c"
    assert f"{BASE}/help" in text and chat_token["raw_token"] in text
