"""The first two phases of ``admission.start_run``: which provider chain this run gets
(stage, step override, stored step, pin, request, document type, capability check), then
the group/chat lease, run identity, worktree guard and docs target.

``start_run`` hands each phase its locals and keeps what the phase returns. Modules above
this layer and ``admission``'s own helpers arrive as arguments (``graph_execution_hooks``,
``_refuse_unavailable_stored_provider``), so this module adds no import edge and no cycle.
"""

from __future__ import annotations

from fastapi import HTTPException
from flowgate.workspace.project.templates import provision as template_provision
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.workspace.document.core.roots import live as live_root
from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.ai.invoke.repository import chat_ai_leases as db_chat_ai_leases
from flowgate.infra.db.connection import now_iso
from flowgate.delivery.gate.merge import review as git_service
from flowgate.account.identity.tokens import service as token_service
from flowgate.account.settings.ai import service as ai_settings_service

from flowgate.shared import ai_run_ports

from flowgate.ai.invoke import chat_run_hooks
from flowgate.ai.invoke.engine import oracle
from flowgate.ai.invoke.engine import review
from flowgate.ai.invoke.engine.runtime import (
    PROVIDER_UNAVAILABLE_CODE,
    PROVIDER_UNAVAILABLE_MESSAGE,
    REVIEW_HOP_KIND,
    REWORK_HOP_KIND,
    _http_error,
    _svc,
    admission_run_id,
    logger,
)
from flowgate.ai.invoke.engine.admission_guards import (
    START_CANCELLED_MESSAGE,
    _RUN_ID_COLLISION_COPY,
    _is_project_scoped_run,
)
from flowgate.ai.invoke.engine.admission_register import (
    _card_refusal_detail,
    _record_lease_admission_rejected,
    _refuse_frozen_group,
)
from flowgate.ai.invoke.engine.admission_hops import _continuation_docs_target


