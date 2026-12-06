"""The "Remote project source CRUD" section of a worker mention: what it names, where it sits, who gets it."""
import pytest

from flowgate.account.settings.system import source_mode
from flowgate.ai.prompt.blocks.blocks import source_tools
from flowgate.ai.prompt.mention import service
from flowgate.ai.source.tools import registry as tool_registry
from testkit.seed.ai_prompt import BASE, chat_mention, headers

HEADER = "## Remote project source CRUD"
READ = "read, grep, glob, stat, diff, log, show, merge_preview"
READ_WRITE = READ + ", write, patch, move, remove"


def build(args, **over):
    return service.build_mention(**{**args, **over})


def edit(args, **over):
    return build(args, action_scope="edit", parent_revision_no=3, parent_content_state="readable", **over)


def section(text, header="Remote project source CRUD"):
    """The section body; it may run on into a following line block that has no heading (the Self-check budget)."""
    start = text.index(f"## {header}\n---\n") + len(f"## {header}\n---\n")
    end = text.find("\n\n## ", start)
    return text[start:] if end < 0 else text[start:end]


def test_section_carries_the_fallback_facts_then_the_self_check_budget(mention_args):
    tool_block, separator, budget = section(build(mention_args)).partition("\n\n")

    body = tool_block.splitlines()
    assert len(body) == 4
    assert body[0].startswith("\ub514\uc2a4\ud06c\uc758 \ud504\ub85c\uc81d\ud2b8 \uc18c\uc2a4\ub97c \uc9c1\uc811")
    assert body[1] == "\ub3c4\uad6c: " + READ_WRITE
    assert body[2] == "Authorization: Bearer tok-mention"
    assert body[3] == f"\ub3c4\uad6c\ubcc4 \uc0c1\uc138: GET {BASE}/help/tools/{{name}}"
    assert separator == "\n\n" and len(budget.splitlines()) == 1 and budget.startswith("Self-check: ")


def test_no_disk_edit_line_sits_right_before_the_tool_names_and_help_is_not_forced(mention_args):
    body = section(build(mention_args, locale="en")).splitlines()

    assert body[0].startswith("Do not edit the project source on disk directly")
    assert body[1] == "Tools: " + READ_WRITE
    assert not any(line.startswith("As your first action") for line in body)
    assert f"Per-tool detail: GET {BASE}/help/tools/{{name}}" in body


@pytest.mark.parametrize("locale,label", [
    ("ko", "\ub3c4\uad6c"),
    ("ja", "\u30c4\u30fc\u30eb"),
    ("en", "Tools"),
    ("zh", "\ub3c4\uad6c"),
])
def test_tool_label_follows_the_worker_locale_with_korean_fallback(mention_args, locale, label):
    assert f"{label}: {READ_WRITE}" in section(build(mention_args, locale=locale))


@pytest.mark.parametrize("head_type,expected", [
    ("T", READ),
    ("TR", READ_WRITE),
    ("TSR", READ_WRITE),
    ("TS", READ_WRITE),
    ("NR", READ),
    ("D", READ),
])
def test_tool_list_follows_the_step_type(mention_args, head_type, expected):
    assert f"Tools: {expected}\n" in section(build(mention_args, head_type=head_type, locale="en")) + "\n"


def test_edit_mention_judges_by_the_document_being_revised(mention_args):
    body = section(edit(mention_args, parent_type="NR", head_type="TR", locale="en"))

    assert f"Tools: {READ}" in body and "write" not in body


def test_local_source_mode_drops_the_section_entirely(flow, mention_args):
    source_mode.set_project_mode(flow["project_id"], "local")

    assert HEADER not in build(mention_args, locale="en")


def test_review_mention_advertises_the_read_tools(token_rec, target_doc):
    text = service.build_review_mention(token_rec=token_rec, target_doc=target_doc, api_base_url=BASE,
                                        raw_token="tok-r", locale="en")

    body = section(text)
    assert f"Tools: {READ}" in body and "write" not in body


def test_workflow_decision_mention_advertises_the_read_tools(token_rec, target_doc):
    text = service.build_workflow_decision_mention(token_rec=token_rec, target_doc=target_doc, api_base_url=BASE,
                                                   raw_token="tok-d", locale="en")

    assert f"Tools: {READ}" in section(text) and "write" not in section(text)


def test_sequence_edit_mention_advertises_no_tools(token_rec, target_doc):
    text = service.build_sequence_edit_mention(
        token_rec=token_rec, target_doc=target_doc, api_base_url=BASE, raw_token="tok-s",
        sequence_items=[{"type": "T", "label": "Work", "status": "pending"}], locale="en")

    assert HEADER not in text and "help/tools" not in text


def test_section_sits_below_identity_and_help_and_above_the_instruction_sections(mention_args):
    found = headers(build(mention_args, continuous=True, locale="en"))

    assert found[:4] == ["## Document information", "## Continuous work", "## Help", HEADER]
    assert found.index(HEADER) < found.index("## Instruction to include next document header")


def test_section_precedes_the_work_scope_guard(mention_args):
    found = headers(build(mention_args, head_type="NR", locale="en"))

    assert found.index(HEADER) < found.index("## Work scope")


NONE = []
READ_NAMES = READ.split(", ")
READ_WRITE_NAMES = READ_WRITE.split(", ")


@pytest.mark.parametrize("action_scope,step_type,names", [
    ("edit", "TR", READ_WRITE_NAMES),
    ("edit", "TSR", READ_WRITE_NAMES),
    ("new", "TS", READ_WRITE_NAMES),
    ("new", "NR", READ_NAMES),
    ("review", None, READ_NAMES),
    ("workflow_decide", None, READ_NAMES),
    ("chat", "CH", READ_NAMES),
    ("resolve_conflict", None, READ_NAMES),
    ("workflow_sequence_edit", None, NONE),
    ("test_run", None, NONE),
])
def test_advertised_tools_are_the_ones_the_registry_judges_for_that_step(action_scope, step_type, names):
    kind, _reason = tool_registry.kind_for_step(action_scope, step_type)
    lines = source_tools.remote_source_crud_lines(BASE, "tok", step_type, action_scope=action_scope, locale="en")

    assert tool_registry.tool_names(kind, action_scope) == names
    assert ("Tools: " + ", ".join(names) in lines) if names else lines == []


def test_a_failed_step_lookup_is_demoted_to_read_never_raised_to_write():
    kind, reason = tool_registry.kind_for_step("edit", None, lookup_failed=True)

    assert (kind, reason) == ("read", "step_lookup_failed")
    assert tool_registry.tool_names(kind) == READ_NAMES


def test_tool_section_needs_a_credential():
    assert source_tools.remote_source_crud_lines(BASE, "", "TR") == []


@pytest.mark.parametrize("source_access,expected", [("read_write", READ_WRITE), ("read", READ), (None, READ)])
def test_chat_mention_advertises_the_tools_of_its_own_grant(flow, conversation, admin_user, source_access, expected):
    text = chat_mention(flow, conversation, admin_user, source_access=source_access)

    assert f"Tools: {expected}\n" in section(text) + "\n"
