"""Graph confirmation and engine assignment.

Inside one Flow guard: ownership re-judged -> base revision -> draft version -> structure and root
binding -> (revision + assignment + root binding) recorded together. Anything failing leaves
nothing behind, so an unassigned Flow either becomes Graph with all three records or stays
unassigned (fixes the order of the checks, i.e. the precedence of the error codes).
"""
from __future__ import annotations

import contextlib
from typing import Optional

from flowgate.flow.graph.model.root_binding import doc_key
from flowgate.flow.graph.store import assignment_store, definition_store, layout_store

from flowgate.flow.graph.canvas.canvas_events import publish_canvas_changed, publish_ownership_changed
from flowgate.flow.graph.ports import graph_execution_hooks, run_state_ports
from flowgate.flow.graph.engine.engine_router import read_ownership, require_graph_editable
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.engine.graph_service import check_draft, require_writable, version_conflict


def _binding_response(status: str, binding, revision_no: int, record: Optional[dict]) -> dict:
    if status == "bindable":
        return {"status": "bound", "node_key": binding.node_key, "doc_id": binding.doc_id,
                "bound_at_revision_no": revision_no}
    if status == "inherited":
        return {"status": "inherited", "node_key": binding.node_key, "doc_id": binding.doc_id,
                "bound_at_revision_no": (record or {}).get("bound_at_revision_no")}
    return {"status": "not_needed", "node_key": None, "doc_id": None, "bound_at_revision_no": None}


def confirm_discard_deletion(group: dict, user_id: Optional[str], draft_version: int, latest: Optional[int]) -> int:
    """Inside ``write_draft``'s Flow guard, after it stored a save that only deletes discarded cards of a running /
    paused run (``editing.require_editable``, already validated): the draft becomes the next revision and the run adopts
    it in the same guard (``adopt_revision``; a step keeps its targets)."""
    from flowgate.flow.graph.store import run_store
    return _confirm_and_adopt(group, user_id, draft_version, latest, run_store.current_run(group["group_id"]))


def adopt_saved_draft(group: dict, user_id: Optional[str], draft_version: int,
                      base_revision_no: Optional[int]) -> Optional[int]:
    """F187-2: once a draft save of a Flow whose run is idle has committed (``graph_service.write_draft`` queues it,
    ``after_release``, so the caller's own writes after the save — new cards' settings, a chat's roles — are in), the
    run follows the saved layout at once: in a Flow guard of its own the draft becomes the next revision and the idle run
    adopts it (``_confirm_and_adopt``), its idle reason judged again with the adoption (``adopt_revision`` ``judge_idle``).

    Only the save that queued it: ``draft_version`` / ``base_revision_no`` are the version that save wrote and the
    revision its draft is on. A save committed in between (another person's, or a newer one of the same person) moved
    the draft, so this one adopts nothing: that save queued its own adoption, made with its own user.

    Read-only checks first — the run still idle, the Flow writable and Graph-owned, the draft on the latest revision,
    its structure and root binding (``check_draft``) and the run's adoption (``draft_adoption_releases`` ->
    ``revision.check_draft_adoption``). Any refusal, or an adoption that would put a started card back to pending
    (``releases``: that takes the exclusive Stop fence of a command), leaves the draft as saved: the save stays a success
    and the next ▶ confirms / adopts as before.

    The adopted draft stays as the Flow's draft on the new revision with its version (``definition_store.rebase_draft``),
    so a save made on an older read still meets ``draft_version_conflict`` and the Canvas keeps editing that version; a
    confirmation of it answers the revision it already is (``confirm_revision``). Never raises; the revision number, or
    None."""
    flow_id = group["group_id"]

    def body() -> Optional[int]:
        from flowgate.flow.graph.store import run_store
        run = run_store.current_run(flow_id)
        if run is None or run["status"] != run_store.IDLE:
            return None
        draft = definition_store.draft(flow_id)
        if draft is None or int(draft["draft_version"]) != draft_version \
                or draft.get("base_revision_no") != base_revision_no:
            return None
        latest = definition_store.latest_revision_no(flow_id)
        if latest is None or latest != base_revision_no:
            return None
        try:
            require_writable(flow_id)
            own = read_ownership(flow_id)
            if own.state != "graph":
                return None
            run_state_ports.require_editable(flow_id)
            issues, _ = check_draft(flow_id, own, draft)
            if issues:
                return None
            releases = graph_execution_hooks.call("draft_adoption_releases", group)
        except GraphApiError:
            return None
        if releases is None or releases:
            return None
        return _confirm_and_adopt(group, user_id, draft_version, latest, run, keep_draft=True)

    try:
        return with_flow_guard(flow_id, body)
    except Exception:  # noqa: BLE001 — the save is committed; its adoption never fails it
        import logging
        logging.getLogger(__name__).warning("idle run draft adoption failed flow=%s", flow_id, exc_info=True)
        return None


