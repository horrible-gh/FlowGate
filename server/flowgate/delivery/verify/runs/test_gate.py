"""Test gate of the chain: TSR gate state, chain continuation and TSR auto-approval."""
from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Optional

from fastapi import HTTPException

from flowgate.account.identity.repository.users import SYSTEM_USER_ID
from flowgate.delivery.verify.runs.run_state import (
    _get_run_lock, _read_doc_content_or_empty, db_docs, db_test_runs, logger, now_iso, result_entry_case_ids,
    storage_paths, test_spec_service, token_service, ts_contract_version,
)
from flowgate.delivery.verify.runs.tsr_report import (
    _active_tsr_for_ts, _tsr_slot_item,
)
from flowgate.delivery.verify.runs.run_events import (
    _continuation_token_for_doc,
)


def tsr_gate_state(tsr_doc: Optional[dict], *, memo: bool = False) -> dict:
    """Is this TSR allowed through the test gate?

    The gate is read from the server record — the newest result record of the TSR's TS —
    never from the TSR text. It applies only when that record is a specification result
    (contract 2); a legacy executable TSR is only ever assembled from an all-green run, so
    its approval semantics are unchanged.

    the valid result is the newest result of the current TS revision
    whose Basis equals the Basis the live source has now. Decision callers (TSR approval,
    chain auto-approval, chain attach) measure the live source once; display callers pass
    ``memo=True`` and only reuse the last measurement -- with no fitting memo the state is
    ``unchecked`` and the gate is shown closed, never measured on a screen request.
    An approved TSR is the record the workflow moved on with and is not judged again.
    """
    ts_id = (tsr_doc or {}).get("target_id") or (tsr_doc or {}).get("triggered_by")
    if not ts_id:
        return {"applies": False, "passed": True}
    latest_any = db_test_runs.latest_by_doc(ts_id)
    ts_doc = db_docs.get_by_id(ts_id)
    if latest_any is None or latest_any.get("contract_version") != test_spec_service.CONTRACT_SPEC:
        # Preserve the historical exemption for already-approved reports.
        if (tsr_doc or {}).get("doc_review_status") == "approved":
            return {"applies": False, "passed": True}
        # The TS contract, not the existence of a run, decides whether results are required.
        # A report-only submission must not bypass the specification gate.
        content = _read_doc_content_or_empty(ts_doc) if ts_doc else ""
        if test_spec_service.is_spec_content(content) and test_spec_service.parse_spec(content)["cases"]:
            return {"applies": True, "passed": False, "overall": "NOT_RUN",
                    "run_id": None, "reason": "case_results_missing"}
        return {"applies": False, "passed": True}
    active_execution = db_test_runs.get_running_by_doc(ts_id)
    if active_execution and active_execution.get("contract_version") == test_spec_service.CONTRACT_SPEC:
        return {"applies": True, "passed": False, "overall": "NOT_RUN",
                "run_id": active_execution["run_id"], "execution_active": True}
    from flowgate.delivery.verify.runs import basis as test_basis_service
    ts_doc = db_docs.get_by_id(ts_id)
    revision = (ts_doc or {}).get("revision_no") or 0
    if (tsr_doc or {}).get("doc_review_status") == "approved":
        # 3.11: the recorded result stands for an already-approved report.
        recorded = db_test_runs.latest_spec_run(ts_id, revision) or db_test_runs.latest_spec_run(ts_id)
        recorded = recorded or latest_any
        return {"applies": True,
                "passed": recorded.get("overall") == "PASS" and recorded.get("status") == "passed",
                "recorded": _result_recorded(recorded),
                "overall": recorded.get("overall"), "run_id": recorded.get("run_id"),
                "basis_id": test_spec_service.load_result_meta(recorded.get("result_meta")).get("basis_id"),
                "stale": False, "basis_state": test_basis_service.VALID, "basis_reasons": []}
    newest = db_test_runs.latest_spec_run(ts_id, revision)
    newest_basis = test_spec_service.load_result_meta((newest or {}).get("result_meta")).get("test_basis")
    state = test_basis_service.run_live_state(ts_doc, newest_basis, memo=memo) if ts_doc else {
        "live": None, "state": test_basis_service.UNVERIFIABLE, "no_worktree": False,
        "reasons": [test_basis_service.REASON_UNMEASURABLE + ":ts_missing"]}
    live = state["live"]
    live_id = (live or {}).get("basis_id")
    unchecked = state["state"] == test_basis_service.UNCHECKED
    if live is not None:
        latest = db_test_runs.latest_spec_result(ts_id, revision, live_id)
    elif state["no_worktree"]:
        latest = db_test_runs.latest_spec_result(ts_id, revision, None)
    elif unchecked:
        # Display only: no memo fits, so the newest record is shown provisionally. The
        # approval guard measures and decides; the screen must not lock [approve] on a
        # judgement it never made.
        latest = db_test_runs.latest_spec_run(ts_id, revision)
    else:
        latest = None
    if latest is None:
        # No result made on the live source: the newest result of this revision (if any)
        # is stale; with no live Basis it is unchecked/unverifiable.
        newest = db_test_runs.latest_spec_run(ts_id, revision)
        newest_basis = test_spec_service.load_result_meta((newest or {}).get("result_meta")).get(
            "test_basis") if newest else None
        judged = (test_basis_service.judge(newest_basis, state) if newest is not None else
                  {"state": state["state"] or test_basis_service.STALE,
                   "reasons": state["reasons"] or [test_basis_service.REASON_BASIS_MISSING]})
        return {"applies": True, "passed": False, "overall": "NOT_RUN",
                "run_id": None, "basis_id": live_id, "stale": True,
                "stale_run_id": (newest or {}).get("run_id"),
                "basis_state": judged["state"], "basis_reasons": judged["reasons"]}
    attempt_meta = test_spec_service.load_result_meta(latest_any.get("result_meta"))
    # no execution failure (a prepare refusal included) newer than the result.
    # Whatever source it ran on (or none: a run refused before it could measure has no
    # basis_id): a failure on another source in between still blocks an A-B-A return.
    if (attempt_meta.get("run_kind") == "spec_execution"
            and latest_any.get("status") == "failed"
            and latest_any.get("run_id") != latest.get("run_id")
            and str(latest_any.get("created_at") or "") >= str(latest.get("created_at") or "")):
        return {"applies": True, "passed": False, "overall": "BLOCKED",
                "run_id": latest_any["run_id"], "basis_id": live_id,
                "execution_error": latest_any.get("error")}
    return {
        "applies": True,
        "passed": latest.get("overall") == "PASS" and latest.get("status") == "passed",
        "recorded": _result_recorded(latest),
        "overall": latest.get("overall"),
        "run_id": latest.get("run_id"),
        "basis_id": live_id,
        "stale": False,
        "basis_state": state["state"] if unchecked else test_basis_service.VALID,
        "basis_reasons": state["reasons"] if unchecked else [],
        **({"provisional": True} if unchecked else {}),
    }


