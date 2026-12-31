"""Flow-owned temporary images and atomic conversation links."""
from __future__ import annotations

import hashlib
import logging
import os
import re
import struct
import uuid
from datetime import datetime, timedelta
from urllib.parse import quote

import sqlalchemy as sa

from flowgate.workspace.document.workflow import process as process_service
from flowgate.workspace.project.repository import groups
from flowgate.infra.db import tables
from flowgate.infra.db.connection import after_commit, get_store, now_iso
from flowgate.workspace.conversation.media import folders
from flowgate.workspace.document.attachments.requests import service as attachments
from flowgate.workspace.document.attachments.locator import within_storage_jail
from flowgate.infra.storage import paths as storage_paths
from flowgate.infra.storage import records

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_DIMENSION = 1568
MAX_IMAGES_PER_MESSAGE = 5
MAX_WINDOW_IMAGES = 10
TEMP_RETENTION_HOURS = 24

_i = tables.message_images.c
_l = tables.message_image_links.c


class MessageImageError(attachments.RequestError):
    pass


def provider_accepts_images(provider_row) -> bool:
    """Every CLI is given the images: its command does not tell which program or model reads them."""
    return (provider_row.get("exec_type") == "cli"
            and (provider_row.get("exec_location") or "local") in {"local", "remote"})


def context(flow_id, user, write=False):
    group = groups.get_by_id(flow_id)
    if not group:
        raise MessageImageError(404, "message_image_flow_not_found")
    permission = "project.document.update" if write else "project.document.read"
    if not attachments.has_permission(user, permission, group["project_id"]):
        raise MessageImageError(403, "message_image_forbidden")
    if write and process_service.is_group_disposed(flow_id):
        raise MessageImageError(409, "message_image_flow_disposed")
    return group


def dimensions(data, media):
    """Read raster headers with bounded offsets; no image decoding dependency."""
    try:
        if media == "image/png":
            if len(data) < 33 or data[8:16] != b"\x00\x00\x00\x0dIHDR":
                raise ValueError()
            width, height = struct.unpack(">II", data[16:24])
        elif media == "image/gif":
            if len(data) < 13:
                raise ValueError()
            width, height = struct.unpack("<HH", data[6:10])
        elif media == "image/jpeg":
            offset = 2
            while offset < len(data):
                if data[offset] != 255:
                    raise ValueError()
                while offset < len(data) and data[offset] == 255:
                    offset += 1
                marker = data[offset]
                offset += 1
                if marker in (0xD9, 0xDA):
                    raise ValueError()
                if marker in (0x01, *range(0xD0, 0xD9)):
                    continue
                length = int.from_bytes(data[offset:offset + 2], "big")
                if length < 2 or offset + length > len(data):
                    raise ValueError()
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                              0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    if length < 8:
                        raise ValueError()
                    height, width = struct.unpack(">HH", data[offset + 3:offset + 7])
                    break
                offset += length
            else:
                raise ValueError()
        elif media == "image/webp":
            if len(data) < 20 or int.from_bytes(data[4:8], "little") + 8 != len(data):
                raise ValueError()
            kind = data[12:16]
            length = int.from_bytes(data[16:20], "little")
            chunk = data[20:20 + length]
            if len(chunk) != length:
                raise ValueError()
            if kind == b"VP8X" and length == 10:
                width = 1 + int.from_bytes(chunk[4:7], "little")
                height = 1 + int.from_bytes(chunk[7:10], "little")
            elif kind == b"VP8L" and length >= 5 and chunk[0] == 0x2f:
                bits = int.from_bytes(chunk[1:5], "little")
                width, height = (bits & 0x3fff) + 1, ((bits >> 14) & 0x3fff) + 1
            elif kind == b"VP8 " and length >= 10 and chunk[3:6] == b"\x9d\x01\x2a":
                width, height = struct.unpack("<HH", chunk[6:10])
                width, height = width & 0x3fff, height & 0x3fff
            else:
                raise ValueError()
        else:
            raise ValueError()
        if width <= 0 or height <= 0:
            raise ValueError()
        return width, height
    except (ValueError, IndexError, struct.error):
        raise MessageImageError(422, "message_image_invalid_dimensions") from None


def _locations(project_id, flow_id, image_id):
    if not re.fullmatch(r"img_[0-9a-f]{32}", image_id):
        raise MessageImageError(404, "message_image_not_found")
    root = storage_paths.get_storage_root(project_id)
    return root, folders.locations(root, folders.IMAGES, project_id, flow_id, image_id)


def _allowed(path, root, project_id):
    return within_storage_jail(path, project_id) and attachments._no_links(path, root)


