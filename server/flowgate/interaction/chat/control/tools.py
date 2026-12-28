"""API chat tools and the CLI mention section of the control tower (stage 1).

``get_card_roles`` / ``set_card_roles`` read and change the AI roles of a work card this chat
placed (``card_roles``), the API twins of ``GET`` / ``PATCH .../nodes/{node_key}/roles``.

(decisions 6-8): the chat chooses each placed card's AI itself — ``get_ai_options`` (``GET
.../ai-options``) before placing, ``roles`` per card in ``place_flow_cards``; a group preset (``from_group`` of
``set_card_roles``) only when the user names the group.

(CH seq 15-17): the run settings the AI tab shows next to the roles (review count, restarts,
time limit; ``run_settings``) — ``settings`` per card in ``place_flow_cards`` and in ``set_card_roles``, their values and
choices in ``get_card_roles``. The chat decides each card's review count itself."""
from __future__ import annotations

import json

from flowgate.interaction.chat.control import (
    authz, card_roles, kind_tools, move_tools, placement_roles, routes, service)

PLACE_TOOL = "place_flow_cards"
START_TOOL = "start_flow_run"
GET_ROLES_TOOL = "get_card_roles"
SET_ROLES_TOOL = "set_card_roles"
OPTIONS_TOOL = "get_ai_options"

GUIDE = (
    "Two ways to change source exist side by side. Direct edit (default): in edit mode you change files yourself "
    "and FlowGate commits them when the chat ends. Card run: when the user asks for it (for example \"카드로 돌려\") or "
    "the change is large, first show the plan (which cards, after which card, what each does) and wait for the "
    "user's go-ahead; then place the cards, write each card's instruction yourself, and start the run. Never switch "
    "paths silently. Card work runs in the card's own workspace and is committed and merged by the card; while the "
    "Flow runs, a chat call is answered in read mode (no edits, no commands) whatever mode the user chose; the chosen "
    "mode applies again once the run stops. Keep one change per card. "
    "Research and design cards (N, D / P / L / DB) can be placed like work and test cards: use them when the user "
    "asks for one or the work needs its own research or design step, else that part stays in this chat (the work "
    "plan card is retired and cannot be placed). An instruction is not a summary: put "
    "in the user's own words, facts you checked (file:line), what was decided and rejected, the done criteria and "
    "what not to do. Choose each card's AI yourself when you place it (the AI list first, then `roles` per card): "
    "instruction not_used when you write the card's instruction yourself, else an AI; execution an AI that fits the "
    "card's work; review preferably another AI than the execution (not_used only when the user wants it). The AI "
    "role group defaults only stand in for a person who chose nothing: apply a group (from_group) only when the user "
    "names it. Decide each card's review count yourself from the card's work (`settings.review_count`, e.g. 2 for "
    "error-prone work, 1 for a small change whose done criteria are easy to check, 0 only when the user wants no "
    "review); leave restart and time_limit_sec at their defaults unless the work needs otherwise. After placing, tell the "
    "user each card's AI and review count with a short reason; when no AI fits, say the default stayed."
)

