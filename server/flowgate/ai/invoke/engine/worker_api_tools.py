"""The tool calls of one turn of the API provider tool loop: acceptance, checks and execution."""

from __future__ import annotations

import json
from typing import Optional

from flowgate.ai.source.tools import api_server as api_server_tools
from flowgate.ai.invoke import chat_run_hooks
from flowgate.ai.invoke.engine.worker_api_setup import (
    NEXT_TURN, PROCEED, LoopSetup, LoopState, LoopTurn, Step,
)
from flowgate.ai.invoke.engine.worker_tools import (
    chat_command_service, _CHAT_COMMAND_WITHHELD, _CHAT_HISTORY_TOOL_NAME, _api_create_question,
    _api_trace_tool, _conflict_tool_result_well_formed, _conversation_history_read,
    _registration_error_summary, _conversation_text_call, _TEXT_SEARCH_TOOL_NAME, _TEXT_TOOL_NAMES,
)
from flowgate.ai.invoke.engine.runtime import (
    API_TOOL_RESULT_MAX_CHARS, _REGISTER_TOOL_NAME, _absolute_remaining_sec, _svc, logger,
)
from flowgate.ai.invoke.engine.runtime_params import API_TEXT_READ_MAX_TURNS
from flowgate.ai.invoke.engine.worker_register import _run_register_context


def _is_new_text_answer(state: LoopState, name: str, tool_input: dict, answer: dict) -> bool:
    """Whether this answer holds a piece of a pasted text, or a search in one, the model did not have yet."""
    if name == _TEXT_SEARCH_TOOL_NAME:
        got = (name, tool_input["text_id"], tool_input["q"], tool_input.get("cursor") or 0)
    else:
        got = (name, tool_input["text_id"], answer.get("offset"), answer.get("end_offset"))
    if got in state.text_answers:
        return False
    state.text_answers.add(got)
    return True


def check_calls(run: dict, setup: LoopSetup, this_turn: LoopTurn) -> tuple[dict, list, list]:
    """``(offered tools by name, one error or None per call, one accepted call context per call)``."""
    exposed = {item["name"]: item for item in this_turn.tool_specs}
    validation_errors = []
    # L#3 W1/W3: every received call of a chat run is handed to the
    # call acceptance port exactly once, right here -- before any normalization or schema
    # validation, with the provider's original input. The answer (server call context or
    # None) is only ever passed to a ``call_handler`` below.
    call_contexts = [chat_run_hooks.accept_chat_call(run, call) if setup.is_chat else None
                     for call in this_turn.tool_calls]
    for call in this_turn.tool_calls:
        try:
            spec = exposed.get(call.get("name"))
            if spec is None and setup.is_chat and call.get("name") == chat_command_service.TOOL_NAME:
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
            elif call["name"] in setup.chat_tool_own_validation:
                pass  # L#3 W3: the tool maps its own input errors (P#2).
            else:
                api_server_tools.validate(spec["schema"], tool_input)
            call["input"] = tool_input
            this_turn.trace["valid"] += 1
            validation_errors.append(None)
        except api_server_tools.ToolError as exc:
            validation_errors.append(exc)
    return exposed, validation_errors, call_contexts


