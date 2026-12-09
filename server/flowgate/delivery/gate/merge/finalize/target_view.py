"""Check card merge target candidates: the cached candidate list, its background computation and the view
of a card's settings response.

Split out of ``target.py``. ``target`` re-exports these names lazily (module ``__getattr__``), so importing them
from ``flowgate.delivery.gate.merge.finalize.target`` keeps working without an import cycle.
"""
from __future__ import annotations

import contextvars
import logging
import threading
import time
from typing import Optional

from flowgate.infra.git.credentials import GitServiceError

from flowgate.delivery.gate.merge.finalize.target import (
    CHECK_GIT_UNAVAILABLE, CHECK_OPTIONS_TIMEOUT, CHECK_OPTIONS_UNAVAILABLE, CHECK_STATUS_EMPTY,
    CHECK_STATUS_FAILED, CHECK_STATUS_GIT_UNAVAILABLE, CHECK_STATUS_OK, CHECK_STATUS_TIMEOUT,
    CHECK_TARGET_BUDGET_SEC, CHECK_TARGET_CACHE_SEC, CHECK_TARGET_COMPUTE_SEC, CHECK_TARGET_REFRESH_SEC,
    CHECK_TARGET_TIMEOUT_CACHE_SEC, CHECK_TARGET_UNFIT, _attempts_memo, _target_error,
)
from flowgate.delivery.gate.merge.finalize.target_trace import (
    CHECK_TRACE_SLOWEST, _CheckTrace, _check_trace, _ms, _trace_error, _trace_stage, _traced_name,
    _traced_read,
)
from flowgate.delivery.gate.merge.finalize.target_plan import _preview_warnings
from flowgate.delivery.gate.merge.finalize.target_check import (
    CheckTargetBasis, _judge_local_target, _plain_branch_name, _slot_error, check_target_basis,
    judge_check_target,
)

# The logger of ``target.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.finalize.target")


# The candidate cache: (project, group) -> snapshot, at most CHECK_TARGET_CACHE_SEC old. Concurrent misses of one key
# share one computation; ``invalidate_check_targets`` moves the epoch, so a computation that began before it is
# neither cached nor joined afterwards. Timeout views are kept CHECK_TARGET_TIMEOUT_CACHE_SEC (with no partial
# candidates or basis), checked before any new basis probe; they never serve as a save/confirm judgement.
# an ok / empty snapshot older than CHECK_TARGET_REFRESH_SEC or marked ``stale`` by an
# invalidation is still served, and the read that serves it starts (or leaves running) one background recomputation.
# a miss is computed on a background thread (``_run_check_flight``) under its own
# CHECK_TARGET_COMPUTE_SEC budget; the request that started it and the requests joining it each wait at most their own
# CHECK_TARGET_BUDGET_SEC. A newer computation of the same key cancels the older ones (their results could no longer
# be cached), so one key keeps at most one computation spending Git time.
_check_cache: dict[tuple, dict] = {}
_check_inflight: dict[tuple, "_CheckFlight"] = {}
_check_running: set = set()                       # flights whose thread has not ended yet
_check_lock = threading.Lock()
_check_epoch = 0


class _CheckFlight:
    def __init__(self, budget=None, budget_sec: float = 0.0) -> None:
        self.done = threading.Event()             # ``result`` is set
        self.finished = threading.Event()         # the thread ended (its log line, if any, written)
        self.result: Optional[dict] = None
        self.late = False                         # a waiter gave up first: the result is kept for the next read
        self.budget = budget                      # the computation's own GitBudget (``cancel`` ends it)
        self.budget_sec = budget_sec
        self.revalidate = False                   # started by a read that served a stale list: nobody waits for it

    def cancel(self) -> None:
        if self.budget is not None:
            self.budget.cancel()


