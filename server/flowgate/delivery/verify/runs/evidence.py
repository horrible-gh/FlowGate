"""Case evidence stored in the existing Flow attachment registry."""
from __future__ import annotations
import io
import json
import threading
from pathlib import Path
from urllib.parse import quote
from starlette.datastructures import UploadFile
from fastapi import HTTPException
from flowgate.workspace.document.repository import documents
from flowgate.delivery.report.self_check.executor import OUTPUT_BYTES
from flowgate.delivery.verify.repository import ts_runs as test_runs
from flowgate.delivery.verify.runs import spec as spec
from flowgate.shared import locale as request_locale
from flowgate.workspace.document.attachments import flow
from flowgate.workspace.document.attachments import service
from flowgate.workspace.document.attachments.errors import AttachmentError


def validate_tag(flow_id, raw):
    try:
        tag = spec.normalize_evidence_tag(raw)
    except spec.SpecResultError as exc:
        raise AttachmentError(422, exc.code, exc.detail) from exc
    ts_id = raw.get("ts_doc_id")
    doc = documents.get_by_id(ts_id) if ts_id else None
    if not doc or doc.get("group_id") != flow_id or doc.get("type_code") != "TS":
        raise AttachmentError(422, "invalid_evidence_tag", "Evidence must belong to a TS in this Flow.")
    from flowgate.delivery.verify.runs.service import load_spec_ts
    _, parsed = load_spec_ts(ts_id)
    if not any(spec.case_id_key(c["case_id"]) == spec.case_id_key(tag["case_id"]) for c in parsed["cases"]):
        raise AttachmentError(404, "case_not_found", "Case not found.")
    return {**tag, "ts_doc_id": ts_id}


def tagged(doc):
    out = []
    for row in flow.rows(doc["group_id"]):
        tag = spec.load_result_meta(row.get("test_evidence"))
        if tag.get("ts_doc_id") == doc["doc_id"]:
            out.append({**row, "test_evidence": tag})
    return out


def executions(doc_id, case_id):
    key = spec.case_id_key(case_id)
    out = []
    for run in reversed(test_runs.list_by_doc(doc_id)):
        meta = spec.load_result_meta(run.get("result_meta"))
        if meta.get("run_kind") == "spec_execution" and key in {
            spec.case_id_key(cid) for cid in meta.get("selected_case_ids", [])
        }:
            out.append(run)
    return out


def attempt_for(doc_id, case_id, run_id=None):
    runs = executions(doc_id, case_id)
    if run_id:
        for index, run in enumerate(runs, 1):
            if run["run_id"] == run_id:
                return index
        raise HTTPException(409, detail={"error": "execution_not_found"})
    if runs:
        return len(runs)
    # Manual checks are retried by resetting a recorded result to NOT_RUN.
    # Carried/missing rows and repeated resets must not manufacture attempts.
    attempt, recorded = 1, False
    for run in reversed(test_runs.list_by_doc(doc_id)):
        if spec.load_result_meta(run.get("result_meta")).get("run_kind") == "initialization":
            continue
        for row in test_runs.list_cases(run["run_id"]):
            if spec.case_id_key(row.get("case_no") or "") != spec.case_id_key(case_id):
                continue
            meta = spec.load_result_meta(row.get("case_meta"))
            if meta.get("result_origin") == "missing" or meta.get("carried_from_run_id"):
                continue
            status = row.get("case_status")
            if status == "NOT_RUN":
                if recorded:
                    attempt += 1
                recorded = False
            elif status in ("PASS", "FAIL", "BLOCKED"):
                recorded = True
    return attempt


def pass_reason(doc, case, evidence=None, run_id=None):
    if spec.case_check(case)[0] != "code":
        return None
    cid = case["case_id"]
    runs = executions(doc["doc_id"], cid)
    if (not runs or (run_id and runs[-1]["run_id"] != run_id)
            or int(runs[-1].get("revision_no") or 0) != int(doc.get("revision_no") or 0)):
        return "exit_zero_required"
    rows = test_runs.list_cases(runs[-1]["run_id"])
    observation = next((r for r in rows if spec.case_id_key(r.get("case_no") or "") == spec.case_id_key(cid)), {})
    if observation.get("exit_code") != 0:
        return "exit_zero_required"
    current = attempt_for(doc["doc_id"], cid)
    for row in evidence if evidence is not None else tagged(doc):
        tag = row["test_evidence"]
        if (spec.case_id_key(tag["case_id"]) == spec.case_id_key(cid)
                and tag["kind"] == "output" and tag["attempt"] == current):
            return None
    return "output_evidence_required"


