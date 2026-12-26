"""Test card scenarios (migrations 243, 244): scenarios, cases, definition history, runs, evidence, reviews, approvals
and the requests kept for their idempotency keys.

One scenario per test card (``flow_id``, ``node_key``) and per anchor document. A case's label is unique in its
scenario, removed cases included. Changing a definition field raises the case's ``definition_version`` and stores
the new version row in the same transaction. Runs, reviews and approval snapshots are only added, never rewritten
(a run only once, from ``running`` to its end). Evidence is ``bound`` to a run, or ``unbound``: migrated legacy
evidence whose run could not be told, which always keeps its ``legacy_tag``.

Ids: ``tsn_`` scenario, ``tc_`` case, ``tcx_`` run, ``tce_`` evidence, ``tcrv_`` review, ``tsa_`` approval snapshot.
JSON columns (``migrated_from``, ``source_revision``, ``basis_detail``, ``legacy_record``, ``legacy_tag``,
``cases``, ``judged_source``) are written from Python values and read back as Python values.
"""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from typing import Any, Iterable, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.infra.db.dialect import MYSQL, SQLITE

_s = tables.test_scenarios.c
_c = tables.test_cases.c
_v = tables.test_case_versions.c
_r = tables.test_case_runs.c
_e = tables.test_case_evidence.c
_q = tables.test_scenario_requests.c
_w = tables.test_case_reviews.c
_a = tables.test_scenario_approvals.c

CREATED_VIA = ("card_cycle", "human", "migration")
CHECK_METHODS = ("code", "manual")
CHECKERS = ("ai", "human", "external")
CASE_STATES = ("active", "removed")
ACTOR_KINDS = ("ai", "human", "server", "external")
RUN_STATES = ("running", "done", "broken", "skipped", "cancelled")
RUN_END_STATES = ("done", "broken", "skipped", "cancelled")
OUTCOMES = ("pass", "fail")
LINK_STATES = ("bound", "unbound")
EVIDENCE_KINDS = ("input", "log", "output", "screenshot", "file", "url", "manual_note")
EVIDENCE_CREATORS = ("server", "ai", "human", "external")
EVIDENCE_STATES = ("active", "delete_requested", "deleted")
VERDICTS = ("pass", "fail")
REVIEWER_KINDS = ("ai", "human")
APPROVAL_KINDS = ("review_pass", "review_exhausted_continue", "no_review", "all_judged", "human", "migrated")

# A change to any of these raises the case's definition version.
DEFINITION_FIELDS = (
    "content", "case_procedure", "expected", "check_method", "checker", "run_command", "run_cwd",
    "automation_ref", "timeout_sec", "input", "check_points", "test_assets",
)
_JSON_COLUMNS = ("migrated_from", "source_revision", "basis_detail", "legacy_record", "legacy_tag", "cases",
                 "judged_source")
_RUN_RESULT_FIELDS = (
    "outcome", "broken_reason", "skip_reason", "actual", "exit_code", "duration_ms", "output_tail",
    "source_commit", "source_dirty", "basis_id", "basis_detail", "finished_at",
)


class DuplicateKey(ValueError):
    """A row with the same unique key is already there."""


def _new_id(prefix: str) -> str:
    """Ids grow with time, so rows stored in the same second (``started_at`` / ``created_at``) keep their order."""
    return prefix + f"{time.time_ns():016x}" + uuid.uuid4().hex[:16]


def _dump(value: Any) -> Optional[str]:
    return None if value is None else json.dumps(value, ensure_ascii=False, sort_keys=True)


def _row(row: Optional[dict]) -> Optional[dict]:
    if row is None:
        return None
    row = dict(row)
    for key in _JSON_COLUMNS:
        if isinstance(row.get(key), str) and row[key]:
            try:
                row[key] = json.loads(row[key])
            except ValueError:
                pass
    return row


def _rows(rows: Iterable[dict]) -> list[dict]:
    return [_row(row) for row in rows or []]


def _one(statement) -> Optional[dict]:
    return _row(get_store()._fetch_one(statement))


def _all(statement) -> list[dict]:
    return _rows(get_store()._fetch_all(statement))


