"""The chat mention's reading, lookup and provider sections around the turn contract (CLI fallback text)."""
import json

import pytest

from config import settings  # noqa: F401  (the first import of config mirrors FLOWGATE_* into the environment)
from flowgate.account.settings.system import source_mode
from flowgate.ai.prompt import display_names, invoke_mention as mention
from flowgate.ai.prompt import terminal_prompt

BASE = "http://testserver/flowgate/api/v1"
READ_TOOLS = {"read", "grep", "glob", "stat", "diff", "log", "show", "merge_preview"}
CONSUMES = "Submitting your turn consumes this token, so finish all reading and searching first."
# A token the service cannot verify keeps the mention on its full CLI text instead of the compact template.
FAKE_TOKEN = "not-a-real-token"


def chat_mention(flow, conversation, admin_user, **over):
    args = dict(doc_id=conversation["doc_id"], project=flow["project_id"], module="none", group_name=flow["group_id"],
                raw_token=FAKE_TOKEN, token_id="tok-turn", api_base_url=BASE, user_id=admin_user["user_id"],
                source_access="read", locale="en")
    return mention.build_conversation_mention(**{**args, **over})


def section(text, header):
    start = text.index(f"## {header}\n---\n")
    end = text.find("\n\n## ", start + 1)
    return text[start:] if end < 0 else text[start:end]


def set_source_mode(flow, mode):
    source_mode.set_project_mode(flow["project_id"], mode)


# -- reading before the turn ------------------------------------------------------------------------------------

@pytest.mark.parametrize("locale,english", [("en", True), ("ja", True), ("ko", False), ("fr", False)])
def test_reread_instruction_precedes_the_submit_address_and_follows_the_locale(
        flow, conversation, admin_user, locale, english):
    text = chat_mention(flow, conversation, admin_user, locale=locale)

    reread = next(line for line in text.splitlines() if "next_after_seq" in line and "based_on_seq" in line)
    assert text.index(reread) < text.index("Submit: POST")
    assert ("Immediately before submitting, reread the same conversation endpoint" in reread) is english
    assert "through_seq" in reread and "head_seq" in reread
    assert ("after each major stage" in text) is english
    assert "When paging this selected context, keep through_seq and limit" in text


def test_chat_mention_has_no_chat_role_text_and_no_full_body_contract(flow, conversation, admin_user):
    text = chat_mention(flow, conversation, admin_user)

    for gone in ("You are a participant in an ongoing conversation", "This is a chat", "no document headers",
                 "Just talk", "/document?doc_id=", "COMPLETE body"):
        assert gone not in text
    assert "Read the conversation context selected for this invocation" in text


def test_turn_contract_is_brief_and_points_at_its_help_leaves(flow, conversation, admin_user):
    text = chat_mention(flow, conversation, admin_user)

    assert "based_on_seq: send head_seq from your last read, never a guess." in text
    assert f"GET {BASE}/help/items/conversation/turn" in text
    assert f"GET {BASE}/help/items/conversation/encoding" in text
    assert '"dry_run": true' in text


@pytest.mark.parametrize("api_base", ["http://192.168.0.9:8088/flowgate/api/v1",
                                      "http://192.168.0.9:8088/flowgate/api/v1/"])
def test_absolute_host_survives_into_every_address(flow, conversation, admin_user, api_base):
    text = chat_mention(flow, conversation, admin_user, api_base_url=api_base)

    doc_id = conversation["doc_id"]
    root = "http://192.168.0.9:8088/flowgate/api/v1"
    assert f"GET {root}/conversation/{doc_id}/turns?after_seq=0&include_head=1" in text
    assert f"Submit: POST {root}/conversation/{doc_id}/turn" in text
    assert "//conversation/" not in text


# -- the pinned provider ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("provider", [None, "Claude Opus", "we(ird)name"])
def test_provider_decides_which_display_name_sentence_the_worker_reads(flow, conversation, admin_user, provider):
    text = chat_mention(flow, conversation, admin_user, provider=provider, provider_id="cx_claude_opus")

    assert ("Keep the pinned provider name." in text) is bool(provider)
    assert ("If your model name is unknown, omit display_name." in text) is (not provider)
    assert ('"display_name": "<your model name>"' in text) is (not provider)
    if provider:
        assert f'"display_name": {json.dumps(provider)}' in text
        assert "<your model name>" not in text


