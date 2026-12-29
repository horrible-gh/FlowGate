"""The prompt block registry and the text of each shared block."""
import pytest

from flowgate.ai.prompt.blocks import registry
from flowgate.ai.prompt.blocks.blocks import (attachments, cards, chat_mode, conversation, documents,
                                              source_tools, submit)
from flowgate.ai.prompt.blocks.matrix import Facts, MentionFacts, select, select_mention, transition_leaves
from flowgate.ai.source import encoding_probe
from flowgate.interaction.help import loader
from flowgate.shared import commit_style
from testkit.seed.commit_styles import STYLE, default_words

BASE = "http://testserver/flowgate/api/v1"
EXPECTED = {
    "attachments.upload_request": "attachments/upload_request",
    "cards.case_self_check": "cards/test",
    "cards.evidence_delete_request": "cards/test",
    "cards.state": "cards/state",
    "chat.current_mode": None,
    "conversation.encoding": "conversation/encoding",
    "conversation.turn": "conversation/turn",
    "documents.lookup": "documents/partial",
    "documents.unreadable": "documents/unreadable",
    "documents.unreadable_answer": "documents/unreadable",
    "source_tools.crud": "source_tools",
    "submit.remote_cli": None,
    "submit.remote_cli_chat": None,
    "submit.remote_cli_q_answer": None,
}
READ_TOOLS = {"read", "grep", "glob", "stat", "diff", "log", "show", "merge_preview"}


def test_registry_lists_every_block_sorted():
    assert registry.names() == tuple(sorted(EXPECTED))


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_each_block_is_callable_always_visible_and_names_its_help_leaf(name):
    block = registry.get(name)

    assert block.name == name and callable(block.brief) and callable(block.detail)
    assert block.help_leaf == EXPECTED[name]
    assert block.visible(None) is True and block.visible({"action_scope": "chat"}) is True
    if block.help_leaf:
        assert loader.definition(loader.canonical(block.help_leaf)) is not None


def test_unknown_block_is_a_key_error():
    with pytest.raises(KeyError, match="unknown prompt block: nope"):
        registry.get("nope")
    with pytest.raises(KeyError):
        registry.brief("nope")


def test_registering_a_different_block_under_a_taken_name_fails_but_the_same_block_is_accepted():
    taken = registry.get("cards.state")

    with pytest.raises(ValueError, match="registered twice"):
        registry.register(registry.Block("cards.state", brief=str, detail=str))

    assert registry.register(taken) is taken and registry.get("cards.state") is taken


def test_brief_and_detail_call_the_block_renderers():
    assert registry.brief("cards.state", BASE) == cards.graph_state_read(BASE)
    assert registry.detail("attachments.upload_request", BASE, "tok") == attachments.upload_request_contract(BASE, "tok")
    assert registry.brief("documents.unreadable") == documents.BODY_UNREADABLE_RULES


def test_every_leaf_the_selection_tables_name_exists_in_the_help_manifest():
    names = {leaf for kind in ("new", "edit", "first_write", "first_work", "redo", "rework", "review", "workflow",
                               "sequence", "answer", "failure_origin", "prompt_copy")
             for leaf in select(Facts(kind))}
    names |= set(select(Facts("chat", True, True, True)))
    names |= {leaf for mode in ("chat.read", "chat.execute", "chat.edit", "chat.edit_once", "card.read", "card.edit")
              for leaf in transition_leaves(mode)}
    names |= {leaf for leaf in select_mention(MentionFacts(mode="card.edit", kind="edit", doc_type="TR",
                                                           design_template=True, authoring_guide=True))[0]
              + select_mention(MentionFacts(mode="card.edit", kind="edit", doc_type="TR", authoring_guide=True))[1]}

    missing = sorted(name for name in names if loader.definition(loader.canonical(name)) is None)

    assert missing == []


# -- documents ---------------------------------------------------------------

def test_document_lookup_brief_is_a_named_rule_five_reads_and_the_credential():
    lines = registry.brief("documents.lookup", BASE, "tok", project="p", doc_id="d")

    assert lines == [
        documents.UNREAD_BODY_NO_QUOTE_RULE,
        f"GET {BASE}/document/d/meta",
        f"GET {BASE}/document/d/outline",
        f"GET {BASE}/document/d/section?section_id=<section_id>",
        f"GET {BASE}/search/documents/content?q=<keyword>&project=p",
        f"GET {BASE}/help/items/documents/partial",
        f"GET {BASE}/help/items/documents/unreadable",
        "Authorization: Bearer tok",
    ]
    assert documents.BODY_UNREADABLE_RULES.count(documents.UNREAD_BODY_NO_QUOTE_RULE) == 1


