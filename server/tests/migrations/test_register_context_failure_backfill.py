"""The boot-time backfill of ``ai_invoke_runs.register_errors`` into ``register_context_failures``.

Nothing is invented: an element without writer-shaped telemetry stays legacy evidence with no axis,
the source column is left as it was, and a second run adds nothing.
"""
import json

import pytest

from flowgate.infra.db.backfills.register_context_failure_backfill import (
    legacy_correlation_id,
    plan_all,
    plan_rows,
    run_register_context_failure_backfill,
)
from flowgate.workspace.document.repository import register_context_failures
from testkit import seed
from testkit.seed import migrations as migration_seed

LEGACY = {"status": 403, "reason": "mismatch", "turn": 2, "extra": "x"}
LIVE = {
    "status": 403, "code": "binding_mismatch", "reason": "group differs", "turn": 1, "axis": "group",
    "axes": ["group", "doc"], "boundary": "inbox", "correlation_id": "corr-1",
    "telemetry": {
        "correlation_id": "corr-1", "recorded_at": "2026-02-02T00:00:00+09:00", "action_scope_run": "edit",
        "action_scope_token": "edit", "project_token": "p1", "group_token_resolved": "g2",
        "doc_ref_token": "d1", "notes": "live note"},
}


def run_row(errors, **overrides) -> dict:
    row = {"run_id": "run1", "project_id": "p1", "group_id": "g1", "doc_ref": "d1",
           "register_errors": json.dumps(errors), "updated_at": "2026-02-03T04:05:06+09:00",
           "created_at": "2026-02-01T00:00:00+09:00"}
    row.update(overrides)
    return row


# ── planning rows from one run record ───────────────────────────────────────────────────────────

def test_element_without_telemetry_becomes_an_unclassified_legacy_row():
    rows = plan_rows(run_row([LEGACY]), set())

    assert len(rows) == 1
    row = rows[0]
    assert (row["boundary"], row["axis_first_mismatch"], row["axes_all_mismatches"]) == (
        "legacy_unclassified", None, None)
    assert (row["status"], row["turn"], row["reason"]) == (403, 2, "mismatch")
    assert (row["project_run"], row["group_run"], row["doc_ref_run"]) == ("p1", "g1", "d1")
    assert row["recorded_at"] == "2026-02-03T04:05:06+09:00"
    assert row["correlation_id"] == legacy_correlation_id("run1", 0, LEGACY)
    assert json.loads(row["notes"]) == {"legacy_source": "ai_invoke_runs.register_errors",
                                        "fields": {"extra": "x"}}


def test_element_with_writer_shaped_telemetry_keeps_its_boundary_and_axes():
    row = plan_rows(run_row([LIVE]), set())[0]

    assert (row["boundary"], row["axis_first_mismatch"], row["axes_all_mismatches"]) == (
        "inbox", "group", ["group", "doc"])
    assert (row["correlation_id"], row["code"], row["notes"]) == ("corr-1", "binding_mismatch", "live note")
    assert row["recorded_at"] == "2026-02-02T00:00:00+09:00"


def test_telemetry_whose_axes_disagree_falls_back_to_legacy():
    element = {**LIVE, "axes": ["doc", "group"]}

    row = plan_rows(run_row([element]), set())[0]

    assert (row["boundary"], row["axis_first_mismatch"], row["axes_all_mismatches"]) == (
        "legacy_unclassified", None, None)


def test_truncation_marker_and_non_object_elements_are_skipped():
    elements = [{"reason": "truncated", "dropped": 3}, "text", 5, LEGACY]

    rows = plan_rows(run_row(elements), set())

    assert [row["reason"] for row in rows] == ["mismatch"]


def test_element_already_stored_is_not_planned_again():
    existing = {("corr-1", "inbox")}

    assert plan_rows(run_row([LIVE]), existing) == []


