"""Attempt source port; unmapped v0.1 tokens keep their original routing."""
from __future__ import annotations

import contextlib
import threading
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from flowgate.infra.db.connection import get_store
from flowgate.flow.graph.store import run_store
from flowgate.flow.graph.http.graph_messages import SOURCE_MESSAGES
from flowgate.flow.graph.ports.graph_execution_hooks import ExecutionLeaseLost

_handler = None
_mutation_handler = None
_fence_handler = None
_prepare_handler = None
_judged_handler = None
_stopped_handler = None
_line_handler = None
_session = threading.local()


class GraphSourceError(HTTPException):
    def __init__(self, code, *, locale="ko", **details):
        messages = SOURCE_MESSAGES.get(code, {})
        message = messages.get(locale) or messages.get("ko") or code
        self.code, self.message, self.details = code, message, details
        super().__init__(409, {"code": code, "message": message, **details})


class GraphAttemptInactive(GraphSourceError, ExecutionLeaseLost):
    """An attempt token's write or result arrived when its run is stopping or its attempt / execution no
    longer owns it (409 ``graph_attempt_inactive``). Also an ``ExecutionLeaseLost`` for the internal Graph paths."""

    def __init__(self, *, locale="ko", **details):
        GraphSourceError.__init__(self, "graph_attempt_inactive", locale=locale, **details)


def register(handler, mutation_handler, fence_handler=None, prepare_handler=None, judged_handler=None,
             stopped_handler=None, line_handler=None):
    global _handler, _mutation_handler, _fence_handler, _prepare_handler, _judged_handler, _stopped_handler
    global _line_handler
    _handler, _mutation_handler, _fence_handler = handler, mutation_handler, fence_handler
    _prepare_handler, _judged_handler, _stopped_handler = prepare_handler, judged_handler, stopped_handler
    _line_handler = line_handler


def unregister():
    global _handler, _mutation_handler, _fence_handler, _prepare_handler, _judged_handler, _stopped_handler
    global _line_handler
    _handler = _mutation_handler = _fence_handler = _prepare_handler = _judged_handler = _stopped_handler = None
    _line_handler = None


def binding(token):
    token = token or {}
    if token.get("_is_user_jwt") or not token.get("token_id"):
        return None
    if not get_store().table_exists("graph_node_attempts"):
        return None
    row = run_store._one(
        "SELECT attempt_id FROM graph_run_token_map WHERE token_id = ?", [token["token_id"]])
    return row["attempt_id"] if row and row.get("attempt_id") else None


def source_root(token, *, project_id=None, group_id=None):
    attempt_id = binding(token)
    if not attempt_id:
        return None
    if _handler is None:
        raise GraphSourceError("graph_worktree_unavailable", attempt_id=attempt_id)
    root = _handler(attempt_id, project_id=project_id or token.get("project"),
                    group_id=group_id or token.get("group_id"),
                    locale=token.get("continuation_locale") or "ko")
    if root is None:
        raise GraphSourceError("graph_worktree_unavailable", attempt_id=attempt_id)
    return root


def judged_source(token, *, project_id=None, group_id=None, ended_only=False):
    """Read only: the source a mapped token's test run is judged against (a Basis verdict), never written. The
    attempt's tree (a ``Path``, as ``source_root``) while the attempt is active; once it ended, the commit it left
    (``source_fingerprint.CommitTree``: its ``result_commit``, else its ``input_commit``). None for an unmapped v0.1
    token. Raises ``GraphSourceError`` (an ended attempt with no commit). A write keeps ``source_root`` /
    ``mutation``, which refuse an attempt that is not active.
    A card stopped or rewound and started again keeps its runs while the source is the same: for an invalidated
    attempt it is the source of the attempt that carries the card on (``succeeding_attempt``), and while there is none,
    or it has no tree yet, the worktree the card's results go to (its line's, else the Group's).
    ``ended_only``: only the commit of an ended attempt; any other attempt is None, its tree neither resolved nor
    checked (a verdict that needs the attempt's source only once it ended)."""
    attempt_id = binding(token)
    if not attempt_id:
        return None
    if _judged_handler is None:
        return None if ended_only else source_root(token, project_id=project_id, group_id=group_id)
    where = {"project_id": project_id or token.get("project"), "group_id": group_id or token.get("group_id"),
             "locale": token.get("continuation_locale") or "ko"}
    if _recorded_status(attempt_id) == "invalidated":
        heir = succeeding_attempt(attempt_id)
        if heir and (heir["status"] == run_store.ATTEMPT_ENDED or heir["prepared"]):
            attempt_id = heir["attempt_id"]
        elif ended_only:
            return None
        elif _stopped_handler is not None:
            return _stopped_handler(attempt_id, **where)
    root = _judged_handler(attempt_id, **where, ended_only=ended_only)
    if root is None:
        if ended_only:
            return None
        raise GraphSourceError("graph_worktree_unavailable", attempt_id=attempt_id)
    return root


