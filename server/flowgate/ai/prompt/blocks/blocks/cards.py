"""Card blocks: the bound Graph state read, the chat AI test evidence delete request and test case self-check.

``graph_state_read`` moved verbatim from ``flowgate.flow.graph.read.tools.cli_mention``;
that function now delegates here. The card control and card
question contracts stay in their chat tool modules under ``server/flowgate`` (they are also the
API tool descriptors' contracts, and the legacy v0.1 tree must not import ``flowgate``).
"""
from __future__ import annotations

from flowgate.ai.prompt import display_names
from flowgate.ai.prompt.blocks.registry import Block, register

# The display ids the canvas read carries (card 0077 numbering) and how to say them to the user.
# The second sentence is ``display_names.DOCUMENT_RULE`` itself (not a copy): card runs use the legacy worker
# prompt (``mention.service._help_index_section``) while the card.read/card.edit templates are off, and this
# line is where that prompt names things, so the rule rides here too.
DISPLAY_IDS = ("Canvas names: flow_name F77(name), nodes[].card_name F77-12(card title), card_ref (#12, full id). "
               "Say these to the user; API calls keep flow_id/node_key/doc_id. "
               + display_names.DOCUMENT_RULE + " The Canvas card_documents (in a card run, also the "
               "'card:' line under Document information) tell which card holds a document.")


def graph_state_read(api_base, _raw_token=None):
    """Bound Graph state read (canvas / runs/current / one card); moved from ``graph_read.tools.cli_mention``."""
    base = api_base.rstrip("/")
    base = base[:-len("/api/v1")] if base.endswith("/api/v1") else base
    return ("[Bound Graph state read]\n"
            f"GET {base}/api/v2/ai/flows/{{flow_id}}/canvas\n"
            f"GET {base}/api/v2/ai/flows/{{flow_id}}/runs/current\n"
            f"GET {base}/api/v2/ai/flows/{{flow_id}}/nodes/{{node_key}}\n"
            "Done cards come as summaries (summary: true); read one card's detail with the nodes/{node_key} "
            "call (a card worker: its own card only, scope_limited: true).\n"
            "Use this run's existing worker/chat Bearer, never a user JWT. Only your bound group is readable; "
            "a card worker sees only its active node/attempt. Chat canvas defaults to latest; view=revision "
            "shows the execution definition. These read-only calls return stored state. "
            "Chat returns applied chat_mode. Failed edit_once yields read_only. Never log the Bearer.\n"
            + DISPLAY_IDS)


register(Block("cards.state", brief=graph_state_read, detail=graph_state_read, help_leaf="cards/state"))


def _evidence_delete_request_lines(base, raw_token):
    return [
        "## Test evidence delete request",
        "---",
        "To delete test evidence files of this chat's Flow, ask a person to approve the deletion. The answer comes",
        "at once with pending requests: do not wait for the decision and do not resend the same files — continue",
        "your work and mention the request in your reply. Nothing is deleted until a person approves it in the",
        "chat; the decision may come after this run ends. Reading mode can request too.",
        "",
        f"POST {base}/evidence-delete-requests",
        f"Authorization: Bearer {raw_token}",
        "Content-Type: application/json",
        "",
        '{"items": [{"ts_doc_id": "<TS doc_id>", "key": "<evidence key>"}], "note": "why"}',
        "",
        "items: 1 to 100 files (a test card's file: ts_doc_id = the scenario's anchor_doc_id, key = the file's",
        "evidence_id or its key in the Flow's attachment list); note: at most 500 characters.",
        "A direct evidence DELETE from a chat is 403 chat_evidence_delete_forbidden: ask with this request.",
    ]


def evidence_delete_request_contract(api_base, raw_token):
    """The whole contract."""
    base = api_base.rstrip("/")
    return "\n".join(_evidence_delete_request_lines(base, raw_token))


def evidence_delete_request_brief(api_base, raw_token):
    """What a chat mention carries (descriptor ``cli_mention``), every chat mode."""
    base = api_base.rstrip("/")
    return "\n".join([*_evidence_delete_request_lines(base, raw_token), f"GET {base}/help/items/cards/test"])


register(Block("cards.evidence_delete_request", brief=evidence_delete_request_brief,
               detail=evidence_delete_request_contract, help_leaf="cards/test"))


def case_self_check(api_base, raw_token):
    """How a chat AI hands test cases it fixed to the user, or judges them itself once the user delegated it. Execute
    and edit modes only: reading mode cannot ask."""
    base = api_base.rstrip("/")
    return "\n".join([
        "## Test case self-check",
        "---",
        "After you fixed a broken test case and ran it again, do not judge it. Give the case numbers in your reply",
        "and ask the user to review them (\"검수해 주세요\").",
        "Only when the user said that they delegate the verdict to you (\"너가 검수해\", \"위임한다\"), ask for a",
        "self-check and judge the cases once it is approved. This holds while automatic approval is on too.",
        "",
        f"POST {base}/case-self-checks",
        f"Authorization: Bearer {raw_token}",
        "Content-Type: application/json",
        "",
        '{"scenario_id": "<scenario_id>", "case_ids": ["<case_id>"]}',
        "",
        f"While `terminal` is false, call GET {base}/case-self-checks/<request_id>?wait=60 again. When `status` is",
        f"approved, judge each case once: POST {base}/test-scenarios/<scenario_id>/reviews",
        f"GET {base}/help/items/cards/test",
    ])


register(Block("cards.case_self_check", brief=case_self_check, detail=case_self_check, help_leaf="cards/test"))
