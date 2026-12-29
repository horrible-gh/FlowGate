"""Flow attachment namespace; legacy document paths and references stay intact.

All mutations share the existing Flow/document guard. Rows retain their provenance;
the UI uses opaque keys so a display-name collision never targets another file.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import uuid
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

import sqlalchemy as sa

from flowgate.delivery.gate import run_folders
from flowgate.workspace.project.repository import groups
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.flow.graph.canvas.flow_guard import run_in_document_guard
from flowgate.workspace.document.attachments import service
from flowgate.workspace.document.attachments.requests import service as requests
from flowgate.workspace.document.attachments.constants import ATTACH_MAX_COUNT_PER_DOC
from flowgate.workspace.document.attachments import evidence_image, upload_limit
from flowgate.workspace.document.attachments.errors import AttachmentError
from flowgate.workspace.document.attachments.locator import resolve_attach_dir, resolve_registered_attachment, storage_relative
from flowgate.workspace.document.attachments.naming import sanitize_attachment_name, resolve_content_type, rfc5987_disposition
from flowgate.workspace.document.attachments.registry import registry_insert, registry_replace, registry_delete, registry_set_test_evidence
from flowgate.workspace.document.attachments.requests import settings as request_settings

EVIDENCE_LIMIT_KEY = "max_test_evidence_per_card"

_a = tables.attachments.c
_d = tables.documents.c
_g = tables.groups.c
_q = tables.attachment_upload_requests.c


def _in_flow(flow_id):
    # ``documents.group_id`` is nullable: a missing Flow matches no row, not the documents without a group.
    return sa.null() if flow_id is None else _d.group_id == flow_id


def context(flow_id, user, write=False):
    group = groups.get_by_id(flow_id)
    if not group:
        raise AttachmentError(404, "FLOW_NOT_FOUND", "Flow not found.")
    requests.require_permission(user, "project.document.update" if write else "project.document.read", group["project_id"])
    docs = get_store()._fetch_all(
        sa.select(tables.documents).where(_in_flow(flow_id), _d.project_id == group["project_id"])
        .order_by(_d.seq, _d.doc_id))
    # Only history left: its attachments stay readable, a new one has no document to go to.
    owner = requests.flow_document(docs) or (None if write else next(iter(docs), None))
    if owner is None:
        raise AttachmentError(409, "FLOW_DOCUMENT_MISSING", "The Flow has no document yet.")
    if write:
        requests._assert_flow_open(flow_id)
        requests._assert_doc_mutable(owner)
    return owner


def key(row):
    return base64.urlsafe_b64encode((row["doc_id"] + "\n" + row["filename"]).encode()).decode().rstrip("=")


def rows(flow_id):
    data = get_store()._fetch_all(
        sa.select(tables.attachments, _d.type_code.label("source_type"), _d.title.label("source_title"))
        .select_from(tables.attachments)
        .join(tables.documents, _d.doc_id == _a.doc_id).join(tables.groups, _g.group_id == _d.group_id)
        .where(_in_flow(flow_id), _d.project_id == _g.project_id)
        .order_by(_a.uploaded_at, _a.doc_id, _a.filename))
    data = [r for r in data if not r["filename"].startswith("__wp_pre_instruction__")]
    # Reserve real names first: a legacy duplicate must not steal an existing 'name (2)'.
    used = {r["filename"].casefold() for r in data}
    seen = set()
    for row in data:
        name = row["filename"]
        if name.casefold() in seen:
            name = unique_name(name, used)
        seen.add(row["filename"].casefold())
        used.add(name.casefold())
        row["display_name"] = name
        row["key"] = key(row)
    return data


def unique_name(name, used):
    stem, ext = os.path.splitext(name)
    candidate, n = name, 2
    while candidate.casefold() in used:
        candidate = f"{stem} ({n}){ext}"
        n += 1
    return candidate


def find(flow_id, attachment_key):
    row = next((r for r in rows(flow_id) if r["key"] == attachment_key), None)
    if row is None:
        raise AttachmentError(404, "ATTACHMENT_NOT_FOUND", "Attachment not found in this Flow.")
    return row


def pending_requests(flow_id, user):
    context(flow_id, user)
    data = get_store()._fetch_all(
        sa.select(tables.attachment_upload_requests)
        .where(_q.target_flow_id == flow_id, _q.status.in_(["pending", "approving"])).order_by(_q.created_at))
    return {"requests": [requests.public(r) for r in data]}


_ORIGIN_BY_TYPE = {"B": "bug", "R": "requirement", "CH": "chat"}


def approved_names(flow_id):
    """(doc_id, filename) of every file an AI request put into this Flow after a person approved it."""
    data = get_store()._fetch_all(
        sa.select(_q.final_doc_id, _q.final_filename)
        .where(sa.or_(_q.target_flow_id == flow_id, _q.group_id == flow_id),
               _q.status == "approved", _q.final_filename.is_not(None)))
    return {(r["final_doc_id"], r["final_filename"]) for r in data}


def origin(row, owner_doc_id, approved):
    """The source tag of the window: AI approval, a direct upload of this window (it stores in the
    Flow's own document), or the kind of document a legacy card/chat attachment lives on."""
    if (row["doc_id"], row["filename"]) in approved:
        return "ai"
    if row["doc_id"] == owner_doc_id:
        return "upload"
    return _ORIGIN_BY_TYPE.get(row.get("source_type") or "", "card")


def listing(flow_id, user):
    from flowgate.delivery.verify.runs.spec import load_result_meta
    owner = context(flow_id, user)
    approved = approved_names(flow_id)
    items = []
    for r in rows(flow_id):
        item = {**service._attachment_object(r), "key": r["key"], "display_name": r["display_name"],
                "source_type": r["source_type"], "source_title": r["source_title"],
                "origin": origin(r, owner["doc_id"], approved)}
        if r.get("test_evidence"):
            item.update(origin="test_evidence", test_evidence=load_result_meta(r["test_evidence"]))
        items.append(item)
    evidence = sum(1 for item in items if item["origin"] == "test_evidence")
    return {"flow_id": flow_id, "project_id": owner["project_id"], "attachments": items,
            "counts": {"attachments": len(items) - evidence, "attachments_limit": ATTACH_MAX_COUNT_PER_DOC,
                       "test_evidence": evidence}}


def download(flow_id, attachment_key, user):
    context(flow_id, user)
    row = find(flow_id, attachment_key)
    path, meta = service.resolve_download(row["doc_id"], row["filename"])
    meta["headers"]["Content-Disposition"] = rfc5987_disposition(row["display_name"])
    return path, meta


def upload(flow_id, part, user, conflict="ask", expected_sha=None, attachment_key=None, *, test_evidence=None):
    owner = context(flow_id, user, True)
    if conflict not in ("ask", "keep_both", "overwrite"):
        raise AttachmentError(422, "INVALID_REQUEST", "Unknown conflict choice.")
    scenario_evidence = test_evidence is not None and "scenario_id" in test_evidence
    if scenario_evidence:
        test_evidence = scenario_evidence_tag(flow_id, test_evidence)
        if conflict != "keep_both":
            raise AttachmentError(422, "INVALID_REQUEST", "Evidence files must preserve previous attempts.")
    elif test_evidence is not None:
        from flowgate.delivery.verify.runs.evidence import validate_tag
        test_evidence = validate_tag(flow_id, test_evidence)
        if conflict != "keep_both":
            raise AttachmentError(422, "INVALID_REQUEST", "Evidence files must preserve previous attempts.")
    name = sanitize_attachment_name(part.filename)
    if name.startswith("__wp_pre_instruction__"):
        raise AttachmentError(400, "INVALID_FILENAME", "Reserved filename.")
    limit_bytes = upload_limit.get_max_bytes()  # system setting attach_upload_max_mb, per call
    data = part.file.read(limit_bytes + 1)
    if len(data) > limit_bytes:
        raise AttachmentError(413, "ATTACHMENT_TOO_LARGE", "Attachment exceeds the upload limit.",
                              filename=name, limit_bytes=limit_bytes)
    if test_evidence is not None:
        name, data = evidence_image.convert(name, data)  # system setting test_image_format, per call
    placed = {}

    def commit():
        fresh = context(flow_id, user, True)
        current = rows(flow_id)
        same = next((r for r in current if r["display_name"].casefold() == name.casefold()), None)
        existing = find(flow_id, attachment_key) if attachment_key else same
        if conflict == "ask" and same:
            raise AttachmentError(409, "ATTACHMENT_NAME_CONFLICT", "A file with this name already exists.",
                                  key=same["key"], filename=same["display_name"], content_sha256=same["content_sha256"])
        if conflict == "overwrite":
            if not existing or not expected_sha or existing["content_sha256"] != expected_sha:
                raise AttachmentError(409, "ATTACHMENT_CHANGED", "The file changed. Check it again.")
            doc = service.load_document(existing["doc_id"])
            requests._assert_doc_mutable(doc)
            _, dest = resolve_registered_attachment(doc, existing["filename"])
            if hashlib.sha256(dest.read_bytes()).hexdigest() != expected_sha:
                raise AttachmentError(409, "ATTACHMENT_CHANGED", "The file changed. Check it again.")
            backup = dest.parent / ".history" / (uuid.uuid4().hex + "-" + dest.name)
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(dest, backup)
            placed.update(backup=backup, dest=dest)
            final_name = existing["filename"]
        else:
            # The images this one replaces leave right after it is stored: they take no place under the limit.
            replaced = replaced_images(current, test_evidence, name) if test_evidence is not None else []
            if scenario_evidence:
                scenario_evidence_limit(fresh, [r for r in current if r not in replaced], test_evidence)
            elif test_evidence is not None:
                reused = evidence_reuse_or_limit(flow_id, fresh, current, test_evidence, data, len(replaced))
                if reused:
                    return reused
            elif sum(1 for r in current if not r.get("test_evidence")) >= ATTACH_MAX_COUNT_PER_DOC:
                raise AttachmentError(409, "ATTACHMENT_LIMIT_REACHED", "The Flow attachment limit was reached.",
                                      reason="flow_limit", limit=ATTACH_MAX_COUNT_PER_DOC)
            doc = fresh
            room = resolve_attach_dir(doc)
            room.mkdir(parents=True, exist_ok=True)
            used = {r["display_name"].casefold() for r in current} | {p.name.casefold() for p in room.iterdir()}
            final_name = unique_name(name, used)
            dest = room / final_name
            # Reserve before writing; never overwrite an unregistered file.
            fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
            placed.update(dest=dest, created=True)
        temp = dest.parent / (".flow-upload-" + uuid.uuid4().hex)
        placed["temp"] = temp
        with temp.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, dest)
        values = dict(doc_id=doc["doc_id"], filename=final_name, original_filename=part.filename,
                      size=len(data), content_type=resolve_content_type(name), content_sha256=hashlib.sha256(data).hexdigest(),
                      uploaded_by=user.get("user_id"), uploaded_at=service._now_rfc3339())
        if conflict == "overwrite":
            if registry_replace(**values, expected_sha256=expected_sha) != 1:
                raise AttachmentError(409, "ATTACHMENT_CHANGED", "The file changed. Check it again.")
        else:
            with get_store().transaction():
                registry_insert(**values, file_path=storage_relative(dest, doc["project_id"]),
                                test_evidence=json.dumps(test_evidence) if test_evidence is not None else None)
        saved_key = key(values)
        return {"flow_id": flow_id, "filename": final_name, "key": saved_key,
                "link": "fg-attachment:" + saved_key, "test_evidence": test_evidence}

    try:
        result = run_in_document_guard(owner["doc_id"], commit)
    except BaseException:
        if placed.get("backup"):
            os.replace(placed["backup"], placed["dest"])
        elif placed.get("created"):
            placed["dest"].unlink(missing_ok=True)
        if placed.get("temp"):
            placed["temp"].unlink(missing_ok=True)
        raise
    if test_evidence is not None:
        drop_replaced_images(flow_id, owner, test_evidence, name)
    emit(owner)
    return result


