"""Moving a test card's document-era scenario (a contract-2 TS on its card) into the scenario tables (design 3.6).

One TS, one transaction: a scenario anchored on the TS, every revision's cases as cases and definition versions, each
result record's own case results as runs, the review results as reviews (one written on a carried case goes to the run
it was carried from), the tagged evidence files as evidence (bound to the run their attempt names, else unbound; a tag
whose case no revision holds is kept on a removed tag-only case), the remarks keyed and, for an approved TS, a
``migrated`` approval snapshot. A TS already moved is skipped, so a second pass adds nothing. The result records,
their case rows and the attachment tags are only read.
"""
from __future__ import annotations

import logging
from typing import Optional

from flowgate.delivery.verify.repository import scenario_store as store
from flowgate.delivery.verify.repository import ts_case_remarks, ts_runs
from flowgate.delivery.verify.runs import spec as test_spec
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.workspace.document.repository import documents as db_docs

_log = logging.getLogger(__name__)

BY = "migration"
RESULTS = ("PASS", "FAIL", "BLOCKED")
VERDICTS = ("pass", "fail")
_NOT_RECORDS = ("initialization", "spec_execution")
_CARRY_HOPS = 50


def _meta(raw) -> dict:
    return test_spec.load_result_meta(raw)


def _kind(run: dict) -> Optional[str]:
    return _meta(run.get("result_meta")).get("run_kind")


def _key(label) -> str:
    return test_spec.case_id_key(test_spec.normalize_case_id(str(label or "")))


def _case_rows(run_id: str) -> list[dict]:
    return [row for row in ts_runs.list_cases(run_id) if (row.get("kind") or "case") == "case"]


def _original(row: dict) -> bool:
    """A cell holding a result of its own: not a carried one, not an empty one."""
    return (row.get("status") in RESULTS and row.get("result_origin") != "missing"
            and not row.get("carried_from_run_id"))


def _revision_text(doc: dict, revision_no: int) -> Optional[str]:
    from flowgate.delivery.verify.runs.run_state import _read_doc_content_or_empty, storage_paths
    from flowgate.workspace.document.repository import document_revisions
    if int(revision_no) == int(doc.get("revision_no") or 0):
        return _read_doc_content_or_empty(doc) or None
    try:
        row = document_revisions.get_single_by_doc_revision(doc["doc_id"], int(revision_no))
    except document_revisions.RevisionAmbiguityError:
        return None
    path = storage_paths.resolve_storage_path(row.get("backup_path") or "", doc.get("project_id"),
                                              branch=doc.get("branch") or "main") if row else None
    if path is None or not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _text(case: dict, name: str) -> Optional[str]:
    return str(case.get(name) or "").strip() or None


def _definition(case: dict) -> dict:
    """The definition fields of a parsed case (or of a stored result row, which keeps the same keys)."""
    check, checker = test_spec.case_check(case)
    method = check if check in store.CHECK_METHODS else "manual"
    code = method == "code"
    timeout = case.get("timeout_sec")
    values = {name: _text(case, name) for name in ("expected", "run_command", "run_cwd", "automation_ref", "input",
                                                   "check_points", "test_assets")}
    return {**values, "content": test_spec.merged_content(case) or None, "case_procedure": _text(case, "procedure"),
            "check_method": method, "checker": None if code or checker not in store.CHECKERS else checker,
            "timeout_sec": test_spec.case_timeout_value(timeout) if code and timeout not in (None, "") else None}


