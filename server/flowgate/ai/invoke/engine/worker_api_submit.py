"""The closing submission of one turn of the API provider tool loop, one function per kind."""

from __future__ import annotations

import json

from flowgate.ai.invoke.engine.worker_api_setup import (
    END_LOOP, NEXT_TURN, LoopSetup, LoopState, LoopTurn, Step,
)
from flowgate.ai.invoke.engine.worker_tools import (
    _absorb_binding_failure, _api_bound_request, _api_trace_tool, _elide_conflict_reads,
    _registration_error_summary, _resolve_conflict, _sequence_edit_register,
)
from flowgate.ai.invoke.engine import admission, submission_ledger
from flowgate.ai.invoke.engine.runtime import _svc
from flowgate.ai.invoke.engine.worker_register import (
    _adopt_continuation_token, _run_register_context,
)


def _take_next_token(run: dict, state: LoopState, next_token: str) -> None:
    state.current_token = next_token
    # The hop moved: adopt the new token AND its axes atomically, so a
    # delayed call holding the previous one is refused at the next bind.
    _adopt_continuation_token(run, next_token)


def submit(run: dict, setup: LoopSetup, state: LoopState, this_turn: LoopTurn) -> Step:
    """Send the turn's submission; the kind of the run decides where it goes."""
    if state.workflow_pending:
        return _decide_workflow(run, setup, state, this_turn)
    if setup.conflict_pending:
        return _submit_conflict(run, setup, state, this_turn)
    if this_turn.tool_call.get("name") in ("answer_question", "escalate_question"):
        return _answer_question(run, setup, state, this_turn)
    if setup.is_chat:
        return _reply_chat(run, setup, state, this_turn)
    if setup.is_sequence_edit:
        return _save_sequence(run, setup, state, this_turn)
    return _register_document(run, setup, state, this_turn)


def _decide_workflow(run: dict, setup: LoopSetup, state: LoopState, this_turn: LoopTurn) -> Step:
    status, resp = _svc()._workflow_decide(run, state.current_token, this_turn.tool_call["input"])
    run["last_tool_name"] = "workflow_decide"
    run["last_tool_status"] = status
    run["last_tool_error"] = None if 200 <= status < 300 else _registration_error_summary(resp)[:500]
    if 200 <= status < 300:
        state.workflow_pending = False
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
            state.max_turns = max(state.max_turns, state.turn + max(1, run["docs_target"]) * _svc().API_MAX_TURNS_PER_DOC)
        if next_token:
            _take_next_token(run, state, next_token)
        result_text = next_mention or json.dumps(resp, ensure_ascii=False)[:4000]
        state.conversation.append(_svc()._tool_result_msg(setup.kind, this_turn.tool_call, result_text))
        if run["mode"] == "single" or not next_token:
            return END_LOOP
        return NEXT_TURN
    state.conversation.append(_svc()._tool_result_msg(
        setup.kind, this_turn.tool_call,
        f"Workflow decision failed (HTTP {status}): {json.dumps(resp, ensure_ascii=False)[:2000]}",
    ))
    return NEXT_TURN


def _submit_conflict(run: dict, setup: LoopSetup, state: LoopState, this_turn: LoopTurn) -> Step:
    status, resp = _resolve_conflict(run, state.current_token, this_turn.tool_call["input"])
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
            _elide_conflict_reads(setup.kind, state.conflict_read_msgs, state.turn)
            remaining = result.get("remaining_conflicts") or []
            state.conversation.append(_svc()._tool_result_msg(setup.kind, this_turn.tool_call, (
                json.dumps(resp, ensure_ascii=False)[:4000] + "\n"
                + ("Accepted. Continue with remaining_conflicts, then call resolve_git_conflict "
                   "with complete=true." if remaining else
                   "Accepted. No conflicts remain: call resolve_git_conflict with "
                   "{\"files\": [], \"complete\": true} to finish.")
            )))
            return NEXT_TURN
        state.conversation.append(_svc()._tool_result_msg(setup.kind, this_turn.tool_call, json.dumps(resp, ensure_ascii=False)[:4000]))
        return END_LOOP
    state.conversation.append(_svc()._tool_result_msg(
        setup.kind, this_turn.tool_call,
        f"Conflict resolve failed (HTTP {status}): {json.dumps(resp, ensure_ascii=False)[:2000]}",
    ))
    return NEXT_TURN


def _answer_question(run: dict, setup: LoopSetup, state: LoopState, this_turn: LoopTurn) -> Step:
    from flowgate.workspace.question import tools as question_tools
    item_id = question_tools.responder_item(run)
    if item_id is None:
        status, resp = 409, {"error": "question_responder_claim_lost"}
    else:
        operation = "answers" if this_turn.tool_call["name"] == "answer_question" else "escalate"
        status, resp = _api_bound_request(run, state.current_token,
            f"/q/{run['doc_ref']}/items/{item_id}/{operation}", "POST", this_turn.tool_call["input"])
    run["last_tool_name"], run["last_tool_status"] = this_turn.tool_call["name"], status
    state.conversation.append(_svc()._tool_result_msg(setup.kind, this_turn.tool_call, json.dumps(resp, ensure_ascii=False)))
    if 200 <= status < 300:
        state.registered += 1
        return END_LOOP
    run["last_tool_error"] = _registration_error_summary(resp)[:500]
    return NEXT_TURN


