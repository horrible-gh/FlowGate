"""Images of messages that wait while the AI answers: the follow-up call gets them, and a call that starts without
images says what to answer when one found later does not open."""
import pytest

from flowgate.ai.invoke.engine import worker_launch, worker_tools
from flowgate.ai.prompt import invoke_mention
from flowgate.interaction.chat.runtime import doc_settings, settings
from flowgate.workspace.conversation.repository import conversation_turns
from testkit.seed import workspace_conversation as chats

BASE = "http://testserver/flowgate/api/v1"
REREAD = "an image you find when you reread the conversation"
NOT_VIEWED = "say that you could not view it"


@pytest.fixture
def call(flow, conversation, admin_user, tmp_path):
    """``call(pending)``: the mention and the run of a chat call for the messages ``pending``."""
    def make(pending=None):
        issued = chats.chat_token(conversation, admin_user)
        mention = invoke_mention.build_conversation_mention(
            doc_id=conversation["doc_id"], project=flow["project_id"], module="none", group_name=flow["group_id"],
            raw_token=issued["raw_token"], token_id=issued["token_id"], api_base_url=BASE,
            user_id=admin_user["user_id"], source_access="read", command_execution=True, locale="en",
            pending_message_seqs=pending)
        run = {"action_scope": "chat", "doc_ref": conversation["doc_id"], "issued_to": admin_user["user_id"],
               "raw_token": issued["raw_token"], "locale": "en", "api_base_url": BASE, "scratch_dir": str(tmp_path),
               "token_scratch_dir": str(tmp_path), "message_image_context": mention.image_context}
        return mention, run
    return make


@pytest.fixture
def waiting_image(conversation, admin_user):
    """#1 is asked, #2 is an image sent alone during the answer, #3 is the answer that read #1 only."""
    chats.add_user_turn(conversation, admin_user, "first question")
    uploaded, _ = chats.add_image_turn(conversation, admin_user, body="")
    chats.add_ai_turn(conversation, admin_user, "first answer", based_on_seq=1)
    return uploaded


def latest(user, turns, mode="recent"):
    settings.save_chat_settings(user["user_id"], {"context_mode": mode, "context_turns": turns})


def cli(kind="custom", location="local"):
    return {"id": "p1", "kind": kind, "exec_type": "cli", "exec_location": location}


@pytest.mark.parametrize("kind", ["claude", "custom", "copilot", "gemini"])
def test_the_follow_up_gets_the_waiting_image_although_only_the_latest_turn_is_sent(
        kind, call, waiting_image, admin_user, tmp_path):
    latest(admin_user, 1)
    mention, run = call([2])

    prompt = worker_launch._provider_prompt(run, cli(kind), mention)

    assert "turns?after_seq=1&include_head=1&through_seq=3\n" in prompt
    copied = tmp_path.resolve() / "images" / "2-0.png"
    assert f"- Message #2: {copied}" in prompt and copied.is_file()
    assert run["images_delivered"] == 1


def test_a_remote_follow_up_is_offered_the_address_of_the_waiting_image(call, conversation, waiting_image, admin_user):
    latest(admin_user, 1)
    mention, run = call([2])

    prompt = worker_launch._provider_prompt(run, cli(location="remote"), mention)

    assert f"GET {BASE}/conversation/{conversation['doc_id']}/images/{waiting_image['image_id']}/content" in prompt


def test_a_call_that_names_no_waiting_message_keeps_the_window_of_the_setting(call, waiting_image, admin_user):
    latest(admin_user, 1)
    mention, run = call()

    assert run["message_image_context"]["after_seq"] == 2
    assert "Message #2" not in worker_launch._provider_prompt(run, cli(), mention)


def test_an_api_run_reads_the_same_window(call, waiting_image, admin_user):
    latest(admin_user, 1)
    _mention, run = call([2])

    status, context = worker_tools._conversation_context(run, run["raw_token"])

    assert status == 200 and [turn["seq"] for turn in context["turns"]] == [2, 3]
    assert context["older_history"]["before_seq"] == 2


def test_every_waiting_message_is_in_the_window(call, waiting_image, conversation, admin_user):
    latest(admin_user, 2)
    chats.add_user_turn(conversation, admin_user, "and this")
    chats.add_ai_turn(conversation, admin_user, "late answer", based_on_seq=1)

    assert call([2, 4])[1]["message_image_context"]["after_seq"] == 1


def test_only_a_persons_message_that_no_answer_has_read_widens_the_window(
        waiting_image, conversation, admin_user):
    oldest = conversation_turns.oldest_unread_user_seq
    doc_id = conversation["doc_id"]

    assert oldest(doc_id, [1, 2, 3, 99]) == 2       # #1 was read, #3 is an answer, #99 does not exist
    assert oldest(doc_id, [1]) is None and oldest(doc_id, []) is None
    chats.add_ai_turn(conversation, admin_user, "read all", based_on_seq=3)
    assert oldest(doc_id, [2]) is None


@pytest.mark.parametrize("kind,after_seq", [("include", 2), ("exclude", 3)])
def test_the_window_never_reaches_back_past_the_checkpoint(kind, after_seq, conversation, admin_user):
    for number in range(6):
        chats.add_user_turn(conversation, admin_user, f"message {number}")
    settings.save_chat_settings(admin_user["user_id"], {"context_mode": "checkpoint_recent", "checkpoint_max_turns": 1})
    doc_settings.save_settings(admin_user["user_id"], conversation["doc_id"],
                               {"context_checkpoint_seq": 3, "context_checkpoint_kind": kind})

    window = doc_settings.context_window(
        admin_user["user_id"], conversation["doc_id"], settings.resolve_chat_settings_safe(admin_user["user_id"]),
        head_seq_of=conversation_turns.current_head_seq, waiting_from=1)

    assert (window["after_seq"], window["folded"], window["limit"]) == (after_seq, after_seq, None)


@pytest.mark.parametrize("kind,location,told", [
    ("custom", "local", True), ("custom", "remote", True), ("copilot", "local", True), ("gemini", "remote", True),
    ("claude", "local", False), ("codex", "remote", False),
])
def test_a_call_without_images_says_what_to_answer_when_a_later_image_does_not_open(
        kind, location, told, call, conversation, admin_user):
    chats.add_user_turn(conversation, admin_user, "text only")
    mention, run = call()

    prompt = worker_launch._provider_prompt(run, cli(kind, location), mention)

    assert (REREAD in prompt, NOT_VIEWED in prompt) == (told, told)
    assert "## Message images" not in prompt