def _result_recorded(run: Optional[dict]) -> bool:
    """the result record is a recorded verdict -- PASS or FAIL, its record written (``passed`` / ``failed``)
    and its report assembled. Not ``passed``: a FAIL is recorded and still does not pass the gate. Whether every
    case result is written is the caller's to check (a required FAIL decides the overall before a NOT_RUN does)."""
    run = run or {}
    return (run.get("overall") in ("PASS", "FAIL") and run.get("status") in ("passed", "failed")
            and run.get("error") != "report_assembly_failed")


def _chain_stop_codes() -> tuple[str, str]:
    from flowgate.ai.invoke.engine.runtime import (
        TEST_GATE_BLOCKED_STOP_CODE,
        TEST_RUN_PENDING_STOP_CODE,
    )

    return TEST_RUN_PENDING_STOP_CODE, TEST_GATE_BLOCKED_STOP_CODE


def _chain_api_base(run: Optional[dict], doc: dict) -> str:
    """The API base the resumed hop's mention must carry.

    Captured from the POST that handed the chain to the test gate (result_meta.chain), so a
    test that finishes minutes later still builds the same absolute URLs the chain used.
    """
    candidates = [run] if run else []
    try:
        candidates.extend(db_test_runs.list_by_doc(doc["doc_id"])[:5])
    except Exception:  # noqa: BLE001
        pass
    for candidate in candidates:
        chain = test_spec_service.load_result_meta((candidate or {}).get("result_meta")).get("chain")
        if isinstance(chain, dict) and chain.get("api_base_url"):
            return str(chain["api_base_url"])
    from config import settings

    return f"http://127.0.0.1:{settings.FLOWGATE_PORT}{settings.CONTEXT.rstrip('/')}/api/v1"