def invalidate_check_targets(project_id: Optional[str] = None, group_id: Optional[str] = None) -> None:
    """Mark the cached check card candidates of one group, of a whole project (``group_id`` None) or of all stale.

    Called when a card's target, a work base or a project's Git settings change, and by every server path that
    changes refs, the internal slot ledger, a merge attempt or a target workspace ('s run paths).
    a stale list is still served (the card opens at once, right after a merge too) and
    the read serving it recomputes it in the background; a computation that began before this call is never cached.
    A timeout snapshot is dropped. A list whose basis changed (work base, base branch, own branch) is never served:
    the cache key's fingerprint no longer matches."""
    global _check_epoch
    with _check_lock:
        _check_epoch += 1
        for key in list(_check_cache):
            if (project_id is None or key[0] == project_id) and (group_id is None or key[1] == group_id):
                if _check_cache[key].get("status") in (CHECK_STATUS_OK, CHECK_STATUS_EMPTY):
                    _check_cache[key]["stale"] = True
                else:
                    del _check_cache[key]


def reset_check_targets() -> None:
    """Forget every cached candidate list (tests, and a caller that changed Git outside FlowGate and must not be
    served the list from before). A computation that began before this call is never cached."""
    global _check_epoch
    with _check_lock:
        _check_epoch += 1
        _check_cache.clear()


def settle_check_targets(timeout: float = 30.0) -> bool:
    """Wait until the background candidate computations running now have ended (tests, diagnostics); True when none
    of them is left running."""
    deadline = time.monotonic() + max(float(timeout), 0.0)
    with _check_lock:
        flights = list(_check_running)
    for flight in flights:
        flight.finished.wait(max(deadline - time.monotonic(), 0.0))
    with _check_lock:
        return not any(flight in _check_running for flight in flights)


def _entry(branch: Optional[str], *, checked: bool, error: Optional[str] = None,
           unmerge_supported: Optional[bool] = None, warnings: Optional[list] = None) -> dict:
    return {"branch": branch, "checked": checked, "error": error, "unmerge_supported": unmerge_supported,
            "warnings": list(warnings or [])}


def _verdict(basis: CheckTargetBasis, name: str) -> dict:
    """One name's entry; a basis failure (not ``CHECK_TARGET_UNFIT``) is raised."""
    try:
        judged = judge_check_target(basis.project_id, basis.group_id, name, basis=basis)
    except GitServiceError as exc:
        if exc.code not in CHECK_TARGET_UNFIT:
            raise
        return _entry(name, checked=True, error=exc.code, unmerge_supported=name == basis.base_branch,
                      warnings=_preview_warnings(name, basis.work_base_ref, basis.base_branch))
    return _entry(name, checked=True, unmerge_supported=judged["unmerge_supported"], warnings=judged["warnings"])


def _log_check_trace(project_id: Optional[str], group_id: str, refresh: bool, state: dict,
                     trace: _CheckTrace, *, kind: str = "lookup", budget_sec: Optional[float] = None) -> None:
    """The one line of a failed / timed-out view (never raises: diagnostics do not change the response).

    ``kind="background"`` is the line of a background computation that ended after its
    waiters had given up -- its real total time and every name judged, under its own budget (``budget_sec``)."""
    try:
        with trace.lock:
            shared = ",".join(f"{k}:{v}" for k, v in sorted(trace.shared.items())) or "-"
            inspect_calls, inspect_ms = trace.inspect_calls, trace.inspect_ms
        names = list(trace.names)
        entries = list(trace.entries)
        slowest = ",".join(f"{n}:{ms}" for ms, n in sorted(names, key=lambda x: (-x[0], x[1]))[:CHECK_TRACE_SLOWEST])
        entries_ms = ",".join(f"{n}:{ms}" for ms, n in entries)
        _log.warning(
            "check target %s %s group=%s project=%s code=%s reason=%s source=%s stage=%s error=%s "
            "failed_read=%s failed_name=%s refresh=%s total_ms=%d budget_ms=%d basis_ms=%s shared_ms=%s "
            "names=%d/%s judge_ms=%d inspect_workspace=%d/%dms extra_ms=%d slowest_ms=%s entries=%d entries_ms=%s",
            kind, state.get("status"), group_id, project_id, state.get("code"), state.get("reason"), trace.source,
            trace.stage, trace.error or "-", trace.failed_read or "-", trace.failed_name or "-", bool(refresh),
            _ms(time.monotonic() - trace.started),
            _ms(CHECK_TARGET_BUDGET_SEC if budget_sec is None else budget_sec),
            "-" if trace.basis_ms is None else trace.basis_ms, shared, len(names),
            "-" if trace.listed is None else trace.listed, sum(ms for ms, _n in names), inspect_calls,
            _ms(inspect_ms), _ms(trace.extra_ms), slowest or "-", len(entries), entries_ms or "-")
    except Exception:  # noqa: BLE001 — the trace is diagnostics only
        _log.debug("check target trace line failed for %s", group_id, exc_info=True)


