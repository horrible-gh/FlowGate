"""Worker tokens: the edit token an AI worker holds for one document."""
from __future__ import annotations


def issue_worker_token(document: dict, issued_to: dict, *, ai_run_id: str | None = None,
                       action_scope: str = "edit") -> dict:
    """Issue a token bound to ``document`` for ``issued_to`` through the token service.

    Returns the issue result (``raw_token``, ``token_id``, ``scratch_dir``, ...). Send it with
    ``api_client(token=result["raw_token"])``. ``ai_run_id`` is the run the token works for.
    """
    from flowgate.account.identity.tokens import service

    return service.issue(
        project=document["project_id"],
        group_id=document.get("group_id"),
        action_scope=action_scope,
        doc_ref=document["doc_id"],
        issued_to=issued_to["user_id"],
        ai_run_id=ai_run_id,
    )


def count_in_project(project_id: str) -> int:
    """How many tokens of every kind were ever issued in the project (consumed and revoked ones included)."""
    from flowgate.infra.db.connection import get_store

    return get_store()._fetch_one("SELECT COUNT(*) AS cnt FROM tokens WHERE project = ?", [project_id])["cnt"]