def test_document_lookup_detail_lists_every_unreadable_rule_right_before_the_credential():
    lines = registry.detail("documents.lookup", BASE, "tok", project="p", doc_id="d")

    assert lines[0].startswith("Read only the document data you need")
    assert f"- Metadata without body: GET {BASE}/document/d/meta" in lines
    assert documents.SECTION_READ_RULE in lines
    rules = list(documents.BODY_UNREADABLE_RULES)
    assert lines[-1 - len(rules):-1] == rules and lines[-1] == "Authorization: Bearer tok"
    assert any(line.endswith("&project=p" + documents.CONTENT_SEARCH_OPTIONS) for line in lines)


def test_document_lookup_detail_defaults_and_rule_override():
    lines = documents.document_lookup_lines(BASE, "tok", rules=())

    assert f"- Metadata without body: GET {BASE}/document/<doc_id>/meta" in lines
    assert not set(documents.BODY_UNREADABLE_RULES) & set(lines)
    assert any("?q=<keyword>&include_matches=true" in line for line in lines)
    assert len(lines) < len(documents.document_lookup_lines(BASE, "tok")) < 40


def test_unreadable_answer_reference_points_at_the_lookup_rules():
    text = registry.brief("documents.unreadable_answer")

    assert text == documents.BODY_UNREADABLE_ANSWER_REFERENCE
    assert "[문서 조회 도구]" in text and "원문 미확인 상태의 추정" in text


# -- attachments and cards ------------------------------------------------------

def test_upload_request_contract_names_the_route_the_errors_and_the_credential():
    text = attachments.upload_request_contract(BASE + "/", "tok")

    assert text.startswith("## Attachment upload request\n---\n")
    assert f"POST {BASE}/attachment-requests" in text and "Authorization: Bearer tok" in text
    assert f"List shared files: GET {BASE}/flow/<this flow_id>/attachments (same Bearer)." in text
    for code in ("attachment_target_document_missing", "attachment_request_too_large",
                 "attachment_request_extension_blocked"):
        assert code in text


def test_upload_request_brief_is_a_shorter_pointer_to_the_help_leaves():
    brief = registry.brief("attachments.upload_request", BASE, "tok").splitlines()
    detail = registry.detail("attachments.upload_request", BASE, "tok").splitlines()

    assert brief[:2] == ["## Attachment upload request", "---"] and brief[2:7] == detail[2:7]
    assert brief[-3:] == [f"GET {BASE}/help/items/attachments/upload_request",
                          f"GET {BASE}/help/items/attachments/request_rules", "Authorization: Bearer tok"]
    assert len(brief) < len(detail)


@pytest.mark.parametrize("api_base", [BASE, BASE + "/", "http://testserver/flowgate"])
def test_graph_state_read_uses_the_v2_routes_of_the_same_host(api_base):
    text = cards.graph_state_read(api_base)

    assert text.splitlines()[:3] == ["[Bound Graph state read]",
                                     "GET http://testserver/flowgate/api/v2/ai/flows/{flow_id}/canvas",
                                     "GET http://testserver/flowgate/api/v2/ai/flows/{flow_id}/runs/current"]


# -- conversation -------------------------------------------------------------

def test_encoding_probe_paragraph_carries_the_probe_of_the_token_and_the_transport_rule():
    lines = registry.brief("conversation.encoding", "tok-a")

    assert encoding_probe.probe_for("tok-a") in lines
    assert lines == registry.detail("conversation.encoding", "tok-a")
    assert any("ASCII-only JSON" in line for line in lines)


@pytest.mark.parametrize("can_write,provider,present,absent", [
    (False, None, ["omit the field"], ["commit_message", "pinned provider name"]),
    (True, "Claude", ["commit_message_required", "pinned provider name"], ["omit the field"]),
])
def test_turn_submission_detail_follows_write_access_and_provider(can_write, provider, present, absent):
    lines = conversation.conversation_turn_submission_lines(
        api_base=BASE, doc_id="p.m.0001.0003-CH", raw_token="tok", token_id="tid", payload_lines=['{"body": "x"}'],
        can_write=can_write, provider=provider)
    text = "\n".join(lines)

    assert f"Submit: POST {BASE}/conversation/p.m.0001.0003-CH/turn" in text and '{"body": "x"}' in text
    assert f"Find files: GET {BASE}/flow/p.m.0001/attachments (same worker Bearer)." in text
    assert all(item in text for item in present) and not any(item in text for item in absent)