def replaced_images(current, tag, name):
    """The evidence images a new evidence image ``name`` tagged ``tag`` replaces: those of earlier runs of the same
    case (a TS: of its earlier attempts). Images of the same run, other cases' files and text files stay."""
    if not evidence_image.is_image(name):
        return []
    from flowgate.delivery.verify.repository import scenario_store
    from flowgate.delivery.verify.runs import spec
    images = [(r, spec.load_result_meta(r["test_evidence"])) for r in current
              if r.get("test_evidence") and evidence_image.is_image(r["filename"])]
    if "scenario_id" in tag:
        runs = [run["exec_id"] for run in scenario_store.list_runs(tag["case_id"])]  # oldest first
        earlier = set(runs[:runs.index(tag["exec_id"])]) if tag["exec_id"] in runs else set()
        return [r for r, old in images if old.get("exec_id") in earlier]
    return [r for r, old in images
            if old.get("ts_doc_id") == tag["ts_doc_id"]
            and spec.case_id_key(old.get("case_id") or "") == spec.case_id_key(tag["case_id"])
            and int(old.get("attempt") or 1) < int(tag["attempt"] or 1)]


def drop_replaced_images(flow_id, owner, tag, name):
    """Deletes the images the stored evidence image replaces, for good: no copy goes to ``.history``. The new image is
    already kept, so a failure here is logged and never fails the upload."""
    import logging
    logger = logging.getLogger(__name__)
    dropped = []

    def commit():
        for row in replaced_images(rows(flow_id), tag, name):
            _, path = resolve_registered_attachment(service.load_document(row["doc_id"]), row["filename"],
                                                    require_file=False)
            registry_delete(row["doc_id"], row["filename"])
            dropped.append((row, path))

    try:
        run_in_document_guard(owner["doc_id"], commit)
    except Exception:  # noqa: BLE001 -- rolled back: the earlier images stay, rows and files
        logger.warning("earlier test evidence images not deleted: %s", flow_id, exc_info=True)
        return
    for row, path in dropped:
        try:
            scenario_evidence_removed(row["test_evidence"], row.get("id"))
            path.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001 -- the other images are still deleted
            logger.warning("earlier test evidence image not fully deleted: %s", path, exc_info=True)


