"""The ``source_card_create`` jobs (``delivery.gate.jobs.job_kinds``): one for each card of source changes no card made,
and one for each edit-mode chat run, which asks for the jobs of its cards.

A chat run's job (``_split``) is stored before anything of the run's commits is read, so whatever fails afterwards is
tried again from there. It ends only when the job of every card is stored. A run whose end was never told ended where the
next chat run started, or where the branch stood when its job was stored: a chat that gets no cards (one called from the
mobile screen) has that done before its AI starts (``request_unasked``), so its commits stay out of the earlier chat's card.
Where the branch stood is read at once; when it cannot be, the job reads it later for the time it was stored (``_stood_at``).

A card's job holds the Group's Git lock, so the branch does not move while it judges and writes. What it asks for is in
its payload and never judged again; only whether the card is still to be made is: a card made before a crash is found by
its key, commits a card has already are left out, and commits the branch no longer has make no card. Unfinished jobs of
the Flow whose commits come before this one's are made first, so the cards stand in branch order. While someone's AI
works on a card of the first line the job waits for that card to end, without using up its tries.

A failure never ends a job. It is tried again, then parked for recovery, and the next chat end, pull or command opens it
again (``process``). ``process`` also runs a new job right where it was asked for. While a job is left no next card of
the Flow opens (``pending.held``), so every change of a job lets the Flow's run be judged again.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.jobs import notifier, runner, store
from flowgate.delivery.gate.repository import git_integration as db_git
from flowgate.delivery.report.reflection import record as reflection
from flowgate.delivery.report.reflection import store as reflection_store
from flowgate.flow.graph.engine.engine_router import read_ownership
from flowgate.flow.graph.model.graph_model import BASE_PULL_PALETTE_ID, CHAT_WORK_PALETTE_ID, LABEL_MAX_LEN
from flowgate.flow.graph.run.source_card import pending, split, write
from flowgate.flow.graph.store import run_store
from flowgate.infra.db import operation_job as db
from flowgate.infra.db.connection import now_iso
from flowgate.infra.git.locks import instance_registry, manager as locks

_log = logging.getLogger(__name__)

KIND = store.SOURCE_CARD_CREATE
CHAT = "chat"
BASE_PULL = store.SOURCE_CARD_PULL
LINE_CARD_RECHECK_SEC = 30          # the end of the card it waits for wakes the job; this only finds a lost end
LABELS = {
    CHAT_WORK_PALETTE_ID: {"ko": "채팅 작업 {at}", "en": "Chat work {at}", "ja": "チャット作業 {at}"},
    BASE_PULL_PALETTE_ID: {"ko": "{branch} 받아오기", "en": "Pull {branch}", "ja": "{branch} の取り込み"},
}
_JST = timezone(timedelta(hours=9))
_asked_here = threading.local()     # ``process`` waits a moment for the Git lock; a worker does not


class _Later(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code[:64]


def request(project_id: str, group_id: str, *, origin: str, origin_id: str, start_head: str, end_head: Optional[str],
            card: str, requested_by: Optional[str], wake: bool = False, **told) -> bool:
    """The job is stored; the one there is already when it is asked for again. It is not run here (``process``).
    ``told``: what else its executor needs; it is no part of what the job means."""
    payload = {"group_id": group_id, "origin": origin, "origin_id": str(origin_id), "start_head": start_head,
               "end_head": end_head, "card": card}
    made = store.create_or_get_job(KIND, project_id, payload, group_id=group_id, payload={**payload, **told},
                                   requested_by=requested_by, wake=wake)
    if made.ok or made.code == "request_key_conflict":      # the job of this start is there, as first judged
        return True
    _log.error("source card not asked for in %s (%s %s..%s): %s", group_id, card, start_head, end_head, made.code)
    return False


def request_chat(group_id: str, run_id: str, *, doc_id: Optional[str], start_head: str, end_head: Optional[str],
                 requested_by: Optional[str], wake: bool = False) -> bool:
    """The job of a chat run that ended. ``end_head`` None: where it left the branch could not be told."""
    from flowgate.workspace.project.repository import groups as db_groups
    group = db_groups.get_by_id(group_id)
    return group is None or request(group["project_id"], group_id, origin=pending.CHAT_RANGE, origin_id=run_id,
                                    start_head=start_head, end_head=end_head, card=pending.CHAT_RANGE,
                                    requested_by=requested_by, wake=wake, doc_id=doc_id)


def request_unasked(group_id: str, wake: bool = False) -> None:
    """The chat runs that ended without their job, whose end was never told or could not be stored, get it now. Where
    each of them ended is settled here too, so no commit made later is taken for its work."""
    from flowgate.ai.invoke.repository import ai_invoke_runs
    for run in pending.unasked(group_id):
        request_chat(group_id, run["run_id"], doc_id=run["doc_id"], start_head=run["start_head"],
                     end_head=_end_by_now(group_id, run),
                     requested_by=(ai_invoke_runs.get(run["run_id"]) or {}).get("issued_to"), wake=wake)


def _end_by_now(group_id: str, run: dict) -> Optional[str]:
    """``_end_untold`` of a chat run without a job. None: it cannot be told now, and the job settles it for this moment
    when it runs."""
    try:
        _project, root, branch = reflection.flow_source(group_id)
        if root is None or not branch or not _exists(root, run["start_head"]):
            return None
        return _end_untold(group_id, root, run["run_id"], run["start_head"], f"refs/heads/{branch}")
    except Exception:
        _log.warning("where chat run %s left %s cannot be told now", run["run_id"], group_id, exc_info=True)
        return None


# ── running ──────────────────────────────────────────────────────────────────

def process(group_id: str, *, settle: bool = False) -> None:
    """Every unfinished job of the Flow is tried now, and what was never asked for is asked for. Never raises.
    ``settle``: the Flow's run is judged again afterwards; without it the caller sees to that."""
    if locks.current_context() is not None:         # another job's Git context is bound here: a job binds its own
        worker = threading.Thread(target=_process, args=(group_id, settle), name="source-card", daemon=True)
        worker.start()
        worker.join()
    else:
        _process(group_id, settle)


