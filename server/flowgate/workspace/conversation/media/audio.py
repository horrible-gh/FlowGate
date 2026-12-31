"""Flow-owned audio uploads. Only the transcript becomes AI conversation input."""
from __future__ import annotations
from datetime import datetime, timedelta
import hashlib
import os
import re
from urllib.parse import quote
import uuid

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.delivery.gate import run_folders
from flowgate.workspace.document.attachments.requests import service as attachments
from flowgate.workspace.document.attachments.locator import within_storage_jail
from flowgate.workspace.document.attachments.naming import sanitize_path_component
from flowgate.infra.storage import paths
from flowgate.infra.storage import records
from flowgate.workspace.conversation.media import image as images
from flowgate.workspace.voice.errors import VoiceError
from flowgate.workspace.voice.runtime import MAX_AUDIO_BYTES, convert
from flowgate.workspace.voice.service import manager

_a = tables.message_audio.c
_t = tables.conversation_turns.c


def context(flow_id, user, write=False):
    try:
        return images.context(flow_id, user, write)
    except images.MessageImageError as exc:
        raise VoiceError("message_audio_forbidden", "Flow unavailable or access denied", exc.status) from exc


def _locations(row):
    if not re.fullmatch(r"aud_[0-9a-f]{32}", row["audio_id"]):
        raise VoiceError("message_audio_invalid", "Invalid audio identifier", 422)
    root = paths.get_storage_root(row["project_id"])
    return root, records.locations(root, records.MESSAGE_AUDIO, sanitize_path_component(row["project_id"]),
                                   sanitize_path_component(row["flow_id"]), row["audio_id"] + ".m4a")


def _allowed(path, root, project_id):
    return within_storage_jail(path, project_id) and attachments._no_links(path, root)


def file_path(row):
    root, copies = _locations(row)
    target = records.pick(*copies)
    if not _allowed(target, root, row["project_id"]):
        raise VoiceError("message_audio_forbidden", "Invalid storage path", 403)
    return target


def _discard(row):
    root, copies = _locations(row)
    for target in reversed(copies):
        if _allowed(target, root, row["project_id"]):
            target.unlink(missing_ok=True)


def metadata(row):
    from config import settings
    prefix = str(settings.CONTEXT or "").rstrip("/")
    return {"audio_id": row["audio_id"], "media_type": "audio/mp4", "size": row["size"],
            "text": row["transcript"],
            "url": f"{prefix}/api/v1/flows/{quote(row['flow_id'], safe='')}/message-audio/{row['audio_id']}/content"}


def upload(flow_id, part, user, service=None, model=None):
    group = context(flow_id, user, True)
    owner = attachments._user_id(user)
    if not owner:
        raise VoiceError("message_audio_forbidden", "Authenticated owner required", 403)
    data = part.file.read(MAX_AUDIO_BYTES + 1)
    flow = (group["project_id"], group["group_id"])
    with manager.inference, run_folders.temporary(*flow, "voice") as temporary:
        result = manager.transcribe(data, service, model, user["user_id"], flow=flow)
        if not result["text"].strip():
            raise VoiceError("voice_empty_transcription", "No speech recognized", 422)
        encoded = convert(manager.service_dir(result["service"]), data, temporary, m4a=True).read_bytes()
    row = dict(audio_id="aud_" + uuid.uuid4().hex, flow_id=flow_id, project_id=group["project_id"],
               uploaded_by=owner, sha256=hashlib.sha256(encoded).hexdigest(), size=len(encoded),
               transcript=result["text"], state="temp", created_at=now_iso(), conversation_id=None, seq=None)
    target = file_path(row)
    target.parent.mkdir(parents=True, exist_ok=True)
    target = file_path(row)
    try:
        no_follow = os.O_NOFOLLOW if hasattr(os, "O_NOFOLLOW") else 0
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | no_follow, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(encoded)
        get_store()._execute(sa.insert(tables.message_audio).values(row))
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return {"ok": True, "audio": metadata(row), "elapsed_ms": result["elapsed_ms"]}


