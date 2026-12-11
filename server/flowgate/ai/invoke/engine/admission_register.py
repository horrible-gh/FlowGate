"""Run registration for admission: the pinned provider name, lease-rejection records, the
frozen-group refusal, registering a run in the live registry and binding a review loop's first hop.
"""

from __future__ import annotations

from flowgate.ai.providers.lifecycle import guard as provider_lifecycle_guard
from typing import Callable, Optional
from flowgate.infra.db import connection as db_connection
from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.infra.db.connection import now_iso
from flowgate.account.identity.tokens import service as token_service
from flowgate.account.settings.ai import service as ai_settings_service

from flowgate.ai.invoke.engine import oracle
from flowgate.ai.invoke.engine import review
from flowgate.ai.invoke.engine.runtime import (
    PROVIDER_UNAVAILABLE_CODE,
    PROVIDER_UNAVAILABLE_MESSAGE,
    _http_error,
    _runs_lock,
    _svc,
    logger,
)


def resolve_pinned_provider_name(project_id: str, provider_id: Optional[str]) -> Optional[str]:
    """The provider name a mention may claim, or None when it must not claim one.

    the worker mention is built BEFORE the run picks a provider, and
    `_worker` may fall through the whole chain. Naming chain[0] in the mention would
    therefore be a guess that reads like a server-confirmed fact. A name is only
    returned when the effective chain collapses to exactly ONE provider — an explicit
    UI pin (start_run's `chain = [selected]`), or a project with a single enabled
    provider — because only then is fallback structurally impossible.

    Finding 4: the value is the provider's display NAME, not a model id. `api_model` exists
    for exec_type='api' only; a CLI provider's model is buried in cli_command flags that
    differ per kind, so there is no model string the server reliably knows. The name is
    user-authored, unique per scope, and present for both exec types.

    Never raises: an unusable answer here must not fail the run (start_run validates the
    pin for real, and a missing name only costs a badge)."""
    try:
        chain = ai_settings_service.resolve_effective(project_id).get("providers") or []
    except Exception:  # noqa: BLE001
        return None
    if provider_id:
        selected = next((p for p in chain if p.get("id") == provider_id), None)
        return (selected or {}).get("name") or None
    if len(chain) == 1:
        return chain[0].get("name") or None
    return None


def _record_lease_admission_rejected(
    *, group_id: str, project_id: str, doc_ref: str, action_scope: str,
    chain_id: Optional[str], issued_to: str, provider_id: Optional[str],
    active: dict, handoff_allowed: bool, admission_stage: str,
    requested_run_id: Optional[str] = None,
) -> None:
    """Durable snapshot of a 409 `run_in_progress` rejection (the earlier change
    ) -- the requested/blocking identity a future forensic reconstruction
    needs, taken from data `start_run` already holds so this adds no new lookups.
    Best-effort: a write failure here must never turn this 409 into
    anything else, so this only logs a warning and lets the caller's raise proceed.

    ``requested_run_id`` (the earlier implementation-): the acquire_race stage already minted a
    run_id (db_group_ai_leases.acquire()'s losing candidate) before this rejection fires,
    so it is known and must be reconstructible from the durable event. pre_acquire fires
    before any run_id is minted, so it always passes None here -- that stays NULL by design,
    not by omission.

    ``requested_token_id`` is always NULL: `start_run` mints its token AFTER a lease is
    successfully acquired (never before), so no requesting token exists yet at either
    rejection stage. The key is still present (lists it as a minimum field) so a
    reader never has to guess whether it was omitted or genuinely absent.

    Provider identity ("if available", allows provider_id/provider_name): the
    requesting side already has its resolved provider_id in the ``provider_id`` argument,
    so its name is resolved the same way `resolve_pinned_provider_name` names a mention
    (chain lookup by id). The blocking side has no provider_id on the lease row itself --
    only `token_id` -- so it is looked up one hop further via the blocking token's stored
    provider_id (0164 DB0005 `tokens.provider_id`). Either lookup failing (deleted token,
    provider no longer in the effective chain) leaves the *_provider_name NULL rather than
    guessing -- the earlier implementation forbids inventing values that no longer exist.

    Both call sites fire outside any DB transaction (`acquire()`'s transaction has
    already closed by then), but the append is still routed through
    `db_connection.after_commit` for the same reason `group_ai_leases._append_event`
    is: inside a PostgreSQL transaction a failed forensic INSERT aborts the whole
    transaction, so catching its exception would not be enough to keep the caller's
    own outcome intact.
    """
    def _write() -> None:
        _write_lease_admission_rejected(
            group_id=group_id, project_id=project_id, doc_ref=doc_ref,
            action_scope=action_scope, chain_id=chain_id, issued_to=issued_to,
            provider_id=provider_id, active=active, handoff_allowed=handoff_allowed,
            admission_stage=admission_stage, requested_run_id=requested_run_id,
        )

    if not db_connection.after_commit(_write):
        _write()


