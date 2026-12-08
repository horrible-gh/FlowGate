"""Advance to the next step of the decision service: the server-side completion of instruction
heads in a continuous run and advance_workflow, which issues the token and the mention."""
from __future__ import annotations

from typing import Optional

from flowgate.ai.prompt import terminal_prompt
from flowgate.workspace.document.repository import documents as db_documents
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.workspace.document.core.constants import is_server_assembled_type
from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.prompt.mention import service as mention_service
from flowgate.flow.workflow.decision.service import (
    CONTINUATION_INSTRUCTION_AUTO_APPROVED,
    _log,
    _server_opened_tsr_head,
    has_work_plan_instruction_document,
    instruction_mode_fallback_applied,
    is_auto_handled_step,
    normalize_continuation_instruction_mode,
)
from flowgate.flow.workflow.decision.continuation_options import (
    normalize_continuation_auto_approve_item_seqs,
    validate_continuation_auto_approve_item_seqs,
)
from flowgate.flow.workflow.decision.sequence_query import _resolve_doc_class


# ── Continuous-chain instruction auto-completion ────────

def _auto_complete_instruction_heads(
    *,
    spine_doc: dict,
    seq: dict,
    actor_user_id: str,
    locale: str,
    target_seq: Optional[int],
    # per-head auto-handling now follows is_auto_handled_step's formula
    # instead of gating the whole loop on instruction_mode alone. Defaults preserve every
    # existing direct caller (this file's own unit tests call this helper positionally with
    # just the five original kwargs) — auto_approved i.e. "auto everything", matching the
    # pre-0352 behavior exactly.
    instruction_mode: str = CONTINUATION_INSTRUCTION_AUTO_APPROVED,
    auto_approve_item_seqs: Optional[list] = None,
) -> list[int]:
    """Server-side fill any instruction-series head (N/T/TS) so the worker never sees it.

    Loops while the effective head is an instruction type AND is_auto_handled_step says this
    exact head is server-handled: create + approve it via
    ``documents.materialize_work_plan_instruction`` (which delegates legacy rows to the managed auto-approved-document
    button) so the head advances to its paired report step. Stops at the first head that is
    either a report/non-instruction type, or an ai_direct N/T NOT in the user's auto-approve
    selection — which the caller (advance_workflow) then mints the worker token + mention for.

    **returns the item_seq list of the slots the server handled itself.**
    The old implementation returned only a count, and callers discarded even that. So there
    was nowhere to tell "the N/T step just vanished" from "the server auto-wrote and approved
    that slot and the AI worker only attached to the following NR/TR".

    Permission source = the SAME resolver the live approve button and the inbox self-chain
    use (workflow._get_user_permissions, the is_admin stub), not permission_service (which
    returns ∅ on the live system with unpopulated RBAC tables — the bug fixed in 0086). If
    the actor genuinely lacks document.approve, the materializer/core raises (403) and
    we re-raise as ValueError so the chain pauses honestly (approve never bypassed).
    """
    from flowgate.workspace.document.core.routes import (
        materialize_work_plan_instruction,
        NextApprovedError,
    )

    spine_doc_id = spine_doc["doc_id"]
    project_id = spine_doc.get("project_id") or ""
    group_id = spine_doc.get("group_id")
    module = spine_doc.get("module") or "none"

    # Approver permissions are resolved lazily — only once an instruction head is actually
    # encountered — so a continuous advance whose head is already a report touches no users /
    # RBAC dependency (zero new side effects for the common report-head case).
    _perms_cache: dict = {}

    def _approver_perms() -> set:
        if "perms" not in _perms_cache:
            from flowgate.account.identity.repository import users as _db_users
            from flowgate.flow.workflow.pipeline.routes import (
                _get_user_permissions as _resolve_user_permissions,
            )
            actor_user = _db_users.get_by_id(actor_user_id) or {
                "user_id": actor_user_id, "is_admin": 0,
            }
            _perms_cache["perms"] = _resolve_user_permissions(actor_user)
        return _perms_cache["perms"]

    completed: list[int] = []
    prev_item_seq: Optional[int] = None
    while True:
        head = db_wfseq.get_effective_head(seq["id"])
        if head is None:
            break
        head_type = (head.get("type") or "").upper()
        item_seq = head.get("item_seq")
        if not is_auto_handled_step(
            head_type=head_type,
            item_seq=item_seq,
            instruction_mode=instruction_mode,
            auto_approve_item_seqs=auto_approve_item_seqs,
            source_doc_id=head.get("source_doc_id"),
            has_instruction_document=has_work_plan_instruction_document(head),
        ):
            # report / AC / other type, OR an ai_direct N/T not in the auto-approve
            # selection → caller mints the worker mention here.
            break
        # Never run past the chain's stop point (target = last item_seq of the run).
        if target_seq is not None and item_seq is not None and item_seq > target_seq:
            break
        # An already-produced-but-unapproved head means a worker doc is mid-flight; leave it
        # to advance_workflow's head_in_progress guard rather than stacking another doc.
        rdid = head.get("result_doc_id")
        if rdid is not None and head.get("result_doc_review_status") != "approved":
            break
        # Defensive non-progress guard: approving the head must move it forward; if the same
        # head reappears, stop instead of looping forever.
        if prev_item_seq is not None and item_seq == prev_item_seq:
            break
        prev_item_seq = item_seq
        try:
            created = materialize_work_plan_instruction(
                project_id=project_id,
                group_id=group_id,
                module=module,
                prev_doc_id=spine_doc_id,
                sequence_id=seq["id"],
                head=head,
                actor_user_id=actor_user_id,
                approver_perms=_approver_perms(),
                locale=locale,
            )
        except NextApprovedError as exc:
            raise ValueError(
                f"instruction_auto_complete_failed:{head_type}:{exc.detail}"
            ) from exc
        if item_seq is not None:
            current = db_wfseq.get_effective_head(seq["id"])
            if current is None or current.get("item_seq") != item_seq:
                completed.append(int(item_seq))
            else:
                break
    return completed