def _start_select_provider(
    *, project_id, group_id, doc_ref, action_scope, mode, issued_to, provider_id, provider_pinned,
    continuation_instruction_mode, continuation_auto_approve_item_seqs, continuation_provider_overrides,
    continuation_reviewer_overrides, continuation_reworker_provider_id, document_review_loop,
    responder_startup_policy, issue_builder, completion_oracle, merge_id, graph_exec_id,
    invocation_origin, capability_warning_ack, graph_execution_hooks, _refuse_unavailable_stored_provider,
    **_rest,
) -> dict:
    from flowgate.flow.workflow.decision.service import (
        normalize_continuation_auto_approve_item_seqs,
        normalize_continuation_instruction_mode,
    )

    project_scoped = _is_project_scoped_run(action_scope, merge_id)
    if not project_scoped and group_id:
        try:
            claim = git_service.get_branch_merge_group_claim(group_id)
        except Exception as exc:
            raise _http_error(
                500,
                "branch_merge_claim_query_failed",
                f"failed to query branch merge claim for group '{group_id}': {exc}",
                group_id=group_id,
            ) from exc
        if claim is not None:
            raise _http_error(
                409,
                "branch_merge_claim_active",
                f"group '{group_id}' has an active branch merge claim",
                group_id=group_id,
                claim=claim,
            )
    requested_continuation_instruction_mode = continuation_instruction_mode
    # stage selection precedes provider-chain selection. In particular,
    # an unaddressed rejection starts with the fixed rework provider, never the reviewer.
    graph_loop_state = None
    author_revision = False
    if document_review_loop is not None:
        graph_loop_state = graph_execution_hooks.call("loop_state", graph_exec_id) if graph_exec_id else None
        if graph_loop_state:
            document_review_loop = dict(graph_loop_state["loop"])
            initial_stage = document_review_loop["current_stage"]
        else:
            document_review_loop = dict(document_review_loop)
            document_review_loop.update(_svc().compute_review_baseline(doc_ref))
            if document_review_loop.get("answer_rework") and document_review_loop.get("rework_provider_id"):
                # The writer reworks with its questions' answers first (``execution._loop_baseline``)
                document_review_loop["starts_with_rework"] = True
            elif document_review_loop["starts_with_rework"] and review.reworked_since_rejection(doc_ref):
                # A test card's scenario already reworked since its rejection is reviewed (written with the loop row)
                document_review_loop.update({"starts_with_rework": False, review.REWORKED_KEY: True})
            initial_stage = (
                REWORK_HOP_KIND if document_review_loop["starts_with_rework"] else REVIEW_HOP_KIND
            )
        # WP-4: a loop with no rework AI (its author revises) is refused in rework and stores its
        # reviewer in the row's rework column; the run carries the fact for its checkpoints (``review_loop_author_revision``).
        author_revision = review.admit_author_revision_loop(document_review_loop, initial_stage)
        provider_id = review.resolve_loop_provider(document_review_loop, initial_stage)
        provider_pinned = True
    continuation_instruction_mode = normalize_continuation_instruction_mode(
        requested_continuation_instruction_mode
    )
    continuation_auto_approve_item_seqs = normalize_continuation_auto_approve_item_seqs(
        continuation_auto_approve_item_seqs
    )
    effective = ai_settings_service.resolve_effective(project_id)
    # explicit choices may name the requester's own runnable AI;
    # the unpinned fallback chain below is narrowed back to system AI.
    try:
        personal = ai_settings_service.personal_selectable(issued_to)
    except Exception:  # noqa: BLE001 -- fail closed: an unreadable own-AI list selects none of them
        logger.warning("ai-invoke: own AI lookup failed for the requester", exc_info=True)
        personal = []
    chain = (effective.get("providers") or []) + personal
    # A card run names its card's AI, and several people place cards in one Flow run. A personal
    # AI the card names is admitted by ITS OWNER's project access (not by who started the run); it is
    # appended only when named, so nobody else's AI is ever offered and the fallback chain is untouched.
    card_run = ai_settings_service.is_card_run(graph_exec_id, invocation_origin)
    card_refusals: dict = {}

    def _admit_card_ai(pid) -> None:
        if (not card_run or not isinstance(pid, str) or not pid
                or any(p.get("id") == pid for p in chain)):
            return
        try:
            reason = ai_settings_service.card_personal_refusal(project_id, pid)
            entry = ai_settings_service.card_personal_provider(project_id, pid) if reason is None else None
        except Exception:  # noqa: BLE001 -- fail closed
            logger.warning("ai-invoke: card AI owner lookup failed", exc_info=True)
            reason, entry = "owner_check_unreadable", None
        if entry is not None:
            chain.append(entry)
        elif reason != "not_a_personal_ai":
            card_refusals[pid] = reason

    if card_run:
        named = [provider_id, continuation_reworker_provider_id,
                 (document_review_loop or {}).get("reviewer_provider_id"),
                 (document_review_loop or {}).get("rework_provider_id")]
        named += list((responder_startup_policy or {}).get("provider_ids") or [])
        for overrides in (continuation_provider_overrides, continuation_reviewer_overrides):
            if isinstance(overrides, dict):
                named += list(overrides.values())
        for pid in named:
            _admit_card_ai(pid)
    selectable_chain = chain
    chain_source = effective.get("source")
    selected_provider_source = (
        "review_loop" if document_review_loop is not None else "project_default"
    )
    # A per-step override names this exact hop and remains the highest tier. the earlier implementation
    # deliberately removes every startup fallback tail from an explicit choice: a provider
    # that cannot start fails visibly instead of silently switching to a more expensive one.
    step_override_provider = None
    if mode == "continuous" and continuation_provider_overrides:
        step_override_provider = _svc()._resolve_continuation_hop_override(
            doc_ref,
            continuation_provider_overrides,
            chain,
            continuation_instruction_mode=continuation_instruction_mode,
            continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        )

    stored_provider_id = None
    stored_provider_name = None
    stored_provider_item_seq = None
    if (
        mode == "continuous"
        and not step_override_provider
        and not (provider_pinned and provider_id)
    ):
        stored_provider_id, stored_provider_name, stored_provider_item_seq = _svc().stored_hop_provider(
            doc_ref,
            continuation_instruction_mode=continuation_instruction_mode,
            continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        )
    _admit_card_ai(stored_provider_id)
    stored_provider_active = bool(
        stored_provider_id
        and any(provider.get("id") == stored_provider_id for provider in chain)
    )

    if responder_startup_policy is not None:
        if mode != "single" or action_scope != "edit" or completion_oracle is None or issue_builder is None:
            raise _http_error(422, "invalid_responder_startup_policy", "Q-answer startup policy required.")
        enabled = {provider.get("id"): provider for provider in chain}
        provider_ids = responder_startup_policy["provider_ids"]
        if not responder_startup_policy.get("retry_without_answer"):
            provider_ids = list(dict.fromkeys(provider_ids))
        chain = [enabled[pid] for pid in provider_ids if pid in enabled]
        selected_provider_source = "question_responder"
    elif step_override_provider:
        selected = next(
            (provider for provider in chain if provider.get("id") == step_override_provider),
            None,
        )
        chain = [selected] if selected else []
        selected_provider_source = "step_override"
    elif mode == "continuous" and provider_pinned and provider_id:
        selected = next((provider for provider in chain if provider.get("id") == provider_id), None)
        if selected is None:
            raise _http_error(
                422, PROVIDER_UNAVAILABLE_CODE,
                PROVIDER_UNAVAILABLE_MESSAGE,
                **_card_refusal_detail(card_refusals, provider_id),
            )
        chain = [selected]
        selected_provider_source = "force_all"
    elif stored_provider_id:
        if not stored_provider_active:
            _refuse_unavailable_stored_provider(
                stored_provider_id, doc_ref, stored_provider_item_seq,
                invocation_origin, graph_exec_id,
                card_reason=card_refusals.get(stored_provider_id),
            )
        # An unpinned run still follows the persisted sequence assignment.
        selected = next(
            (provider for provider in chain if provider.get("id") == stored_provider_id),
            None,
        )
        chain = [selected] if selected else []
        selected_provider_source = "stored_sequence"
    elif provider_id:
        selected = next((provider for provider in chain if provider.get("id") == provider_id), None)
        if selected is None:
            raise _http_error(
                422, PROVIDER_UNAVAILABLE_CODE,
                PROVIDER_UNAVAILABLE_MESSAGE,
                **_card_refusal_detail(card_refusals, provider_id),
            )
        chain = [selected]
        selected_provider_source = (
            "review_loop" if document_review_loop is not None else "request"
        )
    elif mode == "continuous":
        hop_provider = _svc()._resolve_continuation_hop_provider(
            project_id,
            doc_ref,
            continuation_instruction_mode=continuation_instruction_mode,
            continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        )
        if hop_provider:
            selected = next(
                (provider for provider in chain if provider.get("id") == hop_provider),
                None,
            )
            if selected is not None:
                chain = [selected]
                selected_provider_source = "document_type"

    if chain is selectable_chain:
        # No tier named a provider: this is the fallback chain, which stays system AI only.
        chain = [p for p in chain if p.get("owner_scope") != "user"]
    if not chain:
        # "no provider was ever registered" used to be indistinguishable
        # from "the registered ones are all switched off" — both read as
        # no_enabled_provider, and the operator of a fresh install was sent to a
        # settings screen to toggle rows that do not exist. An install that skipped
        # the provider seed is a normal path now, so it gets its own code and the
        # command that fixes it.
        # source == "disabled" is excluded: that project turned AI off on purpose, so
        # "nothing is registered" would be a misleading thing to tell its operator.
        if chain_source != "disabled" and not effective.get("registered_count"):
            raise _http_error(
                409, "no_provider_registered",
                "No AI provider is registered. Register one in AI settings, "
                "or run the installer's provider step: ./setup-ai.sh "
                "(Windows: .\\setup-ai.ps1)",
            )
        raise _http_error(
            409, "no_enabled_provider",
            "No enabled AI provider for this project. Configure providers in AI settings.",
        )

    # Capability is checked only after the final provider resolution tier is known and before
    # any lease, token, run record, or worker side effect. This is the server authority: UI
    # badges are advisory and a caller cannot supply its own capability map.
    from flowgate.ai.providers.provider_capability import capability_finding
    doc_at_start = db_docs.get_by_id(doc_ref)
    doc_known = doc_at_start is not None           # read again once the lease is held (_refuse_converted_root)
    doc_type = (doc_at_start or {}).get("type")
    capability_warning = capability_finding(doc_ref, doc_type, chain[0])
    if capability_warning is not None:
        detail = {
            "code": (
                "provider_capability_restricted"
                if mode == "continuous" else "provider_capability_confirmation_required"
            ),
            "message": "The selected provider cannot modify source or run tests.",
            **capability_warning,
            "provider_resolution": (
                "override" if step_override_provider else
                "stored_step" if stored_provider_active else
                "pinned" if provider_pinned and provider_id else
                "selected" if provider_id else "effective_default"
            ),
        }
        # Continuous execution is never forceable. A single run accepts only literal True
        # on this request; no acknowledgement survives to a later run or hop.
        if mode == "continuous" or capability_warning_ack is not True:
            raise HTTPException(status_code=422, detail=detail)
    del _rest
    return locals()


