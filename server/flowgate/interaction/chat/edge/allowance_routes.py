"""POST /api/v1/documents/{doc_id}/conversation/turns/{seq}/edge-allowance: the [Allow this time] of a blocked answer.

A signed-in person only: an AI token is no login here, so no AI allows itself. A chat that is not there is told before
the permission, which has no project to be judged on (``access_boundary.ROUTE_ANSWERS_MISSING_DOCUMENT``).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.account.identity.rbac.access import require_target_permission as require_permission
from flowgate.interaction.chat.edge import allowance
from flowgate.workspace.document.repository import documents

router = APIRouter(tags=["Conversation"])


def _known_document(doc_id: str, _signed_in=Depends(get_current_user)) -> None:
    if documents.get_by_id(doc_id) is None:
        raise allowance.refusal(allowance.NOT_FOUND, None)


@router.post("/documents/{doc_id}/conversation/turns/{seq}/edge-allowance", dependencies=[Depends(_known_document)])
@require_permission("project.document.update")
def post_edge_allowance(doc_id: str, seq: int, current_user=Depends(get_current_user)):
    allowed = allowance.register(doc_id, seq, current_user["user_id"])
    return {"ok": True, "allowance": {"allowance_id": allowed["allowance_id"], "state": allowed["state"],
                                      "doc_id": allowed["doc_id"], "turn_seq": int(allowed["turn_seq"])}}
