"""Parts of the workflow decision router that its write handlers share.

Response helpers, the person grant check, the request models, the advance body that runs once the bearer check has
passed, the sequence read route and the API base builder. ``routes`` imports all of it back; this module never
imports ``routes``.
"""
from __future__ import annotations

import logging
from typing import List, Optional

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from flowgate.infra.process import route_logging
from flowgate.ai.source.auth_outbound import chat_edge_refusal, verify_bearer
from flowgate.flow.workflow.decision.service import (
    advance_workflow, get_workflow_sequence, normalize_continuation_instruction_mode,
    normalize_continuation_auto_approve_item_seqs, validate_continuation_auto_approve_item_seqs,
)
from flowgate.workspace.document.repository import documents as _db_documents
from flowgate.flow.graph.http import v01_contact as _graph_contact
from flowgate.workspace.document.workflow import process as _process_service
from flowgate.account.identity.rbac.permission import has_permission
from flowgate.shared import ai_run_ports
from config import settings

# The logger of ``routes``: the advance trail written from here keeps its logger name.
_log = route_logging.get_logger("flowgate.flow.workflow.decision.routes")

router = APIRouter(prefix="/api/v1", tags=["WorkflowDecision"])


def _disposed_group_response(doc_id: str, doc: Optional[dict]):
    """Return a 409 group_disposed JSONResponse when the doc's group is disposed.

    Workflow decide/advance and review-request are forward
    actions exposed by the action bar; a disposed (DC) group must reject them at
    the server even if a stale client still renders the buttons. Returns None for
    live groups. Shares process_service.is_group_disposed with the other guards.
    """
    group_id = (doc or {}).get("group_id")
    if group_id and _process_service.is_group_disposed(group_id):
        return JSONResponse(
            status_code=409,
            content={"error": "group_disposed", "doc_id": doc_id},
        )
    return None


def _superseded_root_response(doc_id: str, doc: Optional[dict]):
    """Return a 409 root_superseded JSONResponse when the doc is a root succeeded by an R↔B succession.

    The original root of a succession stays readable history; its workflow is
    decided on the live root at the chain's end, whose id the answer names. Checked where the disposed group
    is. Returns None for every other document.
    """
    from flowgate.workspace.document.core.roots import live as live_root

    if not live_root.is_succeeded_root(doc) or live_root.conversion_mark(doc, "converted_to") is None:
        return None
    return JSONResponse(
        status_code=409,
        content={
            "error": "root_superseded",
            "detail": "This root was already succeeded by a later document; use the live root instead.",
            "doc_id": doc_id,
            "live_root_doc_id": live_root.live_end_doc_id(doc),
        },
    )


def _unless_superseded(doc_id: str, call):
    """``call`` preceded by the P10 check on the document row read again where ``call`` runs.

    The route's own check reads the row before the Flow guard, so a succession committing
    between that read and the guard would let the decision or the first sequence save land on the old root.
    The contact runs this inside the guard the conversion takes (unassigned Flow); a v0.1 Flow runs it
    unwrapped, but a conversion is refused there (``decision_taken``), so the row read here is final.
    """
    def run():
        refused = _superseded_root_response(doc_id, _db_documents.get_by_id(doc_id))
        return refused if refused is not None else call()
    return run


def _active_ai_run_response_for_user(doc: Optional[dict], auth: dict):
    """Return the central policy response for human mutations; owner workers pass."""
    from flowgate.workspace.document.core.mutation_policy import (
        MutationPolicyError,
        assert_group_mutation_allowed,
        human_principal,
        mutation_error_response,
        worker_principal,
    )

    principal = human_principal(auth) if auth.get("_is_user_jwt") else worker_principal(auth)
    try:
        assert_group_mutation_allowed(
            (doc or {}).get("group_id"), principal, "workflow decision mutation"
        )
    except MutationPolicyError as exc:
        return mutation_error_response(exc)
    return None


_UPDATE_DENIED = {"error": "workflow_decision_permission_denied"}


def _person_may_not_update(auth: dict, doc_id: str) -> bool:
    """True when a person's login token lacks the project's read or update grant on the document.

    The same check ``decision-request`` makes, looked up by the stored document's ``project_id``.
    The shared access check only asks for the read grant, so without this a viewer or reviewer
    could decide, advance or edit a workflow and hand out review tokens. Worker tokens are not
    looked at here: they keep their own ``action_scope`` rules.
    """
    if not auth.get("_is_user_jwt"):
        return False
    project_id = ((_db_documents.get_by_id(doc_id) or {}).get("project_id")) or ""
    return not (
        has_permission(auth["issued_to"], project_id, "project.document.read")
        and has_permission(auth["issued_to"], project_id, "project.document.update")
    )