def _equals(column, value: Any):
    """``column = value`` of a nullable column (SQLite: a one-column TEXT PRIMARY KEY too). A missing value matches no
    row (``== None`` would be IS NULL)."""
    return sa.null() if value is None else column == value


def _current_one(sql: str, params: list) -> Optional[dict]:
    """The winner's row after a lost insert, also when the caller's transaction read before the winner committed.
    MySQL REPEATABLE READ would replay that first snapshot, so it takes a locking (current) read; PostgreSQL READ
    COMMITTED and SQLite see the committed row plainly (as ``assignment_store._read_committed``)."""
    store = get_store()
    if store.dialect == MYSQL:
        sql += " FOR UPDATE"
    return _row(store._fetch_one(sql, params))


def _insert(table: str, row: dict, savepoint: str) -> bool:
    """INSERT ``row``; False on a unique clash (the open transaction stays usable)."""
    columns = list(row)
    return get_store().insert_isolated(
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
        [row[key] for key in columns], savepoint)


def _flag(value: Any) -> Optional[int]:
    return None if value is None else (1 if value else 0)


def _choice(value: Any, allowed: tuple, name: str) -> Any:
    if value not in allowed:
        raise ValueError(f"{name} must be one of {', '.join(allowed)} (got {value!r})")
    return value


def _definition(definition: dict) -> dict:
    unknown = set(definition) - set(DEFINITION_FIELDS)
    if unknown:
        raise ValueError(f"not definition fields: {', '.join(sorted(unknown))}")
    values = {key: definition.get(key) for key in DEFINITION_FIELDS}
    _choice(values["check_method"], CHECK_METHODS, "check_method")
    if values["checker"] is not None:
        _choice(values["checker"], CHECKERS, "checker")
    return values


# ── scenarios ──────────────────────────────────────────────────────────────────────────────────────────────────────

def new_scenario_id() -> str:
    return _new_id("tsn_")


def insert_scenario(*, flow_id: str, node_key: str, anchor_doc_id: str, created_via: str, title: str = "",
                    migrated_from: Any = None, scenario_id: Optional[str] = None) -> tuple[dict, bool]:
    """Store the card's scenario unless it has one. ``(row, True)`` when this call stored it, ``(the card's
    scenario, False)`` otherwise. :class:`DuplicateKey` when the anchor document already anchors another card.
    ``scenario_id``: the id to store (``new_scenario_id``), when the caller names it before the row exists."""
    _choice(created_via, CREATED_VIA, "created_via")
    now = now_iso()
    row = {
        "scenario_id": scenario_id or new_scenario_id(), "flow_id": flow_id, "node_key": node_key, "anchor_doc_id": anchor_doc_id,
        "title": title or "", "created_via": created_via, "change_seq": 0, "approved_snapshot_id": None,
        "migrated_from": _dump(migrated_from), "created_at": now, "updated_at": now,
    }
    store = get_store()
    with store.transaction():
        if _insert("test_scenarios", row, "fg_tsn_ins"):
            return get_scenario(row["scenario_id"]), True
        existing = _current_one("SELECT * FROM test_scenarios WHERE flow_id = ? AND node_key = ?",
                                [flow_id, node_key])
    if existing is None:
        raise DuplicateKey(f"anchor document {anchor_doc_id} already anchors another scenario")
    return existing, False


def get_scenario(scenario_id: str) -> Optional[dict]:
    return _one(sa.select(tables.test_scenarios).where(_equals(_s.scenario_id, scenario_id)))


def get_scenario_for_card(flow_id: str, node_key: str) -> Optional[dict]:
    return _one(sa.select(tables.test_scenarios).where(_s.flow_id == flow_id, _s.node_key == node_key))


def get_scenario_by_anchor(anchor_doc_id: str) -> Optional[dict]:
    return _one(sa.select(tables.test_scenarios).where(_s.anchor_doc_id == anchor_doc_id))


def scenario_of_anchor(doc: Optional[dict]) -> Optional[dict]:
    """The scenario whose anchor document ``doc`` is (a test card's TS kept in these tables), else None."""
    if not doc or str(doc.get("type_code") or "").upper() != "TS" or not doc.get("doc_id"):
        return None
    return get_scenario_by_anchor(doc["doc_id"])


