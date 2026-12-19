"""A test card whose scenario is still a TS written in the document era, with what the document path left: revision
backups, result records (with carried and reviewed case cells), execution runs, tagged evidence files and remarks.

    from testkit.seed import scenario_migration as legacy
    ts = legacy.card_ts(flow, card, user, [BODY_1, BODY_2])          # revision 1 kept as a backup, 2 is the body
    run = legacy.execution(ts, 1, ["TC-002"], exit_codes={"TC-002": 0})
    legacy.record(ts, 1, [legacy.cell("TC-002", "PASS")], execution=run)
"""
from __future__ import annotations

import io
import json


def card_ts(flow: dict, node: dict, user: dict, bodies: list[str], *, approved: bool = False) -> dict:
    """A contract-2 TS on the test card ``node``'s scenario line: ``bodies[-1]`` is its body, each earlier body is the
    backup of its revision (1, 2, ...)."""
    from flowgate.flow.card.documents import lines
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
    from flowgate.infra.storage import paths
    from flowgate.workspace.document.repository import document_revisions, documents
    from testkit.seed import delivery_verify

    doc = delivery_verify.create_ts(flow, user, bodies[-1], approved=approved)
    body = paths.resolve_storage_path(doc["file_path"], doc["project_id"], branch="main")
    for number, text in enumerate(bodies[:-1], 1):
        backup = body.parent / "revisions" / f"{doc['doc_id']}.r{number}.md"
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_text(text, encoding="utf-8")
        document_revisions.create({"doc_id": doc["doc_id"], "revision_no": number,
                                   "backup_path": paths.to_storage_relative(backup, doc["project_id"]),
                                   "edit_reason": "user_comment", "created_by": user["user_id"],
                                   "created_at": f"2026-12-0{number}T00:00:00+09:00"})
    documents.update(doc["doc_id"], {"revision_no": len(bodies)})
    with_flow_guard(flow["group_id"], lambda: lines.adopt_result(flow["group_id"], node["node_key"], doc["doc_id"]))
    return documents.get_by_id(doc["doc_id"])


def execution(ts: dict, revision_no: int, case_ids: list[str], *, exit_codes: dict | None = None) -> dict:
    """An ended server execution of ``case_ids`` (``run_kind`` spec_execution) with each case's exit code."""
    from flowgate.delivery.verify.repository import ts_runs

    run = ts_runs.insert_run(
        doc_id=ts["doc_id"], revision_no=revision_no, triggered_via="token", runner_id="system",
        cases=[{"kind": "case", "case_no": case_id, "title": case_id, "cmd": "", "expect": ""} for case_id in case_ids],
        contract_version=2, result_meta=json.dumps({"run_kind": "spec_execution", "selected_case_ids": case_ids,
                                                    "spec_cases": []}))
    for row in ts_runs.list_cases(run["run_id"]):
        code = (exit_codes or {}).get(row["case_no"])
        ts_runs.update_case_observation(case_id=row["id"], exit_code=code, duration_ms=12, output_tail="tail")
        ts_runs.set_execution_case_result(case_row_id=row["id"], status="PASS" if code == 0 else "FAIL",
                                          actual=None, case_meta="{}")
    ts_runs.finish_run(run_id=run["run_id"], status="passed")
    return ts_runs.get_run(run["run_id"])


def cell(case_id: str, status: str = "NOT_RUN", **meta) -> dict:
    """One case cell of a result record; ``meta`` holds its stored keys (``carried_from_run_id``, ``review_result``,
    ``result_origin`` ...)."""
    return {"case_id": case_id, "title": case_id, "status": status, **meta}


def record(ts: dict, revision_no: int, cells: list[dict], *, execution: dict | None = None) -> dict:
    """A contract-2 result record of revision ``revision_no``; ``execution``: the server run it came from."""
    from flowgate.delivery.verify.repository import ts_runs
    from flowgate.delivery.verify.runs import spec

    meta = {"execution_run_id": execution["run_id"]} if execution else {}
    return ts_runs.insert_spec_run(
        doc_id=ts["doc_id"], revision_no=revision_no, triggered_via="token", runner_id="worker", rows=cells,
        status="failed", overall="FAIL", result_meta=json.dumps(meta), case_passed=0, case_failed=0, error=None,
        locale="ko", case_meta=[spec.case_row_to_meta(item) for item in cells])


def evidence(flow: dict, ts: dict, user: dict, case_id: str, kind: str, attempt, name: str) -> dict:
    """A Flow attachment tagged as the TS's evidence (``test_evidence``), as an earlier revision left it: the tag may
    name a case the body no longer has; ``attempt`` None leaves it out."""
    from starlette.datastructures import UploadFile
    from flowgate.delivery.verify.runs import spec
    from flowgate.workspace.document.attachments import flow as flow_files
    from flowgate.workspace.document.attachments.registry import registry_set_test_evidence

    tag = {"ts_doc_id": ts["doc_id"], "case_id": case_id, "kind": kind}
    if attempt is not None:
        tag["attempt"] = attempt
    present = spec.parse_spec(_body(ts))["cases"][0]["case_id"]
    part = UploadFile(filename=name, file=io.BytesIO(f"{name} of {case_id}".encode()))
    try:
        saved = flow_files.upload(flow["group_id"], part, {"user_id": user["user_id"], "is_admin": True},
                                  "keep_both", test_evidence={**tag, "case_id": present, "attempt": 1})
    finally:
        part.file.close()
    row = flow_files.find(flow["group_id"], saved["key"])
    registry_set_test_evidence(row["doc_id"], row["filename"], json.dumps(tag), row["uploaded_at"])
    return flow_files.find(flow["group_id"], saved["key"])


def _body(ts: dict) -> str:
    from flowgate.infra.storage import paths

    return paths.resolve_storage_path(ts["file_path"], ts["project_id"], branch="main").read_text(encoding="utf-8")


def remark(ts: dict, case_id: str, body: str = "the list is unsorted") -> dict:
    from flowgate.delivery.verify.repository import ts_case_remarks

    return ts_case_remarks.insert(doc_id=ts["doc_id"], case_id=case_id, author_kind="ai", author_name="worker",
                                  phase="case_write", body=body)