def _confirm_and_adopt(group: dict, user_id: Optional[str], draft_version: int, latest: Optional[int],
                       run: Optional[dict], *, keep_draft: bool = False) -> int:
    """Inside the Flow guard, every check passed: the draft becomes the next revision and ``run`` adopts it (a step keeps
    its targets still in the revision). ``keep_draft`` (F187-2, an idle run's save adoption): the draft stays, on the
    new revision (``definition_store.rebase_draft``), and the run's idle reason is judged again in the adoption, before
    its ``revision_adopted`` event is made (``adopt_revision`` ``judge_idle``); else the draft is deleted, as a
    confirmation does."""
    flow_id, project_id = group["group_id"], group.get("project_id")
    revision_no = (latest or 0) + 1
    definition_store.insert_revision_from_draft(flow_id, revision_no, draft_version, latest, user_id)
    kept = {n["node_key"] for n in (definition_store.draft(flow_id) or {}).get("nodes", [])}
    before = definition_store.revision(flow_id, latest) if latest is not None else None
    for node in (before or {}).get("nodes", []):
        if node["node_key"] not in kept:
            layout_store.retire(flow_id, node["node_key"], "revision_removed")
    if keep_draft:
        if definition_store.rebase_draft(flow_id, draft_version, revision_no) != 1:
            raise AssertionError("the adopted draft moved inside its guard")
    else:
        definition_store.delete_draft(flow_id)
    jobs: list = []
    run_state_ports.adopt_revision(group, run, user_id, jobs, keep_step=True, judge_idle=keep_draft)
    if jobs:
        from flowgate.infra.db.connection import after_commit
        for job in jobs:
            if not after_commit(job):
                job()
    publish_canvas_changed(project_id=project_id, flow_id=flow_id, reason="revision", actor_user_id=user_id,
                           origin_client_id=None, revision_no=revision_no)
    return revision_no


def _confirmed_already(group: dict, own, user_id: Optional[str], draft_version: int,
                       base_revision_no: Optional[int], latest: Optional[int],
                       client_id: Optional[str]) -> Optional[dict]:
    """F187-2: the draft a confirmation names is the latest revision already — an idle run's draft save confirmed and
    adopted it (``adopt_saved_draft``) while the designer's ▶, which settles its save and then confirms the draft it
    drew, was on its way. Answered as that revision, no revision written; only that very draft (the latest revision
    made from this draft version on this base) and no newer draft saved since: the draft is gone, or it is that adopted
    draft still (``definition_store.settled_draft``), which the confirmation then removes as a confirmation removes its
    draft. None: refused as before."""
    flow_id = group["group_id"]
    if latest is None or own.state != "graph":
        return None
    draft = definition_store.draft(flow_id)
    if draft is not None and (int(draft["draft_version"]) != draft_version
                              or not definition_store.settled_draft(flow_id, draft)):
        return None
    rev = definition_store.revision(flow_id, latest)
    if rev is None or rev.get("source_draft_version") != draft_version or rev.get("base_revision_no") != base_revision_no:
        return None
    return _settled_answer(group, own, rev, draft is not None, user_id, client_id)


def _settled_answer(group: dict, own, rev: dict, remove_draft: bool, user_id: Optional[str],
                    client_id: Optional[str]) -> dict:
    """F187-2: a confirmation of the draft an idle run's save adoption already made revision ``rev``: nothing new is
    confirmed; the adopted draft, when still there, is removed as a confirmation removes its draft (Canvas told)."""
    flow_id, latest = group["group_id"], rev["revision_no"]
    if remove_draft:
        definition_store.delete_draft(flow_id)
        publish_canvas_changed(project_id=group.get("project_id"), flow_id=flow_id, reason="revision",
                               actor_user_id=user_id, origin_client_id=client_id, revision_no=latest)
    record = assignment_store.root_binding(flow_id)
    root = ({"status": "inherited", "node_key": record["node_key"], "doc_id": record["doc_id"],
             "bound_at_revision_no": record.get("bound_at_revision_no")} if record
            else _binding_response("not_needed", None, latest, None))
    return {
        "flow_id": flow_id,
        "revision_no": latest,
        "confirmed_by": rev.get("confirmed_by"),
        "ownership": {"state": "graph", "sequence_root_doc_id": None, "graph_revision_no": latest,
                      "assigned_at": (own.assignment or {}).get("assigned_at")},
        "root_binding": root,
        "retired_node_keys": [],
    }