@pytest.mark.parametrize("can_write,provider,present,absent", [
    (False, None, ["If your model name is unknown, omit display_name."], ["commit_message is required"]),
    (True, "Claude", ["commit_message is required", "Keep the pinned provider name."],
     ["omit display_name"]),
])
def test_turn_brief_keeps_probe_payload_preview_and_help_pointers(can_write, provider, present, absent):
    lines = registry.brief("conversation.turn", api_base=BASE, doc_id="p.m.0001.0003-CH", raw_token="tok",
                           token_id="tid", payload_lines=['{"body": "x"}'], can_write=can_write, provider=provider)
    text = "\n".join(lines)

    assert '{"body": "x"}' in lines and encoding_probe.probe_for("tid") in lines
    assert 'Preview: add "dry_run": true to the same request; no registration or token consumption.' in lines
    assert f"GET {BASE}/help/items/conversation/turn" in lines and f"GET {BASE}/help/items/conversation/encoding" in lines
    assert all(item in text for item in present) and not any(item in text for item in absent)
    assert len(lines) < len(conversation.conversation_turn_submission_lines(
        api_base=BASE, doc_id="p.m.0001.0003-CH", raw_token="tok", token_id="tid", payload_lines=['{"body": "x"}'],
        can_write=can_write, provider=provider))


@pytest.mark.parametrize("build", [conversation.conversation_turn_submission_lines,
                                   lambda **call: registry.brief("conversation.turn", **call)], ids=["detail", "brief"])
def test_turn_rules_put_a_commit_message_style_in_the_place_of_the_default_format(build):
    call = {"api_base": BASE, "doc_id": "p.m.0001.0003-CH", "raw_token": "tok", "token_id": "tid",
            "payload_lines": ['{"body": "x"}'], "can_write": True, "provider": None}
    default, styled = "\n".join(build(**call)), "\n".join(build(**call, commit_style=STYLE, locale="ja"))

    assert default_words(default) and default_words(styled) == []
    assert styled.endswith(commit_style.section(STYLE, "ja")) and "Do not commit yourself" in styled
    assert build(**{**call, "can_write": False}, commit_style=STYLE) == build(**{**call, "can_write": False})


# -- current mode ---------------------------------------------------------------

TITLES = {"ko": "현재 모드", "en": "Current mode", "ja": "現在のモード"}
LABELS = {"ko": {"read": "읽기", "execute": "실행", "edit": "편집", "edit_once": "1회 편집"},
          "en": {"read": "Read", "execute": "Execute", "edit": "Edit", "edit_once": "Edit once"},
          "ja": {"read": "読み取り", "execute": "実行", "edit": "編集", "edit_once": "一回編集"}}


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
@pytest.mark.parametrize("source,command,claimed,mode", [
    ("read", None, False, "read"),
    ("read", "execute", False, "execute"),
    ("read_write", None, False, "edit"),
    ("read_write", None, True, "edit_once"),
    ("read", None, True, "read"),
    (None, "execute", True, "read"),
    ("read_write", "execute", False, "edit"),
])
def test_current_mode_is_derived_from_the_grant_never_from_the_claim(locale, source, command, claimed, mode):
    text = registry.brief("chat.current_mode", source_access=source, command_access=command,
                          one_shot_claimed=claimed, locale=locale)

    lines = text.splitlines()
    assert lines[:3] == [f"## {TITLES[locale]}", "---", LABELS[locale][mode]]
    assert ("chat_command_execute_mode_denied" in text) is (mode == "execute")
    assert text == registry.detail("chat.current_mode", source_access=source, command_access=command,
                                   one_shot_claimed=claimed, locale=locale)


def test_current_mode_edit_once_adds_its_one_invocation_note_only_there():
    once = chat_mode.current_mode_section(source_access="read_write", one_shot_claimed=True, locale="en")
    plain = chat_mode.current_mode_section(source_access="read_write", locale="en")

    assert once.endswith("the calls made when they stop may edit too, and the mode is read once that work is done.")
    assert "Editing is allowed for this one answer only" in once and "Editing is allowed for this one" not in plain
    assert chat_mode.current_mode_section(source_access="read", command_access="execute").endswith(
        chat_mode.EXECUTE_MODE_NOTE)


def test_current_mode_with_an_unsupported_locale_is_english():
    text = chat_mode.current_mode_section(source_access="read", locale="fr")

    assert text.splitlines()[0] == "## Current mode"


# -- remote CLI contracts -------------------------------------------------------