def set_migrated_from(scenario_id: str, migrated_from: Any) -> Optional[dict]:
    """The migration's record of a migrated scenario (its source TS and what it moved)."""
    get_store()._execute_affected(sa.update(tables.test_scenarios).where(_equals(_s.scenario_id, scenario_id))
                                  .values(migrated_from=_dump(migrated_from), updated_at=now_iso()))
    return get_scenario(scenario_id)


def bump_change_seq(scenario_id: str) -> Optional[int]:
    """One more change of the scenario; its new ``change_seq`` (None when there is no such scenario)."""
    store = get_store()
    with store.transaction():
        if not store._execute_affected(
                sa.update(tables.test_scenarios).where(_equals(_s.scenario_id, scenario_id))
                .values(change_seq=_s.change_seq + 1, updated_at=now_iso())):
            return None
        row = get_scenario(scenario_id)
    return row["change_seq"]


# ── cases and their definition history ─────────────────────────────────────────────────────────────────────────────

def _version_row(case: dict, *, changed_by: Optional[str], changed_at: str, change_note: Optional[str],
                 source_revision: Any, restored: bool) -> dict:
    row = {"case_id": case["case_id"], "definition_version": case["definition_version"], "title": case["title"],
           "required": case["required"]}
    row.update({key: case[key] for key in DEFINITION_FIELDS})
    row.update(changed_by=changed_by, changed_at=changed_at, change_note=change_note,
               source_revision=_dump(source_revision), restored=_flag(restored))
    return row


def insert_case(scenario_id: str, *, case_label: str, definition: dict, title: str = "",
                category: Optional[str] = None, required: bool = True, order_no: int = 0,
                created_by: Optional[str] = None, change_note: Optional[str] = None, source_revision: Any = None,
                restored: bool = True, at: Optional[str] = None, retest_of: Optional[str] = None) -> dict:
    """A new case at definition version 1, with its version row. :class:`DuplicateKey` when the label is taken in
    the scenario (a removed case keeps its label). ``at``: the time to record instead of now (migration).
    ``retest_of``: the failed case it tests again."""
    now = at or now_iso()
    case = {
        "case_id": _new_id("tc_"), "scenario_id": scenario_id, "case_label": case_label, "order_no": int(order_no),
        "title": title or "", "category": category, **_definition(definition), "required": _flag(required),
        "definition_version": 1, "state": "active", "removed_at": None, "removed_by": None,
        "created_by": created_by, "created_at": now, "updated_by": created_by, "updated_at": now,
        "retest_of": retest_of,
    }
    store = get_store()
    with store.transaction():
        if not store.insert_isolated(sa.insert(tables.test_cases).values(case), None, "fg_tc_ins"):
            raise DuplicateKey(f"case {case_label} is already in scenario {scenario_id}")
        store.insert_isolated(
            sa.insert(tables.test_case_versions).values(_version_row(
                case, changed_by=created_by, changed_at=now, change_note=change_note,
                source_revision=source_revision, restored=restored)),
            None, "fg_tcv_ins")
        return get_case(case["case_id"])


def update_case_definition(case_id: str, *, expected_version: int, definition: dict,
                           title: Optional[str] = None, required: Optional[bool] = None,
                           changed_by: Optional[str] = None, change_note: Optional[str] = None,
                           source_revision: Any = None, restored: bool = True,
                           at: Optional[str] = None) -> Optional[dict]:
    """Replace the definition fields: the version goes up by one and its row is stored. None when the case is not
    at ``expected_version`` (a concurrent change won) or does not exist."""
    values = _definition(definition)
    now = at or now_iso()
    sets = {**values, "definition_version": int(expected_version) + 1, "updated_by": changed_by, "updated_at": now}
    if title is not None:
        sets["title"] = title
    if required is not None:
        sets["required"] = _flag(required)
    store = get_store()
    with store.transaction():
        if not store._execute_affected(
                sa.update(tables.test_cases)
                .where(_equals(_c.case_id, case_id), _c.definition_version == int(expected_version)).values(sets)):
            return None
        case = get_case(case_id)
        if not store.insert_isolated(
                sa.insert(tables.test_case_versions).values(_version_row(
                    case, changed_by=changed_by, changed_at=now, change_note=change_note,
                    source_revision=source_revision, restored=restored)),
                None, "fg_tcv_ins"):
            raise DuplicateKey(f"case {case_id} already has version {case['definition_version']}")
    return case