PLACE_DESCRIPTION = (
    "Place work cards on this chat's Flow (edit mode only). Without links, one call puts up to 5 cards in one chain after a card "
    "of the Flow and ends the chain in a confirm card: the anchor's unstarted confirm card when it has one, else a "
    "new confirm card (gate=false: none). Without `after` the server picks the single work card -> unstarted confirm "
    "card edge, else the single tail card; when that is ambiguous it answers 409 chat_cards_anchor_ambiguous with "
    "candidates and you pass `after` (a node_key from the canvas read). A Flow with no card yet (a new group whose "
    "bug/requirement is only a document on the canvas) starts the chain with a new start card of that root document "
    "(answer `root`). Nothing is confirmed or run. Each card may carry `roles` ({instruction|execution|review: "
    "{kind: assigned, provider_id: <get_ai_options id>} or {kind: not_used}}): choose them yourself; another user's "
    "or a disabled AI is 422 ai_not_selectable and nothing is placed. The answer names each new card's node_key, "
    "instruction line and roles (source chat / default / unset; `defaults_used` lists the roles you left to the "
    "defaults); write the instruction into the line (card document edit, slot=instruction) before starting the run. "
    "Each card may also carry `settings` ({review_count, restart, time_limit_sec, verify_max_runs, verify_run_sec}; a TS card takes all but verify_max_runs): choose "
    "the review count yourself; a value the card cannot take is 422 with its `choices` and nothing is placed. "
    "doc_type: T work (default), TS test, N research, D basic design, P protocol, L logic, DB DB design; each is "
    "the card a person drops from the palette (label omitted: the palette name) with the same roles, instruction "
    "line and, except TS, settings as a work card. A design card's instruction line is its DS document."
)
TOPOLOGY_GUIDE = """Explicit fork/join: supply links [{source, target}]. References are card:0..card:4 (cards list order),
$after (resolved anchor), $end (reused/new confirm, or join). Existing node_keys may be sources;
targets must be new cards or $end. join=<unstarted existing node_key> selects an existing work/confirm
card as $end and preserves its outgoing edges. No general edge removal or condition editing.
All links are explicit: no implicit chain. With gate=false and no reused confirm/join, omit $end.
cards=[] is allowed only with links (join existing branches). At most 30 links; all new cards must
be reachable in the run and lead to $end when present. Cycles/excluded_path_join are refused before
saving (422 chat_cards_graph_invalid, issues); unknown sources/join and protected joins are refused.
Lines: arrows from two lines (a branch and the line it left) meet only in a join card -- cards item
{kind:join} (optional label; no doc_type, roles or settings): it merges the lines with no AI. A plain card fed
by two lines is refused (422 graph_join_card_required).
Example X -> {A,B} -> join -> C -> confirm: after=X, cards=[{label:A},{label:B},{kind:join},{label:C}],
links=[{source:$after,target:card:0},{source:$after,target:card:1},
{source:card:0,target:card:2},{source:card:1,target:card:2},{source:card:2,target:card:3},{source:card:3,target:$end}].
Join existing branches: cards=[], after=A, join=C (C a join card when A and B are on two lines),
links=[{source:$after,target:$end},{source:B,target:$end}].
Choose roles/settings on every new card as usual. Existing join ownership does not change.
JSON example (add each card's roles/settings):
{"after": "<X node_key>", "cards": [{"label": "A"}, {"label": "B"}, {"kind": "join"}, {"label": "C"}], "links": [{"source": "$after", "target": "card:0"}, {"source": "$after", "target": "card:1"}, {"source": "card:0", "target": "card:2"}, {"source": "card:1", "target": "card:2"}, {"source": "card:2", "target": "card:3"}, {"source": "card:3", "target": "$end"}]}"""
REQUIREMENT_GUIDE = (
    "A Flow made with the desktop 「새 플로우」 gets its requirement card from the server when the Flow is created; "
    "a Flow made any other way (mobile, API, chat ...) gets none, so a missing start card there is expected. "
    "To place a start card in edit mode, use place_flow_cards with "
    '{"cards": [{"doc_type": "R"}]} (requirement) or {"cards": [{"doc_type": "B"}]} (bug); omit label for the '
    "default name. Place R or B alone, as the start card of an empty Flow, without roles, settings, after, links or "
    "join; omit gate or set it false. "
    "It creates only that card, reusing the one unlinked document of its type or creating an empty one. "
    "409 chat_cards_start_exists identifies existing requirement/bug start cards; "
    "409 chat_cards_requirement_ambiguous lists multiple unlinked documents of that type (doc_type, doc_ids); "
    "403 chat_edit_mode_required means this chat lacks edit permission. Report the code and details. "
    "After placement, pass its returned node_key as after to append work cards. Bug or requirement, the judgement "
    "line and the kind-choice marker: see " + kind_tools.TOOL + "."
)
LAYOUT_GUIDE = (
    "Layout (F164-3): the server draws each new card and saves its position: horizontal = right of the card before it "
    "(260), vertical = below it (160); a branch spreads around the line it leaves, a join goes one step past the "
    "farthest branch, and an overlapping line moves as a whole to the next line. Direction: layout.direction "
    "(horizontal|vertical, this placement only: \"vertical this time\") -> the Flow's own direction -> the user's "
    "preference. layout.preference (horizontal|vertical|auto) saves the user's preference (\"from now on vertical\"). "
    "409 layout_preference_required: ask the user once (horizontal / vertical / auto) and place again with "
    "layout.preference. A card's x and y (both) place it there, or at the nearest free place "
    "when another card is there: layout.relocated then lists it, and you tell the user. Send them "
    "only when the user said where the cards go or in what shape; without them the server finds a free place, so no "
    "card ever has to be deleted to make room. The answer's layout.positions gives each new "
    "card's x, y. "
    "Tidy (F164-4): a Flow whose arrows are off their axis (more than 24), run two ways, have uneven gaps or overlap "
    "is tidied first (longest chain on one line, side branches beside it, joins on it; free documents stay): the "
    "answer's layout.tidied lists the moved cards; send {\"cards\": [], \"layout\": {\"undo_id\": \"last\", \"user_words\": \"...\"}} "
    "only when the user asks for the old places, never on your own, with their words copied from the message they sent "
    "after the tidy (422 layout_undo_not_asked without them). Asked for them, never ask back what to put back: send it "
    "and tell what the answer says; where the context's flow.layout.last_tidy is none, say that this Flow has no tidy to "
    "put back and that no card moved. It puts the Flow's latest tidy back (layout.restored: the cards "
    "that went back; layout.moved: new cards that made room for them); `facts` says what "
    "happened to each card: tell the user that and no more. `names` is what to call "
    "each card in your answer to the user, never its node_key; when an undo is refused, say why in plain words, without "
    "the error code. layout.tidy false places without tidying, only when the user asks not to tidy or to leave "
    "the cards where they are: send their words with it, copied from their message, as layout.user_words (422 "
    "layout_tidy_not_asked without them). That a person moved a card, or that a tidy was put back before, is no reason "
    "to send it. "
    "Auto preference: a branching Flow grows as a tree, a chain wraps at the Canvas width the user last viewed (6 "
    "cards without one) in the ㄹ shape (layout.wrap rieul, default) or Z (layout.wrap z); a Flow that already wraps "
    "keeps its shape. Cards the user moves within an hour of your placement teach the auto mode their direction and "
    "gap (two moves or more). layout.judgement tells whether the Flow was tidy (direction, wrap)."
)
SUBFLOW_GUIDE = (
    "Subflow: cards item {kind:subflow} (optional label; no doc_type, roles or settings) puts a subflow card on the main "
    "canvas; the answer gives its start_node_key and end_node_key. `subflow`: \"<its node_key>\" places the cards inside "
    "it: no confirm card is added (gate true is refused), $end is its end card, several lines may run to $end without a "
    "join card, and an empty subflow needs no `after`. Untidy cards inside are tidied together with the new ones, the end "
    "card last (layout.tidied). 422 subflow_nested: no subflow inside a subflow; 422 "
    "subflow_link_crosses: after, links and join stay on one canvas; 409 subflow_card_started: a card after the subflow "
    "has started. Move cards in or out with " + move_tools.TOOL + ". Deleting a subflow card "
    "deletes every card inside: first tell the user how many cards are inside and wait for a yes; send that answer as "
    "user_words."
)
# Which canvas new cards go on. Like the card kinds below it also goes out in the place schema, which reaches the AI
# even where the long description is replaced by its help pointer. The same rule is ``where`` in the cards/place help.
WHERE_GUIDE = (
    "Where to place: the user's word comes first. When the user says where the cards go, follow that for all of them, "
    "however many: cards asked for on the main canvas go straight on it, with no subflow. Only when the user does not "
    "say where: two or more cards go inside a new subflow, however many cards the main canvas has: first place "
    "{kind:subflow} linked to the cards before and after it, then place the cards with `subflow` set to its node_key. "
    "A single card goes on the main canvas; if the card right before it is a subflow that has not finished and the work "
    "continues from it, the single card goes inside that subflow. A card that has started or finished cannot be moved "
    "into a subflow later."
)
PLACE_DESCRIPTION += " " + " ".join((WHERE_GUIDE, TOPOLOGY_GUIDE, SUBFLOW_GUIDE, REQUIREMENT_GUIDE, LAYOUT_GUIDE))

