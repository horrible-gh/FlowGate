"""Question service steps shared by the tests of ``flowgate.workspace.question``.

They call ``q`` and the item repository the way the routes and the AI answer dispatch do:

    from testkit import questions
    (item_id,) = questions.ask(document, user, "Which port serves metrics?")
    questions.claim(item_id, "run-a")
    questions.responder(item_id)["responder_state"]  # 'dispatched'
"""
from __future__ import annotations

PERSON_ANSWER = "A person's answer."
RESPONDER_ANSWER = "The responder's answer."


def ask(document: dict, user: dict, *bodies: str) -> list[int]:
    """Register one question per body as ``user``; returns the new item ids."""
    from flowgate.workspace.question import q

    result = q.add_questions(document["doc_id"], [{"body": body} for body in bodies], created_by=user["user_id"])
    return result["added_item_ids"]


def container_status(document: dict) -> str | None:
    """The document's question container status, ``None`` while it has none."""
    from flowgate.workspace.question.repository import questions

    container = questions.get_container_by_doc(document["doc_id"])
    return container["status"] if container else None


def responder(item_id: int) -> dict:
    """The stored item row: ``responder_state``, ``responder_run_id``, ``responder_error_code``, ``answer_count``."""
    from flowgate.workspace.question.repository import question_items

    return question_items.get_by_pk(item_id)


def person_answers(document: dict, user: dict, item_id: int, body: str = PERSON_ANSWER) -> dict:
    from flowgate.workspace.question import q

    return q.register_answer(document["doc_id"], item_id, body, author_id=user["user_id"])


def claim(item_id: int, run_id: str) -> bool:
    """What the AI answer dispatch does when its run starts: the item becomes ``run_id``'s ('dispatched')."""
    from flowgate.workspace.question.repository import question_items

    return question_items.claim_responder_dispatch(item_id, run_id)


def responder_answers(document: dict, item_id: int, run_id: str, body: str = RESPONDER_ANSWER) -> dict:
    from flowgate.workspace.question import q

    return q.register_answer(document["doc_id"], item_id, body, author_kind="ai", writer_ai_run_id=run_id)


def fail(item_id: int, code: str, message: str = "failed", run_id: str | None = None) -> bool:
    """A responder failure: with ``run_id`` the run's own end, without it a refused dispatch."""
    from flowgate.workspace.question import q

    return q.mark_responder_failed(item_id, code, message, run_id=run_id)


def escalate(document: dict, item_id: int, run_id: str, policy_item: str = "money decisions") -> dict:
    """The responder run hands the item to a person."""
    from flowgate.workspace.question import q

    return q.escalate_to_user(document["doc_id"], item_id, "A person decides.", writer_ai_run_id=run_id,
                              policy_item=policy_item)