def _stop_if_start_cancelled() -> None:
    """A chat press stopped while it is admitted ends at the next step boundary. The 409 unwinds what
    admission already took (lease, edit-once claim, token, scratch) through service.start_run's rollback. The press
    registry is interaction/chat's (runtime.start_requests.stop_requested), asked through chat_run_hooks."""
    if chat_run_hooks.chat_start_stop_requested():
        raise _http_error(409, "start_cancelled", START_CANCELLED_MESSAGE)


def _cancelled_chat_run(doc_ref) -> "dict | None":
    """The live chat run of conversation ``doc_ref`` that a cancel was accepted for and has not finished."""
    svc = _svc()
    with svc._runs_lock:
        for run in svc._runs.values():
            if run.get("action_scope") == "chat" and run.get("doc_ref") == doc_ref and run.get("status") == "cancelling":
                return run
    return None


def _refuse_converted_root(doc_ref, group_id, doc_known) -> None:
    """409 ``root_superseded`` when the start's document is a root an R<->B conversion succeeded, or its row is gone.

    Called once this start owns the Flow (its lease, or the claimed Graph execution): a conversion is refused from
    then on, so the row read here is final. One that committed after the start first read the document is seen here,
    before a token is issued. The raise gives the lease or the claim back through the start's own rollback.
    """
    doc = db_docs.get_by_id(doc_ref)
    if doc is None:
        refusal = live_root.gone_document_refusal(doc_ref, group_id) if doc_known else None
    else:
        refusal = live_root.converted_root_refusal(doc)
    if refusal is not None:
        raise _http_error(409, refusal["error"], refusal["detail"], **refusal)