# One line per card kind a Flow can hold. It goes out in the place schema, which reaches the AI even where the long
# description is replaced by its help pointer. A new kind needs a line here (test_help_card_coverage).
CARD_KIND_NOTES = {
    "T": "work card",
    "TS": "test card: runs the cases of its scenario",
    "N": "research card",
    "D": "basic design card",
    "P": "protocol design card",
    "L": "logic design card",
    "DB": "DB design card",
    "R": "requirement: the start card of an empty Flow, placed alone",
    "B": "bug: the start card of an empty Flow, placed alone",
    "join": "join card: merges lines with no AI",
    "subflow": "subflow: a card that groups cards on its own canvas",
    "gate": "confirm card: a person passes it, there is no rejection; added by `gate`, not placed by name",
    "exec": "command card: runs registered commands with no AI; it cannot be placed here, tell the user to drop it "
            "from the palette",
    "custom": "a card the user added to the palette; it cannot be placed here",
}
CARD_KIND_GUIDE = "Card kinds on a canvas. " + " ".join(f"`{kind}` {note}." for kind, note in CARD_KIND_NOTES.items())

START_DESCRIPTION = (
    "Start this chat's Flow (edit mode only): the draft is confirmed as a new revision and the run starts in full "
    "mode (an idle or paused run goes on with the latest revision). Work cards that still have an empty instruction "
    "line are refused (409 chat_run_instruction_missing) unless allow_instruction_ai=true lets their instruction AI "
    "write one. The answer's `waiting` lists cards that already wait instead of running and why (manual_write_wait: "
    "the card has no AI for that role; ai_setup_required / ai_unavailable; needs_intervention): tell the user. "
    "The answer's `followup.wakes` says whether this chat is called again when the run stops (card follow-up); "
    "if false, tell the user and ask them to message you when it is done. Either way end your answer right after "
    "the start: while this chat call runs, the cards cannot start their AI. `subflow` runs only that subflow and does "
    "not start the next main card."
)

