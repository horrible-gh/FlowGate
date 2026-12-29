"""POST /ai-invoke/start of a chat follow-up: the messages it names reach the worker's prompt with their images."""
from flowgate.interaction.chat.runtime import settings
from testkit import wait
from testkit.fakes.ai_start_request import scene  # noqa: F401  (fixture)
from testkit.seed import workspace_conversation as chats


def test_a_start_that_names_a_waiting_image_message_hands_its_image_to_the_worker(
        client, scene, admin_user, provider, provider_process):  # noqa: F811
    """Only the latest turn is sent, and the answer that came after the image did not read it."""
    chat = scene.conversation
    chats.add_user_turn(chat, admin_user, "first question")
    chats.add_image_turn(chat, admin_user, body="")
    chats.add_ai_turn(chat, admin_user, "first answer", based_on_seq=1)
    settings.save_chat_settings(admin_user["user_id"], {"context_mode": "recent", "context_turns": 1})

    scene.start(client, provider_process, scene.request("chat", pending_message_seqs=[2]), headers={"X-Locale": "en"})

    wait.until(lambda: provider_process.prompts, timeout=10)
    [prompt] = provider_process.prompts
    assert "after_seq=1&include_head=1&through_seq=3" in prompt and "- Message #2: " in prompt