def update_case_display(case_id: str, *, title: Optional[str] = None, category: Optional[str] = None,
                        order_no: Optional[int] = None, required: Optional[bool] = None,
                        updated_by: Optional[str] = None) -> Optional[dict]:
    """Change display fields and the required flag; the definition version stays. Fields left None keep their value."""
    sets: dict = {}
    if title is not None:
        sets["title"] = title
    if category is not None:
        sets["category"] = category
    if order_no is not None:
        sets["order_no"] = int(order_no)
    if required is not None:
        sets["required"] = _flag(required)
    if sets:
        sets.update(updated_by=updated_by, updated_at=now_iso())
        get_store()._execute_affected(sa.update(tables.test_cases).where(_equals(_c.case_id, case_id)).values(sets))
    return get_case(case_id)


def set_case_retest(case_id: str, retest_of: Optional[str], *, updated_by: Optional[str] = None) -> Optional[dict]:
    """The case it tests again (None: none); the definition version, the runs and the reviews stay."""
    get_store()._execute_affected(
        sa.update(tables.test_cases).where(_equals(_c.case_id, case_id))
        .values(retest_of=retest_of, updated_by=updated_by, updated_at=now_iso()))
    return get_case(case_id)


def set_case_state(case_id: str, state: str, *, by: Optional[str] = None, at: Optional[str] = None) -> Optional[dict]:
    """Remove a case (its row and history stay) or make a removed case active again."""
    _choice(state, CASE_STATES, "state")
    now = at or now_iso()
    removed_at, removed_by = (now, by) if state == "removed" else (None, None)
    get_store()._execute_affected(
        sa.update(tables.test_cases).where(_equals(_c.case_id, case_id))
        .values(state=state, removed_at=removed_at, removed_by=removed_by, updated_by=by, updated_at=now))
    return get_case(case_id)


def get_case(case_id: str) -> Optional[dict]:
    return _one(sa.select(tables.test_cases).where(_equals(_c.case_id, case_id)))


def get_case_by_label(scenario_id: str, case_label: str) -> Optional[dict]:
    return _one(sa.select(tables.test_cases).where(_c.scenario_id == scenario_id, _c.case_label == case_label))


def list_cases(scenario_id: str, *, include_removed: bool = False) -> list[dict]:
    statement = sa.select(tables.test_cases).where(_c.scenario_id == scenario_id)
    if not include_removed:
        statement = statement.where(_c.state == "active")
    return _all(statement.order_by(_c.order_no, _c.case_label))


def list_flow_cases(flow_id: str) -> list[dict]:
    """The cases of every test card of the Flow, removed ones included: what tells which of them are the same case."""
    return _all(sa.select(_c.case_id, _c.scenario_id, _c.case_label, _c.title, _c.state, _c.retest_of, _s.node_key,
                          _s.title.label("scenario_title"))
                .join(tables.test_scenarios, _s.scenario_id == _c.scenario_id).where(_s.flow_id == flow_id)
                .order_by(_s.created_at, _c.scenario_id, _c.order_no, _c.case_label))


def get_case_version(case_id: str, definition_version: int) -> Optional[dict]:
    return _one(sa.select(tables.test_case_versions)
                .where(_v.case_id == case_id, _v.definition_version == int(definition_version)))


def list_case_versions(case_id: str) -> list[dict]:
    return _all(sa.select(tables.test_case_versions).where(_v.case_id == case_id).order_by(_v.definition_version))


