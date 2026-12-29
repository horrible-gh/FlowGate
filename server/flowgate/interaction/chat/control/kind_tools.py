"""the chat's requirement / bug start card kind — the judgement rule, its marker and the R↔B conversion.

``convert_flow_root_kind`` (API tool) and ``POST /api/v2/chat/flows/{flow_id}/root-kind`` (CLI) convert the Flow's
start card document between R (requirement) and B (bug) through the same path as the Inspector's 「Requirement ▾」 badge
(``PATCH /api/v1/documents/{doc_id}/root-type``): ``v01_contact.guarded_root_conversion`` around
``roots.conversion.execute_root_conversion``. Only the kind changes (the document id follows its type code, the body
stays); a refusal (``flow_ai_running`` while a confirmed Flow works, ``decision_taken``, ``group_ai_running``
...) is answered with its own code and nothing changes.

Execute, edit and edit-once chats may convert; a reading-mode chat is refused (403 ``chat_read_mode_forbidden``) and
is never offered the tool, the same rule as the card discard (``discard_tools``). An edit chat holds its group's AI
lease while it runs: the conversion's AI-run check then judges this chat run as the lease owner
(``conversion.conversion_principal``) instead of a person, whom the lease would refuse.

``JUDGE_GUIDE`` is the rule the chat follows when it fills a requirement: it judges bug or requirement, writes the
body, never changes the kind itself, and ends its answer with the judgement line and the kind-choice marker
(``MARKER``), from which the client draws the 📄Requirement · 🐞Bug · Keep as is buttons.
"""
from __future__ import annotations

import json
from typing import Any, Optional

from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.interaction.chat.control import authz

TOOL = "convert_flow_root_kind"
ROOT_TYPES = ("R", "B")
SUGGESTIONS = ("R", "B", "none")
# The client finds this exact shape on the answer's last line (doc: the start card document, suggest: the judgement).
MARKER = '<!--fg-kind-choice doc="{doc}" suggest="{suggest}"-->'


def marker(doc_id: str, suggest: Optional[str] = None) -> str:
    """The marker line for ``doc_id``; ``suggest`` None leaves the ``R|B|none`` choice to the chat."""
    if suggest is not None and suggest not in SUGGESTIONS:
        raise ValueError(f"suggest must be one of {SUGGESTIONS}")
    return MARKER.format(doc=doc_id, suggest=suggest or "R|B|none")


JUDGE_GUIDE = (
    "Requirement or bug (start card): when the user asks you to fill the requirement (\"요구사항 채워 넣어\"), read the "
    "content, judge whether it is a bug or a requirement and write the body; never change the card kind yourself. "
    "🐞 bug (B): something that should already work is wrong or does not work. 📄 requirement (R): a new feature or a "
    "deliberate change of the current behaviour. Unclear: no judgement (suggest=\"none\"). End that answer with one line "
    "giving your judgement and its reason, then as the very last line exactly "
    + MARKER.format(doc="<start card doc_id>", suggest="R|B|none")
    + " (one of R, B, none; the start card's current doc_id). The user's buttons 📄요구사항 · 🐞버그 · 그대로 are "
    "drawn from it. No marker while the Flow's cards run, or when you only placed a card without writing its body. "
    "After you place a bug card (doc_type B) and write its body, add the marker too. When the user asks "
    "\"버그로 바꿔\" / \"요구사항으로 바꿔\", call " + TOOL + " with new_type B / R at once, without asking them to "
    "confirm (execute, edit and edit-once chats; a reading-mode chat is refused with 403 chat_read_mode_forbidden: "
    "change nothing and tell the user to change it from the start card's right-click menu (⇄ 버그로 전환 / "
    "⇄ 요구사항으로 전환) or its kind badge (요구사항 ▾ / 버그 ▾), or to switch the chat out of reading mode). "
    "It changes only the kind; the body stays and the document gets a new doc_id. Never tell the user a document "
    "number: the new doc_id goes only into a later marker. On a refusal tell the user the reason, not the code: "
    "flow_ai_running / group_ai_running = AI 실행 중, flow_test_running = 테스트 실행 중, flow_merging = 병합 중, "
    "flow_question_open = 답할 질문 있음; any other refusal (decision_taken, ...): say what stops the change."
)

DESCRIPTION = ("Convert the start card (requirement R ↔ bug B) of this chat's Flow, the Inspector badge's own "
               "conversion. " + JUDGE_GUIDE)