def _failed_snapshot(status: str, code: str, reason: Optional[str] = None, **extra) -> dict:
    return {"status": status, "code": code, "reason": reason, "options": [], "verdicts": {}, **extra}


def _listed_verdict(basis: CheckTargetBasis, name: str, ref: tuple, slots: dict) -> dict:
    """One listed local branch's entry from the batch facts — the judgement's own Git-free steps: the ledger verdict
    of ``validate_target_branch`` (the listed name exists locally), a commit tip, then ``_judge_local_target`` with
    ``listing=True``. A tip that is no plain commit takes the single judgement."""
    sha, kind = ref
    try:
        if name in slots:
            raise _slot_error(basis, name, slots[name])
        if not _plain_branch_name(name):
            raise _target_error(422, "merge_target_invalid", "invalid target branch", name)
        if kind != "commit":
            return _verdict(basis, name)
        judged = _judge_local_target(basis, name, sha, None, None, listing=True)
    except GitServiceError as exc:
        if exc.code not in CHECK_TARGET_UNFIT:
            raise
        return _entry(name, checked=True, error=exc.code, unmerge_supported=name == basis.base_branch,
                      warnings=_preview_warnings(name, basis.work_base_ref, basis.base_branch))
    return _entry(name, checked=True, unmerge_supported=judged["unmerge_supported"], warnings=judged["warnings"])


def _spent(budget) -> bool:
    return budget.expired or time.monotonic() > budget.deadline


class _BudgetSpent(Exception):
    """The view's one CHECK_TARGET_BUDGET_SEC budget ran out after its snapshot (judging a name it did not hold)."""