def _write_lease_admission_rejected(
    *, group_id: str, project_id: str, doc_ref: str, action_scope: str,
    chain_id: Optional[str], issued_to: str, provider_id: Optional[str],
    active: dict, handoff_allowed: bool, admission_stage: str,
    requested_run_id: Optional[str],
) -> None:
    """Build and append the rejection event. Never raises -- see the caller."""
    try:
        from flowgate.ai.invoke.repository import group_ai_lease_events as db_lease_events

        requested_provider_name = (
            resolve_pinned_provider_name(project_id, provider_id) if provider_id else None
        )
        blocking_token_id = active.get("token_id")
        blocking_provider_id = None
        if blocking_token_id:
            # Best-effort, like resolve_pinned_provider_name above: this is enrichment on
            # top of the required event, so a token-store lookup failure must not cost the
            # durable rejection event itself.
            try:
                blocking_token_row = db_tokens.get_by_id(blocking_token_id)
            except Exception:  # noqa: BLE001
                blocking_token_row = None
            blocking_provider_id = (blocking_token_row or {}).get("provider_id")
        blocking_provider_name = (
            resolve_pinned_provider_name(project_id, blocking_provider_id)
            if blocking_provider_id else None
        )

        db_lease_events.append(
            event_type="lease_admission_rejected",
            group_id=group_id,
            project_id=project_id,
            run_id=requested_run_id,
            chain_id=chain_id,
            action_scope=action_scope,
            lease_generation=active.get("generation"),
            reason="group_lease_active",
            requested={
                "group_id": group_id, "project_id": project_id, "doc_ref": doc_ref,
                "action_scope": action_scope, "requested_run_id": requested_run_id,
                "requested_chain_id": chain_id, "requested_token_id": None,
                "requested_worker_id": issued_to, "requested_provider_id": provider_id,
                "requested_provider_name": requested_provider_name,
                "requested_at": now_iso(),
            },
            blocking={
                "blocking_run_id": active.get("run_id"), "blocking_token_id": blocking_token_id,
                "blocking_chain_id": active.get("chain_id"),
                "blocking_action_scope": active.get("action_scope"),
                "blocking_worker_id": active.get("worker_identity"),
                "blocking_provider_id": blocking_provider_id,
                "blocking_provider_name": blocking_provider_name,
                "lease_state": active.get("state"),
                "lease_generation": active.get("generation"), "lease_acquired_at": active.get("acquired_at"),
                "lease_heartbeat_at": active.get("heartbeat_at"), "lease_expires_at": active.get("expires_at"),
                "lease_owner_identity": active.get("worker_identity"),
            },
            detail={"handoff_allowed": handoff_allowed, "admission_stage": admission_stage},
        )
    except Exception:  # noqa: BLE001
        logger.warning(
            "lease_admission_rejected forensic append failed for group %s", group_id, exc_info=True,
        )