SCENARIO_TAG_KEYS = ("scenario_id", "case_id", "exec_id", "kind")


def scenario_evidence_tag(flow_id, raw):
    """The tag of a test card scenario's evidence file: its scenario, case, run and kind. The scenario service
    decides who may upload; here the run must be a run of that case in a scenario of this Flow."""
    from flowgate.delivery.verify.repository import scenario_store
    tag = {key: raw.get(key) for key in SCENARIO_TAG_KEYS}
    if not all(isinstance(value, str) and value for value in tag.values()):
        raise AttachmentError(422, "invalid_evidence_tag", "Evidence must name its scenario, case, run and kind.")
    scenario = scenario_store.get_scenario(tag["scenario_id"])
    run = scenario_store.get_run(tag["exec_id"])
    if (not scenario or scenario.get("flow_id") != flow_id or not run or run["case_id"] != tag["case_id"]
            or run["scenario_id"] != tag["scenario_id"]):
        raise AttachmentError(422, "invalid_evidence_tag", "Evidence must belong to a run of a scenario in this Flow.")
    return tag


def scenario_evidence_limit(doc, current, tag):
    """A scenario keeps at most the card's evidence limit of files (the same setting a TS has). The refusal says how
    many files are of earlier runs of their case (``removable``)."""
    from flowgate.delivery.verify.runs import spec
    tags = [spec.load_result_meta(r["test_evidence"]) for r in current if r.get("test_evidence")]
    mine = [old for old in tags if old.get("scenario_id") == tag["scenario_id"]]
    limit = int(request_settings.effective(doc["project_id"])[EVIDENCE_LIMIT_KEY])
    if len(mine) < limit:
        return
    from flowgate.delivery.verify.repository import scenario_store
    latest = {run["case_id"]: run["exec_id"] for run in scenario_store.list_scenario_runs(tag["scenario_id"])
              if run["state"] != "cancelled"}  # oldest first: the last one of a case stays
    removable = sum(1 for old in mine if old.get("exec_id") != latest.get(old.get("case_id")))
    raise AttachmentError(
        409, "ATTACHMENT_LIMIT_REACHED",
        f"The test evidence limit of this card was reached: {len(mine)} files, {removable} of them from earlier runs. "
        "Sending the file again does not help: a person deletes files of earlier runs (a chat may ask with "
        f"POST /evidence-delete-requests) or raises the setting {EVIDENCE_LIMIT_KEY}.",
        reason="evidence_limit", limit=limit, scenario_id=tag["scenario_id"], removable=removable)


