"""The API provider tool loop `_api_execute` (moved out of `worker.py`)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Optional

from flowgate.ai.prompt import terminal_prompt
from flowgate.ai.source.tools import api_server as api_server_tools
from flowgate.ai.invoke import chat_run_hooks
from flowgate.ai.invoke.engine.worker_tools import (
    chat_command_service, _CHAT_COMMAND_WITHHELD, _CHAT_HISTORY_TOOL_NAME, _absorb_binding_failure,
    _api_bound_request, _api_create_question, _api_trace_tool, _api_trace_turn, _chat_model_call,
    _chat_tool_definitions, _conflict_tool_result_well_formed, _conflict_turn_budget,
    _conversation_history_read, _elide_conflict_reads, _registration_error_summary,
    _resolve_conflict, _sequence_edit_register, _completion_tool_name,
)
from flowgate.account.settings.ai import service as ai_settings_service
from flowgate.infra.crypto.api_key import ApiKeyCryptoError
from flowgate.ai.invoke.engine import admission, oracle as oracle_module, submission_ledger
from flowgate.ai.invoke.engine.providers import (
    api as provider_api, remote_api as provider_remote_api, personal_api as provider_personal_api,
)
from flowgate.ai.invoke.engine.provenance import effective_action_scope
from flowgate.ai.invoke.engine.runtime import (
    API_CALL_MAX_TIMEOUT_SEC, API_CONFLICT_MAX_TOKENS, API_CONFLICT_SOURCE_CALLS_PER_TURN,
    API_TOOL_RESULT_MAX_CHARS, API_STARTUP_TRANSPORT_BACKOFF_SEC, API_STARTUP_TRANSPORT_MAX_RETRIES,
    _CHAT_TOOL_DESC, _CHAT_TOOL_NAME, _CHAT_TOOL_SCHEMA, _DECIDE_TOOL_DESC, _DECIDE_TOOL_NAME,
    _DECIDE_TOOL_SCHEMA, _REGISTER_TOOL_DESC, _REGISTER_TOOL_NAME, _REGISTER_TOOL_SCHEMA,
    _RESOLVE_TOOL_DESC, _RESOLVE_TOOL_NAME, _RESOLVE_TOOL_SCHEMA, _SEQUENCE_EDIT_TOOL_DESC,
    _SEQUENCE_EDIT_TOOL_NAME, _SEQUENCE_EDIT_TOOL_SCHEMA, _absolute_remaining_sec, _svc, logger,
)
from flowgate.ai.roles import invocations as role_invocations
from flowgate.ai.invoke.engine.worker_register import (
    _adopt_continuation_token, _run_register_context,
)
from flowgate.ai.invoke.engine.worker_attempt import _retry_remaining_sec


def _api_execute(provider: dict, prompt: str, run: dict) -> tuple[str, Optional[str]]:
    """Minimal tool loop for API providers, including workflow decision kickoff."""
    run.setdefault("register_errors", [])
    run.setdefault("tool_call_misses", 0)
    run.setdefault("turn_limit_exhausted", False)
    secret_scope = run["project_id"] if run.get("chain_source") == "project" else None
    # F130: a remote API connection's model calls run as Jobs on its Agent (remote_api).
    # The owner rule and the target Agent are checked before anything else happens.
    # F130: a personal local API connection (a user's own API AI this server calls) runs only
    # for its owner, with its owner's key, and only toward a public address (personal_api).
    remote_transport = None
    personal_local = provider_personal_api.is_personal_local_api(provider)
    if provider_remote_api.is_remote_api(provider):
        refused = provider_remote_api.precheck(provider, run)
        if refused is not None:
            return refused
    elif personal_local:
        refused = provider_personal_api.precheck(provider, run)
        if refused is not None:
            return refused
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
        return "spawn_failed", "api_key_unreadable"
    if not key:
        return "spawn_failed", "api_key_not_set"
    logger.info(
        "ai-invoke %s: api provider %s key present (len=%d)",
        run["run_id"], provider.get("id"), len(key),
    )
    if provider_remote_api.is_remote_api(provider):
        remote_transport = provider_remote_api.run_transport(provider, run)
    elif personal_local:
        remote_transport = provider_api.public_http_post
    remote_wire = {"post": remote_transport} if remote_transport is not None else {}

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
            return "api_error", "conversation_context_unavailable"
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
                + "\n"
                + json.dumps(chat_context, ensure_ascii=False)
                + ("\n\n" + "\n".join(chat_hints) if chat_hints else "")
            ),
        })
    terminal_spec = terminal_prompt.finalize_messages(
        conversation, locale=run.get("continuation_locale") or run.get("locale"),
        fallback_kind=effective_action_scope(run),
    )
    # A chat that can neither write source (no `commit` in its block) nor run commands is
    # read-only: its re-request must not invite it to "change" anything.
    read_only_chat = bool(is_chat and not run_command_offered
                          and "commit" not in terminal_spec["form"])
    turn = 0
    # Only a natural loop-boundary exit represents exhausted API turns. A model HTTP
    # or transport failure can happen on the final numbered turn but has priority over
    # the limit diagnosis.
    model_call_failed = False

    while turn < max_turns:
        turn += 1
        run["_api_turn"] = turn
        if run["cancel_event"].is_set():
            break
        # the model-call loop keeps the ORIGINAL reading. It has no
        # subprocess to watch and no watchdog attached, so `_stall_remaining_sec` would
        # return this very number anyway; naming `_remaining_sec` here keeps the API
        # call ceiling and its cancel/timeout behaviour bit-for-bit unchanged.
        remaining = loop_remaining()
        if remaining <= 0:
            run["timed_out"] = True
            break
        tool_specs = None
        if workflow_pending:
            tool_name, tool_desc, tool_schema = _DECIDE_TOOL_NAME, _DECIDE_TOOL_DESC, _DECIDE_TOOL_SCHEMA
        elif conflict_pending:
            tool_specs = conflict_specs
            tool_name, tool_desc, tool_schema = tool_specs, "", {}
        elif is_chat and chat_tool_specs is not None:
            tool_specs = chat_tool_specs
            tool_name, tool_desc, tool_schema = tool_specs, "", {}
        elif is_chat:
            tool_specs = _chat_tool_definitions()
            if not chat_commands_offered:
                tool_specs = [spec for spec in tool_specs if spec["name"] != chat_command_service.TOOL_NAME]
            tool_name, tool_desc, tool_schema = tool_specs, "", {}
        elif is_sequence_edit:
            tool_name, tool_desc, tool_schema = (
                _SEQUENCE_EDIT_TOOL_NAME, _SEQUENCE_EDIT_TOOL_DESC, _SEQUENCE_EDIT_TOOL_SCHEMA
            )
        elif run.get("action_scope") == "workflow_decide" or not run.get("doc_ref"):
            # Compatibility for the post-decision continuation and old isolated harnesses.
            # Production document runs always carry doc_ref and take the mediated registry.
            tool_name, tool_desc, tool_schema = _REGISTER_TOOL_NAME, _REGISTER_TOOL_DESC, _REGISTER_TOOL_SCHEMA
        else:
            try:
                tool_specs = api_server_tools.definitions_for_run(run)
            except api_server_tools.ToolError as exc:
                return "api_error", exc.reason
            tool_name, tool_desc, tool_schema = tool_specs, "", {}
        # ( 2/3.3): counted whether the call below succeeds, raises, or
        # times out -- "how many model calls did this hop make" is the question, not
        # "how many succeeded". model_last_http_status uses the same 0/exc.code sentinel
        # convention as last_tool_status; the adapters below do not surface the real
        # success-path status without widening _http_post_json's contract (shared with
        # _call_openai/_call_anthropic and monkeypatched directly by existing tests as a
        # dict-returning function) -- OpenAI/Anthropic-compatible chat completions are
        # 200 on any non-raising return, so that is what a success is recorded as.
        startup_attempt = 0
        while True:
            attempt_remaining = loop_remaining()
            if attempt_remaining <= 0:
                run["timed_out"] = True
                break
            call_timeout = (None if run.get("chat_timeout_sec") is None else attempt_remaining) if run.get("chat_timeout_policy") else min(attempt_remaining, API_CALL_MAX_TIMEOUT_SEC)
            startup_attempt += 1
            run["model_http_calls"] = run.get("model_http_calls", 0) + 1
            try:
                if kind == "claude":
                    model_response = _chat_model_call(run, _svc()._call_anthropic,
                        base_url, model, key, conversation, call_timeout,
                        tool_name, tool_desc, tool_schema, True,
                        **({"max_tokens": API_CONFLICT_MAX_TOKENS} if conflict_pending else {}),
                        **remote_wire,
                    )
                else:
                    model_response = _chat_model_call(run, _svc()._call_openai,
                        base_url, model, key, conversation, call_timeout,
                        tool_name, tool_desc, tool_schema, True,
                        **remote_wire,
                    )
                reply_text, tool_call, assistant_msg = model_response
                role_invocations.api_response(run, model_response)
                model_call_failed = False
                run["model_last_http_status"] = 200
                trace = _api_trace_turn(
                    run, turn, model_status=200, response_text=bool(reply_text),
                )
                if turn == 1 and startup_attempt > 1:
                    trace["startup_attempt"] = startup_attempt
                    trace["startup_result"] = "started"
                break
            except urllib.error.HTTPError as exc:
                role_invocations.api_response(run, exc=exc)
                model_call_failed = True
                run["model_last_http_status"] = exc.code
                trace = _api_trace_turn(run, turn, model_status=exc.code)
                trace["disposition"] = "model_http_error"
                if turn == 1:
                    trace["startup_attempt"] = startup_attempt
                    trace["startup_result"] = "failed"
                    run["api_turns_used"] = turn
                    return "api_error", f"{exc.code} {exc.reason}"
                logger.warning("ai-invoke %s: api error after first turn: %s", run["run_id"], exc)
                break
            except Exception as exc:
                if run["cancel_event"].is_set() or run.get("timed_out"):
                    return "api_error", str(exc)
                role_invocations.api_response(run, exc=exc)
                model_call_failed = True
                run["model_last_http_status"] = 0
                trace = _api_trace_turn(run, turn, model_status=0)
                trace["disposition"] = "model_transport_error"
                detail = str(exc)[:500]
                if turn == 1:
                    trace["startup_attempt"] = startup_attempt
                    trace["startup_result"] = "failed"
                    trace["detail"] = detail
                    retryable = provider_api._is_transient_startup_transport_error(exc)
                    retries_used = startup_attempt - 1
                    if retryable and retries_used < API_STARTUP_TRANSPORT_MAX_RETRIES:
                        run["startup_retry_count"] = retries_used + 1
                        run.setdefault("startup_retry_history", []).append({
                            "provider_id": provider.get("id"),
                            "retry_no": retries_used + 1,
                            "detail": detail,
                        })
                        trace["startup_result"] = "retrying"
                        remaining = _svc()._remaining_sec(run)
                        delay = min(
                            API_STARTUP_TRANSPORT_BACKOFF_SEC * startup_attempt,
                            max(0.0, remaining),
                        )
                        logger.warning(
                            "ai-invoke %s: transient startup transport failure for %s; "
                            "same-provider retry %d/%d: %s",
                            run["run_id"], provider.get("id"), retries_used + 1,
                            API_STARTUP_TRANSPORT_MAX_RETRIES, exc,
                        )
                        if delay > 0 and run["cancel_event"].wait(delay):
                            run["api_turns_used"] = turn
                            return "spawn_failed", detail
                        continue
                    run["api_turns_used"] = turn
                    return "spawn_failed", detail
                logger.warning(
                    "ai-invoke %s: api transport error after first turn: %s",
                    run["run_id"], exc,
                )
                break

        if model_call_failed:
            break
        conversation.append(assistant_msg)
        if reply_text:
            last_text = reply_text
        tool_calls = tool_call if isinstance(tool_call, list) else ([tool_call] if tool_call else [])
        is_glm_openai = provider_api._is_glm_openai_provider(provider)
        if tool_specs is None and not is_glm_openai:
            # Restore the established direct-tool boundary before counting calls: a
            # non-GLM provider that returns a name other than the sole exposed tool is
            # indistinguishable from no tool call and must enter the miss/nudge path.
            tool_calls = [call for call in tool_calls if (call.get("name") or tool_name) == tool_name]
        run["tool_calls_received"] = run.get("tool_calls_received", 0) + len(tool_calls)
        trace["received"] = len(tool_calls)
        if not tool_calls:
            trace["disposition"] = "nudge" if run["tool_call_misses"] < _svc().API_MAX_TOOL_NUDGES else "no_tool"
            run["tool_call_misses"] += 1
            if run["tool_call_misses"] <= _svc().API_MAX_TOOL_NUDGES:
                # The nudge is a server-written last user message: it ends with the same
                # "what to do now" block as the first request (never a tool reply).
                nudge = (
                    (f"The required action is not complete. Call the `{tool_name}` tool now with the actual full payload. "
                     if tool_specs is None else
                     "Use the available tools to "
                     + ("inspect" if read_only_chat else "inspect or change")
                     + " the bound work, then call "
                     f"`{_completion_tool_name(tool_specs)}` when complete. ")
                    + "Do not merely say that you registered or attached it."
                )
                conversation.append({
                    "role": "user",
                    "content": terminal_prompt.finalize_nudge(nudge, terminal_spec),
                })
                continue
            break

        if tool_specs is not None:
            exposed = {item["name"]: item for item in tool_specs}
            validation_errors = []
            # L#3 W1/W3: every received call of a chat run is handed to the
            # call acceptance port exactly once, right here -- before any normalization or schema
            # validation, with the provider's original input. The answer (server call context or
            # None) is only ever passed to a ``call_handler`` below.
            call_contexts = [chat_run_hooks.accept_chat_call(run, call) if is_chat else None
                             for call in tool_calls]
            for call in tool_calls:
                try:
                    spec = exposed.get(call.get("name"))
                    if spec is None and is_chat and call.get("name") == chat_command_service.TOOL_NAME:
                        # Withheld from a read-only chat, asked for anyway: the same explicit
                        # refusal the CLI transport gives, in this same conversation; nothing runs.
                        raise api_server_tools.ToolError(
                            403, _CHAT_COMMAND_WITHHELD,
                            "this AI chat run was issued without source write access; no command was run",
                        )
                    if spec is None:
                        raise api_server_tools.ToolError(422, "invalid_tool_call")
                    tool_input = call.get("input")
                    if call["name"] == "read_document":
                        tool_input = api_server_tools.normalize_read_document_input(tool_input)
                    elif call["name"] == "read_help":
                        tool_input = api_server_tools.normalize_read_help_input(tool_input)
                    elif call["name"] == "register_document" and _run_register_context(run).get("action") == "edit":
                        pass  # ordered edit port receives original input, before schema/allowlist filtering.
                    elif call["name"] in chat_tool_own_validation:
                        pass  # L#3 W3: the tool maps its own input errors (P#2).
                    else:
                        api_server_tools.validate(spec["schema"], tool_input)
                    call["input"] = tool_input
                    trace["valid"] += 1
                    validation_errors.append(None)
                except api_server_tools.ToolError as exc:
                    validation_errors.append(exc)

            completion_call = None
            # a tool the model asked for in this turn that did not succeed. The
            # model has not seen that failure yet, so a resolve sent alongside it is a guess.
            failed_tools: list[str] = []
            for call, validation_error, call_context in zip(tool_calls, validation_errors, call_contexts):
                if validation_error is not None:
                    _status, resp = api_server_tools.error_payload(
                        call.get("name") or "tool_call", validation_error
                    )
                    if validation_error.reason == _CHAT_COMMAND_WITHHELD:
                        resp["error"]["code"] = _CHAT_COMMAND_WITHHELD
                    conversation.append(_svc()._tool_result_msg(
                        kind, call, json.dumps(resp, ensure_ascii=False)[:16000]
                    ))
                    if not (exposed.get(call.get("name")) or {}).get("completion"):
                        failed_tools.append(str(call.get("name") or "tool_call"))
                    continue
                if exposed[call["name"]].get("completion") or call["name"] == _REGISTER_TOOL_NAME:
                    if completion_call is None:
                        completion_call = call
                        trace["completion_selected"] = True
                        # : validated and about to be dispatched to the
                        # register handler below (_inbox_register) -- counted here, at the
                        # ONE call that survives the duplicate-register rejection just below.
                        run["tool_calls_executed"] = run.get("tool_calls_executed", 0) + 1
                    else:
                        duplicate = api_server_tools.ToolError(422, "invalid_tool_call")
                        _status, resp = api_server_tools.error_payload(call["name"], duplicate)
                        conversation.append(_svc()._tool_result_msg(
                            kind, call, json.dumps(resp, ensure_ascii=False)[:16000]
                        ))
                    continue
                if conflict_pending and conflict_source_calls >= conflict_source_budget:
                    # bounded like the turns -- refused, never run.
                    _status, resp = api_server_tools.error_payload(call["name"], api_server_tools.ToolError(
                        429, "tool_call_budget_exhausted",
                        f"this run's {conflict_source_budget} read-tool calls are used up; submit what "
                        "you have fully read, or stop without guessing",
                    ))
                    _api_trace_tool(trace, call["name"], _status)
                    conversation.append(_svc()._tool_result_msg(kind, call, json.dumps(resp, ensure_ascii=False)))
                    failed_tools.append(call["name"])
                    continue
                if conflict_pending:
                    conflict_source_calls += 1
                # : sent to a real handler regardless of what it
                # returns -- "executed" counts dispatch, not success.
                run["tool_calls_executed"] = run.get("tool_calls_executed", 0) + 1
                try:
                    if call["name"] in api_server_tools.SOURCE_OPS:
                        run["source_tool_calls"] = int(run.get("source_tool_calls") or 0) + 1
                        _status, resp = api_server_tools.source_call(run, current_token, call["name"], call["input"])
                    elif call["name"] in api_server_tools.SELF_CHECK_NAMES:
                        _status, resp = api_server_tools.self_check_call(run, current_token, call["name"], call["input"])
                    elif call["name"] == api_server_tools.ATTACHMENT_REQUEST_NAME and not is_chat:
                        # stored at once, decided later by a person.
                        _status, resp = api_server_tools.attachment_request_call(run, call["input"])
                    elif call["name"] == "request_source_snapshot":
                        _status, resp = api_server_tools.request_source_snapshot(
                            run, current_token, call["input"],
                            min(_svc()._remaining_sec(run), _absolute_remaining_sec(run)),
                        )
                    elif call["name"] == "access_source_snapshot":
                        _status, resp = api_server_tools.access_source_snapshot(run, current_token, call["input"])
                    elif call["name"] == "run_source_snapshot":
                        _status, resp = api_server_tools.run_source_snapshot(
                            run, current_token, call["input"], _svc()._remaining_sec(run)
                        )
                    elif call["name"] == "search_question_answers":
                        from flowgate.workspace.question import tools as question_tools
                        _status, resp = question_tools.search(run, current_token, call["input"])
                    elif call["name"] == "read_document":
                        _status, resp = _svc()._api_read_document(run, current_token, call["input"])
                    elif call["name"] == "read_help":
                        _status, resp = api_server_tools.read_help(run, current_token, call["input"])
                    elif call["name"] in chat_tool_handlers:
                        # blocks this same loop while a command waits
                        # for the user's decision and runs; the result returns to this
                        # conversation and the model continues from it.
                        if call["name"] in chat_tool_call_handlers:
                            # L#3 W3: the call context only; the handler
                            # reads the input from the frozen record of that accepted call.
                            _status, resp = chat_tool_call_handlers[call["name"]](run, call_context)
                        else:
                            _status, resp = chat_tool_handlers[call["name"]](run, call["input"])
                    elif call["name"] == _CHAT_HISTORY_TOOL_NAME:
                        _status, resp = _conversation_history_read(
                            run, current_token, call["input"]
                        )
                    elif is_chat and call["name"] == chat_command_service.TOOL_NAME:
                        # (no chat tool port handler registered): blocks this same
                        # loop while the request waits for the user's decision and runs; the
                        # result returns to this conversation.
                        _status, resp = chat_command_service.run_tool(
                            run, call["input"], min(_svc()._remaining_sec(run), _absolute_remaining_sec(run))
                        )
                    else:
                        _status, resp = _api_create_question(run, current_token, call["input"])
                except api_server_tools.ToolError as exc:
                    _status, resp = api_server_tools.error_payload(call["name"], exc)
                except Exception as exc:
                    if not conflict_pending:
                        raise
                    # a failed read is a tool result the model must see, not
                    # the end of the run and never something to resolve around.
                    logger.warning("ai-invoke %s: conflict tool %s failed: %s", run["run_id"], call["name"], exc)
                    _status, resp = api_server_tools.error_payload(
                        call["name"], api_server_tools.ToolError(503, "tool_failed", str(exc)[:300] or "tool failed"),
                    )
                if conflict_pending and not _conflict_tool_result_well_formed(_status, resp):
                    # `{}`, a missing/non-boolean `ok`, an `ok` the status
                    # contradicts, or a failure without an error is not a read -- a failure.
                    _status, resp = api_server_tools.error_payload(
                        call["name"], api_server_tools.ToolError(502, "malformed_tool_result"),
                    )
                # ( 3.3): read_document/create_question both dispatch
                # through _api_bound_request -- one self-HTTP call point, one name. The
                # other two branches above (SOURCE_OPS, read_help) are direct
                # in-process handlers, never self-HTTP, and stay out of last_tool_name
                # entirely (DB0005 2 scope note).
                if (
                    call["name"] not in api_server_tools.SOURCE_OPS
                    and call["name"] not in (
                        "read_help", _CHAT_HISTORY_TOOL_NAME, chat_command_service.TOOL_NAME,
                        api_server_tools.ATTACHMENT_REQUEST_NAME, *api_server_tools.SNAPSHOT_NAMES,
                    )
                    and call["name"] not in chat_tool_handlers
                ):
                    run["last_tool_name"] = "api_bound_request"
                    run["last_tool_status"] = _status
                    run["last_tool_error"] = (
                        None if 200 <= _status < 300 else _registration_error_summary(resp)[:500]
                    )
                trace["dispatched"] += 1
                result_text = json.dumps(resp, ensure_ascii=False)
                if conflict_pending and len(result_text) > API_TOOL_RESULT_MAX_CHARS:
                    # a cut-off read looks like a whole one; refuse it instead.
                    _status, resp = api_server_tools.error_payload(call["name"], api_server_tools.ToolError(
                        413, "result_too_large",
                        f"the result is {len(result_text)} characters and tool results are limited to "
                        f"{API_TOOL_RESULT_MAX_CHARS}; read a narrower start_line/end_line range",
                    ))
                    result_text = json.dumps(resp, ensure_ascii=False)
                _api_trace_tool(trace, call["name"], _status)
                result_msg = _svc()._tool_result_msg(kind, call, result_text[:API_TOOL_RESULT_MAX_CHARS])
                conversation.append(result_msg)
                if conflict_pending:
                    conflict_read_msgs.append((turn, result_msg))
                if not 200 <= _status < 300:
                    failed_tools.append(call["name"])
            if completion_call is None:
                trace["disposition"] = "direct_tools_only"
                continue
            if conflict_pending and failed_tools:
                # the server, not the model's caution, keeps a guess out of the
                # merge -- the resolve is never dispatched, so no file, index stage or session
                # state moves. The model gets the failures and must re-read successfully
                # (then submit in a later turn) or stop.
                run["tool_calls_executed"] = max(0, run.get("tool_calls_executed", 0) - 1)
                run["conflict_blocked_submits"] = run.get("conflict_blocked_submits", 0) + 1
                trace["disposition"] = "completion_blocked"
                _status, resp = api_server_tools.error_payload(completion_call["name"], api_server_tools.ToolError(
                    409, "prerequisite_tool_failed",
                    f"not submitted: {', '.join(sorted(set(failed_tools)))} failed in this same turn, so this "
                    "resolution was written without that result. Nothing was written or staged. Re-read what "
                    "you need until it succeeds and submit in a later turn, or stop without guessing.",
                ))
                _api_trace_tool(trace, completion_call["name"], _status)
                conversation.append(_svc()._tool_result_msg(
                    kind, completion_call, json.dumps(resp, ensure_ascii=False)
                ))
                continue
            tool_call = completion_call
        else:
            if not is_glm_openai:
                # Preserve established OpenAI/Anthropic direct-scope behavior.
                run["tool_calls_executed"] = run.get("tool_calls_executed", 0) + 1
                tool_call = tool_calls[0]
            else:
                # A forced GLM provider choice is untrusted input: emit a result for every
                # received call, and dispatch exactly one validated call.
                completion_call = None
                for call in tool_calls:
                    call_name = call.get("name") or tool_name
                    call["name"] = call_name
                    try:
                        if call_name != tool_name:
                            raise api_server_tools.ToolError(422, "invalid_tool_call")
                        if not (call_name == "register_document" and _run_register_context(run).get("action") == "edit"):
                            api_server_tools.validate(tool_schema, call.get("input"))
                    except api_server_tools.ToolError as exc:
                        _status, resp = api_server_tools.error_payload(call_name or "tool_call", exc)
                        conversation.append(_svc()._tool_result_msg(
                            kind, call, json.dumps(resp, ensure_ascii=False)[:16000]
                        ))
                        continue
                    if completion_call is not None:
                        duplicate = api_server_tools.ToolError(422, "invalid_tool_call")
                        _status, resp = api_server_tools.error_payload(call_name, duplicate)
                        conversation.append(_svc()._tool_result_msg(
                            kind, call, json.dumps(resp, ensure_ascii=False)[:16000]
                        ))
                        continue
                    completion_call = call
                    run["tool_calls_executed"] = run.get("tool_calls_executed", 0) + 1
                if completion_call is None:
                    continue
                tool_call = completion_call

        if workflow_pending:
            status, resp = _svc()._workflow_decide(run, current_token, tool_call["input"])
            run["last_tool_name"] = "workflow_decide"
            run["last_tool_status"] = status
            run["last_tool_error"] = None if 200 <= status < 300 else _registration_error_summary(resp)[:500]
            if 200 <= status < 300:
                workflow_pending = False
                next_token = resp.get("next_token")
                next_mention = resp.get("next_mention")
                resolved_target = resp.get("continuation_target_seq")
                if run.get("target_to_end") and isinstance(resolved_target, int) and resolved_target > 0:
                    # resolved_target is an item_seq — count the decided
                    # sequence's worker items instead of subtracting the group doc seq.
                    resolved = admission._continuation_docs_target(
                        run["doc_ref"],
                        resolved_target,
                        pending_only=False,
                        continuation_instruction_mode=run["continuation_instruction_mode"],
                        continuation_auto_approve_item_seqs=run.get("continuation_auto_approve_item_seqs"),
                    )
                    if resolved is not None:
                        run["docs_target"] = resolved
                        # A to-end workflow-decision run starts before the sequence
                        # exists, so its chain target is resolved exactly once here.
                        if run.get("chain_docs_target", 0) <= 0:
                            run["chain_docs_target"] = resolved
                    max_turns = max(max_turns, turn + max(1, run["docs_target"]) * _svc().API_MAX_TURNS_PER_DOC)
                if next_token:
                    current_token = next_token
                    _adopt_continuation_token(run, next_token)
                result_text = next_mention or json.dumps(resp, ensure_ascii=False)[:4000]
                conversation.append(_svc()._tool_result_msg(kind, tool_call, result_text))
                if run["mode"] == "single" or not next_token:
                    break
                continue
            conversation.append(_svc()._tool_result_msg(
                kind, tool_call,
                f"Workflow decision failed (HTTP {status}): {json.dumps(resp, ensure_ascii=False)[:2000]}",
            ))
            continue

        if conflict_pending:
            status, resp = _resolve_conflict(run, current_token, tool_call["input"])
            run["last_tool_name"] = "resolve_conflict"
            run["last_tool_status"] = status
            run["last_tool_error"] = None if 200 <= status < 300 else _registration_error_summary(resp)[:500]
            if 200 <= status < 300:
                result = resp.get("result") if isinstance(resp, dict) else None
                if isinstance(result, dict) and result.get("status") == "conflict":
                    # accepted, but conflicts remain (complete=false, or files
                    # left). The server already wrote and staged what it accepted; the run
                    # goes on to the rest instead of ending here.
                    run["conflict_partial_submits"] = run.get("conflict_partial_submits", 0) + 1
                    _elide_conflict_reads(kind, conflict_read_msgs, turn)
                    remaining = result.get("remaining_conflicts") or []
                    conversation.append(_svc()._tool_result_msg(kind, tool_call, (
                        json.dumps(resp, ensure_ascii=False)[:4000] + "\n"
                        + ("Accepted. Continue with remaining_conflicts, then call resolve_git_conflict "
                           "with complete=true." if remaining else
                           "Accepted. No conflicts remain: call resolve_git_conflict with "
                           "{\"files\": [], \"complete\": true} to finish.")
                    )))
                    continue
                conversation.append(_svc()._tool_result_msg(kind, tool_call, json.dumps(resp, ensure_ascii=False)[:4000]))
                break
            conversation.append(_svc()._tool_result_msg(
                kind, tool_call,
                f"Conflict resolve failed (HTTP {status}): {json.dumps(resp, ensure_ascii=False)[:2000]}",
            ))
            continue

        if tool_call.get("name") in ("answer_question", "escalate_question"):
            from flowgate.workspace.question import tools as question_tools
            item_id = question_tools.responder_item(run)
            if item_id is None:
                status, resp = 409, {"error": "question_responder_claim_lost"}
            else:
                operation = "answers" if tool_call["name"] == "answer_question" else "escalate"
                status, resp = _api_bound_request(run, current_token,
                    f"/q/{run['doc_ref']}/items/{item_id}/{operation}", "POST", tool_call["input"])
            run["last_tool_name"], run["last_tool_status"] = tool_call["name"], status
            conversation.append(_svc()._tool_result_msg(kind, tool_call, json.dumps(resp, ensure_ascii=False)))
            if 200 <= status < 300:
                registered += 1
                break
            run["last_tool_error"] = _registration_error_summary(resp)[:500]
            continue

        if is_chat:
            status, resp = _svc()._conversation_turn_register(run, current_token, tool_call["input"])
            run["last_tool_name"] = "conversation_turn_register"
            run["last_tool_status"] = status
            submission_ledger.record(run, ok=200 <= status < 300, status=status,
                                     via="api_worker", action="chat")
            if 200 <= status < 300:
                run["last_tool_error"] = None
                registered += 1
                break
            reason = _registration_error_summary(resp)
            run["last_tool_error"] = reason[:500]
            run["register_errors"].append({"status": status, "reason": reason, "turn": turn})
            conversation.append(_svc()._tool_result_msg(
                kind, tool_call,
                f"Chat reply registration failed (HTTP {status}): {json.dumps(resp, ensure_ascii=False)[:2000]}",
            ))
            continue

        if is_sequence_edit:
            status, resp = _sequence_edit_register(run, current_token, tool_call["input"])
            run["last_tool_name"] = "sequence_edit_register"
            run["last_tool_status"] = status
            submission_ledger.record(run, ok=200 <= status < 300, status=status,
                                     via="api_worker", action="sequence_edit")
            if 200 <= status < 300:
                run["last_tool_error"] = None
                registered += 1
                break
            reason = _registration_error_summary(resp)
            run["last_tool_error"] = reason[:500]
            run["register_errors"].append({"status": status, "reason": reason, "turn": turn})
            conversation.append(_svc()._tool_result_msg(
                kind, tool_call,
                f"Workflow sequence registration failed (HTTP {status}): "
                f"{json.dumps(resp, ensure_ascii=False)[:2000]}",
            ))
            continue

        trace["register_attempted"] = True
        edit_register = _run_register_context(run).get("action") == "edit"
        status, resp = _svc()._inbox_register(run, current_token, tool_call["input"])
        trace["dispatched"] += 1
        _api_trace_tool(trace, "register_document", status, registration=True)
        run["last_tool_name"] = "inbox_register"
        run["last_tool_status"] = status
        # in-process refusals (binding / preflight) never reach the inbox hook;
        # a duplicate of an inbox-recorded event changes no order.
        _resp = resp if isinstance(resp, dict) else {}
        submission_ledger.record(
            run, ok=200 <= status < 300, status=status, via="api_worker",
            action=(tool_call.get("input") or {}).get("action") if isinstance(tool_call.get("input"), dict) else None,
            doc_id=_resp.get("doc_id") if 200 <= status < 300 else None,
            revision_no=_resp.get("revision_no") if 200 <= status < 300 else None,
            token_id=run.get("current_token_id") or run.get("token_id"),
            token_doc_ref=(_run_register_context(run) or {}).get("doc"))
        if 200 <= status < 300:
            trace["register_succeeded"] = True
            trace["disposition"] = "registered"
            run["last_tool_error"] = None
            registered += 1
            next_token = resp.get("next_token")
            next_mention = resp.get("next_mention")
            if next_token:
                current_token = next_token
                # The hop moved: adopt the new token AND its axes atomically, so a
                # delayed call holding the previous one is refused at the next bind.
                _adopt_continuation_token(run, next_token)
            result_text = json.dumps(resp, ensure_ascii=False) if edit_register else (next_mention or json.dumps(
                {k: resp.get(k) for k in ("ok", "doc_id", "message") if k in resp},
                ensure_ascii=False,
            ))
            conversation.append(_svc()._tool_result_msg(kind, tool_call, result_text))
            if run["mode"] == "single" or registered >= run["docs_target"] or not next_token:
                break
        else:
            trace["disposition"] = "register_failed"
            reason = _registration_error_summary(resp)
            run["last_tool_error"] = reason[:500]
            if not _absorb_binding_failure(run, resp, turn):
                run["register_errors"].append({
                    "status": status,
                    "reason": reason,
                    "turn": turn,
                })
            conversation.append(_svc()._tool_result_msg(
                kind, tool_call,
                json.dumps(resp, ensure_ascii=False) if edit_register else
                f"Registration failed (HTTP {status}): {json.dumps(resp, ensure_ascii=False)[:2000]}",
            ))

    # a chat model can still finish with plain assistant text instead of
    # calling the forced tool (or exhaust its turns after a rejected tool call).  That
    # text used to survive only as the diagnostic last_message, leaving the conversation
    # completely empty.  If no chat turn was registered, make one final append attempt
    # through the exact same token-bound/idempotent endpoint.  Never run this after a
    # successful tool registration, so an acknowledged reply cannot be duplicated.
    if (
        is_chat
        and registered == 0
        and last_text
        and last_text.strip()
        and not run["cancel_event"].is_set()
        and not run.get("timed_out")
    ):
        status, resp = _svc()._conversation_turn_register(run, current_token, {"body": last_text})
        run["last_tool_name"] = "conversation_turn_register"
        run["last_tool_status"] = status
        submission_ledger.record(run, ok=200 <= status < 300, status=status,
                                 via="api_worker", action="chat")
        if 200 <= status < 300:
            run["last_tool_error"] = None
            registered += 1
        else:
            reason = _registration_error_summary(resp)
            run["last_tool_error"] = reason[:500]
            run["register_errors"].append({"status": status, "reason": reason, "turn": turn})

    goal_met = (
        not workflow_pending
        and (
            (run.get("action_scope") == "workflow_decide" and run["mode"] == "single")
            or registered >= run["docs_target"]
        )
    )
    if (
        turn >= max_turns
        and not goal_met
        and not run["cancel_event"].is_set()
        and not run.get("timed_out")
        and not model_call_failed
    ):
        run["turn_limit_exhausted"] = True

    # : the loop's own exit turn -- set once, here, regardless of
    # which branch above broke out of it.
    run["api_turns_used"] = turn
    run["exit_code"] = None
    run["last_message"] = oracle_module._truncate_front(last_text)
    run["last_message_received"] = bool(last_text)
    return "started_ok", None