_ROLE_VALUE = {
    "type": "object",
    "properties": {"kind": {"type": "string", "enum": ["assigned", "not_used"]},
                   "provider_id": {"type": "string", "minLength": 1,
                                   "description": "With kind=assigned: an id from get_ai_options / get_card_roles "
                                                  "options."}},
    "required": ["kind"],
    "additionalProperties": False,
}
_ROLES_OBJECT = {"type": "object", "additionalProperties": False,
                 "properties": {role: _ROLE_VALUE for role in card_roles.ROLES}}
_SETTING_INT = {"type": ["integer", "null"]}
_SETTING_TEXT = {"type": ["string", "null"]}
_SETTINGS_OBJECT = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "review_count": {**_SETTING_INT, "description": "AI reviews of the result: 0 none, -1 until it passes, 1..max."},
        "restart": {**_SETTING_INT, "description": "Restarts after a failed run (TS: self-check returns to its execution AI): -1 until done, 0 none, 1..max; a new card has the user's own default (else 3)."},
        "time_limit_sec": {**_SETTING_INT, "description": "Seconds per run: 1800..14400; a new card has the user's own default (else 14400); clamped."},
        "verify_max_runs": {**_SETTING_INT, "description": "Verifications the card may use: a whole number of 1 or more "
                                                           "(presets 3, 5, 10); a new card has the user's own default (else 10) (not TS)."},
        "verify_run_sec": {**_SETTING_INT, "description": "Seconds per verification (TS: one case run without its own timeout_sec): 60..1800; a new card has the user's own default (else 300); clamped."},
        "review_basis": {**_SETTING_TEXT, "description": "The review AI's basis: type (the document type's requirements, default) or last (the last rejection only)."},
        "after_review_exhausted": {**_SETTING_TEXT, "description": "When the review count runs out: continue (approve unreviewed and go on; a work / plan card's default) or stop (a TS card's default; a TS card with no card after it stops either way); a new card has the user's own default when set."},
    },
    "description": "The card's run settings (null takes the default back; a time, restart or verify_max_runs "
                   "takes the user's own current default again); get_card_roles lists each one's choices. A time or count "
                   "default is the user's own (my settings), else the system's.",
}
PLACE_SCHEMA = {
    "type": "object",
    "properties": {
        "flow_id": {"type": "string", "minLength": 1, "description": "This chat's Flow (its group id); defaults to it."},
        "cards": {
            "type": "array", "minItems": 0, "maxItems": service.MAX_CARDS,
            "description": WHERE_GUIDE + " " + CARD_KIND_GUIDE,
            "items": {"type": "object", "properties": {
                "label": {"type": "string", "minLength": 1, "description": "Card title shown on the canvas."},
                "kind": {"type": "string", "enum": list(service.CARD_KINDS),
                         "description": "join: a join card where two lines meet (merges them, no AI); subflow: a card "
                                        "that holds cards of its own; only label with either."},
                "doc_type": {"type": "string", "enum": list(service.WORK_TYPES) + list(service.ROOT_DOC_TYPES),
                             "description": "T work (default), TS test, N research, D basic design, P protocol, "
                                            "L logic, DB DB design; R requirement or B bug: the start card of an "
                                            "empty Flow, alone (no roles, settings, after, links, join or gate=true)."},
                "roles": {**_ROLES_OBJECT, "description": "The card's AI per role, chosen by you (omitted roles take "
                                                          "the defaults)."},
                "settings": _SETTINGS_OBJECT,
                "x": {"type": "number", "description": "With y: the card's Canvas position; the nearest free place when "
                                                       "another card is there (layout.relocated: tell the user). Only "
                                                       "when the user said where; omit both: the server finds a free "
                                                       "place."},
                "y": {"type": "number", "description": "With x: the card's Canvas position, as told in x."}},
                "additionalProperties": False},
        },
        "layout": {"type": "object", "additionalProperties": False,
                   "description": "Card layout: direction for this placement only, preference saved for the user.",
                   "properties": {
                       "direction": {"type": "string", "enum": ["horizontal", "vertical"],
                                     "description": "This placement only (\"vertical this time\"); nothing saved."},
                       "preference": {"type": "string", "enum": ["horizontal", "vertical", "auto"],
                                      "description": "Saved as the user's preference (\"from now on vertical\")."},
                       "tidy": {"type": "boolean",
                                "description": "false: untidy cards are not tidied (default true). Only when the user "
                                               "asks not to tidy, with user_words."},
                       "user_words": {"type": "string", "minLength": 1,
                                      "description": "With tidy false: the user's words asking not to tidy. With undo_id: "
                                                     "their words asking for the old places, from a message sent after "
                                                     "the tidy. Copied from their message in this chat."},
                       "wrap": {"type": "string", "enum": ["rieul", "z"],
                                "description": "Wrap the chain at the viewed Canvas width: rieul (ㄹ, default in auto) "
                                               "or z."},
                       "undo_id": {"type": "string", "minLength": 1,
                                   "description": "With cards [] and user_words only: \"last\" puts back the cards the Flow's latest "
                                                  "tidy moved. A user who asks for the places before the tidy means "
                                                  "the cards on the canvas: send it even when this chat shows no tidy, "
                                                  "without asking back; the answer says when there is none."}}},
        "subflow": {"type": "string", "minLength": 1,
                    "description": "node_key of a subflow card: the cards go inside it (omitted: the main canvas)."},
        "after": {"type": "string", "minLength": 1, "description": "node_key of the card the chain follows."},
        "gate": {"type": "boolean", "description": "End in a new confirm card when needed (default true)."},
        "join": {"type": "string", "minLength": 1,
                 "description": "With links: existing unstarted end node ($end); no new confirm."},
        "links": {"type": "array", "minItems": 1, "maxItems": 30,
                  "description": "Explicit edges; references card:0..4, $after, $end, existing source node_keys.",
                  "items": {"type": "object", "required": ["source", "target"],
                            "additionalProperties": False,
                            "properties": {"source": {"type": "string", "minLength": 1},
                                           "target": {"type": "string", "minLength": 1}}}},
    },
    "required": ["cards"],
    "additionalProperties": False,
}
GET_ROLES_DESCRIPTION = (
    "Read the instruction / execution / review AI and the run settings (review count, restart, time limit) of a work "
    "card this chat placed, whatever its type (any mode). The answer has each applicable role's state and selection, `settings` (each "
    "one's value, default and choices), settings_version and context (send them back with set_card_roles), "
    "whether the card is locked (running) and `options`: the AIs you may pick (id, name, kind). Other cards are "
    "refused (403 chat_card_not_owned, with the node_keys this chat placed)."
)
SET_ROLES_DESCRIPTION = (
    "Change one or more of the instruction / execution / review AI of a work card this chat placed (edit mode only). "
    "roles: {role: {kind: assigned, provider_id: <an id from get_card_roles options>} or {kind: not_used}}; "
    "from_group: an AI group id (get_ai_options role_groups) whose role profile fills the roles — only when the user "
    "names that group (roles sent with it win); "
    "settings: {review_count, restart, time_limit_sec, verify_max_runs, verify_run_sec, review_basis, after_review_exhausted} (a value from its get_card_roles `choices` or seconds range, null = default (a time or count: the user's own default again); verify_* also take any whole number in their range; a TS "
    "card has all but verify_max_runs) — roles, settings or both; "
    "expected_settings_version (and expected_context) from get_card_roles. All or nothing. Refusals: 403 "
    "chat_edit_mode_required / chat_card_not_owned, 422 role_not_applicable / ai_not_selectable (another user's or a "
    "disabled AI) / setting_not_applicable / not_a_choice, 409 node_settings_locked (the card runs) / "
    "gate_context_changed (stale version: read again). "
    "Nothing else of the card and never the account defaults change. Only a get_card_roles read after it that shows "
    "the new selection confirms the change; on a refusal tell the user its code and message."
)

