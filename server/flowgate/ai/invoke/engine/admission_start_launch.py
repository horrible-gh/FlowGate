"""The later phases of ``admission.start_run``: issue the run's token and mention under the
lease (rolling both back on any failure), prepare the prompt, scratch, review selection and
budget the run record is built from, then register the run, start its worker and open its
handoff gate.

``start_run`` hands each phase its locals and keeps what the phase returns. Modules above
this layer arrive as arguments (``graph_execution_hooks``, ``db_source_access``), so this
module adds no import edge and no cycle.
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import HTTPException
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.workspace.document.repository import document_review_rounds as db_document_review_rounds
from flowgate.workspace.document.repository import document_reviews as db_document_reviews
from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.ai.invoke.repository import chat_ai_leases as db_chat_ai_leases
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.invoke import chat_run_hooks
from flowgate.infra.storage import paths as storage_paths

from flowgate.ai.invoke.engine import carryover
from flowgate.ai.invoke.engine import oracle
from flowgate.ai.invoke.engine.providers import terminal
from flowgate.ai.invoke.engine import review
from flowgate.ai.invoke.engine.runtime import (
    HandoffGate,
    _http_error,
    _note_issued_prompt,
    _note_issued_raw_token,
    _svc,
    logger,
    prompt_digest,
)
from flowgate.ai.invoke.engine.admission_guards import (
    CONFLICT_MENTION_MAX_CHARS,
    _GATE_LOST_MESSAGE,
    _abort_handoff,
)
from flowgate.ai.invoke.engine.admission_register import (
    _register_run,
    _bind_review_loop_first_hop,
)
from flowgate.ai.invoke.engine.admission_start_admit import _stop_if_start_cancelled
from flowgate.ai.invoke.engine.admission_hops import (
    work_plan_attachment_service,
    _resolve_timeout_sec,
    _deadline_iso,
    _call_issue_builder,
    _inject_hop_notes,
    continuation_hop_item_seq,
)

# now_iso's zone (JST); the edit-once commit stamp below only adds microseconds to it.
_COMMIT_TZ = timezone(timedelta(hours=9))


def _start_issue_token(
    *, project_id, group_id, doc_ref, action_scope, mode, issued_to, provider_id, merge_id, client_device,
    continuation_target_seq, continuation_review_mode, continuation_instruction_mode,
    continuation_auto_approve_item_seqs, continuation_locale, document_review_loop, review_intent,
    issue_builder, mention_builder, graph_exec_id, project_scoped, read_chat, run_id, lease,
    admission_identity, graph_execution_hooks, initial_stage=None, graph_loop_state=None, card_read=False,
    client_source_access_mode=None,
    chat_followup=False,
    **_rest,
) -> dict:
    # The group lease is the serialization point: this check runs only after this request
    # owns it and before token issuance. Thus two concurrent normal starts cannot both
    # observe NONE, while reruns remain possible without a UNIQUE(doc_id, revision_no).
    issue = None
    try:
        # Before the token (and an edit-once claim); the handler below gives the acquiring lease back.
        _stop_if_start_cancelled()
        review_admission_superseded_review_id: Optional[int] = None
        if action_scope == "review" and review_intent is not None:
            doc = db_docs.get_by_id(doc_ref) or {}
            # the review rows record the round revision: a scenario anchor's changed scenario is a new round
            revision_no = db_document_review_rounds.round_revision(doc)
            completed = db_document_reviews.get_latest_for_revision(doc_ref, revision_no)
            if completed is not None and review_intent == "normal":
                if not project_scoped and not graph_exec_id:
                    db_group_ai_leases.release(
                        group_id, run_id, reason="review_admission_completed"
                    )
                raise _http_error(
                    409, "review_already_completed",
                    "This document revision has already been reviewed; use rerun to review it again.",
                    review_id=completed.get("id"), revision_no=revision_no,
                )
            if completed is not None and review_intent == "rerun":
                # Reuse the row observed while holding the admission lease. Re-querying at
                # registration time would let a concurrent append change what this rerun means.
                review_admission_superseded_review_id = int(completed["id"])
            if completed is None and review_intent == "rerun":
                if not project_scoped and not graph_exec_id:
                    db_group_ai_leases.release(
                        group_id, run_id, reason="review_admission_no_completed_review"
                    )
                raise _http_error(
                    409, "review_rerun_not_available",
                    "This document revision has no completed review to rerun.",
                    revision_no=revision_no,
                )

        if document_review_loop is not None and issue_builder is not None:
            # tell the (possibly stage-aware) issue_builder which stage this hop is —
            # a loop that starts_with_rework must mint an edit-scoped token on its very first hop,
            # not a review-scoped one. See the matching comment on ai_invoke_routes._issue_review.
            issue_builder.loop_stage = initial_stage
            # the loop's row is written after this request: the review request reads its round from here
            issue_builder.loop_start = review.loop_start(
                run_id, document_review_loop, (graph_loop_state or {}).get("review_run_ids"))
        if issue_builder is not None:
            # hand the run identity to the builder so the token it mints carries
            # ai_run_id. the review measured 1,346 continuous tokens with an EMPTY ai_run_id — every
            # one of them was issued through this branch, which never passed it, so there was no
            # bridge from a dead hop's token back to the run that died. Builders that do not accept
            # the keyword (review / sequence_edit / test_run) keep being called with no arguments.
            try:
                issue = _call_issue_builder(issue_builder, run_id)
            except work_plan_attachment_service.PreInstructionAttachmentError as exc:
                # a rework issue_builder (issue_rework_request) already revoked
                # the token it minted before re-raising — this only has the group lease left to
                # give back, mirroring the mention_unavailable/run_lease_lost cleanups below.
                if not project_scoped and not graph_exec_id:
                    db_group_ai_leases.release(
                        group_id, run_id, reason="admission_rollback_pre_instruction_attachment_invalid"
                    )
                raise _http_error(
                    409, exc.code,
                    "WorkPlan pre-instruction attachment is not valid for this step.",
                    source_doc_id=exc.source_doc_id,
                )
            except HTTPException:
                # A builder may refuse the
                # run before minting anything — the Q responder builder does when its durable
                # item claim fails (a person answered first). Nothing was issued, so only the
                # group lease acquired above has to be given back before the refusal surfaces.
                if not project_scoped and not graph_exec_id:
                    db_group_ai_leases.release(
                        group_id, run_id, reason="admission_rollback_issue_builder_refused"
                    )
                raise
            mention = issue.get("mention")
        else:
            issue = token_service.issue(
                project=project_id,
                # A project-scoped run has no group, and `tokens.group_id` is a foreign key
                # into `groups`: minting this token against the synthetic `<project>.none.0000`
                # key violated it the same way the group lease above did. The remote source
                # tools already document and take the group-less path for these tokens
                # (remote_tool_service._resolve_root / _resolve_root_for_mutation).
                group_id=None if project_scoped else group_id,
                action_scope=action_scope,
                doc_ref=doc_ref,
                issued_to=issued_to,
                continuation_target_seq=continuation_target_seq if mode == "continuous" else None,
                continuation_review_mode=bool(mode == "continuous" and continuation_review_mode),
                continuation_instruction_mode=continuation_instruction_mode if mode == "continuous" else None,
                # work item 3-4: a merge-review conversation run is `single`, so this
                # dropped the language the reviewer started the turn in and the worker's help /
                # tool prose came back in the server default. Only the LOCALE widens -- the other
                # continuation_* fields stay continuous-only, because they describe a chain hop
                # and a resolve_conflict run is not one.
                continuation_locale=(
                    continuation_locale
                    if (mode == "continuous" or action_scope == "resolve_conflict")
                    else None
                ),
                merge_id=merge_id if action_scope == "resolve_conflict" else None,
                provider_id=provider_id,
                ai_run_id=run_id,
                continuation_auto_approve_item_seqs=(
                    continuation_auto_approve_item_seqs if mode == "continuous" else None
                ),
                client_device=client_device if action_scope == "chat" else None,
                # The same narrowing as admission, so the token matches the admitted grant.
                client_source_access_mode=(
                    client_source_access_mode if action_scope == "chat" and not chat_followup else None
                ),
                # A call admitted as a read chat because a card holds the Flow stays read even if the card ends
                # before this point (never a wider grant, never an error); a read chat keeps its own mode check
                # below; any other chat call is refused as before if a card took the Flow since admission.
                chat_while_card_runs=(
                    token_service.CARD_RUN_READ if card_read else
                    token_service.CARD_RUN_DOWNGRADE if read_chat else token_service.CARD_RUN_REFUSE
                ),
            )
            mention = mention_builder(issue["raw_token"], issue["scratch_dir"])
        if not mention:
            # No prompt ⇒ nothing to launch. Discard the token and its acquiring lease.
            try:
                token_service.revoke(issue["token_id"], reason="ai_invoke_mention_unavailable")
            except Exception:
                logger.warning("token revoke failed after mention_unavailable", exc_info=True)
            if not project_scoped and not graph_exec_id:
                db_group_ai_leases.release(group_id, run_id, reason="admission_rollback_mention_unavailable")
            raise _http_error(409, "mention_unavailable",
                              "Could not build a worker mention for this document.")

        if action_scope == "resolve_conflict":
            _mention_chars = len(mention)
            if _mention_chars > CONFLICT_MENTION_MAX_CHARS:
                # Refuse before the token is spent on a provider that will only reject it
                # after launch. No tail truncation here — a silently dropped conflict chunk
                # would let a resolution look complete while missing part of the merge.
                try:
                    token_service.revoke(issue["token_id"], reason="ai_invoke_conflict_prompt_too_large")
                except Exception:
                    logger.warning("token revoke failed after conflict_prompt_too_large", exc_info=True)
                if not project_scoped and not graph_exec_id:
                    db_group_ai_leases.release(
                        group_id, run_id, reason="admission_rollback_conflict_prompt_too_large"
                    )
                raise _http_error(
                    409, "conflict_prompt_too_large",
                    "This merge conflict's resolve prompt is too large for any provider to accept. "
                    "Split the merge into smaller commits or resolve part of it manually, then retry.",
                    prompt_chars=_mention_chars, limit_chars=CONFLICT_MENTION_MAX_CHARS,
                )

        if isinstance(issue, dict) and issue.get("token_id"):
            admission_identity.get()["token_id"] = issue["token_id"]
        if read_chat:
            # Settings may change while admission is in progress. Never let that
            # widen the authority of a run admitted without the group mutation lease.
            if issue.get("source_access") != "read" or issue.get("command_access") or issue.get("one_shot_claimed"):
                token_service.revoke(issue["token_id"], reason="chat_mode_changed_during_admission")
                raise _http_error(409, "chat_mode_changed", "Chat mode changed; retry admission.")
            card_running = bool(graph_execution_hooks.call("chat_read_observation", group_id))
            card_running = card_running or bool(db_group_ai_leases.get_active(group_id))
            db_chat_ai_leases.observe(run_id, doc_ref, group_id, card_running)

        lease = (
            db_group_ai_leases.activate(
                group_id, run_id, issue.get("token_id"), action_scope, issued_to,
                _svc().RUN_TIMEOUT_CAP_SEC,
            )
            if not project_scoped and not graph_exec_id else None
        )
        if not project_scoped and not graph_exec_id and lease is None:
            try:
                token_service.revoke(issue["token_id"], reason="ai_invoke_lease_lost")
            except Exception:
                logger.warning("token revoke failed after lease loss", exc_info=True)
            raise _http_error(409, "run_lease_lost", "The AI run lease could not be activated.")
    except Exception:
        # Only this request's still-acquiring lease may be released. Named failure paths
        # can have already revoked/released it; repeating those operations is harmless.
        current = None
        if not project_scoped and not graph_exec_id:
            try:
                current = (db_chat_ai_leases.get_by_run_id(run_id) if read_chat
                           else db_group_ai_leases.get_active(group_id))
            except Exception:
                logger.warning("admission rollback lease lookup failed run_id=%s group_id=%s",
                               run_id, group_id, exc_info=True)
        owns_acquiring = bool(current and current.get("run_id") == run_id
                              and current.get("state") == "acquiring")
        if project_scoped or graph_exec_id or owns_acquiring:
            if isinstance(issue, dict) and issue.get("token_id"):
                try:
                    token_service.revoke(issue["token_id"], reason="ai_invoke_admission_rollback")
                except Exception:
                    logger.warning("admission token rollback failed run_id=%s", run_id, exc_info=True)
            if owns_acquiring:
                try:
                    db_group_ai_leases.release(
                        group_id, run_id, reason="admission_rollback_pre_activation_failure"
                    )
                except Exception:
                    logger.warning("admission lease rollback failed run_id=%s group_id=%s",
                                   run_id, group_id, exc_info=True)
        raise
    del _rest
    return locals()


def _start_prepare_run(
    *, project_id, group_id, doc_ref, action_scope, mode, issued_to, hop_kind, chain_id, chain_docs_target,
    chain_docs_reached, completion_oracle, continuation_instruction_mode, continuation_auto_approve_item_seqs,
    continuation_locale, continuation_default_note, continuation_note_overrides,
    continuation_review_count_overrides, continuation_reviewer_overrides, continuation_step_timeout_sec,
    node_restart_max_attempts, document_review_loop, graph_exec_id, graph_loop_state, graph_source_root,
    project_scoped, run_id, execution_nonce, started_at, admission_identity, issue, mention, docs_target,
    target_to_end, scope_oracle_run, initial_stage=None,
    **_rest,
) -> dict:
    # Before carryover and scratch; service.start_run's rollback revokes the token (restoring an
    # edit-once claim) and releases the lease.
    _stop_if_start_cancelled()
    # the handoff-note tab's common note and/or this hop's
    # individual note are prepended here, at the single point every hop's prompt (built by
    # whichever of the three builders ran above) has already converged into one string — see
    # for why the builders themselves are never touched. Unlike the provider
    # override, an individual note does NOT replace the common one: the design treats them as
    # stackable ("what this is for" + "what you take on"), so both are adopted when present.
    # A resolution failure must not stall the hop (same contract as the provider override).
    # work item 5: where this hop's user message came from, and what the final
    # prompt became, ride on the run. The text is not kept — only kind, length and hash.
    message_image_context = getattr(mention, "image_context", None)
    prompt_audit: dict = {
        "prompt_message_source": "none",
        "prompt_common_default_applied": False,
        "prompt_user_message_length": 0,
        "prompt_user_message_sha256": None,
    }
    if mode == "continuous" or (mode == "single" and action_scope == "new"):
        try:
            mention = _inject_hop_notes(
                mention,
                doc_ref,
                default_note=(continuation_default_note if mode == "continuous" else None),
                note_overrides=(continuation_note_overrides if mode == "continuous" else None),
                instruction_mode=continuation_instruction_mode,
                auto_approve_item_seqs=continuation_auto_approve_item_seqs,
                fold_worker_item_seq=(mode == "continuous"),
                locale=continuation_locale,
                audit=prompt_audit,
            )
        except work_plan_attachment_service.PreInstructionAttachmentError as exc:
            # a stored pre-instruction attachment that no longer validates
            # must stop the hop before the AI is invoked — same fail-closed shape as
            # mention_unavailable above, reusing its exact token+lease cleanup.
            try:
                token_service.revoke(
                    issue["token_id"], reason="ai_invoke_pre_instruction_attachment_invalid"
                )
            except Exception:
                logger.warning(
                    "token revoke failed after pre_instruction_attachment_invalid", exc_info=True
                )
            if not project_scoped and not graph_exec_id:
                db_group_ai_leases.release(
                    group_id, run_id, reason="admission_rollback_pre_instruction_attachment_invalid"
                )
            raise _http_error(
                409, exc.code,
                "WorkPlan pre-instruction attachment is not valid for this step.",
                source_doc_id=exc.source_doc_id,
            )
    # (R3): a follow-up run on the same document after a run
    # that left a retained scratch gets that run's drafts COPIED into its own token scratch
    # (and a prompt note), after every ownership / time cross-check in carryover.py. Before
    # the digest below, so the audit hash matches what the worker actually reads.
    carryover_record = None
    if not project_scoped and not graph_exec_id and mode == "single":
        mention, carryover_record = carryover.carry_into_new_run(
            project_id=project_id, group_id=group_id, doc_ref=doc_ref, issued_to=issued_to,
            run_id=run_id, action_scope=action_scope, issue=issue, mention=mention,
            run_live=_svc().is_run_live,
        )
    _prompt_final_length, _prompt_final_sha256 = prompt_digest(mention)

    oracle_scope = action_scope if scope_oracle_run else None
    if scope_oracle_run:
        # After issue() (the judge target comes from the token) but before the worker is
        # launched below, so the baseline cannot include the work this run is about to do.
        # a review loop's first hop is judged by ITS stage's
        # scope (review rows / document revision), which is the admission scope for every
        # loop the UI starts today; the worker re-makes the judge at each later hop.
        if document_review_loop is not None:
            oracle_scope = oracle.loop_stage_oracle_scope(initial_stage, action_scope)
        completion_oracle = oracle._scope_oracle(
            oracle_scope, issue.get("token_id"), doc_ref,
            loop_stage=initial_stage if document_review_loop is not None else None)

    # the retained-scratch sweep runs on its own thread; a
    # request -- or the bootstrap's Graph recovery replay -- never waits for a backlog.
    _svc().request_run_scratch_sweep(project_id)
    # the chain identity/counters this hop inherits. `run_id` is allocated
    # once, above, and stays the hop's own id — the CHAIN id is what travels hop to hop.
    if mode == "continuous":
        chain_id = chain_id or run_id
        if chain_docs_target is None:
            chain_docs_target = docs_target
        if chain_docs_reached is None:
            chain_docs_reached = 0
    else:
        # A single run is a degenerate one-hop chain. Returning the same payload
        # shape keeps clients simple without changing the run counters' meaning.
        #
        # chain counter: unless the CALLER named a chain. A review/rework hop is
        # mode="single" but belongs to a running chain, and overwriting chain_id with its own
        # run_id would break the lease handoff (which requires a matching chain_id) and reset
        # the miniplayer's progress to 0. An ordinary single run passes none of these three
        # and still resolves to exactly the values above, so nothing existing moves.
        chain_id = chain_id or run_id
        if chain_docs_target is None:
            chain_docs_target = docs_target
        if chain_docs_reached is None:
            chain_docs_reached = 0
    admission_identity.get()["token_id"] = issue.get("token_id")
    scratch = _svc()._create_scratch(project_id, run_id, execution_nonce)
    admission_identity.get()["scratch_dir"] = str(scratch)

    doc = db_docs.get_by_id(doc_ref) or {}
    # (guard): bind this directory to its run's
    # DB-unique token, document, group and requester, so a later run can prove a retained
    # scratch is the one its row names before carrying anything out of it (carryover.py).
    carryover.bind_run_scratch(
        project_id, run_id, scratch, group_id=group_id, doc_ref=doc_ref, issued_to=issued_to,
        token_id=(issue or {}).get("token_id"),
    )
    # : same group-worktree routing as the test runner — the invoked AI's
    # cwd and the pollution diff must watch the tree the group's CRUD writes to.
    source_root = graph_source_root if graph_exec_id else storage_paths.resolve_project_src_root(
        project_id, doc.get("branch") or "main", group_id=group_id
    )

    # started_at is part of the immutable pre-admission identity.
    # what THIS hop's review selection resolves to, answered in the start
    # response rather than after the fact — "I picked a reviewer, did it take?" has to be
    # answerable while the run is going, not once it is over (the earlier implementation task 3's reasoning
    # for the instruction mode, applied to the same class of question).
    review_count_overrides = (
        continuation_review_count_overrides if mode == "continuous" else None
    )
    reviewer_overrides = (
        continuation_reviewer_overrides if mode == "continuous" else None
    )
    hop_item_seq = (
        continuation_hop_item_seq(
            doc_ref,
            continuation_instruction_mode=continuation_instruction_mode,
            continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        )
        if mode == "continuous" else None
    )
    hop_review_count = review.resolve_review_count(
        review_count_overrides, hop_item_seq, doc_ref
    )
    hop_reviewer_provider_id = (
        review.resolve_reviewer(reviewer_overrides, hop_item_seq, project_id, doc_ref)
        if hop_review_count else None
    )
    if document_review_loop is not None:
        if not (graph_loop_state and document_review_loop.get("deadline_at")):
            document_review_loop.update({
                "round_no": 1,
                "current_stage": initial_stage,
                "stop_reason": None,
                "stop_detail": None,
                "attempts_used": 0,
                "started_at": started_at,
                "deadline_at": _deadline_iso(started_at, int(document_review_loop["total_timeout_sec"])),
            })
        # the loop's own per-stage budget (rework's
        # user-picked `rework_timeout_sec`, clamped to the loop's total deadline) replaces
        # the generic per-hop formula for this run's FIRST hop. The in-process stage
        # switch inside worker._worker applies the same formula on every later hop of this
        # single audited chain.
        # (A2): a loop resumed after its questions (Graph replay) carries its
        # deadline; the time it spent parked is moved out of it, so its first hop is not cut short by the wait.
        loop_now = datetime.fromisoformat(started_at)
        timeout_sec = review.loop_stage_timeout_sec(
            document_review_loop, document_review_loop["current_stage"], loop_now,
            question_wait_sec=(review.loop_question_wait_sec((graph_loop_state or {}).get("review_run_ids"), loop_now)
                               if graph_loop_state else 0),
        )
    else:
        timeout_sec = _resolve_timeout_sec(
            mode, docs_target, target_to_end, continuation_step_timeout_sec, hop_kind
        )
    test_execution_budget = None
    if action_scope == "test_run" and not document_review_loop:
        from flowgate.delivery.verify.runs import service as test_run_service
        test_doc = test_run_service.db_docs.get_by_id(doc_ref)
        if test_doc is not None:
            test_execution_budget = test_run_service.execution_time_settings(test_doc)
            timeout_sec = test_execution_budget["time_limit_sec"]
    chat_timeout_sec = None
    if action_scope == "chat":
        from flowgate.interaction.chat.runtime import settings as chat_settings_service
        chat_timeout_sec = chat_settings_service.execution_limits_safe(issued_to)["timeout_seconds"]
        timeout_sec = chat_timeout_sec
    # only a Graph node's own single 'new' run opens the no-output retry
    # path with its card's restart pick; every other single run stays one-shot.
    node_restart_open = (
        mode == "single" and action_scope == "new" and node_restart_max_attempts is not None
    )
    del _rest
    return locals()


class EditOnceMarkLost(RuntimeError):
    """The commit's restart-restore mark changed no lease row; the commit is rolled back with it."""