class _Plan:
    """Every revision of the TS read in order: the cases with their definition versions and where they were removed."""

    def __init__(self, doc: dict, runs: list[dict], records: list[dict]):
        from flowgate.workspace.document.repository import document_revisions
        self.cases: dict = {}
        self.at_revision: dict = {}
        self.unrestorable: list = []
        backups = document_revisions.list_by_doc(doc["doc_id"])
        revisions = sorted({int(doc.get("revision_no") or 0)} | {int(row["revision_no"]) for row in backups}
                           | {int(run.get("revision_no") or 0) for run in runs if _kind(run) != "initialization"})
        self.times = {}
        for number in revisions:
            seen = [row.get("created_at") for row in backups if int(row["revision_no"]) == number]
            seen += [run.get("created_at") for run in runs if int(run.get("revision_no") or 0) == number]
            seen = [at for at in seen if at]
            self.times[number] = min(seen) if seen else (doc.get("updated_at") or now_iso())
        copies = {int(run.get("revision_no") or 0): _meta(run.get("result_meta")).get("spec_cases")
                  for run in runs if _kind(run) == "spec_execution"}
        for number in revisions:
            text = _revision_text(doc, number)
            if text is not None and test_spec.detect_contract_version(text) == test_spec.CONTRACT_SPEC:
                self._read(number, test_spec.parse_spec(text)["cases"])
            elif isinstance(copies.get(number), list):
                self._read(number, copies[number])
            else:
                self._unrestorable(number, [r for r in records if int(r.get("revision_no") or 0) == number])

    def _entry(self, label: str, title: str = "", required: bool = True) -> dict:
        key = _key(label)
        if key not in self.cases:
            self.cases[key] = {"key": key, "label": test_spec.normalize_case_id(label), "versions": [],
                               "title": title, "category": None, "required": required, "order": len(self.cases),
                               "removed": None, "case_id": None}
        return self.cases[key]

    def _version(self, entry: dict, number: int, definition: dict, restored: bool, title: str, required: bool):
        last = entry["versions"][-1] if entry["versions"] else None
        if last and last["definition"] == definition and last["restored"] == restored:
            last["last"] = number
        else:
            entry["versions"].append({"definition": definition, "first": number, "last": number,
                                      "restored": restored, "title": title, "required": required})
        self.at_revision[(entry["key"], number)] = len(entry["versions"])

    def _read(self, number: int, parsed: list):
        present = set()
        for order, case in enumerate(parsed):
            if not isinstance(case, dict) or not case.get("case_id"):
                continue
            title, required = str(case.get("title") or ""), bool(case.get("required", True))
            entry = self._entry(case["case_id"], title, required)
            entry.update(label=test_spec.normalize_case_id(case["case_id"]), title=title, required=required,
                         category=case.get("category"), order=order, removed=None)
            present.add(entry["key"])
            self._version(entry, number, _definition(case), True, title, required)
        for entry in self.cases.values():
            if entry["key"] not in present and entry["removed"] is None:
                entry["removed"] = number

    def _unrestorable(self, number: int, records: list[dict]):
        for record in records:
            for stored in _case_rows(record["run_id"]):
                row = test_spec.stored_case_to_row(stored)
                entry = self._entry(row["case_id"], row.get("title") or "", bool(row.get("required", True)))
                if (entry["key"], number) in self.at_revision:
                    continue
                self._version(entry, number, _definition(row), False, entry["title"], entry["required"])
                self.unrestorable.append({"case_label": entry["label"], "revision_no": number})

    def tag_only(self, label: str, number: int) -> dict:
        """A case that an evidence tag names but no revision holds: a removed case with one ``restored=0`` version
        and no definition, so the tagged files are kept on it as unbound evidence in its history."""
        entry = self._entry(label, "", False)
        definition = {name: None for name in store.DEFINITION_FIELDS}
        self._version(entry, number, {**definition, "check_method": "manual"}, False, "", False)
        entry["removed"] = number
        return entry

    def version_at(self, key: str, number: int) -> int:
        found = self.at_revision.get((key, number))
        if found:
            return found
        fit = [index for index, version in enumerate(self.cases[key]["versions"], 1) if version["first"] <= number]
        return fit[-1] if fit else 1


def _write_cases(scenario_id: str, plan: _Plan) -> None:
    ordered = sorted(plan.cases.values(), key=lambda e: (e["removed"] is not None, e["order"], e["label"]))
    for order_no, entry in enumerate(ordered):
        first, *later = entry["versions"]
        case = store.insert_case(
            scenario_id, case_label=entry["label"], definition=first["definition"], title=first["title"],
            category=entry["category"], required=first["required"], order_no=order_no, created_by=BY,
            change_note=BY, source_revision={"first": first["first"], "last": first["last"]},
            restored=first["restored"], at=plan.times[first["first"]])
        for number, version in enumerate(later, 2):
            store.update_case_definition(
                case["case_id"], expected_version=number - 1, definition=version["definition"],
                title=version["title"], required=version["required"], changed_by=BY, change_note=BY,
                source_revision={"first": version["first"], "last": version["last"]},
                restored=version["restored"], at=plan.times[version["first"]])
        store.update_case_display(case["case_id"], title=entry["title"], category=entry["category"],
                                  order_no=order_no, required=entry["required"], updated_by=BY)
        if entry["removed"] is not None:
            store.set_case_state(case["case_id"], "removed", by=BY, at=plan.times[entry["removed"]])
        entry["case_id"] = case["case_id"]


def _run_end(row: dict) -> dict:
    status = row["status"]
    if status in ("PASS", "FAIL"):
        return {"state": "done", "outcome": "pass" if status == "PASS" else "fail"}
    if str(row.get("skip_reason") or "").strip():
        return {"state": "skipped", "skip_reason": row["skip_reason"]}
    return {"state": "broken", "broken_reason": str(row.get("actual") or "blocked")[:1000]}


