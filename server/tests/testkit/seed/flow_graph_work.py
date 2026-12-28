"""A run whose cards the test finishes itself, through the services that finish a person's card.

    from testkit.seed import flow_graph_work
    work = flow_graph_work.begin(flow, user, ["r a s b"], ["start x end"])   # the run of the drawing started
    work.finish("a")                          # a's result submitted and complete: the run goes on
    work.finish("x", {"x.txt": "x\\n"})        # with Git: the files x changed, committed and merged for real

``Work`` calls the cards by the aliases of ``flow_graph.drawn``.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Work:
    flow: dict
    user: dict
    keys: dict
    run_id: str = ""

    @property
    def flow_id(self) -> str:
        return self.flow["group_id"]

    # -- commands ----------------------------------------------------------------------------------------------------

    def start(self, mode: str | None = None, subflow: str | None = None) -> dict:
        """The start command; ``subflow``: the alias of the subflow card it is for."""
        from flowgate.flow.graph.engine.run import service as run_service

        run = run_service.start_run(self.flow, self.user["user_id"], None, mode, subflow=self.keys.get(subflow))["run"]
        self.run_id = run["run_id"]
        return run

    def resume(self, mode: str | None = None, subflow: str | None = None) -> dict:
        from flowgate.flow.graph.engine.run import service as run_service

        return run_service.resume_run(self.flow, self.run_id, None, self.user["user_id"], mode,
                                      self.keys.get(subflow))["run"]

    def stop(self) -> None:
        """Stop the run while a card is being worked on (a run that only waits for a person is idle already)."""
        from flowgate.flow.graph.engine.run import service as run_service
        from testkit.seed import flow_graph_release as states

        states.held(self.run_id, "running")
        run_service.stop_run(self.flow, self.run_id, None, self.user["user_id"])

    # -- the state ---------------------------------------------------------------------------------------------------

    def states(self) -> dict[str, str]:
        """``{alias: status}`` of the cards the run has."""
        from testkit.seed import flow_graph

        names = {key: alias for alias, key in self.keys.items()}
        return {names[key]: status for key, status in flow_graph.node_states(self.run_id).items()}

    def told(self, status: str) -> set[str]:
        return {alias for alias, now in self.states().items() if now == status}

    def idle_reason(self) -> str | None:
        from testkit.seed import flow_graph

        row = flow_graph.run_row(self.run_id)
        return row["idle_reason"] if row["status"] == "idle" else row["status"]

    def opened(self) -> list[str]:
        """The cards in the order the run opened them."""
        from testkit.seed import flow_graph

        names = {key: alias for alias, key in self.keys.items()}
        return [names[key] for key, _old, new, _cause in flow_graph.run_events(self.run_id) if key and new == "open"]

    def attempt(self, alias: str) -> dict:
        """The latest attempt of the card, with its line number as ``line_no``."""
        from flowgate.flow.graph.run.execution import lines, workspace
        from flowgate.infra.db.connection import get_store

        found = get_store()._fetch_one(
            "SELECT attempt_id FROM graph_node_attempts WHERE run_id = ? AND node_key = ? "
            "ORDER BY created_at DESC, attempt_id DESC", [self.run_id, self.keys[alias]])
        row = workspace.attempt(found["attempt_id"])
        return {**row, "line_no": lines.planned(row)[0]}

    # -- the work ----------------------------------------------------------------------------------------------------

    def finish(self, alias: str, files: dict[str, str] | None = None, *, slot: str = "instruction") -> str:
        """The open card's result is submitted and complete; ``files`` (Git only) are what its work changed, ``slot``
        is the card line handed in as the result. Returns the id of the result document."""
        from flowgate.flow.card.completion import completion
        from flowgate.flow.graph.run.execution import workspace
        from flowgate.flow.graph.store import run_store

        key, project_id = self.keys[alias], self.flow["project_id"]
        attempt_id = run_store.active_attempt_id(self.run_id, key)
        if attempt_id is None:
            raise AssertionError(f"card {alias} is not being worked on: {self.states()}")
        if files is not None:
            workspace.prepare_attempt(attempt_id, project_id=project_id, group_id=self.flow_id)
            root = workspace.source_root(attempt_id, project_id=project_id, group_id=self.flow_id)
            for name, text in files.items():
                (root / name).write_text(text, encoding="utf-8")
        doc_id = self._submit(key, slot)
        completion.complete(self.flow_id, doc_id, cause=completion.NO_REVIEW_SUBMITTED, node_key=key,
                            attempt_id=attempt_id, requested_by=self.user["user_id"])
        return doc_id

    def _submit(self, key: str, slot: str) -> str:
        """The card's own document handed in with the card's token: the node is in review with it as its result."""
        from flowgate.account.identity.tokens import service as token_service
        from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
        from flowgate.flow.graph.store import run_store
        from flowgate.infra.db.connection import get_store
        from testkit.seed import flow_card, tokens

        doc = flow_card.line_document(self.flow, {"node_key": key, "node_type": "custom"}, slot)
        token = tokens.issue_worker_token(doc, self.user)
        with_flow_guard(self.flow_id, lambda: run_store.map_token(
            token["token_id"], self.run_id, key, "result", map_kind=run_store.MAP_AI_START))
        token_service.consume(token["token_id"], self.flow["project_id"], doc["doc_id"])
        store = get_store()
        store._execute("UPDATE documents SET doc_review_status = 'approved' WHERE doc_id = ?", [doc["doc_id"]])
        store._execute("UPDATE graph_node_runs SET status = 'review', stage = NULL, result_doc_id = ? "
                       "WHERE run_id = ? AND node_key = ?", [doc["doc_id"], self.run_id, key])
        return doc["doc_id"]


def confirmed(flow: dict, user: dict, main, inside=()) -> dict:
    """Write the requirement, draw the Flow (``flow_graph.drawn``) and confirm it; returns ``{alias: node_key}``."""
    from testkit.seed import documents, flow_graph

    documents.create_document(flow, user, type_code="R", title="Requirement")
    keys = flow_graph.drawn(flow, user, main, inside)
    flow_graph.confirm_stored(flow, user)
    return keys


def begin(flow: dict, user: dict, main, inside=(), mode: str | None = None, subflow: str | None = None) -> Work:
    """``confirmed`` and its run started."""
    work = Work(flow, user, confirmed(flow, user, main, inside))
    work.start(mode, subflow)
    return work
