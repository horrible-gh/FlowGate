"""Read-only reuse of Canvas/Run projections; no reconcile, identity save or job dispatch.

The user Canvas/current entrypoints perform reconciliation before reading. AI requests
use their existing pure projection functions inside a read snapshot instead.
"""
from flowgate.flow.graph.canvas import canvas as canvas_service
from flowgate.flow.graph.engine.run import service as run_service
from flowgate.flow.graph.canvas.flow_guard import with_read_snapshot
from flowgate.flow.graph.canvas.identity_keeper import IdentityResult, keys_from_record, sequence_tag_of
from flowgate.flow.graph.model import canvas_mapping
from flowgate.flow.graph.projection.flow_snapshot import read_snapshot, protected_ids
from flowgate.flow.graph.store import layout_store, run_store
from flowgate.ai.prompt import display_names
from flowgate.flow.graph.read import authz, context, summary

NODE_RUN_FIELDS = ("node_key", "status", "opened_at", "finished_at", "root_bound", "stage",
                   "attempt_id", "hold", "question", "node_running", "node_running_cause", "wait_reason",
                   "integration_status", "integration_reason", "integration_blocked_by")
RUN_FIELDS = ("run_id", "flow_id", "status", "revision_no", "started_at", "stopped_at",
              "finished_at", "last_event_seq", "mode", "idle_reason")
NODE_FIELDS = ("node_key", "identity_source", "origin", "kind", "doc_type", "title", "state")
SUBFLOW_FIELDS = ("cards", "done")          # a subflow card's progress; its ``state`` is one of ``subflow.STATES``
DOC_FIELDS = ("doc_id", "type_code", "seq", "title", "doc_review_status", "status", "revision_no")
LINE_FIELDS = ("slot", "doc_type", "doc_id", "revision_no", "status", "doc_review_status", "has_body", "body_state")
# : why a card waits is an object on the run read (``stage_view.node_wait_reason``,
# ``node_approval.intervention``); ``scalar_fields`` alone dropped it, so a chat could not tell why a card stopped.
WAIT_REASON_FIELDS = ("code", "role", "stage", "seq", "detail")
INTERVENTION_FIELDS = ("kind", "reason", "stop_detail")     # stop_detail only when the loop told a cause
# the earlier attempts' uncommitted changes the card's attempt did not take (``uncarried_changes``).
UNCARRIED_FIELDS = ("attempts", "files", "unknown")
UNDRAWN_TYPES = frozenset().union(*(canvas_mapping.COLLAPSE_GROUPS[g] for g in canvas_mapping.UNDRAWN_GROUPS))
UNDRAWN_NOTE = ("A conversation of this Flow, not a card: the user's Canvas does not show it. Do not count it as a card or "
                "tell the user where it stands.")
# the last run of a command card: how it ended and when. The output of a command may hold a secret and is never sent.
COMMAND_RUN_FIELDS = ("command_run_id", "run_no", "status", "total", "succeeded", "stopped_at", "current", "trigger",
                      "started_at", "finished_at")


def scalar_fields(row, fields):
    return {k: row[k] for k in fields if k in row and (row[k] is None or isinstance(row[k], (str, int, float, bool)))}


def document(row, allowed):
    return scalar_fields(row, DOC_FIELDS) if row and row.get("doc_id") in allowed else None


def node_run(row, allowed):
    if not row:
        return None
    out = scalar_fields(row, NODE_RUN_FIELDS)
    for key in ("result_doc_id", "instruction_doc_id"):
        out[key] = row.get(key) if row.get(key) in allowed else None
    for key, fields in (("wait_reason", WAIT_REASON_FIELDS), ("intervention", INTERVENTION_FIELDS),
                        ("uncarried_changes", UNCARRIED_FIELDS)):
        value = row.get(key)
        out[key] = scalar_fields(value, fields) if isinstance(value, dict) else None
    return out


def commands(row):
    """``{"commands": {count, first, last_run}}`` of a command card; empty for any other card. The block is null when it
    could not be read."""
    if "commands" not in row:
        return {}
    block = row["commands"]
    if not isinstance(block, dict):
        return {"commands": None}
    last = block.get("last_run")
    return {"commands": {**scalar_fields(block, ("count", "first")),
                         "last_run": scalar_fields(last, COMMAND_RUN_FIELDS) if isinstance(last, dict) else None}}