def _reply_chat(run: dict, setup: LoopSetup, state: LoopState, this_turn: LoopTurn) -> Step:
    status, resp = _svc()._conversation_turn_register(run, state.current_token, this_turn.tool_call["input"])
    run["last_tool_name"] = "conversation_turn_register"
    run["last_tool_status"] = status
    submission_ledger.record(run, ok=200 <= status < 300, status=status,
                             via="api_worker", action="chat")
    if 200 <= status < 300:
        run["last_tool_error"] = None
        state.registered += 1
        return END_LOOP
    reason = _registration_error_summary(resp)
    run["last_tool_error"] = reason[:500]
    run["register_errors"].append({"status": status, "reason": reason, "turn": state.turn})
    state.conversation.append(_svc()._tool_result_msg(
        setup.kind, this_turn.tool_call,
        f"Chat reply registration failed (HTTP {status}): {json.dumps(resp, ensure_ascii=False)[:2000]}",
    ))
    return NEXT_TURN


def _save_sequence(run: dict, setup: LoopSetup, state: LoopState, this_turn: LoopTurn) -> Step:
    status, resp = _sequence_edit_register(run, state.current_token, this_turn.tool_call["input"])
    run["last_tool_name"] = "sequence_edit_register"
    run["last_tool_status"] = status
    submission_ledger.record(run, ok=200 <= status < 300, status=status,
                             via="api_worker", action="sequence_edit")
    if 200 <= status < 300:
        run["last_tool_error"] = None
        state.registered += 1
        return END_LOOP
    reason = _registration_error_summary(resp)
    run["last_tool_error"] = reason[:500]
    run["register_errors"].append({"status": status, "reason": reason, "turn": state.turn})
    state.conversation.append(_svc()._tool_result_msg(
        setup.kind, this_turn.tool_call,
        f"Workflow sequence registration failed (HTTP {status}): "
        f"{json.dumps(resp, ensure_ascii=False)[:2000]}",
    ))
    return NEXT_TURN


def _register_document(run: dict, setup: LoopSetup, state: LoopState, this_turn: LoopTurn) -> Step:
    this_turn.trace["register_attempted"] = True
    edit_register = _run_register_context(run).get("action") == "edit"
    status, resp = _svc()._inbox_register(run, state.current_token, this_turn.tool_call["input"])
    this_turn.trace["dispatched"] += 1
    _api_trace_tool(this_turn.trace, "register_document", status, registration=True)
    run["last_tool_name"] = "inbox_register"
    run["last_tool_status"] = status
    # in-process refusals (binding / preflight) never reach the inbox hook;
    # a duplicate of an inbox-recorded event changes no order.
    _resp = resp if isinstance(resp, dict) else {}
    submission_ledger.record(
        run, ok=200 <= status < 300, status=status, via="api_worker",
        action=(this_turn.tool_call.get("input") or {}).get("action") if isinstance(this_turn.tool_call.get("input"), dict) else None,
        doc_id=_resp.get("doc_id") if 200 <= status < 300 else None,
        revision_no=_resp.get("revision_no") if 200 <= status < 300 else None,
        token_id=run.get("current_token_id") or run.get("token_id"),
        token_doc_ref=(_run_register_context(run) or {}).get("doc"))
    if 200 <= status < 300:
        this_turn.trace["register_succeeded"] = True
        this_turn.trace["disposition"] = "registered"
        run["last_tool_error"] = None
        state.registered += 1
        next_token = resp.get("next_token")
        next_mention = resp.get("next_mention")
        if next_token:
            _take_next_token(run, state, next_token)
        result_text = json.dumps(resp, ensure_ascii=False) if edit_register else (next_mention or json.dumps(
            {k: resp.get(k) for k in ("ok", "doc_id", "message") if k in resp},
            ensure_ascii=False,
        ))
        state.conversation.append(_svc()._tool_result_msg(setup.kind, this_turn.tool_call, result_text))
        if run["mode"] == "single" or state.registered >= run["docs_target"] or not next_token:
            return END_LOOP
    else:
        this_turn.trace["disposition"] = "register_failed"
        reason = _registration_error_summary(resp)
        run["last_tool_error"] = reason[:500]
        if not _absorb_binding_failure(run, resp, state.turn):
            run["register_errors"].append({
                "status": status,
                "reason": reason,
                "turn": state.turn,
            })
        state.conversation.append(_svc()._tool_result_msg(
            setup.kind, this_turn.tool_call,
            json.dumps(resp, ensure_ascii=False) if edit_register else
            f"Registration failed (HTTP {status}): {json.dumps(resp, ensure_ascii=False)[:2000]}",
        ))
    return NEXT_TURN