def _start_acquire_lease(
    *, project_id, module, group_id, doc_ref, action_scope, mode, issued_to, provider_id, chain, chain_id,
    merge_id, continuation_target_seq, continuation_to_end, continuation_review_mode,
    continuation_instruction_mode, continuation_auto_approve_item_seqs, continuation_locale,
    completion_oracle, graph_exec_id, graph_attempt_id, graph_execution_hooks, chat_followup=False,
    client_source_access_mode=None, doc_known=False, edge_allowance_id=None,
    **_rest,
) -> dict:
    # (rejection 1-2) - a PROJECT-scoped run has no group of its own, so it
    # must not take a GROUP lease. `group_ai_leases.group_id` is a foreign key into `groups`
    # and the synthetic `<project>.none.0000` key has no row there, so the INSERT below died
    # with `FOREIGN KEY constraint failed` on every live press. `start_ai_invoke` does not
    # roll back on a raw IntegrityError, so the press answered 500 (the generic "could not
    # start" toast) AND left behind the project lease it had already taken, which turned
    # every retry for the next two minutes into "this project's AI cleanup is running".
    # The unit suites never saw it: their in-memory lease store has no foreign keys.
    # Admission for these runs is the PROJECT lease (`project_ai_leases`, taken by the route
    # before it calls in here); every other group-lease call in the run's life (heartbeat,
    # release, handoff, update_token) already no-ops on a missing row.
    # (Deliberately ASCII: the 0430 census caps this file's Korean lines and it is full.)
    project_scoped = _is_project_scoped_run(action_scope, merge_id)
    read_chat = False
    # card_read: an edit / edit-once / execute chat call taken as a read chat because a card holds the Flow
    # (token_service.resolve_chat_call_access, the same judgement as the token issue). It takes the conversation
    # lease, a read token and no command access. The wake-up call of card_followup asking for more than reading is
    # refused instead and retries.
    card_read = False
    if action_scope == "chat" and not graph_exec_id and not chat_followup:
        # This conversation's run was cancelled and is still being cleaned up. Its lease is held until the
        # cleanup (and the edit-once restore) is over, so the call is not refused: the browser resends it (409
        # start_pending, like a press still being admitted) and it is admitted once the cleanup is done.
        cleaning = _cancelled_chat_run(doc_ref)
        if cleaning is not None:
            raise _http_error(409, "start_pending", "The stopped AI call is still being cleaned up; ask again shortly.",
                              run_id=cleaning["run_id"])
    if action_scope == "chat" and not graph_exec_id:
        if edge_allowance_id:
            token_service.refuse_while_card_runs(group_id, continuation_locale)
        # A call that goes on with the edit-once of the blocked call edits, whatever mode is saved or shown by now.
        if not ai_run_ports.chat_edge_allowance_carries(edge_allowance_id):
            source_access, deferred, card_read = token_service.resolve_chat_call_access(
                issued_to, project_id, group_id,
                token_service.CARD_RUN_REFUSE if chat_followup or edge_allowance_id
                else token_service.CARD_RUN_DOWNGRADE,
                continuation_locale,
                # A call the screen showed narrower is admitted narrower (as a card read while a card holds the Flow).
                client_mode=client_source_access_mode, chat_doc_id=doc_ref)
            read_chat = source_access == "read" and not deferred
    if not project_scoped:
        _refuse_frozen_group(group_id)
    # Durable lease admission is authoritative. Memory remains only a UI/live-process signal.
    active = (db_chat_ai_leases.get_active(doc_ref) if read_chat else
              None if project_scoped else db_group_ai_leases.get_active(group_id))
    handoff_allowed = bool(
        active
        and not graph_exec_id
        and active.get("state") == "releasing"
        and chain_id
        and active.get("chain_id") == chain_id
    )
    if active is not None and not handoff_allowed:
        if read_chat:
            raise _http_error(409, "run_in_progress", "A read chat is already running for this conversation.",
                              run_id=active["run_id"], doc_ref=doc_ref, lease_scope="conversation")
        _record_lease_admission_rejected(
            group_id=group_id, project_id=project_id, doc_ref=doc_ref, action_scope=action_scope,
            chain_id=chain_id, issued_to=issued_to,
            provider_id=(chain[0].get("id") if chain else provider_id),
            active=active, handoff_allowed=handoff_allowed, admission_stage="pre_acquire",
        )
        raise _http_error(409, "run_in_progress", "An AI run is already in progress for this group.",
                          run_id=active["run_id"])
    # Claim the Graph launcher before preparing its worktree. A duplicate must
    # lose admission before it can touch or fail the winner's workspace.
    from uuid import uuid4
    from flowgate.ai.invoke.repository import ai_run_identity
    from flowgate.ai.invoke.engine.runtime import admission_identity
    execution_nonce = str(uuid4())
    started_at = now_iso()

    def claim_identity():
        ai_run_identity.claim({"run_id": run_id, "execution_nonce": execution_nonce,
                               "project_id": project_id, "group_id": group_id,
                               "started_at": started_at})
        admission_identity.set({"run_id": run_id, "execution_nonce": execution_nonce,
                                "project_id": project_id, "group_id": group_id,
                                "started_at": started_at, "action_scope": action_scope,
                                "graph_exec_id": graph_exec_id, "graph_attempt_id": graph_attempt_id})

    if graph_exec_id:
        run_id = _svc()._next_run_id()
        claim_identity()
        graph_attempt_id = graph_execution_hooks.call("admit", graph_exec_id, run_id, group_id, graph_attempt_id)
        if not project_scoped:
            _refuse_converted_root(doc_ref, group_id, doc_known)
    # refuse before minting a token / creating scratch — a run that would
    # execute in the base tree must not start at all, and failing here keeps the
    # rollback trivial (nothing has been created yet). The doc's branch is only the
    # fallback-branch hint; the guard itself is about the group worktree.
    _stop_if_start_cancelled()
    graph_source_root = None
    if not read_chat:
        graph_source_root = _svc()._require_group_worktree(
            project_id, module, group_id,
            (db_docs.get_by_id(doc_ref) or {}).get("branch") or "main",
            locale=template_provision.normalize_locale(continuation_locale),
            action_scope=action_scope,
            **({"graph_exec_id": graph_exec_id} if graph_exec_id else {}),
            **({"merge_id": merge_id} if project_scoped and merge_id is not None else {}),
            # A stop is also seen once the base checkout is ready / before the provision job is joined.
            **({} if graph_exec_id else {"should_stop": chat_run_hooks.chat_start_stop_requested}),
        )
    # A stop that came while the worktree was prepared ends here, before the first sync (minutes on a new Flow).
    _stop_if_start_cancelled()
    # force the group worktree to the current
    # configured base HEAD exactly once, before the group's FIRST raw
    # source-capable (read/read_write) AI invocation ever uses it. Placed here
    # — after the worktree is confirmed to exist, before any token/lease is
    # minted — so a sync failure blocks the run with nothing yet to unwind.
    if not graph_exec_id and not read_chat:
        _svc()._ensure_initial_source_sync(
            project_id, module, group_id, action_scope, doc_ref,
            locale=continuation_locale,
            **({"merge_id": merge_id} if project_scoped and merge_id is not None else {}),
            # A stop is also seen between the sync's git commands (409 start_cancelled).
            should_stop=chat_run_hooks.chat_start_stop_requested,
        )

    _stop_if_start_cancelled()
    baseline_seq = db_docs.get_group_max_seq(group_id)
    # The -1 sentinel is accepted only at the original pre-decision admission. Once
    # kickoff resolves it, this internal flag preserves the run-to-end intent.
    target_to_end = mode == "continuous" and (
        continuation_target_seq == -1 or continuation_to_end is True
    )
    scope_oracle_run = oracle._uses_scope_oracle(action_scope, mode, completion_oracle)
    if completion_oracle is not None:
        # Scoped-oracle run: success is judged by the caller's predicate, not by documents.
        docs_target = 0
    elif action_scope in ("workflow_decide", "resolve_conflict"):
        docs_target = 0
    elif mode == "continuous" and continuation_review_mode:
        # follow-up proposal 2: review mode is the pre-flight Q-registration phase —
        # mention_service._CONTINUOUS_REVIEW_TEXT tells the worker NOT to create the next
        # document, so a review-mode hop that only registers a Q (or the "no blockers" ack
        # Q) always reaches this doc_ref with docs_reached=0. Targeting >=1 document made
        # that hop indistinguishable from "the hop ran and left nothing" (0359's no-output
        # retry), which reopened wasted attempts and a false "continuous work failed" alert for
        # every review-mode hop. Forcing the target to 0, like the other non-document
        # scopes above, judges it "complete" on 0 reached and never opens a retry.
        docs_target = 0
    elif scope_oracle_run:
        # this scope's token cannot register a document, so targeting one made
        # success unreachable. Its default scope oracle is built below (it needs the token).
        docs_target = 0
    elif mode == "single":
        docs_target = 1
    else:
        # the target is a workflow item_seq, never a group
        # document seq — derive docs_target from the sequence's pending worker items.
        target = int(continuation_target_seq or 0)
        resolved_target = _continuation_docs_target(
            doc_ref,
            target,
            continuation_instruction_mode=continuation_instruction_mode,
            continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        )
        if resolved_target is None:
            message = f"continuous run requires a decided workflow sequence on {doc_ref}"
            raise HTTPException(status_code=422, detail={
                "code": "validation_failed",
                "message": message,
                "errors": [{"loc": "continuation_target_seq", "msg": message}],
            })
        docs_target = resolved_target
        if docs_target <= 0:
            message = f"no pending worker step at or below workflow item_seq {target}"
            raise HTTPException(status_code=422, detail={
                "code": "validation_failed",
                "message": message,
                "errors": [{"loc": "continuation_target_seq", "msg": message}],
            })

    # Allocate and lease before token issuance/worker spawn. The DB primary key makes two
    # concurrent starts atomic across processes; an acquiring lease self-reclaims on expiry.
    if not graph_exec_id:
        run_id = _svc()._next_run_id()
        claim_identity()
    lease_chain_id = chain_id or run_id
    lease = None
    def acquire_lease(**kwargs):
        if read_chat:
            return db_chat_ai_leases.acquire(doc_id=doc_ref, **kwargs)
        return graph_execution_hooks.call("legacy_acquire", db_group_ai_leases.acquire, **kwargs)

    if not project_scoped and not graph_exec_id:
        try:
            lease = acquire_lease(
                group_id=group_id,
                project_id=project_id,
                run_id=run_id,
                chain_id=lease_chain_id,
                action_scope=action_scope,
                worker_identity=issued_to,
            )
        except db_group_ai_leases.RunIdCollision:
            # work item 7: two runs minted the same today-serial in the
            # instant -- genuinely rare even without the floor in _next_run_id, and that floor
            # makes it rarer still. One retry with a freshly minted id is enough for something
            # this rare; a second hit is a real systemic problem, so it surfaces as a clean
            # 409 instead of retrying forever or falling through as a raw DB error.
            run_id = _svc()._next_run_id()
            execution_nonce = str(uuid4())
            claim_identity()
            lease_chain_id = chain_id or run_id
            try:
                lease = acquire_lease(
                    group_id=group_id,
                    project_id=project_id,
                    run_id=run_id,
                    chain_id=lease_chain_id,
                    action_scope=action_scope,
                    worker_identity=issued_to,
                )
            except db_group_ai_leases.RunIdCollision:
                raise _http_error(
                    409, "run_id_collision",
                    _RUN_ID_COLLISION_COPY[template_provision.normalize_locale(continuation_locale)],
                )
        if lease is None or lease.get("run_id") != run_id:
            # acquire itself already captured the blocking row at the exact
            # instant it decided to conflict -- reuse THAT snapshot instead of calling
            # get_active() here, which runs its own recover_expired() sweep and can reclaim
            # (and null out) the very blocker lease in the window between acquire()'s
            # failure and this line. Only fall back to a fresh lookup for the pathological
            # case where acquire() had no row to snapshot at all.
            active = lease if lease is not None else (
                (db_chat_ai_leases.get_active(doc_ref) if read_chat else db_group_ai_leases.get_active(group_id)) or {})
            if read_chat:
                raise _http_error(409, "run_in_progress", "A read chat is already running for this conversation.",
                                  run_id=active.get("run_id"), doc_ref=doc_ref, lease_scope="conversation")
            _record_lease_admission_rejected(
                group_id=group_id, project_id=project_id, doc_ref=doc_ref, action_scope=action_scope,
                chain_id=lease_chain_id, issued_to=issued_to,
                provider_id=(chain[0].get("id") if chain else provider_id),
                active=active, handoff_allowed=False, admission_stage="acquire_race",
                requested_run_id=run_id,
            )
            raise _http_error(409, "run_in_progress", "An AI run is already in progress for this group.",
                              run_id=active.get("run_id"))

    if not project_scoped and not graph_exec_id:
        admission_run_id.set(run_id)
        if not read_chat:
            _refuse_converted_root(doc_ref, group_id, doc_known)
    del _rest
    return locals()
