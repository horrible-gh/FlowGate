"""The model call of one turn of the API provider tool loop, with the retries of the first turn."""

from __future__ import annotations

import urllib.error

from flowgate.ai.source.tools import api_server as api_server_tools
from flowgate.ai.invoke.engine.worker_api_setup import (
    END_LOOP, PROCEED, LoopSetup, LoopState, LoopTurn, Step, return_now,
)
from flowgate.ai.invoke.engine.worker_tools import (
    chat_command_service, _api_trace_turn, _chat_model_call, _chat_tool_definitions,
)
from flowgate.ai.invoke.engine import oracle as oracle_module
from flowgate.ai.invoke.engine.providers import api as provider_api, remote_api as provider_remote_api
from flowgate.ai.invoke.engine.runtime import (
    API_CALL_MAX_TIMEOUT_SEC, API_CONFLICT_MAX_TOKENS, API_STARTUP_TRANSPORT_BACKOFF_SEC,
    API_STARTUP_TRANSPORT_MAX_RETRIES, _DECIDE_TOOL_DESC, _DECIDE_TOOL_NAME, _DECIDE_TOOL_SCHEMA,
    _REGISTER_TOOL_DESC, _REGISTER_TOOL_NAME, _REGISTER_TOOL_SCHEMA, _SEQUENCE_EDIT_TOOL_DESC,
    _SEQUENCE_EDIT_TOOL_NAME, _SEQUENCE_EDIT_TOOL_SCHEMA, _svc, logger,
)
from flowgate.ai.roles import invocations as role_invocations


def select_tools(run: dict, setup: LoopSetup, state: LoopState, this_turn: LoopTurn) -> Step:
    """Choose what this turn offers the model: a list of tools, or the one tool it must call."""
    tool_specs = None
    if state.workflow_pending:
        tool_name, tool_desc, tool_schema = _DECIDE_TOOL_NAME, _DECIDE_TOOL_DESC, _DECIDE_TOOL_SCHEMA
    elif setup.conflict_pending:
        tool_specs = setup.conflict_specs
        tool_name, tool_desc, tool_schema = tool_specs, "", {}
    elif setup.is_chat and setup.chat_tool_specs is not None:
        tool_specs = setup.chat_tool_specs
        tool_name, tool_desc, tool_schema = tool_specs, "", {}
    elif setup.is_chat:
        tool_specs = _chat_tool_definitions()
        if not setup.chat_commands_offered:
            tool_specs = [spec for spec in tool_specs if spec["name"] != chat_command_service.TOOL_NAME]
        tool_name, tool_desc, tool_schema = tool_specs, "", {}
    elif setup.is_sequence_edit:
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
            return return_now("api_error", exc.reason)
        tool_name, tool_desc, tool_schema = tool_specs, "", {}
    this_turn.tool_specs = tool_specs
    this_turn.tool_name, this_turn.tool_desc, this_turn.tool_schema = tool_name, tool_desc, tool_schema
    return PROCEED


