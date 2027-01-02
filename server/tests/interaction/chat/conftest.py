"""Fixtures of the interaction/chat tests: a project, a Flow, chats, callers, live chat runs and a Git worktree."""
import pytest

from testkit import git, seed, wait
from testkit.fakes.command_queue import command_controller  # noqa: F401 -- fixture
from testkit.fakes.chat_edge import (  # noqa: F401 -- fixtures
    api_chat_context, full_chat_mention, no_edge_level_table, stop_when_held)
from testkit.fakes.interaction_chat import (  # noqa: F401 -- fixtures
    db_lease_recovery, live_chat, no_ai_role_tables, no_chat_role_record, scripted_lease_stamps, short_approval_wait,
    unblock)
from testkit.fakes.workspace_conversation import while_a_turn_is_stored  # noqa: F401 -- fixture
from testkit.seed import delivery_gate, interaction_chat, source_cards

UNDO_WORDS = "Put the cards back where they were."


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def flow(project):
    return seed.flows.create_flow(project)


@pytest.fixture
def chat(flow, admin_user):
    """A conversation (CH) of ``flow`` owned by the administrator."""
    return seed.conversations.create_conversation(flow, admin_user)


@pytest.fixture
def outsider(store):
    """A user without any role on the project."""
    return seed.users.create_user()


@pytest.fixture
def outsider_client(api_client, outsider):
    return api_client(outsider)


@pytest.fixture
def anonymous_client(api_client):
    return api_client()


@pytest.fixture
def member(project):
    """A developer on ``project`` who is not a system administrator."""
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_worker"}])


@pytest.fixture
def member_client(api_client, member):
    return api_client(member)


@pytest.fixture
def remote(git_remote):
    return git_remote("main")


@pytest.fixture
def worktree_flow(project, flow, remote, storage_root):
    """``flow`` of a project connected to a real repository, with its branch and worktree created."""
    delivery_gate.connect_git(project, remote)
    state = delivery_gate.open_worktree(flow)
    return {**flow, "branch": state["branch"], "path": delivery_gate.worktree_path(flow, state)}


@pytest.fixture
def worktree_chat(worktree_flow, admin_user):
    return seed.conversations.create_conversation(worktree_flow, admin_user)


@pytest.fixture
def repo(worktree_flow):
    return worktree_flow["path"]


@pytest.fixture
def talk(live_chat, worktree_flow, worktree_chat):
    """``talk(work)``: an edit-mode chat whose AI does ``work()`` in the worktree and ends; ``work`` runs after the start,
    since the first run of a Flow resets its new worktree. Returns ``(where the branch stood at the start, run)``."""
    def go(work=lambda: None, **options):
        run = live_chat(worktree_flow, worktree_chat, mode="edit", **options)
        start = source_cards.head(worktree_flow["path"])
        work()
        run.finish()
        run.ended()
        return start, run

    return go


@pytest.fixture
def pull(remote, repo):
    """``pull(name)``: the upstream branch got the file ``name`` and is merged into the Flow branch; the merge."""
    def go(name: str, *options: str) -> str:
        delivery_gate.remote_commit(remote, "main", name, f"{name} upstream\n")
        git.run(["fetch", "origin"], repo)
        git.run(["merge", *(options or ("--no-ff",)), "-m", "an ordinary subject", "origin/main"], repo)
        return source_cards.head(repo)

    return go


@pytest.fixture
def edit_run(live_chat, worktree_flow, worktree_chat):
    """A live chat AI run in edit mode (its commands wait for the user's approval)."""
    return live_chat(worktree_flow, worktree_chat, mode="edit")


@pytest.fixture
def read_run(live_chat, worktree_flow, worktree_chat):
    """A live chat AI run in reading mode."""
    return live_chat(worktree_flow, worktree_chat, mode="read_only")


@pytest.fixture
def worker_client(api_client, edit_run):
    """The AI worker of ``edit_run``: its own token is the bearer."""
    return api_client(token=edit_run.token)


