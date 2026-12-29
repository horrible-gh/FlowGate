"""FlowGate tool dispatch the API tool loop calls back into, with its trace and chat tool
helpers (moved out of `worker.py`).
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from typing import Optional

from flowgate.workspace.conversation.repository import conversation_turns
from flowgate.ai.source.tools import api_server as api_server_tools
from flowgate.interaction.chat.runtime import (
    doc_settings as chat_doc_settings_service, settings as chat_settings_service,
    command as chat_command_service,
)
from flowgate.ai.invoke.engine.providers import api as provider_api
from flowgate.ai.invoke.engine import review
from flowgate.ai.invoke.engine.runtime import (
    API_CONFLICT_MAX_TURNS, API_CONFLICT_TURNS_PER_CHUNK, _CHAT_TOOL_DESC, _CHAT_TOOL_NAME,
    _CHAT_TOOL_SCHEMA, _REGISTER_TOOL_NAME, _absolute_remaining_sec, _svc, logger,
)
from flowgate.shared import ai_run_ports, commit_style


_API_TRACE_MAX_TURNS = 20

_API_TRACE_MAX_TOOLS = 12

_CHAT_HISTORY_TOOL_NAME = "read_chat_history"
_CHAT_HISTORY_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "before_seq": {"type": "integer", "minimum": 1},
        "limit": {"type": "integer", "minimum": 1, "maximum": 200},
    },
    "required": ["before_seq"],
    "additionalProperties": False,
}


# The two reads of a pasted text file (a message's ``texts``), the same ones the CLI addresses give.
_TEXT_SEARCH_TOOL_NAME = "search_text_file"
_TEXT_READ_TOOL_NAME = "read_text_file"
_TEXT_TOOL_NAMES = (_TEXT_SEARCH_TOOL_NAME, _TEXT_READ_TOOL_NAME)
_TEXT_SEARCH_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "text_id": {"type": "string", "minLength": 1},
        "q": {"type": "string", "minLength": 1, "maxLength": 200},
        "cursor": {"type": "integer", "minimum": 0},
    },
    "required": ["text_id", "q"],
    "additionalProperties": False,
}
_TEXT_READ_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "text_id": {"type": "string", "minLength": 1},
        "start_line": {"type": "integer", "minimum": 1},
        "end_line": {"type": "integer", "minimum": 1},
        "offset": {"type": "integer", "minimum": 0},
        "limit": {"type": "integer", "minimum": 1},
    },
    "required": ["text_id"],
    "additionalProperties": False,
}


# The refusal code of a run_command call from a chat run that was not offered the tool (a
# read-only token): the same code commands._authorize_run / chat_command_service give.
_CHAT_COMMAND_WITHHELD = "chat_command_capability_required"


def _chat_reply_tool(run: Optional[dict] = None) -> dict:
    """The reply tool of one call. In a project with a commit message style commit_message is told as that style."""
    run = run or {}
    schema, style = _CHAT_TOOL_SCHEMA, ai_run_ports.project_commit_style(run.get("project_id"))
    if style:
        locale = run.get("continuation_locale") or run.get("locale")
        message = {"type": "string", "description": (
            f"The commit message, written in this project's style under {commit_style.heading(locale)} below. Required "
            "whenever the flow's worktree holds uncommitted changes (for example after you changed source files): "
            "without it the reply is refused with 422 commit_message_required. FlowGate commits the worktree with it "
            "when this chat ends. Leave it out only when there is nothing to commit.\n\n"
            + commit_style.section(style, locale))}
        schema = {**schema, "properties": {**schema["properties"], "commit_message": message}}
    return {"name": _CHAT_TOOL_NAME, "description": _CHAT_TOOL_DESC, "schema": schema, "completion": True}


def _chat_tool_definitions(run: Optional[dict] = None) -> list[dict]:
    """API-chat tools: optional discovery/history reads followed by one reply."""
    return [
        {
            "name": _CHAT_HISTORY_TOOL_NAME,
            "description": (
                "Read older turns from this bound conversation. Use the before_seq value "
                "advertised in older_history; if prev_before_seq is not null, call again "
                "with that value. This backward read does not consume the token or advance "
                "the forward participant cursor."
            ),
            "schema": _CHAT_HISTORY_TOOL_SCHEMA,
        },
        {
            "name": _TEXT_SEARCH_TOOL_NAME,
            "description": (
                "Find a string in a long text the user pasted: a file in a message's `texts`, of this or an "
                "earlier turn. Returns line, offset and surrounding text. If next_cursor is not null, call "
                "again with it as cursor for the following matches."
            ),
            "schema": _TEXT_SEARCH_TOOL_SCHEMA,
        },
        {
            "name": _TEXT_READ_TOOL_NAME,
            "description": (
                "Read a file in a message's `texts` by start_line/end_line (1-based, inclusive) or by "
                "offset/limit in characters (0-based). One result holds only part of a long text; to read on, "
                "call again with next_offset as offset until next_offset is null."
            ),
            "schema": _TEXT_READ_TOOL_SCHEMA,
        },
        {
            "name": "read_help",
            "description": (
                "Read personalized FlowGate Help in-process. Use item=documents/access for "
                "conversation forward/backward paging rules."
            ),
            "schema": api_server_tools.READ_HELP_SCHEMA,
        },
        {
            # command execution is a capability of the chat run itself, not
            # a mode -- read/edit stays exactly what the token was issued with, and the
            # user's command policy decides (always / ask / refuse) per request.
            "name": chat_command_service.TOOL_NAME,
            "description": chat_command_service.TOOL_DESCRIPTION,
            "schema": chat_command_service.TOOL_SCHEMA,
        },
        _chat_reply_tool(run),
    ]


def _api_trace_turn(run: dict, turn: int, *, model_status: int, response_text: bool = False) -> dict:
    """Append a bounded, input-free API turn record and return its mutable entry."""
    trace = run.setdefault("api_turn_trace", [])
    entry = {"turn": turn, "model_status": int(model_status), "response_text": bool(response_text),
             "received": 0, "valid": 0, "dispatched": 0, "completion_selected": False,
             "register_attempted": False, "register_succeeded": False, "tools": [], "disposition": "response"}
    trace.append(entry)
    if len(trace) > _API_TRACE_MAX_TURNS:
        del trace[:-_API_TRACE_MAX_TURNS]
    return entry


def _api_trace_tool(entry: dict, name: object, status: object, *, registration: bool = False) -> None:
    tools = entry["tools"]
    if len(tools) < _API_TRACE_MAX_TOOLS:
        tools.append({"name": str(name or "tool")[:80], "status": int(status or 0), "registration": registration})


def _conflict_tool_result_well_formed(status: object, resp: object) -> bool:
    """whether a conflict-run read tool's ``(status, resp)`` is a real envelope.

    Success: ``ok is True`` with a 2xx status. Failure: ``ok is False`` with a non-2xx status
    and either the the plan ``error: {code, message}`` object (remote tools, error_payload) or
    read_help's ``error_message`` string. Anything else -- ``{}``, a missing or non-boolean
    ``ok``, an ``ok`` that contradicts the status, a failure with no readable error -- is a
    malformed result, never a successful read.
    """
    if not isinstance(status, int) or isinstance(status, bool) or not isinstance(resp, dict):
        return False
    ok = resp.get("ok")
    if not isinstance(ok, bool) or ok != (200 <= status < 300):
        return False
    if ok:
        return True
    error = resp.get("error")
    if isinstance(error, dict):
        return (isinstance(error.get("code"), str) and bool(error["code"].strip())
                and isinstance(error.get("message"), str))
    return error is None and isinstance(resp.get("error_message"), str) and bool(resp["error_message"].strip())


def _completion_tool_name(tool_specs: list[dict]) -> str:
    return next((spec["name"] for spec in tool_specs if spec.get("completion")), _REGISTER_TOOL_NAME)


def _conflict_turn_budget(run: dict) -> int:
    """turns for a resolve_conflict API run, from the conflict it faces.

    ``API_MAX_TURNS_PER_DOC`` (the old flat budget) + ``API_CONFLICT_TURNS_PER_CHUNK`` per
    open chunk + one submit per open file, capped at ``API_CONFLICT_MAX_TURNS``. An
    unreadable session keeps the old flat budget -- the submit itself will say why.
    """
    base = _svc().API_MAX_TURNS_PER_DOC
    try:
        files, chunks = api_server_tools.open_conflict_counts(run)
    except Exception as exc:
        logger.warning("ai-invoke %s: conflict budget falls back to %d turns: %s", run.get("run_id"), base, exc)
        return base
    return min(API_CONFLICT_MAX_TURNS, base + API_CONFLICT_TURNS_PER_CHUNK * chunks + files)


_CONFLICT_READ_ELIDED = json.dumps({
    "ok": True,
    "elided": "Dropped after a later resolve_git_conflict call was accepted; read again if still needed.",
})


def _elide_conflict_reads(kind: str, reads: list[tuple[int, dict]], turn: int) -> None:
    """Replace the text of read results from turns before ``turn``.

    A resolve_conflict run accumulates every read it makes; once a submit is accepted
    the reads behind it have done their job. The results stay in place (each tool call
    still has its result) -- only their text shrinks. Reads made in this same turn may
    be for the next file and are kept.
    """
    kept = []
    for read_turn, msg in reads:
        if read_turn >= turn:
            kept.append((read_turn, msg))
            continue
        if kind == "claude":
            msg["content"][0]["content"] = _CONFLICT_READ_ELIDED
        else:
            msg["content"] = _CONFLICT_READ_ELIDED
    reads[:] = kept


def _absorb_binding_failure(run: dict, response: dict, turn: int) -> bool:
    """Was this 403 already recorded in full, axes and all?

    A context-binding rejection is written exactly once — by the dispatch binder before it
    posts anything, or by the /inbox boundary reaching this same live run through the
    token's ai_run_id. Both hand the correlation id back in the response, which is how the
    turn loop tells "already recorded, with its axis" from "an ordinary 409/422 that has no
    axis to record" — and does not stack a second, axis-less row on top of the first.

    The turn number belongs to the loop, not to either boundary, so it is stamped here.
    """
    # `error` is a free-form field elsewhere in this loop (a plain string from a transport
    # failure, for one), so read it only when it is the normalized object.
    error = (response or {}).get("error")
    details = error.get("details") if isinstance(error, dict) else None
    correlation_id = details.get("correlation_id") if isinstance(details, dict) else None
    if not correlation_id:
        return False
    for item in (run.get("register_errors") or []):
        if not isinstance(item, dict) or item.get("correlation_id") != correlation_id:
            continue
        if item.get("turn") is None:
            item["turn"] = turn
            telemetry = item.get("telemetry")
            if isinstance(telemetry, dict):
                telemetry["turn"] = turn
        return True
    return False


def _registration_error_summary(response: dict) -> str:
    for key in ("code", "error", "message", "detail"):
        value = response.get(key)
        if value in (None, ""):
            continue
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)[:500]
        return str(value)[:500]
    return json.dumps(response, ensure_ascii=False)[:500] or "unknown registration error"


def _tool_result_msg(kind: str, tool_call: dict, text: str) -> dict:
    if kind == "claude":
        return {
            "role": "user",
            "content": [{
                "type": "tool_result",
                "tool_use_id": tool_call["id"],
                "content": text,
            }],
        }
    return {"role": "tool", "tool_call_id": tool_call["id"], "content": text}


def _resolve_conflict(run: dict, raw_token: str, tool_input: dict) -> tuple[int, dict]:
    # ( 3.3): whichever of the six mediated self-HTTP calls opens
    # FIRST in this hop wins transport_api_base; already-set (e.g. by the chat
    # prefetch) stays untouched.
    if run.get("transport_api_base") is None:
        run["transport_api_base"] = provider_api._sanitize_diagnostic_base(provider_api._resolve_transport_api_base(run))
        run["transport_fallback_kind"] = run.get("_transport_fallback_kind_resolved")
    body = {
        "files": tool_input.get("files") or [],
        "complete": bool(tool_input.get("complete")),
    }
    # a branch merge's resolve endpoint is project-scoped.
    from flowgate.delivery.gate.merge import review as git_service
    route = git_service.merge_route_prefix(run["merge_id"], run["group_id"])
    req = urllib.request.Request(
        f"{provider_api._resolve_transport_api_base(run)}{route}/resolve-token",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {raw_token}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        except Exception:
            return exc.code, {"error": str(exc)}
    except Exception as exc:
        return 0, {"error": str(exc)}


def _workflow_decide(run: dict, raw_token: str, tool_input: dict) -> tuple[int, dict]:
    # ( 3.3): whichever of the six mediated self-HTTP calls opens
    # FIRST in this hop wins transport_api_base; already-set stays untouched.
    if run.get("transport_api_base") is None:
        run["transport_api_base"] = provider_api._sanitize_diagnostic_base(provider_api._resolve_transport_api_base(run))
        run["transport_fallback_kind"] = run.get("_transport_fallback_kind_resolved")
    body = {
        "doc_class": tool_input.get("doc_class") or "standard",
        "sequence": tool_input.get("sequence") or [],
    }
    req = urllib.request.Request(
        f"{provider_api._resolve_transport_api_base(run)}/workflow/{run['doc_ref']}/decide",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {raw_token}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        except Exception:
            return exc.code, {"error": str(exc)}
    except Exception as exc:
        return 0, {"error": str(exc)}


def _conversation_context(run: dict, raw_token: str) -> tuple[int, dict]:
    """Fetch the configured invocation-local conversation window for an API model.

    The route's real token binding remains authoritative. ``recent N`` starts at
    max(0, head-N) and reads at most N turns, following next_after_seq when the byte cap
    splits that window. ``all`` starts at zero and follows next_after_seq until the
    forward page chain ends. ``checkpoint`` starts at the chat's checkpoint (from that message,
    or from the next one) and reads to the end like ``all``; with no checkpoint it is ``recent 5``.
    Provider participant last_read is never a context boundary.
    """
    from flowgate.workspace.conversation.turns import routes as conversation_routes

    # Preserve the existing exact chat-token binding before reading settings/head state.
    _token, failure = conversation_routes._authenticate(run["doc_ref"], raw_token)
    if failure is not None:
        return failure.status_code, json.loads(failure.body)

    settings = chat_settings_service.resolve_chat_settings_safe(run.get("issued_to"))
    mode = settings["context_mode"]
    turns = int(settings["context_turns"])
    try:
        # the same window helper as the mention ([checkpoint] = from / after the chat's
        # checkpoint, unbounded; without one the last 5 turns). [recent]/[all] are what they were before.
        window = chat_doc_settings_service.context_window(
            run.get("issued_to"), run["doc_ref"], settings, head_seq_of=conversation_turns.current_head_seq,
            waiting_from=(run.get("message_image_context") or {}).get("waiting_from"),
        )
        after_seq, folded = window["after_seq"], window["folded"]
        cursor = after_seq
        remaining = window["limit"]
        include_head = True
        merged = None

        while True:
            response = conversation_routes._list_authenticated(
                run["doc_ref"], raw_token,
                after_seq=cursor, before_seq=None,
                limit=remaining if remaining is not None else None,
                include_head=include_head,
                **({"through_seq": window["through_seq"]} if window.get("through_seq") is not None else {}),
            )
            status = response.status_code
            body = json.loads(response.body)
            if not (200 <= status < 300) or not isinstance(body, dict):
                return status, body

            page_turns = body.get("turns") if isinstance(body.get("turns"), list) else []
            if merged is None:
                merged = dict(body)
                merged["turns"] = list(page_turns)
            else:
                merged["turns"].extend(page_turns)
                merged["head_seq"] = body.get("head_seq", merged.get("head_seq"))
                merged["next_after_seq"] = body.get("next_after_seq")
                merged["has_more"] = body.get("has_more")
                merged["truncated_by"] = body.get("truncated_by")

            if remaining is not None:
                remaining = max(0, remaining - len(page_turns))

            next_cursor = body.get("next_after_seq")
            if next_cursor is None or (remaining is not None and remaining == 0):
                break
            if not isinstance(next_cursor, int) or next_cursor <= cursor:
                return 502, {"ok": False, "error": "conversation_paging_stalled"}
            cursor = next_cursor
            include_head = False

        if merged is None:
            return 502, {"ok": False, "error": "conversation_context_empty_response"}

        delivered = [
            int(turn["seq"]) for turn in merged["turns"]
            if isinstance(turn, dict) and isinstance(turn.get("seq"), int)
        ]
        merged["delivered_head_seq"] = max(delivered, default=after_seq)
        merged["context_window"] = {
            "mode": mode,
            "context_turns": turns,
            "after_seq": after_seq,
            "folded": folded,
        }
        # the delivered range is all the model needs; whether the user's
        # checkpoint or the latest-N limit chose it is not sent (same rule as the mention).
        if folded > 0:
            merged["older_history"] = {
                "before_seq": after_seq + 1,
                "tool": _CHAT_HISTORY_TOOL_NAME,
                "help_item": "documents/access",
            }
        return 200, _texts_by_tool(merged)
    except Exception as exc:
        return 0, {"error": str(exc)}


def _texts_by_tool(page: dict) -> dict:
    """An API model has no HTTP: its text files are named by id for the two tools and its images come inside the
    request, both without an address."""
    for turn in page.get("turns") or []:
        for file in [*(turn.get("texts") or []), *(turn.get("images") or [])]:
            file.pop("url", None)
    return page


def _conversation_text_call(run: dict, raw_token: str, name: str, tool_input: dict) -> tuple[int, dict]:
    """Search or read a pasted text file through the same token-bound functions as the worker addresses."""
    from flowgate.workspace.conversation.turns import routes as conversation_routes
    asked = dict(tool_input)
    text_id = asked.pop("text_id")
    if name == _TEXT_SEARCH_TOOL_NAME:
        response = conversation_routes._text_search_authenticated(
            run["doc_ref"], text_id, raw_token, asked["q"], asked.get("cursor"))
    else:
        response = conversation_routes._text_read_authenticated(run["doc_ref"], text_id, raw_token, **asked)
    return response.status_code, json.loads(response.body)


def _conversation_history_read(
    run: dict, raw_token: str, tool_input: dict
) -> tuple[int, dict]:
    """Read one backward page for an API chat model through the real token-bound route."""
    from flowgate.workspace.conversation.turns import routes as conversation_routes
    try:
        response = conversation_routes._list_authenticated(
            run["doc_ref"], raw_token,
            after_seq=None,
            before_seq=int(tool_input["before_seq"]),
            limit=tool_input.get("limit"),
            include_head=False,
        )
    except Exception as exc:
        return 0, {"error": str(exc)}
    return response.status_code, _texts_by_tool(json.loads(response.body))


def _conversation_turn_register(run: dict, raw_token: str, tool_input: dict) -> tuple[int, dict]:
    """Append an API-provider reply through the token-bound conversation endpoint."""
    # ( 3.3): whichever of the six mediated self-HTTP calls opens
    # FIRST in this hop wins transport_api_base; already-set stays untouched.
    if run.get("transport_api_base") is None:
        run["transport_api_base"] = provider_api._sanitize_diagnostic_base(provider_api._resolve_transport_api_base(run))
        run["transport_fallback_kind"] = run.get("_transport_fallback_kind_resolved")
    api_base = provider_api._resolve_transport_api_base(run).rstrip("/")
    # this hop is Python -> ensure_ascii JSON, never a console, so the
    # server-side probe check always matches and the reply is exempt from the corruption
    # heuristics. An empty reply stays empty (the server still rejects it as empty).
    from flowgate.ai.source import encoding_probe
    reply = tool_input.get("body") or ""
    probe = encoding_probe.probe_for(run.get("token_id"))
    # A model that copied the probe line from its instructions must not leave a second
    # one behind: the receiver only removes the last probe line.
    reply = encoding_probe.strip_trailing_probes(reply, probe)
    if reply.strip() and probe:
        reply = f"{reply.rstrip()}\n{probe}"
    body = {
        "body": reply,
        "idempotency_key": run["token_id"],
        "based_on_seq": int(run.get("_chat_based_on_seq") or 0),
        "display_name": (run.get("provider") or {}).get("name") or "AI",
    }
    # the chat commit point's message, when the model named one.
    # the turn route itself refuses an edit-mode reply without one
    # while the worktree holds changes; the refusal comes back as this tool's result, so
    # the model resends with commit_message (the plain-text fallback below is refused too).
    if isinstance(tool_input.get("commit_message"), str) and tool_input["commit_message"].strip():
        body["commit_message"] = tool_input["commit_message"]
    if isinstance(tool_input.get("title"), str):
        body["title"] = tool_input["title"]
    if isinstance(tool_input.get("flow_title"), str):
        body["flow_title"] = tool_input["flow_title"]
    req = urllib.request.Request(
        f"{api_base}/conversation/{run['doc_ref']}/turn",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {raw_token}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        except Exception:
            return exc.code, {"error": str(exc)}
    except Exception as exc:
        return 0, {"error": str(exc)}


def _sequence_edit_register(run: dict, raw_token: str, tool_input: dict) -> tuple[int, dict]:
    """Replace the workflow sequence for the bound document through its dedicated token gate."""
    body = {"doc_id": run["doc_ref"], **tool_input}
    return _api_bound_request(run, raw_token, "/workflow/sequence", method="PATCH", body=body)


def _api_bound_request(run: dict, raw_token: str, path: str, method: str = "GET", body: Optional[dict] = None) -> tuple[int, dict]:
    """Call a document service through its normal token gate with only server-owned routing."""
    # ( 3.3): whichever of the six mediated self-HTTP calls opens
    # FIRST in this hop wins transport_api_base; already-set stays untouched.
    if run.get("transport_api_base") is None:
        run["transport_api_base"] = provider_api._sanitize_diagnostic_base(provider_api._resolve_transport_api_base(run))
        run["transport_fallback_kind"] = run.get("_transport_fallback_kind_resolved")
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"{provider_api._resolve_transport_api_base(run)}{path}", data=data,
        headers={"Authorization": f"Bearer {raw_token}", **({"Content-Type": "application/json"} if data is not None else {})},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        except Exception:
            return exc.code, {"error": str(exc)}
    except Exception as exc:
        return 0, {"error": str(exc)}


def _api_create_question(run: dict, raw_token: str, tool_input: dict) -> tuple[int, dict]:
    return _api_bound_request(run, raw_token, f"/q/{run['doc_ref']}/questions", "POST", tool_input)


def _chat_model_call(run, function, *args, **kwargs):
    if not run.get("chat_timeout_policy"):
        return function(*args, **kwargs)
    import threading
    done = threading.Event()
    result = []
    errors = []
    def invoke():
        try:
            result.append(function(*args, **kwargs))
        except BaseException as exc:
            errors.append(exc)
        finally:
            done.set()
    threading.Thread(target=invoke, daemon=True, name="chat-model-http").start()
    while not done.wait(0.1):
        if run["cancel_event"].is_set():
            raise InterruptedError("Chat cancelled")
        if _absolute_remaining_sec(run) <= 0:
            run["timed_out"] = True
            raise InterruptedError("Chat timeout")
    if run["cancel_event"].is_set():
        raise InterruptedError("Chat cancelled")
    if _absolute_remaining_sec(run) <= 0:
        run["timed_out"] = True
        raise InterruptedError("Chat timeout")
    if errors:
        raise errors[0]
    return result[0]