def test_provider_name_with_a_quote_is_escaped_inside_the_json_payload(flow, conversation, admin_user):
    text = chat_mention(flow, conversation, admin_user, provider='Say "hi"')

    assert '"display_name": "Say \\"hi\\""' in text


# -- source and document lookup ---------------------------------------------------------------------------------

@pytest.mark.parametrize("source_access,writes", [("read", False), ("read_write", True)])
def test_remote_mode_offers_the_source_tools_of_the_grant(flow, conversation, admin_user, source_access, writes):
    set_source_mode(flow, "remote")

    text = chat_mention(flow, conversation, admin_user, source_access=source_access)

    block = section(text, "Remote project source CRUD")
    listed = next(line for line in block.splitlines() if line.startswith("Tools: "))
    names = set(listed[len("Tools: "):].split(", "))
    assert {"read", "grep", "glob"} <= names
    assert ({"write", "patch"} <= names) is writes
    assert writes or names <= READ_TOOLS
    assert f"{BASE}/help/tools/{{name}}" in block


def test_remote_mode_tells_the_worker_not_to_guess_local_paths(flow, conversation, admin_user):
    set_source_mode(flow, "remote")

    text = chat_mention(flow, conversation, admin_user)

    assert "Source paths are relative to the project source root" in text
    assert "guess local absolute paths" in text
    assert "/source-path" not in text


def test_local_mode_drops_the_source_apis_but_keeps_the_lookup_rules(flow, conversation, admin_user):
    set_source_mode(flow, "local")

    text = chat_mention(flow, conversation, admin_user)

    assert "Remote project source CRUD" not in text
    assert "/help/tools" not in text and "source root" not in text and "guess local absolute paths" not in text
    assert f"GET {BASE}/search/documents?q=<keyword>&project={flow['project_id']}" in text
    assert section(text, "Document search and lookup rules").endswith(CONSUMES)


@pytest.mark.parametrize("mode", ["remote", "local"])
def test_document_search_is_pinned_to_the_token_project_and_flow(flow, conversation, admin_user, mode):
    set_source_mode(flow, mode)
    project, group = flow["project_id"], flow["group_id"]

    text = chat_mention(flow, conversation, admin_user)

    assert f"GET {BASE}/search/documents?q=<keyword>&project={project}" in text
    assert f"GET {BASE}/search/documents/content?q=<keyword>&project={project}" in text
    assert f"GET {BASE}/list/groups/{group}/documents?limit=5" in text


@pytest.mark.parametrize("mode", ["remote", "local"])
def test_submission_json_stays_before_the_lookup_rules_that_close_the_mention(
        flow, conversation, admin_user, mode):
    set_source_mode(flow, mode)

    text = chat_mention(flow, conversation, admin_user)

    body = terminal_prompt.split(text)[0]
    submit = body[body.index("Submit: POST"):]
    assert '"idempotency_key": "tok-turn"' in submit.split("## Document search and lookup rules")[0]
    assert body.index("Submit: POST") < body.index("## Document search and lookup rules")
    rules = section(body, "Document search and lookup rules")
    assert rules.splitlines()[-1] == CONSUMES
    assert rules.count("consumes this token") == 1


# -- the bound Flow's name ----------------------------------------------------------------------------------------

def test_flow_without_a_readable_name_is_called_by_its_number_only(flow, conversation, admin_user):
    project_key = flow["project_id"]
    group = f"{project_key}.none.0068"

    text = chat_mention(flow, conversation, admin_user, group_name=group)

    assert f"Bound flow_id: {group} = F68 (full id {project_key}.none.F68)." in text


def test_flow_with_a_name_is_called_by_number_and_name(flow, conversation, admin_user):
    group = flow["group_id"]
    project_key, module_key, number = group.rsplit(".", 2)

    text = chat_mention(flow, conversation, admin_user)

    assert f"Bound flow_id: {group} = F{int(number)}(Billing) (full id {project_key}.{module_key}.F{int(number)})." in text
    assert text.count(display_names.NAMING_RULE) == 1
    assert "(also takes F77 / F77-12; answers flow_ref, flow_name)" in text