SCHEMA = {
    "type": "object",
    "properties": {
        "flow_id": {"type": "string", "minLength": 1, "description": "This chat's Flow (its group id); defaults to it."},
        "new_type": {"type": "string", "enum": list(ROOT_TYPES), "description": "R requirement or B bug."},
        "doc_id": {"type": "string", "minLength": 1,
                   "description": "The start card document (optional: defaults to the Flow's start card)."},
    },
    "required": ["new_type"],
    "additionalProperties": False,
}


def _invalid(field: str, reason: str) -> GraphApiError:
    return GraphApiError(422, "invalid_request", {"errors": [{"field": field, "reason": reason}]})


def _parse(body: Any) -> tuple[str, Optional[str]]:
    body = {} if body is None else body
    if not isinstance(body, dict):
        raise _invalid("body", "not_an_object")
    unknown = sorted(set(body) - {"new_type", "doc_id"})
    if unknown:
        raise GraphApiError(422, "invalid_request", {"errors": [
            {"field": name, "reason": "unknown_field"} for name in unknown]})
    new_type = body.get("new_type")
    if not isinstance(new_type, str) or new_type.strip().upper() not in ROOT_TYPES:
        raise _invalid("new_type", "not_one_of:" + ",".join(ROOT_TYPES))
    doc_id = body.get("doc_id")
    if doc_id is not None and (not isinstance(doc_id, str) or not doc_id.strip()):
        raise _invalid("doc_id", "not_a_doc_id")
    return new_type.strip().upper(), (doc_id.strip() if doc_id else None)


def _start_doc_id(flow_id: str) -> str:
    """The document of the Flow's one start card (R/B) on its draft or latest revision, else its one live root."""
    from flowgate.flow.card.documents import repository as card_lines_store
    from flowgate.flow.card.documents import slots as cs
    from flowgate.interaction.chat.control import service

    record, _version = service._definition(flow_id)
    starts = [n for n in record.get("nodes", [])
              if n.get("node_type") == "document" and n.get("doc_type") in ROOT_TYPES]
    if len(starts) == 1:
        row = next((r for r in card_lines_store.rows(flow_id, [starts[0]["node_key"]])
                    if r["slot"] == cs.REQUIREMENT), None)
        if row and row.get("doc_id"):
            return row["doc_id"]
    root = service._root(flow_id)            # two live roots: 409 chat_cards_root_ambiguous
    if root is None:
        raise GraphApiError(409, "chat_root_kind_no_root", {"flow_id": flow_id})
    return root["doc_id"]


def _document(flow_id: str, doc_id: str) -> dict:
    from flowgate.workspace.document.core import service as document_service
    doc = document_service.get_document(doc_id)
    if doc is None or doc.get("group_id") != flow_id:
        raise GraphApiError(404, "document_not_found", {"flow_id": flow_id, "doc_id": doc_id})
    return doc


def lease_principal(caller):
    """This chat run as the mutation principal when it holds the group's active AI lease (an edit chat), else None
    (the person, whom an active lease of another run refuses as before)."""
    token = caller.token or {}
    group_id = (caller.group or {}).get("group_id")
    run_id = token.get("ai_run_id") or getattr(caller.scope, "ai_run_id", None)
    token_id = token.get("token_id") or getattr(caller.scope, "token_id", None)
    if not group_id or not run_id or not token_id:
        return None
    from flowgate.ai.invoke.repository import group_ai_leases
    lease = group_ai_leases.get_active(group_id)
    if (not lease or lease.get("action_scope") != "chat" or str(lease.get("run_id")) != str(run_id)
            or str(lease.get("token_id") or "") != str(token_id)):
        return None
    from flowgate.workspace.document.core.mutation_policy import MutationPrincipal
    return MutationPrincipal(kind="worker", user_id=getattr(caller.scope, "user_id", None),
                             token_id=lease.get("token_id"), group_id=group_id, doc_ref=token.get("doc_ref"),
                             run_id=lease.get("run_id"), action_scope="chat")


