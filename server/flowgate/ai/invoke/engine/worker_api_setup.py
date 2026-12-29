"""Preparation of the API provider tool loop: the connection, the tools and the first conversation."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from flowgate.ai.prompt import terminal_prompt
from flowgate.ai.source.tools import api_server as api_server_tools
from flowgate.ai.invoke import chat_run_hooks
from flowgate.ai.invoke.engine.worker_tools import (
    chat_command_service, _chat_tool_definitions, _conflict_turn_budget, _registration_error_summary,
)
from flowgate.account.settings.ai import service as ai_settings_service
from flowgate.infra.crypto.api_key import ApiKeyCryptoError
from flowgate.ai.invoke.engine.providers import (
    api as provider_api, remote_api as provider_remote_api, personal_api as provider_personal_api,
)
from flowgate.ai.invoke.engine.provenance import effective_action_scope
from flowgate.ai.invoke.engine.runtime import (
    API_CONFLICT_SOURCE_CALLS_PER_TURN, _CHAT_TOOL_DESC, _CHAT_TOOL_NAME, _CHAT_TOOL_SCHEMA,
    _RESOLVE_TOOL_DESC, _RESOLVE_TOOL_NAME, _RESOLVE_TOOL_SCHEMA, _svc, logger,
)
from flowgate.ai.invoke.engine.worker_register import _run_register_context
from flowgate.ai.invoke.engine.worker_attempt import _retry_remaining_sec
from flowgate.shared import ai_run_ports


@dataclass(frozen=True)
class LoopSetup:
    """What stays the same for the whole loop."""

    kind: str
    base_url: str
    model: str
    key: str = field(repr=False)
    remote_wire: dict
    conflict_pending: bool
    is_chat: bool
    is_sequence_edit: bool
    chat_tool_specs: Optional[list[dict]]
    chat_tool_handlers: dict
    chat_tool_call_handlers: dict
    chat_tool_own_validation: set
    chat_commands_offered: bool
    conflict_specs: Optional[list[dict]]
    conflict_source_budget: int
    terminal_spec: dict
    read_only_chat: bool
    loop_remaining: Callable[[], float]


@dataclass
class LoopState:
    """What the turns change. One object per loop, never copied."""

    max_turns: int
    current_token: str = field(repr=False)
    registered: int
    workflow_pending: bool
    last_text: Optional[str]
    conflict_source_calls: int
    conflict_read_msgs: list[tuple[int, dict]]
    conversation: list[dict]
    # Set by the loop itself before its first turn.
    turn: int = field(init=False)
    model_call_failed: bool = field(init=False)
    # The pasted text pieces and searches the model already got, and the turns they were given on top of ``max_turns``.
    text_answers: set = field(default_factory=set)
    text_turns: int = 0
    # The images in the conversation of a chat (``image_delivery.RequestImages``); None for any other run.
    images: Optional[Any] = None


@dataclass
class LoopTurn:
    """What one turn hands from step to step; every turn starts with a new one."""

    tool_specs: Optional[list[dict]] = None
    tool_name: object = None
    tool_desc: str = ""
    tool_schema: Optional[dict] = None
    trace: Optional[dict] = None
    reply_text: Optional[str] = None
    assistant_msg: Optional[dict] = None
    tool_call: object = None
    tool_calls: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class Step:
    """How the loop goes on after a step."""

    action: str
    result: Optional[tuple[str, Optional[str]]] = None


PROCEED = Step("proceed")        # the next step of the same turn
NEXT_TURN = Step("next_turn")
END_LOOP = Step("end_loop")


def return_now(classification: str, detail: Optional[str]) -> Step:
    """Leave the loop function at once with this result."""
    return Step("return_now", (classification, detail))


def prepare_connection(provider: dict, run: dict) -> tuple[Optional[tuple[str, Optional[str]]], str, dict]:
    """``(refusal, key, transport arguments of the model call)``; a refusal is the run's result."""
    run.setdefault("register_errors", [])
    run.setdefault("tool_call_misses", 0)
    run.setdefault("turn_limit_exhausted", False)
    secret_scope = run["project_id"] if run.get("chain_source") == "project" else None
    # a remote API connection's model calls run as Jobs on its Agent (remote_api).
    # The owner rule and the target Agent are checked before anything else happens.
    # a personal local API connection (a user's own API AI this server calls) runs only
    # for its owner, with its owner's key, and only toward a public address (personal_api).
    remote_transport = None
    personal_local = provider_personal_api.is_personal_local_api(provider)
    if provider_remote_api.is_remote_api(provider):
        refused = provider_remote_api.precheck(provider, run)
        if refused is not None:
            return refused, "", {}
    elif personal_local:
        refused = provider_personal_api.precheck(provider, run)
        if refused is not None:
            return refused, "", {}
    try:
        if provider_remote_api.is_remote_api(provider):
            key = provider_remote_api.provider_secret(provider, secret_scope)
        elif personal_local:
            key = provider_personal_api.provider_secret(provider)
        else:
            key = ai_settings_service.get_provider_secret(secret_scope, provider.get("id"))
    except ApiKeyCryptoError:
        # a key IS stored, the master key just cannot read it. Reporting it as
        # "not set" would send the operator hunting for a key nobody removed.
        return ("spawn_failed", "api_key_unreadable"), "", {}
    if not key:
        return ("spawn_failed", "api_key_not_set"), "", {}
    logger.info(
        "ai-invoke %s: api provider %s key present (len=%d)",
        run["run_id"], provider.get("id"), len(key),
    )
    if provider_remote_api.is_remote_api(provider):
        remote_transport = provider_remote_api.run_transport(provider, run)
    elif personal_local:
        remote_transport = provider_api.public_http_post
    remote_wire = {"post": remote_transport} if remote_transport is not None else {}
    return None, key, remote_wire


