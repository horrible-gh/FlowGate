"""The user-facing active list (active_all), review-loop card dismissal and the SSE broadcast helper.

Moved out of chain.py as is; chain.py re-exports every name defined here.
"""

from __future__ import annotations

from datetime import datetime, timezone
from fastapi import HTTPException
from flowgate.account.identity.rbac import access
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.workspace.project.repository import projects as db_projects
from flowgate.workspace.question.repository import questions as db_questions

from flowgate.ai.invoke.engine import diagnostics
from flowgate.ai.invoke.engine.runtime import (
    _http_error,
    _runs_lock,
    _svc,
    logger,
)
from flowgate.ai.invoke.engine.chain_gate import (
    _system_pause_row_is_stale,
)
from flowgate.ai.invoke.engine.chain_handoff import (
    _handoff_row_in_flight,
    _paused_row_stop_reason,
)
from flowgate.ai.invoke.engine.chain_targets import (
    db_wfseq,
)


def _finished_card_retention_minutes(user_id: str) -> int:
    """This user's finished-card retention, in minutes.

    Read through `ui_settings_service`, never re-derived: it is the same number the
    browser's own sweep uses, and two definitions would age a card out on one side and
    keep it on the other. A read that fails must not be able to blank a card, so the
    failure answers RETENTION_NEVER -- the bound simply does not apply this time.
    """
    from flowgate.account.settings.ui import service as ui_settings_service

    try:
        settings, _ = ui_settings_service.resolve_ui_settings(user_id)
        return int(settings[ui_settings_service.RETENTION_FIELD])
    except Exception:  # noqa: BLE001
        logger.warning("finished-card retention lookup failed for %s", user_id, exc_info=True)
        return ui_settings_service.RETENTION_NEVER


def _review_loop_card_expired(row: dict, retention_minutes: int) -> bool:
    """Has this restored review-loop card outlived the retention its owner chose?

    -1 ("never expires") is a real choice, not a lower bound: it means the
    card stays until somebody removes it, which is exactly what `card_dismissed_at` is
    for. 0 ("disappears immediately") means the bootstrap restores no finished card at
    all, matching the browser's own `retentionTtlMs === 0` branch.

    A row with no readable `finished_at` is NOT expired: the age is unknown, and guessing
    "old" would drop a card nobody asked to lose.
    """
    from flowgate.account.settings.ui import service as ui_settings_service

    if retention_minutes == ui_settings_service.RETENTION_NEVER:
        return False
    if retention_minutes == ui_settings_service.RETENTION_IMMEDIATE:
        return True
    stamp = row.get("finished_at")
    if not stamp:
        return False
    try:
        finished = datetime.fromisoformat(str(stamp))
    except ValueError:
        return False
    if finished.tzinfo is None:
        finished = finished.astimezone()
    age_sec = (datetime.now(timezone.utc) - finished.astimezone(timezone.utc)).total_seconds()
    return age_sec >= retention_minutes * 60


