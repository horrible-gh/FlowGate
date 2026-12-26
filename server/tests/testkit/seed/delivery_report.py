"""Documents and records for the delivery/report tests: TR and TR2 documents, card reflections, Self-check runs.

    from testkit.seed import delivery_report
    delivery_report.create_tr(flow, owner)                       # a TR (report) document
    delivery_report.create_tr2(flow, owner)                      # a TR2 proposal stored as its canonical file
    delivery_report.create_tr2(flow, owner, state="missing")     # registered, file gone ("corrupt", "invalid", "unregistered")
    delivery_report.record_reflection(flow, node_key, path="a.py", before=b"x\\n", after=b"y\\n")
    delivery_report.tr_run(flow, tr, "queued")                   # a Self-check run row in a state
    delivery_report.card_run(flow, tr, node_key, "running")      # ... of a card's Graph attempt

The builders call the server's own services and stores; they need ``store`` and ``storage_root``.
"""
from __future__ import annotations

import base64
import itertools
import uuid

_numbers = itertools.count(200)
BASELINE = "sha256:" + "0" * 64


def create_tr(flow: dict, owner: dict, *, title: str = "Report") -> dict:
    """A TR document row of ``flow``."""
    from testkit.seed import documents

    return documents.create_document(flow, owner, type_code="TR", title=title, seq=next(_numbers))


def tr2_body(flow: dict) -> dict:
    """The canonical TR2 body: no edit, one deferred item ``d1``."""
    return {
        "tr2_version": 1,
        "source_t2_doc_id": f"{flow['group_id']}.0001-T2",
        "baseline_fingerprint": BASELINE,
        "edit_spec": {
            "termination": "needs_more_work", "edits": [],
            "deferred": [{"id": "d1", "reason": "needs_runtime", "rationale": "needs a running server"}],
            "gate": {"commands": [], "apply": False},
        },
    }


def create_tr2(flow: dict, owner: dict, *, state: str = "canonical", body: dict | None = None) -> dict:
    """A TR2 document; ``state`` is how its proposal file is stored.

    ``canonical``: valid body at the canonical file (``body`` replaces the default one). ``missing``: registered,
    no file. ``corrupt``: not JSON. ``invalid``: JSON that is not a TR2 body. ``unregistered``: no file
    registered at all.
    """
    from flowgate.delivery.report.tr2 import service as tr2
    from flowgate.workspace.document.repository import documents as stored
    from testkit.seed import documents

    doc = documents.create_document(flow, owner, type_code="TR2", title="Proposal", seq=next(_numbers))
    if state == "unregistered":
        return doc
    path = tr2.canonical_path_for_doc(doc)
    if state != "missing":
        path.parent.mkdir(parents=True, exist_ok=True)
        text = {"canonical": tr2.dumps(body or tr2_body(flow)), "corrupt": "not json {", "invalid": '{"a": 1}'}[state]
        path.write_text(text, encoding="utf-8")
    return stored.update(doc["doc_id"], {"file_path": tr2.canonical_relative_path(doc)}) or doc


def disable_self_check(project: dict) -> None:
    """Turn the project's Self-check admission off."""
    from flowgate.workspace.project.repository import projects

    projects.upsert_settings(project["project_id"], {"tr_self_check_enabled": False})


def record_reflection(flow: dict, node_key: str, *, path: str = "src/app.py", before: bytes | None = b"old\n",
                      after: bytes | None = b"new\n", commit_sha: str = "a" * 40, kind: str = "work") -> dict:
    """Store one reflection of a card with one file; return ``{"row", "file_id"}`` (``before`` / ``after`` None = no side)."""
    from flowgate.delivery.report.reflection import store

    project_id = flow["project_id"]
    side = {}
    for name, data in (("before", before), ("after", after)):
        side[name + "_sha256"] = store.put_blob(project_id, data) if data is not None else None
        side[name + "_size"] = len(data) if data is not None else None
    change = "A" if before is None else ("D" if after is None else "M")
    item = {"path": path, "path_b64": base64.b64encode(path.encode("utf-8")).decode("ascii"),
            "change_type": change, "is_binary": False, **side}
    row = store.insert(project_id=project_id, group_id=flow["group_id"], node_key=node_key, commit_sha=commit_sha,
                       parent_sha=None, commit_kind=kind, status="recorded", error_code=None, subject="change",
                       doc_id=None, attempt_id=None, files=[item])
    file_id = store.files_of([int(row["id"])])[0]["id"]
    return {"row": row, "file_id": int(file_id)}