def _process(group_id: str, settle: bool) -> None:
    _asked_here.wait = True
    try:
        request_unasked(group_id)
        tried: set[str] = set()
        while (job := _next(group_id, tried)) is not None:
            tried.add(job["job_id"])
            db.source_card_reopen(job["job_id"], now_iso())
            claim = runner.try_claim(job["job_id"])
            if claim is None:
                continue
            runner.execute(claim)
            if claim.ctx.job.get("status") == "blocked":
                return                              # Git is in use: every other card would wait for it again
    except Exception:
        _log.warning("source cards of %s not made now", group_id, exc_info=True)
    finally:
        _asked_here.wait = False
        if settle:
            _settle(group_id)


def _next(group_id: str, tried: set[str]) -> Optional[dict]:
    """The oldest unfinished job not in ``tried``, a chat run's before a card's: it may ask for more cards."""
    left = [job for job in db.active_jobs_of_group(group_id, KIND) if job["job_id"] not in tried]
    return min(left, key=lambda job: store._payload_of(job).get("origin") != pending.CHAT_RANGE, default=None)


def wake(group_id: str) -> None:
    """A worker takes up what is left of the Flow's cards, as far as its time has come. Never raises."""
    try:
        request_unasked(group_id, wake=True)
        for job in db.active_jobs_of_group(group_id, KIND):
            card = pending.waits_behind(job)
            if card is not None and not pending.card_working(group_id, card):
                db.source_card_reopen(job["job_id"], now_iso())
            notifier.job_publishable(job)
    except Exception:
        _log.warning("source cards of %s not taken up", group_id, exc_info=True)


def _moved(job: dict) -> None:
    """The job ended or waits for something else now: the Flow's run may open its next card, or stop with an error.
    Whoever runs the jobs with ``process`` sees to that itself, once it gave up its AI lease."""
    if not getattr(_asked_here, "wait", False):
        _settle(job["group_id"])


def _settle(group_id: str) -> None:
    from flowgate.flow.card.settings.runtime import run_reads
    run_reads.settle_graph_run(group_id)