# ── Request schemas ───────────────────────────────────────────────────────────

class SequenceItem(BaseModel):
    id: int
    type: str
    label: str


class DecideRequest(BaseModel):
    doc_class: str
    sequence: list[SequenceItem]
    # same escape hatch name as the inbox/chat paths — a corrupted
    # step label is rejected unless a real reason (>=10 non-whitespace chars) is given.
    force_encoding_reason: Optional[str] = None


class AdvanceRequest(BaseModel):
    """Advance request body (optional). Existing behavior preserved if ref_doc_ids is omitted.

    Continuous work: when ``continuous`` is set the
    minted token carries the unmanned-chain stop point (``continuation_target_seq`` = target
    item_seq) + the AI-review-mode flag, and the mention swaps its Q-guard for the
    delegation/unmanned/no-stop/autonomous block. Omitted ⇒ an ordinary advance (no chain).
    """
    ref_doc_ids: Optional[List[str]] = None
    continuous: bool = False
    continuation_target_seq: Optional[int] = None
    continuation_review_mode: bool = False
    continuation_instruction_mode: Optional[str] = None
    # the ai_direct chain's per-item_seq N/T auto-approve selection.
    # Ignored (never even normalized) unless continuous + ai_direct — see post_workflow_advance.
    continuation_auto_approve_item_seqs: Optional[List[int]] = None


class DecideBodyRequest(BaseModel):
    doc_id: str
    doc_class: str
    sequence: list[SequenceItem]
    force_encoding_reason: Optional[str] = None  # 


class AdvanceBodyRequest(BaseModel):
    doc_id: str
    ref_doc_ids: Optional[List[str]] = None
    continuous: bool = False
    continuation_target_seq: Optional[int] = None
    continuation_review_mode: bool = False
    continuation_instruction_mode: Optional[str] = None
    continuation_auto_approve_item_seqs: Optional[List[int]] = None


class ReviewRequestBody(BaseModel):
    doc_id: str
    ref_doc_ids: Optional[List[str]] = None


class WorkflowDecisionRequestBody(BaseModel):
    """Issue an AI worker token + prompt to decide an R workflow.

    Continuous work: when ``continuous`` is set, the continuous run is
    started before the workflow is decided ("starting from the workflow decision"). The minted workflow_decide
    token carries the run-to-end sentinel + review-mode flag so the server self-chains the
    rest of the run once the decision is saved. ``continuation_review_mode`` pauses the
    chain after the first produced step for human Q&A.
    """
    doc_id: str
    continuous: bool = False
    continuation_review_mode: bool = False
    continuation_instruction_mode: Optional[str] = None


class EditSequenceItem(BaseModel):
    type: str
    label: str
    # ② / : the step note and where the row came from. All three default
    # to "no plan poured this row", which is what every caller that predates 0399 means.
    note: Optional[str] = None
    source_doc_id: Optional[str] = None
    source_revision_no: Optional[int] = None
    provider_id: Optional[str] = None
    provider_display_name: Optional[str] = None
    review_count: Optional[int] = None
    reviewer_provider_id: Optional[str] = None
    reviewer_provider_display_name: Optional[str] = None
    pre_instruction_text: Optional[str] = None
    pre_instruction_attachment: Optional[dict] = None
    # the work-plan card the row belongs to, and — for a row that
    # already exists — its DB id. A caller sending an existing row back names it with
    # item_id; that is the only way the server recognises the echo of a protected row.
    # A new row sends no item_id.
    source_wp_card_id: Optional[str] = None
    item_id: Optional[int] = None


class EditSequenceBodyRequest(BaseModel):
    doc_id: str
    items: list[EditSequenceItem]
    force_encoding_reason: Optional[str] = None  # 
    # ②: the fingerprint handed out by /work-plan/sequence-candidates. Absent on
    # an ordinary sequence-edit save, and absent means "do not compare" — the check exists for
    # the pour path, whose rows were computed against a sequence read some time ago.
    expected_workflow_tag: Optional[str] = None
    # { wp_doc_id, wp_revision_no, mode? } — which work plan this save is
    # pouring, and at which revision. Like the fingerprint, it rides only on a pouring save.
    # When present it (1) checks whether the plan changed meanwhile, (2) records an entry in the
    # plan's application history, and (3) allows creating the first sequence when no workflow exists yet.
    expected_plan: Optional[dict] = None
    # confirmations for a plan-reflecting save — today only
    # "legacy_card_unresolved" (started legacy rows whose card cannot be proven).
    acknowledged_codes: Optional[List[str]] = None