def _actor(record: dict, row: dict, executed: bool) -> tuple[str, Optional[str]]:
    if executed:
        return "server", "engine"
    by = row.get("result_by") or {}
    kind = by.get("kind") if by.get("kind") in ("ai", "human") else (
        "human" if record.get("triggered_via") == "ui" else "ai")
    return kind, by.get("name") or record.get("runner_id")


def _write_runs(plan: _Plan, records: list[dict], counts: dict) -> dict:
    """``{(record run_id, case key): run}`` of every original cell."""
    cells = {}
    for record in records:
        meta = _meta(record.get("result_meta"))
        execution = meta.get("execution_run_id")
        observed = {_key(row.get("case_no")): row for row in _case_rows(execution)} if execution else {}
        binding = (meta.get("test_basis") or {}).get("binding") or {}
        number = int(record.get("revision_no") or 0)
        for stored in _case_rows(record["run_id"]):
            row = test_spec.stored_case_to_row(stored)
            if not _original(row):
                continue
            counts["original_cells"] += 1
            key = _key(row["case_id"])
            entry = plan.cases.get(key)
            if entry is None:
                counts["unplaced_cells"] += 1
                continue
            kind, name = _actor(record, row, bool(execution))
            seen = observed.get(key) or {}
            at = row.get("checked_at") or record.get("created_at")
            run, _ = store.insert_run(
                entry["case_id"], definition_version=plan.version_at(key, number), actor_kind=kind, actor_name=name,
                idempotency_key=f"{BY}:{record['run_id']}:{key}", started_at=at, finished_at=at,
                legacy_record={"run_id": record["run_id"], "case_no": stored.get("case_no"),
                               "execution_run_id": execution, "revision_no": number},
                actual=row.get("actual") or None, exit_code=seen.get("exit_code"), duration_ms=seen.get("duration_ms"),
                output_tail=seen.get("output_tail"), source_commit=binding.get("git_revision"),
                source_dirty=binding.get("source_dirty"), basis_id=row.get("basis_id") or meta.get("basis_id"),
                **_run_end(row))
            cells[(record["run_id"], key)] = run
            counts["runs"] += 1
    return cells


def _write_reviews(plan: _Plan, records: list[dict], cells: dict, counts: dict) -> None:
    rows = {record["run_id"]: {_key(s.get("case_no")): test_spec.stored_case_to_row(s)
                               for s in _case_rows(record["run_id"])} for record in records}
    numbers = {record["run_id"]: int(record.get("revision_no") or 0) for record in records}
    written = set()
    for record in records:
        for key, row in rows[record["run_id"]].items():
            verdict = row.get("review_result")
            if verdict not in VERDICTS:
                continue
            counts["review_cells"] += 1
            entry = plan.cases.get(key)
            if entry is None:
                counts["unplaced_reviews"] += 1
                continue
            origin, cell, unresolved = record["run_id"], row, False
            for _ in range(_CARRY_HOPS):
                carried = cell.get("carried_from_run_id")
                if not carried or _original(cell):
                    break
                origin, cell = carried, (rows.get(carried) or {}).get(key)
                if cell is None:
                    unresolved = True
                    break
            run = None if unresolved else cells.get((origin, key)) if _original(cell) else None
            if not unresolved and _original(cell) and run is None:
                unresolved = True
            version = (run["definition_version"] if run
                       else plan.version_at(key, numbers.get(origin, numbers[record["run_id"]])))
            note = str(row.get("review_note") or "").strip() or None
            # A copy is the same review of the same case: a judgement without a run has no exec_id to tell the
            # cases apart, so the case is part of the key.
            same = (key, run["exec_id"] if run else ("no_run", version, unresolved), row.get("reviewed_by"),
                    row.get("reviewed_at"), verdict, note)
            if same in written:
                counts["review_copies"] += 1
                continue
            written.add(same)
            legacy = {"run_id": record["run_id"], "case_no": row.get("case_id")}
            if origin != record["run_id"]:
                legacy["carried_from_run_id"] = origin
            if unresolved:
                legacy["unresolved"] = True
                counts["unresolved_reviews"].append({"run_id": record["run_id"], "case_label": entry["label"]})
            store.insert_review(entry["case_id"], definition_version=version, verdict=verdict, reviewer_kind="ai",
                                exec_id=run["exec_id"] if run else None, note=note,
                                reviewer_name=row.get("reviewed_by"), legacy_record=legacy,
                                at=row.get("reviewed_at") or record.get("created_at"))
            counts["reviews"] += 1


