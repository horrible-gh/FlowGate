"""immutable result-slot coordinates, captured before a worker can submit.

The ledger uses existing workflow events (no schema or historical data rewrite).
Legacy new tokens are never reinterpreted as edits: a mapped result writer must
be reissued when its card already has a result document.
"""
import json

import sqlalchemy as sa

from flowgate.delivery.report.repository import tr_commit_ledger
from flowgate.workspace.document.repository import documents
from flowgate.account.identity.repository import tokens
from flowgate.flow.workflow.repository import workflow_events
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.flow.graph.store import run_store
from flowgate.flow.card.documents import repository, lines, slots
from flowgate.flow.card.document_edit.errors import GraphApiError

EVENT = "graph_result_slot_bound"

_m = tables.graph_run_token_map.c
_e = tables.workflow_events.c
_a = tables.graph_node_attempts.c
_r = tables.graph_runs.c

REWOUND = "time_machine"    # ``graph_node_attempts.invalidated_reason`` of an attempt a rewind took back


def refused(reason):
    return GraphApiError(409, "result_slot_binding_conflict", {"reason": reason})


def snapshot(flow_id, run_id, node):
    """Called under the dispatch Flow guard; absence of legacy lines keeps legacy creation."""
    if not any(s.slot == slots.REPORT for s in slots.card_slots(node.get("node_type"), node.get("doc_type"))):
        return None
    if not repository.available():
        raise refused("card_documents_unavailable")
    rows = repository.rows(flow_id, [node["node_key"]])
    if not rows:
        return None  # Pre-card-document definitions have no preallocated slot.
    candidates = [r for r in slots.lines_of(node.get("node_type"), node.get("doc_type"), rows)
                  if r["slot"] == slots.REPORT]
    if len(candidates) != 1:
        raise refused("result_slot_missing")
    row = candidates[0]
    doc = documents.get_by_id(row["doc_id"])
    run = run_store.run_by_id(run_id)
    attempt = run_store.active_attempt_id(run_id, node["node_key"])
    if (not run or run["group_id"] != flow_id or not attempt or not doc
            or doc.get("group_id") != flow_id or doc.get("type_code") != row["doc_type"]
            or doc.get("superseded_by") or doc.get("status") in {"cancelled", "archived"}):
        raise refused("result_slot_unavailable")
    return {"flow_id": flow_id, "run_id": run_id, "node_key": node["node_key"],
            "slot": slots.REPORT, "doc_id": doc["doc_id"], "revision_no": int(doc.get("revision_no") or 0),
            "attempt_id": attempt}


def work_taken_back(flow_id, node_key):
    """A rewind took the card's work out of the source and no later attempt put work there again.

    The latest attempt whose work reached the source decides. An attempt that ended without a change, or was stopped
    before its work was merged, says nothing about the source."""
    for row in get_store()._fetch_all(
            sa.select(_a.attempt_id, _a.status, _a.invalidated_reason, _a.input_commit, _a.result_commit)
            .select_from(tables.graph_node_attempts).join(tables.graph_runs, _r.run_id == _a.run_id)
            .where(_r.group_id == flow_id, _a.node_key == node_key, _a.integrated_commit.is_not(None),
                   _a.integrated_commit != sa.func.coalesce(_a.input_commit, ""))
            .order_by(_a.created_at.desc(), _a.attempt_id.desc())):
        if row["result_commit"] and row["result_commit"] == row["input_commit"]:
            continue
        if (tr_commit_ledger.by_attempt(row["attempt_id"]) or {}).get("state") == "no_commit":
            continue
        return row["status"] == "invalidated" and row["invalidated_reason"] == REWOUND
    return False


def apply_job(job):
    if job.get("stage") != "result":
        return job
    binding = snapshot(job["flow_id"], job["run_id"], job["node"])
    if binding:
        refs = [job.get("doc_ref"), *(job.get("ref_doc_ids") or [])]
        job.update(action_scope="edit", doc_ref=binding["doc_id"], target_doc_id=binding["doc_id"],
                   result_doc_type=documents.get_by_id(binding["doc_id"])["type_code"],
                   result_slot_binding=binding,
                   ref_doc_ids=list(dict.fromkeys(d for d in refs if d and d != binding["doc_id"])))
        document = documents.get_by_id(binding["doc_id"])
        job["result_first_write"] = not lines.has_body(document)
        # The report still holds the text of the work a rewind took back: writing it is no revision of a document.
        job["result_redo"] = (not job["result_first_write"] and document.get("doc_review_status") != "rejected"
                              and work_taken_back(job["flow_id"], job["node_key"]))
    return job


