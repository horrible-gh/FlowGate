"""The API provider tool loop `_api_execute` (moved out of `worker.py`).

The steps of a turn live in `worker_api_call`, `worker_api_tools` and `worker_api_submit`, the
preparation in `worker_api_setup`.
"""

from __future__ import annotations

import json  # noqa: F401 - re-exported
import urllib.error  # noqa: F401 - re-exported
import urllib.request  # noqa: F401 - re-exported
from typing import Optional

from flowgate.ai.prompt import terminal_prompt
from flowgate.ai.invoke.engine import (
    oracle as oracle_module, submission_ledger, worker_api_call, worker_api_setup, worker_api_submit,
    worker_api_tools,
)
from flowgate.ai.invoke.engine.providers import api as provider_api
from flowgate.ai.invoke.engine.runtime import _svc
from flowgate.ai.invoke.engine.worker_api_setup import (
    END_LOOP, NEXT_TURN, PROCEED, LoopSetup, LoopState, LoopTurn, Step,
)
from flowgate.ai.invoke.engine.worker_tools import _completion_tool_name, _registration_error_summary

# Used by the step modules now; still importable from here.
from flowgate.ai.source.tools import api_server as api_server_tools  # noqa: F401 - re-exported
from flowgate.ai.invoke import chat_run_hooks  # noqa: F401 - re-exported
from flowgate.ai.invoke.engine.worker_tools import (  # noqa: F401 - re-exported
    chat_command_service, _CHAT_COMMAND_WITHHELD, _CHAT_HISTORY_TOOL_NAME, _absorb_binding_failure,
    _api_bound_request, _api_create_question, _api_trace_tool, _api_trace_turn, _chat_model_call,
    _chat_tool_definitions, _conflict_tool_result_well_formed, _conflict_turn_budget,
    _conversation_history_read, _elide_conflict_reads, _resolve_conflict, _sequence_edit_register,
)
from flowgate.account.settings.ai import service as ai_settings_service  # noqa: F401 - re-exported
from flowgate.infra.crypto.api_key import ApiKeyCryptoError  # noqa: F401 - re-exported
from flowgate.ai.invoke.engine import admission  # noqa: F401 - re-exported
from flowgate.ai.invoke.engine.providers import (  # noqa: F401 - re-exported
    remote_api as provider_remote_api, personal_api as provider_personal_api,
)
from flowgate.ai.invoke.engine.provenance import effective_action_scope  # noqa: F401 - re-exported
from flowgate.ai.invoke.engine.runtime import (  # noqa: F401 - re-exported
    API_CALL_MAX_TIMEOUT_SEC, API_CONFLICT_MAX_TOKENS, API_CONFLICT_SOURCE_CALLS_PER_TURN,
    API_TOOL_RESULT_MAX_CHARS, API_STARTUP_TRANSPORT_BACKOFF_SEC, API_STARTUP_TRANSPORT_MAX_RETRIES,
    _CHAT_TOOL_DESC, _CHAT_TOOL_NAME, _CHAT_TOOL_SCHEMA, _DECIDE_TOOL_DESC, _DECIDE_TOOL_NAME,
    _DECIDE_TOOL_SCHEMA, _REGISTER_TOOL_DESC, _REGISTER_TOOL_NAME, _REGISTER_TOOL_SCHEMA,
    _RESOLVE_TOOL_DESC, _RESOLVE_TOOL_NAME, _RESOLVE_TOOL_SCHEMA, _SEQUENCE_EDIT_TOOL_DESC,
    _SEQUENCE_EDIT_TOOL_NAME, _SEQUENCE_EDIT_TOOL_SCHEMA, _absolute_remaining_sec, logger,
)
from flowgate.ai.roles import invocations as role_invocations  # noqa: F401 - re-exported
from flowgate.ai.invoke.engine.worker_register import (  # noqa: F401 - re-exported
    _adopt_continuation_token, _run_register_context,
)
from flowgate.ai.invoke.engine.worker_attempt import _retry_remaining_sec  # noqa: F401 - re-exported


def _api_execute(provider: dict, prompt: str, run: dict) -> tuple[str, Optional[str]]:
    """Minimal tool loop for API providers, including workflow decision kickoff."""
    refused, key, remote_wire = worker_api_setup.prepare_connection(provider, run)
    if refused is not None:
        return refused
    refused, setup, state = worker_api_setup.prepare_loop(provider, prompt, run, key, remote_wire)
    if refused is not None:
        return refused
    state.turn = 0
    # Only a natural loop-boundary exit represents exhausted API turns. A model HTTP
    # or transport failure can happen on the final numbered turn but has priority over
    # the limit diagnosis.
    state.model_call_failed = False

    while state.turn < state.max_turns:
        state.turn += 1
        run["_api_turn"] = state.turn
        if run["cancel_event"].is_set():
            break
        # the model-call loop keeps the ORIGINAL reading. It has no
        # subprocess to watch and no watchdog attached, so `_stall_remaining_sec` would
        # return this very number anyway; naming `_remaining_sec` here keeps the API
        # call ceiling and its cancel/timeout behaviour bit-for-bit unchanged.
        remaining = setup.loop_remaining()
        if remaining <= 0:
            run["timed_out"] = True
            break
        step = _run_turn(provider, run, setup, state)
        if step.result is not None:
            return step.result
        if step is END_LOOP:
            break

    _register_last_text(run, setup, state)
    return _finish(run, state)