def evidence_reuse_or_limit(flow_id, doc, current, tag, data, leaving=0):
    """The same file already kept for this TS, case and kind is reused for this attempt; else the TS limit applies.
    ``leaving``: how many of the TS's files the new one replaces (``replaced_images``)."""
    from flowgate.delivery.verify.runs import spec
    mine = [(r, spec.load_result_meta(r.get("test_evidence"))) for r in current if r.get("test_evidence")]
    mine = [(r, old) for r, old in mine if old.get("ts_doc_id") == tag["ts_doc_id"]]
    sha = hashlib.sha256(data).hexdigest()
    for row, old in mine:
        if (row["content_sha256"] == sha and old.get("kind") == tag["kind"]
                and spec.case_id_key(old.get("case_id") or "") == spec.case_id_key(tag["case_id"])):
            new_tag = {**old, "attempt": tag["attempt"]}
            # The report of the run that reuses the file lists it as that run's file (``card_changes.current_files``).
            registry_set_test_evidence(row["doc_id"], row["filename"], json.dumps(new_tag), service._now_rfc3339())
            return {"flow_id": flow_id, "filename": row["filename"], "key": row["key"],
                    "link": "fg-attachment:" + row["key"], "test_evidence": new_tag, "reused": True}
    limit = int(request_settings.effective(doc["project_id"])[EVIDENCE_LIMIT_KEY])
    if len(mine) - leaving >= limit:
        from flowgate.delivery.verify.runs.evidence import ReportUnreadable, report_files
        try:
            report = report_files(service.load_document(tag["ts_doc_id"]), strict=True)
        except ReportUnreadable:
            removable = None  # the report's files are not known: no count is given
        else:
            used = report["keys"] if report else set()
            removable = sum(1 for r, _ in mine if r["key"] not in used)
        raise AttachmentError(409, "ATTACHMENT_LIMIT_REACHED", "The test evidence limit of this card was reached.",
                              reason="evidence_limit", limit=limit, ts_doc_id=tag["ts_doc_id"], removable=removable)
    return None


