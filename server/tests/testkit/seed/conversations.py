"""Conversations (CH documents), created through the chat create service."""
from __future__ import annotations

import itertools

_numbers = itertools.count(1)


def create_conversation(flow: dict, owner: dict, *, title: str | None = None) -> dict:
    """Create a conversation in ``flow`` owned by ``owner`` and return the create response body.

    ``owner`` needs ``project.document.create`` on the Flow's project (a system admin has it).
    """
    from flowgate.interaction.chat.session import chats

    body = {"project_id": flow["project_id"], "group_id": flow["group_id"],
            "title": title or f"Conversation {next(_numbers)}"}
    created = chats.create_chat(owner, body)
    if not created.get("ok"):
        raise AssertionError(f"create_chat failed: {created}")
    return created
