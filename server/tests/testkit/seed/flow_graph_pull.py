"""The upstream branch pulled into a Flow with Git, and the cards of source changes no card made, as the server
records them.

    pulls = flow_graph_pull.Pulls(client, flow, folder, remote)     # ``folder``: the Flow's worktree
    work = flow_graph_pull.begin(flow, user, ["r a t c s"], pulls=["t"])
    work.finish("a", {"a.txt": "a\\n"})
    pulls.upstream("one.txt", "one\\n")              # another Flow's work reaches the upstream branch
    with pulls.card(work, "t"):                     # t holds what the pull inside brings in
        pulls.button()
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass

from testkit import git
from testkit.seed import flow_graph_work, source_cards
from testkit.seed.flow_graph_rewind import head


def begin(flow: dict, user: dict, main, *, pulls=(), chats=()):
    """``flow_graph_work.begin`` with the work cards ``pulls`` / ``chats`` to be the server's own cards (``MarkedWork``)."""
    from flowgate.flow.graph.model import graph_model

    work = MarkedWork(flow, user, flow_graph_work.confirmed(flow, user, main))
    work.palettes = {**dict.fromkeys(pulls, graph_model.BASE_PULL_PALETTE_ID),
                     **dict.fromkeys(chats, graph_model.CHAT_WORK_PALETTE_ID)}
    work.start()
    return work


class MarkedWork(flow_graph_work.Work):
    """``palettes``: the server's own cards by alias. The server would run such a card as soon as it opened, so each is
    marked once ``Pulls.card`` finished it."""

    def mark(self, alias: str) -> None:
        from flowgate.infra.db.connection import get_store

        get_store()._execute("UPDATE graph_revision_nodes SET palette_item_id = ? WHERE group_id = ? AND node_key = ?",
                             [self.palettes[alias], self.flow_id, self.keys[alias]])


def files_of(folder, tree: str) -> dict[str, str]:
    """``{name: content}`` of the text files of a commit or tree."""
    names = git.run(["ls-tree", "--name-only", tree], folder).split()
    return {name: git.run(["show", f"{tree}:{name}"], folder) + "\n" for name in names if name.endswith(".txt")}


@dataclass
class Pulls:
    client: object
    flow: dict
    folder: object
    remote: object

    def upstream(self, name: str, text: str) -> str:
        from testkit.seed import delivery_gate

        return delivery_gate.remote_commit(self.remote, "main", name, text)

    # -- the pull ----------------------------------------------------------------------------------------------------

    def button(self, status: str = "updated") -> None:
        """The pull button of the screen. No card is made of the pull: the test has its own (``card``)."""
        with self._without_a_card():
            response = self.client.post(f"/api/v1/groups/{self.flow['group_id']}/git/worktree/update-from-base")
        if response.status_code != 200 or response.json()["result"]["status"] != status:
            raise AssertionError(response.json())

    def resolve(self, files: dict[str, str]) -> None:
        """The conflict the button stopped at, resolved and committed."""
        from flowgate.delivery.gate.merge import conflict
        from flowgate.delivery.gate.repository import git_integration

        merge_id = int(git_integration.get_open_session_by_group(self.flow["group_id"])["merge_id"])
        with self._without_a_card():
            conflict.resolve_conflicts(self.flow["group_id"], merge_id,
                                       [{"path": path, "content": text} for path, text in files.items()], True)
        if git_integration.get_session(merge_id)["status"] != "done":
            raise AssertionError("the update was not committed")

    @contextmanager
    def _without_a_card(self):
        from flowgate.infra.db.connection import get_store

        with source_cards.pull_not_followed():
            yield
        get_store()._execute("DELETE FROM operation_job WHERE group_id = ? AND kind = 'source_card_create'",
                             [self.flow["group_id"]])

    def chat(self, *, forward: bool = False) -> None:
        """The pull a chat makes with Git itself: nothing records where the upstream stood."""
        git.run(["fetch", "origin"], self.folder)
        git.run(["merge", "--ff-only" if forward else "--no-ff", "origin/main"], self.folder)

    def recorded(self) -> str | None:
        """The recorded upstream commit of the last pull."""
        from flowgate.delivery.gate.repository import git_integration

        return git_integration.get_state(self.flow["group_id"])["work_base_sync_sha"]

    def merged(self) -> dict[str, str]:
        """The files of the upstream branch if the Flow were merged into it now."""
        git.run(["fetch", "origin"], self.folder)
        return files_of(self.folder, git.run(["merge-tree", "--write-tree", "origin/main", "HEAD"], self.folder))

    # -- the cards ---------------------------------------------------------------------------------------------------

    @contextmanager
    def card(self, work, alias: str, *, forward: bool = False, resolved: bool = False, chat: bool = False):
        """The open card ``alias`` is done with the commits made inside. ``chat``: a chat's own commits, else a pull."""
        from flowgate.delivery.report.reflection import record
        from flowgate.flow.graph.time_machine import branch_move
        from flowgate.infra.db.connection import get_store

        before = head(self.folder)
        yield
        after = head(self.folder)
        work.finish(alias, {})                              # the run goes on; what it recorded is replaced below
        attempt_id = work.attempt(alias)["attempt_id"]
        store, named = get_store(), {"group_id": work.flow_id, "node_key": work.keys[alias], "attempt_id": attempt_id}
        store._execute(
            "UPDATE graph_node_attempts SET input_commit = ?, result_commit = ?, integrated_commit = ?, "
            "integration_status = 'integrated', integration_reason = ? WHERE attempt_id = ?",
            [before, after, after, branch_move.FAST_FORWARD_REASON if forward else None, attempt_id])
        store._execute("UPDATE tr_commit_ledger SET state = 'live', commit_sha = ?, skip_reason = NULL WHERE attempt_id = ?",
                       [after, attempt_id])
        if chat:
            made = [record.record_direct_commit(commit_sha=sha, **named)
                    for sha in git.run(["rev-list", "--reverse", f"{before}..{after}"], self.folder).split()]
        else:
            made = [record.record_pull_commit(commit_sha=after, before_sha=before if forward else None,
                                              resolved=resolved, **named)]
        if not made or not all(view["recorded"] for view in made):
            raise AssertionError(made)
        work.mark(alias)


def published(client, work) -> set[str]:
    """The cards the run tells as merged into the upstream or pushed."""
    response = client.get(f"/api/v1/runs/{work.run_id}")
    if response.status_code != 200:
        raise AssertionError(response.json())
    names = {key: alias for alias, key in work.keys.items()}
    return {names[row["node_key"]] for row in response.json()["run"]["node_runs"] if row["already_published"]}
