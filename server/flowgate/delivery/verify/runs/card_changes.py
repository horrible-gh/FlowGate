"""F81 mutation policy shared by human, worker and generated document saves."""
from flowgate.workspace.document.repository import documents
from flowgate.delivery.verify.repository import ts_runs as test_runs
from flowgate.delivery.verify.runs import spec as spec


def reopen(doc, phase="test_run"):
    from flowgate.delivery.verify.runs import service as runs
    target = doc if phase == "case_write" else runs._active_tsr_for_ts(doc)
    if target and target.get("doc_review_status") in {"approved", "wf_done"}:
        documents.update(target["doc_id"], {"doc_review_status": "pending_review"})


def cases_changed(before, after):
    def keys(text):
        return {spec.case_id_key(c["case_id"]) for c in spec.parse_spec(text)["cases"]}
    return keys(before) != keys(after)


def current_rows(doc, run, stored):
    """Project only current cases; retain observations without rewriting run history."""
    from flowgate.delivery.verify.runs import service as runs, evidence as evidence
    cases = spec.parse_spec(runs._read_doc_content_or_empty(doc))["cases"]
    previous = {spec.case_id_key(r["case_id"]): r for r in
                (spec.stored_case_to_row(c) for c in stored if (c.get("kind") or "case") == "case")}
    rows = spec.map_results(cases, [], previous=previous)["cases"]
    tagged = evidence.tagged(doc)
    read = {}

    def cases_of(run_id):
        if run_id not in read:
            read[run_id] = test_runs.list_cases(run_id)
        return read[run_id]

    for row in rows:
        # F134: this projects the run's own record, so nothing is carried here. ``map_results`` marks every row it
        # takes from ``previous`` as carried from ``previous_run_id``; given the run's own id, each evidence line of
        # the report read "kept from an earlier record: <this run>" and a review rejected the report for it. A row keeps
        # what its record says: its own origin, and the earlier run it was really carried from (or none).
        kept = previous.get(spec.case_id_key(row["case_id"]))
        if kept is not None:
            row["result_origin"] = kept.get("result_origin") or "payload"
            row["carried_from_run_id"] = kept.get("carried_from_run_id") or None
        files = [item for item in tagged
                 if spec.case_id_key(item["test_evidence"]["case_id"]) == spec.case_id_key(row["case_id"])]
        links = [{"kind": "file", "value": "fg-attachment:" + item["key"],
                  "label": item.get("display_name") or item["key"]}
                 for item in current_files(doc, run, row, files, cases_of)]
        # F134: a link the record already holds (the file the result was submitted with) is listed once -- under its
        # file name: the record keeps the bare key, and the report listed such a file by a key nobody can read
        names = {"fg-attachment:" + item["key"]: item.get("display_name") for item in files}
        merged, seen = [], set()
        for item in [*(row.get("evidence") or []), *links]:
            mark = (item.get("kind"), item.get("value"))
            if item.get("value") and mark in seen:
                continue
            seen.add(mark)
            if item.get("kind") == "file" and not item.get("label") and names.get(item.get("value")):
                item = {**item, "label": names[item["value"]]}
            merged.append(item)
        row["evidence"] = merged
    return rows


_RECORDED = ("PASS", "FAIL", "BLOCKED")


def _at(value):
    """A stored timestamp (a run's JST ISO string, an attachment's UTC ``...Z``) as an aware datetime, else None."""
    from datetime import datetime
    try:
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo is not None else None


