"""A card document as a review loop's rework leaves it, for the review submission tests: its current revision and the
rejection ledger (``rejection_history``) a rework run answers into, written into the document row.

The real-record builders make the whole case on stored rows: a person's T card open in its started run
(``person_card_run``), the document a review stage judges (``reviewed_document`` / ``judged_by_node``), that stage's
review assignment seq 1 with its one round spent (``spent_review``), its loop's review and rework hops in the
execution ledger (``loop_hops``), the rework hop's revision (``rework_answer``) and a person's later save
(``person_save``)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

STAMP = "2026-12-08T10:00:00.000+00:00"


def reworked_document(flow: dict, owner: dict, *, revision_no: int, history: list) -> str:
    """A new document of ``flow`` at ``revision_no`` with ``history`` as its rejection ledger; returns its doc_id.
    No edit record names that revision, so ``written_by`` cannot tell its writer (``unknown``)."""
    from flowgate.infra.db.connection import get_store
    from testkit.seed import documents

    doc = documents.create_document(flow, owner, type_code="TR")
    get_store()._execute("UPDATE documents SET revision_no = ?, rejection_history = ? WHERE doc_id = ?",
                         [int(revision_no), json.dumps(history), doc["doc_id"]])
    return doc["doc_id"]


def person_card_run(flow: dict, user: dict) -> dict:
    """A confirmed requirement -> person T card line and its started run (the run service): the card open on its own
    attempt. Returns ``{"run_id", "node_key", "attempt_id"}``."""
    from flowgate.flow.graph.store import run_store
    from testkit.seed import documents, flow_graph

    documents.create_document(flow, user, type_code="R", title="Requirement")
    card = {"alias": "t", "node_type": "document", "doc_type": "T", "label": "T t", "assignee": flow_graph.human(user)}
    graph = flow_graph.confirm(flow, user, [flow_graph.root("r"), card], [("r", "t")])
    run_id = flow_graph.start(flow, user)["run_id"]
    key = graph["keys"]["t"]
    attempt_id = run_store.active_attempt_id(run_id, key)
    if attempt_id is None:
        raise AssertionError(f"card {key} has no active attempt: {run_store.node_runs(run_id)}")
    return {"run_id": run_id, "node_key": key, "attempt_id": attempt_id}


def reviewed_document(flow: dict, owner: dict, run: dict, stage: str) -> str:
    """The document ``stage`` judges at revision 1, in review: the card's own instruction (its line's T, written) for
    ``instruction_review``, a new report (TR) for ``result_review``. Returns its doc_id."""
    from flowgate.infra.db.connection import get_store
    from testkit.seed import documents, interaction_chat

    if stage == "instruction_review":
        doc = interaction_chat.write_instruction(flow, run["node_key"])
    else:
        doc = documents.create_document(flow, owner, type_code="TR")
    get_store()._execute("UPDATE documents SET revision_no = 1, doc_review_status = 'pending_review' WHERE doc_id = ?",
                         [doc["doc_id"]])
    return doc["doc_id"]


def judged_by_node(run: dict, stage: str, doc_id: str) -> None:
    """The card's node run holds ``doc_id`` as the document ``stage`` judges: the open instruction stage's
    instruction (``instruction_review``) or the result in review (``result_review``)."""
    from flowgate.infra.db.connection import get_store

    if stage == "instruction_review":
        sql = ("UPDATE graph_node_runs SET status = 'open', stage = 'instruction', instruction_doc_id = ? "
               "WHERE run_id = ? AND node_key = ?")
    else:
        sql = "UPDATE graph_node_runs SET status = 'review', result_doc_id = ? WHERE run_id = ? AND node_key = ?"
    get_store()._execute(sql, [doc_id, run["run_id"], run["node_key"]])


def spent_review(flow: dict, run: dict, stage: str, doc_id: str, *, author: str = "person") -> dict:
    """The stored review assignment seq 1 of ``stage`` on revision 1 of ``doc_id`` (an AI reviewer, one round,
    ``author`` the writer), done with its review count spent. Returns the stored row."""
    from flowgate.ai.roles import assignment_store
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard

    row = {"attempt_id": run["attempt_id"], "stage": stage, "seq": 1, "run_id": run["run_id"],
           "group_id": flow["group_id"], "node_key": run["node_key"], "role": "review", "actor": "ai",
           "provider_id": "prov_review", "provider_name": "Review AI", "source": "account_default",
           "review_rounds": 1, "rework_provider_id": "prov_review", "author": author, "basis_doc_id": doc_id,
           "basis_revision_no": 1, "basis_rejection_count": 0, "decided_at": STAMP, "stage_state": "done",
           "verdict": "not_passed:review_count_exhausted"}
    stored, _inserted = with_flow_guard(flow["group_id"], lambda: assignment_store.insert_if_absent(row))
    return stored


def loop_hops(run: dict, stage: str, *ai_runs: str) -> None:
    """The review loop of ``stage`` seq 1 in the execution ledger: its review hop, then its rework hop, each requested
    for the assignment, acquired by the next of ``ai_runs`` and ended. The run works (``running``) while they run, as
    it does while a loop works, and goes back to its own status after them (a person's card waits idle)."""
    from flowgate.flow.graph.run.execution import store as ledger
    from flowgate.infra.db.connection import get_store

    store = get_store()
    status = store._fetch_one("SELECT status FROM graph_runs WHERE run_id = ?", [run["run_id"]])["status"]
    store._execute("UPDATE graph_runs SET status = 'running' WHERE run_id = ?", [run["run_id"]])
    for kind, ai_run in zip(("review", "rework"), ai_runs):
        exec_id = ledger.request(run["attempt_id"], run["run_id"], kind, {"node_key": run["node_key"]},
                                 assignment=(stage, 1))
        ledger.end(exec_id, ledger.acquire(exec_id, ai_run))
    store._execute("UPDATE graph_runs SET status = ? WHERE run_id = ?", [status, run["run_id"]])


def rework_answer(doc_id: str, ai_run: str) -> None:
    """The rework hop's write: revision 2 answers the review's rejection of revision 1 in the rejection ledger
    (``response_revision_no`` / ``response_ai_run_id``), and the document is back in review (``revised``)."""
    from flowgate.infra.db.connection import get_store

    history = [{"rejection_id": "rej-1", "reason": "Add the missing case.", "rejected_at": STAMP,
                "responded_at": STAMP, "response_revision_no": 2, "response_ai_run_id": ai_run}]
    get_store()._execute("UPDATE documents SET revision_no = 2, rejection_history = ?, doc_review_status = 'revised' "
                         "WHERE doc_id = ?", [json.dumps(history), doc_id])


def person_save(doc_id: str, user: dict) -> None:
    """``user`` saves the next revision in the card's document window: the revision moves on and its edit record
    names a person's designer save (``card_document_edit/v1``)."""
    from flowgate.flow.card.document_edit.contracts import EVENT_SCHEMA
    from flowgate.flow.workflow.repository import workflow_events
    from flowgate.infra.db.connection import get_store
    from flowgate.workspace.document.repository import documents as stored

    get_store()._execute("UPDATE documents SET revision_no = revision_no + 1 WHERE doc_id = ?", [doc_id])
    doc = stored.get_by_id(doc_id)
    meta = {"schema": EVENT_SCHEMA, "doc_id": doc_id, "revision_no": int(doc["revision_no"]), "origin": "designer",
            "actor_kind": "person"}
    workflow_events.create({"event_type": "doc_edited", "project_id": doc["project_id"], "group_id": doc["group_id"],
                            "document_id": doc["id"], "actor_user_id": user["user_id"], "metadata": json.dumps(meta),
                            "created_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds")})
