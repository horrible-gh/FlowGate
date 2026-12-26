"""A test card's review by an AI that ended without its verdict, on stored rows: the running Graph run of the card and
the card after it (``card_run``), the review assignment with its execution, its review loop and its AI run
(``review_of``), and the ways the loop ends: the reviewer ended alone (``reviewer_ended``), the loop closed for a cause
(``loop_closed``), and the server or its lease lost (``lease_lost``)."""
from __future__ import annotations

from testkit.seed.flow_card_review import STAMP

STAGE = "result_review"
AI_RUN = "aiv_judged_review"
PAST = "2020-01-01T00:00:00.000Z"


def card_run(flow: dict, user: dict, after: int = 1, *, followed: bool = True) -> dict:
    """A requirement -> test card -> ``after`` work cards line in its running run, the test card open on its own
    attempt; ``followed`` False: the test card is the last one (as ``after`` 0). Returns ``{"run_id", "node_key",
    "attempt_id", "next_key", "after_keys"}`` (``next_key`` None when the test card is the last one)."""
    after = after if followed else 0
    from flowgate.flow.graph.store import run_store
    from flowgate.infra.db.connection import get_store
    from testkit.seed import documents, flow_graph

    documents.create_document(flow, user, type_code="R", title="Requirement")
    person = flow_graph.human(user)
    card = {"alias": "ts", "node_type": "document", "doc_type": "TS", "label": "Test", "assignee": person}
    line = ["r", "ts", *(f"t{number}" for number in range(after))]
    works = [{"alias": alias, "node_type": "document", "doc_type": "T", "label": "Work", "assignee": person}
             for alias in line[2:]]
    nodes, edges = [flow_graph.root("r"), card, *works], list(zip(line, line[1:]))
    keys = flow_graph.confirm(flow, user, nodes, edges)["keys"]
    after_keys = [keys.get(alias) for alias in line[2:]]
    run_id = flow_graph.start(flow, user)["run_id"]
    get_store()._execute("UPDATE graph_runs SET status = 'running' WHERE run_id = ?", [run_id])
    return {"run_id": run_id, "node_key": keys["ts"], "attempt_id": run_store.active_attempt_id(run_id, keys["ts"]),
            "next_key": after_keys[0] if after_keys else None, "after_keys": after_keys}


def review_of(flow: dict, run: dict, doc_id: str, *, author: str = "ai", rounds: int | None = None) -> dict:
    """The review AI at work on ``doc_id`` (the scenario's anchor, written by ``author``: ``ai`` or ``person``, whose
    review has one round and no rework AI, its loop row naming the reviewer in its place as the admission stores it):
    the active assignment seq 1, its acquired execution, its loop in its first review and its AI run's record.
    ``rounds``: the review count of an AI's result (3 without it). Returns ``{"exec_id", "token", "run_id", "ref",
    "flow_id"}``."""
    from flowgate.ai.roles import assignment_store
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
    from flowgate.flow.graph.run.execution import store as ledger
    from flowgate.infra.db.connection import now_iso
    from flowgate.workspace.document.repository import documents
    from testkit.seed.flow_card_review import judged_by_node
    from testkit.seed.providers import register_provider

    reviewer = register_provider(name="Review AI")["id"]
    rounds, reworker = (rounds or 3, register_provider(name="Rework AI")["id"]) if author == "ai" else (1, None)
    documents.update(doc_id, {"doc_review_status": "pending_review"})
    judged_by_node(run, STAGE, doc_id)
    ref, stamp = (run["attempt_id"], STAGE, 1), now_iso()
    with_flow_guard(flow["group_id"], lambda: assignment_store.insert_if_absent({
        "attempt_id": run["attempt_id"], "stage": STAGE, "seq": 1, "run_id": run["run_id"],
        "group_id": flow["group_id"], "node_key": run["node_key"], "role": "review", "actor": "ai",
        "provider_id": reviewer, "provider_name": "Review AI", "source": "account_default",
        "review_rounds": rounds, "rework_provider_id": reworker, "author": author, "basis_doc_id": doc_id,
        "basis_revision_no": int(documents.get_by_id(doc_id)["revision_no"] or 0), "basis_rejection_count": 0,
        "decided_at": STAMP, "stage_state": "active"}))
    exec_id = ledger.request(run["attempt_id"], run["run_id"], "review", {"node_key": run["node_key"]},
                             assignment=(STAGE, 1))
    assignment_store.set_intent(*ref, assignment_store.INTENT_EXECUTION, exec_id)
    token = ledger.acquire(exec_id, AI_RUN)
    loop_of(flow, doc_id, rounds=rounds, reviewer=reviewer, reworker=reworker)
    return {"exec_id": exec_id, "token": token, "run_id": AI_RUN, "ref": ref, "flow_id": flow["group_id"]}