GET_ROLES_SCHEMA = {
    "type": "object",
    "properties": {
        "flow_id": {"type": "string", "minLength": 1, "description": "This chat's Flow (its group id); defaults to it."},
        "node_key": {"type": "string", "minLength": 1, "description": "A card this chat placed (place_flow_cards)."},
    },
    "required": ["node_key"],
    "additionalProperties": False,
}
SET_ROLES_SCHEMA = {
    "type": "object",
    "properties": {
        "flow_id": {"type": "string", "minLength": 1, "description": "This chat's Flow (its group id); defaults to it."},
        "node_key": {"type": "string", "minLength": 1, "description": "A card this chat placed (place_flow_cards)."},
        "roles": {**_ROLES_OBJECT, "minProperties": 1},
        "settings": {**_SETTINGS_OBJECT, "minProperties": 1},
        "from_group": {"type": "string", "minLength": 1,
                       "description": "An AI group id (get_ai_options role_groups); only when the user names it."},
        "expected_settings_version": {"type": "integer", "minimum": 0,
                                      "description": "settings_version from get_card_roles."},
        "expected_context": {"type": "object", "description": "context from get_card_roles (optional)."},
    },
    "required": ["node_key", "expected_settings_version"],
    "additionalProperties": False,
}

START_SCHEMA = {
    "type": "object",
    "properties": {
        "flow_id": {"type": "string", "minLength": 1, "description": "This chat's Flow (its group id); defaults to it."},
        "expected_context": {"type": "object", "description": "Context from read_flow_recovery_basis; changed inputs refuse the start."},
        "subflow": {"type": "string", "minLength": 1,
                    "description": "node_key of a subflow card: run only that subflow; the next main card does not "
                                   "start. 409 subflow_not_ready: reason cards_not_done (node_keys: cards before it "
                                   "that have not finished) or not_connected (no arrow leads to it)."},
        "allow_instruction_ai": {"type": "boolean",
                                 "description": "Let the instruction AI write empty instructions (default false)."},
    },
    "additionalProperties": False,
}