def remove(flow_id, attachment_key, user, expected_sha):
    owner = context(flow_id, user, True)
    placed, removed = {}, {}
    def commit():
        context(flow_id, user, True)
        row = find(flow_id, attachment_key)
        if not expected_sha or row["content_sha256"] != expected_sha:
            raise AttachmentError(409, "ATTACHMENT_CHANGED", "The file changed. Check it again.")
        removed.update(test_evidence=row.get("test_evidence"), attachment_id=row.get("id"), filename=row["filename"])
        doc = service.load_document(row["doc_id"])
        _, path = resolve_registered_attachment(doc, row["filename"], require_file=False)
        if path.exists():
            backup = path.parent / ".history" / (uuid.uuid4().hex + "-" + path.name)
            backup.parent.mkdir(parents=True, exist_ok=True)
            os.replace(path, backup)
            placed.update(path=path, backup=backup)
        registry_delete(row["doc_id"], row["filename"])
        return {"flow_id": flow_id, "key": attachment_key, "deleted": True}
    try:
        result = run_in_document_guard(owner["doc_id"], commit)
    except BaseException:
        if placed:
            os.replace(placed["backup"], placed["path"])
        raise
    if placed and removed.get("test_evidence") and evidence_image.is_image(removed["filename"]):
        try:
            placed["backup"].unlink(missing_ok=True)  # a deleted test image is not kept in .history
        except OSError:
            import logging
            logging.getLogger(__name__).warning("deleted test image left in .history: %s", placed["backup"])
    emit(owner)
    if removed.get("test_evidence"):
        scenario_evidence_removed(removed["test_evidence"], removed.get("attachment_id"))
        # A test evidence file is gone, so its TS report md is rebuilt as after an evidence upload.
        from flowgate.delivery.verify.runs.evidence import evidence_removed
        evidence_removed(removed["test_evidence"])
    return result


def scenario_evidence_removed(raw_tag, attachment_id):
    """A test scenario evidence file is gone (deleted here directly, or by an approved delete request): its evidence
    rows become ``deleted`` and the scenario's change number goes up. The run and the rows stay."""
    from flowgate.delivery.verify.repository import scenario_store
    from flowgate.delivery.verify.runs import spec
    tag = spec.load_result_meta(raw_tag)
    if not tag.get("scenario_id") or attachment_id is None:
        return
    if scenario_store.set_attachment_evidence_state(attachment_id, ("active", "delete_requested"), "deleted"):
        scenario_store.bump_change_seq(tag["scenario_id"])


def archive(flow_id, keys, user):
    owner = context(flow_id, user)
    known = {r["key"]: r for r in rows(flow_id)}
    evidence = sum(1 for k in keys if (known.get(k) or {}).get("test_evidence"))
    if len(keys) - evidence > ATTACH_MAX_COUNT_PER_DOC or evidence > request_settings._INT_LIMITS[EVIDENCE_LIMIT_KEY][2]:
        raise AttachmentError(422, "INVALID_REQUEST", "Too many files.")
    output = run_folders.Spool(run_folders.tmp_root(owner["project_id"], owner["group_id"]), "zip", 8 * 1024 * 1024)
    try:
        with ZipFile(output, "w", ZIP_DEFLATED) as zip_file:
            for attachment_key in dict.fromkeys(keys):
                row = known.get(attachment_key)
                if row is None:
                    raise AttachmentError(404, "ATTACHMENT_NOT_FOUND", "Attachment not found in this Flow.")
                path, _ = service.resolve_download(row["doc_id"], row["filename"])
                zip_file.write(path, arcname=row["display_name"])
        output.seek(0)
        return output
    except BaseException:
        output.close()
        raise


def emit(owner):
    from flowgate.delivery.gate.merge import review as git_service
    # Same event envelope as AI approvals; a committed file never becomes a failure
    # merely because its refresh notification could not be delivered.
    try:
        git_service._emit("flow_attachments_updated", owner["project_id"], owner["group_id"],
                          {"flow_id": owner["group_id"], "group_id": owner["group_id"]})
    except Exception:
        import logging
        logging.getLogger(__name__).warning("Attachment refresh notification failed", exc_info=True)