def dismiss_review_loop_card(*, run_id: str, user_id: str, is_admin: bool = False) -> dict:
    """Durable [remove from list] for a FINISHED run's monitor card.

    The counterpart of :func:`release_paused_chain`, for the other kind of card that is
    rebuilt from the database on every bootstrap. A finished document-review-loop card
    used to be removed by a purely local delete in the browser, and `active_all` handed
    the very same card straight back on the next `/ai-invoke/active-all` -- the "it does
    not go away when I press remove" this bug report is about.

    Deliberately NOT a delete (FlowGate is a time machine): the run row and the loop row
    both stay, with every round, stop reason and stop detail still readable through GET
    /ai-invoke/{run_id} and the run list. Only the bootstrap listing skips it afterwards.

    A LIVE run is refused with 409: its card is not a leftover, and dismissing it would
    hide a run that is still working. The idempotent branches mirror release_paused_chain
    -- a replay answers 200 `already_dismissed`, never 404 -- so a double click and a
    retry after a dropped response both land on the same state.
    """
    from flowgate.ai.invoke.repository import ai_invoke_document_review_loops as db_loops
    from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs

    row = db_runs.get(run_id)
    if row is None:
        raise _http_error(404, "run_not_found", "Unknown or expired run id.")
    if not is_admin and row.get("issued_to") != user_id:
        raise _http_error(403, "run_card_forbidden",
                          "Only the user who started this run (or an admin) may remove "
                          "its card.", run_id=run_id)
    live = _svc().get_run_record(run_id)
    if live is not None and live.get("status") != "finished":
        raise _http_error(409, "run_still_active",
                          "This run is still active; its card is not a leftover. Cancel "
                          "the run first if you want it to stop.",
                          run_id=run_id, group_id=row.get("group_id"))
    if db_loops.get(run_id) is None:
        # No durable card behind this run at all -- nothing to keep out of the next
        # bootstrap, so the goal state already holds. Idempotent 200, never 404.
        return {"ok": True, "run_id": run_id, "group_id": row.get("group_id"),
                "dismissed": False, "already_dismissed": True}
    if not db_loops.dismiss_card(run_id):
        return {"ok": True, "run_id": run_id, "group_id": row.get("group_id"),
                "dismissed": False, "already_dismissed": True}
    return {"ok": True, "run_id": run_id, "group_id": row.get("group_id"),
            "dismissed": True, "already_dismissed": False}


def _open_q_doc_ids_by_groups(group_ids: list[str]) -> dict[str, list[str]]:
    """Batch unanswered-container lookup with the status fail-soft contract."""
    unique_group_ids = list(dict.fromkeys(group_ids))
    try:
        return db_questions.list_open_doc_ids_by_groups(unique_group_ids)
    except Exception:
        logger.warning("open-Q batch lookup failed for %s", unique_group_ids, exc_info=True)
        return {group_id: [] for group_id in unique_group_ids}


def _open_q_doc_ids(group_id: str) -> list[str]:
    """Group documents that still have at least one unanswered container item."""
    return _open_q_doc_ids_by_groups([group_id]).get(group_id, [])


def _run_group_id(run: dict) -> str | None:
    group_id = run.get("group_id")
    return group_id if isinstance(group_id, str) else None


def _add_flow_names(user_id: str, items: list[dict]) -> None:
    """Add ``project_id``, ``project_name`` and ``flow_title`` to every item, never read item by item.

    A project-scoped run (``resolve_base_dirty``, a branch merge's ``resolve_conflict``) has the key
    ``<project>.none.0000`` and no Flow row: its project name is read by ``project_id`` in a second
    query, made only when such an item is listed, and its ``flow_title`` is null.

    The list keeps the user's own runs even in a project they may no longer read; the names of
    such a project and its Flow are null. A failed read leaves the names null as well.
    """
    if not items:
        return
    for item in items:
        item["project_id"] = item.get("project_id") or str(item["group_id"] or "").split(".", 1)[0] or None
    labels: dict[str, dict] = {}
    names: dict[str, str] = {}
    try:
        labels = db_groups.flow_labels(
            [item["group_id"] for item in items],
            access.permitted_project_clause(user_id, access.READ_PERMISSION, "g.project_id"),
        )
        without_flow = [item["project_id"] for item in items if item["group_id"] not in labels]
        if without_flow:
            names = db_projects.names_by_id(
                without_flow, access.permitted_project_clause(user_id, access.READ_PERMISSION, "p.project_id"))
    except Exception:  # noqa: BLE001 — the names must not blank the widget
        logger.warning("active-all names lookup failed for %s", user_id, exc_info=True)
    for item in items:
        label = labels.get(item["group_id"]) or {}
        item["project_name"] = label.get("project_name") or names.get(item["project_id"])
        item["flow_title"] = label.get("flow_title")