def content(flow_id, audio_id, user):
    context(flow_id, user)
    row = get_store()._fetch_one(
        sa.select(tables.message_audio).where(_a.flow_id == flow_id, _a.audio_id == audio_id))
    if not row:
        raise VoiceError("message_audio_not_found", "Audio not found", 404)
    if row["state"] == "temp" and row["uploaded_by"] != attachments._user_id(user):
        raise VoiceError("message_audio_forbidden", "Audio belongs to another user", 403)
    if row["state"] == "linked":
        turn = get_store()._fetch_one(
            sa.select(_t.deleted_at)
            .where(_t.doc_id == row["conversation_id"], _t.seq == row["seq"], _t.audio_id == audio_id))
        if not turn or turn.get("deleted_at"):
            raise VoiceError("message_audio_not_found", "Audio message is deleted", 404)
    target = file_path(row)
    if not target.is_file():
        raise VoiceError("message_audio_not_found", "Audio not found", 404)
    return target


def remove(flow_id, audio_id, user):
    context(flow_id, user, True)
    store = get_store()
    with store.transaction():
        row = store._fetch_one(
            sa.select(tables.message_audio).where(_a.flow_id == flow_id, _a.audio_id == audio_id))
        if not row or row["uploaded_by"] != attachments._user_id(user) or row["state"] != "temp":
            raise VoiceError("message_audio_forbidden", "Only your unsent audio can be removed", 403)
        file_path(row)
        if store._execute_affected(
                sa.delete(tables.message_audio).where(_a.audio_id == audio_id, _a.state == 'temp')) != 1:
            raise VoiceError("message_audio_conflict", "Audio was linked concurrently", 409)
        _discard(row)
    return {"ok": True}


def prepare(doc, actor, body, audio_id):
    if actor.get("kind") != "session" or not isinstance(audio_id, str) or not re.fullmatch(r"aud_[0-9a-f]{32}", audio_id):
        raise VoiceError("message_audio_invalid", "Invalid audio attachment", 422)
    row = get_store()._fetch_one(
        sa.select(tables.message_audio)
        .where(_a.audio_id == audio_id, _a.flow_id == doc["group_id"], _a.project_id == doc["project_id"],
               _a.uploaded_by == actor.get("user_id")))
    if not row:
        raise VoiceError("message_audio_invalid", "Audio is not owned by this user and Flow", 422)
    # Include the server's transcript, independent of client-provided text.
    transcript = row["transcript"]
    return transcript if not body.strip() or body.strip() == transcript.strip() else body + "\n\n" + transcript


def link(doc, seq, user_id, audio_id):
    store = get_store()
    changed = store._execute_affected(
        sa.update(tables.message_audio)
        .where(_a.audio_id == audio_id, _a.flow_id == doc["group_id"], _a.project_id == doc["project_id"],
               _a.uploaded_by == user_id, _a.state == 'temp')
        .values(state='linked', conversation_id=doc["doc_id"], seq=seq))
    if changed != 1:
        raise VoiceError("message_audio_invalid", "Audio is already linked or unavailable", 422)
    store._execute(sa.update(tables.conversation_turns)
                   .where(_t.doc_id == doc["doc_id"], _t.seq == seq).values(audio_id=audio_id))


def for_turn(row):
    if not row.get("audio_id") or row.get("deleted_at"):
        return None
    # Both columns are nullable and ``== None`` would match a stored NULL: a missing value matches no row.
    in_chat = sa.null() if row["doc_id"] is None else _a.conversation_id == row["doc_id"]
    at_seq = sa.null() if row["seq"] is None else _a.seq == row["seq"]
    audio = get_store()._fetch_one(
        sa.select(tables.message_audio).where(_a.audio_id == row["audio_id"], in_chat, at_seq))
    return metadata(audio) if audio else None


def sweep_expired():
    cutoff = (datetime.now().astimezone() - timedelta(hours=24)).isoformat(timespec="seconds")
    store = get_store()
    for row in store._fetch_all(
            sa.select(tables.message_audio).where(_a.state == 'temp', _a.created_at < cutoff)):
        with store.transaction():
            if store._execute_affected(
                    sa.delete(tables.message_audio).where(_a.audio_id == row["audio_id"], _a.state == 'temp')) == 1:
                file_path(row)
                _discard(row)