def run(ctx: store.JobContext, _entry: str) -> Optional[store.RunResult]:
    try:
        return _run(ctx)
    except store.LeaseLost:
        raise
    except Exception as exc:
        code = str(getattr(exc, "code", None) or type(exc).__name__)[:64]
        _log.warning("source card job %s will be tried again: %s", ctx.job_id, code, exc_info=True)
        return store.RunResult(store.TRANSIENT, code=code, db_finalize_only=True)


def _run(ctx: store.JobContext) -> Optional[store.RunResult]:
    from flowgate.workspace.project.repository import groups as db_groups
    group = db_groups.get_by_id(ctx.job["group_id"])
    if group is None or group.get("deleted_at"):
        return store.RunResult(store.SUCCESS, result="flow_gone")
    store.ensure_lease(ctx)
    if store._payload_of(ctx.job)["card"] == pending.CHAT_RANGE:
        return store.RunResult(store.SUCCESS, result=_split(ctx, group))
    held = locks.acquire("G", ctx.job["project_id"], group_id=group["group_id"], holder_kind="source_mutation",
                         mode="interactive" if getattr(_asked_here, "wait", False) else "job", ctx=ctx.lock_ctx)
    if held.kind == locks.BUSY:
        blocker = held.blocker or {}
        return store.RunResult(store.BLOCKED, code=held.kind, blocked_domain="G", blocked_lock_key=held.lock_key,
                               blocked_holder=blocker.get("holder_ctx_id"), blocked_operation=blocker.get("holder_kind"))
    if not held.ok:
        raise _Later(held.cause or held.kind or "lock_failed")
    try:
        _project, root, branch = reflection.flow_source(group["group_id"])
        if root is None or not branch:
            raise _Later("no_worktree")
        request_unasked(group["group_id"], wake=not getattr(_asked_here, "wait", False))
        for earlier in _earlier(ctx.job, root):
            store.ensure_lease(ctx)
            _make(group, earlier, root, branch)
        store.ensure_lease(ctx)
        return store.RunResult(store.SUCCESS, result=_make(group, ctx.job, root, branch))
    except write.LineCardWorking as wait:
        store.job_write(ctx, status="retry_wait", retryable=1, **pending.wait_behind(wait.node_key),
                        available_at=instance_registry.add_seconds(now_iso(), LINE_CARD_RECHECK_SEC),
                        **store._LEASE_CLEARED)
        return None
    finally:
        if ctx.lock_ctx.find_held(held.lock_key) is not None:
            locks.release(ctx.lock_ctx, held.lock_key)


def _exists(root: Path, sha: str) -> bool:
    from flowgate.delivery.gate.merge import review as gs
    return gs._run_git(["cat-file", "-e", f"{sha}^{{commit}}"], cwd=root).returncode == 0


def _earlier(job: dict, root: Path) -> list[dict]:
    """The Flow's other unfinished card jobs whose commits all come before this one's, in branch order. Raises while a
    chat run that started before this one's commits has not asked for its cards: they come first as well."""
    mine = store._payload_of(job)
    start = mine["start_head"]
    found = []
    if not _exists(root, start):
        return found
    for other in db.jobs_of_group(job["group_id"], KIND, pending.UNFINISHED):
        asked = store._payload_of(other)
        if other["job_id"] == job["job_id"]:
            continue
        if asked["card"] == pending.CHAT_RANGE:
            if asked["origin_id"] != mine["origin_id"] and _exists(root, asked["start_head"]) \
                    and split.is_ancestor(root, asked["start_head"], start):
                raise _Later("earlier_chat_not_split")
        elif _exists(root, asked["end_head"]) and split.is_ancestor(root, asked["end_head"], start):
            found.append((int(split.git(root, "rev-list", "--count", asked["end_head"])), other))
    return [other for _depth, other in sorted(found, key=lambda pair: (pair[0], pair[1]["job_id"]))]


# ── the cards of a chat run ──────────────────────────────────────────────────