class SequenceEditRequestBody(BaseModel):
    """Issue an AI worker token + prompt to EDIT a decided workflow sequence."""
    doc_id: str


class _AdvanceLog:
    """One advance request's log writer, shared by the guard and the handler body.

    ``group_id`` starts unknown — reading it costs a DB round trip, and logging puts
    the ``received`` line *before* that round trip so a failing lookup still leaves a pair.
    The handler sets it as soon as the document is in hand and every later line carries it;
    ``doc_id`` and the correlation id are on all of them either way, so the pair is always
    joinable.
    """

    def __init__(self, doc_id: str, cid: str):
        self.doc_id = doc_id
        self.cid = cid
        self.group_id: str | None = None

    def __call__(
        self,
        event: str,
        *,
        status: int | None = None,
        code: str | None = None,
        fault: str | None = None,
        level: int = logging.INFO,
    ) -> None:
        route_logging.log_route_event(
            _log,
            endpoint=route_logging.ADVANCE_ENDPOINT,
            event=event,
            status=status,
            code=code,
            doc_id=self.doc_id,
            group_id=self.group_id,
            correlation_id=self.cid,
            fault=fault,
            level=level,
        )

    def refused(self, status: int, code: str, content: dict) -> JSONResponse:
        self("refused", status=status, code=code)
        return JSONResponse(status_code=status, content=content)


def _advance_after_auth(
    doc_id: str,
    request: Request,
    body: Optional[AdvanceRequest],
    *,
    auth: dict,
    log: _AdvanceLog,
) -> JSONResponse:
    """Everything advance does once the bearer check has passed.

    Split out of :func:`post_workflow_advance` so that ONE ``try`` covers all of it (item 6.1).
    The wire contract is unchanged: every ``return`` below is the response the caller used to
    get from the same point in the original single function.
    """
    _refused = log.refused
    # Before the disposed, lease and Graph checks, so a person without the grant is told so first.
    if _person_may_not_update(auth, doc_id):
        return _refused(403, _UPDATE_DENIED["error"], _UPDATE_DENIED)

    issued_to: str = auth["issued_to"]
    api_base_url = _build_api_base(request)
    ref_doc_ids = body.ref_doc_ids if body else None
    # Continuous work: forward the unmanned-chain stop point + review
    # flag so advance_workflow mints a continuation token + continuous mention.
    continuous = bool(body.continuous) if body else False
    continuation_target_seq = body.continuation_target_seq if body else None
    continuation_review_mode = bool(body.continuation_review_mode) if body else False
    continuation_instruction_mode = normalize_continuation_instruction_mode(
        body.continuation_instruction_mode if body else None
    )

    _pre_doc = _db_documents.get_by_id(doc_id)
    log.group_id = (_pre_doc or {}).get("group_id")

    _disposed = _disposed_group_response(doc_id, _pre_doc)
    if _disposed is not None:
        log("refused", status=_disposed.status_code, code="group_disposed")
        return _disposed
    _active_run = _active_ai_run_response_for_user(_pre_doc, auth)
    if _active_run is not None:
        log("refused", status=_active_run.status_code, code="group_mutation_blocked")
        return _active_run
    _graph_refusal = _graph_contact.progress_refusal(_pre_doc)  # Graph / conflict Flow
    if _graph_refusal is not None:
        return _refused(409, *_graph_refusal)

    # this is a FRESH client request naming the selection, so the full
    # 422 validation (including "already done") runs here — not inside advance_workflow,
    # which reuses the same set on every later hop of an ongoing chain where an earlier
    # selection legitimately reads back 'done' once the server has completed it.
    try:
        continuation_auto_approve_item_seqs = normalize_continuation_auto_approve_item_seqs(
            body.continuation_auto_approve_item_seqs if body else None
        )
        if continuous:
            validate_continuation_auto_approve_item_seqs(
                continuation_auto_approve_item_seqs, doc_id, continuation_target_seq,
            )
    except ValueError as exc:
        return _refused(
            422,
            "invalid_auto_approve_item_seq",
            {"error": "invalid_auto_approve_item_seq", "detail": str(exc)},
        )
    _edge = chat_edge_refusal(auth, needs_write=True)
    if _edge is not None:
        log("refused", status=_edge.status_code, code="chat_edge_refused")
        return _edge

    try:
        result = advance_workflow(
            doc_id=doc_id,
            issued_to=issued_to,
            api_base_url=api_base_url,
            ref_doc_ids=ref_doc_ids,
            locale=request.headers.get("x-locale") or "ko",
            continuous=continuous,
            continuation_target_seq=continuation_target_seq,
            continuation_review_mode=continuation_review_mode,
            continuation_instruction_mode=continuation_instruction_mode,
            continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        )
    except LookupError as exc:
        code, _, val = str(exc).partition(":")
        if code == "doc_not_found":
            return _refused(404, "doc_not_found", {"error": "doc_not_found", "doc_id": val})
        return _refused(404, str(exc), {"error": str(exc)})
    except ValueError as exc:
        msg = str(exc)
        if msg.startswith("sequence_not_decided:"):
            doc_id_val = msg.split(":", 1)[1]
            return _refused(
                400,
                "sequence_not_decided",
                {"error": "sequence_not_decided", "doc_id": doc_id_val},
            )
        if msg.startswith("sequence_exhausted:"):
            doc_id_val = msg.split(":", 1)[1]
            return _refused(
                409,
                "sequence_exhausted",
                {"error": "sequence_exhausted", "doc_id": doc_id_val},
            )
        if msg.startswith("head_in_progress:"):
            parts = msg.split(":", 2)
            return _refused(
                409,
                "head_in_progress",
                {
                    "error": "head_in_progress",
                    "head_type": parts[1] if len(parts) > 1 else None,
                    "head_label": parts[2] if len(parts) > 2 else None,
                },
            )
        if msg.startswith("group_not_found:"):
            doc_id_val = msg.split(":", 1)[1]
            return _refused(
                404,
                "group_not_found",
                {"error": "group_not_found", "doc_id": doc_id_val},
            )
        # the head is a type the SERVER assembles (TSR). Advancing would
        # mint a 'new' token telling somebody to write it by hand, so advance_workflow
        # refuses. 409 for the same reason as head_in_progress — the request is well formed,
        # the workflow state is simply not one this action applies to. The detail names the
        # action that DOES apply so the action bar can say it in a toast.
        if msg.startswith("server_assembled_head:"):
            parts = msg.split(":", 2)
            head_type_val = parts[1] if len(parts) > 1 else None
            return _refused(
                409,
                "server_assembled_head",
                {
                    "error": "server_assembled_head",
                    "head_type": head_type_val,
                    "detail": (
                        f"{head_type_val} is assembled by the server from a test run and "
                        "cannot be written by hand. Run the test on the approved TS document."
                    ),
                },
            )
        if msg.startswith("work_plan_retired:"):
            return _refused(410, "work_plan_retired", {"error": "work_plan_retired", "doc_id": msg.split(":", 1)[1]})
        return _refused(400, msg.split(":", 1)[0], {"error": msg})

    ai_run_ports.chat_edge_source_changed(auth)
    log("advanced", status=201)
    return JSONResponse(status_code=201, content=result)