def validate_passes(doc, cases, results, run_id=None):
    by_id = {spec.case_id_key(c["case_id"]): c for c in cases}
    evidence = None
    for result in results:
        if result.get("status") != "PASS":
            continue
        case = by_id.get(spec.case_id_key(result.get("case_id") or ""))
        if not case:
            continue
        if spec.case_check(case)[0] == "code" and evidence is None:
            evidence = tagged(doc)
        reason = pass_reason(doc, case, evidence, run_id)
        if reason:
            raise HTTPException(422, detail={"error": reason, "case_id": case["case_id"]})


class ReportUnreadable(Exception):
    """The files the scenario's report lists could not be read."""


def report_files(doc, strict=False):
    """the result record the scenario's report shows and the keys of the evidence files that report lists (the
    same projection the report is written from, ``card_changes.current_rows``). None when no result is recorded yet
    (no report lists a file) or the projection cannot be read: the listing then says nothing about the report. With
    ``strict`` an unreadable projection raises ``ReportUnreadable``: a delete or a removable count must not take it
    for a report without files."""
    try:
        latest = test_runs.latest_spec_run(doc["doc_id"])
        if not latest:
            return None
        from flowgate.delivery.verify.runs.card_changes import current_rows
        rows = current_rows(doc, latest, test_runs.list_cases(latest["run_id"]))
    except Exception:  # noqa: BLE001 -- the files are still listed, without the report's mark
        import logging
        logging.getLogger(__name__).warning("report files not read doc=%s", doc.get("doc_id"), exc_info=True)
        if strict:
            raise ReportUnreadable(doc.get("doc_id"))
        return None
    prefix = "fg-attachment:"
    keys = {str(item.get("value"))[len(prefix):] for row in rows for item in (row.get("evidence") or [])
            if str(item.get("value") or "").startswith(prefix)}
    return {"run_id": latest["run_id"], "keys": keys}


_EARLIER_NOTE = ("`attachments` holds the files the test report lists (result record {run_id}). `earlier_attachments` "
                 "holds files of earlier runs of the same scenario, kept as history only: they are not evidence of "
                 "this report and are not compared with it.")


def listing(doc, case_id=None, kind=None, review=False):
    """The evidence files of a scenario. Every file says whether the report lists it (``in_report``). A report's
    reviewer (``review``) gets the report's files as ``attachments`` and the files of earlier runs apart, as
    ``earlier_attachments``: a run that uploads nothing left yesterday's files as the newest of one flat list, and the
    reviewer compared them with the report (another working directory, other durations) and rejected it."""
    rows = tagged(doc)
    if kind is not None and kind not in ("input", "log", "output"):
        raise HTTPException(422, detail={"error": "invalid_evidence_kind"})
    report = report_files(doc)
    items = []
    for row in rows:
        tag = row["test_evidence"]
        if case_id and spec.case_id_key(case_id) != spec.case_id_key(tag["case_id"]):
            continue
        if kind and kind != tag["kind"]:
            continue
        base = f"/api/v1/documents/{quote(doc['doc_id'], safe='')}/test-spec/evidence/{quote(row['key'], safe='')}"
        items.append({"key": row["key"], "filename": row["display_name"], "size": row["size"],
                      "content_type": row["content_type"], "test_evidence": tag,
                      "download_url": base + "/download", "preview_url": base + "/preview",
                      "link": f"fg-attachment:{row['key']}"})
        if report is not None:
            items[-1]["in_report"] = row["key"] in report["keys"]
    from flowgate.delivery.verify.runs.service import load_spec_ts
    _, parsed = load_spec_ts(doc["doc_id"])
    cases = [c for c in parsed["cases"] if not case_id or spec.case_id_key(c["case_id"]) == spec.case_id_key(case_id)]
    out = {"ok": True, "attachments": items, "cases": {
        c["case_id"]: {"attempt": attempt_for(doc["doc_id"], c["case_id"]),
                       "pass_reason": pass_reason(doc, c, rows)} for c in cases}}
    if report is not None:
        out["report_run_id"] = report["run_id"]
        if review:
            out["attachments"] = [item for item in items if item["in_report"]]
            out["earlier_attachments"] = [item for item in items if not item["in_report"]]
            out["note"] = _EARLIER_NOTE.format(run_id=report["run_id"])
    return out


def upload(doc, case_id, kind, part, user, attempt=None):
    from flowgate.delivery.verify.runs.service import _admission_lock
    with _admission_lock:
        current = attempt_for(doc["doc_id"], case_id)
        if attempt is not None and attempt != current:
            raise HTTPException(409, detail={"error": "evidence_attempt_changed"})
        result = flow.upload(doc["group_id"], part, user, "keep_both", test_evidence={
            "ts_doc_id": doc["doc_id"], "case_id": case_id, "kind": kind, "attempt": current})
        from flowgate.delivery.verify.runs.card_changes import regenerate
        regenerate(doc)
        return result