def call_model(
    provider: dict, run: dict, setup: LoopSetup, state: LoopState, this_turn: LoopTurn,
) -> Step:
    """Call the model; a transient transport failure of the first turn is tried again, and a request whose images
    the model server refuses is sent once more without them.

    When the run's time is up before a call, the loop ends here: there is no answer to handle.
    """
    images = state.images
    if images is not None:
        state.conversation.extend(images.follow_ups())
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
        attempt_remaining = setup.loop_remaining()
        if attempt_remaining <= 0:
            run["timed_out"] = True
            return END_LOOP
        call_timeout = (None if run.get("chat_timeout_sec") is None else attempt_remaining) if run.get("chat_timeout_policy") else min(attempt_remaining, API_CALL_MAX_TIMEOUT_SEC)
        startup_attempt += 1
        run["model_http_calls"] = run.get("model_http_calls", 0) + 1
        try:
            if setup.kind == "claude":
                model_response = _chat_model_call(run, _svc()._call_anthropic,
                    setup.base_url, setup.model, setup.key, state.conversation, call_timeout,
                    this_turn.tool_name, this_turn.tool_desc, this_turn.tool_schema, True,
                    **({"max_tokens": API_CONFLICT_MAX_TOKENS} if setup.conflict_pending else {}),
                    # From the first call on: one that fails never gets to read the earlier turns with the images.
                    **({"system_apart": True} if images is not None and images.expected else {}),
                    **setup.remote_wire,
                )
            else:
                model_response = _chat_model_call(run, _svc()._call_openai,
                    setup.base_url, setup.model, setup.key, state.conversation, call_timeout,
                    this_turn.tool_name, this_turn.tool_desc, this_turn.tool_schema, True,
                    **setup.remote_wire,
                )
            this_turn.reply_text, this_turn.tool_call, this_turn.assistant_msg = model_response
            role_invocations.api_response(run, model_response)
            state.model_call_failed = False
            run["model_last_http_status"] = 200
            this_turn.trace = _api_trace_turn(
                run, state.turn, model_status=200, response_text=bool(this_turn.reply_text),
            )
            if state.turn == 1 and startup_attempt > 1:
                this_turn.trace["startup_attempt"] = startup_attempt
                this_turn.trace["startup_result"] = "started"
            return PROCEED
        except urllib.error.HTTPError as exc:
            if (images is not None and images.present and not run["cancel_event"].is_set()
                    and provider_api.is_image_refusal(exc)):
                role_invocations.api_response(run, exc=exc, called_again=True)
                run["model_last_http_status"] = exc.code
                _api_trace_turn(run, state.turn, model_status=exc.code)["disposition"] = "model_images_refused"
                images.withdraw(exc.code)
                logger.warning("ai-invoke %s: the model server refused the images (HTTP %s); calling again without them",
                               run["run_id"], exc.code)
                startup_attempt -= 1  # not one of the transport retries
                continue
            role_invocations.api_response(run, exc=exc)
            state.model_call_failed = True
            run["model_last_http_status"] = exc.code
            this_turn.trace = _api_trace_turn(run, state.turn, model_status=exc.code)
            this_turn.trace["disposition"] = "model_http_error"
            if state.turn == 1:
                this_turn.trace["startup_attempt"] = startup_attempt
                this_turn.trace["startup_result"] = "failed"
                run["api_turns_used"] = state.turn
                return return_now("api_error", f"{exc.code} {exc.reason}")
            logger.warning("ai-invoke %s: api error after first turn: %s", run["run_id"], exc)
            return END_LOOP
        except Exception as exc:
            if run["cancel_event"].is_set() or run.get("timed_out"):
                return return_now("api_error", str(exc))
            role_invocations.api_response(run, exc=exc)
            state.model_call_failed = True
            run["model_last_http_status"] = 0
            this_turn.trace = _api_trace_turn(run, state.turn, model_status=0)
            this_turn.trace["disposition"] = "model_transport_error"
            detail = str(exc)[:500]
            if state.turn == 1:
                this_turn.trace["startup_attempt"] = startup_attempt
                this_turn.trace["startup_result"] = "failed"
                this_turn.trace["detail"] = detail
                # The Agent leg is final, whatever error lies under it (``__context__``).
                retryable = (not isinstance(exc, provider_remote_api.RemoteApiError)
                             and provider_api._is_transient_startup_transport_error(exc))
                retries_used = startup_attempt - 1
                if retryable and retries_used < API_STARTUP_TRANSPORT_MAX_RETRIES:
                    run["startup_retry_count"] = retries_used + 1
                    run.setdefault("startup_retry_history", []).append({
                        "provider_id": provider.get("id"),
                        "retry_no": retries_used + 1,
                        "detail": detail,
                    })
                    this_turn.trace["startup_result"] = "retrying"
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
                        run["api_turns_used"] = state.turn
                        return return_now("spawn_failed", detail)
                    continue
                run["api_turns_used"] = state.turn
                return return_now("spawn_failed", detail)
            logger.warning(
                "ai-invoke %s: api transport error after first turn: %s",
                run["run_id"], exc,
            )
            if isinstance(exc, provider_remote_api.RemoteApiError):
                run["api_turns_used"] = state.turn
                run["last_message"] = oracle_module._truncate_front(state.last_text)
                run["last_message_received"] = bool(state.last_text)
                return return_now("spawn_failed", detail)
            return END_LOOP