# ── GET /workflow/sequence ────────────────────────────────────────────────────

@router.get("/workflow/sequence")
def get_workflow_sequence_endpoint(
    doc_id: str = Query(..., description="Target document canonical ID"),
    request: Request = None,
):
    """Retrieve workflow sequence + item statuses (for entering edit mode).

    Response: { doc_id, doc_class, decided, sequence_id, items: [{ ..., note, source_doc_id, source_revision_no }] }
    - status: pending | in_progress | done
    """
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth

    try:
        result = get_workflow_sequence(doc_id)
    except LookupError as exc:
        code, _, val = str(exc).partition(":")
        if code == "doc_not_found":
            return JSONResponse(status_code=404, content={"error": "doc_not_found", "doc_id": val})
        return JSONResponse(status_code=404, content={"error": str(exc)})
    except ValueError as exc:
        msg = str(exc)
        if msg.startswith("sequence_not_decided:"):
            doc_id_val = msg.split(":", 1)[1]
            return JSONResponse(
                status_code=400,
                content={"error": "sequence_not_decided", "doc_id": doc_id_val},
            )
        return JSONResponse(status_code=400, content={"error": msg})
    except Exception as exc:
        return JSONResponse(status_code=500, content={"error": "internal_error", "detail": str(exc)})

    return JSONResponse(status_code=200, content=result)


# ── Internal helpers ─────────────────────────────────────────────────────────

def _build_api_base(request: Request) -> str:
    """Build API base URL from the request.

    Example: http://127.0.0.1:8088/flowgate/api/v1
    """
    base = str(request.base_url).rstrip("/")
    context = settings.CONTEXT.rstrip("/")
    return f"{base}{context}/api/v1"
