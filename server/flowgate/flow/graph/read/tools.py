"""API chat descriptors and CLI discovery for the same scoped read boundary."""
import json
from flowgate.flow.card.document_edit.write import call_ledger
from flowgate.flow.card.document_edit.chat import authz as chat_authz, errors as chat_errors
from flowgate.flow.card.document_edit.chat.adapter import tool_result_limit, success_body, serialized_length
from flowgate.flow.graph.read import authz, routes, service

TOOLS = {"read_flow_canvas": "canvas", "read_flow_current_run": "current"}
CANVAS_NOTES = (" A subflow card (kind subflow) comes as one card with cards, done and state; read the cards inside "
                "with `subflow`. A command card (kind exec) carries commands: count, first, last_run.")


def _result(handler):
    response = routes.response(None, handler)
    return response.status_code, json.loads(response.body)


def call(run, ctx, name):
    def handle():
        current, token = chat_authz.authorize_chat_run(chat_authz.API, None, run)
        with call_ledger.dispatching(current, ctx) as record:
            if record.tool_name != name:
                raise chat_errors.call_identity_unavailable()
            call_ledger.require_tool_call_id(record)
            inp = record.input_copy()
            allowed = {"flow_id", "view", "subflow"} if TOOLS[name] == "canvas" else {"flow_id"}
            if not isinstance(inp, dict) or set(inp) - allowed:
                authz.refuse("invalid_request", 422)
            body = success_body(service.read(token, inp.get("flow_id"), TOOLS[name], inp.get("view"), current,
                                             subflow=inp.get("subflow")))
            if serialized_length(body) > tool_result_limit():
                authz.refuse("result_too_large", 413)
            return body
    return _result(handle)


def stub(run, _input):
    def refuse():
        chat_authz.authorize_chat_run(chat_authz.API, None, run)
        raise chat_errors.call_identity_unavailable()
    return _result(refuse)


def cli_mention(api_base, _raw_token):
    from flowgate.ai.prompt.blocks.blocks.cards import graph_state_read
    return graph_state_read(api_base, _raw_token)


def descriptors():
    out = []
    for name, resource in TOOLS.items():
        props = {"flow_id": {"type": "string", "minLength": 1}}
        if resource == "canvas":
            props["view"] = {"type": "string", "enum": ["revision", "latest"]}
            props["subflow"] = {"type": "string", "minLength": 1,
                                "description": "node_key of a subflow card: read the cards inside it instead of the "
                                               "main canvas, where a subflow is one card."}
        tool = {"name": name, "description": "Read stored " + resource + " state of this chat's bound group only. "
                "This tool is read-only. The response includes the applied chat_mode. A 413 requires the CLI read path."
                + (CANVAS_NOTES if resource == "canvas" else ""),
                "schema": {"type": "object", "properties": props, "required": ["flow_id"], "additionalProperties": False},
                "handler": stub, "own_validation": True, "completion": False,
                "call_handler": lambda run, ctx, name=name: call(run, ctx, name)}
        if resource == "canvas":
            tool["cli_mention"] = cli_mention
        out.append(tool)
    return out