def _split(ctx: store.JobContext, group: dict) -> str:
    """The commits of the chat run get the jobs of their cards. Work of a chat that belongs to a card's document goes to
    that card; what it pulled gets a card all the same."""
    group_id, asked = group["group_id"], store._payload_of(ctx.job)
    if read_ownership(group_id).state in ("v01", "conflict"):
        return "no_cards"
    project_id, root, branch = reflection.flow_source(group_id)
    if root is None or not branch:
        raise _Later("no_worktree")
    start, end, head = asked["start_head"], asked["end_head"], f"refs/heads/{branch}"
    if not all(_exists(root, sha) for sha in (start, end or head, head)):
        return "commits_gone"
    if end is None:
        end = _end_untold(group_id, root, asked["origin_id"], start, head, asked_at=str(ctx.job["created_at"]))
        store.job_write(ctx, payload={**asked, "end_head": end})        # another try means the same commits
    attached = reflection.node_of_document(group_id, asked.get("doc_id"))
    cards = 0
    for segment in split.segments(root, start, end, upstream_name(project_id, group_id),
                                  run_store.committed_attempts(group_id)):
        store.ensure_lease(ctx)
        if attached and segment.card != BASE_PULL_PALETTE_ID:
            _work_of(group_id, project_id, root, attached, segment.commits, head)
            continue
        if not request(project_id, group_id, origin=CHAT, origin_id=asked["origin_id"], start_head=segment.start_head,
                       end_head=segment.end_head, card=segment.card, requested_by=ctx.job.get("requested_by"),
                       wake=not getattr(_asked_here, "wait", False), asked_at=str(ctx.job["created_at"])):
            raise _Later("card_not_stored")
        cards += 1
    return f"cards:{cards}"


def _work_of(group_id: str, project_id: str, root: Path, node_key: str, commits: tuple, head: str) -> None:
    """The commits the branch still has are told as work of the card ``node_key``."""
    for sha in commits:
        if split.is_ancestor(root, sha, head):
            reflection.record_direct_commit(group_id=group_id, node_key=node_key, commit_sha=sha, root=root,
                                            project_id=project_id)


def keep_on_card(group_id: str, *, doc_id: Optional[str], start_head: Optional[str]) -> None:
    """A chat that gets no cards ended. When it belongs to a card's document its work since ``start_head`` goes to that
    card, as any chat's does; what it pulled is told nowhere. No job stands for it, so no next card waits. Never raises."""
    try:
        node_key = reflection.node_of_document(group_id, doc_id) if start_head else None
        if node_key is None or read_ownership(group_id).state in ("v01", "conflict"):
            return
        project_id, root, branch = reflection.flow_source(group_id)
        if root is None or not branch:
            raise _Later("no_worktree")
        head = f"refs/heads/{branch}"
        for segment in split.segments(root, start_head, head, upstream_name(project_id, group_id),
                                      run_store.committed_attempts(group_id)):
            if segment.card != BASE_PULL_PALETTE_ID:
                _work_of(group_id, project_id, root, node_key, segment.commits, head)
    except Exception:
        _log.warning("work of the chat %s in %s not told on its card", doc_id, group_id, exc_info=True)


def _end_untold(group_id: str, root: Path, run_id: str, start: str, head: str, asked_at: Optional[str] = None) -> str:
    """Where the branch stood when a chat run ended nobody told about: where the next chat run started, else where it
    stood at ``asked_at``, when the run's job was stored (None: now). What cards made in between is left out in any case
    (``split.segments``)."""
    from flowgate.ai.invoke.repository import chat_ai_leases
    later = {run["start_head"] for run in chat_ai_leases.started_runs(group_id)
             if run["run_id"] != run_id and run["start_head"] != start and _exists(root, run["start_head"])
             and split.is_ancestor(root, start, run["start_head"]) and split.is_ancestor(root, run["start_head"], head)}
    then = _stood_at(root, head, asked_at) if asked_at else \
        split.git(root, "rev-parse", "--verify", f"{head}^{{commit}}").strip()
    return min(later | {then}, key=lambda sha: int(split.git(root, "rev-list", "--count", sha)))