# ── runs ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def insert_run(case_id: str, *, definition_version: int, actor_kind: str, actor_name: Optional[str] = None,
               actor_ref: Optional[str] = None, state: str = "running", attempt_id: Optional[str] = None,
               idempotency_key: Optional[str] = None, engine_job_id: Optional[str] = None, legacy_record: Any = None, started_at: Optional[str] = None,
               **result) -> tuple[dict, bool]:
    """One run of a case. ``(row, True)`` when stored, ``(the run stored with the same idempotency key, False)``
    when the key was used before. ``actor_ref``: who started it (the card token id, the person's user id). ``result``:
    the end fields of a run stored already ended (migration)."""
    _choice(actor_kind, ACTOR_KINDS, "actor_kind")
    _choice(state, RUN_STATES, "state")
    unknown = set(result) - set(_RUN_RESULT_FIELDS)
    if unknown:
        raise ValueError(f"not run result fields: {', '.join(sorted(unknown))}")
    case = get_case(case_id)
    if case is None:
        raise ValueError(f"no case {case_id}")
    row = {"exec_id": _new_id("tcx_"), "case_id": case_id, "scenario_id": case["scenario_id"],
           "definition_version": int(definition_version), "attempt_id": attempt_id, "actor_kind": actor_kind,
           "actor_name": actor_name, "actor_ref": actor_ref, "state": state, "engine_job_id": engine_job_id,
           "legacy_record": _dump(legacy_record), "idempotency_key": idempotency_key,
           "started_at": started_at or now_iso()}
    row.update({key: result.get(key) for key in _RUN_RESULT_FIELDS})
    row["basis_detail"] = _dump(row["basis_detail"])
    row["source_dirty"] = _flag(row["source_dirty"])
    store = get_store()
    with store.transaction():
        if _insert("test_case_runs", row, "fg_tcx_ins"):
            return get_run(row["exec_id"]), True
        existing = _current_one("SELECT * FROM test_case_runs WHERE case_id = ? AND idempotency_key = ?",
                                [case_id, idempotency_key])
    if existing is None:
        raise DuplicateKey(f"run {row['exec_id']} clashed without a run of the same key")
    return existing, False


def finish_run(exec_id: str, *, state: str, **result) -> Optional[dict]:
    """End a running run (compare-and-set from ``running``). None when it is not running any more."""
    _choice(state, RUN_END_STATES, "state")
    unknown = set(result) - set(_RUN_RESULT_FIELDS)
    if unknown:
        raise ValueError(f"not run result fields: {', '.join(sorted(unknown))}")
    sets = {"state": state, **result}
    sets.setdefault("finished_at", now_iso())
    if "basis_detail" in sets:
        sets["basis_detail"] = _dump(sets["basis_detail"])
    if "source_dirty" in sets:
        sets["source_dirty"] = _flag(sets["source_dirty"])
    affected = get_store()._execute_affected(
        sa.update(tables.test_case_runs).where(_equals(_r.exec_id, exec_id), _r.state == "running").values(sets))
    return get_run(exec_id) if affected else None


def get_run(exec_id: str) -> Optional[dict]:
    return _one(sa.select(tables.test_case_runs).where(_equals(_r.exec_id, exec_id)))


def list_runs(case_id: str, *, definition_version: Optional[int] = None) -> list[dict]:
    """Oldest first."""
    statement = sa.select(tables.test_case_runs).where(_r.case_id == case_id)
    if definition_version is not None:
        statement = statement.where(_r.definition_version == int(definition_version))
    return _all(statement.order_by(_r.started_at, _r.exec_id))


def list_scenario_runs(scenario_id: str, *, state: Optional[str] = None) -> list[dict]:
    statement = sa.select(tables.test_case_runs).where(_r.scenario_id == scenario_id)
    if state is not None:
        statement = statement.where(_r.state == state)
    return _all(statement.order_by(_r.started_at, _r.exec_id))


def list_flow_run_results(flow_id: str) -> list[dict]:
    """The runs of every test card of the Flow, oldest first, cancelled ones left out, without what they kept of
    their source: ``{case_id, exec_id, started_at, finished_at, outcome}``."""
    return _all(sa.select(_r.case_id, _r.exec_id, _r.started_at, _r.finished_at, _r.outcome)
                .join(tables.test_scenarios, _s.scenario_id == _r.scenario_id)
                .where(_s.flow_id == flow_id, _r.state != "cancelled").order_by(_r.started_at, _r.exec_id))


def list_flow_reviews(flow_id: str) -> list[dict]:
    """The verdicts on the cases of every test card of the Flow, oldest first, without what they kept of their source:
    ``{review_id, case_id, exec_id, verdict, created_at}``."""
    return _all(sa.select(_w.review_id, _w.case_id, _w.exec_id, _w.verdict, _w.created_at)
                .join(tables.test_scenarios, _s.scenario_id == _w.scenario_id)
                .where(_s.flow_id == flow_id).order_by(_w.created_at, _w.review_id))


