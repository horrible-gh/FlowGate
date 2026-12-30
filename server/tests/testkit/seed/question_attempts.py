"""Attempts of a card with the AI runs and documents its questions hang on, written on ``graph_test_cards``.

    from testkit.seed import question_attempts as attempts
    attempts.opened(cards, "next", "att_1", ai_run_id="aiv_1")         # the card's open attempt, worked on by that run
    attempts.wrote(cards, "next", "att_1", report)                     # the report is that attempt's
    attempts.bound(cards, "next", report)                              # and the card's line shows it
    attempts.invalidated(cards, "att_1", "user_stop")                  # ended without a result
    attempts.opened(cards, "next", "att_2", ai_run_id="aiv_2")         # the card started again
"""
from __future__ import annotations


def opened(cards, alias: str, attempt_id: str, *, ai_run_id: str, run_id: str | None = None) -> None:
    """The card's open attempt with one ended execution of the AI run ``ai_run_id``; ``run_id``: another run of the
    Flow (``earlier_run``)."""
    from flowgate.flow.graph.store.layout_store import utc_now_ms

    run_id, key = run_id or cards.run_id, cards.keys[alias]
    cards.store._execute(
        "INSERT INTO graph_node_attempts (attempt_id, run_id, node_key, revision_no, status, active_node_key, "
        "created_at) VALUES (?, ?, ?, 1, 'active', ?, ?)", [attempt_id, run_id, key, key, utc_now_ms()])
    cards.store._execute(
        "INSERT INTO graph_attempt_runs (exec_id, attempt_id, run_id, kind, status, ai_run_id, created_at, "
        "request_json) VALUES (?, ?, ?, 'write', 'ended', ?, ?, '{}')",
        ["exec_" + attempt_id, attempt_id, run_id, ai_run_id, utc_now_ms()])


def invalidated(cards, attempt_id: str, reason: str) -> None:
    cards.store._execute("UPDATE graph_node_attempts SET status = 'invalidated', active_node_key = NULL, "
                         "invalidated_reason = ? WHERE attempt_id = ?", [reason, attempt_id])


def wrote(cards, alias: str, attempt_id: str, document: dict) -> None:
    """The document registered with an edit token of the attempt, as the inbox registers it."""
    from flowgate.account.identity.tokens import service
    from testkit.seed import tokens

    token = tokens.issue_worker_token(document, cards.user)
    cards.store._execute(
        "INSERT INTO graph_run_token_map (token_id, run_id, node_key, attempt_id, map_kind, mapped_at) "
        "VALUES (?, ?, ?, ?, 'attempt', ?)",
        [token["token_id"], cards.run_id, cards.keys[alias], attempt_id, "2026-01-01T00:00:00Z"])
    service.consume(token["token_id"], cards.project_id, document["doc_id"])


def bound(cards, alias: str, document: dict) -> None:
    """The card's line of the document's type shows it from now on, as when a run result is bound to the card."""
    from flowgate.flow.card.documents import lines

    lines.adopt_result(cards.flow_id, cards.keys[alias], document["doc_id"])


def shown(cards, alias: str, *, result: dict | None = None, instruction: dict | None = None) -> None:
    """The card's node run has these documents, so the card carries the [Q] mark of a question waiting on them."""
    for column, document in (("result_doc_id", result), ("instruction_doc_id", instruction)):
        if document is not None:
            cards.store._execute(f"UPDATE graph_node_runs SET {column} = ? WHERE run_id = ? AND node_key = ?",
                                 [document["doc_id"], cards.run_id, cards.keys[alias]])


def earlier_run(cards, run_id: str = "run_earlier") -> str:
    """A finished run the Flow had before its present one."""
    cards.store._execute(
        "INSERT INTO graph_runs (run_id, group_id, revision_no, status, started_at, last_event_seq, policy_source, "
        "policy_set_id, policy_set_version, policy_digest, updated_at) SELECT ?, group_id, revision_no, 'idle', "
        "started_at, 0, policy_source, policy_set_id, policy_set_version, policy_digest, updated_at "
        "FROM graph_runs WHERE run_id = ?",
        [run_id, cards.run_id])
    return run_id
