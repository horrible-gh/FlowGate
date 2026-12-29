"""The mention and the token issuer of an AI run start, made anew for every request."""
from __future__ import annotations

from typing import Optional
import logging

from fastapi import HTTPException

from flowgate.workspace.document.repository import documents as db_docs
from flowgate.ai.invoke import service as ai_invoke_service
from flowgate.flow.card.identity import card_memo_hooks
from flowgate.ai.prompt import invoke_mention as invoke_mention_service
from flowgate.account.identity.tokens import service as token_service
from flowgate.flow.workflow.pipeline import prompt_copy as prompt_copy_service
from flowgate.ai.invoke.routes_support import (
    _RESOLVE_BASE_DIRTY_CONTRACT, _operator_facing_api_base, build_rework_mention,
)
from flowgate.ai.invoke.start_checks import StartPlan
from flowgate.ai.invoke.start_fields import workflow_decision_service

logger = logging.getLogger("flowgate.ai.invoke.routes")


def make_mention_builder(plan: StartPlan):
    """The ``mention_builder`` of the run: the text its worker reads."""
    # The mention is built through the exact token_routes path so the prompt the
    # invoked AI reads stays byte-identical to the copy-mention flow.
    from flowgate.account.identity.tokens import routes as _token_routes

    body, request, user_id, group_id = plan.body, plan.request, plan.user_id, plan.group_id
    locale, is_continuous, token_scope, dirty = plan.locale, plan.is_continuous, plan.token_scope, plan.dirty

    def _standard_mention(raw_token: str, scratch_dir: str, ref_doc_ids=None):
        return _token_routes._build_mention_for_token(
            doc_ref=body.doc_ref,
            group_id=group_id,
            project_id=body.project,
            scratch_dir=scratch_dir,
            raw_token=raw_token,
            request=request,
            ref_doc_ids=ref_doc_ids,
            action_scope=token_scope,
            locale=locale,
            continuous=is_continuous,
            merge_id=body.merge_id,
            # (incidental): the review-mode flag previously never reached the
            # mention builder, so a review-mode first hop got the no-stop block instead
            # of the Q-allowed review variant.
            continuous_review_mode=body.continuation_review_mode,
        )

    def _mention_builder(raw_token: str, scratch_dir: str):
        # Each extra scope reproduces the text its [copy mention] counterpart put on the
        # clipboard (parallel-invoke; builders in invoke_mention_service).
        if body.action_scope == "chat":
            # one inspect, reused for both token_id and the real
            # source_access this token was fixed with at issue time.
            _chat_token_rec = token_service.inspect_for_replay(raw_token)
            return invoke_mention_service.build_conversation_mention(
                doc_id=body.doc_ref,
                project=body.project,
                module=body.module,
                group_name=group_id,
                raw_token=raw_token,
                token_id=_chat_token_rec["token_id"],
                api_base_url=_operator_facing_api_base(request),
                # the AI turn header carries the provider. Unlike the copy path,
                # here the server knows who is being invoked — but only when the run
                # cannot fall back to a different provider (see the helper's docstring).
                provider=ai_invoke_service.resolve_pinned_provider_name(
                    body.project, body.provider_id,
                ),
                provider_id=body.provider_id,
                # whoever pressed [AI invoke]. Their saved range decides how
                # far back the worker is told to start reading.
                user_id=user_id,
                source_access=_chat_token_rec.get("source_access"),
                # "execute" for an execute-mode chat token.
                command_access=_chat_token_rec.get("command_access"),
                # an edit-once token is told so whether it took the claim itself or goes on with a blocked call's.
                one_shot_claimed=True if _chat_token_rec.get("chat_mode") == "edit_once" else None,
                # the screen the call was made from, as fixed on the token ("mobile": no card surface).
                client_device=_chat_token_rec.get("client_device"),
                client_source_access_mode=body.client_source_access_mode,
                pending_message_seqs=body.pending_message_seqs,
                # this token belongs to a live run, so the CLI
                # provider is told how to request commands for it (chat run hook port).
                command_execution=True,
                locale=locale,
            )
        if body.action_scope == "rework":
            base = _standard_mention(raw_token, scratch_dir)
            if not base:
                return None
            return build_rework_mention(
                base=base, doc_ref=body.doc_ref, group_id=group_id,
                reject_reason=body.reject_reason, locale=locale,
            )
        if body.action_scope == "vr_correction":
            try:
                prompt = prompt_copy_service.build_prompt(
                    doc_id=body.doc_ref, actor_user_id=user_id, locale=locale,
                ).get("prompt_text") or ""
            except Exception:
                prompt = ""
            # The copied VR prompt carries no token; the invoked worker still needs
            # credentials, so the standard edit mention follows the copy text.
            base = _standard_mention(raw_token, scratch_dir)
            if not base:
                return None
            return (prompt + invoke_mention_service.SECTION_SEPARATOR + base) if prompt else base
        if body.action_scope == "resolve_base_dirty":
            base = _standard_mention(raw_token, scratch_dir)
            if not base:
                return None
            files = "\n".join(f"- {path}" for path in dirty)
            contract = _RESOLVE_BASE_DIRTY_CONTRACT.get(
                locale, _RESOLVE_BASE_DIRTY_CONTRACT["en"]
            ).format(files=files)
            return contract + base
        if body.action_scope == "resolve_conflict":
            from flowgate.delivery.gate.merge import conflict as conflict_service
            base = _standard_mention(raw_token, scratch_dir)
            if not base:
                return None
            from flowgate.ai.invoke.engine.admission import CONFLICT_MENTION_MAX_CHARS
            messages = list(body.messages or [])
            mention = invoke_mention_service.prepend_messages_section(base, messages, locale)
            # The commit list is guidance only. It gets whatever room the admission
            # limit leaves after the mention without it, so adding it can never turn an
            # acceptable prompt into conflict_prompt_too_large; with no room it is left out.
            probe = invoke_mention_service.prepend_messages_section(base, messages + ["x"], locale)
            room = CONFLICT_MENTION_MAX_CHARS - len(mention) - (len(probe) - len(mention) - 1)
            commits = conflict_service.update_conflict_commits(
                group_id, int(body.merge_id), max_chars=room,
            ) if room > 0 else ""
            if commits:
                with_commits = invoke_mention_service.prepend_messages_section(
                    base, messages + [commits], locale,
                )
                if len(with_commits) <= CONFLICT_MENTION_MAX_CHARS:
                    return with_commits
                logger.warning("resolve_conflict commit list dropped: over limit group=%s merge=%s",
                               group_id, body.merge_id)
            return mention
        if body.action_scope == "next_step_message":
            base = _standard_mention(raw_token, scratch_dir, ref_doc_ids=body.selected_docs)
            if not base:
                return None
            return invoke_mention_service.prepend_messages_section(
                base, body.messages or [], locale,
            )
        if body.action_scope == "design_handoff":
            context = invoke_mention_service.build_design_handoff_context(
                types=body.design_types or [],
                mode=body.design_mode or "batch",
                doc_ref=body.doc_ref,
                locale=locale,
                first_label=body.design_first_label,
            )
            base = _standard_mention(raw_token, scratch_dir)
            if not base:
                return None
            return context + invoke_mention_service.SECTION_SEPARATOR + base
        if body.action_scope == "edit":
            # (CH): the per-document AI invoke ([edit-AI invoke], reused by
            # the v0.2 document tab) hands the person's comment to the AI as next_step_message does, and an AI
            # working on a Designer card's document reads that card's memos turned on for AI reading.
            base = _standard_mention(raw_token, scratch_dir)
            if not base:
                return None
            base = card_memo_hooks.prepend_memo_section(base, group_id, doc_id=body.doc_ref)
            return invoke_mention_service.prepend_messages_section(base, body.messages or [], locale)
        return _standard_mention(raw_token, scratch_dir)

    return _mention_builder