def _previous_records_at(doc, run, row, cases_of):
    """When the case's result was recorded before the record this row shows (the run itself, or the earlier run its
    result is carried from): the end of each earlier result record holding the case's own PASS / FAIL / BLOCKED,
    newest first. A record whose time cannot be read ends the walk with None."""
    shown = row.get("carried_from_run_id") or run.get("run_id")
    key = spec.case_id_key(row["case_id"])
    older = False
    for item in test_runs.list_by_doc(doc["doc_id"]):                        # newest first
        if not older:
            older = item["run_id"] == shown
            continue
        if spec.load_result_meta(item.get("result_meta")).get("run_kind") in ("initialization", "spec_execution"):
            continue
        for case in cases_of(item["run_id"]):
            if (case.get("kind") or "case") != "case" or spec.case_id_key(case.get("case_no") or "") != key:
                continue
            meta = spec.load_result_meta(case.get("case_meta"))
            if meta.get("result_origin") == "missing" or meta.get("carried_from_run_id"):
                continue
            if case.get("case_status") in _RECORDED:
                yield _at(item.get("finished_at") or item.get("created_at"))
                break


def current_files(doc, run, row, files, cases_of=None):
    """F134: the evidence files of a case the report lists -- those of the result it shows, not every file ever
    uploaded for the case. The files of the case's latest attempt (as the scenario list counts them,
    ``spec.evidence_counts``), and of those the newest set: the ones uploaded after the newest earlier recorded result
    that has a file after it. A card that runs its test again records a new result in the same attempt, and the report
    listed the files of every earlier run beside the new ones (its reviewer could not tell which set belonged to the
    run). An earlier record with no file after it is no boundary: one run records its result more than once (first
    without its file links, then with them, seconds apart), and a run may record again without uploading -- taking
    that record as the boundary left no file, and every earlier run's files were listed again. A boundary that cannot
    be read, or no boundary with a file after it, keeps the attempt's files as they are."""
    if len(files) < 2:
        return files
    latest = max(item["test_evidence"].get("attempt") or 1 for item in files)
    files = [item for item in files if (item["test_evidence"].get("attempt") or 1) == latest]
    if len(files) < 2:
        return files
    unknown = [item for item in files if _at(item.get("uploaded_at")) is None]
    try:
        for since in _previous_records_at(doc, run or {}, row, cases_of or test_runs.list_cases):
            if since is None:
                return files
            kept = [item for item in files if (_at(item.get("uploaded_at")) or since) > since]
            if kept:
                return [item for item in files if item in kept or item in unknown]
    except Exception:  # noqa: BLE001 -- the report is still written, with the attempt's files
        import logging
        logging.getLogger(__name__).warning("evidence boundary not read doc=%s", doc.get("doc_id"), exc_info=True)
    return files


def scenario_name(doc, locale):
    """F134: the scenario as its report names it -- by the card holding it (``F3-2(Checkout)'s scenario``), None when
    no numbered card holds it or the cards cannot be read (the report then names it ``TS <doc_id>`` as before)."""
    try:
        from flowgate.flow.card.identity import document_cards, document_mentions
        card = document_cards.document_card(doc["doc_id"], doc.get("group_id"))
        return document_mentions.document_phrase(card, doc["doc_id"], locale)
    except Exception:  # noqa: BLE001 -- the report is still written, naming the scenario by its id
        import logging
        logging.getLogger(__name__).warning("scenario card not read doc=%s", doc.get("doc_id"), exc_info=True)
        return None


def regenerate(doc):
    from flowgate.flow.graph.ports.card_document_ports import dedicated_write
    return dedicated_write("tsr", doc, refresh=True)


def saved(doc, before, after):
    if doc.get("type_code") != "TS" or spec.detect_contract_version(after) != spec.CONTRACT_SPEC:
        return
    running = test_runs.get_running_by_doc(doc["doc_id"])
    if running:
        from flowgate.flow.graph.engine.errors import GraphApiError
        raise GraphApiError(409, "run_in_progress", {"run_id": running["run_id"]},
                            message="The test is running. Edit the scenario after it finishes.")
    if cases_changed(before, after):
        reopen(doc)
    return True


def regenerate_after_save(doc):
    import logging

    try:
        regenerate(doc)
    except Exception:
        logging.getLogger(__name__).exception(
            "TSR regeneration deferred after scenario save: %s", doc["doc_id"])