_removal = threading.local()  # rebuilt: the last evidence_removed of this thread rebuilt the report (False: failed)


def rebuild_report(doc):
    """Rebuild the scenario's report md; False (logged) when the rebuild failed."""
    from flowgate.delivery.verify.runs.card_changes import regenerate
    try:
        regenerate(doc)
        return True
    except Exception:  # noqa: BLE001 - the caller decides what a failed rebuild means
        import logging
        logging.getLogger(__name__).exception("test evidence report rebuild failed after delete: %s", doc["doc_id"])
        return False


def evidence_removed(raw_tag):
    """A tagged evidence file was deleted through the Flow attachment delete: the report md is rebuilt as on upload.

    The file is already gone when this runs, so a failed rebuild is logged instead of failing the delete; the next
    result, evidence or case change rebuilds the report again. The outcome is kept for this thread
    (``remove_approved`` reads it).
    """
    tag = spec.load_result_meta(raw_tag)
    doc = documents.get_by_id(tag["ts_doc_id"]) if tag.get("ts_doc_id") else None
    if not doc or doc.get("type_code") != "TS":
        return
    _removal.rebuilt = rebuild_report(doc)


def remove(doc, key, user, expected_sha=None):
    """Deletes one evidence file of this TS as the Flow attachment delete does; a file the report lists stays.
    ``expected_sha``: only the file with those bytes -- another file now under the key (the named one was deleted and
    a file of the same name uploaded) is refused as ``evidence_not_found``, and bytes that change under the delete
    as ``ATTACHMENT_CHANGED``."""
    from flowgate.delivery.verify.runs.service import _admission_lock
    with _admission_lock:
        row = file_row(doc, key)
        if expected_sha is not None and row.get("content_sha256") != expected_sha:
            raise HTTPException(404, detail={"error": "evidence_not_found"})
        try:
            report = report_files(doc, strict=True)
        except ReportUnreadable:
            raise HTTPException(409, detail={"error": "evidence_report_unreadable"})
        if report is not None and key in report["keys"]:
            raise HTTPException(409, detail={"error": "evidence_in_report"})
        return flow.remove(doc["group_id"], key, user, expected_sha or row["content_sha256"])


def remove_approved(doc, key, user, expected_sha):
    """``remove`` of the file with ``expected_sha`` for an approved delete request. True when the report was rebuilt
    after the delete, False when that rebuild failed (the file is gone either way)."""
    _removal.rebuilt = None
    try:
        remove(doc, key, user, expected_sha)
        return _removal.rebuilt is not False
    finally:
        _removal.rebuilt = None


def flow_file(flow_id, key):
    """The Flow attachment row under ``key`` now (None: gone, or no Flow)."""
    if not flow_id or not key:
        return None
    try:
        return flow.find(flow_id, key)
    except AttachmentError:
        return None


def scenario_tagged(doc):
    """The evidence files of the test scenario whose anchor document is ``doc`` (tagged with its ``scenario_id``)."""
    from flowgate.delivery.verify.repository import scenario_store
    scenario = scenario_store.get_scenario_by_anchor(doc["doc_id"])
    if scenario is None:
        return []
    out = []
    for row in flow.rows(doc["group_id"]):
        tag = spec.load_result_meta(row.get("test_evidence"))
        if tag.get("scenario_id") == scenario["scenario_id"]:
            out.append({**row, "test_evidence": tag})
    return out


def file_row(doc, key):
    """One evidence file of this TS, or of the test scenario it anchors."""
    row = next((r for r in tagged(doc) if r["key"] == key), None)
    if row is None:
        row = next((r for r in scenario_tagged(doc) if r["key"] == key), None)
    if row is None:
        raise HTTPException(404, detail={"error": "evidence_not_found"})
    return row


def scenario(ts_id):
    """The TS document ``ts_id``, None when there is no such TS."""
    doc = documents.get_by_id(ts_id) if ts_id else None
    return doc if doc and doc.get("type_code") == "TS" else None


def download(doc, key):
    """(path, response meta) of one evidence file of this TS, as the attachment download serves it."""
    row = file_row(doc, key)
    return service.resolve_download(row["doc_id"], row["filename"])


def preview(doc, key):
    row = file_row(doc, key)
    path, _ = service.resolve_download(row["doc_id"], row["filename"])
    return preview_file(path, row["filename"])


