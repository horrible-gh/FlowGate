"""A chat or pull card that was taken back and whose work does not fit into the source any more, run again.

    from testkit.seed import flow_source_again
    card = flow_source_again.begin(client, project, flow, user, git_remote, "chat")     # or "pull"
    shown = card.run()                                  # its conflict window
    card.press(shown, "give_up")                        # a button of the window
    card.abort(shown)                                   # the abort of another screen
"""
from __future__ import annotations

from testkit import git
from testkit.seed import flow_graph_rewind as rewinds, flow_source_line

A, TWO, THREE = ({f"{name}.txt": f"{name}\n"} for name in ("a", "two", "three"))
SHARED, CHAT, LATEST = "shared.txt", "chat\n", "changed\n"


class Again:
    """The card ``alias`` of ``line``, taken back; ``run``: run again."""

    def __init__(self, client, line, alias):
        self.client, self.line, self.work, self.alias = client, line, line.work, alias
        told = rewinds.told(rewinds.ask(client, self.work, alias))
        if told["operation_status"] != "completed":
            raise AssertionError(told)

    @property
    def path(self) -> str:
        return f"/api/v1/flows/{self.work.flow_id}/nodes/{self.work.keys[self.alias]}/merge"

    def source(self) -> tuple:
        return self.line.texts(), rewinds.head(self.line.folder)

    def run(self) -> dict:
        self.work.start("full")
        shown = self.client.get(self.path).json()
        states = self.work.states()
        if (states[self.alias], states["b"], shown["state"]) != ("open", "pending", "needs_choice") \
                or [f["path"] for f in shown["files"]] != [SHARED]:
            raise AssertionError((states, shown))
        return shown

    def press(self, shown: dict, action: str, **more):
        return self.client.post(f"{self.path}/actions",
                                json={"action": action, "expected_attempt_id": shown["attempt_id"], **more})

    def pick(self, shown: dict, side: str):
        return self.press(shown, "pick", files=[{"path": SHARED, "side": side}])

    def abort(self, shown: dict):
        return self.client.post(f"/api/v1/groups/{self.work.flow_id}/git/merge/{shown['session']['merge_id']}/abort")


def begin(client, project: dict, flow: dict, user: dict, git_remote, alias: str, latest: str | None = LATEST) -> Again:
    """``chat``: three commits, the second does not fit (``latest`` None: its file was deleted meanwhile).
    ``pull``: the same file changed upstream."""
    remote = git_remote("main")
    first = A if alias == "chat" else {SHARED: LATEST}
    line = flow_source_line.begin(client, flow, user, rewinds.connected(project, flow, remote), remote, first=first)
    if alias == "pull":
        line.upstream("one.txt", "one\n")
        line.pull()
        card = Again(client, line, alias)
        line.upstream(SHARED, CHAT)
        return card
    line.chat(TWO, {SHARED: CHAT}, THREE)
    card = Again(client, line, alias)
    if latest is None:
        git.run(["rm", "-q", SHARED], line.folder)
        git.run(["commit", "-m", "remove it"], line.folder)
    else:
        rewinds.chat_commit(line.folder, {SHARED: latest})
    return card


def rest(alias: str) -> dict:
    """What the source holds beside the shared file once the card's work is in it."""
    return {**A, **TWO, **THREE} if alias == "chat" else {"one.txt": "one\n"}