def prepare_loop(
    provider: dict, prompt: str, run: dict, key: str, remote_wire: dict,
) -> tuple[Optional[tuple[str, Optional[str]]], Optional[LoopSetup], Optional[LoopState]]:
    """``(refusal, setup, state)``: the tools on offer and the conversation up to the first model call."""
    kind = provider.get("kind") or "openai"
    base_url = (provider.get("api_base_url") or "").rstrip("/")
    model = provider.get("api_model") or ""
    max_turns = max(_svc().API_MAX_TURNS_PER_DOC, max(1, run["docs_target"]) * _svc().API_MAX_TURNS_PER_DOC)

    current_token = run["raw_token"]
    # the run's four register axes and the token they are bound to
    # are seeded together here and only ever move together (_adopt_continuation_token).
    _run_register_context(run)
    registered = 0
    workflow_pending = run.get("action_scope") == "workflow_decide"
    conflict_pending = run.get("action_scope") == "resolve_conflict"
    is_chat = run.get("action_scope") == "chat"
    is_sequence_edit = run.get("action_scope") == "workflow_sequence_edit"
    # tools a chat run may call besides its reply
    # tool come through the chat run hook port. With none registered the chat run keeps the
    # single direct send_chat_reply tool exactly as before.
    chat_tools = chat_run_hooks.chat_tools(run) if is_chat else []
    chat_tool_handlers = {tool["name"]: tool["handler"] for tool in chat_tools}
    # L#3 W2/W3: optional descriptor keys. A tool with ``call_handler``
    # receives only the server call context of its accepted call (never the model input);
    # ``own_validation`` skips the generic schema validation below because the handler maps
    # input errors itself. Tools without them (run_command) keep handler(run, input).
    chat_tool_call_handlers = {tool["name"]: tool["call_handler"] for tool in chat_tools
                               if callable(tool.get("call_handler"))}
    chat_tool_own_validation = {tool["name"] for tool in chat_tools if tool.get("own_validation") is True}
    chat_tool_specs: Optional[list[dict]] = None
    # Without a chat tool port, the in-module run_command is offered only to a run whose
    # issued token may write source; a read-only chat never sees it (the old service's
    # _require_read_write still refuses any call).
    chat_commands_offered = bool(is_chat and not chat_tools
                                 and chat_command_service.token_allows_commands(run))
    run_command_offered = chat_commands_offered or chat_command_service.TOOL_NAME in chat_tool_handlers
    if chat_tools:
        # The history/help reads of _chat_tool_definitions stay; the port's tools replace
        # its in-module run_command, and the reply tool closes the list.
        chat_tool_specs = [
            spec for spec in _chat_tool_definitions()
            if not spec.get("completion") and spec["name"] != chat_command_service.TOOL_NAME
            and spec["name"] not in chat_tool_handlers
        ] + [
            {"name": tool["name"], "description": tool["description"], "schema": tool["schema"]}
            for tool in chat_tools if tool.get("prompt_visible", True)
        ] + [{
            "name": _CHAT_TOOL_NAME, "description": _CHAT_TOOL_DESC,
            "schema": _CHAT_TOOL_SCHEMA, "completion": True,
        }]

    def loop_remaining() -> float:
        # A chat tool (run_command) may wait for the user and run a command for longer
        # than the hop's nominal budget; it records that as run progress, so a
        # chat run with chat tools reads the progress-aware budget, capped by the hard
        # ceiling. Every other run keeps the ORIGINAL `_remaining_sec` reading.
        if chat_tool_handlers:
            return _retry_remaining_sec(run)
        return _svc()._remaining_sec(run)

    last_text: Optional[str] = None
    first_prompt = provider_api._api_help_prompt(prompt)
    conflict_specs: Optional[list[dict]] = None
    conflict_source_calls = 0
    conflict_source_budget = 0
    # (turn, message) of each read-tool result, so an accepted partial submit can drop
    # the reads that led to it instead of carrying them to the end of the run.
    conflict_read_msgs: list[tuple[int, dict]] = []
    if conflict_pending:
        # the resolver gets the read tools its mention advertises (registry-
        # judged, write/patch/remove never) next to resolve_git_conflict, and a budget that
        # follows the conflict's size (runtime.API_CONFLICT_*).
        conflict_specs = api_server_tools.conflict_tool_definitions() + [{
            "name": _RESOLVE_TOOL_NAME, "description": _RESOLVE_TOOL_DESC,
            "schema": _RESOLVE_TOOL_SCHEMA, "completion": True,
        }]
        max_turns = _conflict_turn_budget(run)
        conflict_source_budget = max_turns * API_CONFLICT_SOURCE_CALLS_PER_TURN
        run["api_turn_budget"] = max_turns
        first_prompt = (
            provider_api._api_conflict_guidance([spec["name"] for spec in conflict_specs])
            + "\n\n" + first_prompt
        )
    conversation: list[dict] = [
        {"role": "system", "content": provider_api._api_system_prompt()},
        {"role": "user", "content": first_prompt},
    ]
    if is_chat:
        # ( 3.3): the FIRST self-HTTP this hop may open. Its status/
        # error land in the same three columns as the other five mediated calls, and a
        # failure here ends the hop before the turn loop -- but the same `run` object
        # carries the three fields into persist_run_record/finished_payload regardless.
        status, chat_context = _svc()._conversation_context(run, current_token)
        run["last_tool_name"] = "conversation_context"
        run["last_tool_status"] = status
        if run.get("transport_api_base") is None:
            run["transport_api_base"] = provider_api._sanitize_diagnostic_base(provider_api._resolve_transport_api_base(run))
            run["transport_fallback_kind"] = run.get("_transport_fallback_kind_resolved")
        if not (200 <= status < 300 and isinstance(chat_context, dict)):
            run["last_tool_error"] = _registration_error_summary(chat_context or {})[:500]
            return ("api_error", "conversation_context_unavailable"), None, None
        run["last_tool_error"] = None
        run["_chat_based_on_seq"] = int(
            chat_context.get("delivered_head_seq") or chat_context.get("head_seq") or 0
        )
        chat_hints = [str(tool["prompt_hint"]) for tool in chat_tools
                      if tool.get("prompt_visible", True) and tool.get("prompt_hint")]
        conversation.append({
            "role": "user",
            "content": (
                "The server fetched this invocation's configured conversation context window. "
                "Reply from it directly. If `older_history` is present and earlier context is "
                "needed, call `read_chat_history` with its `before_seq`; `read_help` with "
                "item=documents/access explains the paging contract."
                # Only a run offered run_command is told about it (never a read-only chat).
                + (" When the work needs a test, build or git command, call `run_command`; its "
                   "result (or the user's refusal) comes back here and you continue from it."
                   if run_command_offered else "")
                + (" A message's `texts` are long texts the user pasted, kept as files: only `head` is shown "
                   "here. Find a passage with `search_text_file` and read it with `read_text_file` before "
                   "answering about one."
                   if any(turn.get("texts") for turn in chat_context.get("turns") or []) else "")
                + "\n"
                + json.dumps(chat_context, ensure_ascii=False)
                + ("\n\n" + "\n".join(chat_hints) if chat_hints else "")
            ),
        })
    terminal_spec = terminal_prompt.finalize_messages(
        conversation, locale=run.get("continuation_locale") or run.get("locale"),
        fallback_kind=effective_action_scope(run),
    )
    images = None
    if is_chat:
        # last of all, at the end of everything the model is sent: nothing settles the text again after it
        conversation[-1]["content"] = ai_run_ports.chat_edge_prompt(
            conversation[-1]["content"], run, terminal_spec.get("locale"))
        # From here on the content of the message may be a list: images first, then this same text.
        from flowgate.workspace.conversation.media import image_delivery as message_image_delivery
        remote = provider_remote_api.is_remote_api(provider)
        images = message_image_delivery.RequestImages(
            run, provider, run["doc_ref"],
            (run.get("message_image_context") or {}).get("locale") or terminal_spec.get("locale"),
            max_bytes=provider_remote_api.IMAGE_BYTES_MAX if remote else None)
        images.put(conversation[-1], chat_context.get("turns"))
        if chat_context.get("older_history"):
            images.expect_before(chat_context["older_history"]["before_seq"])
        if remote:
            remote_wire["post"].images = images
    # A chat that can neither write source (no `commit` in its block) nor run commands is
    # read-only: its re-request must not invite it to "change" anything.
    read_only_chat = bool(is_chat and not run_command_offered
                          and "commit" not in terminal_spec["form"])
    setup = LoopSetup(
        kind=kind, base_url=base_url, model=model, key=key, remote_wire=remote_wire,
        conflict_pending=conflict_pending, is_chat=is_chat, is_sequence_edit=is_sequence_edit,
        chat_tool_specs=chat_tool_specs, chat_tool_handlers=chat_tool_handlers,
        chat_tool_call_handlers=chat_tool_call_handlers, chat_tool_own_validation=chat_tool_own_validation,
        chat_commands_offered=chat_commands_offered, conflict_specs=conflict_specs,
        conflict_source_budget=conflict_source_budget, terminal_spec=terminal_spec,
        read_only_chat=read_only_chat, loop_remaining=loop_remaining,
    )
    state = LoopState(
        max_turns=max_turns, current_token=current_token, registered=registered,
        workflow_pending=workflow_pending, last_text=last_text, conflict_source_calls=conflict_source_calls,
        conflict_read_msgs=conflict_read_msgs, conversation=conversation, images=images,
    )
    return None, setup, state