def _stood_at(root: Path, head: str, at: str) -> str:
    """Where the branch stood at ``at``, as far as it still holds that. Its own log tells, to the second; a branch
    without one is read by the times of its commits."""
    moment = int(_time(at).timestamp())
    stood = split.git(root, "rev-parse", "--verify", f"{head}@{{{moment}}}", ok=(0, 128)).strip() \
        or split.git(root, "rev-list", "-1", "--first-parent", f"--before={moment}", head).strip()
    return split.git(root, "merge-base", stood, head).strip()


# ── one card ─────────────────────────────────────────────────────────────────

def _make(group: dict, job: dict, root: Path, branch: str) -> str:
    """The card of ``job``, when it is still to be made; what came of it, for the job's result."""
    group_id, asked = group["group_id"], store._payload_of(job)
    start, end, kind = asked["start_head"], asked["end_head"], asked["card"]
    if read_ownership(group_id).state in ("v01", "conflict"):
        return "no_cards"
    head = f"refs/heads/{branch}"
    if not all(_exists(root, sha) for sha in (start, end, head)) or not split.is_ancestor(root, end, head):
        return "commits_gone"
    if kind == BASE_PULL_PALETTE_ID and not split.git(root, "diff", "--name-only", "--no-renames", start, end).strip():
        return "nothing_changed"            # the pull brought nothing the branch did not have already
    pulling = run_store.pulling_card(group_id, start) if kind == BASE_PULL_PALETTE_ID else None
    if pulling is not None:
        return pulling                      # a card run again pulls: it records what it brought in itself
    commits = [end] if kind == BASE_PULL_PALETTE_ID else [c.sha for c in split.commits_between(root, start, end)]
    attempts = run_store.committed_attempts(group_id)
    owner = _owner(root, attempts, write.node_key_of(job["job_id"]), kind, start, end)
    if owner is not None:
        if owner["status"] == "ended":
            _reflect(group_id, root, job, asked, owner["node_key"], owner["attempt_id"], commits)
        return owner["node_key"]
    left = _not_carded(group_id, commits)
    if not left:
        return "carded"
    before = start if left[0] == commits[0] else reflection.commit_parents(root, left[0])[0]
    chat_doc = _chat_document(asked)
    locale = _locale(chat_doc)
    written = write.put_in(group, write.Card(
        job_id=job["job_id"], kind=kind, label=_label(kind, job, locale, group), before_sha=before, result_sha=end,
        subject=split.git(root, "show", "-s", "--format=%s", end).strip() or end[:12],
        forward=kind == BASE_PULL_PALETTE_ID and _forward(root, start, end), actor=_user(group_id, job), locale=locale,
        chat_doc_id=chat_doc,
        gather_into=_goes_on_in(group_id, root, attempts, before) if kind == CHAT_WORK_PALETTE_ID else None))
    if written is None:
        return "no_cards"
    _reflect(group_id, root, job, asked, written.node_key, written.attempt_id, left)
    return written.node_key


def _user(group_id: str, job: dict) -> str:
    """Whose card it is: who asked for the change, else who started the Flow's run (a conflict is resolved without a
    name), else the reserved account."""
    from flowgate.account.identity.repository import users
    return users.known_user_id(job.get("requested_by"), (run_store.current_run(group_id) or {}).get("started_by"))


def _owner(root: Path, attempts: list[dict], key: str, kind: str, start: str, end: str) -> Optional[dict]:
    """The attempt whose card holds these commits already: the job's own card, or the chat card they were gathered into."""
    own = [a for a in attempts if a["node_key"] == key]
    if own:
        return own[-1]
    for a in reversed(attempts):
        if (a["palette_item_id"] == kind and a["status"] == "ended" and a["input_commit"] and a["integrated_commit"]
                and _exists(root, a["input_commit"]) and _exists(root, a["integrated_commit"])
                and split.is_ancestor(root, a["input_commit"], start) and split.is_ancestor(root, end, a["integrated_commit"])):
            return a
    return None


def _not_carded(group_id: str, commits: list[str]) -> list[str]:
    carded = {row["commit_sha"] for row in reflection_store.group_rows(group_id)
              if row["node_key"] and not row["removed_at"] and not row["replaced_by_sha"]}
    return [sha for sha in commits if sha not in carded]