def _path(project_id, flow_id, image_id):
    root, copies = _locations(project_id, flow_id, image_id)
    path = records.pick(*copies)
    if not _allowed(path, root, project_id):
        raise MessageImageError(403, "message_image_storage_outside_root")
    return path


def file_path(row):
    """The stored row must name one of the two places of this image."""
    _root, copies = _locations(row["project_id"], row["flow_id"], row["image_id"])
    if row["file_path"] not in {storage_paths.to_storage_relative(p, row["project_id"]) for p in copies}:
        raise MessageImageError(403, "message_image_storage_outside_root")
    return _path(row["project_id"], row["flow_id"], row["image_id"])


def _discard(row):
    root, copies = _locations(row["project_id"], row["flow_id"], row["image_id"])
    for path in reversed(copies):
        if _allowed(path, root, row["project_id"]):
            path.unlink(missing_ok=True)


def conversation_image_url(api_base, conversation_id, image_id):
    return (f"{api_base.rstrip('/')}/conversation/{quote(conversation_id, safe='')}/images/"
            f"{quote(image_id, safe='')}/content")


def metadata(row):
    from config import settings
    prefix = str(settings.CONTEXT or "").rstrip("/")
    return {**{key: row[key] for key in ("image_id", "media_type", "size", "width", "height")},
            "url": f"{prefix}/api/v1/flows/{quote(row['flow_id'], safe='')}/message-images/{row['image_id']}/content"}


def _flow_write(flow_id, body, before=None):
    return folders.flow_write(flow_id, body, gone=MessageImageError(404, "message_image_flow_not_found"),
                              busy=MessageImageError(409, "message_image_flow_busy"), before=before)