def test_same_correlation_id_twice_in_one_run_plans_one_row():
    assert len(plan_rows(run_row([LIVE, dict(LIVE)]), set())) == 1


@pytest.mark.parametrize("overrides", [
    {"register_errors": "{not json"},
    {"register_errors": json.dumps({"not": "an array"})},
    {"group_id": None},
    {"run_id": ""},
], ids=["invalid-json", "not-an-array", "no-group-to-anchor", "no-run-id"])
def test_unusable_run_record_plans_nothing(overrides):
    assert plan_rows(run_row([LEGACY], **overrides), set()) == []


def test_legacy_correlation_id_depends_on_run_position_and_payload_only():
    first = legacy_correlation_id("run1", 0, LEGACY)

    assert first == legacy_correlation_id("run1", 0, dict(LEGACY))
    assert first.startswith("legacy_") and len(first) == len("legacy_") + 32
    assert len({first, legacy_correlation_id("run2", 0, LEGACY), legacy_correlation_id("run1", 1, LEGACY),
                legacy_correlation_id("run1", 0, {**LEGACY, "turn": 3})}) == 4


def test_row_the_table_would_refuse_is_dropped_and_the_others_are_kept():
    incomplete = {**LIVE, "correlation_id": "corr-2", "telemetry": {"correlation_id": "corr-2"}}

    assert len(plan_rows(run_row([incomplete, LEGACY]), set())) == 2
    assert len(plan_all([run_row([incomplete, LEGACY])], set())) == 1


@pytest.mark.parametrize("count,named", [
    (1, "run0"), (5, "run0, run1, run2, run3, run4"), (6, "run0, run1, run2, run3, run4, ..."),
])
def test_runs_with_nothing_to_anchor_share_one_log_line(caplog, count, named):
    rows = [run_row([LEGACY], run_id=f"run{number}", group_id=None) for number in range(count)]

    assert len(plan_all([*rows, run_row([LEGACY], run_id="kept")], set())) == 1

    assert [entry.getMessage() for entry in caplog.records if "register backfill" in entry.getMessage()] == [
        f"register backfill: {count} run(s) have no project/group/doc to anchor: {named}"]


# ── the run against the live database ───────────────────────────────────────────────────────────

@pytest.fixture
def finished_run(store):
    """A finished run whose register_errors hold a legacy element, a live one and bookkeeping noise."""
    owner = seed.users.create_admin()
    flow = seed.flows.create_flow(seed.projects.create_project(owner))
    document = seed.documents.create_document(flow, owner)
    errors = [LEGACY, {**LIVE, "telemetry": {**LIVE["telemetry"], "project_token": flow["project_id"]}},
              {"reason": "truncated", "dropped": 4}, "text"]
    return migration_seed.add_finished_run(flow, document, errors), errors


def backfill(store) -> int:
    return run_register_context_failure_backfill(migration_seed.store_backend(store))


def test_run_stores_a_row_per_usable_element(store, finished_run):
    run_id, _errors = finished_run

    assert backfill(store) == 2

    rows = register_context_failures.list_by_run(run_id)
    assert {row["boundary"] for row in rows} == {"legacy_unclassified", "inbox"}
    live = next(row for row in rows if row["boundary"] == "inbox")
    assert (live["correlation_id"], live["axis_first_mismatch"], live["axes_all_mismatches"]) == (
        "corr-1", "group", ["group", "doc"])


def test_second_run_adds_nothing(store, finished_run):
    run_id, _errors = finished_run
    backfill(store)

    assert backfill(store) == 0
    assert register_context_failures.count_for_run(run_id) == 2


def test_source_column_is_left_as_it_was(store, finished_run):
    run_id, errors = finished_run
    before = migration_seed.stored_register_errors(store, run_id)

    backfill(store)

    assert migration_seed.stored_register_errors(store, run_id) == before
    assert len(before) == len(errors)


def test_run_with_nothing_to_expand_offers_no_rows(store):
    assert backfill(store) == 0