@pytest.fixture
def commands_of(client):
    """``commands_of(doc_id)`` -> the command requests of a chat, read through the activity route."""
    def read(doc_id: str) -> list[dict]:
        response = client.get(f"/api/v1/chat-activity/{doc_id}")
        assert response.status_code == 200, response.text
        return response.json()["commands"]

    return read


@pytest.fixture
def script(worktree_flow):
    """``script(name)`` writes one of the seeded scripts into the Flow's worktree and returns its file name."""
    def write(name: str) -> str:
        interaction_chat.write_script(worktree_flow["path"], name)
        return name

    return write


@pytest.fixture
def release(worktree_flow):
    """``release()`` lets every held script of the Flow's worktree end."""
    def go() -> None:
        interaction_chat.release_scripts(worktree_flow["path"])

    return go


@pytest.fixture
def flow_id(worktree_flow):
    return worktree_flow["group_id"]


@pytest.fixture
def say_later(worktree_chat):
    """``say_later(body, speaker="user", locale=None)`` adds a message to the chat of ``worktree_flow`` sent after
    everything the test did so far; stored times of messages have no fraction of a second."""
    from flowgate.workspace.conversation.repository import conversation_turns

    def go(body: str, speaker: str = "user", locale=None) -> None:
        seq = conversation_turns.current_head_seq(worktree_chat["doc_id"]) + 1
        conversation_turns.insert_migrated_turn(
            doc_id=worktree_chat["doc_id"], seq=seq, speaker=speaker, participant_key=f"{speaker}:later",
            display_name=speaker, locale=locale, body=body, body_hash="b" * 64, based_on_seq=seq - 1,
            idempotency_key=f"later-key-{seq:06d}", idempotency_hash=f"{seq:064d}",
            created_at="2999-01-01T09:00:00+09:00")

    return go


@pytest.fixture
def ask_undo(say_later):
    """``ask_undo(undo_id="last")``: the user asks for the places before the tidy; the ``layout`` the chat then sends."""
    def go(undo_id: str = "last") -> dict:
        say_later(UNDO_WORDS)
        return {"undo_id": undo_id, "user_words": UNDO_WORDS}

    return go


@pytest.fixture
def root_doc(worktree_flow, admin_user):
    """The Flow's requirement root (an ``R`` document), the start of a card chain."""
    return delivery_gate.root_document(worktree_flow, admin_user)


@pytest.fixture
def placed(worker_client, flow_id, root_doc):
    """The answer of the chat placing one test card (``T``, "Build report") on the Flow."""
    response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards",
                                  json={"cards": [{"label": "Build report", "doc_type": "T"}],
                                        "layout": {"direction": "horizontal"}})
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def started(worker_client, flow_id, placed, card_key):
    """The placed card's run, started by the chat."""
    response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/runs", json={"allow_instruction_ai": True})
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def card_key(placed):
    return placed["cards"][0]["node_key"]


@pytest.fixture
def draft_of(client, flow_id):
    """``draft_of()`` -> the Flow's draft as the Canvas reads it (``nodes``, ``edges``)."""
    def read() -> dict:
        response = client.get(f"/api/v1/flows/{flow_id}/canvas", params={"view": "draft"})
        assert response.status_code == 200, response.text
        return response.json()

    return read


@pytest.fixture
def run_command(api_client):
    """``run_command(run, "write.py")``: the run's AI worker asks for ``python <script>`` (an always-approve run) and the
    command is waited for until it has succeeded."""
    def go(run, name: str) -> None:
        response = api_client(token=run.token).post(
            "/api/v1/chat-commands", json={"program": "python", "args": [name], "wait_seconds": 60})
        assert response.status_code == 200, response.text
        assert response.json()["request"]["status"] == "succeeded", response.text

    return go


@pytest.fixture
def change_of(client):
    """``change_of(chat, run)`` -> the stored change of one finished run, read through the activity route."""
    def read(chat: dict, run) -> dict:
        def find():
            response = client.get(f"/api/v1/chat-activity/{chat['doc_id']}")
            assert response.status_code == 200, response.text
            return next((row for row in response.json()["changes"] if row["run_id"] == run.run_id), None)

        return wait.until(find, timeout=30, message=f"no change record of {run.run_id}")

    return read
