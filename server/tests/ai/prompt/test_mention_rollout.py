"""Mention template rollout: the off switch, missing evidence, broken help leaves and provider-time material."""
import json
import shutil

import pytest

from flowgate.account.identity.tokens import service as token_service
from flowgate.account.settings.system import source_mode
from flowgate.ai.prompt import terminal_prompt as terminal
from flowgate.ai.prompt.blocks import mention
from flowgate.ai.prompt.blocks.compose import compose
from flowgate.ai.prompt.blocks.matrix import MentionFacts, migrated_leaves, select_mention, transition_leaves
from flowgate.ai.prompt.mention import service
from flowgate.interaction.help import loader, visibility
from testkit import seed

BASE = "http://testserver/flowgate/api/v1"
CHAT_FACTS = MentionFacts(mode="chat.read", unanswered=False, current_run=False)
REASON = "verification_missing_or_failed"


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def passing_record(facts):
    first, more = select_mention(facts)
    rows = {name: {"visible": True, "response": True, "context": True}
            for name in set(first + more + transition_leaves(facts.mode))}
    return {"mode": facts.mode, "token_mode": facts.mode, "checked_at": "synthetic-only", "passed": True,
            "items": rows}


@pytest.fixture
def ready_root(tmp_path):
    """A copy of the real chat.read assets with the switch on and a passing evidence record."""
    for name in ("manifest", "aliases", "routes"):
        shutil.copy(loader.ROOT / f"{name}.json", tmp_path / f"{name}.json")
    for lang in ("ko", "en", "ja"):
        (tmp_path / lang / "mention").mkdir(parents=True)
        shutil.copy(loader.ROOT / lang / "mention" / "chat.read.json", tmp_path / lang / "mention" / "chat.read.json")
    write_json(tmp_path / "mention_rollout.json",
               {"chat.read": {"enabled": True, "verification": passing_record(CHAT_FACTS)}})
    return tmp_path


def help_context(holder, user, scope, locale="en"):
    issued = seed.tokens.issue_worker_token(holder, user, action_scope=scope)
    return visibility.resolve_context(token_service.verify(issued["raw_token"]), locale, BASE), issued


# -- the switch and the evidence ---------------------------------------------------------------------------------

@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
@pytest.mark.parametrize("mode", mention.MODES)
def test_a_switched_off_mode_returns_the_legacy_text_byte_for_byte(tmp_path, mode, locale):
    kind = "chat" if mode.startswith("chat.") else "first_write"
    facts = MentionFacts(mode, kind)
    legacy = compose(["opaque {doc_id}", "\u8cc7\u6599"], kind=kind, locale=locale)
    states = ({}, {mode: {}}, {mode: {"enabled": False, "verification": passing_record(facts)}})

    for state in states:
        write_json(tmp_path / "mention_rollout.json", state)
        result = mention.render_mention(legacy, facts=facts, values={}, context={}, locale=locale, root=tmp_path)

        assert result.text == legacy and result.fallback_reason == "switch_disabled" and result.values == {}


@pytest.mark.parametrize("change", [
    lambda row: row.pop("verification"),
    lambda row: row["verification"].update(passed=False),
    lambda row: row["verification"].update(mode="chat.edit"),
    lambda row: row["verification"].update(token_mode="card.read"),
    lambda row: row["verification"].pop("checked_at"),
    lambda row: row["verification"]["items"].pop("notices"),
    lambda row: row["verification"]["items"]["notices"].update(context=False),
], ids=["no_record", "not_passed", "other_mode", "card_probe", "no_time", "missing_item", "failed_flag"])
def test_an_enabled_mode_without_passing_evidence_falls_back_to_the_legacy_text(tmp_path, change):
    state = {"chat.read": {"enabled": True, "verification": passing_record(CHAT_FACTS)}}
    change(state["chat.read"])
    write_json(tmp_path / "mention_rollout.json", state)
    legacy = compose(["legacy"], kind="chat", locale="en")

    result = mention.render_mention(legacy, facts=CHAT_FACTS, values={}, context={}, locale="en", root=tmp_path)

    assert result.text == legacy and result.fallback_reason == REASON


@pytest.mark.parametrize("pending", ["ko", "en", "ja"])
def test_a_pending_template_of_any_locale_keeps_the_mode_off(ready_root, pending):
    write_json(ready_root / pending / "mention" / "chat.read.json", {"status": "pending"})
    legacy = compose(["legacy"], kind="chat", locale="en")

    result = mention.render_mention(legacy, facts=CHAT_FACTS, values={}, context={}, locale="en", root=ready_root)

    assert result.text == legacy and result.fallback_reason == f"template_pending:{pending}"


def test_a_missing_template_file_keeps_the_mode_off(ready_root):
    (ready_root / "ja" / "mention" / "chat.read.json").unlink()
    legacy = compose(["legacy"], kind="chat", locale="en")

    result = mention.render_mention(legacy, facts=CHAT_FACTS, values={}, context={}, locale="en", root=ready_root)

    assert result.text == legacy and result.fallback_reason == "invalid_asset:ja/mention/chat.read"


