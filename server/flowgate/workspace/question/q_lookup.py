"""Q&A lookups: the document Q&A tree, answers of a document, open items and the Q&A bundle.

``q`` re-exports every name defined here.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

from flowgate.shared import ai_run_ports
from flowgate.shared import locale as request_locale
from flowgate.shared import stored_messages
from flowgate.workspace.question.repository import questions as db_questions
from flowgate.workspace.question.repository import question_items as db_question_items
from flowgate.workspace.question.repository import answers as db_answers
from flowgate.workspace.question.repository import ended_questions
from flowgate.account.identity.repository import users as db_users
from flowgate.workspace.question.q_common import _parse_options

logger = logging.getLogger(__name__)

# Rides on every ended question of a document read, so that an AI that has read no help knows what ``ended`` asks of it.
ENDED_NOTE = ("This question ended with an earlier attempt of its card; no answer will come. "
              "If you still need the answer, register it again as a new question.")


# ── Lookup ───────────────────────────────────────────────────────────────────────

def _parse_selected_options(answer: dict) -> list[str]:
    """Stored selected_options JSON → list of option ids. Unparseable →."""
    raw = answer.get("selected_options")
    if not raw:
        return []
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    return [o for o in parsed if isinstance(o, str)] if isinstance(parsed, list) else []


def _provider_view(run_id: Any, provider_id: Any, provider_name: Any) -> Optional[dict]:
    """Nest one AI run/provider snapshot into the canonical public shape.

    None when there is no evidence at all — a human item, or an AI item whose token
    carried no bound run (legacy row / [Copy Mention] hand-off) — so the UI can render
    an explicit "external/unconfirmed" label instead of a fabricated provider name.
    """
    if not run_id and not provider_id and not provider_name:
        return None
    return {"ai_run_id": run_id, "ai_provider_id": provider_id, "ai_provider_name": provider_name}


def _responder_view(item_dict: dict) -> Optional[dict]:
    """Pop the migration-142 responder columns into one nested block.

    None when no in-app responder ever touched the item (legacy rows, human-only Q&A), so
    the UI shows nothing rather than an empty state machine.
    """
    state = item_dict.pop("responder_state", None)
    run_id = item_dict.pop("responder_run_id", None)
    requested = item_dict.pop("responder_requested_provider_id", None)
    source = item_dict.pop("responder_provider_source", None)
    code = item_dict.pop("responder_error_code", None)
    message = item_dict.pop("responder_error_message", None)
    attempts = item_dict.pop("responder_attempts", None)
    updated_at = item_dict.pop("responder_updated_at", None)
    if not state:
        return None
    return {
        "state": state,
        "run_id": run_id,
        "requested_provider_id": requested,
        "provider_source": source,
        "error_code": code,
        "error_message": stored_messages.responder_message(code, message, request_locale.current_locale()),
        "attempts": int(attempts or 0),
        "updated_at": updated_at,
    }


def _answer_provenance_view(answer_dict: dict) -> Optional[dict]:
    """Pop the requested-provider half of an AI answer's evidence.

    `author_provider` (above) keeps its 0582 shape — the ACTUAL provider. This sibling
    says what was ASKED for and whether a fallback ran, so a row can prove on its own
    that the assigned reviewer (or not) answered. None when there is no evidence.
    """
    requested = answer_dict.pop("author_requested_provider_id", None)
    source = answer_dict.pop("author_provider_source", None)
    fallback = answer_dict.pop("author_fallback_used", None)
    if requested is None and source is None and fallback is None:
        return None
    return {
        "requested_provider_id": requested,
        "provider_source": source,
        "fallback_used": None if fallback is None else bool(fallback),
    }


def get_qa_detail(doc_id: str) -> dict:
    """The document's query container + items + answers tree. Empty structure if no container.

    Returns {doc_id, status, items: [{...item, options: [{id, label}], answers: [...]}]}.
    options / selected_options are handed to the UI parsed, never as the stored JSON text.
    Each AI item (asker_kind/author_kind='ai') nests its raw asker_*/author_* columns
    into ``asker_provider``/``answer.provider`` — the same
    {ai_run_id, ai_provider_id, ai_provider_name} shape every other AI-provenance
    surface uses, rather than exposing the raw column names to the API.
    Every answer also carries ``author_name`` (``_attach_author_names``, the earlier change T-B5).
    Every item carries ``ended``: true for an unanswered one of an attempt its card has left behind
    (``repository.ended_questions``), which nobody has to answer any more.
    """
    container = db_questions.get_container_by_doc(doc_id)
    if container is None:
        from flowgate.workspace.question.repository import question_search_audits as audits
        return {"doc_id": doc_id, "status": None, "items": [], "search_prechecks": audits.for_doc(doc_id)}

    items = db_question_items.list_by_question(container["id"])
    result = dict(container)
    result["doc_id"] = doc_id
    from flowgate.workspace.question.repository import question_search_audits as audits
    search_records = audits.for_doc(doc_id)
    result["search_prechecks"] = search_records
    result["items"] = []
    all_answers: list[dict] = []
    ended = ended_questions.ended_items_of_document(doc_id, items)
    for item in items:
        item_dict = dict(item)
        item_dict["ended"] = item["id"] in ended
        item_dict["options"] = _parse_options(item)
        item_dict["asker_provider"] = _provider_view(
            item_dict.pop("asker_ai_run_id", None),
            item_dict.pop("asker_actual_provider_id", None),
            item_dict.pop("asker_actual_provider_name", None),
        )
        item_dict["responder"] = _responder_view(item_dict)
        record = next((r for r in search_records if item["id"] in r.get("added_item_ids", [])), None)
        item_dict["search_summary"] = audits.summary(record)
        answers = []
        for answer in db_answers.list_by_question_item(item["id"]):
            answer_dict = dict(answer)
            answer_dict["selected_options"] = _parse_selected_options(answer)
            answer_dict["author_provider"] = _provider_view(
                answer_dict.pop("author_ai_run_id", None),
                answer_dict.pop("author_actual_provider_id", None),
                answer_dict.pop("author_actual_provider_name", None),
            )
            answer_dict["author_provenance"] = _answer_provenance_view(answer_dict)
            answers.append(answer_dict)
            all_answers.append(answer_dict)
        item_dict["answers"] = answers
        result["items"].append(item_dict)
    _attach_author_names(all_answers)
    return result


def _attach_author_names(answers: list[dict]) -> None:
    """Add ``author_name`` to every answer.

    A person's answer gets ``users.username`` of its ``author_id`` (there is no display-name
    column), looked up once for the whole list; an AI answer, a person not found (a removed
    user) or a failed lookup reads null — the client then shows the generic "person" label.
    """
    human_ids = [a.get("author_id") for a in answers if a.get("author_kind") == "human" and a.get("author_id")]
    names: dict[str, str] = {}
    if human_ids:
        try:
            names = db_users.usernames_by_ids(human_ids)
        except Exception:
            logger.warning("[q] answer author name lookup failed", exc_info=True)
            names = {}
    for answer_dict in answers:
        author_id = answer_dict.get("author_id")
        answer_dict["author_name"] = (
            names.get(author_id) if answer_dict.get("author_kind") == "human" and author_id else None
        )


def get_answers_for_document(doc_id: str) -> list[dict]:
    """Array of Q&A pairs for document doc_id (legacy document_routes compatibility).

    Returns [{"id": item_id, "doc_id": doc_id, "Q": item_body, "A": latest_answer_body_or_null}, ...]. An unanswered
    question that ended with an earlier attempt of its card also carries ``"ended": True`` and ``"note"``
    (``ENDED_NOTE``); no other question has these keys.
    """
    # this was 2 + N queries (container, items, then
    # one answers SELECT per item) on the GET /document path, which every worker
    # hits. question_items.qa_bundle_by_doc is the same data as one LEFT JOIN
    # already ordered by (seq, answer created_at), so the whole thing is one
    # query regardless of item count (``qa_bundle_by_doc`` adds a fixed few only
    # while an item is unanswered). Rows for an unanswered item carry
    # answer_body = NULL, which is exactly the "A": None this returned before.
    result: list[dict] = []
    for row in qa_bundle_by_doc(doc_id):
        seq = row.get("seq")
        if result and result[-1]["_seq"] == seq:
            # Later row for the same item = later answer (ORDER BY a.created_at).
            result[-1]["A"] = row.get("answer_body")
        else:
            result.append({"_seq": seq, "id": row.get("id"), "Q": row.get("body"), "A": row.get("answer_body"),
                           "ended": row["ended"]})
    return [{"id": r["id"], "doc_id": doc_id, "Q": r["Q"], "A": r["A"],
             **({"ended": True, "note": ENDED_NOTE} if r["ended"] else {})} for r in result]


def open_item_snapshot(
    project_id: Optional[str] = None, access: tuple[str, list] = ("", [])
) -> list[dict]:
    """Read the shared open-question row snapshot, including document title enrichment. Without the questions that
    ended with an earlier attempt of their card (``repository.ended_questions``, as ``get_qa_detail`` marks them) and
    those no card shows by its [Q] mark (``_on_cards``)."""
    rows = db_questions.list_open_items(project_id, access)
    ended = ended_questions.ended_item_ids(rows)
    return _on_cards([row for row in rows if row["item_id"] not in ended])


def _on_cards(rows: list[dict]) -> list[dict]:
    """The rows whose question a card of its Flow shows (``ai_run_ports.card_questions``), in their order: a person who
    follows any other question to its Flow would find no mark there."""
    waiting: dict[str, dict[int, str]] = {}
    for row in rows:
        if row.get("group_id"):
            waiting.setdefault(row["group_id"], {})[row["item_id"]] = row["doc_id"]
    shown = {item_id for flow_id, items in waiting.items() for item_id in ai_run_ports.card_questions(flow_id, items)}
    return [row for row in rows if row["item_id"] in shown]


def project_open_items(rows: list[dict]) -> list[dict]:
    """Project a snapshot to the stable public /q item shape."""
    keys = ("doc_id", "seq", "title", "type_code")
    from flowgate.workspace.question.repository import question_search_audits as audits
    records = {doc_id: audits.for_doc(doc_id) for doc_id in {r.get("doc_id") for r in rows} if doc_id}
    result = []
    for row in rows:
        item = {key: row.get(key) for key in keys}
        record = next((r for r in records.get(row.get("doc_id"), []) if row.get("item_id") in r.get("added_item_ids", [])), None)
        item["search_summary"] = audits.summary(record)
        result.append(item)
    return result


def list_open_items(
    project_id: Optional[str] = None, access: tuple[str, list] = ("", [])
) -> list[dict]:
    """Aggregate of 'open queries' (items being answered, the design) with the names of their project and Flow.

    project_id=None → every project ``access`` lets through (a condition on ``d.project_id``,
    ``rbac.access.member_permission_clause``). ``body`` is the question text of an untitled
    question and null for a titled one, whose title is enough to show it.
    """
    rows = open_item_snapshot(project_id, access)
    return [
        {
            **item,
            "body": None if row.get("title") else row.get("body"),
            "project_id": row.get("project_id"),
            "project_name": row.get("project_name"),
            "flow_title": row.get("group_title") or row.get("group_id"),
        }
        for item, row in zip(project_open_items(rows), rows)
    ]


def qa_bundle_by_doc(doc_id: str) -> list[dict]:
    """Q&A bundle for ment assembly. Every row carries ``ended``, as ``get_qa_detail`` marks it; when that cannot be
    told, no row is marked (the document and the ment are read on)."""
    rows = db_question_items.qa_bundle_by_doc(doc_id)
    try:
        ended = ended_questions.ended_items_of_document(doc_id, rows)
    except Exception:  # noqa: BLE001
        logger.warning("[q] ended questions read failed for %s", doc_id, exc_info=True)
        ended = set()
    return [{**row, "ended": row["id"] in ended} for row in rows]
