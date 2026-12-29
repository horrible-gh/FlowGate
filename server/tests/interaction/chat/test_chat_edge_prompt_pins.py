"""Without an edge level the chat's prompts are the ones the same code gives without the edge context: the hashes below
were taken with its prompt port not registered, for every mode, language and path. A deliberate change of a chat prompt
changes them; an edge level never may."""
import hashlib
import itertools

import pytest

from testkit import seed
from testkit.seed import chat_edge, workspace_conversation

# One row per mode and language: cli and api, then both with an image, then both in full text; last the copied mention
# in one of the four COPIES (full text, image), which take turns.
COPIES = ((False, False), (False, True), (True, False), (True, True))
BEFORE = """
read_only ko 1c78360d fdeaaa3f 40dec6ee 355d05c7 52602a9b 7de77d7b 516903ff
read_only en cfe266ab bad1f399 dee621e6 782e3ed3 4484b402 04aedc0f a0504a97
read_only ja f5b5565b 593dbb75 e5386448 49770f6a faed18fe daa302af 9860b4a3
execute ko f86fefbe 230a29ec a0707b2d 8ef5fa0c d947e209 51912cc3 12fe5262
execute en 72e2959d d17b9336 1824fdcd 34c53e1b dbd63dd9 85970d16 8c6a45c6
execute ja 0945b0c2 5a078305 0b418315 bfcee9fb a0707a8f d143e636 971f4c62
edit ko 217d0476 458e2383 6c4df98a 4a35fec8 82db80de 991ebd07 c9cbd14b
edit en b2a7d4a3 c4c1d0d7 0b701729 81052e57 3fe11075 161660ff cfefbfd8
edit ja c3d336e2 de4689d3 1de14b7c efcd126f b0a76dfb 1854a921 fec6c25c
edit_once ko 471ee171 be958fcc 9be42382 947f7282 bf3ce3f8 947f7282 4fb776f9
edit_once en 86972939 2b84e112 1453a62e d1efc5a5 a5d1b3f6 d1efc5a5 a0467af1
edit_once ja 0a962f11 01b77e5f acad7f2b 645c1bed 3a6e533b 645c1bed 6f514d79
"""


@pytest.fixture
def chats(project, admin_user, storage_root):
    """``{False: a chat, True: a chat whose message has an image}``, each in its own Flow."""
    made = {}
    for image in (False, True):
        flow = seed.flows.create_flow(project, title="Edge prompts")
        made[image] = seed.conversations.create_conversation(flow, admin_user, title="Edge chat")
        if image:
            workspace_conversation.add_image_turn(made[image], admin_user, body="Fix the layout.")
        else:
            workspace_conversation.add_user_turn(made[image], admin_user, "Fix the layout.")
    return made


def digest(text, call):
    return hashlib.sha256(chat_edge.masked(text, call).encode("utf-8")).hexdigest()[:8]


@pytest.mark.parametrize("mode", chat_edge.MODES)
def test_prompts_without_a_level_are_unchanged(chats, admin_user, client, full_chat_mention, api_chat_context, mode):
    issued = {image: chat_edge.issue(chats[image], admin_user, mode) for image in chats}
    built = {locale: [mode, locale] for locale in chat_edge.LOCALES}
    for full, image in ((False, False), (False, True), (True, False)):
        full_chat_mention(full)
        for locale, build in itertools.product(chat_edge.LOCALES, (chat_edge.cli, chat_edge.api)):
            built[locale].append(digest(*build(chats[image], admin_user, mode, locale, issued=issued[image])))
    for number, locale in enumerate(chat_edge.LOCALES, start=3 * chat_edge.MODES.index(mode)):
        full, image = COPIES[number % len(COPIES)]
        full_chat_mention(full)
        built[locale].append(digest(*chat_edge.copy(client, chats[image], admin_user, mode, locale)))

    assert [" ".join(row) for row in built.values()] == [
        row for row in BEFORE.strip().splitlines() if row.split()[0] == mode]


@pytest.mark.parametrize("mode", chat_edge.MODES)
def test_masked_prompts_of_two_calls_are_equal(chats, admin_user, api_chat_context, mode):
    """The mask hides everything a second call of the same chat changes, so the comparison above is of the words."""
    for build in (chat_edge.cli, chat_edge.api):
        first, second = (chat_edge.masked(*build(chats[True], admin_user, mode, "en")) for _ in range(2))
        assert first == second