def preview_file(path, filename):
    """The preview of one evidence file: the first lines of a text file, an image (inline up to 2 MB, else a
    download), or a file to download."""
    suffix = Path(filename).suffix.lower()
    if suffix in (".csv", ".json", ".txt", ".log"):
        with path.open("rb") as stream:
            content = stream.read(8192).decode("utf-8", errors="replace")
        return {"kind": "text", "text": "\n".join(content.splitlines()[:12])}
    if suffix in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
        with path.open("rb") as stream:
            data = stream.read(2 * 1024 * 1024 + 1)
        if len(data) <= 2 * 1024 * 1024:
            import base64
            media = {".jpg": "image/jpeg", ".jpeg": "image/jpeg"}.get(suffix, "image/" + suffix[1:])
            return {"kind": "image", "src": "data:" + media + ";base64," + base64.b64encode(data).decode()}
        return {"kind": "image", "download": True}
    return {"kind": "file"}


OUTPUT_LINES = 200


def output_bytes(output: bytes) -> bytes:
    """what a code case's output file holds -- the bytes the command wrote, cut to their last
    ``OUTPUT_LINES`` lines when longer (``bytes.splitlines``: ``\\n``, ``\\r\\n``, ``\\r``) and to
    the last ``OUTPUT_BYTES`` bytes of those (``executor.OUTPUT_BYTES``; the first line kept may then start
    mid-line); the bytes kept are not changed or decoded (no strip, no added newline). Empty when the command
    printed nothing (the caller then writes the summary)."""
    lines = bytes(output or b"").splitlines(keepends=True)
    return b"".join(lines[-OUTPUT_LINES:])[-OUTPUT_BYTES:]


def record_execution(doc, run, case_id, exit_code, duration_ms, stderr, output_raw=None):
    """``duration_ms`` is the command's execution time: the case row the report reads and the
    summary file below carry this one value. ``stderr`` is the run's output tail (stderr, else stdout).
    ``output_raw`` is the same output as the bytes written (a code case: the queue worker's
    ``executor.OutputLines``) and fills the output file byte for byte. Without it -- a pytest case, whose
    existing evidence is left unchanged, or a run that kept no bytes -- the output file is the text tail as
    before (its last 200 lines, stripped, one newline)."""
    rows = test_runs.list_cases(run["run_id"])
    row = next((r for r in rows if spec.case_id_key(r.get("case_no") or "") == spec.case_id_key(case_id)), None)
    if row is None:
        raise HTTPException(409, detail={"error": "execution_case_not_found"})
    test_runs.update_case_observation(case_id=row["id"], exit_code=exit_code,
                                    duration_ms=duration_ms, output_tail=stderr[-4000:])
    locale = request_locale.normalize(run.get("locale"))
    words = {"ko": ("정상 종료", "에러 종료", "종료 코드", "걸린 시간"),
             "ja": ("正常終了", "エラー終了", "終了コード", "所要時間"),
             "en": ("Normal exit", "Error exit", "Exit code", "Duration")}.get(locale)
    words = words or ("Normal exit", "Error exit", "Exit code", "Duration")
    summary = f"{'✓ ' + words[0] if exit_code == 0 else '✕ ' + words[1]} · {words[2]}: {exit_code} · {words[3]}: {duration_ms} ms\n"
    attempt = attempt_for(doc["doc_id"], case_id, run["run_id"])
    # Server-owned output of an already admitted execution, not a user upload.
    user = {"user_id": run["runner_id"], "is_admin": True}
    def attach(name, content, kind="log"):
        data = content if isinstance(content, bytes) else content.encode("utf-8")
        part = UploadFile(filename=name, file=io.BytesIO(data))
        try:
            return flow.upload(doc["group_id"], part, user, "keep_both", test_evidence={
                "ts_doc_id": doc["doc_id"], "case_id": case_id, "kind": kind, "attempt": attempt})
        finally:
            part.file.close()
    files = [(f"{case_id}-attempt-{attempt}-exit.txt", summary, "log")]
    if exit_code == 0:
        # A code case passes on exit 0 plus an output file of the same attempt; the server
        # run is the only writer of that attempt, so it keeps what the command printed.
        if output_raw is not None:
            kept = output_bytes(output_raw)
        else:
            tail = "\n".join(stderr.splitlines()[-200:]).strip()
            kept = (tail + "\n") if tail else ""
        # The output a PASS needs takes the room under the evidence limit before the summary.
        files.insert(0, (f"{case_id}-attempt-{attempt}-output.txt", kept or summary, "output"))
    else:
        files.append((f"{case_id}-attempt-{attempt}-error.log", "\n".join(stderr.splitlines()[-200:]), "log"))
    # Attachment failure must not erase the observation, the other file or the following case.
    errors = []
    for name, content, kind in files:
        try:
            attach(name, content, kind)
        except (AttachmentError, HTTPException) as exc:
            errors.append({"case_id": case_id, "error": str(exc)})
    if errors:
        meta = spec.load_result_meta((test_runs.get_run(run["run_id"]) or run).get("result_meta"))
        meta.setdefault("evidence_errors", []).extend(errors)
        test_runs.set_run_result_meta(run["run_id"], json.dumps(meta, ensure_ascii=False))
