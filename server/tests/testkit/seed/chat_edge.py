"""Chat prompts as the AI receives them, for the prompt tests of the chat's edge context.

``cli`` and ``api`` are the two provider paths of an in-app chat call, ``copy`` the mention a user copies. Each
returns ``(text, call)``: the whole text the AI gets and the call it was built for (``token_id``, ``raw_token`` ...).
``masked`` replaces what differs between two calls of the same chat, so texts of different tokens compare.
"""
from __future__ import annotations

import re

BASE = "http://testserver/flowgate/api/v1"
MODES = ("read_only", "execute", "edit", "edit_once")
LOCALES = ("ko", "en", "ja")
CONTEXT = {"turns": [{"seq": 1, "speaker": "user", "body": "Fix the layout."}], "head_seq": 1}


def pick(user: dict, level: str) -> None:
    """The user picks the edge level of their chat calls."""
    from flowgate.interaction.chat.repository import user_chat_edge_level

    user_chat_edge_level.upsert(user["user_id"], level, "2026-01-01T00:00:00Z")


def answer(worker, conversation: dict, call: dict, body: str = "I stopped.", **fields) -> int:
    """The AI of ``call`` behind the client ``worker`` reads the chat and writes its answer; the number of its turn."""
    head = worker.get(f"/api/v1/conversation/{conversation['doc_id']}/turns").json()["turns"][-1]["seq"]
    response = worker.post(f"/api/v1/conversation/{conversation['doc_id']}/turn", json={
        "body": body, "idempotency_key": call["token_id"], "based_on_seq": head, **fields})
    assert response.status_code in (200, 201), response.text
    return response.json()["turn"]["seq"]


def press(client, conversation: dict, seq: int):
    """[Allow this time] on the answer ``seq``; the response."""
    return client.post(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns/{seq}/edge-allowance", json={})


def shown(client, conversation: dict) -> dict:
    """``{seq: edge_context}`` of the conversation as a signed-in screen reads it."""
    response = client.get(f"/api/v1/documents/{conversation['doc_id']}/conversation/turns")
    assert response.status_code == 200, response.text
    return {turn["seq"]: turn["edge_context"] for turn in response.json()["turns"]}


def issue(conversation: dict, user: dict, mode: str, **options) -> dict:
    """The chat token of a call in ``mode``."""
    from flowgate.account.identity.tokens import service
    from testkit.seed import flow_card

    flow = {"project_id": conversation["project_id"], "group_id": conversation["group_id"]}
    flow_card.chat_mode(user, flow, mode)
    return service.issue(project=flow["project_id"], group_id=flow["group_id"], action_scope="chat",
                           doc_ref=conversation["doc_id"], issued_to=user["user_id"], **options)


def _call(conversation: dict, user: dict, mode: str, locale: str, issued: dict | None) -> tuple[str, dict]:
    """The in-app mention of a chat call as the invoke route builds it, for the token ``issued`` or a new one."""
    from flowgate.ai.prompt import invoke_mention

    flow = {"project_id": conversation["project_id"], "group_id": conversation["group_id"]}
    issued = issued or issue(conversation, user, mode)
    mention = invoke_mention.build_conversation_mention(
        doc_id=conversation["doc_id"], project=flow["project_id"], module="none", group_name=flow["group_id"],
        raw_token=issued["raw_token"], token_id=issued["token_id"], api_base_url=BASE, user_id=user["user_id"],
        source_access=issued["source_access"], command_access=issued["command_access"],
        one_shot_claimed=issued["one_shot_claimed"], command_execution=True, locale=locale)
    run = {**issued, "run_id": "run-edge", "action_scope": "chat", "mode": "single", "user_id": user["user_id"],
           "project_id": flow["project_id"], "doc_ref": conversation["doc_id"], "docs_target": 1,
           "chat_command_access": issued["command_access"], "chat_source_access": issued["source_access"],
           "token_scratch_dir": issued["scratch_dir"], "api_base_url": BASE,
           "message_image_context": getattr(mention, "image_context", None)}
    return mention, run


def cli(conversation: dict, user: dict, mode: str = "read_only", locale: str = "ko",
        provider: dict | None = None, *, issued: dict | None = None) -> tuple[str, dict]:
    from flowgate.ai.invoke.engine import worker_launch

    mention, run = _call(conversation, user, mode, locale, issued)
    return worker_launch._provider_prompt(run, provider or {"id": "p1", "exec_type": "cli", "kind": "claude"},
                                          mention), run


def api_messages(conversation: dict, user: dict, mode: str = "read_only", locale: str = "ko", *,
                 issued: dict | None = None) -> tuple[list, dict]:
    """The first conversation of an API provider's loop (needs the ``api_chat_context`` fixture)."""
    from flowgate.ai.invoke.engine import worker_api_setup, worker_launch

    provider = {"id": "p2", "exec_type": "api", "kind": "openai", "api_base_url": "http://api.test", "api_model": "m"}
    mention, run = _call(conversation, user, mode, locale, issued)
    prompt = worker_launch._provider_prompt(run, provider, mention)
    refusal, _setup, state = worker_api_setup.prepare_loop(provider, prompt, run, "key", {})
    assert refusal is None, refusal
    return state.conversation, run


def api(conversation: dict, user: dict, mode: str = "read_only", locale: str = "ko", *,
        issued: dict | None = None) -> tuple[str, dict]:
    messages, run = api_messages(conversation, user, mode, locale, issued=issued)
    return "\n<message>\n".join(message["content"] for message in messages), run


def copy(client, conversation: dict, user: dict, mode: str = "read_only", locale: str = "ko") -> tuple[str, dict]:
    from testkit.seed import flow_card

    flow = {"project_id": conversation["project_id"], "group_id": conversation["group_id"]}
    flow_card.chat_mode(user, flow, mode)
    project, module, group = flow["group_id"].split(".")
    response = client.post("/api/v1/token/issue", headers={"x-locale": locale}, json={
        "project": project, "module": module, "group": group, "doc_ref": conversation["doc_id"],
        "action_scope": "chat"})
    assert response.status_code in (200, 201), response.text
    body = response.json()
    return body["mention"], {**body, **flow, "doc_ref": conversation["doc_id"]}


def masked(text: str, call: dict) -> str:
    """``text`` without the token, the ids and the folders of its own call."""
    from flowgate.ai.source import encoding_probe

    secrets = [(call["raw_token"], "<token>"), (encoding_probe.probe_for(call["token_id"]), "<probe>"),
               (call.get("scratch_dir") or "", "<scratch>"), (call["token_id"], "<token-id>"),
               (call["doc_ref"], "<doc>"), (call["group_id"], "<flow>"), (call["project_id"], "<project>")]
    for value, name in secrets:
        if value:
            text = text.replace(value, name)
    text = re.sub(r"\bimg_[0-9a-f]+", "<image>", text)
    return re.sub(r"\bF\d+\b", "F<n>", text)