def work_digest(scenario_id: str) -> str:
    """What the scenario's active cases are now: their definitions, titles and runs (cancelled ones left out).
    A case added, changed, removed or run again moves it; evidence, reviews, remarks and the case order do not."""
    runs: dict[str, list] = {}
    for run in get_store()._fetch_all(
            sa.select(_r.case_id, _r.exec_id, _r.state)
            .where(_r.scenario_id == scenario_id, _r.state != "cancelled").order_by(_r.exec_id)) or []:
        runs.setdefault(run["case_id"], []).append([run["exec_id"], run["state"]])
    cases = sorted([case["case_id"], int(case["definition_version"]), case["title"] or "", case["category"] or "",
                    runs.get(case["case_id"], [])] for case in list_cases(scenario_id))
    return hashlib.sha256(json.dumps(cases).encode("utf-8")).hexdigest()


def list_engine_job_runs(engine_job_id: str) -> list[dict]:
    return _all(sa.select(tables.test_case_runs).where(_equals(_r.engine_job_id, engine_job_id))
                .order_by(_r.started_at, _r.exec_id))


# ── evidence ───────────────────────────────────────────────────────────────────────────────────────────────────────

def insert_evidence(case_id: str, *, attachment_id: int, kind: str, created_by_kind: str,
                    exec_id: Optional[str] = None, content_sha256: Optional[str] = None,
                    created_by: Optional[str] = None, legacy_tag: Any = None,
                    at: Optional[str] = None) -> dict:
    """One evidence file of a case. With ``exec_id`` it is ``bound`` to that run, which must be a run of the case.
    Without it it is ``unbound``, which only migrated legacy evidence is: ``legacy_tag`` is then required."""
    _choice(kind, EVIDENCE_KINDS, "kind")
    _choice(created_by_kind, EVIDENCE_CREATORS, "created_by_kind")
    case = get_case(case_id)
    if case is None:
        raise ValueError(f"no case {case_id}")
    if exec_id is not None:
        run = get_run(exec_id)
        if run is None or run["case_id"] != case_id:
            raise ValueError(f"run {exec_id} is not a run of case {case_id}")
    elif legacy_tag is None:
        raise ValueError("evidence without a run is only migrated legacy evidence: legacy_tag is required")
    row = {"evidence_id": _new_id("tce_"), "scenario_id": case["scenario_id"], "case_id": case_id,
           "exec_id": exec_id, "link_state": "bound" if exec_id is not None else "unbound",
           "attachment_id": int(attachment_id), "kind": kind, "content_sha256": content_sha256,
           "created_by_kind": created_by_kind, "legacy_tag": _dump(legacy_tag), "state": "active",
           "created_by": created_by, "created_at": at or now_iso()}
    store = get_store()
    with store.transaction():
        store.insert_isolated(sa.insert(tables.test_case_evidence).values(row), None, "fg_tce_ins")
    return get_evidence(row["evidence_id"])


def get_evidence(evidence_id: str) -> Optional[dict]:
    return _one(sa.select(tables.test_case_evidence).where(_equals(_e.evidence_id, evidence_id)))


def list_run_evidence(exec_id: str) -> list[dict]:
    """The evidence bound to one run (never unbound evidence)."""
    return _all(sa.select(tables.test_case_evidence).where(_equals(_e.exec_id, exec_id), _e.link_state == "bound")
                .order_by(_e.created_at, _e.evidence_id))


def list_unbound_evidence(case_id: str) -> list[dict]:
    return _all(sa.select(tables.test_case_evidence).where(_e.case_id == case_id, _e.link_state == "unbound")
                .order_by(_e.created_at, _e.evidence_id))


def list_case_evidence(case_id: str) -> list[dict]:
    return _all(sa.select(tables.test_case_evidence).where(_e.case_id == case_id)
                .order_by(_e.created_at, _e.evidence_id))