def _attempts(runs: list[dict], records: list[dict], cells: dict) -> tuple[dict, dict]:
    """The runs an evidence attempt names (``evidence.attempt_for``): ``code`` - per case, each execution that
    selected it with the original cells its result records hold; ``segments`` - per (case, attempt), the original
    cells recorded before the next reset to NOT_RUN."""
    by_execution: dict = {}
    for record in records:
        execution = _meta(record.get("result_meta")).get("execution_run_id")
        if execution:
            by_execution.setdefault(execution, []).append(record["run_id"])
    code: dict = {}
    for run in runs:
        meta = _meta(run.get("result_meta"))
        if meta.get("run_kind") != "spec_execution":
            continue
        for key in {_key(case_id) for case_id in meta.get("selected_case_ids") or []}:
            code.setdefault(key, []).append([cells[(rid, key)] for rid in by_execution.get(run["run_id"], [])
                                             if (rid, key) in cells])
    segments: dict = {}
    state: dict = {}
    for run in runs:
        if _kind(run) == "initialization":
            continue
        for stored in _case_rows(run["run_id"]):
            meta = _meta(stored.get("case_meta"))
            if meta.get("result_origin") == "missing" or meta.get("carried_from_run_id"):
                continue
            key = _key(stored.get("case_no"))
            attempt, recorded = state.get(key, (1, False))
            status = stored.get("case_status")
            if status == "NOT_RUN":
                state[key] = (attempt + 1 if recorded else attempt, False)
            elif status in RESULTS:
                state[key] = (attempt, True)
                if (run["run_id"], key) in cells:
                    segments.setdefault((key, attempt), []).append(cells[(run["run_id"], key)])
    return code, segments


def _tag_label(tag: dict) -> str:
    return test_spec.normalize_case_id(str(tag.get("case_id") or "")) or "UNTAGGED"


def _place_tags(plan: _Plan, tagged: list[dict], number: int, counts: dict) -> None:
    """A tag whose case no revision holds gets a tag-only case (``_Plan.tag_only``), so every tagged file becomes an
    evidence row that the case history shows."""
    for row in tagged:
        label = _tag_label(row["test_evidence"])
        if _key(label) not in plan.cases:
            plan.tag_only(label, number)["tag_only"] = True
            counts["tag_only_cases"].append(label)


def _write_evidence(plan: _Plan, tagged: list[dict], runs: list[dict], records: list[dict], cells: dict,
                    counts: dict) -> None:
    code, segments = _attempts(runs, records, cells)
    for row in tagged:
        tag = row["test_evidence"]
        counts["tags"] += 1
        key = _key(_tag_label(tag))
        entry = plan.cases[key]
        if entry.get("tag_only"):
            counts["evidence_without_case"].append(row["key"])
        attempt = tag.get("attempt")
        found: list = []
        if isinstance(attempt, int) and not isinstance(attempt, bool) and attempt >= 1:
            if key in code:
                found = code[key][attempt - 1] if attempt <= len(code[key]) else []
            else:
                found = segments.get((key, attempt), [])
        run = found[0] if len(found) == 1 else None
        kind = str(tag.get("kind") or "").strip().lower()
        kind = kind if kind in store.EVIDENCE_KINDS else "file"
        server = run is not None and run["actor_kind"] == "server" and kind in ("output", "log")
        store.insert_evidence(entry["case_id"], attachment_id=int(row["id"]), kind=kind,
                              created_by_kind="server" if server else "ai",
                              exec_id=run["exec_id"] if run else None, content_sha256=row.get("content_sha256"),
                              created_by=row.get("uploaded_by"), legacy_tag=tag, at=row.get("uploaded_at"))
        counts["bound" if run else "unbound"] += 1


def _write_remarks(doc: dict, scenario_id: str, plan: _Plan, counts: dict) -> None:
    for remark in ts_case_remarks.list_by_doc(doc["doc_id"]):
        if remark.get("scenario_id"):
            continue
        entry = plan.cases.get(_key(remark.get("case_id")))
        if entry is None:
            counts["remarks_without_case"] += 1
            continue
        ts_case_remarks.set_scenario_keys(remark["remark_id"], scenario_id=scenario_id,
                                          scenario_case_id=entry["case_id"])
        counts["remarks"] += 1