def _refuse_frozen_group(group_id: str) -> None:
    """unit 6b (D 3.7, L 2.10 ai_run_start): a Group frozen for a final
    approval (freeze claim from F1 until the approval commits or is released) starts
    no AI run. Judged on the durable claim; a claim that cannot be read refuses too."""
    from flowgate.infra.db import operation_job as db_jobs
    from flowgate.infra.db import request_cache as _request_cache
    try:
        _request_cache.invalidate()
        claim = db_jobs.get_group_freeze_claim(group_id)
    except Exception:
        raise _http_error(503, "store_error", "The group's approval state could not be read.",
                          reason_code="freeze_claim_unreadable", retryable=True)
    if claim is not None:
        raise _http_error(409, "group_frozen_for_approval",
                          "This group is frozen for a final approval in progress.",
                          job_id=claim.get("job_id"), state=claim.get("state"),
                          retryable=False)


def _card_register_refusal(run: dict, provider_id) -> Optional[str]:
    """F138: why the final fence refused a card run's personal AI (its owner's cause), else None (a system row,
    a non-card run). Never raises: an unreadable owner check is told as ``owner_check_unreadable``."""
    if not ai_settings_service.run_is_card(run):
        return None
    try:
        reason = ai_settings_service.card_personal_refusal(run.get("project_id"), provider_id)
    except Exception:  # noqa: BLE001 -- the refusal stands; only its reason is unknown
        logger.warning("ai-invoke: card AI owner lookup failed at the final fence", exc_info=True)
        reason = "owner_check_unreadable"
    return None if reason in (None, "not_a_personal_ai") else reason


def _register_run(run: dict, chain: list[dict]) -> None:
    """Final admission fence, before loop INSERT and worker registration (0116 C-2)."""
    group_id, run_id = run["group_id"], run["run_id"]
    with provider_lifecycle_guard, _runs_lock:
        from flowgate.ai.providers.repository import ai_providers
        from flowgate.infra.db import request_cache

        request_cache.invalidate()
        required = {p["id"] for p in chain}
        loop = run.get("document_review_loop") or {}
        required.update(pid for pid in (loop.get("reviewer_provider_id"),
                                       loop.get("rework_provider_id")) if pid)
        for pid in sorted(required):
            # a system row, or the requester's own row -- never another user's AI (approved (B):
            # refused, not replaced). F138: a card run also takes its card's personal AI when
            # that AI's owner may work in the project (ai_settings_service.run_runnable_row).
            row = ai_providers.get_runnable_row(pid, run.get("issued_to"))
            if row is None and ai_settings_service.run_is_card(run):
                row = ai_settings_service.card_personal_row(run.get("project_id"), pid)
            if row is None or not row.get("enabled"):
                card_reason = _card_register_refusal(run, pid)
                run["handoff_gate"].abort()
                try:
                    db_group_ai_leases.release(
                        group_id, run_id, reason="admission_provider_unavailable")
                finally:
                    token_service.revoke(run["token_id"], reason="admission_provider_unavailable")
                raise _http_error(422, PROVIDER_UNAVAILABLE_CODE, PROVIDER_UNAVAILABLE_MESSAGE,
                                  **_card_refusal_detail({pid: card_reason} if card_reason else {}, pid))
        run["chain_provider_ids"] = [p["id"] for p in chain]
        # The durable loop row is created before the worker can finish; a successful start never
        # exposes memory-only loop state. Roll admission back if persistence fails.
        if run.get("document_review_loop") is not None:
            try:
                _svc()._insert_document_review_loop(run)
            except Exception:
                db_group_ai_leases.release(
                    group_id, run_id, reason="admission_rollback_review_loop_persist_failed"
                )
                try:
                    token_service.revoke(run["token_id"], reason="document_review_loop_persist_failed")
                except Exception:
                    logger.warning("review-loop token rollback failed for %s", run_id, exc_info=True)
                raise _http_error(500, "document_review_loop_persist_failed", "Could not persist document review loop state.")
        if run.get("action_scope") == "resolve_conflict":
            from flowgate.flow.card.merge import auto_resolve
            auto_resolve.bind_run(run)
            from flowgate.delivery.gate.merge import resolver_continue
            resolver_continue.bind_run(run)
        _svc()._runs[run_id] = run