def find_run_evidence(exec_id: str, content_sha256: str, *, kind: str, created_by_kind: str) -> Optional[dict]:
    """The active evidence of one run with these bytes, of this kind and from this kind of author, if any (the same
    bytes as another kind's file or another author's are their own evidence)."""
    return _one(sa.select(tables.test_case_evidence)
                .where(_equals(_e.exec_id, exec_id), _equals(_e.content_sha256, content_sha256), _e.kind == kind,
                       _e.created_by_kind == created_by_kind, _e.state == "active")
                .order_by(_e.created_at, _e.evidence_id))


def list_attachment_evidence(attachment_id: int) -> list[dict]:
    """The evidence rows kept in one attachment file."""
    return _all(sa.select(tables.test_case_evidence).where(_e.attachment_id == int(attachment_id))
                .order_by(_e.created_at, _e.evidence_id))


def set_evidence_state(evidence_id: str, from_states: Iterable[str], to_state: str) -> Optional[dict]:
    """Compare-and-set the evidence state; None when it is in none of ``from_states``."""
    _choice(to_state, EVIDENCE_STATES, "state")
    allowed = list(from_states)
    if not allowed:
        return None
    affected = get_store()._execute_affected(
        sa.update(tables.test_case_evidence).where(_equals(_e.evidence_id, evidence_id), _e.state.in_(allowed))
        .values(state=to_state))
    return get_evidence(evidence_id) if affected else None


def set_attachment_evidence_state(attachment_id: int, from_states: Iterable[str], to_state: str) -> list[dict]:
    """Compare-and-set the state of every evidence row of one attachment file; the rows that moved."""
    _choice(to_state, EVIDENCE_STATES, "state")
    moved = []
    for row in list_attachment_evidence(attachment_id):
        changed = set_evidence_state(row["evidence_id"], from_states, to_state)
        if changed is not None:
            moved.append(changed)
    return moved


# ── retried requests (migration 244) ───────────────────────────────────────────────────────────────────────────────

REQUEST_OPERATIONS = ("cases", "runs", "result", "evidence")


def get_request(scenario_id: str, operation: str, idempotency_key: str) -> Optional[dict]:
    row = get_store()._fetch_one(
        sa.select(tables.test_scenario_requests)
        .where(_q.scenario_id == scenario_id, _q.operation == operation, _q.idempotency_key == idempotency_key))
    if row is None:
        return None
    row = dict(row)
    row["result"] = json.loads(row["result"]) if row.get("result") else None
    return row


def insert_request(scenario_id: str, operation: str, idempotency_key: str, *, request_sha256: str,
                   result: Any) -> tuple[dict, bool]:
    """Keep what a keyed request stored. ``(row, True)`` when this call kept it, ``(the row kept with the same key,
    False)`` when a concurrent call with the key came first."""
    _choice(operation, REQUEST_OPERATIONS, "operation")
    row = {"scenario_id": scenario_id, "operation": operation, "idempotency_key": idempotency_key,
           "request_sha256": request_sha256, "result": _dump(result), "created_at": now_iso()}
    store = get_store()
    with store.transaction():
        if _insert("test_scenario_requests", row, "fg_tsr_ins"):
            return get_request(scenario_id, operation, idempotency_key), True
        existing = _current_one("SELECT scenario_id FROM test_scenario_requests WHERE scenario_id = ? "
                                "AND operation = ? AND idempotency_key = ?", [scenario_id, operation, idempotency_key])
    if existing is None:
        raise DuplicateKey(f"request {operation}/{idempotency_key} clashed without a stored request")
    return get_request(scenario_id, operation, idempotency_key), False


# ── reviews ────────────────────────────────────────────────────────────────────────────────────────────────────────

