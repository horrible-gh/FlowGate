"""mutation policy shared by human, worker and generated document saves."""
import sqlalchemy as sa

from flowgate.workspace.document.repository import documents
from flowgate.delivery.verify.repository import ts_runs as test_runs
from flowgate.delivery.verify.runs import spec as spec
from flowgate.infra.db import tables

_e = tables.graph_attempt_runs.c
_a = tables.graph_node_attempts.c
_r = tables.graph_runs.c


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
    starts = _work_starts(doc) if tagged else []

    def cases_of(run_id):
        if run_id not in read:
            read[run_id] = test_runs.list_cases(run_id)
        return read[run_id]

    # a Case the server ran keeps its execution time on the execution run's case row -- the one value its
    # evidence summary (…-exit.txt) carries too (``evidence.record_execution``). A record without a server
    # execution, or a row carried from an earlier record, has none here.
    executed = spec.load_result_meta(run.get("result_meta")).get("execution_run_id") if run else None
    durations = {spec.case_id_key(c.get("case_no") or ""): c.get("duration_ms")
                 for c in (cases_of(executed) if executed else []) if (c.get("kind") or "case") == "case"}

    for row in rows:
        # this projects the run's own record, so nothing is carried here. ``map_results`` marks every row it
        # takes from ``previous`` as carried from ``previous_run_id``; given the run's own id, each evidence line of
        # the report read "kept from an earlier record: <this run>" and a review rejected the report for it. A row keeps
        # what its record says: its own origin, and the earlier run it was really carried from (or none).
        kept = previous.get(spec.case_id_key(row["case_id"]))
        if kept is not None:
            row["result_origin"] = kept.get("result_origin") or "payload"
            row["carried_from_run_id"] = kept.get("carried_from_run_id") or None
        row["duration_ms"] = None if row.get("carried_from_run_id") else durations.get(spec.case_id_key(row["case_id"]))
        files = [item for item in tagged
                 if spec.case_id_key(item["test_evidence"]["case_id"]) == spec.case_id_key(row["case_id"])]
        links = [{"kind": "file", "value": "fg-attachment:" + item["key"],
                  "label": item.get("display_name") or item["key"]}
                 for item in current_files(doc, run, row, files, cases_of, starts)]
        # a link the record already holds (the file the result was submitted with) is listed once -- under its
        # file name: the record keeps the bare key, and the report listed such a file by a key nobody can read. One
        # file is one line whatever kind the record gave its link (``log``, ``output``, ...): the report listed a file
        # the record held as ``[log]`` a second time as ``[file]``, the first of the two without its name.
        names = {"fg-attachment:" + item["key"]: item.get("display_name") for item in files}
        merged, seen = [], set()
        for item in [*(row.get("evidence") or []), *links]:
            value = item.get("value")
            if isinstance(value, str) and "fg-attachment:" + value in names:
                value = "fg-attachment:" + value                               # the record kept the key alone
                item = {**item, "value": value}
            held = isinstance(value, str) and value.startswith("fg-attachment:")
            mark = ("file", value) if held else (item.get("kind"), value)
            if value and mark in seen:
                continue
            seen.add(mark)
            if held and not item.get("label") and names.get(value):
                item = {**item, "label": names[value]}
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


def _work_starts(doc):
    """when the card holding the scenario started each of its work executions (the AI runs that write or rework
    its documents -- a test run is one), newest first. Empty when no card holds the scenario, it never ran, or the
    ledger cannot be read: nothing is then told by a run's start."""
    try:
        from flowgate.flow.card.identity import document_cards
        from flowgate.infra.db.connection import get_store
        card = document_cards.document_card(doc["doc_id"], doc.get("group_id"))
        store = get_store()
        if not card or not card.get("node_key") or not store.table_exists("graph_attempt_runs"):
            return []
        rows = store._fetch_all(
            sa.select(_e.created_at).join(tables.graph_node_attempts, _a.attempt_id == _e.attempt_id)
            .join(tables.graph_runs, _r.run_id == _e.run_id)
            .where(_r.group_id == doc.get("group_id"), _a.node_key == card["node_key"],
                   _e.kind.in_(["write", "rework"]))
            .order_by(_e.created_at.desc()))
        return [at for at in (_at(item.get("created_at")) for item in rows or []) if at is not None]
    except Exception:  # noqa: BLE001 -- the report is still written, without a run start to tell its files by
        import logging
        logging.getLogger(__name__).warning("card run starts not read doc=%s", doc.get("doc_id"), exc_info=True)
        return []


def _shown_run_started_at(doc, run, row, starts):
    """The start of the card run that recorded the result this row shows: the newest work start not after that
    record. None when the record's time or a start before it is not known."""
    if not starts:
        return None
    shown = row.get("carried_from_run_id") or run.get("run_id")
    record = run if shown == run.get("run_id") and (run.get("finished_at") or run.get("created_at")) else next(
        (item for item in test_runs.list_by_doc(doc["doc_id"]) if item["run_id"] == shown), None)
    recorded = _at((record or {}).get("finished_at") or (record or {}).get("created_at"))
    if recorded is None:
        return None
    return next((at for at in starts if at <= recorded), None)


def _since_run_start(doc, run, row, files, starts):
    """the files uploaded since the card run that recorded the shown result began. A run that uploads nothing
    has no file of its own: the report of such a run listed the files of the run before it as its newest set (the
    record before it had no file after it either, so the walk below went back to yesterday's), and its reviewer
    found another run's working directory inside them. A file whose upload time cannot be read stays."""
    try:
        started = _shown_run_started_at(doc, run, row, _work_starts(doc) if starts is None else starts)
    except Exception:  # noqa: BLE001 -- the report is still written, with the attempt's files
        import logging
        logging.getLogger(__name__).warning("run start not read doc=%s", doc.get("doc_id"), exc_info=True)
        return files
    if started is None:
        return files
    return [item for item in files if (_at(item.get("uploaded_at")) or started) >= started]


def current_files(doc, run, row, files, cases_of=None, starts=None):
    """the evidence files of a case the report lists -- those of the result it shows, not every file ever
    uploaded for the case. The files of the case's latest attempt (as the scenario list counts them,
    ``spec.evidence_counts``), and of those the newest set: the ones uploaded after the newest earlier recorded result
    that has a file after it. A card that runs its test again records a new result in the same attempt, and the report
    listed the files of every earlier run beside the new ones (its reviewer could not tell which set belonged to the
    run). An earlier record with no file after it is no boundary: one run records its result more than once (first
    without its file links, then with them, seconds apart), and a run may record again without uploading -- taking
    that record as the boundary left no file, and every earlier run's files were listed again. A boundary that cannot
    be read, or no boundary with a file after it, keeps the attempt's files as they are. Before any of that, a file
    uploaded before the card run of the shown result began is not that run's (``_since_run_start``); ``starts`` are
    the card's run starts when the caller already read them."""
    if files:
        files = _since_run_start(doc, run or {}, row, files, starts)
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
    """the scenario as its report names it -- by the card holding it (``F3-2(Checkout)'s scenario``), None when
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
