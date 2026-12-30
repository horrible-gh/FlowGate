"""Builders the workspace/conversation tests need beyond the shared seed: turns of either speaker, chat
tokens, legacy markdown, a failed migration, a disposed Flow, closed conversations, image and audio rows.

Every builder needs the ``store`` fixture (or ``client``, which includes it) to be active, and the
conversation tests run with their own storage folder.
"""
from __future__ import annotations

import hashlib
import io
import itertools
import struct
import uuid
from types import SimpleNamespace

_keys = itertools.count(1)


def next_key(prefix: str = "turn") -> str:
    """An idempotency key that satisfies the 8..200 character rule and is new on every call."""
    return f"{prefix}-key-{next(_keys):06d}"


def session_actor(user: dict, locale: str = "ko") -> dict:
    return {"kind": "session", "user_id": user["user_id"], "user_name": user["username"], "locale": locale}


# ── turns ────────────────────────────────────────────────────────────────────

def add_user_turn(conversation: dict, user: dict, body: str, *, key: str | None = None,
                  based_on_seq: int | None = None, locale: str = "ko", images: list[str] | None = None,
                  audio_id: str | None = None, texts: list[str] | None = None) -> dict:
    """Append a turn written by ``user`` through the shared append service; returns its result."""
    from flowgate.workspace.conversation.turns import turn

    return turn.append_turn(doc_id=conversation["doc_id"], actor=session_actor(user, locale), body_raw=body,
                            idempotency_key=key or next_key(), based_on_seq=based_on_seq, images=images,
                            audio_id=audio_id, texts=texts)


def chat_token(conversation: dict, user: dict, *, provider_id: str | None = None,
               ai_run_id: str | None = None) -> dict:
    """Issue the chat token an AI worker holds for ``conversation`` (read-only source access)."""
    from flowgate.account.identity.tokens import service

    return service.issue(project=conversation["project_id"], group_id=conversation["group_id"],
                         action_scope="chat", doc_ref=conversation["doc_id"], issued_to=user["user_id"],
                         provider_id=provider_id, ai_run_id=ai_run_id)


def add_ai_turn(conversation: dict, user: dict, body: str, *, provider_id: str | None = None,
                display_name: str | None = None, based_on_seq: int | None = None) -> dict:
    """Append a turn written by an AI worker: issues a chat token and uses it once, like a real reply.

    ``based_on_seq`` is the last message the AI had read (default: what the append service takes without one)."""
    from flowgate.account.identity.tokens import service
    from flowgate.workspace.conversation.turns import turn

    issued = chat_token(conversation, user, provider_id=provider_id)
    record = service.verify(issued["raw_token"])
    return turn.append_turn(doc_id=conversation["doc_id"], actor={"kind": "worker", "token": record},
                            body_raw=body, idempotency_key=issued["token_id"], display_name_hint=display_name,
                            based_on_seq=based_on_seq)


def edit_chat_token(conversation: dict, user: dict) -> dict:
    """A chat token like the one an edit-mode chat holds: it may change source (``source_access=read_write``)."""
    from flowgate.account.identity.repository import tokens as token_rows

    issued = chat_token(conversation, user)
    token_rows.set_source_access(issued["token_id"], "read_write")
    return issued


def consume_chat_token(conversation: dict, token: dict) -> None:
    """Mark ``token`` as used without registering a turn."""
    from flowgate.account.identity.tokens import service

    service.consume(token["token_id"], token["project"], conversation["doc_id"])


# ── document state ───────────────────────────────────────────────────────────

def write_legacy_markdown(conversation: dict, turns=()) -> str:
    """Replace the CH file with the pre-migration markdown: its own intro followed by ``turns``.

    ``turns`` are dicts with ``speaker`` (``user``/``ai``), ``ts``, ``body`` and optionally ``provider`` and
    ``locale``. Nothing is migrated until the conversation is read or appended to.
    """
    from pathlib import Path

    from flowgate.infra.storage import paths as storage_paths
    from flowgate.workspace.conversation.turns import wire_format
    from flowgate.workspace.document.core import service as documents

    doc = documents.get_document(conversation["doc_id"])
    stored = Path(doc["file_path"])
    path = stored if stored.is_absolute() else storage_paths.resolve_storage_path(
        doc["file_path"], doc.get("project_id"), branch=(doc.get("branch") or "main"))
    intro = wire_format.parse_conversation(path.read_text(encoding="utf-8"))["intro"]
    content = wire_format.serialize_conversation(list(turns), intro=intro)
    path.write_text(content, encoding="utf-8")
    return content


def mark_migration_failed(conversation: dict) -> None:
    """Put the conversation in the ``failed`` migration state: read-only, the file stays the record."""
    from flowgate.workspace.conversation.repository import conversation_turns as store

    owner = "seed-" + uuid.uuid4().hex
    if not store.acquire_migration_lock(conversation["doc_id"], owner):
        raise AssertionError("migration lock not acquired")
    store.mark_failed(conversation["doc_id"], owner, "seeded failure")