def insert_review(case_id: str, *, definition_version: int, verdict: str, reviewer_kind: str,
                  exec_id: Optional[str] = None, note: Optional[str] = None, reviewer_name: Optional[str] = None,
                  review_round_ref: Optional[str] = None, legacy_record: Any = None,
                  at: Optional[str] = None, judged_source: Any = None) -> dict:
    """One verdict on a case, added to its history. ``exec_id``: the run it judges (None: no run judged).
    ``judged_source``: the source it was given on (None: not measured), ``{run_tree, flow_tree, attempt, line}``: the
    tree the case runs on (None once its card ended) and the Flow's tree, each ``{commit, dirty, product_source}``,
    whether the first is a card attempt's, and ``{branch, commit}`` of the card's line when it is not the Flow's."""
    _choice(verdict, VERDICTS, "verdict")
    _choice(reviewer_kind, REVIEWER_KINDS, "reviewer_kind")
    case = get_case(case_id)
    if case is None:
        raise ValueError(f"no case {case_id}")
    if exec_id is not None:
        run = get_run(exec_id)
        if run is None or run["case_id"] != case_id:
            raise ValueError(f"run {exec_id} is not a run of case {case_id}")
    row = {"review_id": _new_id("tcrv_"), "case_id": case_id, "scenario_id": case["scenario_id"],
           "exec_id": exec_id, "definition_version": int(definition_version), "verdict": verdict, "note": note,
           "reviewer_kind": reviewer_kind, "reviewer_name": reviewer_name, "review_round_ref": review_round_ref,
           "legacy_record": _dump(legacy_record), "created_at": at or now_iso(), "judged_source": _dump(judged_source)}
    store = get_store()
    with store.transaction():
        store.insert_isolated(sa.insert(tables.test_case_reviews).values(row), None, "fg_tcrv_ins")
    return get_review(row["review_id"])


def get_review(review_id: str) -> Optional[dict]:
    return _one(sa.select(tables.test_case_reviews).where(_equals(_w.review_id, review_id)))


def list_reviews(case_id: str) -> list[dict]:
    return _all(sa.select(tables.test_case_reviews).where(_w.case_id == case_id)
                .order_by(_w.created_at, _w.review_id))


def hold_runs(exec_ids: Iterable[str]) -> None:
    """Hold the runs until the open transaction ends: another transaction that holds one of them waits, then reads
    what this one stored. The first statement of its transaction, so its reads are not older than the hold. SQLite has
    no row lock: an UPDATE that changes nothing takes the write lock."""
    store = get_store()
    for exec_id in sorted(set(exec_ids)):
        if store.dialect == SQLITE:
            store._execute(sa.update(tables.test_case_runs).where(_r.exec_id == exec_id).values(state=_r.state))
        else:
            store._fetch_one(sa.select(_r.exec_id).where(_r.exec_id == exec_id).with_for_update())


def list_run_reviews(exec_id: str) -> list[dict]:
    return _all(sa.select(tables.test_case_reviews).where(_equals(_w.exec_id, exec_id))
                .order_by(_w.created_at, _w.review_id))


def list_scenario_reviews(scenario_id: str) -> list[dict]:
    return _all(sa.select(tables.test_case_reviews).where(_w.scenario_id == scenario_id)
                .order_by(_w.created_at, _w.review_id))


# ── approval snapshots ─────────────────────────────────────────────────────────────────────────────────────────────

def insert_approval(scenario_id: str, *, change_seq: int, approval_kind: str, cases: list,
                    approved_by: Optional[str] = None, at: Optional[str] = None) -> dict:
    """Store an approval snapshot and make it the scenario's latest. A snapshot is never changed afterwards."""
    _choice(approval_kind, APPROVAL_KINDS, "approval_kind")
    now = at or now_iso()
    row = {"snapshot_id": _new_id("tsa_"), "scenario_id": scenario_id, "change_seq": int(change_seq),
           "approval_kind": approval_kind, "cases": _dump(list(cases)), "approved_by": approved_by,
           "approved_at": now}
    store = get_store()
    with store.transaction():
        store.insert_isolated(sa.insert(tables.test_scenario_approvals).values(row), None, "fg_tsa_ins")
        if not store._execute_affected(
                sa.update(tables.test_scenarios).where(_equals(_s.scenario_id, scenario_id))
                .values(approved_snapshot_id=row["snapshot_id"], updated_at=now_iso())):
            raise ValueError(f"no scenario {scenario_id}")
    return get_approval(row["snapshot_id"])


def get_approval(snapshot_id: str) -> Optional[dict]:
    return _one(sa.select(tables.test_scenario_approvals).where(_equals(_a.snapshot_id, snapshot_id)))


def list_approvals(scenario_id: str) -> list[dict]:
    return _all(sa.select(tables.test_scenario_approvals).where(_a.scenario_id == scenario_id)
                .order_by(_a.approved_at, _a.snapshot_id))