def continue_chain_after_test_gate(
    doc: Optional[dict],
    run: Optional[dict] = None,
    *,
    api_base_url: Optional[str] = None,
    locale: Optional[str] = None,
    log_end: bool = True,
) -> dict:
    """Decide what an unmanned chain does once its test gate has an outcome.

    Replaces the old "chain ends here by design" end. Nothing new is built: the hop that
    handed the TS to the gate parked the ordinary durable system row
    (stop_code=test_run_pending, ai_invoke_paused_chains), and a PASS resumes it through
    the ordinary ``resume_chain`` — group lock + paused-row CAS + advance_workflow +
    start_run with a fresh worker. Called from both ends of the race (the test outcome, and
    the hop worker's finalization); whichever sees both facts first acts, the paused-row
    CAS makes the other a no-op.

    * gate not passed (FAIL/BLOCKED/NOT_RUN, failed/cancelled run) → the parked row is
      relabelled test_gate_blocked and the chain stays stopped;
    * gate passed and the chain target is the TSR (or nothing is left) → the row is removed
      and continuous_work_ended is recorded;
    * gate passed and the target lies beyond → resume_chain.
    """
    if not doc:
        return {"action": "no_document"}
    try:
        token_rec = _continuation_token_for_doc(doc, run)
        if token_rec is None:
            return {"action": "not_chain"}
        group_id = doc.get("group_id")
        from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused
        from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq

        pending_code, blocked_code = _chain_stop_codes()
        row = db_paused.get_by_group(group_id) if group_id else None
        own_row = (
            row
            if row is not None
            and (row.get("stop_kind") or "user") == "system"
            and row.get("stop_code") in (pending_code, blocked_code)
            else None
        )

        latest = db_test_runs.latest_by_doc(doc["doc_id"])
        latest_status = (latest or {}).get("status")
        if latest_status in ("running", "cancelling"):
            return {"action": "waiting_gate"}
        latest_passed = latest_status == "passed" and (
            (latest or {}).get("contract_version") != test_spec_service.CONTRACT_SPEC
            or (latest or {}).get("overall") == "PASS"
        )
        if latest is not None and not latest_passed:
            if own_row is not None and own_row.get("stop_code") == pending_code:
                if _awaits_result_entry(doc, latest):
                    # the server run is done and only entered Cases
                    # (manual/external) keep the gate shut. Resuming lands on the TSR head
                    # again, whose hop is a manual/external-only result-entry token.
                    return _resume_parked_chain(doc, run, own_row, api_base_url=api_base_url,
                                                locale=locale, token_rec=token_rec,
                                                action="resumed_for_result_entry")
                db_paused.mark_stop_code(group_id, blocked_code,
                                         stop_run_id=own_row.get("stop_run_id"))
            return {"action": "gate_blocked", "overall": (latest or {}).get("overall"),
                    "status": latest_status}

        item = _tsr_slot_item(doc, db_wfseq)
        tsr_doc_id = (item or {}).get("result_doc_id")
        tsr_doc = db_docs.get_by_id(tsr_doc_id) if tsr_doc_id else None
        if tsr_doc is None or tsr_doc.get("doc_review_status") != "approved":
            return {"action": "waiting_gate", "tsr_doc_id": tsr_doc_id}
        gate = tsr_gate_state(tsr_doc)
        if gate["applies"] and not gate["passed"]:
            return {"action": "gate_blocked", "overall": gate.get("overall")}

        from flowgate.ai.invoke.engine.chain import _next_incomplete_item_seq

        stored_target = (
            own_row.get("continuation_target_seq") if own_row is not None
            else token_rec.get("continuation_target_seq")
        )
        to_end = own_row is not None and own_row.get("continuation_target_seq") is None
        tsr_seq = (item or {}).get("item_seq")
        next_seq = _next_incomplete_item_seq(tsr_doc_id)
        reached = next_seq is None or (
            not to_end and (
                stored_target is None or tsr_seq is None or int(stored_target) <= int(tsr_seq)
            )
        )
        if reached:
            if own_row is not None:
                db_paused.delete_system_stop(group_id, own_row.get("stop_run_id"))
            if log_end:
                try:
                    from flowgate.flow.workflow.pipeline import event_logger

                    if tsr_doc.get("id") is not None:
                        event_logger.log_continuous_work_ended(
                            project_id=doc.get("project_id"),
                            actor_user_id=token_rec.get("issued_to") or SYSTEM_USER_ID,
                            document_id=tsr_doc.get("id"),
                            doc_id=tsr_doc_id,
                            group_id=group_id,
                            target_seq=token_rec.get("continuation_target_seq"),
                        )
                except Exception:
                    logger.warning("continuous_work_ended signal failed for %s (ignored)",
                                   tsr_doc_id, exc_info=True)
            return {"action": "ended", "tsr_doc_id": tsr_doc_id, "target_seq": stored_target}
        if own_row is None:
            # The hop worker that handed the chain to the gate has not finalized yet; its
            # finalization parks the row and calls back here (finalize._auto_resume_test_gate_chain).
            return {"action": "deferred", "tsr_doc_id": tsr_doc_id, "next_seq": next_seq}

        resumed = _resume_parked_chain(doc, run, own_row, api_base_url=api_base_url,
                                       locale=locale, token_rec=token_rec, action="resumed")
        return {**resumed, "next_seq": next_seq, "tsr_doc_id": tsr_doc_id}
    except Exception:
        logger.warning("test-gate continuation failed for %s (ignored)",
                       (doc or {}).get("doc_id"), exc_info=True)
        return {"action": "error"}


