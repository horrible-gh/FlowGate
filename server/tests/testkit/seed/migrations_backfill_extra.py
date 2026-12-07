"""Rows for the backfill checks the shared backfill rows do not hold.

``testkit.seed.migrations`` seeds the representative rows of the 034 review-status and 082 document-origin
backfills. These add the rest: every status the check allows, a manual document with a status, a legacy
empty-string status, and AI runs whose provider name is empty or whose document already holds half an origin.
"""
from __future__ import annotations

from testkit.seed.migrations import Scratch

REVIEW_PROJECT = "p_review_extra"
ORIGIN_PROJECT = "p_origin_extra"
ORIGIN_GROUP = "g_origin_extra"
STAMP = "2026-01-01T00:00:00Z"

# The statuses the check of migration 027 allows.
ALLOWED_STATUSES = ("pending_review", "approved", "rejected", "revised", "wf_in_progress", "wf_done")

# doc_id -> (type_code, status before): rows 034 must leave exactly as they are.
KEPT_DOCUMENTS = {f"kept-{status}": ("NR", status) for status in ALLOWED_STATUSES}
KEPT_DOCUMENTS["kept-manual-approved"] = ("M", "approved")

# doc_id -> type_code: rows with no status that 034 fills with pending_review.
FILLED_DOCUMENTS = {"fill-note": "NR", "fill-design": "DS"}

EMPTY_STATUS_DOCUMENT = "legacy-empty-status"

# doc_id -> origin after 082 (None: left empty)
ORIGIN_EXPECTED = {
    "ox-half": (None, "run_partial"),
    "ox-empty-name": None,
    "ox-named": ("Provider Named", "run_named"),
}


def seed_review_rows(scratch: Scratch) -> None:
    scratch.add_project(REVIEW_PROJECT)
    rows = [(doc_id, type_code, status) for doc_id, (type_code, status) in KEPT_DOCUMENTS.items()]
    rows += [(doc_id, type_code, None) for doc_id, type_code in FILLED_DOCUMENTS.items()]
    for seq, (doc_id, type_code, status) in enumerate(rows, start=1):
        scratch.add_backfill_document(REVIEW_PROJECT, doc_id, seq, type_code, review_status=status)


def seed_empty_status_row(scratch: Scratch) -> None:
    """A document whose status is the empty string, as only a database from before the check can hold.

    SQLite is told to skip its CHECK rules for this one write, because the current schema refuses the value.
    """
    scratch.add_project(REVIEW_PROJECT)
    scratch.execute("PRAGMA ignore_check_constraints = ON")
    try:
        scratch.add_backfill_document(REVIEW_PROJECT, EMPTY_STATUS_DOCUMENT, 1, "NR", review_status="")
    finally:
        scratch.execute("PRAGMA ignore_check_constraints = OFF")


def review_rows(scratch: Scratch) -> dict:
    """doc_id -> (status, updated_at) of the documents this module seeded."""
    rows = scratch.query("SELECT doc_id, doc_review_status, updated_at FROM documents WHERE project_id = ?",
                         [REVIEW_PROJECT])
    return {row["doc_id"]: (row["doc_review_status"], row["updated_at"]) for row in rows}


def seed_origin_rows(scratch: Scratch) -> None:
    scratch.add_project(ORIGIN_PROJECT)
    scratch.add_group(ORIGIN_PROJECT, ORIGIN_GROUP, "OPEN")
    for seq, doc_id in enumerate(ORIGIN_EXPECTED, start=1):
        scratch.add_backfill_document(ORIGIN_PROJECT, doc_id, seq, "T")
    scratch.set_document_origin("ox-half", None, "run_partial")

    def run(run_id, provider, doc_id, finished_at):
        scratch.add_ai_run(ORIGIN_PROJECT, ORIGIN_GROUP, run_id, provider_name=provider, reached_doc_ids=[doc_id],
                           finished_at=finished_at)

    run("run_half", "Provider Half", "ox-half", "2026-01-01T00:00:00Z")
    run("run_empty", "", "ox-empty-name", "2026-01-02T00:00:00Z")
    run("run_named", "Provider Named", "ox-named", "2026-01-03T00:00:00Z")


def origin_rows(scratch: Scratch) -> dict:
    """doc_id -> (provider name, run id), or None when both are empty."""
    rows = scratch.query("SELECT doc_id, origin_provider_name AS provider, origin_ai_run_id AS run_id "
                         "FROM documents WHERE project_id = ?", [ORIGIN_PROJECT])
    return {row["doc_id"]: None if row["provider"] is None and row["run_id"] is None
            else (row["provider"], row["run_id"]) for row in rows}