OPTIONS_DESCRIPTION = (
    "The AIs you may choose for this chat's cards (any mode): `options` (id, name, exec type, kind) and "
    "`role_groups` (AI groups with role profiles, for from_group when the user names one). Read it before "
    "place_flow_cards and send each card's `roles` from these ids."
)
OPTIONS_SCHEMA = {
    "type": "object",
    "properties": {"flow_id": {"type": "string", "minLength": 1,
                               "description": "This chat's Flow (its group id); defaults to it."}},
    "additionalProperties": False,
}

PROMPT_HINT = ("Card run (control tower): `get_ai_options`, `place_flow_cards` with each card's `roles`, then write "
               "each card's instruction with the card "
               "document edit tool, then `start_flow_run`. " + GUIDE + " " + TOPOLOGY_GUIDE + " The AI of each role of a card you placed: "
               "`get_card_roles` / `set_card_roles` (edit mode, only cards this chat placed); the same two read and change "
               "its review count, restart and time limit (`settings`).")


def _result(handler):
    response = routes.response(None, handler)
    return response.status_code, json.loads(response.body)


def _split(tool_input):
    data = dict(tool_input) if isinstance(tool_input, dict) else tool_input
    flow_id = data.pop("flow_id", None) if isinstance(data, dict) else None
    return flow_id, data


def place_call(run, tool_input):
    def handle():
        flow_id, body = _split(tool_input)
        scope, group = authz.from_run(run, flow_id or (run or {}).get("group_id"))
        # the run's conversation document (bound to its current token by from_run) owns the cards.
        return service.place(group, scope.user_id, body, (run or {}).get("locale"),
                             owner=authz.owner(scope, (run or {}).get("doc_ref")))
    return _result(handle)


def start_call(run, tool_input):
    def handle():
        flow_id, body = _split(tool_input if tool_input is not None else {})
        caller = authz.caller_from_run(run, flow_id or (run or {}).get("group_id"), write=True)
        result = service.start(caller.group, caller.scope.user_id, body or None, caller.token)
        from flowgate.interaction.chat.runtime import card_followup
        return card_followup.after_start(caller, result)   # called again when the run stops (followup)
    return _result(handle)


def _node_key(data):
    """The tool input's ``node_key`` (removed from the body), else 422."""
    from flowgate.flow.graph.engine.errors import GraphApiError
    key = data.pop("node_key", None) if isinstance(data, dict) else None
    if not isinstance(key, str) or not key:
        raise GraphApiError(422, "invalid_request", {"errors": [{"field": "node_key", "reason": "required"}]})
    return key


def get_roles_call(run, tool_input):
    def handle():
        from flowgate.flow.graph.engine.errors import GraphApiError
        flow_id, body = _split(tool_input if tool_input is not None else {})
        key = _node_key(body)
        if body:
            raise GraphApiError(422, "invalid_request", {"errors": [
                {"field": name, "reason": "unknown_field"} for name in sorted(body)]})
        caller = authz.caller_from_run(run, flow_id or (run or {}).get("group_id"), write=False)
        return card_roles.view(caller, key)
    return _result(handle)


def set_roles_call(run, tool_input):
    def handle():
        flow_id, body = _split(tool_input if tool_input is not None else {})
        key = _node_key(body)
        caller = authz.caller_from_run(run, flow_id or (run or {}).get("group_id"), write=True)
        return card_roles.change(caller, key, body)
    return _result(handle)


def options_call(run, tool_input):
    def handle():
        from flowgate.flow.graph.engine.errors import GraphApiError
        flow_id, body = _split(tool_input if tool_input is not None else {})
        if body:
            raise GraphApiError(422, "invalid_request", {"errors": [
                {"field": name, "reason": "unknown_field"} for name in sorted(body)]})
        caller = authz.caller_from_run(run, flow_id or (run or {}).get("group_id"), write=False)
        return placement_roles.options(caller.scope.user_id, caller.group["group_id"])
    return _result(handle)