def _goes_on_in(group_id: str, root: Path, attempts: list[dict], start: str) -> Optional[str]:
    """The last chat card's attempt when nothing of another card lies between its work and ``start``."""
    last = next((a for a in reversed(attempts) if a["palette_item_id"] == CHAT_WORK_PALETTE_ID
                 and a["status"] == "ended" and a["integrated_commit"]), None)
    if last is None or not _exists(root, last["integrated_commit"]) \
            or not split.is_ancestor(root, last["integrated_commit"], start):
        return None
    between = split.commits_between(root, last["integrated_commit"], start)
    if any(c.merge or c.by_card for c in between) or len(_not_carded(group_id, [c.sha for c in between])) != len(between):
        return None
    return last["attempt_id"]


def _forward(root: Path, start: str, end: str) -> bool:
    """The pull only moved the branch forward: it left no merge commit of its own on ``start``."""
    parents = reflection.commit_parents(root, end)
    return len(parents) < 2 or parents[0] != start


def _reflect(group_id: str, root: Path, job: dict, asked: dict, node_key: str, attempt_id: str, commits: list[str]) -> None:
    common = dict(group_id=group_id, node_key=node_key, root=root, project_id=job["project_id"], attempt_id=attempt_id)
    if asked["card"] != BASE_PULL_PALETTE_ID:
        for sha in commits:
            reflection.record_direct_commit(commit_sha=sha, **common)
        return
    start, end = asked["start_head"], asked["end_head"]
    forward = _forward(root, start, end)
    reflection.record_pull_commit(commit_sha=end, before_sha=start if forward else None,
                                  resolved=not forward and _resolved(group_id, root, asked), **common)


def _resolved(group_id: str, root: Path, asked: dict) -> bool:
    """The pull had a conflict: its update session tells; one made in a chat is merged again, in memory only."""
    if asked["origin"] == BASE_PULL:
        return any(row["log_id"] == asked["origin_id"] and row.get("merge_id") for row in db_git.list_work_base_log(group_id))
    from flowgate.delivery.gate.merge import review as gs
    ours, theirs = reflection.commit_parents(root, asked["end_head"])[:2]
    return gs._run_git(["merge-tree", "--write-tree", ours, theirs], cwd=root).returncode == 1


# ── the card's name ──────────────────────────────────────────────────────────

def _chat_document(asked: dict) -> Optional[str]:
    if asked["origin"] != CHAT:
        return None
    from flowgate.ai.invoke.repository import ai_invoke_runs
    return (ai_invoke_runs.get(asked["origin_id"]) or {}).get("doc_ref")


def _locale(chat_doc_id: Optional[str]) -> str:
    from flowgate.workspace.conversation.repository import conversation_turns
    found = conversation_turns.latest_user_locale(chat_doc_id) if chat_doc_id else None
    return found if found in ("ko", "en", "ja") else "ko"


def _time(stamp: str) -> datetime:
    told = datetime.fromisoformat(stamp)
    return told if told.tzinfo else told.replace(tzinfo=_JST)


def _label(kind: str, job: dict, locale: str, group: dict) -> str:
    asked_at = _time(str(store._payload_of(job).get("asked_at") or job["created_at"]))
    at = asked_at.astimezone(_JST).strftime("%m/%d %H:%M")
    branch = upstream_name(job["project_id"], group["group_id"]) or ""
    return LABELS[kind][locale].format(at=at, branch=branch).strip()[:LABEL_MAX_LEN]


def upstream_name(project_id: str, group_id: str) -> Optional[str]:
    """The upstream branch of the Flow, without the name of the remote."""
    from flowgate.infra.git.base.group_work import resolve_group_work_base_ref
    name = resolve_group_work_base_ref(project_id, group_id)
    return name[len("origin/"):] if name and name.startswith("origin/") else name


def install() -> None:
    """The executor and its decider: a job left in the middle is judged by ``run`` again, which finds what it made."""
    runner.register_executor(KIND, run)
    runner.register_decider(KIND, "start", lambda _job: runner.Decision(runner.NOT_APPLIED))
    runner.register_observer(KIND, _moved)
    runner.register_end_observer(KIND, _moved)