def _target(doc: Optional[dict]) -> tuple[Optional[str], Optional[str]]:
    """``(node_key, None)`` of the test card whose scenario ``doc`` is, else ``(None, why it is not moved)``."""
    if doc is None or str(doc.get("type_code") or "").upper() != "TS" or not doc.get("group_id"):
        return None, "not_a_ts"
    if store.scenario_of_anchor(doc) is not None:
        return None, "already_migrated"
    from flowgate.delivery.verify.runs.run_state import _read_doc_content_or_empty
    if test_spec.detect_contract_version(_read_doc_content_or_empty(doc)) != test_spec.CONTRACT_SPEC:
        return None, "not_contract_2"
    from flowgate.flow.card.documents import lines, slots
    from flowgate.flow.card.scenario import service
    from flowgate.flow.card.settings import test_cycle
    keys = lines.node_keys_showing(doc["group_id"], doc["doc_id"])
    if not keys:
        return None, "not_on_card"
    if len(keys) > 1:
        return None, "several_cards"
    node = service.card_node(doc["group_id"], keys[0])
    if node is None or not slots.is_test_card(node.get("node_type"), node.get("doc_type")):
        return None, "not_on_test_card"
    if not test_cycle.scenario_only(doc):
        return None, "old_path_attempt_running"
    if store.get_scenario_for_card(doc["group_id"], keys[0]) is not None:
        return None, "card_has_scenario"
    return keys[0], None


def migrate_ts(doc_id: str) -> dict:
    """Move one TS. ``{doc_id, status: migrated, scenario_id, record}`` or ``{doc_id, status: skipped, reason}``."""
    doc = db_docs.get_by_id(doc_id)
    node_key, reason = _target(doc)
    if node_key is None:
        return {"doc_id": doc_id, "status": "skipped", "reason": reason}
    runs = list(reversed(ts_runs.list_by_doc(doc_id)))
    records = [run for run in runs if int(run.get("contract_version") or 0) == test_spec.CONTRACT_SPEC
               and _kind(run) not in _NOT_RECORDS]
    counts = {"original_cells": 0, "runs": 0, "unplaced_cells": 0, "review_cells": 0, "reviews": 0,
              "review_copies": 0, "unplaced_reviews": 0, "unresolved_reviews": [], "tags": 0, "bound": 0,
              "unbound": 0, "evidence_without_case": [], "tag_only_cases": [], "remarks": 0,
              "remarks_without_case": 0}
    from flowgate.delivery.verify.runs import evidence as ts_evidence
    with get_store().transaction():
        plan = _Plan(doc, runs, records)
        source = {"doc_id": doc_id, "revision_no": int(doc.get("revision_no") or 0)}
        tagged = ts_evidence.tagged(doc)
        _place_tags(plan, tagged, source["revision_no"], counts)
        scenario, made = store.insert_scenario(flow_id=doc["group_id"], node_key=node_key, anchor_doc_id=doc_id,
                                               created_via="migration", title=doc.get("title") or "",
                                               migrated_from=source)
        if not made:
            return {"doc_id": doc_id, "status": "skipped", "reason": "card_has_scenario"}
        _write_cases(scenario["scenario_id"], plan)
        cells = _write_runs(plan, records, counts)
        _write_reviews(plan, records, cells, counts)
        _write_evidence(plan, tagged, runs, records, cells, counts)
        _write_remarks(doc, scenario["scenario_id"], plan, counts)
        counts.update(cases=len(plan.cases), versions=sum(len(e["versions"]) for e in plan.cases.values()),
                      removed_cases=sum(1 for e in plan.cases.values() if e["removed"] is not None),
                      unrestorable=plan.unrestorable, records=len(records))
        if doc.get("doc_review_status") == "approved":
            from flowgate.flow.card.scenario import service
            service.record_approval(store.get_scenario(scenario["scenario_id"]), approval_kind="migrated",
                                    approved_by=BY)
        record = {**source, "migrated_at": now_iso(), "counts": counts}
        store.set_migrated_from(scenario["scenario_id"], record)
    return {"doc_id": doc_id, "status": "migrated", "scenario_id": scenario["scenario_id"], "record": record}


def migrate_all() -> list[dict]:
    """Every TS of the database through ``migrate_ts``; a TS that fails leaves nothing and is reported with its
    error, the others go on."""
    out = []
    for row in get_store()._fetch_all("SELECT doc_id FROM documents WHERE type_code = 'TS' ORDER BY doc_id", []):
        try:
            out.append(migrate_ts(row["doc_id"]))
        except Exception as exc:  # noqa: BLE001 -- one TS failing does not stop the others
            _log.warning("test scenario migration failed doc=%s", row["doc_id"], exc_info=True)
            out.append({"doc_id": row["doc_id"], "status": "failed", "error": f"{type(exc).__name__}: {exc}"})
    return out