def contract_planning(api_base, raw_token):
    base = str(api_base or "").rstrip("/")
    base = base[:-len("/api/v1")] if base.endswith("/api/v1") else base
    return "\n".join([
        "## Card run (control tower, stage 1)",
        "---",
        GUIDE,
        ""
    ])


def contract_ai_options(api_base, raw_token):
    base = str(api_base or "").rstrip("/")
    base = base[:-len("/api/v1")] if base.endswith("/api/v1") else base
    return "\n".join([
        f"GET {base}/api/v2/chat/flows/{{flow_id}}/ai-options",
        f"Authorization: Bearer {raw_token}",
        "The AIs you may choose for your cards (`options`: id, name, kind) and the AI groups with role profiles",
        "(`role_groups`, for from_group only when the user names one). Read it before placing cards.",
        ""
    ])


def contract_place(api_base, raw_token):
    base = str(api_base or "").rstrip("/")
    base = base[:-len("/api/v1")] if base.endswith("/api/v1") else base
    return "\n".join([
        f"POST {base}/api/v2/chat/flows/{{flow_id}}/cards",
        f"Authorization: Bearer {raw_token}",
        '{"cards": [{"label": "<card title>", "doc_type": "T", "roles": {"instruction": {"kind": "not_used"},',
        '  "execution": {"kind": "assigned", "provider_id": "<options id>"}, "review": {"kind": "assigned",',
        '  "provider_id": "<another options id>"}}, "settings": {"review_count": 1}}],',
        ' "after": "<node_key, optional>", "gate": true}',
        "`roles` per card is yours to choose (omitted roles take the defaults; `defaults_used` in the answer lists",
        "them). Another user's or a disabled AI: 422 ai_not_selectable and nothing is placed.",
        "`settings` per card: review_count (0 none, -1 until it passes, 1..max), restart and time_limit_sec (1800..14400 seconds;",
        "restart null = the user's own default again, else 3), verify_max_runs (verifications, 1 or more; null = the",
        "user's own default again, else 10; not TS) and verify_run_sec (60..1800 seconds",
        "per verification; null = the user's own default (my settings) again, else the system's 300 seconds).",
        "A TS card takes review_count, restart (self-check returns to its execution AI), time_limit_sec (its execution",
        "AI's whole request) and verify_run_sec (one case run when the case has no timeout_sec of its own).",
        "Decide the review count yourself; a value the card cannot take is 422 with its `choices`.",
        TOPOLOGY_GUIDE,
        "doc_type: T work (default), TS test, N research, D basic design, P protocol, L logic, DB DB design: the",
        "palette card of that type (label omitted: its palette name). The retired work plan card cannot be placed.",
        'R requirement / B bug: the start card of an empty Flow, alone ({"cards": [{"doc_type": "B"}]}; no roles,',
        "settings, after, links or join). " + REQUIREMENT_GUIDE.split(". After placement")[0] + ".",
        "Without links: places up to 5 work cards in one chain and ends it in a confirm card",
        "(the anchor's unstarted confirm card, else a new one). Without `after` the server picks the only",
        "work card -> unstarted confirm card edge, else the only tail; otherwise 409 chat_cards_anchor_ambiguous",
        "lists candidates. A Flow with no card yet starts the chain with a start card of its bug/requirement",
        "document (answer `root`). The answer gives each card's node_key and its instruction line: write the",
        "instruction with the card document edit (POST .../nodes/{node_key}/slots/instruction/document/revisions;",
        "content without front matter keeps the document's current front matter).",
        SUBFLOW_GUIDE.replace(move_tools.TOOL, "the POST below"),
        f"POST {base}/api/v2/chat/flows/{{flow_id}}/nodes/move",
        '{"cards": ["<node_key>"], "subflow": "<subflow node_key, or null: out to the main canvas>"}',
        LAYOUT_GUIDE,
        ""
    ])


def contract_run(api_base, raw_token):
    base = str(api_base or "").rstrip("/")
    base = base[:-len("/api/v1")] if base.endswith("/api/v1") else base
    return "\n".join([
        f"POST {base}/api/v2/chat/flows/{{flow_id}}/runs",
        f"Authorization: Bearer {raw_token}",
        '{"allow_instruction_ai": false}',
        "Confirms the draft and starts the run in full mode (an idle/paused run goes on). Empty instruction lines",
        "are refused (409 chat_run_instruction_missing) unless allow_instruction_ai is true. `waiting` lists cards",
        "that already wait and why (manual_write_wait = no AI on that card role); runs/current node_runs carry the",
        "same wait_reason / intervention later.",
        '{"subflow": "<subflow node_key>"} runs only that subflow and does not start the next main card (409',
        "subflow_not_ready: reason cards_not_done or not_connected).",
        ""
    ])