def _attempts_kept() -> bool:
    store = get_store()
    return store.table_exists("graph_node_attempts") and store.table_exists("graph_runs")


def _recorded_status(attempt_id):
    if not attempt_id or not _attempts_kept():
        return None
    row = run_store._one("SELECT status FROM graph_node_attempts WHERE attempt_id = ?", [attempt_id])
    return row["status"] if row else None


def attempt_status(attempt_id):
    """Read only, from the records: the status of a card attempt (``active``, ``ended``, ``invalidated``), None for
    no such attempt. An invalidated attempt whose card was started again and ended (``succeeding_attempt``) is
    ``ended``: its runs stand as the runs of the attempt that carried the card on do. No source is resolved or
    checked: a Basis verdict asks it before any source, so a Group worktree or repository that cannot be reached never
    changes whether the attempt ended."""
    status = _recorded_status(attempt_id)
    if status == "invalidated":
        heir = succeeding_attempt(attempt_id)
        if heir and heir["status"] == run_store.ATTEMPT_ENDED:
            return run_store.ATTEMPT_ENDED
    return status


def succeeding_attempt(attempt_id):
    """Read only, from the records: the attempt that carries on the card of an invalidated attempt (its card was
    stopped or rewound and started again): ``{"attempt_id", "status", "prepared"}``, ``prepared`` once it has a source
    of its own. The card's open attempt, else its last one that ended after this one was opened; None while the card
    was not started again."""
    if not attempt_id or not _attempts_kept():
        return None
    old = run_store._one(
        "SELECT a.node_key, a.created_at, r.group_id FROM graph_node_attempts a JOIN graph_runs r "
        "ON r.run_id = a.run_id WHERE a.attempt_id = ?", [attempt_id])
    if not old:
        return None
    rows = run_store._all(
        "SELECT a.attempt_id, a.status, a.input_commit FROM graph_node_attempts a JOIN graph_runs r "
        "ON r.run_id = a.run_id WHERE r.group_id = ? AND a.node_key = ? AND a.attempt_id <> ? "
        "AND (a.status = ? OR (a.status = ? AND a.created_at >= ?)) ORDER BY a.created_at DESC, a.attempt_id DESC",
        [old["group_id"], old["node_key"], attempt_id, run_store.ATTEMPT_ACTIVE, run_store.ATTEMPT_ENDED,
         old["created_at"]])
    found = next((row for row in rows if row["status"] == run_store.ATTEMPT_ACTIVE), rows[0] if rows else None)
    return found and {"attempt_id": found["attempt_id"], "status": found["status"],
                      "prepared": bool(found.get("input_commit"))}


def card_status(flow_id, node_key):
    """Read only, from the records: the status of the card ``node_key`` of the Flow -- ``active`` while one of its
    attempts is open, else the status of its last attempt (``ended``: the card is done) -- None for a card never
    opened. No source is resolved or checked (``attempt_status``)."""
    if not flow_id or not node_key or not _attempts_kept():
        return None
    rows = run_store._all(
        "SELECT a.status FROM graph_node_attempts a JOIN graph_runs r ON r.run_id = a.run_id "
        "WHERE r.group_id = ? AND a.node_key = ? ORDER BY a.created_at DESC, a.attempt_id DESC", [flow_id, node_key])
    if any(row["status"] == run_store.ATTEMPT_ACTIVE for row in rows):
        return run_store.ATTEMPT_ACTIVE
    return rows[0]["status"] if rows else None


def moment(value):
    """A stored time as an aware ``datetime``: epoch milliseconds (an attempt's) or ISO 8601 with a zone. None when it
    cannot be read."""
    text = str(value or "").strip()
    try:
        if text.isdigit():
            return datetime.fromtimestamp(int(text) / 1000, tz=timezone.utc)
        found = datetime.fromisoformat(text)
    except (OverflowError, OSError, ValueError):
        return None
    return found if found.tzinfo is not None else None


def card_ended_at(flow_id, node_key, at):
    """Read only, from the records: whether the card had ended at the time ``at`` (an aware ``datetime``) -- one of its
    attempts had ended by then and none was open. False for a card never opened."""
    if not flow_id or not node_key or not _attempts_kept():
        return False
    ended = False
    for row in run_store._all(
            "SELECT a.status, a.created_at, a.ended_at FROM graph_node_attempts a JOIN graph_runs r "
            "ON r.run_id = a.run_id WHERE r.group_id = ? AND a.node_key = ?", [flow_id, node_key]):
        opened, closed = moment(row["created_at"]), moment(row["ended_at"])
        if opened is not None and opened > at + timedelta(seconds=1):      # a verdict's time has whole seconds only
            continue
        if row["status"] == run_store.ATTEMPT_ACTIVE or (closed is not None and at <= closed):
            return False
        ended = ended or row["status"] == run_store.ATTEMPT_ENDED
    return ended