def edit_body(flow: dict, root, *, file: str = "README.md", drift: bool = False) -> dict:
    """A ready TR2 body with one edit (``hello`` -> ``hello world``) of ``file`` under ``root``.

    The baseline is the live fingerprint of the target; ``drift=True`` writes a baseline that no source has.
    """
    from flowgate.delivery.report.tr2 import service as tr2

    body = tr2_body(flow)
    spec = body["edit_spec"]
    spec["termination"] = "ready_to_apply"
    spec["edits"] = [{"id": "e1", "file": file, "anchor_old": "hello", "replacement_new": "hello world",
                      "rationale": "greet", "confidence": "high"}]
    body["baseline_fingerprint"] = BASELINE if drift else tr2.target_fingerprint(spec, root)
    return body


def save_snapshot(doc: dict, body: dict) -> int:
    """Store the saved revision of a TR2 document the way a save leaves it; return its revision number."""
    from flowgate.delivery.report.tr2 import service as tr2
    from flowgate.infra.storage import paths
    from flowgate.workspace.document.repository import document_revisions, documents as stored

    current = stored.get_by_id(doc["doc_id"])
    revision_no = int(current.get("revision_no") or 0) or 1
    if revision_no != current.get("revision_no"):
        stored.update(doc["doc_id"], {"revision_no": revision_no})
        current = stored.get_by_id(doc["doc_id"])
    path = tr2.snapshot_path(current, revision_no)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(tr2.dumps(body), encoding="utf-8")
    document_revisions.create({
        "doc_id": doc["doc_id"], "revision_no": revision_no, "edit_reason": tr2.ORIGIN_HUMAN,
        "backup_path": paths.to_storage_relative(path, current["project_id"]),
        "created_by": current.get("owner_id") or "system"})
    return revision_no


def draft_owner(flow: dict, owner: dict) -> dict:
    """A TR(new) worker token: its document is a workflow root whose next step is a TR. Returns the issue result."""
    from flowgate.flow.workflow.repository import workflow_sequences as sequences
    from testkit.seed import documents, tokens

    root = documents.create_document(flow, owner, type_code="R", title="Root", seq=next(_numbers))
    if sequences.get_sequence_by_doc_id(root["doc_id"]) is None:
        sequences.insert_sequence(root["doc_id"])
    sequence = sequences.get_sequence_by_doc_id(root["doc_id"])
    if not sequences.get_sequence_items(sequence["id"]):
        sequences.insert_sequence_item(sequence["id"], 1, "TR", "Report", "R", 0)
    return tokens.issue_worker_token(root, owner, action_scope="new")


def _insert_run(flow: dict, tr: dict, status: str, attempt_id: str | None, queue_key: str,
                owner_instance_id: str | None = None) -> dict:
    from flowgate.delivery.report.repository import tr_self_check_runs as runs

    run_id = f"scr_{uuid.uuid4().hex[:12]}"
    common = ("1", "pytest", ["-q"], "/bin/pytest", "pytest", "venv", ".", 60, ["PATH"])
    if status == "queued":
        runs.create_queued(flow["project_id"], flow["group_id"], tr["doc_id"], None, *common, run_id=run_id,
                           snapshot_path="", queue_key=queue_key, attempt_id=attempt_id)
    else:
        runs.create_pending(flow["project_id"], flow["group_id"], tr["doc_id"], None, *common, run_id=run_id,
                            attempt_id=attempt_id, owner_instance_id=owner_instance_id)
    return {"run_id": run_id}


