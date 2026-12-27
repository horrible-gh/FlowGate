"""Cursor-based conversation reads.

The write side lives in ``conversation_turn_service``; this module is the read side
and shares that module's actor resolution and wire builders so a turn looks the same
whichever route produced it.

Nothing here creates a participant row for a plain session read: a human
merely looking at a conversation is not yet a participant.  A worker read DOES create
one, because the server has just handed that worker a range and must remember it did.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from flowgate.ai.invoke import response_slim as ai_response_slim
from flowgate.workspace.conversation.media import image as message_image_service
from flowgate.workspace.conversation.media import text as message_text_service
from flowgate.workspace.conversation.turns import wire_format as legacy_conversation
from flowgate.workspace.conversation.repository import conversation_turns as turn_store
from flowgate.workspace.document.core import service as document_service
from flowgate.shared import ai_run_ports
from flowgate.workspace.conversation.turns.turn import (
    CONVERSATION_TYPE_CODES,
    ConversationTurnError,
    _document_path,
    migrate_conversation,
    participant_wire,
    resolve_actor,
    turn_wire,
)

# ── Page size / read position ───────────────────────────────
# Single source of truth for the read-side numbers.  Do not inline these values.
TURN_LIMIT_DEFAULT = 50
TURN_LIMIT_MAX = 200
RESPONSE_TURNS_BYTE_MAX = 262_144
TURN_WIRE_OVERHEAD = 320
INTRO_BYTE_MAX = 16_384
READ_REASONS = ("viewed", "delivered")

_log = logging.getLogger(__name__)


def _byte_len(value: Optional[str]) -> int:
    return len((value or "").encode("utf-8"))


def _cut_to_bytes(value: str, limit: int) -> str:
    encoded = value.encode("utf-8")
    if len(encoded) <= limit:
        return value
    return encoded[:limit].decode("utf-8", errors="ignore")


def _readable_document(doc_id: str) -> dict:
    """Resolve a CH document for reading.

    Reading is deliberately NOT gated on group disposal or final approval: disposal
    stops future change, it does not hide the record.
    """
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise ConversationTurnError(404, f"Document not found: {doc_id}")
    if (doc.get("type_code") or "").upper() not in CONVERSATION_TYPE_CODES:
        raise ConversationTurnError(400, "Not a conversation document.")
    return doc


def _ensure_readable_rows(doc_id: str) -> str:
    """Lazily migrate a legacy CH on first read (a read/append request arrives).

    A read must never fail because the old markdown has not been moved yet — that
    would make every pre-existing conversation look empty the moment this screen ships.
    A failed migration degrades to the legacy read-only shape (zero turns, intro from
    the file) rather than raising; T4 owns the full compatibility surface.
    """
    state = turn_store.migration_state(doc_id)
    if state in {"migrated", "failed"}:
        return state
    try:
        migrate_conversation(doc_id)
    except ConversationTurnError:
        raise
    except Exception:  # pragma: no cover - defensive; reads must not break on this
        _log.exception("lazy conversation migration failed for %s", doc_id)
    return turn_store.migration_state(doc_id)


def _legacy_rows_in_memory(doc: dict) -> list[dict]:
    """The turns of a conversation not migrated yet, parsed from its markdown without writing.

    The same rows ``migrate_conversation`` would store (seq, speaker, participant,
    timestamps), built in memory so a chat reading another conversation never migrates
    it: that conversation's turns, participant rows and read positions stay as they were.
    """
    from flowgate.workspace.conversation.turns.turn import (
        _legacy_participant,
        _valid_timestamp,
        normalize_body,
    )

    path = _document_path(doc)
    try:
        content = path.read_text(encoding="utf-8") if path is not None and path.is_file() else ""
        turns = legacy_conversation.parse_conversation(content)["turns"]
    except Exception:  # pragma: no cover - unreadable legacy file reads as empty
        _log.warning("could not read legacy conversation %s", doc.get("doc_id"))
        return []
    fallback_ts = doc.get("created_at") or ""
    rows: list[dict] = []
    for seq, legacy in enumerate(turns, start=1):
        speaker = legacy.get("speaker") if legacy.get("speaker") in {"user", "ai"} else "user"
        rows.append({
            "doc_id": doc["doc_id"],
            "seq": seq,
            "speaker": speaker,
            "participant_key": _legacy_participant(doc, legacy),
            "display_name": legacy.get("provider") if speaker == "ai" else None,
            "locale": legacy.get("locale") if speaker == "user" else None,
            "body": normalize_body(legacy.get("body") or ""),
            "based_on_seq": seq - 1,
            "stale_since_seq": None,
            "source_run_id": None,
            "created_at": _valid_timestamp(legacy.get("ts"), fallback_ts),
        })
    return rows


def intro_text(doc: dict) -> str:
    """intro_text_of — makes a migrated and a native conversation identical.

    Public: the markdown render path (T4 / conversation_markdown_service) shares this
    exact source so the screen and the rendered artifact never disagree on the head.
    """
    doc_id = doc["doc_id"]
    if turn_store.migration_state(doc_id) == "migrated":
        stored = (turn_store.get_migration(doc_id) or {}).get("intro")
        if stored is not None:
            return str(stored)
    path = _document_path(doc)
    if path is not None and path.is_file():
        try:
            return legacy_conversation.parse_conversation(
                path.read_text(encoding="utf-8")
            )["intro"]
        except Exception:  # pragma: no cover - unreadable legacy file
            _log.warning("could not read conversation intro from %s", path)
    return _synthesized_intro(doc)


def _synthesized_intro(doc: dict) -> str:
    """Fallback head when the markdown file is gone (document file missing)."""
    fields = [
        ("project", doc.get("project_id")),
        ("module", doc.get("module")),
        ("group_id", doc.get("group_id")),
        ("type", doc.get("type_code")),
        ("title", doc.get("title")),
        ("target_id", doc.get("target_id") or doc.get("triggered_by")),
    ]
    lines = ["---"]
    lines += [f"{name}: {value}" for name, value in fields if value]
    lines.append("---")
    return "\n".join(lines)


def _carried_over_from(doc: dict) -> Optional[str]:
    """Only conversations already split by the retired carry-over have a predecessor.

    The now-removed byte-cap carry-over created the
    successor with ``triggered_by`` pointing at the CH it continued; a CH triggered
    by any other document type is not a continuation. No NEW carry-over happens
    — this only interprets documents split before the removal.
    """
    origin = (doc.get("triggered_by") or "").strip()
    return origin if origin.upper().endswith("-CH") else None


def build_head(doc: dict) -> dict:
    """Stable document metadata; conversation messages live in turns."""
    doc_id = doc["doc_id"]
    intro = intro_text(doc)
    if _byte_len(intro) > INTRO_BYTE_MAX:
        intro = _cut_to_bytes(intro, INTRO_BYTE_MAX) + "\n…(intro truncated)"

    return {
        "doc_id": doc_id,
        "type": (doc.get("type_code") or "").upper(),
        "title": doc.get("title"),
        "status": doc.get("status"),
        "group_id": doc.get("group_id"),
        "target_id": doc.get("target_id") or doc.get("triggered_by"),
        "intro": intro,
        "carried_over_from": _carried_over_from(doc),
        "total_turns": turn_store.count_turns(doc_id),
        "head_seq": turn_store.current_head_seq(doc_id),
    }


def apply_budget(rows: list[dict], limit: int) -> tuple[list[dict], Optional[str], bool]:
    """Cut on whichever of count / bytes trips first.

    ``rows`` is expected to hold up to limit+1 entries so "is there more" is decided
    without a second query.  The first row is always admitted regardless of size —
    that is the progress guarantee: returning zero rows would make the client ask for
    the same cursor forever.
    """
    picked: list[dict] = []
    used = 0
    truncated_by: Optional[str] = None
    for row in rows:
        if len(picked) >= limit:
            truncated_by = "limit"
            break
        size = _byte_len(row.get("body")) + TURN_WIRE_OVERHEAD
        # A budget of <= 0 is treated as "byte cutting disabled" rather than as a
        # conversation that can never be read.
        if picked and RESPONSE_TURNS_BYTE_MAX > 0 and used + size > RESPONSE_TURNS_BYTE_MAX:
            truncated_by = "bytes"
            break
        picked.append(row)
        used += size
    more = truncated_by is not None or len(rows) > len(picked)
    return picked, truncated_by, more


def _me_wire(doc_id: str, resolved: dict) -> dict:
    row = turn_store.get_participant(doc_id, resolved["participant_key"])
    if row is not None:
        return participant_wire(row)
    # Virtual row: a participant who has not spoken yet reads from 0.
    return {
        "participant_key": resolved["participant_key"],
        "kind": resolved["speaker"],
        "display_name": resolved.get("display_name"),
        "first_seen_seq": 0,
        "last_read_seq": 0,
        "last_written_seq": 0,
        "last_seen_at": None,
    }


def list_turns(
    *,
    doc_id: str,
    actor: dict[str, Any],
    after_seq: Optional[int] = None,
    before_seq: Optional[int] = None,
    limit: Optional[int] = None,
    include_head: bool = False,
    through_seq: Optional[int] = None,
) -> dict:
    """Return one page of turns around a cursor (scenarios 1, 2, 7, 9 and 13)."""
    if after_seq is not None and before_seq is not None:
        raise ConversationTurnError(422, "after_seq and before_seq are mutually exclusive.")
    if after_seq is not None and after_seq < 0:
        raise ConversationTurnError(422, "after_seq must be >= 0.")
    if before_seq is not None and before_seq < 1:
        raise ConversationTurnError(422, "before_seq must be >= 1.")

    if through_seq is not None and (type(through_seq) is not int or through_seq < 0):
        raise ConversationTurnError(422, "through_seq must be a nonnegative integer.")

    effective_limit = TURN_LIMIT_DEFAULT if limit is None else int(limit)
    if effective_limit < 1:
        raise ConversationTurnError(422, "limit must be >= 1.")
    # Over the ceiling is trimmed, not rejected. The response reports the
    # value actually applied.
    effective_limit = min(effective_limit, TURN_LIMIT_MAX)

    doc = _readable_document(doc_id)
    # A chat worker reading a conversation other than its own leaves that
    # conversation's turns, read positions and participants unchanged.
    foreign_read = actor.get("kind") == "worker" and (actor.get("token") or {}).get("doc_ref") != doc_id
    # Such a read never migrates a legacy conversation (migration rebuilds the
    # participant rows and resets every read position): its turns are parsed from
    # the markdown in memory. A failed migration keeps the stored read-only shape.
    legacy_rows: Optional[list[dict]] = None
    if foreign_read and turn_store.migration_state(doc_id) not in {"migrated", "failed"}:
        legacy_rows = _legacy_rows_in_memory(doc)
    else:
        _ensure_readable_rows(doc_id)
    resolved = resolve_actor(actor)

    backward = before_seq is not None
    requested_after = after_seq
    if not backward and after_seq is None:
        # No cursor at all: resume from where the server remembers this participant was.
        requested_after = 0 if foreign_read else turn_store.get_last_read_seq(doc_id, resolved["participant_key"])

    if legacy_rows is not None:
        if backward:
            rows = [row for row in reversed(legacy_rows) if row["seq"] < before_seq][:effective_limit + 1]
        else:
            rows = [row for row in legacy_rows if row["seq"] > requested_after][:effective_limit + 1]
    elif backward:
        rows = turn_store.fetch_turns_before(doc_id, before_seq, effective_limit + 1)
    else:
        rows = turn_store.fetch_turns_after(doc_id, requested_after, effective_limit + 1)

    if through_seq is not None:
        rows = [row for row in rows if int(row["seq"]) <= through_seq]
    picked, truncated_by, more = apply_budget(rows, effective_limit)
    if backward:
        picked = list(reversed(picked))  # the wire is always seq-ascending
        turn_store.record_backward_page_audit(
            doc_id=doc_id,
            participant_key=resolved["participant_key"],
            actor_kind=str(actor.get("kind") or resolved["speaker"]),
            before_seq=int(before_seq),
            returned_count=len(picked),
        )

    next_after_seq: Optional[int] = None
    prev_before_seq: Optional[int] = None
    if backward:
        prev_before_seq = int(picked[0]["seq"]) if (more and picked) else None
    else:
        next_after_seq = int(picked[-1]["seq"]) if (more and picked) else None

    # Delivered is recorded only for a worker, only forward, and only up to the LAST
    # TURN ACTUALLY IN THIS RESPONSE — advancing past a truncated range would skip
    # turns that were never handed to anyone.
    if not backward and picked and actor.get("kind") == "worker" and not foreign_read:
        record_read(
            doc_id=doc_id, actor=actor, last_read_seq=int(picked[-1]["seq"]),
            reason="delivered",
        )

    page_images = (message_image_service.for_range(doc_id, int(picked[0]["seq"]), int(picked[-1]["seq"]))
                   if picked and legacy_rows is None else {})
    page_texts = (message_text_service.for_range(doc_id, int(picked[0]["seq"]), int(picked[-1]["seq"]))
                  if picked and legacy_rows is None else {})
    head_seq = len(legacy_rows) if legacy_rows is not None else turn_store.current_head_seq(doc_id)
    head = build_head(doc) if include_head else None
    if head is not None and legacy_rows is not None:
        head["total_turns"] = head["head_seq"] = len(legacy_rows)
    response: dict[str, Any] = {
        "ok": True,
        "doc_id": doc_id,
        "after_seq": None if backward else requested_after,
        "before_seq": before_seq,
        "limit": effective_limit,
        "head_seq": head_seq,
        "next_after_seq": next_after_seq,
        "prev_before_seq": prev_before_seq,
        "has_more": more,
        "truncated_by": truncated_by,
        "head": head,
        "turns": [turn_wire(row, images=page_images.get(int(row["seq"]), []), texts=page_texts.get(int(row["seq"]), []))
                  for row in picked if actor.get("kind") != "worker" or not row.get("deleted_at")],
        # The participant row and the read boundary must be complete after the single
        # entry call; scroll-up pages leave them alone.
        "participants": (
            [participant_wire(row) for row in turn_store.list_participants(doc_id)]
            if include_head
            else []
        ),
        "me": _me_wire(doc_id, resolved) if include_head else None,
    }
    if actor.get("kind") == "worker":
        # Workers use the same authenticated conversation URL as remote image delivery.
        from config import settings
        base = str(settings.CONTEXT or "").rstrip("/") + "/api/v1"
        for turn in response["turns"]:
            if turn["speaker"] == "ai":
                turn["body"] = ai_run_ports.chat_edge_ai_body(turn["body"])
            if turn.get("images"):
                turn["images"] = [dict(image, url=message_image_service.conversation_image_url(
                    base, doc_id, image["image_id"])) for image in turn["images"]]
            # A text file opens only with the token of its own conversation; elsewhere it has no address to offer.
            turn["texts"] = [dict(text, url=None if foreign_read else message_text_service.worker_url(
                base, doc_id, text["text_id"])) for text in turn["texts"]]
        # An AI reads the page without the reader's own participant rows, read
        # boundary and null / empty fields. A session reader (the screen) gets the page above as is.
        return ai_response_slim.slim_turn_page(response)
    response["turns"] = ai_run_ports.chat_edge_turns(doc_id, response["turns"])
    return response


def record_read(
    *,
    doc_id: str,
    actor: dict[str, Any],
    last_read_seq: int,
    reason: str = "viewed",
) -> dict:
    """Advance a participant's cursor monotonically (scenario 5).

    A value that would move a cursor backwards is silently ignored rather than
    rejected: a scrolled-up screen or a late-arriving notice legitimately carries one.
    """
    if reason not in READ_REASONS:
        raise ConversationTurnError(422, "unknown reason.")
    if last_read_seq is None or int(last_read_seq) < 0:
        raise ConversationTurnError(422, "last_read_seq must be >= 0.")

    _readable_document(doc_id)
    _ensure_readable_rows(doc_id)
    resolved = resolve_actor(actor)
    # Nobody can claim to have read the future.
    upto = min(int(last_read_seq), turn_store.current_head_seq(doc_id))

    # Unlike a plain GET, this is a deliberate cursor write, so it DOES create the
    # participant row — there is nowhere else to persist the boundary.
    turn_store.touch_participant(
        doc_id=doc_id,
        participant_key=resolved["participant_key"],
        kind=resolved["speaker"],
        display_name=resolved.get("display_name"),
        written_seq=None,
        # "viewed" implies "delivered" — seen is also received.  The reverse does not
        # hold, so a delivered notice never moves the human's read boundary.
        read_upto=upto if reason == "delivered" else None,
        viewed_upto=upto if reason == "viewed" else None,
    )
    return {
        "ok": True,
        "doc_id": doc_id,
        "head_seq": turn_store.current_head_seq(doc_id),
        "me": _me_wire(doc_id, resolved),
    }