def contract_roles(api_base, raw_token):
    base = str(api_base or "").rstrip("/")
    base = base[:-len("/api/v1")] if base.endswith("/api/v1") else base
    return "\n".join([
        f"GET {base}/api/v2/chat/flows/{{flow_id}}/nodes/{{node_key}}/roles",
        f"Authorization: Bearer {raw_token}",
        "The instruction / execution / review AI of a work card this chat placed (any mode): each role's state and",
        "selection, settings_version and context (send them back with a change), locked, and `options` (the AIs",
        "you may pick: id, name, kind). Other cards: 403 chat_card_not_owned (lists the node_keys this chat placed).",
        "`settings`: the card's review_count / restart / time_limit_sec / verify_max_runs / verify_run_sec / review_basis / after_review_exhausted, each with value, default and choices (a time or count also with source: default = copied from a default, card = chosen for this card).",
        "A TS card shows review_count / restart / time_limit_sec / verify_run_sec (one case run without a timeout_sec",
        "of its own) / review_basis / after_review_exhausted (its review AI's, as a work card's), each with value,",
        "default and choices.",
        "",
        f"PATCH {base}/api/v2/chat/flows/{{flow_id}}/nodes/{{node_key}}/roles",
        f"Authorization: Bearer {raw_token}",
        '{"roles": {"execution": {"kind": "assigned", "provider_id": "<options id>"}, "review": {"kind": "not_used"}},',
        ' "expected_settings_version": <from GET>, "expected_context": <context from GET, optional>}',
        "Edit mode only, and only cards this chat placed. Changes only those roles, all or nothing (never the card's",
        "other settings or your account defaults). 422 role_not_applicable / ai_not_selectable, 409",
        "node_settings_locked (the card runs) / gate_context_changed (stale: GET again). Only a GET after it that",
        "shows the new selection counts as confirmed; on a refusal report its code and message to the user.",
        '{"from_group": "<role_groups ai_group_id>", "expected_settings_version": <from GET>} applies that AI',
        "group's role profile to the card: only when the user names the group (roles sent with it win).",
        '{"settings": {"review_count": 2}, "expected_settings_version": <from GET>} changes the run settings',
        "(review_count, restart, time_limit_sec, verify_max_runs, verify_run_sec, review_basis, after_review_exhausted; a value from its `choices` or seconds range, null = default (a time or count: your own default again); with or without roles, one",
        "save). 422 setting_not_applicable (a TS card has no verify_max_runs) / not_a_choice. Any placed type.",
        "",
        "flow_id is this chat's group id. Edit mode only: reading mode answers 403 chat_edit_mode_required.",
        "The start answer's `followup.wakes` says whether you are called again when the run stops (card follow-up).",
        "If false, report what you started and ask the user to message you when it is done, then read runs/current",
        "and the canvas. Either way end your answer right after a start: while this chat call runs, the cards cannot",
        "start their AI. Neither call consumes this token."
    ])


def cli_mention(api_base, raw_token):
    return "\n".join([
        contract_planning(api_base, raw_token),
        contract_ai_options(api_base, raw_token),
        contract_place(api_base, raw_token),
        contract_run(api_base, raw_token),
        contract_roles(api_base, raw_token),
    ])

def descriptors():
    from flowgate.interaction.chat.control import recovery_tools
    return [
        {"name": PLACE_TOOL, "description": PLACE_DESCRIPTION, "schema": PLACE_SCHEMA, "handler": place_call,
         "cli_mention": cli_mention, "prompt_hint": PROMPT_HINT},
        *move_tools.descriptors(),
        {"name": START_TOOL, "description": START_DESCRIPTION, "schema": START_SCHEMA, "handler": start_call},
        {"name": GET_ROLES_TOOL, "description": GET_ROLES_DESCRIPTION, "schema": GET_ROLES_SCHEMA,
         "handler": get_roles_call},
        {"name": SET_ROLES_TOOL, "description": SET_ROLES_DESCRIPTION, "schema": SET_ROLES_SCHEMA,
         "handler": set_roles_call},
        {"name": OPTIONS_TOOL, "description": OPTIONS_DESCRIPTION, "schema": OPTIONS_SCHEMA, "handler": options_call},
    ] + recovery_tools.descriptors() + _discard_tools().descriptors() + kind_tools.descriptors()


def _discard_tools():
    from flowgate.interaction.chat.control import discard_tools
    return discard_tools

