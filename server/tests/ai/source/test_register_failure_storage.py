"""Batches of binding failures in ``register_context_failures``: one row per (correlation id, boundary), all or nothing.

The flush a run does when it ends is tested through a real run in ``test_register_failure_run_end.py``; here the
batch write itself is checked: a relaxed axis, the unique key, filtering and the rollback of a bad batch.
"""
import pytest

from flowgate.ai.source import register_binding as binding
from flowgate.workspace.document.repository import register_context_failures as failures
from testkit import seed
from testkit.seed import ai_source as source_seed

RECORDED_AT = "2026-09-01T00:00:00+09:00"


@pytest.fixture
def run(storage_root, admin_user):
    flow = seed.flows.create_flow(seed.projects.create_project(admin_user))
    return source_seed.create_cli_run(flow, admin_user)


def rejection(run, axes, correlation_id, boundary="inbox", **extra):
    """A binding failure record of the run's context, as the register boundary builds it."""
    project, group, doc = run["flow"]["project_id"], run["flow"]["group_id"], run["document"]["doc_id"]
    return binding.failure_record(
        boundary=boundary, axes=axes, run_context=binding.canonical_context("new", project, group, doc),
        token_context=binding.canonical_context("edit", project, group, doc), correlation_id=correlation_id, **extra)


def store(run, *errors):
    """Store the failures among ``errors`` the way the run's finalize does; returns the rows offered."""
    fallback = {"project_id": run["flow"]["project_id"], "group_id": run["flow"]["group_id"],
                "doc_ref": run["document"]["doc_id"]}
    rows = failures.rows_from_run_errors(run["run_id"], errors, recorded_at=RECORDED_AT, fallback=fallback)
    return failures.insert_many(rows)


def test_a_relaxed_doc_axis_failure_is_stored_as_relaxed(run):
    store(run, rejection(run, ["doc"], "corr-relaxed", binding_relaxed=True))

    (row,) = failures.list_by_run(run["run_id"])

    assert (row["binding_relaxed"], row["relaxed_axis"], row["axis_first_mismatch"]) == (True, "doc", "doc")


def test_storing_the_same_failures_again_adds_nothing(run):
    first, second = rejection(run, ["action"], "corr-1"), rejection(run, ["project"], "corr-2")
    store(run, first, second)

    store(run, first, second)

    assert failures.count_for_run(run["run_id"]) == 2
    assert failures.existing_keys(run["run_id"]) == {("corr-1", "inbox"), ("corr-2", "inbox")}


def test_the_same_correlation_id_on_another_boundary_is_its_own_row(run):
    store(run, rejection(run, ["action"], "corr-1"), rejection(run, ["action"], "corr-1", boundary="register_dispatch"))

    assert failures.existing_keys(run["run_id"]) == {("corr-1", "inbox"), ("corr-1", "register_dispatch")}


def test_an_ordinary_registration_error_is_not_stored_as_a_binding_failure(run):
    assert store(run, {"status": 409, "reason": "dup_body", "turn": 1}, rejection(run, ["action"], "corr-1")) == 1

    assert failures.count_for_run(run["run_id"]) == 1


def test_a_row_that_breaks_the_table_contract_stores_nothing_of_its_batch(run):
    good, bad = rejection(run, ["group"], "corr-good"), rejection(run, ["group"], "corr-bad")
    bad["telemetry"]["axes_all_mismatches"] = ["doc"]

    with pytest.raises(failures.RegisterFailureError):
        store(run, good, bad)

    assert failures.count_for_run(run["run_id"]) == 0