def active_all(user_id: str) -> dict:
    """Global widget bootstrap: every live run the user started plus every
    chain the user paused — the refresh-proof source the miniplayer restores from."""
    from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused

    with _runs_lock:
        candidates = [
            run for run in _svc()._runs.values()
            if run.get("issued_to") == user_id
            and run.get("status") != "finished"
            and not run.get("title_only")
        ]
    try:
        rows = db_paused.list_by_user(user_id)
    except Exception:
        logger.warning("paused-chain list failed for %s", user_id, exc_info=True)
        rows = []
    group_ids = list(dict.fromkeys(
        [group_id for group_id in map(_run_group_id, candidates) if group_id is not None]
        + [row["group_id"] for row in rows]
    ))
    pending_q_by_group = _svc()._open_q_doc_ids_by_groups(group_ids)

    runs = []
    for run in candidates:
        try:
            status = diagnostics.get_status(
                run["run_id"],
                pending_q_doc_ids=pending_q_by_group.get(_run_group_id(run), []),
            )
            status["doc_ref"] = run["doc_ref"]
        except HTTPException:
            continue  # finished/expired between the snapshot and the status read
        except Exception:
            logger.warning("active-all run skipped: %s", run.get("run_id"), exc_info=True)
            continue
        runs.append(status)

    # A restart empties `_runs`, but a finished document-review loop is still a card: the
    # durable run identifies its owner and the durable loop rebuilds its complete history.
    # Discover those rows here (the bootstrap path), not only when a caller already knows a
    # run_id. Memory wins during the small finalize overlap and one bad stored row cannot
    # blank every other card.
    #
    # "a restart" is the whole of what this restore is for. Until now it had no
    # end at all -- `list_review_loops_by_user` answered with every loop row the user ever
    # owned, so a card came back on every bootstrap, days after the run ended and after its
    # owner had removed it by hand (run aiv_20260830_000075, still on screen 2026-09-06).
    # Two bounds fix that, and both are the user's OWN existing rules rather than a new
    # policy invented here: the query now skips a card its owner removed
    # (`card_dismissed_at`), and `_review_loop_card_expired` below drops one older than the
    # finished-card retention this user chose -- the same the earlier implementation number the browser already
    # sweeps its in-memory copy of this very card with.
    from flowgate.ai.invoke.repository import ai_invoke_runs as db_runs
    live_ids = {run_id for run_id in (run.get("run_id") for run in candidates) if run_id is not None}
    current_groups = (
        {group_id for group_id in map(_run_group_id, candidates) if group_id is not None}
        | {row["group_id"] for row in rows}
    )
    try:
        stored_loop_rows = db_runs.list_review_loops_by_user(user_id)
    except Exception:
        logger.warning("stored review-loop list failed for %s", user_id, exc_info=True)
        stored_loop_rows = []
    retention_minutes = _finished_card_retention_minutes(user_id)
    for row in stored_loop_rows:
        if row["run_id"] in live_ids or row["group_id"] in current_groups:
            continue
        if _review_loop_card_expired(row, retention_minutes):
            continue
        try:
            restored = diagnostics._run_detail_from_row(row)
        except Exception:
            logger.warning("stored review-loop restore failed for %s", row.get("run_id"), exc_info=True)
            continue
        restored["persisted"] = True
        runs.append(restored)

    paused = []
    paused_doc_refs = list(dict.fromkeys(row["doc_ref"] for row in rows))
    try:
        sequence_read_context = db_wfseq.get_sequence_snapshots_for_member_docs(
            paused_doc_refs
        )
    except Exception:  # noqa: BLE001 — preserve per-row fail-open behavior
        logger.warning("paused sequence batch lookup failed", exc_info=True)
        sequence_read_context = {}
    for row in rows:
        if _handoff_row_in_flight(row):
            # a normal handoff takes seconds. Drawing a "stopped" card
            # just because the durable row exists for those seconds makes it blink on every
            # successful hop, and the stop badge stops meaning anything. In-flight handoffs
            # are hidden; a row past the grace really did break and falls through to a card.
            continue
        try:
            stale = _system_pause_row_is_stale(row, _read_context=sequence_read_context)
        except Exception:  # noqa: BLE001 — one unreadable row must not blank the widget
            logger.warning(
                "system paused-row staleness check failed for %s",
                row.get("group_id"), exc_info=True,
            )
            stale = False
        if stale:
            # Delete only the exact system-stop snapshot inspected above, by
            # (group_id, stop_kind='system', stop_run_id). A user pause written since the
            # read, or a newer system stop for the same group, fails that exact match and
            # survives — which a group-only DELETE would not.
            try:
                db_paused.delete_system_stop(row["group_id"], row.get("stop_run_id"))
            except Exception:
                logger.warning(
                    "stale system paused-row cleanup failed for %s",
                    row.get("group_id"), exc_info=True,
                )
                # The delete failed, but the row IS stale: keeping it out of the response
                # is still right, and the next active-all retries the delete.
            continue
        resume_state = _svc()._paused_row_resume_state(
            row["group_id"].split(".")[0],
            row,
            _read_context=sequence_read_context,
        )
        paused.append({
            "group_id": row["group_id"],
            "doc_ref": row["doc_ref"],
            "mode": row.get("mode") or "continuous",
            "paused_by": row["paused_by"],
            "paused_at": row["paused_at"],
            "continuation_target_seq": row.get("continuation_target_seq"),
            "docs_target": row.get("docs_target"),
            "docs_reached": int(row.get("docs_reached") or 0),
            # chain-lifetime progress, so a resumed card shows how far the
            # CHAIN got — not how far its last hop got.
            "chain_id": row.get("chain_id"),
            "chain_docs_target": row.get("chain_docs_target"),
            "chain_docs_reached": int(row.get("chain_docs_reached") or 0),
            "pending_q_doc_ids": pending_q_by_group.get(row["group_id"], []),
            # [handover]: a chain the SYSTEM parked looks like one a person parked,
            # so the existing card and its [resume] button work unchanged — these four
            # fields only say which it was and why. A legacy row has no stop_kind: it predates
            # System stops, so it can only have been a person.
            "stop_kind": row.get("stop_kind") or "user",
            "stop_code": row.get("stop_code"),
            # and WHY, in words. A code cannot carry an exception string, and
            # `ai_invoke_paused_chains` has no column for one (the T forbids a schema change),
            # so the sentence is read back from the run that parked the row. The miniplayer
            # already reads `stop_reason` off this payload (aiInvokeRuns.ts, the paused-row
            # normalizer) and falls through to it whenever the build has no translated
            # sentence for the code — which is every code but one. The server simply never
            # sent it, so a parked chain's card had the code and nothing else.
            "stop_reason": _paused_row_stop_reason(row),
            "stop_run_id": row.get("stop_run_id"),
            "stop_last_message_excerpt": row.get("stop_last_message_excerpt"),
            # whether THIS paused row can actually resume under the current
            # provider settings snapshot — a display hint only, never a substitute for
            # start_run's own 422 at execution time.
            "resume_available": resume_state["resume_available"],
            "resume_block_code": resume_state["resume_block_code"],
            "resume_block_reason": resume_state["resume_block_reason"],
            "resume_provider_name": resume_state["resume_provider_name"],
        })
    _add_flow_names(user_id, runs + paused)
    return {"ok": True, "runs": runs, "paused": paused}


# ── SSE ──────────────────────────────────────────────────────────────────────

def _broadcast(run: dict, event_type: str, payload: dict) -> None:
    try:
        from flowgate.infra.events.publisher import (
            FlowEvent,
            broadcast_event_threadsafe,
        )

        broadcast_event_threadsafe(
            FlowEvent(
                event_type=event_type,
                payload=payload,
                audience="*",
                project=run["project_id"],
                group_id=run["group_id"],
                doc_id=run["doc_ref"],
            )
        )
    except Exception:
        logger.warning("ai-invoke SSE broadcast failed", exc_info=True)