def _run_turn(provider: dict, run: dict, setup: LoopSetup, state: LoopState) -> Step:
    """One turn after its cancel and time checks: the model call, its tools, the submission."""
    this_turn = LoopTurn()
    step = worker_api_call.select_tools(run, setup, state, this_turn)
    if step is not PROCEED:
        return step
    step = worker_api_call.call_model(provider, run, setup, state, this_turn)
    if step is not PROCEED:
        return step
    state.conversation.append(this_turn.assistant_msg)
    if this_turn.reply_text:
        state.last_text = this_turn.reply_text
    tool_call = this_turn.tool_call
    tool_calls = tool_call if isinstance(tool_call, list) else ([tool_call] if tool_call else [])
    is_glm_openai = provider_api._is_glm_openai_provider(provider)
    if this_turn.tool_specs is None and not is_glm_openai:
        # Restore the established direct-tool boundary before counting calls: a
        # non-GLM provider that returns a name other than the sole exposed tool is
        # indistinguishable from no tool call and must enter the miss/nudge path.
        tool_calls = [call for call in tool_calls if (call.get("name") or this_turn.tool_name) == this_turn.tool_name]
    run["tool_calls_received"] = run.get("tool_calls_received", 0) + len(tool_calls)
    this_turn.trace["received"] = len(tool_calls)
    if not tool_calls:
        this_turn.trace["disposition"] = "nudge" if run["tool_call_misses"] < _svc().API_MAX_TOOL_NUDGES else "no_tool"
        run["tool_call_misses"] += 1
        if run["tool_call_misses"] <= _svc().API_MAX_TOOL_NUDGES:
            # The nudge is a server-written last user message: it ends with the same
            # "what to do now" block as the first request (never a tool reply).
            nudge = (
                (f"The required action is not complete. Call the `{this_turn.tool_name}` tool now with the actual full payload. "
                 if this_turn.tool_specs is None else
                 "Use the available tools to "
                 + ("inspect" if setup.read_only_chat else "inspect or change")
                 + " the bound work, then call "
                 f"`{_completion_tool_name(this_turn.tool_specs)}` when complete. ")
                + "Do not merely say that you registered or attached it."
            )
            state.conversation.append({
                "role": "user",
                "content": terminal_prompt.finalize_nudge(nudge, setup.terminal_spec),
            })
            return NEXT_TURN
        return END_LOOP

    this_turn.tool_calls = tool_calls
    if this_turn.tool_specs is not None:
        exposed, validation_errors, call_contexts = worker_api_tools.check_calls(run, setup, this_turn)
        completion_call, failed_tools = worker_api_tools.run_tools(
            run, setup, state, this_turn, exposed, validation_errors, call_contexts,
        )
        step = worker_api_tools.judge_submission(
            run, setup, state, this_turn, completion_call, failed_tools,
        )
    else:
        step = worker_api_tools.pick_single_call(run, setup, state, this_turn, is_glm_openai)
    if step is not PROCEED:
        return step
    return worker_api_submit.submit(run, setup, state, this_turn)


def _register_last_text(run: dict, setup: LoopSetup, state: LoopState) -> None:
    # a chat model can still finish with plain assistant text instead of
    # calling the forced tool (or exhaust its turns after a rejected tool call).  That
    # text used to survive only as the diagnostic last_message, leaving the conversation
    # completely empty.  If no chat turn was registered, make one final append attempt
    # through the exact same token-bound/idempotent endpoint.  Never run this after a
    # successful tool registration, so an acknowledged reply cannot be duplicated.
    if (
        setup.is_chat
        and state.registered == 0
        and state.last_text
        and state.last_text.strip()
        and not run["cancel_event"].is_set()
        and not run.get("timed_out")
    ):
        status, resp = _svc()._conversation_turn_register(run, state.current_token, {"body": state.last_text})
        run["last_tool_name"] = "conversation_turn_register"
        run["last_tool_status"] = status
        submission_ledger.record(run, ok=200 <= status < 300, status=status,
                                 via="api_worker", action="chat")
        if 200 <= status < 300:
            run["last_tool_error"] = None
            state.registered += 1
        else:
            reason = _registration_error_summary(resp)
            run["last_tool_error"] = reason[:500]
            run["register_errors"].append({"status": status, "reason": reason, "turn": state.turn})


def _finish(run: dict, state: LoopState) -> tuple[str, Optional[str]]:
    goal_met = (
        not state.workflow_pending
        and (
            (run.get("action_scope") == "workflow_decide" and run["mode"] == "single")
            or state.registered >= run["docs_target"]
        )
    )
    if (
        state.turn >= state.max_turns
        and not goal_met
        and not run["cancel_event"].is_set()
        and not run.get("timed_out")
        and not state.model_call_failed
    ):
        run["turn_limit_exhausted"] = True

    # : the loop's own exit turn -- set once, here, regardless of
    # which branch above broke out of it.
    run["api_turns_used"] = state.turn
    run["exit_code"] = None
    run["last_message"] = oracle_module._truncate_front(state.last_text)
    run["last_message_received"] = bool(state.last_text)
    return "started_ok", None