def close_conversation(conversation: dict) -> None:
    """Give the conversation a terminal status (``cancelled``): it takes no new turns."""
    from flowgate.workspace.document.repository import documents

    if not documents.update_document_status(conversation["doc_id"], "cancelled"):
        raise AssertionError("document status not changed")


def dispose_flow(flow: dict) -> None:
    """Dispose the Flow through the group discard service."""
    from flowgate.workspace.document.workflow import process

    result = process.dispose_group(flow["group_id"], "other")
    if result.get("status") == "error":
        raise AssertionError(f"dispose_group failed: {result}")


# ── images and audio ─────────────────────────────────────────────────────────

def png_bytes(width: int = 1, height: int = 1) -> bytes:
    """A PNG header the upload reads its size from (no pixel data is needed)."""
    return (b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", width, height)
            + b"\x08\x02\x00\x00\x00" + b"\x00\x00\x00\x00")


def gif_bytes(width: int = 1, height: int = 1) -> bytes:
    return b"GIF89a" + struct.pack("<HH", width, height) + b"\x00\x00\x00" + b";"


def jpeg_bytes(width: int = 1, height: int = 1) -> bytes:
    """SOI plus one baseline start-of-frame segment."""
    return (b"\xff\xd8" + b"\xff\xc0" + struct.pack(">H", 17) + b"\x08" + struct.pack(">HH", height, width)
            + b"\x03\x01\x22\x00\x02\x11\x01\x03\x11\x01")


def upload_image(conversation: dict, user: dict, data: bytes | None = None) -> dict:
    """Upload one temporary image of ``user`` to the Flow of ``conversation``; returns its metadata."""
    from flowgate.workspace.conversation.media import image

    part = SimpleNamespace(file=io.BytesIO(data or png_bytes()))
    return image.upload(conversation["group_id"], part, user)["image"]


def redirect_image_folder(image: dict, outside) -> None:
    """Turn the folder ``image`` is stored in into a link to ``outside``, a folder beyond the storage root.

    The image row stays as it was; every later path lookup for the Flow's images meets the link.
    """
    import shutil
    from pathlib import Path

    from flowgate.infra.db.connection import get_store
    from flowgate.workspace.conversation.media import image as stored_images

    row = get_store()._fetch_one("SELECT * FROM message_images WHERE image_id = ?", [image["image_id"]])
    folder = stored_images.file_path(row).parent
    target = Path(outside) / "images"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(folder), str(target))
    folder.symlink_to(target, target_is_directory=True)


def add_image_turn(conversation: dict, user: dict, *, body: str = "with image",
                   data: bytes | None = None) -> tuple[dict, dict]:
    """Upload an image and append a turn that links it; returns ``(image metadata, append result)``."""
    uploaded = upload_image(conversation, user, data)
    return uploaded, add_user_turn(conversation, user, body, images=[uploaded["image_id"]])


def upload_text(conversation: dict, user: dict, text: str) -> dict:
    """Upload one pasted text of ``user``, not sent yet, to the Flow of ``conversation``; returns its metadata."""
    from flowgate.workspace.conversation.media import text as stored_texts

    part = SimpleNamespace(file=io.BytesIO(text.encode("utf-8")))
    return stored_texts.upload(conversation["group_id"], part, user)["text"]


def add_text_turn(conversation: dict, user: dict, text: str, *, body: str = "") -> dict:
    """Append a turn that carries ``text`` as a file; returns the file's metadata."""
    uploaded = upload_text(conversation, user, text)
    add_user_turn(conversation, user, body, texts=[uploaded["text_id"]])
    return uploaded


def add_audio(conversation: dict, user: dict, *, transcript: str = "spoken words",
              data: bytes = b"test-encoded-m4a", created_at: str | None = None) -> dict:
    """A temporary audio message of ``user``, stored the way the upload route stores it; returns its metadata."""
    from flowgate.infra.db.connection import get_store, now_iso
    from flowgate.workspace.conversation.media import audio

    row = dict(audio_id="aud_" + uuid.uuid4().hex, flow_id=conversation["group_id"],
               project_id=conversation["project_id"], uploaded_by=user["user_id"],
               sha256=hashlib.sha256(data).hexdigest(), size=len(data), transcript=transcript,
               state="temp", created_at=created_at or now_iso(), conversation_id=None, seq=None)
    target = audio.file_path(row)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    columns = list(row)
    get_store()._execute("INSERT INTO message_audio (" + ", ".join(columns) + ") VALUES ("
                         + ", ".join("?" for _ in columns) + ")", list(row.values()))
    return audio.metadata(row)


def add_audio_turn(conversation: dict, user: dict, *, transcript: str = "spoken words",
                   data: bytes = b"test-encoded-m4a") -> tuple[dict, dict]:
    """Store an audio message and append the turn that links it; returns ``(audio metadata, append result)``."""
    stored = add_audio(conversation, user, transcript=transcript, data=data)
    return stored, add_user_turn(conversation, user, "", audio_id=stored["audio_id"])