@pytest.mark.parametrize("name,table,heading", [
    ("submit.remote_cli", submit.REMOTE_CLI_TRANSPORT, "## Remote CLI execution contract\n---\n"),
    ("submit.remote_cli_chat", submit.REMOTE_CLI_CHAT_TRANSPORT, "## Remote CLI execution contract\n---\n"),
    ("submit.remote_cli_q_answer", submit.REMOTE_CLI_Q_ANSWER_TRANSPORT, "## Remote CLI Q answer transport\n"),
])
def test_remote_cli_contract_is_served_per_locale_and_refuses_an_unknown_locale(name, table, heading):
    assert set(table) == {"ko", "en", "ja"}
    assert registry.brief(name, "en") == table["en"] and table["en"].startswith(heading)
    assert registry.detail(name, "ja") == table["ja"] and registry.brief(name) == table["ko"]
    assert all("FLOWGATE_TOKEN" in text for text in table.values())
    assert all("curl -H @.flowgate-auth-header" in text for text in table.values())
    with pytest.raises(KeyError):
        registry.brief(name, "fr")


# -- source tools -------------------------------------------------------------------

def tool_names(lines):
    label = next(line for line in lines if line.split(":")[0] in ("Tools", "도구", "ツール"))
    return label.split(": ", 1)[1].split(", ")


@pytest.mark.parametrize("action_scope,step_type", [
    ("new", "TR"), ("edit", "TR"),
])
def test_mutating_step_types_get_the_write_tools(action_scope, step_type):
    lines = source_tools.remote_source_crud_lines(BASE, "tok", step_type, action_scope=action_scope, locale="en")

    names = tool_names(lines)
    assert {"read", "grep", "glob", "write", "patch", "remove"} <= set(names)
    assert "resolve_base_dirty" not in names
    assert lines[0] == f"As your first action, call GET {BASE}/help/tools to learn how each tool is used."
    assert lines[3] == "Authorization: Bearer tok" and lines[4] == f"Per-tool detail: GET {BASE}/help/tools/{{name}}"
    assert len(lines) == 5


@pytest.mark.parametrize("action_scope,step_type", [
    ("new", "N"), ("new", "NR"), ("new", "T"), ("new", "D"), ("edit", "N"), ("edit", None),
    ("review", "TR"), ("workflow_decide", "R"), ("chat", "CH"), ("resolve_conflict", "TR"),
    ("new", "TRX"), ("new", "TSR"), ("new", "TS"), ("edit", "TS"),  # TS and TSR may no longer change source
])
def test_other_steps_and_read_scopes_get_the_read_tools_only(action_scope, step_type):
    names = tool_names(source_tools.remote_source_crud_lines(BASE, "tok", step_type, action_scope=action_scope))

    assert {"read", "grep", "glob"} <= set(names) and set(names) <= READ_TOOLS


@pytest.mark.parametrize("action_scope", ["workflow_sequence_edit", "test_run", "unknown_scope"])
def test_scopes_without_tools_get_no_section_at_all(action_scope):
    assert source_tools.remote_source_crud_lines(BASE, "tok", "TR", action_scope=action_scope) == []
    assert registry.brief("source_tools.crud", BASE, "tok", "TR", action_scope=action_scope) == []


def test_section_without_a_token_is_empty():
    assert source_tools.remote_source_crud_lines(BASE, "", "TR") == []


def test_resolve_base_dirty_scope_alone_is_offered_the_base_dirty_tool():
    scoped = tool_names(source_tools.remote_source_crud_lines(BASE, "tok", None, action_scope="resolve_base_dirty"))
    plain = tool_names(source_tools.remote_source_crud_lines(BASE, "tok", "TR", action_scope="new"))

    assert "resolve_base_dirty" in scoped and "resolve_base_dirty" not in plain


def test_explicit_kind_overrides_the_step_judgement_and_none_offers_nothing():
    chat_write = tool_names(source_tools.remote_source_crud_lines(
        BASE, "tok", "CH", action_scope="chat", kind="read_write"))

    assert {"write", "patch"} <= set(chat_write)
    assert source_tools.remote_source_crud_lines(BASE, "tok", "CH", action_scope="chat", kind="none") == []


@pytest.mark.parametrize("locale,label,first", [
    ("ko", "도구", "첫 행동으로 GET {url} 를 호출해"), ("en", "Tools", "As your first action, call GET {url}"),
    ("ja", "ツール", "最初の行動として GET {url} を呼び出し"), ("fr", "도구", "첫 행동으로 GET {url} 를 호출해"),
])
def test_tool_section_follows_the_worker_locale_with_korean_fallback(locale, label, first):
    lines = source_tools.remote_source_crud_lines(BASE, "tok", "N", locale=locale)

    assert lines[2].startswith(label + ": ") and lines[0].startswith(first.format(url=f"{BASE}/help/tools"))


def test_brief_drops_only_the_first_action_line():
    full = source_tools.remote_source_crud_lines(BASE, "tok", "TR", action_scope="new")

    assert source_tools.source_tools_brief(BASE, "tok", "TR", action_scope="new") == full[1:]
    assert source_tools.source_tools_brief(BASE, "", "TR") == []