def _resume_parked_chain(doc: dict, run: Optional[dict], own_row: dict, *,
                         api_base_url: Optional[str], locale: Optional[str],
                         token_rec: dict, action: str) -> dict:
    """The ordinary resume_chain of the row the test gate parked."""
    from fastapi import HTTPException as _HTTPException

    from flowgate.ai.invoke import service as ai_invoke_service

    group_id = doc.get("group_id")
    try:
        resumed = ai_invoke_service.resume_chain(
            group_id=group_id,
            user_id=own_row.get("paused_by"),
            api_base_url=api_base_url or _chain_api_base(run, doc),
            locale=locale or token_rec.get("continuation_locale") or "ko",
        )
    except _HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
        logger.info("test-gate resume deferred for %s: %s", group_id, detail)
        return {"action": "resume_deferred", "detail": detail}
    return {"action": action, "run_id": resumed.get("run_id")}


def _awaits_result_entry(doc: dict, latest: dict) -> bool:
    """A server run's record whose only open required Cases are entered ones.

    The record must come from the server run (an entry that left Cases NOT_RUN is a human's
    answer, not a reason to ask again), it must be valid for the current source, and every
    required Case that is not PASS must be a NOT_RUN Case the result-entry token records.
    A Case is read on the record's own source: a PASS carried from another source is no
    result on it (NOT_RUN, as in the record's overall), so it is asked again.
    """
    if latest.get("contract_version") != test_spec_service.CONTRACT_SPEC:
        return False
    if latest.get("overall") != "NOT_RUN":
        return False
    meta = test_spec_service.load_result_meta(latest.get("result_meta"))
    if not meta.get("execution_run_id"):
        return False
    live = meta.get("live_verdict") or {}
    if live and live.get("state") != "valid":
        return False
    cases = test_spec_service.parse_spec(_read_doc_content_or_empty(doc))["cases"]
    entry = {test_spec_service.case_id_key(case_id) for case_id in result_entry_case_ids(cases)}
    rows = test_spec_service.record_rows_on_source(
        db_test_runs.list_cases(latest["run_id"]), meta.get("basis_id"))
    open_rows = [row for row in rows if row.get("required") and row.get("status") != "PASS"]
    return bool(open_rows) and all(
        row.get("status") == "NOT_RUN" and row.get("case_id")
        and test_spec_service.case_id_key(row["case_id"]) in entry
        for row in open_rows
    )


