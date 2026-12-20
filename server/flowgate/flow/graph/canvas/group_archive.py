"""Group archive/restore (tree ⋯ → Group archive): the Group's mark and, Flow by Flow, the Flow archive.

Who may: a person (user JWT, checked by the route) with ``project.document.update`` on the project -- the permission of
the Flow archive and restore -- else 403 ``project_access_denied``; each Flow is checked again in its Flow guard.

Archive -- all or nothing. Every Flow of the Group that is not archived on its own is archived through the Flow
archive (``flow_archive.archive_member``: its work pinned by the Git archive preserve and its folder emptied; a Flow
without Git integration or without a live worktree changes only its mark). A Flow becomes a member (the Group's record
lists it) in the same transaction that marks it, so the record never misses a Flow this archive changed.

- a Flow with work in progress (``archive_eligibility``) or with an archive or restore under way refuses the whole
  Group before anything changes: 409 ``group_archive_blocked``, ``details.flows`` names each such Flow and its reason;
- the Group's mark is written in one transaction with the Group's Flows listed again after it: a Flow that came into
  the Group meanwhile is archived the same way first (409 ``group_archive_changed`` after ``_ROUNDS`` rounds);
- a Flow whose archive is refused or left waiting stops the Group archive: the Group is not archived, every member is
  taken back (below) and the Flow's error is answered with ``details.flows`` (each Flow's ``outcome``) and
  ``details.rollback_complete``.

Rollback (``rolling_back``): each member goes back through ``flow_archive.take_back`` and leaves the record only once it
is not archived. A member whose job still runs stays in the record and goes back when the job ends in the Runner (an
archive job's transition is marked ``undo``: its restore job is queued there; ``member_settled`` updates the record). A
member refused (e.g. ``restore_conflict``) stays in the record too: the next Group archive or restore request completes
the rollback first (409 ``group_rollback_incomplete`` while it cannot); an archive request then archives the Group.

Restore: only the members are restored, through the Flow restore; a Flow archived on its own before the Group archive
stays archived. A member leaves the record only once its restore succeeded. A refused one keeps the Group archived with
the members still to restore (``archived``, 409 ``group_restore_incomplete``); a new request goes on with them. Restores
left waiting keep it ``restoring`` (409 ``group_restore_pending``): once the Runner restored the last member, the
Group's mark is cleared with the record; a failed one makes it ``archived`` again.

The Group's record (``system_settings`` ``module.archive.<project_id>:<module>``: ``state``, ``flows``, ``owner``,
``instance``, ``beat``) also serializes the Group's archive and restore. ``owner`` / ``instance`` are the request holding
it (a random token, the server instance it runs in); none when it is left to the members' jobs or to a new request. It
is changed only by compare-and-swap after reading ``owner``: a request whose record was taken over stops at its next
write (``_Lost``) and, since a member's mark is written with the record, marks no Flow afterwards. A record held by a
running request (in this process: ``_live``; in another: its server instance is alive) refuses another request with
409 ``group_archive_in_progress``; one whose request stopped (its instance dead, or this process and no longer running)
is taken over by the next request, which goes on with its members (an archive forward, a rollback back).

A Group archived before this change changed only its own mark. The folder cleanup of one of its Flows
(``archived_flow_folders``) first makes the Flow a member (``adopt``), so the Group restore brings back what the
cleanup pins.
"""
from __future__ import annotations

import json
import logging
import secrets
import threading
import time
from typing import Callable, Optional

from flowgate.account.identity.rbac.permission import has_permission
from flowgate.account.settings.repository import system_settings as db_settings
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.workspace.project.repository import groups, module_archive as db_modules
from flowgate.flow.graph.canvas import canvas_events, flow_archive
from flowgate.flow.graph.engine.errors import GraphApiError

_log = logging.getLogger(__name__)

ARCHIVING = "archiving"
ARCHIVED = "archived"
RESTORING = "restoring"
ROLLING_BACK = "rolling_back"
_STATES = (ARCHIVING, ARCHIVED, RESTORING, ROLLING_BACK)
WRITE_PERMISSION = "project.document.update"
LEASE_SEC = 900
_ROUNDS = 3
_PREFIX = "module.archive."
_STATUS = {db_modules.NOT_FOUND: 404}
_BACK = ("restored", "not_archived", "gone")