def check_job(job):
    binding = job.get("result_slot_binding")
    if binding:
        current = snapshot(job["flow_id"], job["run_id"], job["node"])
        if job.get("result_doc_type") == "TSR" and current:
            # Server progress may revise the report before the test worker starts.
            # The slot and attempt identities must still match; it is not a markdown CAS.
            current = {**current, "revision_no": binding["revision_no"]}
        if current != binding:
            raise refused("dispatch_binding_changed")


def mapped(token_id):
    # SQLite lets the text primary key hold NULL, which ``== None`` would match: a missing token matches no row.
    named = sa.null() if token_id is None else _m.token_id == token_id
    return get_store()._fetch_one(sa.select(_m.run_id, _m.node_key, _m.stage, _m.attempt_id).where(named))


def capture_mapped(token_id, run_id, node_key, stage):
    """Inside map_token's transaction, including edit/rework tokens from existing issuers."""
    token = tokens.get_by_id(token_id)
    if not token or token.get("action_scope") != "edit" or stage == "instruction":
        return
    rows = [r for r in repository.rows(token["group_id"], [node_key])
            if r["slot"] == slots.REPORT and r["doc_id"] == token.get("doc_ref")] if repository.available() else []
    if not rows:
        return
    doc = documents.get_by_id(token["doc_ref"])
    mapping = mapped(token_id)
    run = run_store.run_by_id(run_id)
    if (len(rows) != 1 or not doc or not mapping or not mapping.get("attempt_id") or not run
            or run["group_id"] != token["group_id"] or doc.get("group_id") != token["group_id"]
            or doc.get("project_id") != token["project"] or doc.get("superseded_by")):
        raise refused("mapping_inconsistent")
    binding = {"flow_id": token["group_id"], "run_id": run_id, "node_key": node_key, "slot": slots.REPORT,
               "doc_id": doc["doc_id"], "revision_no": int(doc.get("revision_no") or 0),
               "attempt_id": mapping["attempt_id"]}
    workflow_events.create({"event_type": EVENT, "project_id": token["project"], "group_id": token["group_id"],
        "document_id": doc["id"], "actor_user_id": token["issued_to"],
        "metadata": json.dumps({"token_id": token_id, "binding": binding})})


def issued_binding(token):
    # Python JSON parsing is shared by SQLite/PostgreSQL/MariaDB event readers.
    found, group_id = [], token.get("group_id")
    in_group = sa.null() if group_id is None else _e.group_id == group_id    # ``== None`` would be IS NULL
    for row in get_store()._fetch_all(sa.select(_e.metadata).where(_e.event_type == EVENT, in_group)):
        value = json.loads(row["metadata"])
        if value.get("token_id") == token["token_id"]:
            found.append(value["binding"])
    if len(found) > 1:
        raise refused("binding_ambiguous")
    return found[0] if found else None


def validate(token, expected_revision):
    binding = issued_binding(token)
    if not binding:
        return  # Existing non-result / pre-feature edit tokens retain the 0127 contract.
    mapping = mapped(token["token_id"])
    if (token.get("group_id") != binding["flow_id"] or token.get("doc_ref") != binding["doc_id"]
            or not mapping or any(mapping.get(k) != binding[k] for k in ("run_id", "node_key", "attempt_id"))
            or run_store.active_attempt_id(binding["run_id"], binding["node_key"]) != binding["attempt_id"]):
        raise refused("attempt_binding_changed")
    rows = repository.rows(binding["flow_id"], [binding["node_key"]])
    current = [r for r in rows if r["slot"] == binding["slot"]]
    doc = documents.get_by_id(binding["doc_id"])
    if len(current) != 1 or current[0]["doc_id"] != binding["doc_id"] or not doc or doc.get("superseded_by"):
        raise refused("slot_document_changed")
    if expected_revision != binding["revision_no"]:
        raise refused("issued_revision_changed")
    # Current revision CAS and idempotent replay are judged by the common revise service.


def reject_legacy_new(token):
    """No allocation/consumption and no implicit action=new -> edit translation."""
    if not run_store.available():
        return
    mapping = mapped(token["token_id"])
    if not mapping or mapping.get("stage") == "instruction":
        return
    node = next((n for n in run_store.node_runs(mapping["run_id"]) if n["node_key"] == mapping["node_key"]), {})
    if mapping.get("stage") is None and node.get("stage") == "instruction":
        return
    if not repository.available():
        raise refused("card_documents_unavailable")
    if any(r["slot"] == slots.REPORT and r.get("doc_id") for r in repository.rows(token["group_id"], [mapping["node_key"]])):
        raise GraphApiError(409, "result_slot_token_upgrade_required", {"reason": "reissue_bound_edit_token"})