def _compute_snapshot(basis: CheckTargetBasis, budget, extra: tuple = ()) -> dict:
    """The candidate list of every local branch name, the work base and ``extra`` (the stored target) under
    ``budget``, which bounds every Git call of this context.

    two facts every name shares are read once -- the slot ledger and the local branch
    names with their tips (one ``for-each-ref``) -- and each name is kept when the judgement's Git-free steps allow it
    (``_listed_verdict``): never the group's own branch, a registered worktree, a Graph attempt branch, a target
    workspace or a base slot in use. The base checkout's branch, its tracked changes and the work base history a
    target lacks (the verified scope floor: several Git reads in a row, which spent the whole budget on a slow host)
    are no longer read here; the single judgement of the name that is saved, confirmed or run still refuses them. A
    work base / stored target that is no listed local branch takes the single judgement. Nothing partial survives: a
    basis failure is ``merge_target_options_unavailable`` and a spent budget ``merge_target_options_timeout``."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.git.base.group_work import local_branch_refs

    common = {"default_branch": basis.work_base_ref, "basis": basis}
    trace = _check_trace.get()                    # diagnostics only (None outside a view)
    memo_token = None
    try:
        _trace_stage(trace, "shared_reads")
        if _spent(budget):
            return _failed_snapshot(CHECK_STATUS_TIMEOUT, CHECK_OPTIONS_TIMEOUT, **common)
        # The ledger ``branches.internal_slot_owner`` reads (registered group worktrees), read once.
        slots = {row.get("branch"): row.get("group_id")
                 for row in _traced_read("slots", _gs.db_git.list_states_of_project, basis.project_id)}
        refs = _traced_read("refs", local_branch_refs, basis.base_root)
        # the names below share one read of the open attempts (``open_merge_attempts``).
        memo_token = _attempts_memo.set({})
        verdicts: dict[str, dict] = {}
        _trace_stage(trace, "names")
        if trace is not None:
            trace.listed = len(refs)
        for name in sorted(refs):
            verdicts[name] = _traced_name(
                trace, name, lambda: _listed_verdict(basis, name, refs[name], slots), kind="listed")
            if _spent(budget):
                return _failed_snapshot(CHECK_STATUS_TIMEOUT, CHECK_OPTIONS_TIMEOUT, **common)
        _trace_stage(trace, "extra")
        for name in (basis.work_base_ref, *extra):   # a work base / stored target that is no listed local branch
            if name and name not in verdicts:
                verdicts[name] = _traced_name(trace, name, lambda: _verdict(basis, name), kind="extra")
        if _spent(budget):
            return _failed_snapshot(CHECK_STATUS_TIMEOUT, CHECK_OPTIONS_TIMEOUT, **common)
    except GitServiceError as exc:
        _trace_error(trace, exc)                  # this path logs nothing else (NR)
        if _spent(budget):
            return _failed_snapshot(CHECK_STATUS_TIMEOUT, CHECK_OPTIONS_TIMEOUT, **common)
        if exc.code == "base_checkout_branch_mismatch":
            return _failed_snapshot(CHECK_STATUS_GIT_UNAVAILABLE, exc.code, **common)
        reason = (exc.details or {}).get("reason") if exc.code == CHECK_GIT_UNAVAILABLE else exc.code
        return _failed_snapshot(CHECK_STATUS_FAILED, CHECK_OPTIONS_UNAVAILABLE, reason, **common)
    except Exception as exc:  # noqa: BLE001 — a basis read failed: no partial list
        _trace_error(trace, exc)
        _log.warning("check target candidates failed for %s", basis.group_id, exc_info=True)
        if _spent(budget):
            return _failed_snapshot(CHECK_STATUS_TIMEOUT, CHECK_OPTIONS_TIMEOUT, **common)
        return _failed_snapshot(CHECK_STATUS_FAILED, CHECK_OPTIONS_UNAVAILABLE, "probe_failed", **common)
    finally:
        if memo_token is not None:
            _attempts_memo.reset(memo_token)
    options = sorted(name for name in refs if verdicts[name]["error"] is None)
    return {"status": CHECK_STATUS_OK if options else CHECK_STATUS_EMPTY, "code": None, "reason": None,
            "options": options, "verdicts": verdicts, "default_branch": basis.work_base_ref, "basis": basis}


def _servable_hit(hit: Optional[dict], fingerprint: tuple) -> bool:
    """A cached ok / empty snapshot of the same basis, younger than CHECK_TARGET_CACHE_SEC (stale or not)."""
    return (hit is not None and hit.get("status") in (CHECK_STATUS_OK, CHECK_STATUS_EMPTY)
            and hit.get("fingerprint") == fingerprint and time.monotonic() - hit["at"] < CHECK_TARGET_CACHE_SEC)


def _revalidation_due(hit: dict) -> bool:
    """a served snapshot is recomputed in the background once an invalidation marked it
    stale or it is older than CHECK_TARGET_REFRESH_SEC."""
    return hit.get("stale") is True or time.monotonic() - hit["at"] >= CHECK_TARGET_REFRESH_SEC


def _start_check_flight(flight_key: tuple, basis: CheckTargetBasis, extra: tuple,
                        trace: Optional[_CheckTrace], refresh: bool, *, revalidate: bool = False) -> _CheckFlight:
    """Register and start the background computation of ``flight_key`` (the caller holds ``_check_lock``)."""
    from flowgate.infra.git.command import GitBudget

    seconds = CHECK_TARGET_COMPUTE_SEC
    flight = _CheckFlight(GitBudget(seconds), seconds)
    flight.revalidate = revalidate
    for other_key, other in _check_inflight.items():
        if other_key[0] == flight_key[0]:
            other.cancel()                        # an older epoch / basis of this key: never cached any more
    _check_inflight[flight_key] = flight
    _check_running.add(flight)
    # A fresh context: the request's own context variables (its DB read scope, its Git budget) never outlive the
    # request in this thread; only the trace of the request that started the computation is carried.
    thread = threading.Thread(target=contextvars.Context().run,
                              args=(_run_check_flight, flight, flight_key, basis, extra, trace, refresh),
                              name=f"check-target-{basis.group_id}", daemon=True)
    try:
        thread.start()
    except RuntimeError:                          # no thread available: this lookup fails, nothing is left waiting
        _log.warning("check target computation could not start for %s", basis.group_id, exc_info=True)
        del _check_inflight[flight_key]
        _check_running.discard(flight)
        flight.result = _failed_snapshot(CHECK_STATUS_FAILED, CHECK_OPTIONS_UNAVAILABLE, "probe_failed",
                                         default_branch=basis.work_base_ref, basis=None)
        flight.done.set()
        flight.finished.set()
    return flight


def _run_check_flight(flight: _CheckFlight, flight_key: tuple, basis: CheckTargetBasis, extra: tuple,
                      trace: Optional[_CheckTrace], refresh: bool) -> None:
    """One candidate computation on its own thread under the flight's budget. Its result goes
    to the waiters still there and, when ok / empty and no invalidation came meanwhile, into the cache, so the next
    read gets it instead of computing again. A failed one leaves the cache as it was (a stale list stays served).
    Its diagnostic line is written when every waiter had given up first (``late``), and for a background
    revalidation only when it did not list."""
    from flowgate.infra.git.command import bind_git_budget

    key, epoch, fingerprint = flight_key
    token = _check_trace.set(trace)
    snapshot: Optional[dict] = None
    late = False
    try:
        with bind_git_budget(flight.budget):
            snapshot = _compute_snapshot(basis, flight.budget, extra)
    except Exception as exc:  # noqa: BLE001
        _trace_error(trace, exc)
        _log.warning("check target snapshot failed for %s", basis.group_id, exc_info=True)
    finally:
        try:
            if snapshot is None:
                snapshot = _failed_snapshot(CHECK_STATUS_FAILED, CHECK_OPTIONS_UNAVAILABLE, "probe_failed",
                                            default_branch=basis.work_base_ref, basis=None)
            snapshot.update(fingerprint=fingerprint, at=time.monotonic())
            with _check_lock:
                if _check_inflight.get(flight_key) is flight:
                    del _check_inflight[flight_key]
                late = flight.late
                listed = snapshot["status"] in (CHECK_STATUS_OK, CHECK_STATUS_EMPTY)
                if listed and epoch == _check_epoch:
                    _check_cache[key] = snapshot
                flight.result = snapshot
            flight.done.set()
            if trace is not None and (late and not flight.revalidate or flight.revalidate and not listed):
                _log_check_trace(basis.project_id, basis.group_id, refresh, snapshot, trace, kind="background",
                                 budget_sec=flight.budget_sec)
        finally:
            _check_trace.reset(token)
            with _check_lock:
                _check_running.discard(flight)
            flight.finished.set()


def _check_snapshot(project_id: Optional[str], group_id: str, refresh: bool, budget,
                    selected: Optional[str] = None) -> dict:
    """The (cached) snapshot of one group's candidates, read under the view's ``budget``: the basis and the wait for
    the computation (this request's own or another one's) spend the same deadline. The computation itself runs in
    the background under CHECK_TARGET_COMPUTE_SEC and is not abandoned when the wait ends."""
    trace = _check_trace.get()                    # diagnostics only
    key = (project_id, group_id)
    with _check_lock:
        hit = _check_cache.get(key)
        if (not refresh and hit is not None and hit["status"] == CHECK_STATUS_TIMEOUT
                and time.monotonic() - hit["at"] < CHECK_TARGET_TIMEOUT_CACHE_SEC):
            if trace is not None:
                trace.source = "cache"
            return hit
    _trace_stage(trace, "basis")
    started = time.monotonic()
    try:
        basis = check_target_basis(project_id, group_id, require_slot=False)
    except GitServiceError as exc:
        _trace_error(trace, exc)
        default = None
        try:
            from flowgate.delivery.gate.merge import review as _gs
            default = _gs.resolve_group_work_base_ref(project_id, group_id) if project_id else None
        except Exception:  # noqa: BLE001 — the default is display only
            default = None
        if _spent(budget):
            return _failed_snapshot(CHECK_STATUS_TIMEOUT, CHECK_OPTIONS_TIMEOUT, default_branch=default, basis=None)
        return _failed_snapshot(CHECK_STATUS_GIT_UNAVAILABLE, exc.code, (exc.details or {}).get("reason"),
                                default_branch=default, basis=None)
    finally:
        if trace is not None:
            trace.basis_ms = _ms(time.monotonic() - started)
    fingerprint = (basis.base_branch, basis.work_base_ref, basis.source_branch, basis.slot_registered,
                   str(basis.base_root))
    extra = (selected,) if selected else ()
    with _check_lock:
        epoch = _check_epoch
        flight_key = (key, epoch, fingerprint)
        hit = _check_cache.get(key)
        if not refresh and _servable_hit(hit, fingerprint):
            # served at once, stale or not; a stale / old one is recomputed behind it
            # (one computation per key: a running one is left to finish).
            if _revalidation_due(hit) and flight_key not in _check_inflight:
                background = _CheckTrace()
                background.source = "revalidate"
                _start_check_flight(flight_key, basis, extra, background, False, revalidate=True)
            if trace is not None:
                trace.source = "cache"
            return hit
        # A refresh joins a computation already running for the same basis and epoch (it began at most
        # CHECK_TARGET_COMPUTE_SEC ago) instead of cancelling it and starting over.
        flight = _check_inflight.get(flight_key)
        owner = flight is None
        if owner:
            flight = _start_check_flight(flight_key, basis, extra, trace, refresh)
    if not owner:
        if trace is not None:
            trace.source = "joined"
        _trace_stage(trace, "flight_wait")
    # The starter and the joiners alike wait at most their own deadline; one that ends first answers ``timeout`` and
    # marks the result ``late``. The computation goes on under its own budget either way.
    flight.done.wait(max(budget.remaining(), 0.0))
    with _check_lock:
        result = flight.result
        if result is None:
            flight.late = True
    if result is not None:
        return result
    return _failed_snapshot(CHECK_STATUS_TIMEOUT, CHECK_OPTIONS_TIMEOUT,
                            default_branch=basis.work_base_ref, basis=None)


def _entry_of(snapshot: dict, name: Optional[str], budget) -> dict:
    """A name's entry from the snapshot. A name the snapshot did not judge (a cached snapshot read for another
    stored target) is judged on its own under what is left of the view's ``budget`` and kept; running out of it
    raises ``_BudgetSpent`` (the view then times out as a whole)."""
    if name is None:
        return _entry(None, checked=True)
    status = snapshot["status"]
    if status == CHECK_STATUS_GIT_UNAVAILABLE:
        return _entry(name, checked=True, error=snapshot["code"])
    if status not in (CHECK_STATUS_OK, CHECK_STATUS_EMPTY) or snapshot.get("basis") is None:
        return _entry(name, checked=False)
    with _check_lock:
        found = snapshot["verdicts"].get(name)
    if found is not None:
        return {**found, "warnings": list(found["warnings"])}
    if _spent(budget):
        raise _BudgetSpent()
    trace = _check_trace.get()                    # this judgement's name / time / error (diagnostics only)
    try:
        found = _traced_name(trace, name, lambda: _verdict(snapshot["basis"], name), kind="entry")
    except Exception as exc:  # noqa: BLE001 — could not be judged now; the list keeps its own status
        _trace_error(trace, exc)
        if _spent(budget):
            raise _BudgetSpent() from None
        _log.warning("check target judgement of %r failed", name, exc_info=True)
        return _entry(name, checked=False)
    if _spent(budget):
        raise _BudgetSpent()
    with _check_lock:
        snapshot["verdicts"][name] = found
    return {**found, "warnings": list(found["warnings"])}


def check_target_view(project_id: Optional[str], group_id: str, selected: Optional[str], *,
                      refresh: bool = False) -> dict:
    """The read-only merge target outputs of a check card's settings response::

        {"merge_target_options": [branch, ...],          # names the list keeps (_compute_snapshot), sorted
         "default_target_branch": work base | None,
         "merge_target_state": {
             "status": ok | empty | git_unavailable | failed | timeout,
             "code": None | gate_git_unavailable | base_checkout_branch_mismatch
                     | merge_target_options_unavailable | merge_target_options_timeout,
             "reason": None | <why>,
             "current": {branch, inherited, checked, error, unmerge_supported, warnings},
             "default": {branch, checked, error, unmerge_supported, warnings}}}

    ``selected`` is the stored ``merge_target_branch`` (None: the work base is inherited). A cached list is served
    stale-while-revalidate (CHECK_TARGET_CACHE_SEC / CHECK_TARGET_REFRESH_SEC, the earlier change);
    ``refresh`` skips it and waits for a computation (a running one is joined). One CHECK_TARGET_BUDGET_SEC budget
    covers the whole view -- the basis, the wait for the candidates and the current / default states; when it runs
    out the view is ``timeout`` with no candidates and unchecked states. That negative snapshot is cached for
    CHECK_TARGET_TIMEOUT_CACHE_SEC, without renewing its age on hits. The candidate
    computation itself is not bounded by the view's budget: it ends in the background under
    CHECK_TARGET_COMPUTE_SEC and its ok / empty result replaces the negative snapshot, so the next read (a client
    retry) gets the list. Never raises for a Git / ledger read: the status says what failed. Saving, confirming and
    running never read this (they call ``judge_check_target``)."""
    from flowgate.infra.git.command import git_budget

    trace = _CheckTrace()                         # the failed / timed-out view's one diagnostic line
    token = _check_trace.set(trace)
    if refresh:
        # the cached list is not served, but the epoch stays: a computation already
        # running for this group is joined, not cancelled and started over (``_check_snapshot``).
        with _check_lock:
            _check_cache.pop((project_id, group_id), None)
    with _check_lock:
        epoch = _check_epoch
    try:
        with git_budget(CHECK_TARGET_BUDGET_SEC) as budget:
            snapshot = got = _check_snapshot(project_id, group_id, refresh, budget, selected)
            default_branch = snapshot.get("default_branch")
            if snapshot["status"] in (CHECK_STATUS_OK, CHECK_STATUS_EMPTY):
                _trace_stage(trace, "entries")
            try:
                default = _entry_of(snapshot, default_branch, budget) if default_branch else _entry(None, checked=True)
                current = dict(default) if selected is None else _entry_of(snapshot, selected, budget)
            except _BudgetSpent:
                trace.error = trace.error or "budget_spent"
                snapshot = _failed_snapshot(CHECK_STATUS_TIMEOUT, CHECK_OPTIONS_TIMEOUT,
                                            default_branch=default_branch, basis=None)
                default = _entry(default_branch, checked=False) if default_branch else _entry(None, checked=True)
                current = dict(default) if selected is None else _entry(selected, checked=False)
            if snapshot["status"] == CHECK_STATUS_TIMEOUT and trace.source != "joined":
                # Cover basis, candidate and entry timeouts. A waiter spending its own budget must not
                # poison the owner's result; invalidation/refresh fences late results, and hits never renew TTL.
                with _check_lock:
                    key = (project_id, group_id)
                    existing = _check_cache.get(key)
                    # a background result that landed while this view was giving up (one
                    # this view never received) is never replaced by this view's negative snapshot.
                    landed = (existing is not None and existing is not got
                              and existing.get("status") in (CHECK_STATUS_OK, CHECK_STATUS_EMPTY)
                              and existing.get("at", 0.0) >= trace.started)
                    if epoch == _check_epoch and existing is not snapshot and not landed:
                        _check_cache[key] = {**_failed_snapshot(
                            CHECK_STATUS_TIMEOUT, CHECK_OPTIONS_TIMEOUT, default_branch=default_branch, basis=None),
                            "at": time.monotonic()}
    finally:
        _check_trace.reset(token)
    current["inherited"] = selected is None
    state = {"status": snapshot["status"], "code": snapshot["code"], "reason": snapshot["reason"],
             "current": current, "default": default}
    if state["status"] not in (CHECK_STATUS_OK, CHECK_STATUS_EMPTY):
        _log_check_trace(project_id, group_id, refresh, state, trace)
    return {
        "merge_target_options": list(snapshot["options"]),
        "default_target_branch": default_branch,
        "merge_target_state": state,
    }