def card_line(flow_id, node_key):
    """Read only: the branch of the line the card's last attempt is on (line 2 or later); None on the Flow's own branch
    and for a card never opened."""
    if _line_handler is None or not flow_id or not node_key or not _attempts_kept():
        return None
    row = run_store._one(
        "SELECT a.node_key, a.revision_no, r.group_id FROM graph_node_attempts a JOIN graph_runs r "
        "ON r.run_id = a.run_id WHERE r.group_id = ? AND a.node_key = ? ORDER BY a.created_at DESC, a.attempt_id DESC",
        [flow_id, node_key])
    return _line_handler(row) if row else None


def open_card_source(flow_id, node_key, *, project_id):
    """Read only: the tree of the card's open attempt; None when none is open or it has no tree yet. Raises as
    ``judged_source``."""
    if _judged_handler is None or not flow_id or not node_key or not _attempts_kept():
        return None
    row = run_store._one(
        "SELECT a.attempt_id, a.input_commit FROM graph_node_attempts a JOIN graph_runs r ON r.run_id = a.run_id "
        "WHERE r.group_id = ? AND a.node_key = ? AND a.status = ? ORDER BY a.created_at DESC, a.attempt_id DESC",
        [flow_id, node_key, run_store.ATTEMPT_ACTIVE])
    if not row or not row["input_commit"]:
        return None
    return _judged_handler(row["attempt_id"], project_id=project_id, group_id=flow_id, locale="ko", ended_only=False)


def attempt_scope(token, *, project_id=None, group_id=None):
    """what a mapped token's work is measured against — the attempt's validated tree and
    its ``input_commit``. ``source_root`` has already held the marker's ``input_commit`` equal to the attempt row's,
    so for a Join this is the marker's final input (its merged results or the integration head), not a predecessor's.
    ``None`` for an unmapped v0.1 token, which keeps the group worktree. Raises ``GraphSourceError``; an attempt that
    cannot be resolved never falls back to the group worktree."""
    attempt_id = binding(token)
    if not attempt_id:
        return None
    root = source_root(token, project_id=project_id, group_id=group_id)
    row = run_store._one(
        "SELECT input_commit, input_source FROM graph_node_attempts WHERE attempt_id = ?", [attempt_id])
    if not row or not row.get("input_commit"):
        raise GraphSourceError("graph_worktree_unavailable", attempt_id=attempt_id, reason="input_missing")
    return {"attempt_id": attempt_id, "root": root, "input_commit": row["input_commit"],
            "input_source": row.get("input_source")}


def prepare(token, *, project_id=None, group_id=None):
    """a TEST card's code run on its attempt token: the attempt's tree is made when no AI execution of the attempt
    made it yet (a scenario a person wrote: the code Cases run before any AI). An attempt already prepared, an
    unmapped v0.1 token or no handler: nothing. Raises ``GraphSourceError``."""
    attempt_id = binding(token)
    if not attempt_id or _prepare_handler is None:
        return
    _prepare_handler(attempt_id, project_id=project_id or token.get("project"),
                     group_id=group_id or token.get("group_id"), locale=token.get("continuation_locale") or "ko")


def mutation(token):
    attempt_id = binding(token)
    if not attempt_id or _mutation_handler is None:
        raise GraphSourceError("graph_worktree_unavailable")
    return _mutation_handler(attempt_id, project_id=token.get("project"), group_id=token.get("group_id"))


@contextlib.contextmanager
def write_session():
    """The span of an attempt token's side effects (a document registration and its commit, a chat
    command's creation or spawn). A ``require_writable`` inside it keeps the Stop gate's shared hold it was judged
    under until the span ends, so no ``stopping`` commits between the judgement and the side effects."""
    previous = getattr(_session, "stack", None)
    with contextlib.ExitStack() as stack:
        _session.stack = stack
        try:
            yield
        finally:
            _session.stack = previous


def require_writable(token, operation, *, report=False):
    """an attempt token may still write or register a result (``report``: an execution's own report, a
    review verdict). Raises ``GraphAttemptInactive``; an unmapped v0.1 token, or no handler, passes. Inside a
    ``write_session`` the judgement's hold is kept for the session."""
    from flowgate.workspace.project.repository.groups import is_archived
    flow_id = (token or {}).get("group_id")
    if flow_id and is_archived(flow_id):
        raise GraphSourceError("flow_archived", flow_id=flow_id,
                               locale=token.get("continuation_locale") or "ko")
    if _fence_handler is None or not binding(token):
        return
    _fence_handler(token, operation, report=report, keep=getattr(_session, "stack", None))


def reject_group_source(token, operation):
    if binding(token):
        # Gives document-only attempts the same Git-required refusal as remote CRUD.
        source_root(token)
        raise GraphSourceError("graph_attempt_source_unsupported", operation=operation)