def _refusal(exc: Exception, doc_id: str) -> Optional[GraphApiError]:
    """A conversion refusal as the chat's error, its code kept; None: not a refusal (re-raised)."""
    from fastapi import HTTPException
    from flowgate.workspace.document.core.mutation_policy import MutationPolicyError
    from flowgate.workspace.document.core.roots.conversion_errors import ConversionRefused

    if isinstance(exc, ConversionRefused):
        body = exc.body()
        code = body.pop("error", None) or exc.code
        detail = body.pop("detail", None)
        return GraphApiError(exc.status_code, code, body, message=detail or code)
    if isinstance(exc, MutationPolicyError):
        fields = {k: v for k, v in exc.error.items() if k not in ("code", "message")}
        return GraphApiError(exc.status_code, exc.error["code"], fields, message=exc.error.get("message"))
    if isinstance(exc, HTTPException):
        detail = exc.detail
        code = (getattr(exc, "conversion_code", None)
                or (detail.get("code") if isinstance(detail, dict) else None) or "root_conversion_refused")
        message = detail.get("message") if isinstance(detail, dict) else (str(detail) if detail else None)
        return GraphApiError(exc.status_code, code, {"doc_id": doc_id}, message=message or code)
    return None


def change(caller, body) -> dict:
    """Shared by both transports: ``body`` is ``{new_type, doc_id?}``."""
    from flowgate.interaction.chat.control.discard_tools import _writer
    from flowgate.flow.graph.http import v01_contact as graph_contact
    from flowgate.workspace.document.core.roots import conversion

    new_type, doc_id = _parse(body)
    _writer(caller)                      # not reading mode, and the user may change the Flow
    flow_id = caller.group["group_id"]
    doc_id = doc_id or _start_doc_id(flow_id)
    doc = _document(flow_id, doc_id)
    actor = caller.scope.user_id
    try:
        with conversion.conversion_principal(lease_principal(caller)):
            result = graph_contact.guarded_root_conversion(
                doc, lambda: conversion.execute_root_conversion(doc_id, new_type, actor), actor)
    except Exception as exc:  # noqa: BLE001 — refusals keep their code, anything else is re-raised
        refused = _refusal(exc, doc_id)
        if refused is None:
            raise
        raise refused from exc
    if hasattr(result, "status_code") and hasattr(result, "body") and not isinstance(result, dict):
        payload = json.loads(result.body)       # the v0.1 contact's flat 409 (flow_ownership_conflict)
        code = payload.pop("error", None) or "root_conversion_refused"
        raise GraphApiError(result.status_code, code, payload, message=payload.get("detail") or code)
    data = (result or {}).get("data") or {}
    converted = (result or {}).get("conversion")
    new_id = data.get("doc_id") or doc_id
    answer = {"flow_id": flow_id, "doc_id": new_id, "doc_type": str(data.get("type_code") or new_type).upper(),
              "changed": converted is not None, "old_doc_id": doc_id}
    if converted:
        answer["conversion"] = {k: converted.get(k) for k in (
            "mode", "old_doc_id", "new_doc_id", "old_type", "new_type", "draft_node_keys")}
    answer["next"] = ("Only the kind changed; the body is as it was. Tell the user the start card is now "
                      + ("a bug (B)" if answer["doc_type"] == "B" else "a requirement (R)")
                      + f", naming no document number; doc_id {new_id} goes only into a later kind-choice marker.")
    return answer


def call(run, tool_input):
    from flowgate.interaction.chat.control import tools

    def handle():
        flow_id, body = tools._split(tool_input if tool_input is not None else {})
        caller = authz.caller_from_run(run, flow_id or (run or {}).get("group_id"), write=False)
        return change(caller, body)
    return tools._result(handle)


def cli_mention(api_base, raw_token):
    base = str(api_base or "").rstrip("/")
    base = base[:-len("/api/v1")] if base.endswith("/api/v1") else base
    return "\n".join([
        "## Requirement / bug start card",
        JUDGE_GUIDE.replace(TOOL, "the POST below"),
        f"POST {base}/api/v2/chat/flows/{{flow_id}}/root-kind",
        f"Authorization: Bearer {raw_token}",
        'Body: {"new_type": "B"} or {"new_type": "R"} (doc_id optional: the start card document). Answers {doc_id,',
        "doc_type, changed, old_doc_id, conversion}. It does not consume this token.",
        "",
    ])


def descriptors():
    return [{"name": TOOL, "description": DESCRIPTION, "schema": SCHEMA, "handler": call,
             "cli_mention": cli_mention, "prompt_hint": JUDGE_GUIDE}]