def loop_of(flow: dict, doc_id: str, *, rounds: int, reviewer: str | None = None,
            reworker: str | None = None) -> None:
    """The review loop of ``doc_id`` in its first review, ``rounds`` its review count, and its AI run's record.
    Without a ``reviewer`` the review and the rework AI are registered here."""
    from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as loops
    from flowgate.ai.invoke.repository import ai_invoke_runs
    from flowgate.infra.db.connection import now_iso
    from testkit.seed.providers import register_provider

    if reviewer is None:
        reviewer, reworker = (register_provider(name=name)["id"] for name in ("Review AI", "Rework AI"))
    stamp = now_iso()
    loops.insert({
        "run_id": AI_RUN, "group_id": flow["group_id"], "doc_ref": doc_id, "review_count": rounds,
        "reviewer_provider_id": reviewer, "review_criteria": "document_type_default",
        "rework_provider_id": reworker or reviewer, "rework_timeout_sec": 1800, "failure_restart_max_attempts": 2,
        "total_timeout_sec": 3600, "review_baseline_id": 0, "baseline_revision_no": 0, "starts_with_rework": False,
        "started_at": stamp, "deadline_at": "2099-01-01T00:00:00+00:00", "current_stage": "review"})
    ai_invoke_runs.upsert({
        "run_id": AI_RUN, "group_id": flow["group_id"], "project_id": flow["project_id"], "doc_ref": doc_id,
        "mode": "single", "provider_id": None, "started_at": stamp, "finished_at": stamp, "created_at": stamp,
        "updated_at": stamp})


def _checkpoint(**updates) -> None:
    from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as loops

    row = loops.get(AI_RUN)
    moved, _latest = loops.checkpoint(AI_RUN, expected_round_no=int(row["round_no"]),
                                      expected_stage=row["current_stage"], expected_updated_at=row["updated_at"],
                                      **updates)
    if not moved:
        raise AssertionError(f"the review loop was not written: {row}")


def reviewer_ended(review: dict) -> dict:
    """The reviewer's process ended with no verdict stored and the loop reserved its next review: the live run record
    the loop's last look before that review reads."""
    _checkpoint(current_stage="review", last_hop_kind="review", last_hop_outcome="failed", attempts_used=1)
    return {"run_id": review["run_id"], "group_id": review["flow_id"], "graph_exec_id": review["exec_id"],
            "outcome": "complete", "document_review_loop": {"current_stage": "review"}}


def loop_closed(stop_reason: str, *, detail: str = "the review hop left no verdict") -> None:
    """The loop stopped for ``stop_reason``, its last hop a review that left no verdict."""
    _checkpoint(current_stage="stopped", stop_reason=stop_reason, stop_detail=detail, last_hop_kind="review",
                last_hop_outcome="failed")


def run_ended_by_user(stop_code: str) -> None:
    """The review AI's run record says a person ended it (``stop_code``)."""
    from flowgate.infra.db.connection import get_store

    get_store()._execute("UPDATE ai_invoke_runs SET stop_code = ? WHERE run_id = ?", [stop_code, AI_RUN])


def execution_ended(review: dict) -> None:
    """The review execution ended in the ledger: nothing works on the card any more."""
    from flowgate.flow.graph.run.execution import store as ledger

    ledger.end(review["exec_id"], review["token"])


def lease_lost(review: dict) -> None:
    """The server that worked on the execution is gone: its lease ran out and the restart closed the loop."""
    from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as loops
    from flowgate.infra.db.connection import get_store

    if not loops.stop_for_restart_orphan(review["run_id"]):
        raise AssertionError("the review loop was closed already")
    get_store()._execute("UPDATE graph_attempt_runs SET lease_expires_at = ? WHERE exec_id = ?",
                         [PAST, review["exec_id"]])


def executions(run: dict) -> list[tuple]:
    """``(kind, status)`` of every execution of the card's attempt, the first asked first."""
    from flowgate.infra.db.connection import get_store

    rows = get_store()._fetch_all("SELECT kind, status FROM graph_attempt_runs WHERE attempt_id = ? "
                                  "ORDER BY created_at, exec_id", [run["attempt_id"]])
    return [(row["kind"], row["status"]) for row in rows]
