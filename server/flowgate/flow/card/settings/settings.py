"""Card run settings rules: read a card's settings, change one value, and
answer what a node's AI start takes from its card.

- A card is a node key of the Flow's Graph definition: a card only in the draft (just placed) and a
  card of confirmed revisions (also one whose run is done) are read and written the same way. Its
  kind (``fields.card_kind``) follows the draft node, else the latest revision node.
- One request changes one value, saved at once (no save button): ``value`` null takes the default
  back (a time field or run count: the requester's own default written again, source ``default``; a given one is ``card``).
  The write runs inside the Flow guard, so it orders with draft saves and run steps.
- running/paused flows lock every card setting (409 ``graph_run_locked``).
  Done/open/review nodes remain protected while idle (409 ``graph_node_protected``), including
  instruction use and AI settings. The earlier node_settings_locked check remains as a fallback.
  replaces both for card settings: a card is locked only while
  it actually runs (``run_reads.node_running``: an AI execution of it requested or running, or an AI review loop on its
  result; 409 ``node_settings_locked``). Waiting (ready, a person's writing, AI setup needed / unavailable, a question,
  an approval), done and error cards take their settings whatever the run's status — all three roles ``not_used``
  too. An unfinished Time Machine operation still refuses (``editing.require_settings_editable``).
- Hold (``hold``: true / false or null) is written through the same PATCH for every card but a subflow card and its
  start and end card (they have no settings: 422 ``not_a_setting_of_this_card``), with the Graph
  run's rules instead of the lock above (``flowgate.flow.graph.run.hold``): refused while a run is stopping or a gate's
  Git work is live (409 ``graph_run_locked``), setting refused on a node done in the Flow's run (409 ``graph_hold_done_node``),
  allowed on an open / in-review node (it bounds the opening only). a release with a run settles it in the same
  guard (a running run opens the card; its AI / command start after the commit). Every change is a
  ``graph_canvas_changed`` (reason ``hold``) after the commit, with or without a run, and a
  ``graph_node_state_changed`` too when the Flow's run has the node.
- a confirm gate (check card) is the exception to that lock. Its settings change
  while the gate is pending or open in a running or idle run (or in a Flow with no run) and nothing holds it - no
  reserved decision, no finished gate, no Time Machine operation, no open merge conflict, no pending round split
  (``flowgate.delivery.gate.decisions.intake.settings_lock``); anything else is 409 ``gate_settings_locked`` with a reason. Every card
  has a settings version (``repository.settings_version``) that each write changing a value moves by one; a PATCH may
  carry ``expected_settings_version`` and a stale one is refused (409 ``gate_context_changed``) before anything is
  written. The structure lock of the definition is not touched.
- The requirement card's AI delegation on / off adds / removes the card's AI delegation document
  line (``card_documents.lines.set_delegation``), in the same guard.
- ``run_settings`` is the Graph's ``card_settings_ports.run_settings`` handler: stored values and the
  run execution defaults are handed on, matching the values shown in the Inspector. ``result_type`` is its
  ``result_type`` handler: the type an AI node's result is bound as (the dispatch told the AI the same).
- ``token_step_type`` is the source tools' ``worker_step_type_hooks`` handler: the token of an open AI
  node whose card changes what it writes is judged by that type (an omitted instruction's report),
  so the source access of the token follows what the AI was told to write. a card
  that changes nothing (a TS card, an omitted D / P / L / DB / T2 instruction, a card run opened before
  migration 148, a person's node) answers its node's own type, as the result binder binds it
  (``result_binder.result_type``) — never None, which the source tools read as the Flow root's type.
- ``instruction_document`` is the Graph's ``card_settings_ports.instruction_document``
  handler — an AI card that runs an instruction stage (instruction use) names its instruction type and its
  instruction line's document, and whether that document is written (``card_documents.lines.has_body``: its
  body, not its existence, decides whether the instruction AI runs). While a node is in that stage its
  tokens write the instruction, so ``token_step_type`` judges them by the instruction type.
- a check card's ``merge_target_branch`` (an exact local branch, null:
  the group's work base) is saved only after the Git merge target judgement of the authenticated group's project passes
  (``flow_access.judge_merge_target``, in the same Flow guard, after the lock and version checks, in every merge mode); a
  refusal changes neither the value nor the version and keeps its own code (``_merge_target_refusal``). Null is removed
  with no Git read. A check card's ``push`` true is one change of ``push`` and ``merge_target`` = origin in the guard's
  one transaction (``_push_on``): the version moves once when either changes, an old branch value still in
  ``merge_target`` is kept as ``legacy_merge_target`` first, and a different legacy value already kept refuses the
  whole change (409 ``gate_settings_invalid``, reason ``legacy_merge_target_conflict``). A check card's GET / PATCH
  answer also carries the merge target outputs (``_with_merge_targets``), read after the write committed and never
  failing the response.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from flowgate.flow.card.documents import lines as card_lines
from flowgate.flow.card.documents import slots as card_slots
from flowgate.ai.roles import card_roles, role_store
from flowgate.ai.roles.resolve import applicable_roles
from flowgate.flow.card.settings import fields, context as settings_context, run_defaults
from flowgate.flow.card.settings.runtime import flow_access, run_reads
from flowgate.flow.card.settings import repository
from flowgate.delivery.gate.decisions.intake import settings_lock as gate_lock
from flowgate.flow.graph.run import editing, hold

_log = logging.getLogger(__name__)
# (L-2, T): the result type of a node whose stage plan could not be read — a type no
# document has, so the binder binds nothing (never a type guessed from the card) and its reconciliation waits.
UNREADABLE_RESULT_TYPE = "?unreadable"

MERGE_TARGET_FIELD = "merge_target"
PUSH_FIELD = "push"
LEGACY_MERGE_TARGET = "legacy_merge_target"
ORIGIN = fields.MERGE_TARGET_REMOTES[0]
# The check card settings that make its confirm touch Git (never on a card inside a subflow).
_GIT_FIELDS = frozenset({"merge_mode", MERGE_TARGET_FIELD, fields.MERGE_TARGET_BRANCH.name, PUSH_FIELD, "keep_branch"})
# The test card's times a running test run reads (D9: locked while one runs).
TEST_TIME_FIELDS = frozenset(fields.time_fields(fields.TEST))
# The detail keys a merge target refusal may carry to the screen: names and counts, never a path, URL or diagnostic.
_MERGE_TARGET_DETAILS = ("base_branch", "checked_out_branch", "work_base_ref", "incoming_work_base_commits",
                         "merge_id", "blocking_group_id", "connected_group_id")
_MERGE_TARGET_MESSAGES = {
    "merge_target_invalid": "The merge target is not a valid local branch.",
    "merge_target_remote_only": "The merge target exists only on the remote.",
    "merge_target_internal_slot": "The merge target is a FlowGate group branch.",
    "merge_target_not_found": "The merge target branch does not exist.",
    "merge_target_same_branch": "The group's own branch cannot be its merge target.",
    "merge_target_incoming_work_base": "The merge target lacks history of the group's work base.",
    "merge_target_preview_unavailable": "Whether the merge target lacks work base history could not be checked.",
    "merge_target_busy": "Another merge uses the merge target.",
    "merge_target_owner_mismatch": "The merge target's workspace needs checking.",
}


def _card(flow_id: str, node_key: str) -> dict:
    node = repository.card_node(flow_id, node_key)
    if node is None:
        raise flow_access.GraphApiError(404, "node_not_found", {"flow_id": flow_id, "node_key": node_key},
                                   message="The card does not exist in this flow.")
    return node


def _payload(flow_id: str, node: dict, stored: dict, viewer=None, project_id=None, expected_context=None) -> dict:
    kind = fields.card_kind(node.get("node_type"), node.get("doc_type"))
    reason = gate_lock.lock_reason(flow_id, node["node_key"]) if kind == fields.CHECK else None
    # A gate is open while it waits for the person: only the gate's own lock decides. Every other card is locked only
    # while it actually runs (``run_reads.node_running``) or a Time Machine operation is unfinished.
    node_running = run_reads.node_running(flow_id, node["node_key"])
    if kind == fields.CHECK:
        locked = reason is not None
    else:
        locked = editing.settings_locked(flow_id, node["node_key"]) or node_running
    owner_reason = None
    try:
        settings_context.require_owner(flow_id)
    except flow_access.GraphApiError as exc:
        owner_reason = exc.code
    # the screen's view (revision / draft / run it draws) never locks a card. 0126 locked the card
    # whenever the context the screen built differed from ``context.current`` — and the screen builds it from another
    # run choice (the Canvas run) and another view (draft), so a waiting ToD card read locked with nothing running.
    # The answer carries the server's context; the screen sends that one back with a PATCH (a stale one is still 409).
    context, _current_node = settings_context.current(flow_id, node["node_key"])
    locked = locked or owner_reason is not None
    payload = {"context": context, "node_running": node_running,
               "context_matches": expected_context is None or expected_context == context,
               "settings_capability": {"editable": not locked,
                                       "reason": owner_reason or ("node_settings_locked" if node_running else
                                                                  ("settings_locked" if locked else None))},
               "flow_id": flow_id, "node_key": node["node_key"], "card_kind": kind,
               "locked": locked,
               "settings_version": repository.settings_version(flow_id, node["node_key"]),
               "fields": fields.view(kind, stored, flow_access.repeat_choices(viewer),
                                     run_defaults.shown(viewer),
                                     {name: row["source"] for name, row in
                                      repository.sources(flow_id, node["node_key"]).items()},
                                     with_hold=fields.takes_hold(node.get("node_type")))}
    if kind == fields.CHECK:
        payload["lock_reason"] = reason
        payload["legacy"] = fields.legacy_view(kind, stored)      # history only: usage, the old merge target branch
        if _inside_subflow(flow_id, node):
            payload["git_apply_allowed"] = False                  # its confirm uses none of the Git settings shown
    if applicable_roles(kind):
        payload["ai_roles"] = card_roles.card_role_view(flow_id, node, kind, viewer, project_id, stored)
    if kind == fields.TEST:
        from flowgate.flow.card.settings import brief_stage  # noqa: PLC0415
        payload["brief"] = brief_stage.view(flow_id, node, stored)
    return payload


def _inside_subflow(flow_id: str, node: dict) -> bool:
    """The card is inside a subflow in the definition it is read from: the draft, else the latest revision."""
    from flowgate.flow.graph.store import definition_store, subflow_store  # noqa: PLC0415
    if node["in_draft"]:
        return node["node_key"] in subflow_store.draft_members(flow_id)
    latest = definition_store.latest_revision_no(flow_id)
    return latest is not None and subflow_store.subflow_of(flow_id, latest, node["node_key"]) is not None


def _refuse_git_inside(flow_id: str, node: dict, name: str, value: Any) -> None:
    """A check card inside a subflow only passes or rejects: no Git setting is turned on there. Turning one off, or
    keeping the result waiting (``hold``), goes through."""
    if name not in _GIT_FIELDS or value in (None, False, "hold") or not _inside_subflow(flow_id, node):
        return
    raise flow_access.GraphApiError(409, "subflow_gate_git_not_allowed", {
        "flow_id": flow_id, "node_key": node["node_key"], "field": name})


def _with_merge_targets(group: dict, payload: dict, refresh: bool = False, *, keep: bool = False) -> dict:
    """a check card's answer + the merge target outputs -
    ``merge_target_options``, ``default_target_branch``, ``merge_target_state`` (``merge_target.check_target_view``) and
    ``push_remote_check_required`` (push on with no remote chosen). Read-only: nothing stored changes, and a Git read
    failure is a state, never a failed response. An opted-in unrelated PATCH keeps the client's previous
    target view: omit only those three keys, mark that omission, and still compute the push warning."""
    if payload.get("card_kind") != fields.CHECK:
        return payload
    shown = payload["fields"]
    branch = shown.get(fields.MERGE_TARGET_BRANCH.name) or {}
    selected = branch.get("value") if branch.get("stored") else None
    if keep:
        view = {"merge_targets_kept": True}
    else:
        try:
            view = flow_access.merge_target_view(group, selected if isinstance(selected, str) else None, refresh)
        except Exception:  # noqa: BLE001 - the settings answer stands without the candidates
            view = {"merge_target_options": [], "default_target_branch": None,
                    "merge_target_state": {"status": "failed", "code": "merge_target_options_unavailable",
                                           "reason": "probe_failed", "current": None, "default": None}}
    push = (shown.get(PUSH_FIELD) or {}).get("value") is True
    return {**payload, **view,
            "push_remote_check_required": push and (shown.get(MERGE_TARGET_FIELD) or {}).get("value") != ORIGIN}


def read(group: dict, node_key: str, refresh_merge_targets: bool = False, *, viewer=None, expected_context=None) -> dict:
    """``GET /flows/{flow_id}/nodes/{node_key}/settings``. ``refresh_merge_targets``: a check card's candidates are
    judged again instead of read from their cache (nothing else changes)."""
    flow_id = group["group_id"]
    node = _card(flow_id, node_key)
    return _with_merge_targets(group, _payload(flow_id, node, repository.values(flow_id, node_key), viewer, group.get("project_id"), expected_context),
                               refresh_merge_targets)


def write(group: dict, node_key: str, name: str, value: Any, user_id: Optional[str],
          locale: Optional[str] = None, expected_version: Optional[int] = None, expected_context=None, *,
          keep_merge_targets: bool = False, origin_client_id: Optional[str] = None) -> dict:
    """``PATCH /flows/{flow_id}/nodes/{node_key}/settings`` — one field, saved at once. ``locale`` (the request's)
    titles an AI delegation line document the change makes. ``expected_version`` is the
    settings version the screen was drawn from (None: not checked). ``keep_merge_targets`` opts in to omitting
    the target view only for a check card writing a field other than ``merge_target_branch``."""
    flow_id = group["group_id"]
    flow_access.require_writable(flow_id)
    if not repository.available():
        raise flow_access.GraphApiError(409, "card_settings_unavailable", {"flow_id": flow_id},
                                   message="Card settings are not available on this server yet.")
    name, value = fields.setting_input(name, value)
    registered = flow_access.registered_doc_types(group.get("project_id"))
    jobs: list = []         # A Hold release's post-commit jobs (the opened cards' AI / command starts)

    def body() -> dict:
        settings_context.require_owner(flow_id)
        # Same guard as the write: a run/revision/draft change after the screen's read cannot redirect an old view.
        # the context compared is the one the read answered (never one the screen built).
        if expected_context is not None:
            settings_context.require_current(flow_id, node_key, expected_context)
        if expected_version is not None:
            current_version = repository.settings_version(flow_id, node_key)
            if current_version != expected_version:
                raise flow_access.GraphApiError(409, "gate_context_changed", {
                    "flow_id": flow_id, "node_key": node_key, "reason": "settings_version",
                    "expected_settings_version": expected_version, "settings_version": current_version})
        if name == fields.HOLD.name:
            return _write_hold(group, node_key, value, user_id, jobs)
        found = repository.card_node(flow_id, node_key)
        if found is not None and fields.card_kind(found.get("node_type"), found.get("doc_type")) == fields.CHECK:
            gate_lock.require_unlocked(flow_id, node_key)             # the gate's own lock
        else:
            editing.require_settings_editable(flow_id)                # the running check below locks
        node = _card(flow_id, node_key)       # a card only in the draft keeps its settings during a run too
        kind = fields.card_kind(node.get("node_type"), node.get("doc_type"))
        # a test card's instruction AI writes its brief: its own value, never the case writing (instruction) role
        role_write = (name in card_roles.ROLE_FIELDS and role_store.available()
                      and not (kind == fields.TEST and name == "instruction_ai"))
        if name in card_roles.NEW_FIELDS and not role_write:
            raise flow_access.GraphApiError(409, "card_roles_unavailable", {"flow_id": flow_id, "node_key": node_key},
                                       message="Card AI roles are not available on this server yet.")
        field = fields.field_of(kind, name)
        applicable = (card_roles.ROLE_FIELDS.get(name) in applicable_roles(kind)
                      if name in card_roles.NEW_FIELDS else field is not None)
        if not applicable:
            raise _not_a_setting(kind)
        if kind != fields.CHECK and (run_reads.node_running(flow_id, node_key) or (
                test_time and kind == fields.TEST and run_reads.test_run_active(flow_id, node_key))):
            raise flow_access.GraphApiError(409, "node_settings_locked", {"flow_id": flow_id, "node_key": node_key},
                                       message="The card is running; its settings cannot change now.")
        clamped = False
        if role_write:
            changed = card_roles.apply_role_write(flow_id, node_key, kind, name, value, user_id)
        elif value is None and name in fields.SOURCE_FIELDS:
            # a time / run count is never left empty: the requester's own default now, as a copy (source default)
            changed = repository.put(flow_id, node_key, name,
                                     run_defaults.effective_in_guard(user_id)[fields.default_name(name)], user_id,
                                     source=repository.DEFAULT)
        elif value is None:
            changed = repository.remove(flow_id, node_key, name)
        else:
            try:
                checked = fields.check_value(field, value, repeat_choices=flow_access.repeat_choices(user_id),
                                             team_exists=lambda team: flow_access.team_exists(team, user_id),
                                             ai_exists=flow_access.ai_exists)
            except fields.InvalidValue as exc:
                raise flow_access.GraphApiError(422, "invalid_request", {"errors": [
                    {"field": "value", "reason": exc.reason}]}, message="The value does not fit this setting.")
            # A personal AI goes on a card only by its owner's own hand. A value already stored is not
            # judged again, so another member can still save the card's other settings.
            if (field.kind == fields.AI and repository.values(flow_id, node_key).get(name) != checked
                    and flow_access.ai_of_another_user(checked, user_id)):
                raise flow_access.GraphApiError(422, "invalid_request", {"errors": [
                    {"field": "value", "reason": "ai_not_selectable", "cause": "not_selectable"}]},
                    message="The value does not fit this setting.")
            if kind == fields.CHECK:
                _refuse_git_inside(flow_id, node, name, checked)
            clamped = field.kind == "seconds" and checked != value
            if field.kind == fields.LOCAL_BRANCH:
                _check_merge_target(group, node_key, checked)
            if kind == fields.CHECK and name == PUSH_FIELD and checked is True:
                changed = _push_on(flow_id, node_key, user_id)
            elif name in fields.SOURCE_FIELDS:
                changed = repository.put(flow_id, node_key, name, checked, user_id, source=repository.CARD)
            else:
                changed = repository.put(flow_id, node_key, name, checked, user_id)
        if kind == fields.TEST and name == card_slots.INSTRUCTION:
            changed = repository.put(flow_id, node_key, card_slots.BRIEF_SETTING, True, user_id) or changed
        if changed:
            repository.bump_version(flow_id, node_key)
            from flowgate.flow.graph.canvas import canvas_events
            canvas_events.publish_canvas_changed(project_id=group.get("project_id"), flow_id=flow_id,
                                                 reason="settings", actor_user_id=user_id,
                                                 origin_client_id=origin_client_id, node_keys=[node_key])
        stored = repository.values(flow_id, node_key)
        if changed and name == fields.MERGE_TARGET_BRANCH.name:
            flow_access.invalidate_merge_targets(group)
        return {**_payload(flow_id, node, stored, user_id, group.get("project_id")), "clamped": clamped}

    test_time = name in TEST_TIME_FIELDS
    if test_time:
        try:
            answer = run_reads.with_test_admission(flow_id, body)
        except run_reads.AdmissionBusy:
            raise flow_access.GraphApiError(409, "node_settings_locked", {"flow_id": flow_id, "node_key": node_key},
                                            message="A test run is starting; its settings cannot change now.") from None
    else:
        answer = flow_access.with_flow_guard(flow_id, body)
    if jobs:
        from flowgate.flow.graph.engine.run import service as run_service  # noqa: PLC0415 — the run stack on use
        run_service.run_jobs(jobs)
    return _with_merge_targets(group, answer, keep=keep_merge_targets and name != fields.MERGE_TARGET_BRANCH.name)


def _not_a_setting(kind: Optional[str]) -> flow_access.GraphApiError:
    return flow_access.GraphApiError(422, "invalid_request", {"errors": [
        {"field": "field", "reason": "not_a_setting_of_this_card", "card_kind": kind}]},
        message="This card has no such setting.")


def _check_merge_target(group: dict, node_key: str, branch: str) -> None:
    """The repository check of a new ``merge_target_branch``: the authenticated group's own project,
    judged now (never the candidate cache). A refusal is raised as its own API error, nothing written."""
    try:
        flow_access.judge_merge_target(group, branch)
    except flow_access.GitServiceError as exc:
        raise _merge_target_refusal(group["group_id"], node_key, branch, exc) from exc


def _merge_target_refusal(flow_id: str, node_key: str, branch: str, exc: Exception) -> flow_access.GraphApiError:
    """``GitServiceError`` -> the the design PATCH answer: the judgement's own status and code, the field and the target
    named, only name / count details (never a Git diagnostic, a remote URL or a worktree path). Git missing or
    unusable is 409 ``gate_git_unavailable`` with its reason; any other Git error is a Git failure, never
    ``invalid_request``."""
    code = getattr(exc, "code", None)
    details = getattr(exc, "details", None) or {}
    params = {"flow_id": flow_id, "node_key": node_key, "field": fields.MERGE_TARGET_BRANCH.name,
              "target_branch": branch}
    if code == flow_access.MERGE_TARGET_GIT_UNAVAILABLE:
        return flow_access.GraphApiError(409, code, {**params, "reason": details.get("reason") or "unavailable"})
    if code in flow_access.MERGE_TARGET_UNFIT or code == "base_checkout_branch_mismatch":
        params.update({key: details[key] for key in _MERGE_TARGET_DETAILS if details.get(key) is not None})
        return flow_access.GraphApiError(int(getattr(exc, "status", 409)), code, {**params, "reason": code},
                                    message=_MERGE_TARGET_MESSAGES.get(code))
    return flow_access.GraphApiError(409, flow_access.MERGE_TARGET_GIT_UNAVAILABLE,
                                {**params, "reason": "git_failed", "cause": code})


def _push_on(flow_id: str, node_key: str, user_id: Optional[str]) -> bool:
    """a check card's ``push`` true together with its remote ``merge_target`` = origin, inside the caller's
    Flow guard transaction (a refusal rolls back both). An old branch name still in ``merge_target`` (not moved by
    migration 158) is kept as ``legacy_merge_target`` first, unless a different legacy value is already kept: then the
    whole change is refused. An existing ``legacy_merge_target`` is never removed or overwritten. True when anything
    changed (the caller moves the version once)."""
    stored = repository.values(flow_id, node_key)
    changed = False
    remote = stored.get(MERGE_TARGET_FIELD)
    if remote != ORIGIN:
        if remote is not None:
            if LEGACY_MERGE_TARGET not in stored:
                changed = repository.put(flow_id, node_key, LEGACY_MERGE_TARGET, remote, user_id) or changed
            elif stored[LEGACY_MERGE_TARGET] != remote:
                raise flow_access.GraphApiError(409, "gate_settings_invalid", {
                    "flow_id": flow_id, "node_key": node_key, "field": PUSH_FIELD,
                    "reason": "legacy_merge_target_conflict"})
        changed = repository.put(flow_id, node_key, MERGE_TARGET_FIELD, ORIGIN, user_id) or changed
    changed = repository.put(flow_id, node_key, PUSH_FIELD, True, user_id) or changed
    return changed


def _write_hold(group: dict, node_key: str, value: Any, user_id: Optional[str], jobs: list) -> dict:
    """inside the Flow guard: Hold on (true) / off (false or null: the default, no row). Not the card
    settings lock — the Graph run's rules (``hold.require_settable``): any card that takes settings
    (``fields.takes_hold``), also one open / in review.
    ``jobs``: the release's post-commit jobs, run by the caller after the guard."""
    flow_id = group["group_id"]
    if value is not None and not isinstance(value, bool):
        raise flow_access.GraphApiError(422, "invalid_request", {"errors": [
            {"field": "value", "reason": "not_a_boolean"}]}, message="The value does not fit this setting.")
    on = value is True
    hold.require_settable(flow_id, node_key, on)
    node = _card(flow_id, node_key)
    if not fields.takes_hold(node.get("node_type")):
        raise _not_a_setting(fields.card_kind(node.get("node_type"), node.get("doc_type")))
    before = repository.values(flow_id, node_key).get(fields.HOLD.name) is True
    if on:
        repository.put(flow_id, node_key, fields.HOLD.name, True, user_id)
    else:
        repository.remove(flow_id, node_key, fields.HOLD.name)
    if on != before:
        hold.changed(flow_id, group.get("project_id"), node_key, on, user_id)
        from flowgate.flow.graph.run import run_state as engine
        run = None if on else engine.active_run(flow_id)
        if run:  # A release settles the run (``discard.change``), so a running run opens the card at once
            from flowgate.flow.graph.run.execution import settle
            started: list = []      # the openings' AI / command starts, kept only when the settlement went through
            try:
                settle.settle_run(engine.load_context(run, group.get("project_id"), user_id, started))
            except engine.GraphApiError:
                raise
            except Exception:  # noqa: BLE001 — the release stands; the next settlement opens the card
                _log.warning("hold release could not settle run %s", run["run_id"], exc_info=True)
            else:
                jobs.extend(started)
    return _payload(flow_id, node, repository.values(flow_id, node_key), user_id, group.get("project_id"))


def _assigned(flow_id: str, node: dict) -> Optional[tuple]:
    """``(attempt_id, plan)`` when the node's active attempt in the Flow's active run is an
    assigned one (L-2 §2.13), else None (the feature off, a pre-feature attempt, no run, not a role card)."""
    from flowgate.flow.card.settings.stages import assignment as sa  # noqa: PLC0415

    if not node.get("node_key") or not sa.role_card(node) or not sa.enabled():
        return None
    run_row = run_reads.active_run(flow_id)
    attempt_id = run_reads.active_attempt_id(run_row["run_id"], node["node_key"]) if run_row else None
    plan = sa.stage_plan(attempt_id) if attempt_id else None
    return (attempt_id, plan) if plan else None


def uses_ai(flow_id: str, node: dict) -> bool:
    """(L-1, T): the registered ``USES_AI`` handler stays this function; with the stage
    assignment feature on, the judgement is ``resolve.card_execution_is_ai`` of the node's active attempt (its result
    assignment first, else the execution role); with it off, the function below as before."""
    from flowgate.flow.card.settings.stages import assignment as sa  # noqa: PLC0415

    if sa.enabled() and sa.role_card(node) and node.get("node_key"):
        from flowgate.ai.roles import resolve  # noqa: PLC0415

        run_row = run_reads.active_run(flow_id)
        attempt_id = run_reads.active_attempt_id(run_row["run_id"], node["node_key"]) if run_row else None
        return resolve.card_execution_is_ai(flow_id, node, attempt_id)
    return legacy_uses_ai(flow_id, node)


def legacy_uses_ai(flow_id: str, node: dict) -> bool:
    """B7: Designer cards have no explicit assignee. Runnable cards use their run AI,
    then the invoke service's project default. An explicit human assignment is never overridden;
    requirement delegation, gates and cards without a run plan retain their own contracts."""
    assignment = node.get("assignee_kind")
    if assignment is not None:
        return assignment == "ai"
    if not repository.available():
        return False
    kind = fields.card_kind(node.get("node_type"), node.get("doc_type"))
    return kind in (fields.RUN, fields.TEST)


def run_settings(flow_id: str, node: dict) -> dict:
    """What a node's AI start takes from its card (``node``: the run's node row)."""
    if not repository.available() or not node.get("node_key"):
        return {}
    kind = fields.card_kind(node.get("node_type"), node.get("doc_type"))
    return fields.run_plan(kind, repository.values(flow_id, node["node_key"]), node.get("node_type"),
                           node.get("doc_type"), run_defaults.for_flow(flow_id))


def result_type(flow_id: str, node: dict) -> Optional[str]:
    """The type an AI node's result is when its card changes it (instruction omitted), else None.

    Only an AI node reads its card at dispatch, so only an AI node's result type follows the card.
    The card cannot change while the node is open (locked), so this is the type its AI was told.
    a node row that carries its node run's stage as ``run_stage`` None (the result binder,
    the source tools) is an AI card run opened before migration 148 — its AI was told the one-stage type of that
    time (``fields.result_doc_type`` ``one_stage``), so that type stays its result's.
    """
    try:
        assigned = _assigned(flow_id, node)
    except Exception:  # noqa: BLE001 — L-2 §2.14: the binder binds nothing and warns (never a guessed type)
        _log.warning("stage plan not read flow=%s node=%s", flow_id, node.get("node_key"), exc_info=True)
        return UNREADABLE_RESULT_TYPE
    if assigned is not None:
        return assigned[1]["result_type"]                   # the attempt's plan, whoever writes it
    if not uses_ai(flow_id, node) or not repository.available() or not node.get("node_key"):
        return None
    one_stage = "run_stage" in node and node.get("run_stage") is None
    return fields.result_doc_type(node.get("node_type"), node.get("doc_type"),
                                  repository.values(flow_id, node["node_key"]), one_stage=one_stage)


def instruction_document(flow_id: str, node: dict) -> dict:
    """``{doc_type, doc_id, written}`` of an AI card's instruction when the card runs an instruction stage
    (``node``: the run's node row), else ``{}``: its instruction type, its instruction line's live document
    (None when the line has none) and whether that document has a body. An assigned attempt's
    plan names the type (TEST: TS), whoever writes it."""
    assigned = _assigned(flow_id, node)
    if assigned is not None:
        doc_type = assigned[1].get("instruction_type")
    elif not uses_ai(flow_id, node) or not repository.available() or not node.get("node_key"):
        return {}
    else:
        doc_type = fields.instruction_stage(node.get("node_type"), node.get("doc_type"),
                                            repository.values(flow_id, node["node_key"]))
    if not doc_type:
        return {}
    line = card_lines.line_document(flow_id, node["node_key"], card_slots.preparation_slot(node.get("node_type"), node.get("doc_type")), node.get("node_type"),
                                    node.get("doc_type")) or {}
    doc = line.get("document")
    test_card = fields.card_kind(node.get("node_type"), node.get("doc_type")) == fields.TEST
    if doc and doc["doc_id"] in run_reads.invalidated_documents(flow_id, node["node_key"]):
        # what an invalidated attempt of the node wrote is not this attempt's instruction: the line counts
        # as having none, so the instruction AI writes a new one (never into the old attempt's document).
        # A TEST card's scenario line is the card's own document, edited across attempts as its report
        # line is (``result_slot_binding``): the new attempt's AI rewrites that line's document (never written
        # here). Without it the job had no target and handed the AI the Flow's root (the requirement) to write.
        if not test_card:
            return {"doc_type": doc_type, "doc_id": None, "written": False}
        return {"doc_type": doc_type, "doc_id": doc["doc_id"], "written": False}
    written = bool(doc and doc.get("doc_review_status") != "rejected" and card_lines.has_body(doc))
    if written and test_card:
        # A TEST card's scenario is written only with a case (``assignment.scenario_has_cases``), here as in the
        # opening (``assignment.instruction_line_document``): a description put in from outside has the card's AI write
        # the cases -- it never goes straight to the scenario review as a person's document.
        from flowgate.flow.card.settings.stages import assignment as stage_assignment  # noqa: PLC0415 — it imports this module
        written = stage_assignment.scenario_has_cases(doc)
    return {"doc_type": doc_type, "doc_id": doc["doc_id"] if doc else None, "written": written}


def required_instruction(flow_id: str, node: dict) -> Optional[str]:
    """(T-3, the discussion seq 9 T-3 "required outputs"): the instruction type the card's completion requires
    approved — the card uses an instruction — whoever writes it, else None. An assigned attempt: its plan names it (a test
    card's TS only in its two-stage run). No assigned attempt: the card's stored instruction use — a run
    card's instruction stage type (``fields.instruction_stage``: none when omitted), a test card's TS only with
    ``scenario_pre_approval`` (``card_slots.scenario_stage``). A card with no instruction (requirement,
    gate) has none."""
    if not node.get("node_key") or node.get("node_type") == "gate":
        return None
    assigned = _assigned(flow_id, node)
    if assigned is not None:
        return assigned[1].get("instruction_type") or None
    stored = repository.values(flow_id, node["node_key"]) if repository.available() else {}
    stored = stored if isinstance(stored, dict) else {}
    if fields.card_kind(node.get("node_type"), node.get("doc_type")) == fields.TEST:
        return None                         # the scenario is the result of its own cycle (``test_cycle``)
    return fields.instruction_stage(node.get("node_type"), node.get("doc_type"), stored)


def token_step_type(token_rec: dict) -> Optional[str]:
    """The type the holder of a node's token writes when the node's card changes it, else None.

    Only a token the server mapped to a node (the node's dispatch token, the tokens its AI start and that
    start's retries minted) counts, and only while the node is open in its Flow's active run: the card is
    locked then, so this is the type the dispatch told the AI and the result binder binds (``result_type``)
    — or, while the node is in its instruction stage, the instruction type that stage writes.
    when the card changes nothing it is the node's own type (``graph_model.run_doc_type``,
    the result binder's fallback), so the token is never judged by its ``doc_ref`` (the Flow's root R / B).
    """
    if not repository.available():
        return None
    found = run_reads.open_node_of_token(token_rec)
    if not found:
        return None
    flow_id, node = found
    assigned = _assigned(flow_id, node)
    if assigned is not None:                                 # the attempt's plan (L-2)
        plan = assigned[1]
        if node.get("run_stage") == fields.INSTRUCTION_STAGE and plan.get("instruction_type"):
            return plan["instruction_type"]
        return plan["result_type"]
    if node.get("run_stage") == fields.INSTRUCTION_STAGE and uses_ai(flow_id, node):
        written = fields.instruction_stage(node.get("node_type"), node.get("doc_type"),
                                           repository.values(flow_id, node["node_key"]))
        if written:
            return written
    return result_type(flow_id, node) or run_reads.run_doc_type(node.get("node_type"), node.get("doc_type"))