_live: set[str] = set()
_live_guard = threading.Lock()


class Refused(Exception):
    def __init__(self, status: int, code: str, message: str, details: Optional[dict] = None):
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}


class _Lost(Refused):
    """The request's record was taken over: it changes nothing more."""


def _mark_refused(code: str, module: str) -> Refused:
    return Refused(_STATUS.get(code, 409), code, f"Module '{module}': {code}")


def _authorize(user_id: str, group: dict, _required: str) -> None:
    """The Flow archive's permission, judged again for each Flow in its Flow guard."""
    if not user_id or not has_permission(user_id, group.get("project_id") or "", WRITE_PERMISSION):
        raise GraphApiError(403, "flow_access_denied", {"flow_id": group["group_id"], "required": "write"})


# ── the Group's record ───────────────────────────────────────────────────────

def _key(project_id: str, module: str) -> str:
    return f"{_PREFIX}{project_id}:{module}"


def _dump(record: dict) -> str:
    return json.dumps(record, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _load(project_id: str, module: str) -> tuple[Optional[str], Optional[dict]]:
    """(stored value, record); the record is None when there is none or it cannot be read."""
    raw = db_settings.get_value(_key(project_id, module))
    if not raw:
        return None, None
    try:
        record = json.loads(raw)
    except (TypeError, ValueError):
        return raw, None
    if not isinstance(record, dict) or record.get("state") not in _STATES:
        return raw, None
    return raw, record


def _stale(record: dict) -> bool:
    try:
        return time.time() - float(record.get("beat") or 0) > LEASE_SEC
    except (TypeError, ValueError):
        return True


def _instance() -> Optional[str]:
    from flowgate.infra.git.locks import instance_registry
    try:
        return instance_registry.current_instance_id()
    except Exception:  # noqa: BLE001 -- no instance: the beat decides
        return None


def _held(record: dict) -> bool:
    """A running request holds the record."""
    if record["state"] == ARCHIVED:
        return False
    if "owner" not in record:                  # a record of before ``owner``: its beat decides
        return not _stale(record)
    owner = record.get("owner")
    if not owner:
        return False                           # left to its members' jobs or to a new request
    with _live_guard:
        if owner in _live:
            return True
    instance = record.get("instance")
    if not instance:
        return not _stale(record)
    if instance == _instance():
        return False                           # this process, and that request is over
    from flowgate.infra.git.locks import instance_registry
    try:
        return instance_registry.instance_state(instance) == instance_registry.ALIVE
    except Exception:  # noqa: BLE001 -- unknown: never taken over
        return True


def _busy(module: str, record: Optional[dict]) -> Refused:
    return Refused(409, "group_archive_in_progress", f"Module '{module}' is being archived or restored",
                   {"state": (record or {}).get("state"), "since": (record or {}).get("since")})


def _write(project_id: str, module: str, raw: Optional[str], record: dict, actor: Optional[str]) -> Optional[str]:
    """Compare-and-swap of the record: the new stored value, or None when ``raw`` is no longer what is stored."""
    key = _key(project_id, module)
    value = _dump(record)
    if raw is None:
        done = db_settings.insert_if_absent(key, value, value_type="json",
                                            description="FlowGate Group archive members", updated_by=actor)
    else:
        done = db_settings.replace_if(key, raw, value, updated_by=actor)
    return value if done else None


def _without(record: dict, flow_id: str) -> list:
    return [member for member in record.get("flows") or [] if member != flow_id]


class _Claim:
    """The Group's record this request holds (``owner``). Every change reads the stored record again, checks it is
    still this request's, and swaps it."""

    def __init__(self, project_id: str, module: str, owner: str, record: dict, actor: Optional[str]):
        self.project_id, self.module, self.owner, self.record, self.actor = project_id, module, owner, record, actor

    def _mine(self) -> tuple[str, dict]:
        raw, record = _load(self.project_id, self.module)
        if raw is None or record is None or record.get("owner") != self.owner:
            raise _Lost(409, "group_archive_in_progress", f"Module '{self.module}' was taken over by another request",
                        {"state": (record or {}).get("state")})
        return raw, record

    def members(self) -> list[str]:
        return list(self._mine()[1].get("flows") or [])

    def update(self, change: Callable[[dict], dict]) -> None:
        for _attempt in range(5):
            raw, record = self._mine()
            new = dict(change(dict(record)), beat=time.time())
            if _write(self.project_id, self.module, raw, new, self.actor) is not None:
                self.record = new
                return
        raise _busy(self.module, self.record)

    def set(self, **fields) -> None:
        self.update(lambda record: dict(record, **fields))

    def add(self, flow_id: str) -> None:
        self.update(lambda record: dict(record, flows=_without(record, flow_id) + [flow_id]))

    def remove(self, flow_id: str) -> None:
        self.update(lambda record: dict(record, flows=_without(record, flow_id)))

    def let_go(self, **fields) -> None:
        """Left to the members' jobs or to a new request."""
        self.update(lambda record: dict(record, owner=None, instance=None, **fields))

    def drop(self) -> None:
        raw, _record = self._mine()
        if not db_settings.delete_if(_key(self.project_id, self.module), raw):
            raise _busy(self.module, self.record)

    def close(self) -> None:
        with _live_guard:
            _live.discard(self.owner)


def _claim(project_id: str, module: str, kind: str, actor: Optional[str]) -> _Claim:
    """Claim the Group's record for an archive (``archiving``) or a restore (``restoring``) request; a rollback left
    over is claimed (``rolling_back``) by either. The Group's mark is judged after the record was read: the mark and
    the record change in one transaction, so the swap below fails when either changed meanwhile."""
    raw, record = _load(project_id, module)
    if record is not None and _held(record):
        raise _busy(module, record)
    archived = db_modules.is_archived(project_id, module)
    state = (record or {}).get("state")
    members = list((record or {}).get("flows") or [])
    if not archived and state == ROLLING_BACK:
        new = ROLLING_BACK
    elif kind == ARCHIVING:
        if archived:
            raise _mark_refused(db_modules.ALREADY_ARCHIVED, module)
        new = ARCHIVING
        if state != ARCHIVING:
            members = []                       # left over for a Group not archived: its Flows are archived on their own
    else:
        if not archived:
            raise _mark_refused(db_modules.NOT_ARCHIVED, module)
        new = RESTORING
        if state not in (ARCHIVED, RESTORING):
            members = []
    owner = secrets.token_hex(16)
    fresh = {"project_id": project_id, "module": module, "state": new, "flows": members, "owner": owner,
             "instance": _instance(), "actor": actor, "since": now_iso(), "beat": time.time()}
    with _live_guard:
        _live.add(owner)
    if _write(project_id, module, raw, fresh, actor) is None:
        with _live_guard:
            _live.discard(owner)
        raise _busy(module, _load(project_id, module)[1])
    return _Claim(project_id, module, owner, fresh, actor)


def archived_groups(project_id: str) -> set[str]:
    return db_modules.archived_names(project_id)


def adopt(flow: dict, actor: str) -> Optional[str]:
    """In the Flow guard: a Flow archived only through its Group's mark (a Group archived before the Group archive
    cleaned up its Flows) becomes a member -- its own mark and the Group's member list -- so the Group restore brings
    back what its folder cleanup pins. Returns why it cannot (``not_archived``, ``group_archive_in_progress``).

    The record is written first and the Group's mark judged after it: a Group restore claims the record before it
    clears the mark and drops the record with it, so either that swap fails on this record or the mark is gone."""
    project_id, module, flow_id = flow.get("project_id") or "", flow.get("module") or "", flow["group_id"]
    if not module:
        return "not_archived"
    raw, record = _load(project_id, module)
    if record is not None and (record["state"] != ARCHIVED or _held(record)):
        return "group_archive_in_progress"
    members = [member for member in (record or {}).get("flows") or [] if member != flow_id] + [flow_id]
    adopted = {"project_id": project_id, "module": module, "state": ARCHIVED, "flows": members, "owner": None,
               "instance": None, "actor": (record or {}).get("actor") or actor,
               "since": (record or {}).get("since") or now_iso(), "beat": time.time()}
    written = _write(project_id, module, raw, adopted, actor)
    if written is None:
        return "group_archive_in_progress"
    if not db_modules.is_archived(project_id, module):
        key = _key(project_id, module)
        if raw is None:
            db_settings.delete_if(key, written)
        else:
            db_settings.replace_if(key, written, raw, updated_by=actor)
        return "not_archived"
    if groups.set_archive(flow_id, True, actor):
        flow_archive._publish(flow, True, actor)
    return None


# ── members that went back meanwhile ─────────────────────────────────────────

def _member_outcome(flow_id: str) -> str:
    flow = groups.get_by_id(flow_id)
    if flow is None or flow.get("deleted_at") is not None:
        return "gone"
    return flow_archive.member_state(flow_id)


def _reconcile(project_id: str, module: str) -> bool:
    """A ``rolling_back`` / ``restoring`` record no request holds, judged on its members' stored state: those that went
    back leave it; once none is left it goes (a ``restoring`` one with the Group's mark, in one transaction). A
    ``restoring`` one whose members left are no longer waiting becomes ``archived`` (a new Group restore goes on with
    them). True when the record is gone."""
    raw, record = _load(project_id, module)
    if record is None:
        return raw is None
    if record["state"] not in (ROLLING_BACK, RESTORING) or _held(record):
        return False
    key = _key(project_id, module)
    members = list(record.get("flows") or [])
    states = {flow_id: _member_outcome(flow_id) for flow_id in members}
    left = [flow_id for flow_id in members if states[flow_id] not in _BACK]
    if record["state"] == ROLLING_BACK:
        if not left:
            return db_settings.delete_if(key, raw)
        if left != members:
            db_settings.replace_if(key, raw, _dump(dict(record, flows=left, beat=time.time())))
        return False
    actor = record.get("actor")
    if not left:
        with get_store().transaction():
            if not db_settings.delete_if(key, raw):
                return False
            db_modules.set_archive(project_id, module, False, actor)
        _publish(project_id, module, False, actor)
        return True
    state = RESTORING if any(states[flow_id] == "restore_pending" for flow_id in left) else ARCHIVED
    if left != members or state != RESTORING:
        db_settings.replace_if(key, raw, _dump(dict(record, state=state, flows=left, beat=time.time())))
    return False


def member_settled(flow_id: str) -> None:
    """``flow_archive``: an archive or restore job of the Flow ended (in the Runner or in a request)."""
    flow = groups.get_by_id(flow_id)
    if flow is None or not flow.get("module"):
        return
    project_id, module = flow.get("project_id") or "", flow["module"]
    _raw, record = _load(project_id, module)
    if record is not None and flow_id in (record.get("flows") or []):
        _reconcile(project_id, module)


# ── archive ──────────────────────────────────────────────────────────────────

def _entry(flow: dict, outcome: str, reason: Optional[str] = None) -> dict:
    entry = {"flow_id": flow["group_id"], "title": flow.get("title"), "outcome": outcome}
    if reason is not None:
        entry["reason"] = reason
    return entry


def _blockers(flows: list[dict], members: list[str]) -> list[dict]:
    """The Flows that refuse the Group archive (work in progress, an archive or restore under way)."""
    blocked = []
    for flow in flows:
        flow_id = flow["group_id"]
        if flow_id in members:
            continue
        flow_archive._settle_quietly(flow_id)
        marker = flow_archive._transition(flow_id)
        if marker is not None and not flow_archive._is_cleanup(marker):
            blocked.append(_entry(flow, "blocked", "archive_in_progress"))
        elif not groups.is_archived(flow_id):
            eligibility = flow_archive.archive_eligibility(flow_id)
            if not eligibility["eligible"]:
                blocked.append(_entry(flow, "blocked", eligibility["reason"]))
    return blocked


def _roll_back(claim: _Claim, reasons: Optional[dict] = None) -> tuple[list[dict], bool]:
    """Take back every member, last first; one that went back leaves the record. The record is dropped once none is
    left, else let go with the rest (``rolling_back``). (each member's outcome, whether the rollback is complete)"""
    reasons = reasons or {}
    entries = []
    for flow_id in reversed(claim.members()):
        flow = groups.get_by_id(flow_id)
        if flow is None or flow.get("deleted_at") is not None:
            outcome, reason = "gone", None
        else:
            try:
                outcome, reason = flow_archive.take_back(flow_id, claim.actor, _authorize)
            except GraphApiError as exc:
                outcome, reason = flow_archive.member_state(flow_id), exc.code
            except Exception:  # noqa: BLE001 -- the other members are taken back all the same; this one stays
                _log.warning("group archive: %s could not be taken back", flow_id, exc_info=True)
                outcome, reason = flow_archive.member_state(flow_id), "internal_error"
        entries.append(_entry(flow or {"group_id": flow_id}, outcome, reason or reasons.get(flow_id)))
        if outcome in _BACK:
            claim.remove(flow_id)
    if not claim.members():
        claim.drop()
        return entries, True
    claim.let_go(state=ROLLING_BACK)
    return entries, _reconcile(claim.project_id, claim.module)


def _stop(claim: _Claim, stopped: Optional[str], code: Optional[str]) -> tuple[list[dict], bool]:
    """The Group archive stopped: the Group is not archived and every member is taken back."""
    claim.set(state=ROLLING_BACK)
    entries, complete = _roll_back(claim, {stopped: code} if stopped else None)
    if stopped and stopped not in {entry["flow_id"] for entry in entries}:
        flow = groups.get_by_id(stopped) or {"group_id": stopped}
        entries.insert(0, _entry(flow, flow_archive.member_state(stopped), code))
    return entries, complete


def _archive_one(claim: _Claim, flow: dict) -> dict:
    flow_id = flow["group_id"]
    def join() -> None:                        # written in the transaction that marks the Flow
        claim.add(flow_id)

    try:
        if flow_id in claim.members():        # a member of the request taken over
            flow_archive.resume_member(flow_id, claim.actor, _authorize, join)
            return _entry(flow, "archived")
        joined = flow_archive.archive_member(flow_id, claim.actor, _authorize, join)
    except GraphApiError as exc:
        raise Refused(exc.status, exc.code, f"Module '{claim.module}' was not archived: a Flow was not archived",
                      {"flow_id": flow_id}) from exc
    return _entry(flow, "archived" if joined else "separate")


class _Changed(Exception):
    """A Flow came into the Group while it was archived."""


def _seal(claim: _Claim, seen: set[str]) -> bool:
    """The Group's mark and its members in one transaction, the Group's Flows listed again after the mark is written.
    False (nothing written) when a Flow came into the Group meanwhile."""
    try:
        with get_store().transaction():
            code = db_modules.set_archive(claim.project_id, claim.module, True, claim.actor)
            if code is not None:
                raise _mark_refused(code, claim.module)
            if any(flow["group_id"] not in seen for flow in groups.list_groups(claim.project_id, claim.module)):
                raise _Changed()
            if claim.members():
                claim.let_go(state=ARCHIVED)
            else:
                claim.drop()
    except _Changed:
        return False
    return True


def _archive(claim: _Claim) -> dict:
    project_id, module = claim.project_id, claim.module
    seen: set[str] = set()
    results: list[dict] = []
    try:
        for _round in range(_ROUNDS):
            flows = [flow for flow in groups.list_groups(project_id, module) if flow["group_id"] not in seen]
            blocked = _blockers(flows, claim.members())
            if blocked:
                raise Refused(409, "group_archive_blocked", f"Module '{module}' has Flows that cannot be archived",
                              {"flows": blocked})
            for flow in flows:
                seen.add(flow["group_id"])
                results.append(_archive_one(claim, flow))
            if _seal(claim, seen):
                break
        else:
            raise Refused(409, "group_archive_changed", f"Module '{module}' kept changing while it was archived")
    except _Lost:
        raise
    except Refused as exc:
        entries, complete = _stop(claim, exc.details.get("flow_id"), exc.code)
        exc.details["flows"] = list(exc.details.get("flows") or []) + entries
        exc.details["rollback_complete"] = complete
        raise
    except BaseException:
        try:
            _stop(claim, None, None)
        except Exception:  # noqa: BLE001 -- the record stays rolling_back: the next request takes it back
            _log.warning("group archive of %s:%s could not be taken back", project_id, module, exc_info=True)
        raise
    _publish(project_id, module, True, claim.actor)
    return {"row": db_modules.get(project_id, module), "flows": results}


# ── restore ──────────────────────────────────────────────────────────────────

def _restore_one(flow: dict, actor: Optional[str]) -> dict:
    flow_id = flow["group_id"]
    try:
        flow_archive.restore_member(flow_id, actor, _authorize)
    except GraphApiError as exc:
        return _entry(flow, flow_archive.member_state(flow_id), exc.code)
    state = flow_archive.member_state(flow_id)
    return _entry(flow, "restored" if state == "not_archived" else state)


def _restore(claim: _Claim) -> dict:
    project_id, module, actor = claim.project_id, claim.module, claim.actor
    results: list[dict] = []
    try:
        for flow_id in claim.members():
            flow = groups.get_by_id(flow_id)
            if flow is None or flow.get("deleted_at") is not None:
                entry = {"flow_id": flow_id, "title": (flow or {}).get("title"), "outcome": "gone"}
            else:
                entry = _restore_one(flow, actor)
            results.append(entry)
            if entry["outcome"] in _BACK:
                claim.remove(flow_id)
        left = claim.members()
        if not left:
            with get_store().transaction():
                code = db_modules.set_archive(project_id, module, False, actor)
                if code is not None:
                    raise _mark_refused(code, module)
                claim.drop()
            _publish(project_id, module, False, actor)
            return {"row": db_modules.get(project_id, module), "flows": results}
        waiting = [flow_id for flow_id in left if flow_archive.member_state(flow_id) == "restore_pending"]
        claim.let_go(state=RESTORING if waiting else ARCHIVED)
    except _Lost:
        raise
    except BaseException:
        try:
            claim.let_go(state=ARCHIVED)
        except Exception:  # noqa: BLE001 -- a stopped restore's record is taken over by the next request
            _log.warning("group restore of %s:%s left its record restoring", project_id, module, exc_info=True)
        raise
    if len(waiting) < len(left):
        raise Refused(409, "group_restore_incomplete", f"Module '{module}' has Flows that were not restored",
                      {"flows": results})
    if _reconcile(project_id, module):       # the Runner restored them meanwhile
        return {"row": db_modules.get(project_id, module),
                "flows": [dict(entry, outcome="restored") if entry["outcome"] == "restore_pending" else entry
                          for entry in results]}
    raise Refused(409, "group_restore_pending", f"Module '{module}' is restored once its Flows' restores end",
                  {"queued": True, "flows": results})


# ── entry point ──────────────────────────────────────────────────────────────

def _publish(project_id: str, module: str, archived: bool, actor: Optional[str]) -> None:
    try:
        canvas_events.publish_module_archive_changed(project_id=project_id, module=module, archived=archived,
                                                     actor_user_id=actor)
    except Exception:  # noqa: BLE001 -- best-effort refresh signal; the stored state is the source of truth
        pass


def change(project_id: str, module: str, archived: bool, actor: Optional[str]) -> dict:
    """Archive (``archived``) or restore the Group. ``{"row": project_modules row, "flows": each Flow's outcome}``;
    raises ``Refused``."""
    if not actor or not has_permission(actor, project_id, WRITE_PERMISSION):
        raise Refused(403, "project_access_denied", f"Changing module '{module}' needs {WRITE_PERMISSION}",
                      {"project_id": project_id, "required": "write"})
    if not db_modules.exists(project_id, module):
        raise _mark_refused(db_modules.NOT_FOUND, module)
    claim = _claim(project_id, module, ARCHIVING if archived else RESTORING, actor)
    try:
        if claim.record["state"] == ROLLING_BACK:
            flows, complete = _roll_back(claim)
            if not complete:
                raise Refused(409, "group_rollback_incomplete",
                              f"Module '{module}' has Flows of a stopped archive that did not go back yet",
                              {"flows": flows, "rollback_complete": False})
            if not archived:
                return {"row": db_modules.get(project_id, module), "flows": flows}
            claim.close()
            claim = _claim(project_id, module, ARCHIVING, actor)
        return _archive(claim) if archived else _restore(claim)
    finally:
        claim.close()
