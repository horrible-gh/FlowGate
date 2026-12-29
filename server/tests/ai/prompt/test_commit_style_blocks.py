"""The commit message rule of the report's prompt parts and of the tools an API provider gets: with a style it is the
project's style, without one the default format in the words it always had."""
import pytest

from flowgate.ai.invoke.engine import runtime_params, worker_launch, worker_tools
from flowgate.ai.prompt.blocks import registry
from flowgate.ai.prompt.blocks.blocks import submit
from flowgate.ai.source.tools import api_server
from flowgate.shared import commit_style
from testkit import seed
from testkit.seed import commit_styles
from testkit.seed.commit_styles import STYLE, default_words

LOCALES = ("ko", "en", "ja")


@pytest.mark.parametrize("locale", LOCALES)
def test_remote_cli_rules_of_a_report_carry_the_style_or_the_default_format(locale):
    default = registry.brief("submit.remote_cli", locale)
    styled = registry.brief("submit.remote_cli", locale, style=STYLE)

    assert default == submit.REMOTE_CLI_TRANSPORT[locale] and "type(scope): summary" in default
    assert default_words(styled) == [] and styled.endswith(commit_style.section(STYLE, locale))
    assert "/inbox" in default and "/inbox" in styled


def test_reply_tool_of_an_api_provider_describes_the_message_in_the_projects_style(project, admin_user):
    run = {"project_id": project["project_id"], "issued_to": admin_user["user_id"], "continuation_locale": "ja"}
    before = worker_tools._chat_reply_tool(run)
    commit_styles.write(project)
    after = worker_tools._chat_reply_tool(run)

    assert before == worker_tools._chat_reply_tool()
    told = after["schema"]["properties"]["commit_message"]["description"]
    assert told.endswith(commit_style.section(STYLE, "ja")) and default_words(told) == []
    assert after["schema"]["required"] == before["schema"]["required"]
    assert set(after["schema"]["properties"]) == set(before["schema"]["properties"])


@pytest.mark.parametrize("scope, schema", [("new", None), ("edit", None), ("new", runtime_params._REGISTER_TOOL_SCHEMA)],
                         ids=["new", "edit", "new-after-a-decision"])
def test_register_tool_of_an_api_provider_describes_the_message_in_the_projects_style(project, admin_user, scope, schema):
    run = {"project_id": project["project_id"], "issued_to": admin_user["user_id"], "locale": "ko"}
    default = api_server.register_schema(run, scope, schema)
    commit_styles.write(project)
    styled = api_server.register_schema(run, scope, schema)

    assert default is (schema or api_server.REGISTER_SCHEMAS[scope])
    assert default_words(default["properties"]["commit_message"]["description"]) != []
    told = styled["properties"]["commit_message"]["description"]
    assert told.endswith(commit_style.section(STYLE, "ko")) and default_words(told) == []
    assert {**styled, "properties": 0} == {**default, "properties": 0}
    assert set(styled["properties"]) == set(default["properties"])


@pytest.mark.parametrize("type_code, chosen, added", [("TR", "custom", True), ("TR", "default", False),
                                                      ("D", "custom", False)])
def test_a_local_cli_is_told_the_style_for_a_report_only(flow, admin_user, storage_root, type_code, chosen, added):
    provider = {"id": "p1", "exec_type": "cli", "kind": "claude"}
    document = seed.documents.create_document(flow, admin_user, type_code=type_code)
    issued = seed.tokens.issue_worker_token(document, admin_user)
    run = {**issued, "issued_to": admin_user["user_id"], "user_id": admin_user["user_id"], "run_id": "run-1",
           "project_id": flow["project_id"], "doc_ref": document["doc_id"], "docs_target": 1, "action_scope": "edit",
           "mode": "single", "api_base_url": "http://testserver/flowgate/api/v1", "locale": "ko",
           "token_scratch_dir": issued["scratch_dir"]}
    before = worker_launch._provider_prompt(run, provider, "Do the work.")
    commit_styles.write(flow, mode=chosen)
    after = worker_launch._provider_prompt(run, provider, "Do the work.")

    assert (commit_style.section(STYLE, "ko") in after) is added
    assert (after == before) is not added