# ── Advance to next step ─────────────────────────────────────────────────────────

def advance_workflow(
    doc_id: str,
    issued_to: str,
    api_base_url: str,
    ref_doc_ids: Optional[list] = None,
    locale: str = "ko",
    continuous: bool = False,
    continuation_target_seq: Optional[int] = None,
    continuation_review_mode: bool = False,
    continuation_instruction_mode: Optional[str] = None,
    # the AI run this hop belongs to, stamped onto the issued token. Default
    # None keeps every existing caller (managed advance, tests) working unchanged.
    ai_run_id: Optional[str] = None,
    # the ai_direct chain's per-item_seq N/T auto-approve selection.
    # Normalized + (lightly) validated here; the caller decides how strict — see
    # validate_continuation_auto_approve_item_seqs's reject_already_done docstring.
    continuation_auto_approve_item_seqs: Optional[list] = None,
    # the work-plan proposal scope chosen on screen. Handed to the mention
    # builder untouched; it renders the work-plan-scope section only when the head
    # type is WP, so every other advance is byte-identical with or without this argument.
    work_plan_scope: Optional[dict] = None,
) -> dict:
    """Advance to next step — numbering + token issuance + mention creation + head → in_progress.

    Continuous (unmanned) work (option B): when ``continuous`` is set,
    the issued token carries the chain stop point (``continuation_target_seq`` = target
    item_seq) and the AI-review-mode flag, and the generated mention swaps its Q-guard for
    the unmanned/delegation/no-stop/autonomous block. The inbox self-chain
    (inbox_routes._handle_new) reads these off the consumed token to mint the next step.
    ``continuation_target`` / ``continuation_remaining`` are returned so the caller (and the
    self-chain) can tell whether the head has reached the target.

    Parameters
    ----------
    doc_id : str
        Target document canonical ID (e.g. R016)
    issued_to : str
        Token requester user_id (PM)
    api_base_url : str
        API base URL used for the mention (e.g. http://host:port/context/flow_gate/api/v1)
    ref_doc_ids : list[str] | None
        Additional reference document list for the mention (T358). Array of canonical doc_ids. Ignored when None.

    Returns
    -------
    dict
        P002 §3-2 response format (doc_ref, action_scope, group_id, doc_class, token, mention)

    Raises
    ------
    LookupError
        "doc_not_found:{doc_id}" — document not found
    ValueError
        "sequence_not_decided:{doc_id}" — sequence not yet decided
        "sequence_exhausted:{doc_id}" — entire sequence complete
        "head_in_progress:{type}:{label}" — head already in progress
    """
    doc = db_documents.get_by_id(doc_id)
    if doc is None:
        raise LookupError(f"doc_not_found:{doc_id}")

    # (B, defensive): a non-R member doc (a slot's produced child such as an
    # approved CH/N) belongs to the same sequence but is not its root, so the root-only
    # get_sequence_by_doc_id returned None → sequence_not_decided (400). The FE now advances
    # via the parent R (A fix); resolving members here keeps advance working if a child
    # doc_id reaches this path. A genuinely sequence-less doc still resolves to None → 400.
    seq = db_wfseq.get_sequence_for_member_doc(doc_id)
    if seq is None:
        raise ValueError(f"sequence_not_decided:{doc_id}")

    # Continuous (unmanned) chains: auto-create + auto-approve any instruction-series head
    # (N/T/TS) server-side so the worker mention below is only ever issued for a report step
    # (option B). This advances the head past the instruction(s) to its
    # paired report before head/token/mention resolution proceeds as normal. Managed advance
    # (continuous=False) is untouched — the FE still drives auto-approved documents explicitly there.
    instruction_mode = normalize_continuation_instruction_mode(continuation_instruction_mode)
    # items 2 and 3: keep what the request actually sent apart from what the server
    # read it as. When they differ (normalisation fired) the response and the record say so.
    mode_requested = continuation_instruction_mode
    mode_fallback_applied = instruction_mode_fallback_applied(continuation_instruction_mode)
    auto_approve_item_seqs = normalize_continuation_auto_approve_item_seqs(
        continuation_auto_approve_item_seqs
    )
    auto_handled_item_seqs: list[int] = []
    if continuous and auto_approve_item_seqs:
        # Internal reuse (reject_already_done=False): this same set rides every hop of an
        # ongoing chain (token → self-chain → advance_workflow, hop after hop), and a step it
        # named earlier in the run legitimately reads back 'done' once the server has already
        # auto-completed it — that must not retroactively 422 the rest of the chain. The
        # front-door 422 (a fresh client request) is enforced by the route layer instead.
        validate_continuation_auto_approve_item_seqs(
            auto_approve_item_seqs, doc_id, continuation_target_seq,
            reject_already_done=False,
        )
    if continuous:
        auto_handled_item_seqs = list(_auto_complete_instruction_heads(
            spine_doc=doc,
            seq=seq,
            actor_user_id=issued_to,
            locale=locale,
            target_seq=continuation_target_seq,
            instruction_mode=instruction_mode,
            auto_approve_item_seqs=auto_approve_item_seqs,
        ) or [])
        _log_auto_handled_heads(
            doc=doc,
            actor_user_id=issued_to,
            auto_handled_item_seqs=auto_handled_item_seqs,
            instruction_mode=instruction_mode,
            mode_requested=mode_requested,
            mode_fallback_applied=mode_fallback_applied,
        )

    head = db_wfseq.get_effective_head(seq["id"])
    if head is None:
        raise ValueError(f"sequence_exhausted:{doc_id}")

    result_doc_id = head.get("result_doc_id")
    result_review = head.get("result_doc_review_status")
    if result_doc_id is not None and result_review != "approved" and not (
        continuous and _server_opened_tsr_head(seq["id"], head)
    ):
        raise ValueError(f"head_in_progress:{head['type']}:{head['label']}")

    # Q149 double-advance guard: an unconsumed token may already exist for this doc_ref.
    # Previously this raised head_in_progress (-> 409). Because the token TTL is 24h
    # (token_service.TOKEN_TTL_HOURS), a prior advance whose token was never consumed
    # (e.g. the worker run was abandoned/cancelled) would lock out every re-advance on
    # the same document for up to 24 hours -> the "persistent 409" reported in the requirement.
    # Since advance is an explicit PM re-initiation, supersede the stale token instead:
    # revoke it, then issue a fresh one below. This preserves Q149's "at most one active
    # token per doc_ref" invariant (the old token is revoked before the new one issues)
    # while letting the PM recover immediately. Note: the result-doc guard above still
    # blocks advancing while a produced downstream document awaits approval.
    from flowgate.account.identity.repository import tokens as _db_tokens
    _existing_token = _db_tokens.get_unconsumed_by_doc_ref(doc_id)
    if _existing_token is not None:
        token_service.revoke(
            _existing_token["token_id"], reason="superseded_by_readvance"
        )

    group_id: Optional[str] = doc.get("group_id")
    if not group_id:
        raise ValueError(f"group_not_found:{doc_id}")

    head_type: str = head["type"]

    doc_ref = doc_id

    doc_class = _resolve_doc_class(doc)
    project_id: str = doc.get("project_id") or ""

    # ── Unmanned chain × TSR head → server-run test hand-off (the earlier change) ──────────────
    # In a continuous chain the TSR is not hand-written: after its TS is approved, the
    # worker's next step is to REQUEST the run (inbox action:test_run) and FlowGate
    # executes the TS and auto-assembles the TSR on all-green.
    # So the token minted for the chain here must inherit the test_run scope (the requirement group
    # "the link that passes that scope down to tokens issued along the chain") instead of a 'new' token that
    # would ask the worker to write the TSR by hand. Managed advance (continuous=False) is
    # untouched — the FE drives runs via POST /documents/test-run(-request) explicitly.
    # for a specification TS the engine no longer reaches this branch while
    # the approval's server run is in progress or has passed -- the hop boundary binds the chain
    # to the run and parks it (ai_invoke.chain.park_for_server_test_run). What still lands here
    # is a hop that has something to enter: the token is a manual/external result-entry token
    # (its mention lists only those Cases), and a copy-mention chain with no engine run.
    if continuous and head_type.upper() == "TSR":

        pred_doc_id = db_wfseq.get_predecessor_result_doc_id(seq["id"], head.get("id"))
        pred_doc = db_documents.get_by_id(pred_doc_id) if pred_doc_id else None
        if (
            pred_doc is not None
            and (pred_doc.get("type_code") or "").upper() == "TS"
            and pred_doc.get("doc_review_status") == "approved"
        ):
            from flowgate.delivery.verify.runs import service as test_run_service

            head_item_seq = head.get("item_seq")
            remaining: Optional[int] = None
            if continuation_target_seq is not None and head_item_seq is not None:
                remaining = max(0, continuation_target_seq - head_item_seq + 1)
            issue = test_run_service.issue_test_run_request(
                doc_id=pred_doc_id,
                issued_to=issued_to,
                api_base_url=api_base_url,
                continuation_target_seq=continuation_target_seq,
                continuation_review_mode=continuation_review_mode,
                continuation_instruction_mode=instruction_mode,
                locale=locale,
                continuous=True,
                # this early return threw away the ai_run_id the ordinary
                # token_service.issue call further down already forwards, so an unmanned
                # chain that reached a TSR head minted a run-less token and died the same
                # self-lock way the review path did.
                ai_run_id=ai_run_id,
                continuation_auto_approve_item_seqs=auto_approve_item_seqs,
            )
            return {
                "doc_ref": issue["doc_ref"],
                "action_scope": "test_run",
                "group_id": issue["group_id"],
                "doc_class": doc_class,
                "token": issue["token"],
                "token_id": issue["token_id"],
                "expires_at": issue["expires_at"],
                "scratch_dir": issue["scratch_dir"],
                "mention": issue["mention"] or "",
                "continuous": True,
                "continuation_target_seq": continuation_target_seq,
                "continuation_review_mode": bool(continuation_review_mode),
                "continuation_instruction_mode": instruction_mode,
                # the response itself states what this hop's worker actually
                # was, and which N/T the server handled so that it vanished from the screen.
                "continuation_instruction_mode_requested": mode_requested,
                "continuation_instruction_mode_fallback_applied": mode_fallback_applied,
                "auto_handled_item_seqs": auto_handled_item_seqs,
                "worker_item_seq": head_item_seq,
                "worker_document_type": "TSR",
                "continuation_auto_approve_item_seqs": auto_approve_item_seqs,
                "continuation_remaining": remaining,
                "head_item_seq": head_item_seq,
            }
        # No approved TS predecessor behind this TSR head → there is nothing to hand off,
        # and the guard below refuses rather than falling through to a 'new' token.

    # ── Server-assembled head → no manual authoring token ─────────
    # Everything past this point mints an ordinary action_scope='new' token whose entire
    # meaning is "go and write the head document by hand". For a TSR that is an invitation
    # to do the one thing the policy forbids: the TSR is assembled by test_run_service out
    # of a finished run (SERVER_ASSEMBLED_DOC_TYPES). the review traced the reported manual
    # TSR to exactly this fall-through — the managed [copy mention] / [invoke AI] path never
    # reached the test-run hand-off above, so it dropped here and handed out the token.
    # Refuse before the token exists; the caller is told to run the test on its TS instead.
    # The official assembly path calls assemble_tsr() directly and never comes through here.
    if is_server_assembled_type(head_type):
        raise ValueError(f"server_assembled_head:{head_type.upper()}:{doc_id}")

    # Continuation metadata rides on the next token only in continuous mode; otherwise
    # the token is an ordinary single-step token (NULL/0 columns — migration 050).
    issue_result = token_service.issue(
        project=project_id,
        group_id=group_id,
        action_scope="new",
        doc_ref=doc_ref,
        issued_to=issued_to,
        continuation_target_seq=continuation_target_seq if continuous else None,
        continuation_review_mode=bool(continuous and continuation_review_mode),
        # Persist the chosen locale on the continuation token so the unmanned self-chain
        # honors it on every hop. Ordinary tokens leave it NULL.
        continuation_locale=locale if continuous else None,
        continuation_instruction_mode=instruction_mode if continuous else None,
        # without this the token cannot name the run that used
        # it, and 1,346 continuous tokens proved that a chain which dies here leaves no bridge
        # back to its own execution record.
        ai_run_id=ai_run_id,
        continuation_auto_approve_item_seqs=auto_approve_item_seqs if continuous else None,
    )
    raw_token: str = issue_result["raw_token"]
    scratch_dir: str = issue_result["scratch_dir"]

    mention_token_rec = {
        "project": project_id,
        "group_id": group_id,
        "scratch_dir": scratch_dir,
    }
    # Anchor recent-docs at the group's latest document, not the workflow-owning
    # root (whose seq is the group minimum). Otherwise docs produced after the
    # parent — e.g. a memo created earlier in this sequence — are excluded and the
    # worker loses that context. Fall back to the parent seq for an empty group.
    recent_before_seq = db_documents.get_group_max_seq(group_id) or doc.get("seq", 0)
    group_recent_docs = db_documents.fetch_recent_group_docs(
        group_id=group_id,
        before_seq=recent_before_seq,
        limit=5,
    )
    # Section 1 'Document information' must reflect the step's predecessor document
    # (NR→N, TR→T …), not the sequence-owning R. Resolve it from the last produced
    # sequence item; fall back to the owning root for the first step (no predecessor yet).
    # The owning root still drives target_id / prev_doc_id / token doc_ref via parent_doc.
    pred_doc_id = db_wfseq.get_predecessor_result_doc_id(seq["id"], head.get("id"))
    head_context_doc = db_documents.get_by_id(pred_doc_id) if pred_doc_id else doc
    # #1 / the earlier implementation: Section 3 'Reference documents' should carry the two most recent
    # predecessor documents (the previous step's result + the one before it) so the worker
    # gets "previous + previous-previous + R" = 3 docs. The live client (NextActionModal)
    # already passes the spine R and the step's own instruction in ref_doc_ids; appending
    # the predecessors here completes the trio. build_mention dedupes by slash-path, so the
    # instruction that coincides with the newest predecessor collapses to one line, and the
    # count naturally falls back to 2 (R + the single predecessor) at the first report step.
    predecessor_ids = db_wfseq.get_predecessor_result_doc_ids(
        seq["id"], head.get("id"), limit=2
    )
    merged_ref_ids = list(ref_doc_ids or [])
    for _pid in predecessor_ids:
        if _pid and _pid not in merged_ref_ids:
            merged_ref_ids.append(_pid)
    mention = mention_service.build_mention_from_token_rec(
        token_rec=mention_token_rec,
        head_type=head_type,
        head_status="pending",
        parent_doc=doc,
        api_base_url=api_base_url,
        raw_token=raw_token,
        group_recent_docs=group_recent_docs if group_recent_docs else None,
        ref_doc_ids=merged_ref_ids or None,
        locale=locale,
        head_context_doc=head_context_doc,
        continuous=continuous,
        continuous_review_mode=bool(continuous and continuation_review_mode),
        work_plan_scope=work_plan_scope,
    )

    # continuation_remaining = steps left from the current head to the target (inclusive
    # of the step about to run). The chain stops once head item_seq reaches the target.
    head_item_seq = head.get("item_seq")
    remaining: Optional[int] = None
    if continuous and continuation_target_seq is not None and head_item_seq is not None:
        remaining = max(0, continuation_target_seq - head_item_seq + 1)

    return {
        "doc_ref": doc_ref,
        "action_scope": "new",
        "group_id": group_id,
        "doc_class": doc_class,
        "token": raw_token,
        "token_id": issue_result["token_id"],
        "expires_at": issue_result["expires_at"],
        "scratch_dir": scratch_dir,
        "mention": terminal_prompt.finalize(mention) if mention else "",
        "continuous": continuous,
        "continuation_target_seq": continuation_target_seq if continuous else None,
        "continuation_review_mode": bool(continuous and continuation_review_mode),
        "continuation_instruction_mode": instruction_mode if continuous else None,
        # three things that must stay answerable after the fact.
        #   1) the raw value the request sent vs what the server read (did normalisation fire),
        #   2) the item_seq of N/T the server auto-wrote and approved with no worker at all,
        #   3) the slot this hop's worker actually filled and its document type.
        # These are the values that separate "the N/T vanished" from "the TR worker ran fine".
        "continuation_instruction_mode_requested": mode_requested if continuous else None,
        "continuation_instruction_mode_fallback_applied": (
            mode_fallback_applied if continuous else False
        ),
        "auto_handled_item_seqs": auto_handled_item_seqs,
        "worker_item_seq": head_item_seq,
        "worker_document_type": head_type,
        "continuation_auto_approve_item_seqs": auto_approve_item_seqs if continuous else None,
        "continuation_remaining": remaining,
        "head_item_seq": head_item_seq,
    }