def upload(flow_id, part, user):
    group = context(flow_id, user, write=True)
    owner = attachments._user_id(user)
    if not owner:
        raise MessageImageError(403, "message_image_forbidden")
    data = part.file.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise MessageImageError(413, "message_image_too_large")
    media = attachments._image_type(data[:32])
    if media is None:
        raise MessageImageError(415, "message_image_unsupported_type")
    width, height = dimensions(data, media)
    if max(width, height) > MAX_IMAGE_DIMENSION:
        raise MessageImageError(422, "message_image_too_large_dimension")
    image_id = "img_" + uuid.uuid4().hex
    row = dict(image_id=image_id, flow_id=flow_id, project_id=group["project_id"],
               uploaded_by=owner, sha256=hashlib.sha256(data).hexdigest(), media_type=media,
               size=len(data), width=width, height=height,
               state="temp", created_at=now_iso(), linked_at=None)
    staged = folders.stage(group["project_id"], image_id, data,
                           MessageImageError(403, "message_image_storage_outside_root"))

    def place():
        context(flow_id, user, write=True)
        path = _path(group["project_id"], flow_id, image_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path = _path(group["project_id"], flow_id, image_id)
        row["file_path"] = storage_paths.to_storage_relative(path, group["project_id"])
        os.replace(staged, path)
        return lambda: path.unlink(missing_ok=True)

    def record():
        context(flow_id, user, write=True)
        get_store()._execute(sa.insert(tables.message_images).values(row))

    try:
        _flow_write(flow_id, record, before=place)
    finally:
        staged.unlink(missing_ok=True)
    return {"ok": True, "image": metadata(row)}


def content(flow_id, image_id, user):
    context(flow_id, user)
    row = get_store()._fetch_one(
        sa.select(tables.message_images).where(_i.flow_id == flow_id, _i.image_id == image_id))
    if not row:
        raise MessageImageError(404, "message_image_not_found")
    if row["state"] == "temp" and row["uploaded_by"] != attachments._user_id(user):
        raise MessageImageError(403, "message_image_forbidden")
    path = file_path(row)
    if not path.is_file():
        raise MessageImageError(404, "message_image_not_found")
    return row, path


def remove(flow_id, image_id, user):
    context(flow_id, user, write=True)
    store = get_store()

    def body():
        row = store._fetch_one(
            sa.select(tables.message_images).where(_i.flow_id == flow_id, _i.image_id == image_id))
        if not row or row["uploaded_by"] != attachments._user_id(user) or row["state"] != "temp":
            raise MessageImageError(403, "message_image_forbidden")
        file_path(row)
        if store._execute_affected(
                sa.delete(tables.message_images).where(_i.image_id == image_id, _i.state == 'temp')) != 1:
            raise MessageImageError(403, "message_image_forbidden")
        after_commit(lambda: _discard(row))      # a failed commit keeps the row and its file

    _flow_write(flow_id, body)
    return {"ok": True}


def validate_ids(images):
    ids = [] if images is None else images
    if (not isinstance(ids, list) or len(ids) > MAX_IMAGES_PER_MESSAGE
            or any(not isinstance(i, str) or not re.fullmatch(r"img_[0-9a-f]{32}", i) for i in ids)
            or len(set(ids)) != len(ids)):
        raise MessageImageError(422, "message_image_invalid_link")
    return ids


def link(doc, seq, user_id, images):
    """Caller owns the turn transaction. A CAS arbitrates against link/delete/sweep."""
    store = get_store()
    for position, image_id in enumerate(validate_ids(images)):
        changed = store._execute_affected(
            sa.update(tables.message_images)
            .where(_i.image_id == image_id, _i.flow_id == doc["group_id"], _i.project_id == doc["project_id"],
                   _i.uploaded_by == user_id, _i.state == 'temp')
            .values(state='linked', linked_at=now_iso()))
        if changed != 1:
            raise MessageImageError(422, "message_image_invalid_link")
        store._execute(sa.insert(tables.message_image_links).values(
            flow_id=doc["group_id"], conversation_id=doc["doc_id"], seq=seq, image_id=image_id, position=position))


def for_turn(conversation_id, seq):
    if not conversation_id:
        return []
    return [metadata(row) for row in get_store()._fetch_all(
        sa.select(tables.message_images).select_from(tables.message_image_links)
        .join(tables.message_images, _i.image_id == _l.image_id)
        .where(_l.conversation_id == conversation_id, _l.seq == seq).order_by(_l.position))]


def for_range(conversation_id, first_seq, last_seq):
    """Fetch a page's images once, including pages consisting only of text."""
    grouped = {}
    # ``>= None`` is an error in SQLAlchemy; in SQL it matches no row.
    from_first = sa.null() if first_seq is None else _l.seq >= first_seq
    to_last = sa.null() if last_seq is None else _l.seq <= last_seq
    rows = get_store()._fetch_all(
        sa.select(tables.message_images, _l.seq).select_from(tables.message_image_links)
        .join(tables.message_images, _i.image_id == _l.image_id)
        .where(_l.conversation_id == conversation_id, from_first, to_last)
        .order_by(_l.seq, _l.position))
    for row in rows:
        grouped.setdefault(int(row["seq"]), []).append(metadata(row))
    return grouped


def images_for_window(conversation_id, after_seq, limit=MAX_WINDOW_IMAGES, through_seq=None):
    limit = max(0, min(int(limit), MAX_WINDOW_IMAGES))
    # ``> None`` is an error in SQLAlchemy; in SQL it matches no row.
    window = [sa.null() if after_seq is None else _l.seq > after_seq]
    if through_seq is not None:
        window.append(_l.seq <= through_seq)
    rows = get_store()._fetch_all(
        sa.select(tables.message_images, _l.seq, _l.position).select_from(tables.message_image_links)
        .join(tables.message_images, _i.image_id == _l.image_id)
        .where(_l.conversation_id == conversation_id, *window)
        .order_by(_l.seq.desc(), _l.position.desc()).limit(limit))
    return [{**{key: row[key] for key in ("seq", "position", "image_id", "media_type")},
             "abs_path": str(file_path(row).resolve())} for row in reversed(rows)]


def linked_rows(conversation_id, image_ids):
    """``{image_id: row}`` of those images that a message of the conversation carries; no file is touched."""
    return {row["image_id"]: row for row in get_store()._fetch_all(
        sa.select(tables.message_images).select_from(tables.message_image_links)
        .join(tables.message_images, _i.image_id == _l.image_id)
        .where(_l.conversation_id == conversation_id, _i.image_id.in_(list(image_ids))))}


def sweep_expired(now=None):
    cutoff_at = (now or datetime.fromisoformat(now_iso())) - timedelta(hours=TEMP_RETENTION_HOURS)
    cutoff = cutoff_at.isoformat(timespec="seconds")
    folders.sweep_staged("img_", cutoff_at)
    store = get_store()
    rows = store._fetch_all(
        sa.select(tables.message_images).where(_i.state == 'temp', _i.created_at <= cutoff))
    removed = failed = 0
    logger = logging.getLogger(__name__)
    for row in rows:
        try:
            file_path(row)
            # A successful CAS prevents any later link from claiming this image; a row renamed meanwhile is left
            # to the next sweep.
            if folders.expire(row["flow_id"], lambda: store._execute_affected(
                    sa.delete(tables.message_images)
                    .where(_i.image_id == row["image_id"], _i.flow_id == row["flow_id"], _i.state == 'temp',
                           _i.created_at <= cutoff)), lambda: _discard(row)):
                removed += 1
        except Exception:
            failed += 1
            logger.exception("message image sweep failed image_id=%s", row["image_id"])
    if failed:
        logger.warning("message image sweep removed=%d failed=%d", removed, failed)
    return removed