# -- decoded values and manifest context --------------------------------------------------------------------------

STATE_URL = {"url": "/nodes/{node_key}/discard"}


@pytest.mark.parametrize("name,body,unbound,expected", [
    ("question/register", {"url": "/q/{doc_id}/questions"}, (), True),
    ("question/register", {"url": "/q/{{doc_id}}/questions"}, (), True),
    ("question/register", {"url": "/q/actual/questions"}, (), False),
    ("question/register", {"nested": [{"text": "see {node_key}"}]}, (), True),
    ("question/register", {"{doc_id}": "braces in a key are not a value"}, (), False),
    ("question/register", {"policy": "the user wrote {question_policy} literally"}, (), False),
    ("question/register", {"text": 'quoted "rule"\npath\\next {unknown_name}'}, (), False),
    ("cards/state", STATE_URL, (), True),
    ("cards/state", STATE_URL, mention.unbound_for("chat.read"), False),
    ("cards/state", STATE_URL, mention.unbound_for("card.edit"), True),
])
def test_only_declared_context_placeholders_in_decoded_values_are_unresolved(name, body, unbound, expected):
    assert mention.unresolved_context(name, body, unbound) is expected


# -- the help leaves a mention names -------------------------------------------------------------------------------

def test_a_chat_token_keeps_every_required_leaf_in_the_new_order(conversation, admin_user):
    ctx, _ = help_context(conversation, admin_user, "chat")

    first, more, applied = mention.help_selection(CHAT_FACTS, ctx, "en")

    assert applied == "en" and first[:4] == select_mention(CHAT_FACTS)[0][:4]
    assert set(migrated_leaves(CHAT_FACTS)) <= set(first + more)
    assert "source_tools" in more and "cards/ai_options" in more


def test_local_source_mode_drops_only_the_optional_source_tools_leaf(flow, conversation, admin_user):
    source_mode.set_project_mode(flow["project_id"], "local")
    ctx, _ = help_context(conversation, admin_user, "chat")

    first, more, _ = mention.help_selection(CHAT_FACTS, ctx, "en")

    assert "source_tools" not in first + more and "cards/ai_options" in more
    assert set(migrated_leaves(CHAT_FACTS)) <= set(first + more)


def test_a_required_leaf_the_token_cannot_open_refuses_the_whole_selection(document, admin_user):
    ctx, _ = help_context(document, admin_user, "edit")

    with pytest.raises(loader.HelpContentError, match="unavailable_help:") as refused:
        mention.help_selection(CHAT_FACTS, ctx, "en")

    assert "conversation/read" in str(refused.value)


def test_a_mention_for_a_token_that_cannot_open_its_leaves_keeps_the_legacy_text(ready_root, document, admin_user):
    ctx, issued = help_context(document, admin_user, "edit")
    legacy = compose(["legacy"], kind="chat", locale="en")

    result = mention.render_mention(
        legacy, facts=CHAT_FACTS, values={"token": issued["raw_token"], "base_url": BASE}, context=ctx,
        locale="en", localized_values={"en": {"materials": "m"}, "ko": {"materials": "m"}}, root=ready_root)

    assert result.text == legacy and result.fallback_reason.startswith("unavailable_help:")


# -- material added when the provider is known ---------------------------------------------------------------------

def test_start_time_material_and_workspace_reach_the_delivered_prompt_once(flow, conversation, admin_user,
                                                                          ready_root):
    ctx, issued = help_context(conversation, admin_user, "chat")
    values = dict(token=issued["raw_token"], base_url=BASE, flow_id=flow["group_id"], flow_name="F1(Billing)",
                  doc_id=conversation["doc_id"], probe="probe-line", after_seq=0, idempotency_key="key-1")
    localized = {lang: {"materials": "ORIGINAL {{token}} material"} for lang in ("ko", "en", "ja")}
    legacy = compose(["legacy"], kind="chat", locale="en")

    result = mention.render_mention(legacy, facts=CHAT_FACTS, values=values, context=ctx, locale="en",
                                    localized_values=localized, root=ready_root)

    assert result.fallback_reason is None and result.locale == "en"
    _, task = terminal.split(result.text)
    decorated = service.add_card_materials(task, "Start-time {{workspace}} material")
    prompt = terminal.finalize(mention.provider_prompt(decorated, "provider-workspace"))
    assert prompt.startswith("## What to do now\n") and "flowgate-terminal-task" not in prompt
    assert prompt.count("Start-time {{workspace}} material") == 1 and prompt.count("ORIGINAL {{token}} material") == 1
    assert prompt.index("Start-time {{workspace}} material") < prompt.index("ORIGINAL {{token}} material")
    assert issued["raw_token"] in prompt and conversation["doc_id"] in prompt
