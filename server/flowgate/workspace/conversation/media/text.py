"""Pasted texts of a message: Flow-owned temporary files, linked to the turn that carries them.

The same life as message images: upload (``temp``), link in the turn's transaction (``linked``), sweep of what was
never linked after 24 hours. The bytes are the pasted text as it came, in UTF-8; nothing is normalized or cut.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import uuid
from datetime import datetime, timedelta
from urllib.parse import quote

from flowgate.infra.db.connection import after_commit, get_store, now_iso
from flowgate.infra.storage import paths as storage_paths
from flowgate.infra.storage import records
from flowgate.workspace.conversation.media import folders
from flowgate.workspace.conversation.media import image as images
from flowgate.workspace.document.attachments.locator import within_storage_jail
from flowgate.workspace.document.attachments.requests import service as attachments

# The size limit of one text, defined only here: the screen has no number of its own and shows a chip as too large when
# the upload is answered with 413.
MAX_TEXT_BYTES = 5 * 1024 * 1024
HEAD_CHARS = 80
TEMP_RETENTION_HOURS = images.TEMP_RETENTION_HOURS
LINE_BREAK = re.compile(r"\r\n|\r|\n")
_TEXT_ID = re.compile(r"txt_[0-9a-f]{32}")
# "Pasted text <n>.txt" in the language of the message.
_NAMES = {"ko": "\ubd99\uc5ec\ub123\uc740 \uae00 {n}.txt", "en": "Pasted text {n}.txt",
          "ja": "\u8cbc\u308a\u4ed8\u3051\u305f\u30c6\u30ad\u30b9\u30c8 {n}.txt"}


class MessageTextError(attachments.RequestError):
    pass


def _context(flow_id, user, write=False):
    try:
        return images.context(flow_id, user, write=write)
    except images.MessageImageError as exc:
        raise MessageTextError(exc.status, exc.code.replace("message_image", "message_text")) from exc


def line_starts(text: str) -> list[int]:
    """The offset every line starts at; one line break at the very end starts no line."""
    starts = [0, *(match.end() for match in LINE_BREAK.finditer(text))]
    return starts[:-1] if len(starts) > 1 and starts[-1] == len(text) else starts


def measure(text: str) -> dict:
    """What the chip shows: characters of the text as pasted, lines and the first line with something in it."""
    first = next((line for line in LINE_BREAK.split(text) if line.strip()), "")
    return {"chars": len(text), "line_count": len(line_starts(text)),
            "head": re.sub(r"[\x00-\x1f\x7f]", " ", first).strip()[:HEAD_CHARS]}


def _locations(project_id, flow_id, text_id):
    if not _TEXT_ID.fullmatch(text_id):
        raise MessageTextError(404, "message_text_not_found")
    root = storage_paths.get_storage_root(project_id)
    return root, folders.locations(root, folders.TEXTS, project_id, flow_id, text_id)


def _allowed(path, root, project_id):
    return within_storage_jail(path, project_id) and attachments._no_links(path, root)


def _path(project_id, flow_id, text_id):
    root, copies = _locations(project_id, flow_id, text_id)
    path = records.pick(*copies)
    if not _allowed(path, root, project_id):
        raise MessageTextError(403, "message_text_storage_outside_root")
    return path


def file_path(row):
    """The stored row must name one of the two places of this text."""
    _root, copies = _locations(row["project_id"], row["flow_id"], row["text_id"])
    if row["file_path"] not in {storage_paths.to_storage_relative(p, row["project_id"]) for p in copies}:
        raise MessageTextError(403, "message_text_storage_outside_root")
    return _path(row["project_id"], row["flow_id"], row["text_id"])


def _discard(row):
    root, copies = _locations(row["project_id"], row["flow_id"], row["text_id"])
    for path in reversed(copies):
        if _allowed(path, root, row["project_id"]):
            path.unlink(missing_ok=True)


def load(row) -> str:
    """The stored text, every character of it."""
    path = file_path(row)
    if not path.is_file():
        raise MessageTextError(404, "message_text_not_found")
    return path.read_bytes().decode("utf-8")


def metadata(row):
    """What a message says about one of its texts; never the text itself."""
    from config import settings
    prefix = str(settings.CONTEXT or "").rstrip("/")
    return {"text_id": row["text_id"], **({"name": row["name"]} if row.get("name") else {}),
            "size": row["size"], "chars": row["chars"], "lines": row["line_count"], "head": row["head"],
            "url": f"{prefix}/api/v1/flows/{quote(row['flow_id'], safe='')}/message-texts/{row['text_id']}/content"}


def worker_url(api_base, conversation_id, text_id):
    return (f"{api_base.rstrip('/')}/conversation/{quote(conversation_id, safe='')}/texts/"
            f"{quote(text_id, safe='')}")


def _flow_write(flow_id, body, before=None):
    return folders.flow_write(flow_id, body, gone=MessageTextError(404, "message_text_flow_not_found"),
                              busy=MessageTextError(409, "message_text_flow_busy"), before=before)


def upload(flow_id, part, user):
    group = _context(flow_id, user, write=True)
    owner = attachments._user_id(user)
    if not owner:
        raise MessageTextError(403, "message_text_forbidden")
    data = part.file.read(MAX_TEXT_BYTES + 1)
    if len(data) > MAX_TEXT_BYTES:
        raise MessageTextError(413, "message_text_too_large")
    if not data:
        raise MessageTextError(422, "message_text_empty")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise MessageTextError(422, "message_text_not_utf8") from None
    text_id = "txt_" + uuid.uuid4().hex
    row = dict(text_id=text_id, flow_id=flow_id, project_id=group["project_id"], uploaded_by=owner,
               sha256=hashlib.sha256(data).hexdigest(), size=len(data), **measure(text),
               state="temp", created_at=now_iso(), linked_at=None)
    staged = folders.stage(group["project_id"], text_id, data,
                           MessageTextError(403, "message_text_storage_outside_root"))

    def place():
        _context(flow_id, user, write=True)
        path = _path(group["project_id"], flow_id, text_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path = _path(group["project_id"], flow_id, text_id)
        row["file_path"] = storage_paths.to_storage_relative(path, group["project_id"])
        os.replace(staged, path)
        return lambda: path.unlink(missing_ok=True)

    def record():
        _context(flow_id, user, write=True)
        columns = list(row)
        get_store()._execute("INSERT INTO message_texts (" + ", ".join(columns)
                             + ") VALUES (" + ", ".join("?" for _ in columns) + ")", list(row.values()))

    try:
        _flow_write(flow_id, record, before=place)
    finally:
        staged.unlink(missing_ok=True)
    return {"ok": True, "text": metadata(row)}


def content(flow_id, text_id, user):
    _context(flow_id, user)
    row = get_store()._fetch_one("SELECT * FROM message_texts WHERE flow_id = ? AND text_id = ?", [flow_id, text_id])
    if not row:
        raise MessageTextError(404, "message_text_not_found")
    if row["state"] == "temp" and row["uploaded_by"] != attachments._user_id(user):
        raise MessageTextError(403, "message_text_forbidden")
    path = file_path(row)
    if not path.is_file():
        raise MessageTextError(404, "message_text_not_found")
    return path


def remove(flow_id, text_id, user):
    _context(flow_id, user, write=True)
    store = get_store()

    def body():
        row = store._fetch_one("SELECT * FROM message_texts WHERE flow_id = ? AND text_id = ?", [flow_id, text_id])
        if not row or row["uploaded_by"] != attachments._user_id(user) or row["state"] != "temp":
            raise MessageTextError(403, "message_text_forbidden")
        file_path(row)
        if store._execute_affected("DELETE FROM message_texts WHERE text_id = ? AND state = 'temp'", [text_id]) != 1:
            raise MessageTextError(403, "message_text_forbidden")
        after_commit(lambda: _discard(row))      # a failed commit keeps the row and its file

    _flow_write(flow_id, body)
    return {"ok": True}


def validate_ids(texts):
    ids = [] if texts is None else texts
    if (not isinstance(ids, list) or any(not isinstance(i, str) or not _TEXT_ID.fullmatch(i) for i in ids)
            or len(set(ids)) != len(ids)):
        raise MessageTextError(422, "message_text_invalid_link")
    return ids


def link(doc, seq, user_id, texts, locale=None):
    """Caller owns the turn transaction. A CAS arbitrates against link/delete/sweep."""
    store = get_store()
    for position, text_id in enumerate(validate_ids(texts)):
        changed = store._execute_affected(
            "UPDATE message_texts SET state = 'linked', linked_at = ? "
            "WHERE text_id = ? AND flow_id = ? AND project_id = ? AND uploaded_by = ? AND state = 'temp'",
            [now_iso(), text_id, doc["group_id"], doc["project_id"], user_id])
        if changed != 1:
            raise MessageTextError(422, "message_text_invalid_link")
        store._execute("INSERT INTO message_text_links (flow_id, conversation_id, seq, text_id, position, name) "
                       "VALUES (?, ?, ?, ?, ?, ?)",
                       [doc["group_id"], doc["doc_id"], seq, text_id, position,
                        _NAMES.get(locale, _NAMES["ko"]).format(n=position + 1)])


def for_turn(conversation_id, seq):
    return for_range(conversation_id, seq, seq).get(int(seq), []) if conversation_id else []


def for_range(conversation_id, first_seq, last_seq):
    """The texts of a page of turns, read once: ``{seq: [metadata]}``."""
    grouped = {}
    for row in get_store()._fetch_all(
            "SELECT t.*, l.seq, l.name FROM message_text_links l JOIN message_texts t ON t.text_id = l.text_id "
            "WHERE l.conversation_id = ? AND l.seq >= ? AND l.seq <= ? ORDER BY l.seq, l.position",
            [conversation_id, first_seq, last_seq]):
        grouped.setdefault(int(row["seq"]), []).append(metadata(row))
    return grouped


def linked_row(doc, text_id):
    """The text of a message of exactly this conversation; anything else is not found, whatever id is asked for."""
    row = get_store()._fetch_one(
        "SELECT t.*, l.seq, l.name FROM message_texts t JOIN message_text_links l ON l.text_id = t.text_id "
        "WHERE l.conversation_id = ? AND t.text_id = ? AND t.flow_id = ? AND t.project_id = ? AND t.state = 'linked'",
        [doc["doc_id"], text_id, doc["group_id"], doc["project_id"]])
    if not row:
        raise MessageTextError(404, "message_text_not_found", "Pasted text not found in this conversation")
    return row


def unlink_turn(conversation_id, seq):
    """A deleted message no longer carries its texts. Caller owns the transaction."""
    get_store()._execute("DELETE FROM message_text_links WHERE conversation_id = ? AND seq = ?", [conversation_id, seq])


def sweep_expired(now=None):
    cutoff_at = (now or datetime.fromisoformat(now_iso())) - timedelta(hours=TEMP_RETENTION_HOURS)
    cutoff = cutoff_at.isoformat(timespec="seconds")
    folders.sweep_staged("txt_", cutoff_at)
    store = get_store()
    logger = logging.getLogger(__name__)
    removed = 0
    for row in store._fetch_all("SELECT * FROM message_texts WHERE state = 'temp' AND created_at <= ?", [cutoff]):
        try:
            file_path(row)
            # A row renamed meanwhile is left to the next sweep.
            if folders.expire(row["flow_id"], lambda: store._execute_affected(
                    "DELETE FROM message_texts WHERE text_id = ? AND flow_id = ? AND state = 'temp' "
                    "AND created_at <= ?", [row["text_id"], row["flow_id"], cutoff]),
                    lambda: _discard(row)):
                removed += 1
        except Exception:
            logger.exception("message text sweep failed text_id=%s", row["text_id"])
    return removed