def _log_auto_handled_heads(
    *,
    doc: dict,
    actor_user_id: str,
    auto_handled_item_seqs: list[int],
    instruction_mode: str,
    mode_requested: Optional[str],
    mode_fallback_applied: bool,
) -> None:
    """Record the N/T the server handled itself into the event log.

    Only the caller sees the response. In an unmanned chain that caller is a worker about to
    exit, so a fact carried only in the response is kept nowhere — 0406's the earlier implementation and the earlier implementation
    passed exactly that traceless way. So the same fact is also written as an event.

    When normalisation fired (the request had no mode, or an unknown one) it is recorded even
    with zero auto-handled slots — that is the record work item 2 asks for. Best effort: a
    failure never rolls back a token or mention that was already issued.
    """
    if not auto_handled_item_seqs and not mode_fallback_applied:
        return
    try:
        from flowgate.flow.workflow.pipeline import event_logger

        event_logger.log_continuation_head_auto_handled(
            project_id=doc.get("project_id") or "",
            actor_user_id=actor_user_id,
            group_id=doc.get("group_id"),
            document_id=doc.get("id"),
            doc_id=doc.get("doc_id"),
            auto_handled_item_seqs=auto_handled_item_seqs,
            instruction_mode=instruction_mode,
            mode_requested=mode_requested,
            mode_fallback_applied=mode_fallback_applied,
        )
    except Exception:  # noqa: BLE001 — the record is an aid, not a precondition
        _log.warning("auto-handled head event failed for %s (ignored)",
                     doc.get("doc_id"), exc_info=True)
