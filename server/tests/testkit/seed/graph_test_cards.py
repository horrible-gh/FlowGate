"""Persisted test-card merge and workspace states for Graph regression tests."""
from dataclasses import dataclass
import json

import pytest

from testkit import git
from testkit.seed import documents, flow_card, flow_graph, flow_graph_release as states


@dataclass
class GraphCards:
    flow: dict
    run_id: str
    keys: dict
    nodes: dict
    user: dict
    store: object

    @property
    def flow_id(self):
        return self.flow["group_id"]

    @property
    def project_id(self):
        return self.flow["project_id"]

    def run_status(self, status):
        self.store._execute("UPDATE graph_runs SET status = ? WHERE run_id = ?", [status, self.run_id])

    def attempt(self, alias, *, status="active", integration=None, reason=None,
                input_commit="c0ffee", result_commit=None, approved=False, attempt_id=None, prepared=True, line=None):
        from flowgate.flow.card.completion import completion
        from flowgate.flow.graph.run.execution import workspace
        from flowgate.flow.graph.store import run_store

        key = self.keys[alias]
        attempt_id = attempt_id or states.started(self.run_id, key, "review")
        # A historic ended attempt can coexist with the current attempt of the same node.
        if workspace.attempt(attempt_id) is None:
            self.store._execute(
                "INSERT INTO graph_node_attempts (attempt_id, run_id, node_key, revision_no, status, created_at) "
                "VALUES (?, ?, ?, 1, ?, ?)", [attempt_id, self.run_id, key, status, "2026-01-01T00:00:00Z"])
        self.store._execute(
            "UPDATE graph_node_attempts SET status = ?, active_node_key = ?, input_commit = ?, "
            "result_commit = ?, integration_status = ?, integration_reason = ? WHERE attempt_id = ?",
            [status, key if status == "active" else None, input_commit, result_commit, integration, reason, attempt_id])
        if status == "ended":
            states.set_status(self.run_id, key, "done")
        if prepared:
            run = run_store.run_by_id(self.run_id)
            seq = run["last_event_seq"] + 1
            run_store.append_event(self.run_id, seq, "graph_run_status_changed",
                                   {"attempt_id": attempt_id, "mode": "worktree", "input_commit": input_commit,
                                    **(line or {})},
                                   node_key=None, from_status=run["status"], to_status=run["status"],
                                   cause=workspace.CAUSE, result_doc_id=None, canvas_state=None,
                                   actor_user_id=None, reason="worktree")
        if approved:
            # The original completion was recorded but its approval is still held for integration.
            node = {**self.nodes[key], "node_key": key}
            slot = "scenario" if alias.startswith("ts") else "instruction"
            doc = flow_card.line_document(self.flow, node, slot)
            assert doc is not None
            self.store._execute("UPDATE documents SET doc_review_status = 'approved' WHERE doc_id = ?",
                                [doc["doc_id"]])
            self.store._execute(
                "UPDATE graph_node_runs SET status = 'review', stage = NULL, result_doc_id = ? "
                "WHERE run_id = ? AND node_key = ?", [doc["doc_id"], self.run_id, key])
            completion.record(self.flow_id, self.run_id, key, attempt_id, doc["doc_id"],
                              cause=completion.NO_REVIEW_SUBMITTED, actor_kind=completion.SYSTEM,
                              actor_id=completion.SYSTEM_ACTOR_ID, requested_by=self.user["user_id"],
                              revision_no=doc.get("revision_no"))
        return attempt_id

    def attempt_token(self, alias, attempt_id):
        """A card token mapped to the attempt, as its source hooks read it."""
        token_id = "tok_" + attempt_id
        self.store._execute(
            "INSERT INTO graph_run_token_map (token_id, run_id, node_key, attempt_id, map_kind, mapped_at) "
            "VALUES (?, ?, ?, ?, 'attempt', ?)",
            [token_id, self.run_id, self.keys[alias], attempt_id, "2026-01-01T00:00:00Z"])
        return {"token_id": token_id, "project": self.project_id, "group_id": self.flow_id}

    def set_result(self, attempt_id, integration, reason=None, result_commit=None):
        self.store._execute(
            "UPDATE graph_node_attempts SET integration_status = ?, integration_reason = ?, result_commit = ? "
            "WHERE attempt_id = ?", [integration, reason, result_commit, attempt_id])

    def events(self, cause, attempt_id=None):
        from flowgate.flow.graph.store import run_store

        rows = [json.loads(row["payload_json"]) for row in run_store.events(self.run_id) if row["cause"] == cause]
        return [row for row in rows if attempt_id is None or row.get("attempt_id") == attempt_id]