def run_view(row, scope, allowed):
    if row is None:
        return None
    if scope.run_id and row["run_id"] != scope.run_id:
        authz.refuse()
    out = scalar_fields(row, RUN_FIELDS)
    for key in ("open_node_keys", "pending_node_keys"):
        out[key] = [n for n in row.get(key, []) if scope.node_key is None or n == scope.node_key]
    if "node_runs" in row:
        out["node_runs"] = [node_run(n, allowed) for n in row["node_runs"]
                            if scope.node_key is None or n["node_key"] == scope.node_key]
    return out


def _canvas_raw(scope, group, snap, allowed, view, subflow=None, every_canvas=False):
    """The canvas projection of the bound Flow, read without its write-capable preparation (shared by canvas and
    context). The main canvas, the inside of ``subflow``, or with ``every_canvas`` every card of the Flow."""
    protected = protected_ids(snap.rows)
    ident = IdentityResult(snap, keys_from_record(snap.rows, layout_store.identity_record(scope.flow_id), protected),
                           protected, sequence_tag_of(snap))
    # _read is the same projection used by read_canvas, without its write-capable preparation.
    return canvas_service._read(group, None, ident, view, None,
                                lookup=lambda ids: {k: v for k, v in snap.docs_by_id.items() if k in ids and k in allowed},
                                subflow=subflow, every_canvas=every_canvas)


def canvas_node(row, allowed):
    """One node of the AI canvas read, from a ``_canvas_raw`` row."""
    out = scalar_fields(row, NODE_FIELDS)
    out["card_ref"] = row.get("card_ref")       # display id (F77-12 forms) as stored; this read assigns none
    out["card_name"] = display_names.card_name(out["card_ref"], out.get("title"))   # F77-12(card title)
    out["document"] = document(row.get("document"), allowed)
    out["node_run"] = node_run(row.get("node_run"), allowed)
    out["card_documents"] = [scalar_fields(line, LINE_FIELDS) for line in row.get("card_documents", [])
                             if not line.get("doc_id") or line["doc_id"] in allowed]
    out["editable"] = {"structure": False, "position": False, "title": False}
    out.update(scalar_fields(row, SUBFLOW_FIELDS))
    out.update(commands(row))
    if canvas_mapping.normalize_type(out.get("doc_type")) in UNDRAWN_TYPES:
        out["note"] = UNDRAWN_NOTE
    return out


def _node(scope, group, snap, allowed, view, node_key, meta):
    """One card: its context entry (``card``) and its canvas node (``canvas``); no layout, slots or edges."""
    raw = _canvas_raw(scope, group, snap, allowed, view, every_canvas=True)
    row = next((r for r in raw["nodes"] if r["node_key"] == node_key), None)
    if row is None:
        authz.refuse("node_not_found", 404)
    body = {**meta, "flow_ref": raw.get("flow_ref"), "flow_name": display_names.flow_name(scope.flow_id, group.get("title")),
            "naming": display_names.NAMING_RULE, "projection": raw["projection"], "view": raw["view"]}
    if scope.node_key:
        body["scope_limited"] = True
    body["card"] = context.detail(scope, snap, allowed, raw, row)
    if scope.node_key and row.get("node_run"):
        # a pending merge names the card it waits behind (another card's node_key): not for a card worker
        row = {**row, "node_run": {k: v for k, v in row["node_run"].items() if k != "integration_blocked_by"}}
    body["canvas"] = canvas_node(row, allowed)
    return body