def confirm_revision(group: dict, user_id: str, draft_version: int, base_revision_no: Optional[int],
                     client_id: Optional[str]) -> dict:
    """``POST /flows/{flow_id}/graph/revisions`` -> 201 body."""
    flow_id, project_id = group["group_id"], group.get("project_id")
    require_writable(flow_id)

    def body() -> dict:
        require_writable(flow_id)
        own = read_ownership(flow_id)                                            # 1 assignment
        require_graph_editable(flow_id, own)
        run_state_ports.require_editable(flow_id)
        latest = definition_store.latest_revision_no(flow_id)                    # 2 base revision
        if base_revision_no != latest:
            confirmed = _confirmed_already(group, own, user_id, draft_version, base_revision_no, latest, client_id)
            if confirmed is not None:
                return confirmed
            raise GraphApiError(409, "revision_conflict", {
                "flow_id": flow_id, "base_revision_no": base_revision_no, "latest_revision_no": latest,
            })
        draft = definition_store.draft(flow_id)                                  # 3 draft
        if draft is None:
            raise GraphApiError(404, "draft_not_found", {"flow_id": flow_id})
        if draft["draft_version"] != draft_version:
            raise version_conflict(flow_id, draft_version, draft)
        if own.state == "graph" and definition_store.settled_draft(flow_id, draft):
            # F187-2: the draft is the one an idle run's save adoption already made the latest revision (the run took
            # it): nothing to confirm, answered as that revision (no copy of it as the next one).
            return _settled_answer(group, own, definition_store.revision(flow_id, latest), True,
                                   user_id, client_id)
        # A started card nothing works on that is in the definition's way goes back to pending instead of
        # refusing the confirmation (``revision.definition_releases``, the same two checks; put back below, once every
        # check passed). No Graph execution registered: the two checks as they were.
        releases = graph_execution_hooks.call("definition_releases", flow_id, draft["nodes"], draft["edges"])
        if releases is None:
            run_state_ports.protect_definition(flow_id, draft["nodes"], draft["edges"])
            run_state_ports.protect_placement(flow_id, draft["nodes"], draft["edges"])     # F116-2 attach rule
        issues, binding = check_draft(flow_id, own, draft)                       # 4 structure and binding
        if issues:
            raise GraphApiError(422, "graph_validation_failed",
                                {"flow_id": flow_id, "draft_version": draft_version, "issues": issues})
        if releases:
            graph_execution_hooks.call("release_cards", flow_id, project_id, releases, user_id, jobs)
        revision_no = (latest or 0) + 1                                          # 5 atomic record
        confirmed_at = definition_store.insert_revision_from_draft(
            flow_id, revision_no, draft_version, base_revision_no, user_id)
        record = assignment_store.root_binding(flow_id)
        retired: list[str] = []
        assigned_at = (own.assignment or {}).get("assigned_at")
        if own.state == "unassigned":
            assignment_store.insert_assignment(flow_id, revision_no, confirmed_at, user_id)
            assigned_at = confirmed_at
            if binding.status == "bindable":
                assignment_store.insert_root_binding(flow_id, binding.node_key, binding.doc_id, binding.doc_type,
                                                     revision_no, user_id)
                key = doc_key(binding.doc_id)
                layout_store.retire(flow_id, key, "root_binding")                # absorbed, no position handoff
                retired.append(key)
        if latest is not None:
            kept = {n["node_key"] for n in draft["nodes"]}
            for node in (definition_store.revision(flow_id, latest) or {}).get("nodes", []):
                if node["node_key"] not in kept:
                    layout_store.retire(flow_id, node["node_key"], "revision_removed")
        definition_store.delete_draft(flow_id)
        root = _binding_response(binding.status, binding, revision_no, record)
        if own.state == "unassigned":
            publish_ownership_changed(
                project_id=project_id, flow_id=flow_id, to="graph", actor_user_id=user_id,
                origin_client_id=client_id, revision_no=revision_no,
                root_binding=root if root["status"] == "bound" else None,
            )
        publish_canvas_changed(project_id=project_id, flow_id=flow_id, reason="revision", actor_user_id=user_id,
                               origin_client_id=client_id, revision_no=revision_no)
        return {
            "flow_id": flow_id,
            "revision_no": revision_no,
            "confirmed_by": user_id,
            "ownership": {"state": "graph", "sequence_root_doc_id": None, "graph_revision_no": revision_no,
                          "assigned_at": assigned_at},
            "root_binding": root,
            "retired_node_keys": retired,
        }

    # A confirmation that puts a card back takes the Flow's Stop gate first (``command_fence``), as a command.
    jobs: list = []
    with (graph_execution_hooks.call("command_fence", flow_id) or contextlib.nullcontext()):
        result = with_flow_guard(flow_id, body)
    for job in jobs:                                                             # worktrees, outside the guard
        job()
    return result

