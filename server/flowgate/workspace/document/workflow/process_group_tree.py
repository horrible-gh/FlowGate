"""FlowGate — Group tree queries of the process flow service.

Split out of ``process.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import os
import sqlite3
import time
from typing import Any

import sqlalchemy as sa

from flowgate.infra import db
from flowgate.infra.db import tables
from flowgate.workspace.project.repository import projects as db_projects
from flowgate.workspace.document.core.roots.live import is_live_root as _is_live_root
from flowgate.workspace.document.repository.document_type_labels import get_type_name
import LogAssist.log as perf_log
from flowgate.workspace.document.workflow.process_groups import _GROUP_DISCARD_TYPE


def get_group_tree(project_id: str, visible_group_ids: set[str] | None = None, *, include_archived: bool = False) -> dict:
    """Return the project's document tree.

    Following the prototype document-explorer structure, return the
    project -> module -> group -> document hierarchy as a flat node list.
    """
    _tree_started = time.perf_counter()
    # Query the group list (based on the main DB)
    groups = db.get_groups_by_projects([project_id])
    # every Flow of a Group (live `groups` row), archived or discarded
    # alike, counted before any visibility filter. The Group menu shows it ahead of a delete, which
    # only an empty Group allows (the DELETE route makes the final call).
    flow_totals: dict[str, int] = {}
    for _row in groups:
        _label = (dict(_row).get("module") or "").strip() or "none"
        flow_totals[_label] = flow_totals.get(_label, 0) + 1
    # a v0.2 Group (module) can be display-archived through its
    # project_modules row. Hidden by default together with its Flows and their documents; with
    # include_archived the module node is kept and marked `archived`. Nothing is written here.
    try:
        pm_rows = [dict(row) for row in db.get_project_modules(project_id)]
    except Exception:
        pm_rows = []  # Defensive handling for missing tables, etc.
    archived_modules = {
        ((row.get("name") or "").strip() or "none"): row
        for row in pm_rows if row.get("archived_at") is not None
    }
    # Keep all ids known before filtering, so hidden documents never become orphans.
    archive_hidden = set()
    if not include_archived:
        children = {}
        for row in groups:
            children.setdefault(dict(row).get("parent_id"), []).append(dict(row)["group_id"])
        stack = [dict(row)["group_id"] for row in groups
                 if dict(row).get("archived_at") is not None
                 or ((dict(row).get("module") or "").strip() or "none") in archived_modules]
        while stack:
            gid = stack.pop()
            if gid in archive_hidden:
                continue
            archive_hidden.add(gid)
            stack.extend(children.get(gid, ()))
    if visible_group_ids is not None:
        perf_log.debug(f"group_tree_fast stage=groups_modules project_id={project_id} elapsed_ms={(time.perf_counter() - _tree_started) * 1000:.3f}")
    _stage_started = time.perf_counter()

    # this tree used to issue one documents query per group
    # plus one 'created'-event memo_file query per document (≈ 2 + G + D queries
    # per load — thousands on a real project, ruinous against a remote DB).
    # Batch all three lookups upfront so a tree load stays at a handful of
    # queries regardless of tree size.
    #
    # batching alone traded query count for bind-parameter
    # count — the three batched lookups passed the project's whole group list and
    # whole doc_id list as IN(...) parameters (thousands of %s per tree load, and
    # still growing linearly with the project). Every one of those lists WAS the
    # project, so `project_id = ?` expresses the same filter with one parameter,
    # and the grouped/orphan split moves to Python below.
    group_ids = [dict(g)["group_id"] for g in groups]
    known_group_ids = set(group_ids)
    if visible_group_ids is None:
        all_tree_docs = [dict(d) for d in db.get_docs_for_tree_by_project(project_id)]
    else:
        all_tree_docs = [dict(d) for d in db.get_docs_for_hidden_tree(project_id, visible_group_ids)]
        groups = [g for g in groups if dict(g)["group_id"] in visible_group_ids]
        group_ids = [dict(g)["group_id"] for g in groups]
        perf_log.debug(f"group_tree_fast stage=visible_docs project_id={project_id} rows={len(all_tree_docs)} elapsed_ms={(time.perf_counter() - _stage_started) * 1000:.3f}")
    groups = [g for g in groups if dict(g)["group_id"] not in archive_hidden]
    group_ids = [dict(g)["group_id"] for g in groups]
    all_tree_docs = [d for d in all_tree_docs if d.get("group_id") not in archive_hidden]
    _stage_started = time.perf_counter()
    try:
        if visible_group_ids is None:
            memo_files = db.get_created_memo_files_map_by_project(project_id)
        else:
            memo_files = db.get_created_memo_files_map_by_doc_ids(
                [doc["doc_id"] for doc in all_tree_docs]
            )
    except Exception:
        memo_files = {}
    if visible_group_ids is not None:
        perf_log.debug(f"group_tree_fast stage=memo_map project_id={project_id} rows={len(memo_files)} elapsed_ms={(time.perf_counter() - _stage_started) * 1000:.3f}")
    _stage_started = time.perf_counter()

    def _by_doc_id_desc(rows: list[dict]) -> list[dict]:
        return sorted(rows, key=lambda d: d.get("doc_id") or "", reverse=True)

    # Reproduces the ordering the replaced queries applied:
    #   grouped -> ORDER BY group_id, doc_id DESC (per-group list: doc_id DESC)
    #   orphans -> ORDER BY module, doc_id DESC   (NULL module first, as in SQL)
    docs_by_group: dict[str, list[dict]] = {gid: [] for gid in group_ids}
    orphan_docs: list[dict] = []
    for doc in all_tree_docs:
        doc_group_id = doc.get("group_id")
        if doc_group_id in known_group_ids:
            if doc_group_id in docs_by_group:
                docs_by_group[doc_group_id].append(doc)
        else:
            orphan_docs.append(doc)
    for _gid, _docs in docs_by_group.items():
        docs_by_group[_gid] = _by_doc_id_desc(_docs)
    if archived_modules and not include_archived:
        orphan_docs = [d for d in orphan_docs
                       if ((d.get("module") or "").strip() or "none") not in archived_modules]
    orphan_docs = sorted(
        _by_doc_id_desc(orphan_docs),
        key=lambda d: (d.get("module") is not None, d.get("module") or ""),
    )
    if visible_group_ids is not None:
        perf_log.debug(f"group_tree_fast stage=grouping_sort project_id={project_id} elapsed_ms={(time.perf_counter() - _stage_started) * 1000:.3f}")
    _stage_started = time.perf_counter()

    # Fixed column names from the main DB schema
    doc_type_col = "type_code"
    doc_file_col = "file_path"

    def _lookup_project(project_key: str) -> dict | None:
        try:
            row = db_projects.get_by_id(project_key)
            if row:
                return row
        except Exception:
            pass

        server_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
        candidate_paths = [
            os.path.join(server_dir, "flowgate.db"),
            os.path.abspath("flowgate.db"),
        ]
        seen_paths: set[str] = set()
        for db_path in candidate_paths:
            db_path = os.path.normpath(db_path)
            if db_path in seen_paths or not os.path.exists(db_path):
                continue
            seen_paths.add(db_path)
            try:
                with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as project_conn:
                    project_conn.row_factory = sqlite3.Row
                    has_projects = project_conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='projects'"
                    ).fetchone()
                    if not has_projects:
                        continue
                    row = project_conn.execute(
                        "SELECT * FROM projects WHERE project_id = ?",
                        (project_key,),
                    ).fetchone()
                    if row:
                        return dict(row)
            except sqlite3.Error:
                continue
        return None

    project_label = project_id
    project_row = _lookup_project(project_id)
    if project_row:
        project_name = (project_row.get("project_name") or "").strip()
        if project_name:
            project_label = project_name

    # `nodes` is a FLAT list and the single source of truth —
    # every node appears in it exactly once and names its parent through `parent_id`. Nodes
    # used to be appended here AND nested into their parent's `children`, so the same object
    # was serialized twice (measured on the live project: 4,210 unique ids serialized as
    # 12,169 entries — 7,959 duplicates in a 4.8 MB response). No consumer read the nested
    # copy: GroupTreeNode.vue computes its children from parent_id. Do not reintroduce a
    # `children` key on these nodes; the duplication is pure transfer/parse cost, and it is
    # what made a retry of a failed refresh so expensive.
    nodes: list[dict] = []
    project_node_id = f"project:{project_id}"
    module_nodes: dict[str, dict[str, Any]] = {}

    _dir_map = {
        "outbox": db.OUTBOX_DIR,
        "inbox": db.INBOX_DIR,
        "processed": db.PROCESSED_DIR,
        "accept": db.ACCEPT_DIR,
        "reject": db.REJECT_DIR,
        "cancelled": db.CANCELLED_DIR,
    }

    def _module_label(module: str | None) -> str:
        return (module or "").strip() or "none"

    def _module_node(module: str | None, title: str | None = None) -> dict[str, Any]:
        label = _module_label(module)
        node_id = f"module:{project_id}:{label}"
        if node_id not in module_nodes:
            # For consistency with TR556, the "none" module uses the existing all-label title
            if label == "none":
                resolved_title = "All"
            else:
                resolved_title = (title or "").strip() or label
            module_nodes[node_id] = {
                "id": node_id,
                "parent_id": project_node_id,
                "node_type": "module",
                "type_code": None,
                "number": None,
                "filename": None,
                "label": label,
                "title": resolved_title,
                "has_md": False,
                "md_path": None,
                "flow_total": flow_totals.get(label, 0),
            }
            archived_row = archived_modules.get(label)
            if archived_row is not None:
                # Only reached with include_archived (an archived module makes no node otherwise).
                module_nodes[node_id].update({
                    "archived": True,
                    "archived_at": archived_row.get("archived_at"),
                    "archived_by": archived_row.get("archived_by"),
                })
            nodes.append(module_nodes[node_id])
        return module_nodes[node_id]

    def _group_number(group_id: str) -> str | None:
        tail = group_id.rsplit(".", 1)[-1]
        return tail if tail and tail.isdigit() else None

    from flowgate.flow.card.identity.card_ids import flow_label as _flow_label   # display id, not stored

    def _build_doc_node(doc_row, parent_id: str) -> dict[str, Any]:
        doc = dict(doc_row)
        doc_id = doc["doc_id"]
        doc_type = doc.get(doc_type_col, "")
        title = doc.get("title", "")
        doc_type_label = get_type_name(doc_type)
        memo_file = memo_files.get(doc_id) or doc.get(doc_file_col)
        direction = doc.get("direction", "")
        _base_dir = _dir_map.get(direction) if direction else None
        _md_path = os.path.join(_base_dir, memo_file) if (_base_dir and memo_file) else memo_file
        return {
            "id": doc_id,
            "parent_id": parent_id,
            "node_type": "document",
            "type_code": doc_type,
            "number": doc_id.rsplit(".", 1)[-1],
            "filename": memo_file,
            "label": f"[{doc_type_label}]: {title}",
            "has_md": bool(memo_file),
            "md_path": _md_path,
            "origin_provider_name": doc.get("origin_provider_name"),
            "origin_ai_run_id": doc.get("origin_ai_run_id"),
        }

    nodes.append({
        "id": project_node_id,
        "parent_id": None,
        "node_type": "project",
        "type_code": None,
        "number": None,
        "filename": None,
        "label": project_label,
        "has_md": False,
        "md_path": None,
    })

    # Also include modules registered in the project_modules table in the tree
    # (display even when there is no group)
    try:
        for pm_row in pm_rows:
            if not include_archived and _module_label(pm_row.get("name")) in archived_modules:
                continue
            _module_node(pm_row.get("name"), title=pm_row.get("title"))
    except Exception:
        pass  # Defensive handling for missing tables, etc.

    # The subflow cards of the shown Flows. A Flow without one has no ``subflows`` key.
    from flowgate.flow.graph.ports import graph_execution_hooks
    subflows = graph_execution_hooks.call("subflow_tree", project_id, group_ids) or {}

    for group_row in groups:
        group = dict(group_row)
        group_id = group["group_id"]
        module_node = _module_node(group.get("module"))
        group_node: dict[str, Any] = {
            "id": group_id,
            "parent_id": module_node["id"],
            "node_type": "group",
            "type_code": None,
            "number": _group_number(group_id),
            "flow_label": _flow_label(group_id),
            "filename": None,
            "label": group.get("title", group_id),
            "has_md": False,
            "md_path": None,
            "is_final_approved": False,
            "is_discarded": False,
            "archived_at": group.get("archived_at"),
            "archived_by": group.get("archived_by"),
            "archive_restored_at": group.get("archive_restored_at"),
        }
        if subflows.get(group_id):
            group_node["subflows"] = subflows[group_id]
        nodes.append(group_node)

        docs = docs_by_group.get(group_id, [])

        # A group is final-approved when the R/B document that owns its workflow has
        # reached wf_done. This reuses the docs already fetched above so no extra
        # query is issued. Reuses the single source of truth: the final-approval AC
        # flipping the R doc to wf_done.
        #
        # A group is discarded when it carries a file-less DC (discard) record —
        # the AC-symmetric derivation (.0008 review r2 #5). The explorer hides
        # discarded groups by default, mirroring the final-approved hide toggle.
        for doc_row in docs:
            doc = dict(doc_row)
            if _is_live_root(doc) and doc.get("doc_review_status") == "wf_done":    # 
                group_node["is_final_approved"] = True
            if doc.get("type_code") == _GROUP_DISCARD_TYPE:
                group_node["is_discarded"] = True

        for doc_row in docs:
            nodes.append(_build_doc_node(doc_row, group_id))

    # Handle orphan documents: include documents whose group_id is missing from
    # the groups table under the uncategorized node (fetched upfront above,
    # together with the memo_file batch)
    orphan_nodes: dict[str, dict[str, Any]] = {}
    for doc_row in orphan_docs:
        doc = dict(doc_row)
        module_node = _module_node(doc.get("module"))
        group_key = doc.get("group_id") or "__ungrouped__"
        orphan_id = f"orphan:{module_node['id']}:{group_key}"
        if orphan_id not in orphan_nodes:
            label = f"Uncategorized: {group_key}" if group_key != "__ungrouped__" else "Uncategorized"
            orphan_nodes[orphan_id] = {
                "id": orphan_id,
                "parent_id": module_node["id"],
                "node_type": "orphan",
                "type_code": None,
                "number": _group_number(group_key),
                "filename": None,
                "label": label,
                "has_md": False,
                "md_path": None,
            }
            nodes.append(orphan_nodes[orphan_id])
        nodes.append(_build_doc_node(doc, orphan_id))

    if visible_group_ids is not None:
        perf_log.debug(f"group_tree_fast stage=node_assembly project_id={project_id} nodes={len(nodes)} elapsed_ms={(time.perf_counter() - _stage_started) * 1000:.3f}")
    return {"nodes": nodes}


def get_hidden_group_tree(project_id: str, *, include_archived: bool = False) -> dict:
    """Build the legacy-pruned tree without materializing terminal documents."""
    started = time.perf_counter()
    groups_started = time.perf_counter()
    groups = [dict(row) for row in db.get_groups_by_projects([project_id])]
    perf_log.debug(f"group_tree_fast stage=groups_for_closure project_id={project_id} rows={len(groups)} elapsed_ms={(time.perf_counter() - groups_started) * 1000:.3f}")
    terminal_started = time.perf_counter()
    terminal = db.get_terminal_group_ids(project_id)
    # Restoring explicitly re-shows a completed Flow, even with include_terminal=false.
    # Discarded groups keep their original visibility semantics.
    restored = {g["group_id"] for g in groups if g.get("archive_restored_at") and not g.get("archived_at")}
    archived = {g["group_id"] for g in groups if g.get("archived_at")}
    if restored or (include_archived and archived):
        from flowgate.infra.db.connection import get_store
        documents = tables.documents.c
        discarded = {r["group_id"] for r in get_store()._fetch_all(
            sa.select(documents.group_id)
            .where(documents.project_id == project_id, documents.type_code == "DC").distinct())}
        terminal -= (restored | (archived if include_archived else set())) - discarded
    if not include_archived:
        terminal |= archived
    perf_log.debug(f"group_tree_fast stage=terminal_markers project_id={project_id} rows={len(terminal)} elapsed_ms={(time.perf_counter() - terminal_started) * 1000:.3f}")
    closure_started = time.perf_counter()
    children: dict[str, list[str]] = {}
    for group in groups:
        parent_id = group.get("parent_id")
        if parent_id:
            children.setdefault(parent_id, []).append(group["group_id"])
    hidden: set[str] = set()
    stack = list(terminal)
    while stack:
        group_id = stack.pop()
        if group_id in hidden:
            continue
        hidden.add(group_id)
        stack.extend(children.get(group_id, ()))
    visible = {group["group_id"] for group in groups} - hidden
    perf_log.debug(f"group_tree_fast stage=closure project_id={project_id} hidden_groups={len(hidden)} visible_groups={len(visible)} elapsed_ms={(time.perf_counter() - closure_started) * 1000:.3f}")
    finalization_started = time.perf_counter()
    result = (get_group_tree(project_id, visible_group_ids=visible, include_archived=True)
              if include_archived else get_group_tree(project_id, visible_group_ids=visible))
    perf_log.debug(f"group_tree_fast stage=finalization project_id={project_id} output_nodes={len(result.get('nodes') or [])} elapsed_ms={(time.perf_counter() - finalization_started) * 1000:.3f}")
    perf_log.debug(
        f"group_tree_fast project_id={project_id} include_terminal=false groups={len(groups)} "
        f"visible_groups={len(visible)} output_nodes={len(result.get('nodes') or [])} "
        f"elapsed_ms={(time.perf_counter() - started) * 1000:.3f}"
    )
    return result


def get_group_tree_overview_summary(project_id: str) -> dict:
    """Reproduce build_overview_summary from minimal document rows, without nodes."""
    started = time.perf_counter()
    rows = [dict(row) for row in db.get_tree_summary_rows(project_id)]
    groups = [dict(row) for row in db.get_groups_by_projects([project_id])]
    known_groups = {row["group_id"] for row in groups}
    grouped = {group_id: [] for group_id in known_groups}
    orphans = []
    for row in rows:
        (grouped[row.get("group_id")] if row.get("group_id") in known_groups else orphans).append(row)
    ordered_rows = []
    for group in groups:
        ordered_rows.extend(sorted(
            grouped[group["group_id"]], key=lambda row: row.get("doc_id") or "", reverse=True
        ))
    orphans = sorted(orphans, key=lambda row: row.get("doc_id") or "", reverse=True)
    ordered_rows.extend(sorted(
        orphans, key=lambda row: (row.get("module") is not None, row.get("module") or "")
    ))
    type_counts: dict[str, int] = {}
    last_by_parent: dict[str, dict] = {}
    for row in ordered_rows:
        type_code = row.get("type_code")
        if type_code:
            type_counts[type_code] = type_counts.get(type_code, 0) + 1
        group_id = row.get("group_id")
        if group_id in known_groups:
            parent_id = group_id
        else:
            module = (row.get("module") or "").strip() or "none"
            parent_id = f"orphan:module:{project_id}:{module}:{group_id or '__ungrouped__'}"
        number = (row.get("doc_id") or "").rsplit(".", 1)[-1]
        current = last_by_parent.get(parent_id)
        if current is None or number > current["number"]:
            last_by_parent[parent_id] = {"number": number, "type_code": type_code}
    working_groups = sum(
        1 for doc in last_by_parent.values()
        if doc.get("type_code") and (
            doc["type_code"] in {"T", "N", "TS"}
            or (len(doc["type_code"]) >= 2 and doc["type_code"].endswith("R"))
        )
    )
    result = {
        "total_documents": len(rows),
        "working_groups": working_groups,
        "type_distribution": [
            {"type": type_code, "count": count}
            for type_code, count in type_counts.items()
        ],
    }
    perf_log.debug(f"group_tree_fast stage=summary project_id={project_id} rows={len(rows)} elapsed_ms={(time.perf_counter() - started) * 1000:.3f}")
    return result