def _read(scope, group, resource, view, node_key=None, subflow=None):
    snap = read_snapshot(scope.flow_id)
    allowed = {d["doc_id"] for d in snap.documents
               if d.get("group_id") == scope.flow_id and d.get("project_id") == scope.project_id}
    snap.documents = [d for d in snap.documents if d.get("doc_id") in allowed]
    meta = {"flow_id": scope.flow_id, "project_id": scope.project_id,
            "scope": {"kind": "node" if scope.node_key else "group", "node_key": scope.node_key,
                      "attempt_id": scope.attempt_id}}
    if scope.chat_mode is not None:
        meta["chat_mode"] = scope.chat_mode
    if resource == "current":
        row = run_store.current_run(scope.flow_id)
        payload = run_service.get_run(row["run_id"])["run"] if row else None
        return {**meta, "run": run_view(payload, scope, allowed)}
    if resource == "context":
        # The same projection, read for the whole-Flow picture the chat reads (cards, places, delete answers).
        return context.build(scope, group, snap, allowed, _canvas_raw(scope, group, snap, allowed, view, subflow), meta,
                             lambda: _canvas_raw(scope, group, snap, allowed, view, every_canvas=True)["nodes"])
    if resource == "node":
        return _node(scope, group, snap, allowed, view, node_key, meta)
    meta["flow"] = {key: group.get(key) for key in
                    ("title", "module", "status", "created_at", "updated_at")}
    # a card worker finds its own card on whichever canvas it is
    raw = _canvas_raw(scope, group, snap, allowed, view, subflow, every_canvas=bool(scope.node_key))
    nodes = []
    for row in raw["nodes"]:
        if scope.node_key and row["node_key"] != scope.node_key:
            continue
        if summary.is_summary(row, raw.get("run")):
            # the card detail read answers the rest of the card
            nodes.append({"node_key": row["node_key"], "card_ref": row.get("card_ref"),
                          "card_name": display_names.card_name(row.get("card_ref"), row.get("title")),
                          "state": row.get("state"),
                          "card_documents": [{"slot": line.get("slot"), "doc_id": line.get("doc_id")}
                                             for line in row.get("card_documents") or []
                                             if not line.get("doc_id") or line["doc_id"] in allowed],
                          **commands(row), "summary": True})
            continue
        nodes.append(canvas_node(row, allowed))
    if scope.node_key and not nodes:
        authz.refuse("node_not_found", 404)
    keys = {n["node_key"] for n in nodes}
    edges = [{**scalar_fields(e, ("edge_id", "edge_class", "origin", "source", "target", "relation")), "editable": False}
             for e in raw["edges"] if e.get("source") in keys and e.get("target") in keys]
    return {**meta, "flow_ref": raw.get("flow_ref"), "flow_name": display_names.flow_name(scope.flow_id, group.get("title")),
            "naming": display_names.NAMING_RULE, "projection": raw["projection"], "view": raw["view"],
            "graph": {"latest_revision_no": raw["graph"].get("latest_revision_no")} if not scope.node_key else None,
            "nodes": nodes, "edges": edges, "external_relations": [],
            "run": run_view(raw.get("run"), scope, allowed),
            **({"subflow": raw["subflow"]} if raw.get("subflow") else {})}


def read(token, flow_id, resource, view=None, run_hint=None, node_key=None, subflow=None):
    scope, group = authz.authorize(token, flow_id, run_hint)
    if resource not in ("canvas", "current", "context", "node") or view not in (None, "revision", "latest"):
        authz.refuse("invalid_request", 422)
    if subflow is not None and (resource not in ("canvas", "context") or not isinstance(subflow, str) or not subflow):
        authz.refuse("invalid_request", 422)
    if subflow is not None and scope.node_key:
        # A card worker sees only its own card, whichever canvas it is on.
        authz.refuse("flow_access_denied")
    if resource == "context" and scope.node_key:
        # A card worker sees only its own card; the context names the neighbours of every card.
        authz.refuse("flow_access_denied")
    if resource == "node" and scope.node_key and node_key != scope.node_key:
        # Before the read: another card is refused the same whether it exists or not.
        authz.refuse("flow_access_denied")
    if scope.node_key and view not in (None, "revision"):
        authz.refuse("flow_access_denied")
    selected = view or ("revision" if scope.node_key else "latest")
    body = with_read_snapshot(lambda: _read(scope, group, resource, selected, node_key, subflow))
    # Outside the snapshot: cancellation, rotation and RBAC revocation during projection discard the result.
    authz.recheck(scope, run_hint)
    return body