def _commit_edit_once(db_source_access, issued_to: str, run: dict, run_id: str, token_id: str, committed_at: str,
                      *, holds_group_lease: bool) -> str:
    """The one-shot commit and its mark on the run's lease row, in one transaction.

    A restart therefore never finds a consumed edit_once whose lease row lacks the commit stamp the startup restore
    needs. A mark that changes no row raises and takes the commit back with it; the caller then aborts the handoff
    like any other commit failure, and the token revoke rolls the claim back to edit_once. A run without a group
    lease (project-scoped or Graph) has no row to mark, and the startup reclaim never looks for one.
    """
    with get_store().transaction():
        outcome = db_source_access.commit(issued_to, run["project_id"], run["group_id"], token_id, committed_at)
        if outcome == "COMMITTED" and holds_group_lease and not db_group_ai_leases.mark_edit_once_commit(
                run["group_id"], run_id, issued_to, committed_at):
            raise EditOnceMarkLost(run_id)
    return outcome


def _start_launch_run(
    *, run, chain, mention, issue, issued_to, run_id, project_scoped, graph_exec_id, document_review_loop,
    mode, group_id, action_scope, merge_id, doc_ref, docs_target, continuation_instruction_mode,
    continuation_auto_approve_item_seqs, capability_warning, db_source_access,
    **_rest,
) -> dict:
    # Last check before the run is registered; the rollback also deletes the scratch made above.
    _stop_if_start_cancelled()
    # the chat run start port -- command
    # capability and the conversation head the run starts from. Chat-only and never
    # refuses the run. No-op when nothing is registered. the start-tree
    # snapshot moved to the worker (chat_run_hooks.chat_run_prepare), off this request.
    chat_run_hooks.chat_run_start(run)
    # every run gets a handoff gate. The worker thread must not run its
    # real body (in particular the ai_invoke_started broadcast) until this
    # opens -- see worker._worker()'s own gate wait at its very top.
    gate = HandoffGate()
    run["handoff_gate"] = gate
    _note_issued_raw_token(run, run.get("raw_token"))
    _note_issued_prompt(run, mention)
    if document_review_loop is not None:
        # the loop's first token is bound to the run before the
        # run is registered or its worker exists (see _bind_review_loop_first_hop).
        _bind_review_loop_first_hop(
            run, holds_group_lease=bool(not project_scoped and not graph_exec_id),
        )
    _register_run(run, chain)

    thread = threading.Thread(
        target=_svc()._worker,
        args=(run, chain, mention),
        daemon=True,
        name=f"ai-invoke-{run_id}",
    )
    thread.start()

    # branch on claim presence only through issue.one_shot_claimed; do not create
    # two worker implementations. Every non-chat and every chat read_only/edit run has
    # one_shot_claimed falsy and takes the direct-open branch below; only a chat
    # edit_once run that actually won the claim CAS carries seal/commit/open.
    if issue.get("one_shot_claimed"):
        if not gate.seal():
            # (b): the worker's own PENDING wait already won CAS
            # PENDING -> ABORT and already ran abort_handoff itself -- do not repeat it
            # (only the CAS winner cleans up instead of admitting).
            raise _http_error(500, "ai_invoke_worker_gate_lost", _GATE_LOST_MESSAGE)
        # Microseconds, so restore_once can tell this commit's stamp from any later write of the row: every
        # other writer (a settings save, a claim, a card hold) stamps whole seconds, even in the same second.
        committed_at = datetime.now(_COMMIT_TZ).isoformat(timespec="microseconds")
        try:
            commit_outcome = _commit_edit_once(
                db_source_access, issued_to, run, run_id, issue["token_id"], committed_at,
                holds_group_lease=not project_scoped and not graph_exec_id,
            )
        except Exception:
            # Admission itself hits the failure here, so admission itself claims ABORT
            # and runs cleanup (unlike the two races above, where the worker got there
            # first). token_service.revoke (inside _abort_handoff) performs the
            # Edit_once rollback as its own side effect -- no separate rollback call.
            if gate.abort():
                _abort_handoff(run, "commit_exception")
            raise _http_error(500, "ai_invoke_worker_gate_lost", _GATE_LOST_MESSAGE) from None
        if commit_outcome == "ALREADY_CLEARED":
            # A user PATCH or the stale-recovery sweep cleared the marker first. The
            # Copy path has its own 409 chat_one_shot_claim_superseded for this;
            # The invoke path unifies every gate-loss cause behind one code.
            if gate.abort():
                _abort_handoff(run, "claim_already_cleared")
            raise _http_error(500, "ai_invoke_worker_gate_lost", _GATE_LOST_MESSAGE)
        # What a user cancel needs to give the one time back (user_chat_source_access.restore_once_for_run).
        run["chat_edit_once_commit"] = {"user_id": issued_to, "updated_at": committed_at}
        if not gate.open_after_seal():
            logger.error(
                "one_shot_consumed_without_handoff run_id=%s token_id=%s",
                run_id, issue["token_id"],
            )
            # (c): the SEALED watchdog inside the worker thread already won
            # CAS SEALED -> ABORT and already ran abort_handoff itself.
            raise _http_error(500, "ai_invoke_worker_gate_lost", _GATE_LOST_MESSAGE)
    else:
        if not terminal.open_successor_gate(gate):
            if gate.abort():
                _abort_handoff(run, "predecessor_terminalized")
            # (a): the worker's own PENDING wait already won CAS
            # PENDING -> ABORT and already ran abort_handoff itself.
            raise _http_error(500, "ai_invoke_worker_gate_lost", _GATE_LOST_MESSAGE)

    return {
        "ok": True,
        "run_id": run_id,
        "status": "running",
        "lease_scope": run["lease_scope"],
        "observed_during_card_run": run["observed_during_card_run"],
        "mode": mode,
        "group_id": group_id,
        # (rejection 1) - the run identity keys the browser gates on, on
        # the ONE payload that still omitted them. The `ai_invoke_started` SSE frame ships
        # them (worker._worker) and so does GET /ai-invoke/{run_id} (diagnostics.get_status),
        # so a caller that adopts its OWN start response - the only way to show a run before
        # the first SSE frame arrives - built an entry with action_scope=None. That entry is
        # not `isScreenOwnedRun`, so MainPanel covers the dialog that started the run and no
        # surface says the call began; the operator sees a press that changes nothing. Ship
        # these from all three places or from none.
        # (Deliberately ASCII: the 0430 census caps this file's Korean lines and it is full.)
        "project_id": run["project_id"],
        "action_scope": action_scope,
        "merge_id": merge_id,
        "doc_ref": doc_ref,
        "docs_target": docs_target,
        "chain_id": run["chain_id"],
        "chain_docs_target": run["chain_docs_target"],
        "chain_docs_reached": run["chain_docs_reached"],
        "continuation_instruction_mode": (
            continuation_instruction_mode if mode == "continuous" else None
        ),
        "continuation_auto_approve_item_seqs": (
            continuation_auto_approve_item_seqs if mode == "continuous" else None
        ),
        # work item 3: the start response already answers it — the requested and
        # normalised mode (and whether normalisation fired), this hop's real worker slot and
        # document type, and the N/T the server handled with no worker. If these were only
        # known after the run, "the N/T vanished" could never be checked while it runs.
        "continuation_instruction_mode_requested": run[
            "continuation_instruction_mode_requested"
        ],
        "continuation_instruction_mode_normalized": run[
            "continuation_instruction_mode_normalized"
        ],
        "continuation_instruction_mode_fallback_applied": run[
            "continuation_instruction_mode_fallback_applied"
        ],
        "hop_item_seq": run["hop_item_seq"],
        # start response: the selection as stored, plus what it resolved to for THIS
        # hop. docs_target above is deliberately untouched — review rounds are not documents,
        # so a reviewed chain and an unreviewed one report the same target.
        "continuation_review_count_overrides": run["continuation_review_count_overrides"],
        "continuation_reviewer_overrides": run["continuation_reviewer_overrides"],
        "hop_kind": run["hop_kind"],
        "hop_review_count": run["hop_review_count"],
        "hop_reviewer_provider_id": run["hop_reviewer_provider_id"],
        "hop_reviewer_provider_name": run["hop_reviewer_provider_name"],
        "worker_document_type": run["worker_document_type"],
        "auto_handled_item_seqs": run["auto_handled_item_seqs"],
        "provider": oracle._provider_brief(chain[0]),
        "selected_provider_source": run["selected_provider_source"],
        "fallback_allowed": run["fallback_allowed"],
        "warnings": [capability_warning] if capability_warning is not None else [],
        "attempt_no": 1,
        "started_at": run["started_at"],
        # [hop budget]: the budget and its wall-clock deadline travel with every
        # start / status / finish payload, so nobody has to reconstruct them from logs again.
        "timeout_sec": run["timeout_sec"],
        "deadline_at": run["deadline_at"],
        "document_review_loop": _svc().document_review_loop_payload(run),
    }
