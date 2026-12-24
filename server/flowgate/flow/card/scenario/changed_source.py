"""What a changed source means for the cases a test card already ran: the ones that have to run again
(``service_base.RERUN_SOURCE``), and what changed since the runs whose pass is kept (``service_base.pass_kept``).

The execution AI's request tells both (``direct_mention``, through ``ai_run_ports.source_changes``): the AI runs every
case of the first kind again, and of the second only those it finds the change concerns.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from flowgate.ai.source import source_fingerprint
from flowgate.delivery.gate import run_folders
from flowgate.delivery.verify.repository import scenario_store as store
from flowgate.delivery.verify.runs import basis as test_basis
from flowgate.flow.card.scenario import service_base
from flowgate.flow.graph.ports import graph_source_hooks

_log = logging.getLogger(__name__)


def source_changes(scenario: dict) -> dict:
    """``{"due": [case], "kept": [group]}``, both in the scenario's order; a case is ``{"case_id", "case_label"}``.
    ``due``: the cases that have to run again because their source changed, a fail or a broken run still shown included.
    ``kept``: the cases whose pass is kept on a changed source, those run on one commit together: ``{"cases",
    "source_commit", "paths", "partial"}``. ``paths`` are the files that differ between that commit and the tree the
    cases are judged on now, as that tree is measured (uncommitted changes and files Git ignores included); None when
    they cannot be told. ``partial``: a run was made on other files than the commit holds, so a file may be missing.
    Both are empty when no source changed; without a finished run nothing is measured."""
    cases = [case for case in store.list_cases(scenario["scenario_id"])
             if (service_base.latest_run(case) or {"state": "running"})["state"] != "running"]
    if not cases:
        return {"due": [], "kept": []}
    states = service_base.case_states(scenario, cases, measure=True)
    due = [_named(case) for case in cases if states[case["case_id"]]["rerun_reason"] == service_base.RERUN_SOURCE]
    doc, trees, groups = service_base.anchor_of(scenario), {}, {}
    for case in cases:
        if not service_base.pass_kept(states[case["case_id"]]):
            continue
        run = store.get_run(states[case["case_id"]]["exec_id"])
        commit = str(run.get("source_commit") or "").strip().lower() or None
        group = groups.setdefault((_tree(doc, run, trees), commit), {"cases": [], "ran_on": set()})
        group["cases"].append(_named(case))
        group["ran_on"].add(((run.get("basis_detail") or {}).get("source") or {}).get("content_fingerprint"))
    return {"due": due, "kept": [_since(doc, tree, commit, group) for (tree, commit), group in groups.items()]}


def _named(case: dict) -> dict:
    return {"case_id": case["case_id"], "case_label": case["case_label"]}


def _tree(doc: dict, run: dict, trees: dict) -> Optional[Path]:
    """The tree the run is judged on now, looked for once per card token; None when it cannot be found."""
    detail = run.get("basis_detail") or {}
    key = (detail.get("binding") or {}).get("execution_token_id")
    if key not in trees:
        try:
            trees[key] = test_basis.run_tree(doc, detail, graph_source_hooks.judged_source)
        except Exception:  # noqa: BLE001 -- the request says that the files cannot be told
            _log.warning("no tree to compare with for run %s", run["exec_id"], exc_info=True)
            trees[key] = None
    return trees[key]


def _since(doc: dict, tree: Optional[Path], commit: Optional[str], group: dict) -> dict:
    """One ``kept`` group. ``paths`` is None also when no file is found: the source did change. Of a run's own files
    only the fingerprint is kept: when it is not the commit's, the commit does not tell all of what the run was made
    on."""
    paths, partial = None, True
    if tree is not None and commit is not None:
        try:
            before = source_fingerprint.measured_commit(source_fingerprint.CommitTree(
                repo=tree, commit=commit, tmp_root=run_folders.tmp_root(doc["project_id"], doc["group_id"])))
            paths = source_fingerprint.changed_since(tree, before) or None
            partial = group["ran_on"] != {before["content_fingerprint"]}
        except Exception:  # noqa: BLE001 -- the request says that the files cannot be told
            _log.warning("changed files not listed since %s", commit, exc_info=True)
    return {"cases": group["cases"], "source_commit": commit, "paths": paths, "partial": partial}