def hand_chain_to_server_run(
    doc_ref: str,
    *,
    issued_to: str,
    api_base_url: Optional[str],
    locale: Optional[str],
    continuation_target_seq: Optional[int],
    continuation_review_mode: bool = False,
    continuation_instruction_mode: Optional[str] = None,
    continuation_auto_approve_item_seqs: Optional[list] = None,
    ai_run_id: Optional[str] = None,
) -> Optional[dict]:
    """a chain whose next head is a TSR waits on the server run.

    The TS approval queued the run, so there is nothing for a worker to do while it runs:
    no hop starts and no hand-off token goes to anyone. The chain is bound to the run here
    instead -- its context goes into the run (the recorded result carries it) and a consumed
    continuation token records the chain's identity for the gate's chain approval and
    resume (``_continuation_token_for_doc``). The caller parks the chain on the test gate;
    the run's finalization resumes it on PASS, routes FAIL to failure-origin review and
    stops for a human otherwise.

    Returns None when the head is not such a TSR or there is no server run to wait on
    (none in progress and none that already passed): the ordinary hop starts then.
    """
    from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
    from flowgate.ai.invoke import spec_execution as spec_execution_service

    seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
    head = db_wfseq.get_effective_head(seq["id"]) if seq is not None else None
    if head is None or (head.get("type") or "").upper() != "TSR":
        return None
    if head.get("result_doc_review_status") == "approved":
        return None
    ts_doc_id = db_wfseq.get_predecessor_result_doc_id(seq["id"], head.get("id"))
    ts_doc = db_docs.get_by_id(ts_doc_id) if ts_doc_id else None
    if (ts_doc is None or (ts_doc.get("type_code") or "").upper() != "TS"
            or ts_doc.get("doc_review_status") != "approved"
            or ts_contract_version(ts_doc) != test_spec_service.CONTRACT_SPEC):
        return None
    chain_context = {"api_base_url": api_base_url, "locale": locale}
    # The run records and finalizes its result under its run lock, reading the chain context
    # there. Binding under the same lock means a result either ended before the chain was
    # bound (attach_chain then sees an ended run) or meets the consumed token -- a FAIL the
    # chain rode always reaches failure-origin review, never a human by default.
    running = db_test_runs.get_running_by_doc(ts_doc_id)
    running_id = (running or {}).get("run_id")
    with _get_run_lock(running_id) if running_id else contextlib.nullcontext():
        attached = spec_execution_service.attach_chain(ts_doc, chain_context, run_id=running_id)
        if attached is None:
            return None
        issue = token_service.issue(
            project=ts_doc.get("project_id") or "",
            group_id=ts_doc.get("group_id"),
            action_scope="test_run",
            doc_ref=ts_doc_id,
            issued_to=issued_to,
            continuation_target_seq=continuation_target_seq,
            continuation_review_mode=bool(continuation_review_mode),
            continuation_instruction_mode=continuation_instruction_mode,
            continuation_locale=locale,
            ai_run_id=ai_run_id,
            continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        )
        token_service.consume(issue["token_id"], ts_doc.get("project_id") or "", ts_doc_id)
    current = db_test_runs.get_run(attached["run_id"]) or {}
    finished = bool(attached.get("finished")) or current.get("status") not in ("running", "cancelling")
    tsr = _active_tsr_for_ts(ts_doc)
    if finished and tsr is not None:
        # The run ended before the chain's identity existed, so its PASS (if any) could not
        # approve the report for the chain. Do it now; a gate that did not pass stays shut.
        _maybe_chain_auto_approve_tsr(ts_doc, tsr["doc_id"])
    return {"ts_doc_id": ts_doc_id, "run_id": attached["run_id"], "finished": finished,
            "tsr_doc_id": (tsr or {}).get("doc_id"), "token_id": issue["token_id"]}



def continue_attached_chain(doc: dict, tsr_doc_id: Optional[str], *,
                            api_base_url: Optional[str] = None,
                            locale: Optional[str] = None) -> dict:
    """a chain handed to a server run that had already passed the gate.

    The run finished before any chain token existed, so its PASS could not approve the
    report for the chain. Now that the token is consumed, do what the PASS would have
    done: the chain approval of the TSR, then the ordinary continuation decision.
    """
    if tsr_doc_id:
        _maybe_chain_auto_approve_tsr(doc, tsr_doc_id)
    return continue_chain_after_test_gate(doc, None, api_base_url=api_base_url, locale=locale)


def resume_test_gate_chain_for_hop(doc_id: Optional[str], *, api_base_url: Optional[str],
                                   locale: Optional[str]) -> dict:
    """Finalization-side entry: the hop that handed a TS to the test gate has ended."""
    doc = db_docs.get_by_id(doc_id) if doc_id else None
    return continue_chain_after_test_gate(
        doc, None, api_base_url=api_base_url, locale=locale, log_end=False
    )


def _register_tsr_result(doc: dict, tsr_doc_id: str, path: Path, run_chain: bool) -> None:
    # The historical three-argument call stays the default path (seams patched with that
    # exact shape keep working); only the specification intake asks to defer the chain.
    if run_chain:
        _register_tsr_workflow_result(doc, tsr_doc_id, path)
    else:
        _register_tsr_workflow_result(doc, tsr_doc_id, path, run_chain=False)