def make_graph(flow, user, store):
    def card(alias, doc_type):
        return {"alias": alias, "node_type": "document", "doc_type": doc_type,
                "label": alias, "assignee": flow_graph.human(user)}

    nodes = [flow_graph.root("root"), card("work", "T"), card("ts", "TS"),
             card("next", "T"), card("ts_other", "TS"),
             flow_graph.card("custom", assignee=flow_graph.human(user))]
    chain = ["root", "work", "ts", "next", "ts_other", "custom"]
    documents.create_document(flow, user, type_code="R", title="Requirement")
    graph = flow_graph.confirm(flow, user, nodes, list(zip(chain, chain[1:])))
    keys = graph["keys"]
    run_id = flow_graph.start(flow, user)["run_id"]
    states.ran(run_id, keys.values())
    return GraphCards(flow, run_id, keys, {keys[node["alias"]]: node for node in nodes}, user, store)


@pytest.fixture
def graph_cards(flow, admin_user, store):
    return make_graph(flow, admin_user, store)


@dataclass
class WorktreeWorld:
    graph: GraphCards
    repo: object
    base: str

    def prepare(self, attempt_id, node_key, *, status="ended", integration_status=None):
        """Seed the on-disk state left by a completed workspace preparation."""
        from flowgate.flow.graph.run.execution import workspace

        self.graph.attempt(node_key, status=status, integration=integration_status,
                           input_commit=self.base, attempt_id=attempt_id)
        row = workspace.attempt(attempt_id)
        directory, root, _ = workspace.location(row, self.graph.project_id)
        directory.mkdir(parents=True)
        ref = workspace.ATTEMPT_REF_PREFIX + workspace.merge_target.workspace_key(attempt_id)
        common = git.run(["rev-parse", "--path-format=absolute", "--git-common-dir"], self.repo)
        marker = {"owner": "graph_node_attempt", "attempt_id": attempt_id,
                  "project_id": self.graph.project_id, "group_id": self.graph.flow_id,
                  "ref": ref, "input_commit": self.base, "repository": str(self.repo), "common_dir": common}
        (directory / workspace.merge_target.OWNER_MARKER).write_text(json.dumps(marker), encoding="utf-8")
        git.run(["update-ref", ref, self.base], self.repo)
        git.run(["worktree", "add", "-q", "--detach", str(root), ref], self.repo)
        return directory, root, ref

    def start_execution(self, attempt_id):
        # The old attempt ended while its execution ledger still has a live row.
        self.graph.store._execute(
            "INSERT INTO graph_attempt_runs (exec_id, attempt_id, run_id, kind, status, created_at, request_json) "
            "VALUES (?, ?, ?, 'write', 'running', ?, ?)",
            ["exec_" + attempt_id, attempt_id, self.graph.run_id, "2026-01-01T00:00:00Z", "{}"])

    def preserved(self, attempt_id):
        from flowgate.flow.graph.run.execution import workspace

        return [entry["reason"] for entry in self.graph.events(workspace.CAUSE, attempt_id)
                if entry.get("mode") == workspace.PRESERVED]

    @property
    def events(self):
        from flowgate.flow.graph.run.execution import workspace

        return [entry for entry in self.graph.events(workspace.CAUSE) if entry.get("mode") != "worktree"]


@pytest.fixture
def world(graph_cards, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git.run(["init", "-q", "-b", "main"], repo)
    (repo / "app.txt").write_text("v1\n", encoding="utf-8")
    git.run(["add", "app.txt"], repo)
    git.run(["commit", "-q", "-m", "base"], repo)
    return WorktreeWorld(graph_cards, repo, git.run(["rev-parse", "HEAD"], repo))


def git_slot(graph, git_remote):
    """Configure a real group worktree for a previously recorded result."""
    from flowgate.infra.git import config
    from flowgate.infra.git.worktree import service
    from flowgate.workspace.project.repository import projects
    from testkit.seed.infra_git import Slot

    remote = git_remote()
    config.save_config(graph.project_id, {"repo_url": remote.bare.as_uri(), "provider": "generic",
                                        "base_branch": "main", "enabled": True})
    slot = Slot(remote, projects.get_by_id(graph.project_id), graph.flow)
    assert service.ensure_worktree(slot.project_id, "none", slot.group_id) == "ok"
    return slot