def run_tools(
    run: dict, setup: LoopSetup, state: LoopState, this_turn: LoopTurn,
    exposed: dict, validation_errors: list, call_contexts: list,
) -> tuple[Optional[dict], list[str]]:
    """Run the turn's tools in order; returns the submission it asked for and the tools that failed."""
    completion_call = None
    # a tool the model asked for in this turn that did not succeed. The
    # model has not seen that failure yet, so a resolve sent alongside it is a guess.
    failed_tools: list[str] = []
    text_read_on = False
    for call, validation_error, call_context in zip(this_turn.tool_calls, validation_errors, call_contexts):
        if validation_error is not None:
            _status, resp = api_server_tools.error_payload(
                call.get("name") or "tool_call", validation_error
            )
            if validation_error.reason == _CHAT_COMMAND_WITHHELD:
                resp["error"]["code"] = _CHAT_COMMAND_WITHHELD
            state.conversation.append(_svc()._tool_result_msg(
                setup.kind, call, json.dumps(resp, ensure_ascii=False)[:16000]
            ))
            if not (exposed.get(call.get("name")) or {}).get("completion"):
                failed_tools.append(str(call.get("name") or "tool_call"))
            continue
        if exposed[call["name"]].get("completion") or call["name"] == _REGISTER_TOOL_NAME:
            if completion_call is None:
                completion_call = call
                this_turn.trace["completion_selected"] = True
                # : validated and about to be dispatched to the
                # register handler below (_inbox_register) -- counted here, at the
                # ONE call that survives the duplicate-register rejection just below.
                run["tool_calls_executed"] = run.get("tool_calls_executed", 0) + 1
            else:
                duplicate = api_server_tools.ToolError(422, "invalid_tool_call")
                _status, resp = api_server_tools.error_payload(call["name"], duplicate)
                state.conversation.append(_svc()._tool_result_msg(
                    setup.kind, call, json.dumps(resp, ensure_ascii=False)[:16000]
                ))
            continue
        if setup.conflict_pending and state.conflict_source_calls >= setup.conflict_source_budget:
            # bounded like the turns -- refused, never run.
            _status, resp = api_server_tools.error_payload(call["name"], api_server_tools.ToolError(
                429, "tool_call_budget_exhausted",
                f"this run's {setup.conflict_source_budget} read-tool calls are used up; submit what "
                "you have fully read, or stop without guessing",
            ))
            _api_trace_tool(this_turn.trace, call["name"], _status)
            state.conversation.append(_svc()._tool_result_msg(setup.kind, call, json.dumps(resp, ensure_ascii=False)))
            failed_tools.append(call["name"])
            continue
        if setup.conflict_pending:
            state.conflict_source_calls += 1
        # : sent to a real handler regardless of what it
        # returns -- "executed" counts dispatch, not success.
        run["tool_calls_executed"] = run.get("tool_calls_executed", 0) + 1
        try:
            if call["name"] in api_server_tools.SOURCE_OPS:
                _status, resp = api_server_tools.source_call(run, state.current_token, call["name"], call["input"])
            elif call["name"] in api_server_tools.SELF_CHECK_NAMES:
                _status, resp = api_server_tools.self_check_call(run, state.current_token, call["name"], call["input"])
            elif call["name"] == api_server_tools.ATTACHMENT_REQUEST_NAME and not setup.is_chat:
                # stored at once, decided later by a person.
                _status, resp = api_server_tools.attachment_request_call(run, call["input"])
            elif call["name"] == "search_question_answers":
                from flowgate.workspace.question import tools as question_tools
                _status, resp = question_tools.search(run, state.current_token, call["input"])
            elif call["name"] == "read_document":
                _status, resp = _svc()._api_read_document(run, state.current_token, call["input"])
            elif call["name"] == "read_help":
                _status, resp = api_server_tools.read_help(run, state.current_token, call["input"])
            elif call["name"] in setup.chat_tool_handlers:
                # blocks this same loop while a command waits
                # for the user's decision and runs; the result returns to this
                # conversation and the model continues from it.
                if call["name"] in setup.chat_tool_call_handlers:
                    # L#3 W3: the call context only; the handler
                    # reads the input from the frozen record of that accepted call.
                    _status, resp = setup.chat_tool_call_handlers[call["name"]](run, call_context)
                else:
                    _status, resp = setup.chat_tool_handlers[call["name"]](run, call["input"])
            elif call["name"] == _CHAT_HISTORY_TOOL_NAME:
                _status, resp = _conversation_history_read(
                    run, state.current_token, call["input"]
                )
            elif call["name"] in _TEXT_TOOL_NAMES:
                _status, resp = _conversation_text_call(run, state.current_token, call["name"], call["input"])
                if 200 <= _status < 300 and _is_new_text_answer(state, call["name"], call["input"], resp):
                    text_read_on = True
            elif setup.is_chat and call["name"] == chat_command_service.TOOL_NAME:
                # (no chat tool port handler registered): blocks this same
                # loop while the request waits for the user's decision and runs; the
                # result returns to this conversation.
                _status, resp = chat_command_service.run_tool(
                    run, call["input"], min(_svc()._remaining_sec(run), _absolute_remaining_sec(run))
                )
            else:
                _status, resp = _api_create_question(run, state.current_token, call["input"])
        except api_server_tools.ToolError as exc:
            _status, resp = api_server_tools.error_payload(call["name"], exc)
        except Exception as exc:
            if not setup.conflict_pending:
                raise
            # a failed read is a tool result the model must see, not
            # the end of the run and never something to resolve around.
            logger.warning("ai-invoke %s: conflict tool %s failed: %s", run["run_id"], call["name"], exc)
            _status, resp = api_server_tools.error_payload(
                call["name"], api_server_tools.ToolError(503, "tool_failed", str(exc)[:300] or "tool failed"),
            )
        if setup.conflict_pending and not _conflict_tool_result_well_formed(_status, resp):
            # `{}`, a missing/non-boolean `ok`, an `ok` the status
            # contradicts, or a failure without an error is not a read -- a failure.
            _status, resp = api_server_tools.error_payload(
                call["name"], api_server_tools.ToolError(502, "malformed_tool_result"),
            )
        # ( 3.3): read_document/create_question both dispatch
        # through _api_bound_request -- one self-HTTP call point, one name. The
        # other two branches above (SOURCE_OPS, read_help) are direct
        # in-process handlers, never self-HTTP, and stay out of last_tool_name
        # entirely.
        if (
            call["name"] not in api_server_tools.SOURCE_OPS
            and call["name"] not in (
                "read_help", _CHAT_HISTORY_TOOL_NAME, *_TEXT_TOOL_NAMES, chat_command_service.TOOL_NAME,
                api_server_tools.ATTACHMENT_REQUEST_NAME,
            )
            and call["name"] not in setup.chat_tool_handlers
        ):
            run["last_tool_name"] = "api_bound_request"
            run["last_tool_status"] = _status
            run["last_tool_error"] = (
                None if 200 <= _status < 300 else _registration_error_summary(resp)[:500]
            )
        this_turn.trace["dispatched"] += 1
        result_text = json.dumps(resp, ensure_ascii=False)
        if setup.conflict_pending and len(result_text) > API_TOOL_RESULT_MAX_CHARS:
            # a cut-off read looks like a whole one; refuse it instead.
            _status, resp = api_server_tools.error_payload(call["name"], api_server_tools.ToolError(
                413, "result_too_large",
                f"the result is {len(result_text)} characters and tool results are limited to "
                f"{API_TOOL_RESULT_MAX_CHARS}; read a narrower start_line/end_line range",
            ))
            result_text = json.dumps(resp, ensure_ascii=False)
        _api_trace_tool(this_turn.trace, call["name"], _status)
        result_msg = _svc()._tool_result_msg(setup.kind, call, result_text[:API_TOOL_RESULT_MAX_CHARS])
        state.conversation.append(result_msg)
        if call["name"] == _CHAT_HISTORY_TOOL_NAME and state.images is not None and 200 <= _status < 300:
            state.images.put_tool_result(result_msg, resp.get("turns"), result_text[:API_TOOL_RESULT_MAX_CHARS])
        if setup.conflict_pending:
            state.conflict_read_msgs.append((state.turn, result_msg))
        if not 200 <= _status < 300:
            failed_tools.append(call["name"])
    if text_read_on and state.text_turns < API_TEXT_READ_MAX_TURNS:
        state.text_turns += 1
        state.max_turns += 1
    return completion_call, failed_tools