def _register_tsr_workflow_result(
    doc: dict, tsr_doc_id: str, path: Path, *, run_chain: bool = True
) -> None:
    try:
        from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
        from flowgate.flow.workflow.pipeline.service import (
            register_workflow_result,
            transition_document_review,
        )
        from flowgate.flow.workflow.pipeline.transition_rules import get_doc_review_rule

        item = _tsr_slot_item(doc, db_wfseq)
        if item is not None and item.get("result_doc_id") != tsr_doc_id:
            register_workflow_result(
                item_id=item["id"],
                registered_path=storage_paths.to_storage_relative(path, doc.get("project_id")),
                registered_doc_id=tsr_doc_id,
                registered_at=now_iso(),
                actor_user_id=doc.get("owner_id") or SYSTEM_USER_ID,
            )
        # Submit only from a state the review matrix accepts. A report reused while still
        # awaiting review is already in the right state; re-submitting it raised an invalid
        # transition that the except below swallowed, hiding real failures behind a warning.
        review_status = (db_docs.get_by_id(tsr_doc_id) or {}).get("doc_review_status") or ""
        if get_doc_review_rule(review_status, "submit") is not None:
            transition_document_review(
                doc_id=tsr_doc_id,
                action="submit",
                actor_user_id=doc.get("owner_id") or SYSTEM_USER_ID,
                user_permissions={"document.update"},
            )
    except Exception:
        logger.warning("TSR workflow registration failed for %s", tsr_doc_id, exc_info=True)
    if run_chain:
        _maybe_chain_auto_approve_tsr(doc, tsr_doc_id)


def _maybe_chain_auto_approve_tsr(doc: dict, tsr_doc_id: str) -> None:
    """Unmanned-chain gate passage for an auto-assembled TSR.

     deliberately left the TSR gate to "a human or an unmanned-chain approval procedure"; this is
    the latter. Chain detection is the consumed test_run token for this TS: only the
    token minted by advance_workflow's TSR-head wiring carries continuation_target_seq
    (the manned test-run-request token leaves it NULL, so manned delegation keeps its
    human approval gate). Approval uses the token issuer's REAL resolved permissions —
    the same resolver as the inbox self-chain (approve is never bypassed, the plan);
    lacking document.approve degrades to a submitted TSR, never an error.
    """
    try:
        from flowgate.account.identity.repository import tokens as db_tokens

        token_rec = db_tokens.get_latest_consumed_by_scope_doc_ref(
            "test_run", doc["doc_id"]
        )
        if token_rec is None or token_rec.get("continuation_target_seq") is None:
            return  # manned delegation (or UI) run — human keeps the TSR gate
        actor_user_id = token_rec.get("issued_to") or SYSTEM_USER_ID
        # a TSR can exist without the gate being passed. The chain never
        # approves a report whose server-computed overall is not PASS; the approval guard in
        # transition_document_review would refuse it anyway, this just keeps it quiet.
        gate = tsr_gate_state(db_docs.get_by_id(tsr_doc_id))
        if gate["applies"] and not gate["passed"]:
            logger.info(
                "chain TSR auto-approve skipped for %s: test gate %s",
                tsr_doc_id, gate.get("overall"),
            )
            return

        from flowgate.account.identity.repository import users as db_users
        from flowgate.flow.workflow.pipeline.routes import (
            _get_user_permissions as _resolve_user_permissions,
        )

        actor_user = db_users.get_by_id(actor_user_id) or {
            "user_id": actor_user_id, "is_admin": 0,
        }
        approver_perms = _resolve_user_permissions(actor_user)
        if "document.approve" not in approver_perms:
            logger.warning(
                "chain TSR auto-approve skipped for %s: issuer %s lacks document.approve",
                tsr_doc_id, actor_user_id,
            )
            return
        from flowgate.flow.workflow.pipeline.service import transition_document_review

        transition_document_review(
            doc_id=tsr_doc_id,
            action="approve",
            actor_user_id=actor_user_id,
            user_permissions=approver_perms,
        )
        # the chain no longer "ends here by design". What happens next — end at
        # a TSR target, or resume the next workflow head with a fresh worker — is decided by
        # continue_chain_after_test_gate once the run row is terminal (the caller invokes it
        # after finish_run / after the specification result is recorded).
    except Exception:
        logger.warning(
            "chain TSR auto-approve failed for %s (TSR left submitted)",
            tsr_doc_id, exc_info=True,
        )
