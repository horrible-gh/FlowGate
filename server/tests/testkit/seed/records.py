"""One record of each kind the server keeps under ``records/``, and the move back to the older place.

Needs ``store`` and ``storage_root``; the current directory should be the test's own folder, so that the default
storage root is not a real one.

    made = seed_records(flow, conversation, user)
    make_older(root)                 # as if every record had been written before ``records/``
"""
from __future__ import annotations

import shutil
from pathlib import Path

from testkit.seed import workspace_conversation, workspace_document_requests

JOURNAL_CARD = "card-1"
JOURNAL_COMMIT = "a" * 40
BLOB = b"reflected content\n"


def seed_records(flow: dict, conversation: dict, user: dict) -> dict:
    """An unsent image, text and audio, a pending attachment request, a reflected content and a journal entry."""
    from flowgate.delivery.report.reflection import store as reflections

    project_id = flow["project_id"]
    made = {
        "flow": flow, "user": user,
        "image": workspace_conversation.upload_image(conversation, user)["image_id"],
        "text": workspace_conversation.upload_text(conversation, user, "pasted\ntext")["text_id"],
        "audio": workspace_conversation.add_audio(conversation, user)["audio_id"],
        "request": workspace_document_requests.create_request(flow)["request_id"],
        "blob": reflections.put_blob(project_id, BLOB),
    }
    reflections.journal_unrecorded(
        project_id=project_id, group_id=flow["group_id"], node_key=JOURNAL_CARD, commit_sha=JOURNAL_COMMIT,
        commit_kind="work", doc_id=None, attempt_id=None, error_code="store_failed")
    return made


def chosen_paths(made: dict) -> dict:
    """The file the server chooses, and opens only afterwards, for each record a person opens."""
    from flowgate.workspace.conversation.media import audio, image, text
    from flowgate.workspace.document.attachments.requests import service

    flow_id, user = made["flow"]["group_id"], made["user"]
    return {
        "image": image.content(flow_id, made["image"], user)[1],
        "text": text.content(flow_id, made["text"], user),
        "audio": audio.content(flow_id, made["audio"], user),
        "request": service.staged_file(service.db.get(made["request"])),
    }


def read_records(made: dict) -> dict:
    """The bytes of every seeded record, read the way the server reads them."""
    from flowgate.delivery.report.reflection import store as reflections

    flow_id, project_id = made["flow"]["group_id"], made["flow"]["project_id"]
    return {
        **{name: path.read_bytes() for name, path in chosen_paths(made).items()},
        "blob": reflections.read_blob(project_id, made["blob"]),
        "journal": [entry["commit_sha"] for entry in
                    reflections.journal_entries(project_id, flow_id, JOURNAL_CARD)],
    }


def remove_records(made: dict) -> None:
    """Remove what a person can remove: the unsent image, text and audio, and the pending request (rejected)."""
    from flowgate.workspace.conversation.media import audio, image, text
    from flowgate.workspace.document.attachments.requests import service

    flow_id, user = made["flow"]["group_id"], made["user"]
    image.remove(flow_id, made["image"], user)
    text.remove(flow_id, made["text"], user)
    audio.remove(flow_id, made["audio"], user)
    service.decide(made["request"], user, {"decision": "reject"})


def files_under(folder: Path) -> dict:
    """``{relative path: bytes}`` of every file below ``folder``; links are not followed."""
    if not folder.is_dir():
        return {}
    return {path.relative_to(folder).as_posix(): path.read_bytes()
            for path in sorted(folder.rglob("*")) if path.is_file() and not path.is_symlink()}


def stored_paths() -> list:
    """Every stored path of the record tables."""
    from flowgate.infra.db.connection import get_store

    found = []
    for table, column in (("message_images", "file_path"), ("message_texts", "file_path"),
                          ("attachment_upload_requests", "staging_path"),
                          ("attachment_upload_requests", "backup_path")):
        rows = get_store()._fetch_all(f"SELECT {column} AS path FROM {table} WHERE {column} IS NOT NULL")
        found += sorted(row["path"] for row in rows)
    return found


def make_older(root: Path) -> None:
    """Move everything under ``root/records`` to the older place and point the stored paths there."""
    from flowgate.infra.db.connection import get_store

    for kind in list((root / "records").iterdir()):
        if kind.is_dir():
            (root / "work").mkdir(exist_ok=True)
            shutil.move(str(kind), str(root / "work" / f"_{kind.name}"))
    for table, column, kind in (("message_images", "file_path", "message_images"),
                                ("message_texts", "file_path", "message_texts"),
                                ("attachment_upload_requests", "staging_path", "attachment_requests"),
                                ("attachment_upload_requests", "backup_path", "attachment_requests")):
        get_store()._execute(
            f"UPDATE {table} SET {column} = REPLACE({column}, ?, ?) WHERE {column} IS NOT NULL",
            [f"records/{kind}/", f"work/_{kind}/"])