def tr_run(flow: dict, tr: dict, state: str = "running", *, attempt_id: str | None = None,
           queue_key: str | None = None, cancel_requested: bool = False, owner: str | None = None) -> dict:
    """A Self-check run row of ``tr`` in ``state``, written through the run store; return the stored row.

    ``queued``, ``pending``, ``running``; ended: ``completed``, ``failed``, ``cancelled``;
    ``recovery_incomplete``: running, fenced and held without proof (what a restart leaves behind).

    ``owner`` names the server that runs it: ``None`` = not recorded; ``self`` = this process; ``live`` = another
    server that is alive; ``dead`` = a server whose process is gone (the run records that process as its target);
    ``unregistered`` = an owner id that no server record carries.
    """
    from flowgate.delivery.report.repository import tr_self_check_runs as runs

    instance_id, pid = _owner_instance(owner)
    made = _insert_run(flow, tr, "queued" if state in ("queued", "cancelled") else "pending", attempt_id,
                       queue_key or f"{flow['group_id']}:{tr['doc_id']}", instance_id)
    run_id = made["run_id"]
    if state == "cancelled":
        runs.cancel_queued(run_id)
    if state in ("running", "completed", "failed", "recovery_incomplete"):
        runs.mark_running(run_id, **({"target_pid": pid, "target_start_identity": "1"} if pid else {}))
    if state == "completed":
        runs.finish_completed(run_id, exit_code=0, timed_out=False, stdout_tail="", stderr_tail="")
    elif state == "failed":
        runs.finish_failed(run_id, error_code="selfcheck_test_failure", exit_code=1)
    elif state == "recovery_incomplete":
        runs.mark_recovering(run_id)
        runs.mark_recovery_incomplete(run_id, "ownership_unknown")
    if cancel_requested:
        runs.request_cancel(run_id)
    return runs.get_run(run_id)


def spend_quota(run_id: str) -> None:
    """Count every start of the run's verification allowance as used: the next request is refused."""
    from flowgate.infra.db.connection import get_store

    get_store()._execute(
        "UPDATE tr_self_check_runs SET verify_started_count = verify_max_runs WHERE self_check_run_id = ?", [run_id])


def card_attempt(flow: dict, node_key: str) -> str:
    """An active Graph attempt of the card ``node_key`` (with a run of the Flow); return its id."""
    from flowgate.infra.db.connection import get_store, now_iso

    store = get_store()
    now = now_iso()
    graph_run = store._fetch_one("SELECT run_id FROM graph_runs WHERE group_id = ?", [flow["group_id"]])
    if graph_run is None:
        run_id = f"gr_{uuid.uuid4().hex[:12]}"
        if store._fetch_one("SELECT revision_no FROM graph_revisions WHERE group_id = ? AND revision_no = 1",
                            [flow["group_id"]]) is None:
            store._execute("INSERT INTO graph_revisions (group_id, revision_no, source_draft_version, confirmed_at)"
                           " VALUES (?, 1, 1, ?)", [flow["group_id"], now])
        store._execute(
            "INSERT INTO graph_runs (run_id, group_id, revision_no, status, started_at, policy_source,"
            " policy_set_id, policy_set_version, policy_digest, updated_at)"
            " VALUES (?, ?, 1, 'running', ?, 'system_default', 'default', '1', ?, ?)",
            [run_id, flow["group_id"], now, "0" * 64, now])
    else:
        run_id = graph_run["run_id"]
    attempt_id = f"att_{uuid.uuid4().hex[:12]}"
    store._execute(
        "INSERT INTO graph_node_attempts (attempt_id, run_id, node_key, revision_no, status, active_node_key,"
        " created_at) VALUES (?, ?, ?, 1, 'running', NULL, ?)", [attempt_id, run_id, node_key, now])
    return attempt_id


def card_run(flow: dict, tr: dict, node_key: str, state: str = "running", *, cancel_requested: bool = False,
             owner: str | None = None) -> dict:
    """A Self-check run of the attempt of card ``node_key``: what the card's row and controls name."""
    return tr_run(flow, tr, state, attempt_id=card_attempt(flow, node_key),
                  queue_key=f"{flow['group_id']}:{node_key}", cancel_requested=cancel_requested, owner=owner)


def _owner_instance(owner: str | None) -> tuple[str | None, int | None]:
    """``(instance id, process id)`` of the server a run belongs to (see ``tr_run``)."""
    import os

    from flowgate.delivery.gate.repository import git_concurrency as concurrency
    from flowgate.delivery.report.self_check import executor
    from flowgate.infra.git.locks import instance_registry as registry
    from testkit.seed import delivery_gate

    if owner is None:
        return None, None
    if owner == "self":
        return delivery_gate.job_worker(), None
    instance_id = f"inst_{uuid.uuid4().hex[:12]}"
    if owner == "unregistered":       # an owner is recorded but no server record names it: its death is unproven
        return instance_id, None
    if owner == "live":
        _status, identity = executor.probe_start_identity(os.getpid())
        concurrency.insert_instance(instance_id, registry.node_key(), os.getpid(), identity)
        return instance_id, None
    pid = 4_190_000
    while True:                       # a process id nobody holds: the owner is proved gone
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        except PermissionError:
            pass
        pid -= 1
    concurrency.insert_instance(instance_id, registry.node_key(), pid, "1")
    return instance_id, pid
