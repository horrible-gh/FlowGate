"""The commit message rule of a chat prompt: the project's style in its own section, or the default format. With a style
no word of the default format is left on any path an AI gets a chat prompt from."""
import pytest

from flowgate.shared import commit_style
from testkit import seed
from testkit.seed import chat_edge, commit_styles, workspace_conversation


@pytest.fixture
def builders(client, chat, admin_user, storage_root, api_chat_context):
    """The paths of a chat prompt, each ``build(mode, locale)`` -> the whole text for the chat of ``admin_user``."""
    workspace_conversation.add_user_turn(chat, admin_user, "Fix the layout.")
    return {"cli": lambda *call: chat_edge.cli(chat, admin_user, *call)[0],
            "api": lambda *call: chat_edge.api(chat, admin_user, *call)[0],
            "copy": lambda *call: chat_edge.copy(client, chat, admin_user, *call)[0]}


@pytest.mark.parametrize("locale", chat_edge.LOCALES)
@pytest.mark.parametrize("full", [False, True], ids=["compact", "full"])
def test_a_style_takes_the_place_of_the_default_format(builders, project, full_chat_mention, full, locale):
    full_chat_mention(full)
    before = {path: build("edit", locale) for path, build in builders.items()}
    commit_styles.write(project)
    after = {path: build("edit", locale) for path, build in builders.items()}

    for path, text in after.items():
        assert commit_style.section(commit_styles.STYLE, locale) in text, path
        assert commit_styles.default_words(text) == [], path
        assert commit_style.heading(locale) not in before[path], path
    if full:
        assert [path for path, text in before.items() if not commit_styles.default_words(text)] == []


@pytest.mark.parametrize("mode, setting", [("read_only", "custom"), ("edit", "default")])
def test_a_reading_chat_or_a_style_that_is_not_chosen_changes_no_prompt(builders, project, full_chat_mention, mode,
                                                                        setting):
    full_chat_mention(True)
    commit_styles.write(project, mode=setting)

    for path, build in builders.items():
        assert commit_style.heading("ko") not in build(mode, "ko"), path


@pytest.mark.parametrize("full", [False, True], ids=["compact", "full"])
def test_each_project_has_its_own_style_and_everybody_gets_it(chat, admin_user, storage_root, api_chat_context,
                                                              full_chat_mention, full):
    full_chat_mention(full)
    second = seed.conversations.create_conversation(
        seed.flows.create_flow(seed.projects.create_project(admin_user)), admin_user)
    styles = {chat["doc_id"]: "Korean, one line.", second["doc_id"]: "Japanese, with a body."}
    for conversation in (chat, second):
        workspace_conversation.add_user_turn(conversation, admin_user, "Fix the layout.")
        commit_styles.write(conversation, style=styles[conversation["doc_id"]])

    for person in (admin_user, seed.users.create_admin()):
        for conversation, other in ((chat, second), (second, chat)):
            for build in (chat_edge.cli, chat_edge.api):
                text = build(conversation, person, "edit", "en")[0]
                assert commit_style.section(styles[conversation["doc_id"]], "en") in text
                assert styles[other["doc_id"]] not in text
