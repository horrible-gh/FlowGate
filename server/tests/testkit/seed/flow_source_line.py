"""A line of cards with chat work and a pull in it, both cards made by the server: work -> chat -> pull -> work.

    line = flow_source_line.begin(client, flow, user, folder, remote, first={"a.txt": "a\\n"})   # card a is done
    line.chat({"two.txt": "two\\n"}, {"three.txt": "three\\n"})     # one commit each, then the chat run ends
    line.upstream("one.txt", "one\\n")
    line.pull()                                                     # the button of the screen
    line.work.start()                                               # card b opens
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass

from testkit import git
from testkit.seed import flow_graph_pull, flow_graph_rewind, flow_graph_work, source_cards

_runs = itertools.count(1)


@dataclass
class Line:
    work: flow_graph_work.Work
    pulls: flow_graph_pull.Pulls

    @property
    def folder(self):
        return self.pulls.folder

    @property
    def cards(self) -> list[dict]:
        """The cards of source changes with their states."""
        return source_cards.cards(self.work.flow)

    def texts(self) -> dict[str, str]:
        return flow_graph_rewind.texts(self.folder)

    def commits(self) -> int:
        return int(git.run(["rev-list", "--count", "HEAD"], self.folder))

    def upstream(self, name: str, text: str) -> str:
        return self.pulls.upstream(name, text)

    def _named(self, alias: str, palette: str) -> None:
        """The card just made is called ``alias`` from now on."""
        [self.work.keys[alias]] = [card["key"] for card in self.cards
                                   if card["kind"] == palette and card["key"] not in self.work.keys.values()]

    def chat(self, *commits: dict[str, str]) -> None:
        """An edit-mode chat run that commits each of ``commits``; its card is called ``chat``."""
        from flowgate.flow.graph.run.source_card import entry

        start = flow_graph_rewind.head(self.folder)
        for files in commits:
            flow_graph_rewind.chat_commit(self.folder, files)
        entry.chat_ended(self.work.flow_id, f"run-chat-{next(_runs)}", doc_id=None, start_head=start,
                         user_id=self.work.user["user_id"])
        self._named("chat", "chat_work")

    def pull(self) -> None:
        """The pull button; its card is called ``pull``."""
        response = self.pulls.client.post(f"/api/v1/groups/{self.work.flow_id}/git/worktree/update-from-base")
        if response.status_code != 200 or response.json()["result"]["status"] != "updated":
            raise AssertionError(response.json())
        self._named("pull", "base_pull")

    def resolve_pull(self, files: dict[str, str]) -> None:
        """The conflict window of a pull: every file gets the given content and the window commits."""
        from flowgate.delivery.gate.merge import conflict
        from flowgate.delivery.gate.repository import git_integration

        merge_id = int(git_integration.get_open_session_by_group(self.work.flow_id)["merge_id"])
        conflict.resolve_conflicts(self.work.flow_id, merge_id,
                                   [{"path": path, "content": text} for path, text in files.items()], True)

    def restart(self) -> None:
        """The whole Flow from its first card, in a new run."""
        from flowgate.flow.graph.run.recovery import basis, service

        flow = self.work.flow
        body = {"request_id": f"restart-request-{next(_runs):04}", "expected_context": basis.view(flow)["context"]}
        self.work.run_id = service.restart(flow, self.work.user["user_id"], body, lambda: None)["new_run_id"]


def begin(client, flow: dict, user: dict, folder, remote, *, first: dict[str, str], main: str = "r a b s") -> Line:
    """The run of ``main`` stands still after its card ``a``, which wrote the files ``first``."""
    work = flow_graph_work.begin(flow, user, [main], mode="step")
    work.finish("a", first)
    return Line(work, flow_graph_pull.Pulls(client, flow, folder, remote))