def select_issue_builder(plan: StartPlan):
    """``(issue_builder, continuous_first_hop)``: the scope's own token issuer, None for the standard one.

    The engine writes ``loop_stage`` on the returned function and reads its ``ai_run_id`` parameter by name, so it is
    a plain function made for this request and returned unwrapped."""
    body, request, user_id = plan.body, plan.request, plan.user_id
    locale, is_continuous = plan.locale, plan.is_continuous
    continuation_auto_approve_item_seqs = plan.continuation_auto_approve_item_seqs
    loop = body.document_review_loop

    issue_builder = None
    # set only on the continuous first-hop branch below.
    continuous_first_hop = False
    # the rejected-state rework entry may now also carry
    # document_review_loop. It must reuse this SAME stage-aware issuer, not a second copy —
    # `loop_stage` (set below by admission.py from compute_review_baseline()) is what actually
    # decides review-scoped vs rework-scoped issuance, so the loop's first hop comes out
    # identical whether the dialog was opened on 'review' or on 'rework'. An ordinary
    # one-shot rework (no loop) must NOT take this path — it stays on _build_mention's
    # 'rework' branch below, unchanged.
    if body.action_scope == "review" or (body.action_scope == "rework" and loop is not None):
        # the keyword MUST be declared here. _call_issue_builder
        # inspects this signature and only hands the run id to a builder that names it, so a
        # bare `def _issue_review():` minted a review token with ai_run_id NULL — and the
        # reviewing worker was then refused by the very lease its own run had just taken
        # (mutation_policy: GROUP_AI_RUN_OWNER_MISMATCH). `_issue_first_hop` below is the
        # shape every issuer in this file has to keep.
        def _issue_review(ai_run_id: Optional[str] = None):
            # a document_review_loop hop currently at the rework stage needs an
            # edit-scoped token — its worker calls POST /inbox action=edit, which 403s
            # ("Context binding mismatch") on anything but an edit-scoped token. This mirrors
            # _spawn_rework_hop's issue_rework_request for the continuous-chain review gate.
            # start_run/_worker set this attribute to the loop's current stage before every
            # issue/reissue call for a loop run; a plain (non-loop) review invocation never
            # sets it, so it keeps issuing a review-scoped token exactly as before.
            if getattr(_issue_review, "loop_stage", None) == ai_invoke_service.REWORK_HOP_KIND:
                return invoke_mention_service.issue_rework_request(
                    doc_id=body.doc_ref,
                    issued_to=user_id,
                    api_base_url=_operator_facing_api_base(request),
                    locale=locale,
                    ai_run_id=ai_run_id,
                )
            issued = workflow_decision_service.request_review(
                doc_id=body.doc_ref,
                issued_to=user_id,
                api_base_url=_operator_facing_api_base(request),
                ref_doc_ids=None,
                locale=locale,
                ai_run_id=ai_run_id,
                loop_start=getattr(_issue_review, "loop_start", None),
            )
            return {
                "raw_token": issued["token"],
                "token_id": issued["token_id"],
                "scratch_dir": issued["scratch_dir"],
                "mention": issued.get("mention") or "",
            }
        issue_builder = _issue_review
    if body.action_scope == "failure_origin_review":
        def _issue_failure_origin_review(ai_run_id: Optional[str] = None):
            from flowgate.delivery.verify.repository import ts_runs as db_test_runs
            from flowgate.delivery.report.review import (
                failure_origin_review as failure_origin_review_service,
            )

            runs = db_test_runs.list_by_doc(body.doc_ref or "")
            target = next(
                (run for run in runs if run.get("status") == "failed"
                 and run.get("failure_origin") is None),
                None,
            )
            if target is None:
                raise HTTPException(status_code=409, detail="failure_origin_target_missing")
            doc = db_docs.get_by_id(body.doc_ref or "")
            if doc is None:
                raise HTTPException(status_code=404, detail="doc_not_found")
            return failure_origin_review_service.issue_failure_origin_review(
                doc=doc, run=target, issued_to=user_id,
                api_base_url=_operator_facing_api_base(request), ai_run_id=ai_run_id,
            )
        issue_builder = _issue_failure_origin_review
    if body.action_scope == "workflow_sequence_edit":
        # (defect 1): the invoke twin of WorkflowDecisionModal's [copy mention].
        # Same issuer as POST /workflow/sequence-edit-request, so the worker reads the exact
        # prompt the clipboard path produced — only the delivery differs.
        # same structural gap as review, simply never exercised since the
        # lease landed. Declared here so it can never surface as its own bug report.
        def _issue_sequence_edit(ai_run_id: Optional[str] = None):
            issued = workflow_decision_service.request_sequence_edit(
                doc_id=body.doc_ref or "",
                issued_to=user_id,
                api_base_url=_operator_facing_api_base(request),
                locale=locale,
                ai_run_id=ai_run_id,
            )
            return {
                "raw_token": issued["raw_token"],
                "token_id": issued["token_id"],
                "scratch_dir": issued["scratch_dir"],
                "mention": issued.get("mention") or "",
            }
        issue_builder = _issue_sequence_edit
    if body.action_scope == "test_run":
        # (defect 2): the invoke twin of TestRunStrip's delegation copy.
        # issue_test_run_request returns the raw token under "token" (not "raw_token"),
        # so it is remapped here to the issue_builder contract start_run expects.
        def _issue_test_run(ai_run_id: Optional[str] = None):
            from flowgate.delivery.verify.runs import service as test_run_service

            issued = test_run_service.issue_test_run_request(
                doc_id=body.doc_ref or "",
                issued_to=user_id,
                api_base_url=_operator_facing_api_base(request),
                locale=locale,
                ai_run_id=ai_run_id,
            )
            return {
                "raw_token": issued["token"],
                "token_id": issued["token_id"],
                "scratch_dir": issued["scratch_dir"],
                "mention": issued.get("mention") or "",
            }
        issue_builder = _issue_test_run
    if body.action_scope == "workflow_decide":
        def _issue_workflow_decision(ai_run_id: Optional[str] = None):
            return workflow_decision_service.request_workflow_decision(
                doc_id=body.doc_ref or "",
                issued_to=user_id,
                api_base_url=_operator_facing_api_base(request),
                locale=locale,
                continuous=is_continuous,
                continuation_review_mode=body.continuation_review_mode,
                continuation_instruction_mode=body.continuation_instruction_mode,
                ai_run_id=ai_run_id,
            )
        issue_builder = _issue_workflow_decision
    elif is_continuous and body.action_scope == "new" and not body.continuation_review_mode:
        # ④ / the review: the continuous first hop used to mint the
        # token directly, bypassing advance_workflow — the ONLY place instruction heads
        # (N/T) are auto-created + auto-approved for an unmanned chain. Starting on an
        # N/T head therefore handed the AI the instruction document to write by hand.
        # Route the first hop through advance_workflow, exactly like every later inbox
        # self-chain hop. Review mode stays on the direct-issue path above: the
        # pre-flight Q phase must not create documents.
        def _issue_first_hop(ai_run_id: Optional[str] = None):
            adv = workflow_decision_service.advance_workflow(
                doc_id=body.doc_ref,
                issued_to=user_id,
                api_base_url=_operator_facing_api_base(request),
                locale=locale,
                continuous=True,
                continuation_target_seq=body.continuation_target_seq,
                continuation_review_mode=body.continuation_review_mode,
                # defect ②: forward the instruction mode, exactly like
                # _issue_workflow_decision above. Omitting it let it normalize to
                # auto_approved, which then got baked into the token and propagated down the
                # whole chain — so [write the instruction, then proceed](ai_direct) died on every hop, not just
                # the first, and N/T instruction steps were silently auto-approved away.
                continuation_instruction_mode=body.continuation_instruction_mode,
                # the first hop's token carries its run id too, so the
                # tokens table can answer "which execution held this?" from hop 1 onward.
                ai_run_id=ai_run_id,
                continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
            )
            return {
                "raw_token": adv["token"],
                "token_id": adv["token_id"],
                "scratch_dir": adv["scratch_dir"],
                "mention": adv["mention"],
                # which document this hop's worker actually was, and which
                # N/T the server handled with no worker attached at all. These must reach the
                # run record for "the N/T vanished" to be explainable afterwards.
                "worker_document_type": adv.get("worker_document_type"),
                "auto_handled_item_seqs": adv.get("auto_handled_item_seqs") or [],
            }
        issue_builder = _issue_first_hop
        continuous_first_hop = True

    return issue_builder, continuous_first_hop