def judge_submission(
    run: dict, setup: LoopSetup, state: LoopState, this_turn: LoopTurn,
    completion_call: Optional[dict], failed_tools: list[str],
) -> Step:
    """Whether the turn's submission is sent, once its other tools have run."""
    if completion_call is None:
        this_turn.trace["disposition"] = "direct_tools_only"
        return NEXT_TURN
    if setup.conflict_pending and failed_tools:
        # the server, not the model's caution, keeps a guess out of the
        # merge -- the resolve is never dispatched, so no file, index stage or session
        # state moves. The model gets the failures and must re-read successfully
        # (then submit in a later turn) or stop.
        run["tool_calls_executed"] = max(0, run.get("tool_calls_executed", 0) - 1)
        run["conflict_blocked_submits"] = run.get("conflict_blocked_submits", 0) + 1
        this_turn.trace["disposition"] = "completion_blocked"
        _status, resp = api_server_tools.error_payload(completion_call["name"], api_server_tools.ToolError(
            409, "prerequisite_tool_failed",
            f"not submitted: {', '.join(sorted(set(failed_tools)))} failed in this same turn, so this "
            "resolution was written without that result. Nothing was written or staged. Re-read what "
            "you need until it succeeds and submit in a later turn, or stop without guessing.",
        ))
        _api_trace_tool(this_turn.trace, completion_call["name"], _status)
        state.conversation.append(_svc()._tool_result_msg(
            setup.kind, completion_call, json.dumps(resp, ensure_ascii=False)
        ))
        return NEXT_TURN
    this_turn.tool_call = completion_call
    return PROCEED


def pick_single_call(
    run: dict, setup: LoopSetup, state: LoopState, this_turn: LoopTurn, is_glm_openai: bool,
) -> Step:
    """The call to send when the turn offered one tool only."""
    if not is_glm_openai:
        # Preserve established OpenAI/Anthropic direct-scope behavior.
        run["tool_calls_executed"] = run.get("tool_calls_executed", 0) + 1
        this_turn.tool_call = this_turn.tool_calls[0]
    else:
        # A forced GLM provider choice is untrusted input: emit a result for every
        # received call, and dispatch exactly one validated call.
        completion_call = None
        for call in this_turn.tool_calls:
            call_name = call.get("name") or this_turn.tool_name
            call["name"] = call_name
            try:
                if call_name != this_turn.tool_name:
                    raise api_server_tools.ToolError(422, "invalid_tool_call")
                if not (call_name == "register_document" and _run_register_context(run).get("action") == "edit"):
                    api_server_tools.validate(this_turn.tool_schema, call.get("input"))
            except api_server_tools.ToolError as exc:
                _status, resp = api_server_tools.error_payload(call_name or "tool_call", exc)
                state.conversation.append(_svc()._tool_result_msg(
                    setup.kind, call, json.dumps(resp, ensure_ascii=False)[:16000]
                ))
                continue
            if completion_call is not None:
                duplicate = api_server_tools.ToolError(422, "invalid_tool_call")
                _status, resp = api_server_tools.error_payload(call_name, duplicate)
                state.conversation.append(_svc()._tool_result_msg(
                    setup.kind, call, json.dumps(resp, ensure_ascii=False)[:16000]
                ))
                continue
            completion_call = call
            run["tool_calls_executed"] = run.get("tool_calls_executed", 0) + 1
        if completion_call is None:
            return NEXT_TURN
        this_turn.tool_call = completion_call
    return PROCEED
