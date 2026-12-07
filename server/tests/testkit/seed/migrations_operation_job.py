"""Rows of an installation that has applied the operation_job files before migration 211.

Migration 211 widens the ``kind`` CHECK of ``operation_job`` by rebuilding the table, so the rows
here are what the rebuild has to keep: jobs, a table that references them, and the indexes.
"""
from __future__ import annotations

import hashlib

KIND_FILE = "211_operation_job_git_execution_kind.sql"
PROJECT_ID = "p_job"
STAMP = "2026-01-01T00:00:00Z"

# job id -> (kind the file before 211 allows, status)
OLD_JOBS = {"old-pending": ("base_publish", "pending"), "old-done": ("gate_cleanup", "succeeded")}

INDEXES = ("idx_job_request", "idx_job_claim", "idx_job_lease", "idx_job_lease_owner", "idx_job_blocked",
           "idx_job_group")


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def add_operation_job(scratch, job_id: str, kind: str, status: str = "pending") -> None:
    scratch.execute(
        "INSERT INTO operation_job (job_id, kind, project_id, request_key, request_key_hash, request_fingerprint, "
        "status, available_at, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [job_id, kind, PROJECT_ID, job_id, _hash(job_id), _hash("fingerprint-" + job_id), status, STAMP, STAMP,
         STAMP])


def seed_operation_jobs(scratch) -> None:
    """Jobs of the old kinds and a table whose rows reference them (a rebuild must not orphan them)."""
    scratch.add_project(PROJECT_ID)
    for job_id, (kind, status) in OLD_JOBS.items():
        add_operation_job(scratch, job_id, kind, status)
    scratch.execute("CREATE TABLE job_dependent (job_id TEXT REFERENCES operation_job(job_id))")
    for job_id in OLD_JOBS:
        scratch.execute("INSERT INTO job_dependent (job_id) VALUES (?)", [job_id])


def stored_jobs(scratch) -> list[tuple]:
    """Every job of the probe project as ``(job_id, kind, status, request_key_hash, request_fingerprint)``."""
    rows = scratch.query("SELECT job_id, kind, status, request_key_hash, request_fingerprint FROM operation_job "
                         "WHERE project_id = ? ORDER BY job_id", [PROJECT_ID])
    return [(row["job_id"], row["kind"], row["status"], row["request_key_hash"], row["request_fingerprint"])
            for row in rows]


def expected_old_jobs() -> list[tuple]:
    return sorted((job_id, kind, status, _hash(job_id), _hash("fingerprint-" + job_id))
                  for job_id, (kind, status) in OLD_JOBS.items())


def referencing_job_ids(scratch) -> list[str]:
    return sorted(row["job_id"] for row in scratch.query("SELECT job_id FROM job_dependent"))