def _bind_review_loop_first_hop(run: dict, *, holds_group_lease: bool) -> None:
    """Bind a document review loop's FIRST token to the run's register context.

    A review loop keeps
    run["action_scope"] at the loop's start scope ("review") -- the scope oracle, the
    completion oracle and the retry gates read it -- while its first token is whatever the
    stage-aware issue_builder minted for the starting stage: review, or edit when the loop
    starts with rework. Left alone, worker._run_register_context seeds the register context
    lazily from run["action_scope"] at the first /inbox call, so the CLI edit boundary
    (agent_adapter.check_boundary -> worker._bind_register_context) refused a correct edit
    token with 403 axis=action. The first hop never passes the stage-transition block or the
    reissue branch of worker._prepare_retry_token (which binds every later token), so this is
    its only initialization point: register_context and current_token_id move to the first
    token here, run["action_scope"] stays untouched.

    The loop's target document is pinned: a first token naming another document
    of the same project/group is refused like one outside the group, never adopted.

    The group lease moves with the token (rejection rej_01M6Q2T0KPHYGK8M finding 1). start_run
    activated it with the RUN's scope ("review"), which is right for a review-first loop but
    not for one that starts with rework: its first token is edit, and
    mutation_policy.assert_group_mutation_allowed's owner match (token scope == lease scope)
    refused that token's very first write with 403 GROUP_AI_RUN_OWNER_MISMATCH. The lease
    therefore takes the verified token's own scope here -- the same re-pointing
    worker._prepare_retry_token does for every later hop (update_token). Only a run that
    actually holds a group lease does this (``holds_group_lease``: not project-scoped, no
    Graph execution); a Graph execution has an execution lease and gets no group-lease write.

    Fail closed: a token that cannot be verified, that would leave the run's project/group/
    document, or whose lease cannot be re-pointed refuses the start -- the handoff gate is
    aborted, the lease released and the unused token revoked, as the loop-persist rollback in
    _register_run does -- before the run is registered or a worker thread exists.
    """
    group_id, run_id = run.get("group_id"), run.get("run_id")
    bound = False
    try:
        bound = bool(_svc()._adopt_continuation_token(
            run, run.get("raw_token"), pinned_doc=str(run.get("doc_ref") or ""),
        ))
        if bound and holds_group_lease:
            db_group_ai_leases.update_token(
                group_id, run_id, run.get("token_id"),
                action_scope=(run.get("register_context") or {}).get("action"),
            )
    except Exception:
        logger.warning("ai-invoke %s: review-loop first-hop binding raised", run_id, exc_info=True)
        bound = False
    if bound:
        return
    logger.error("ai-invoke %s: review-loop first token could not be bound to the run", run_id)
    gate = run.get("handoff_gate")
    if gate is not None:
        gate.abort()
    if holds_group_lease:
        try:
            db_group_ai_leases.release(
                group_id, run_id, reason="admission_rollback_review_loop_context_init_failed"
            )
        except Exception:
            logger.warning("review-loop lease rollback failed for %s", run_id, exc_info=True)
    try:
        token_service.revoke(run["token_id"], reason="document_review_loop_context_init_failed")
    except Exception:
        logger.warning("review-loop token rollback failed for %s", run_id, exc_info=True)
    raise _http_error(500, "document_review_loop_context_init_failed",
                      "Could not bind the document review loop's first token to its run.")


def _card_refusal_detail(card_refusals: dict, provider_id) -> dict:
    """F138: why a card's personal AI was refused (ai_disabled / personal_not_runnable / owner_inactive /
    owner_no_project_access ...), for the failure detail. Empty for every other refusal."""
    reason = card_refusals.get(provider_id)
    return {"requested_provider_id": provider_id, "reason": reason} if reason else {}
