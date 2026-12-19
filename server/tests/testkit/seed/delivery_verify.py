"""Test-scenario (TS) documents with a real file body for the delivery/verify tests.

    from testkit.seed import delivery_verify
    delivery_verify.source_mirror(project)                    # the project's source folder a legacy run needs
    delivery_verify.create_ts(flow, owner, LEGACY_BODY)       # approved TS document whose file holds the body
    delivery_verify.create_ts(flow, owner, SPEC_BODY, approved=False)

The builders write the body under the per-test storage root, so they need ``store`` and ``storage_root``.
"""
from __future__ import annotations

import itertools

LEGACY_BODY = """---
title: Legacy scenario
---

# Legacy scenario

## Test Cases

### TC-1: echo works
- cmd: `echo ok`
- expect: prints ok
"""

SPEC_BODY = """---
test_contract_version: 2
---

# Specification scenario

## Test Specification

### TC-001: manual check
- procedure: open the screen
- expected: the screen opens
- check: manual
- checker: human
"""

_numbers = itertools.count(100)


def source_mirror(project: dict, branch: str = "main"):
    """Create the project's source folder (what provisioning clones) and return it."""
    from flowgate.infra.storage import paths

    root = paths.src_root(project["project_name"], branch)
    root.mkdir(parents=True, exist_ok=True)
    return root


def create_ts(flow: dict, owner: dict, body: str = LEGACY_BODY, *, approved: bool = True,
              title: str = "Scenario") -> dict:
    """A TS document of ``flow`` whose file holds ``body``; ``approved`` sets its review status to approved."""
    from flowgate.infra.storage import paths
    from flowgate.workspace.document.repository import documents as stored
    from testkit.seed import documents

    number = next(_numbers)
    path = paths.document_path(
        project_id=flow["project_id"], group_code=flow["group_id"], doc_code=f"TS{number:03d}",
        filename="scenario.md", module=flow.get("module") or "none", branch="main")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    doc = documents.create_document(flow, owner, type_code="TS", title=title, seq=number,
                                    file_path=paths.to_storage_relative(path, flow["project_id"]))
    if approved:
        doc = stored.update(doc["doc_id"], {"doc_review_status": "approved"}) or doc
    return doc


def rewrite_body(doc: dict, body: str) -> None:
    """Replace the text of a TS document's file."""
    from flowgate.infra.storage import paths

    path = paths.resolve_storage_path(doc["file_path"], doc["project_id"], branch="main")
    path.write_text(body, encoding="utf-8")


SPEC_ASSET_BODY = """---
test_contract_version: 2
---

# Specification with an asset

## Test Specification

### TC-001: manual check
- procedure: open the screen
- expected: the screen opens
- check: manual
- checker: human
- test_assets: tests/data/sample.json
"""


def write_source(root, relative: str, text: str):
    """Write a file of the project's source folder ``root``; return its path."""
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


SPEC_AUTO_BODY = """---
test_contract_version: 2
---

# Specification with an automated case

## Test Specification

### TC-001: manual check
- procedure: open the screen
- expected: the screen opens
- check: manual
- checker: human

### TC-002: automated check
- procedure: run the test file
- expected: the test passes
- check: code
- run_command: pytest -q tests/test_sample.py
"""


def save_again(ts: dict) -> dict:
    """The TS saved a second time: its revision number moves on (a run queued before it no longer matches)."""
    from flowgate.workspace.document.repository import documents as stored

    current = stored.get_by_id(ts["doc_id"])
    return stored.update(ts["doc_id"], {"revision_no": int(current.get("revision_no") or 0) + 1}) or current


def dispose_group(flow: dict, owner: dict) -> dict:
    """Discard the Flow the way the workflow does: a file-less ``DC`` document marks the group as disposed."""
    from testkit.seed import documents

    return documents.create_document(flow, owner, type_code="DC", title="Discard")


def make_run(ts: dict, state: str = "running") -> dict:
    """A run row of ``ts`` in ``state``, written through the run store.

    ``running``: queued, no worker took it. ``picked``: a worker took it. ``cancelling`` / ``cancelled``: a cancel
    in flight / done. ``passed`` / ``failed``: ended. ``failure_origin_pending``: failed and waiting for the
    failure-origin review.
    """
    from flowgate.delivery.verify.repository import ts_runs

    run = ts_runs.insert_run(
        doc_id=ts["doc_id"], revision_no=ts.get("revision_no") or 0, triggered_via="ui", runner_id="system",
        cases=[{"kind": "case", "case_no": "TC-1", "title": "echo works", "cmd": "echo ok", "expect": "ok"}])
    run_id = run["run_id"]
    if state == "picked":
        ts_runs.pick_next_running()
    elif state in ("cancelling", "cancelled"):
        ts_runs.cas_running_to_cancelling(run_id)
        if state == "cancelled":
            ts_runs.cas_cancelling_to_cancelled(run_id)
    elif state in ("passed", "failed", "failure_origin_pending"):
        failed = state != "passed"
        ts_runs.finish_run(run_id=run_id, status="failed" if failed else "passed",
                           case_passed=0 if failed else 1, case_failed=1 if failed else 0)
        if state == "failure_origin_pending":
            ts_runs.set_failure_origin_pending(run_id)
    return ts_runs.get_run(run_id)


def bound_evidence_without_run(scenario_id: str, case_id: str, evidence_id: str) -> None:
    """Write a ``bound`` evidence row with no run straight to the table, past the store's own check: the table's
    constraint is what refuses it."""
    from flowgate.infra.db.connection import get_store

    store = get_store()
    with store.transaction():
        store._execute(
            "INSERT INTO test_case_evidence (evidence_id, scenario_id, case_id, exec_id, link_state, attachment_id, "
            "kind, created_by_kind, state, created_at) "
            "VALUES (?, ?, ?, NULL, 'bound', 1, 'log', 'server', 'active', '2026-12-19T00:00:00')",
            [evidence_id, scenario_id, case_id])
