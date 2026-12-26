"""The names of a Graph Flow, its start card and its chat, read from what a real naming CLI prints."""
import pytest

from flowgate.flow.graph.canvas import first_names_store
from flowgate.interaction.chat.session import auto_title
from testkit import seed
from testkit.seed import flow_graph, flow_workflow, interaction_chat, workspace_conversation

STATUS = "[account 1] 5h=?, weekly=17%"
KINDS = ("flow", "root", "chat")
DEFAULTS = {"flow": "New Flow", "root": "Requirement", "chat": "New conversation"}
HEADING = "Invoice totals"


class Unnamed:
    """A Graph Flow with default names: its start card holds a written document, its chat one message."""

    def __init__(self, project, user):
        self.user = user
        self.flow = seed.flows.create_flow(project, title=DEFAULTS["flow"])
        self.flow_id = self.flow["group_id"]
        flow_workflow.filed_document(self.flow, user, type_code="R", title=DEFAULTS["root"],
                                     body=f"# {HEADING}\n\nRound every line of the invoice.\n")
        flow_graph.save_draft(self.flow, user, [flow_graph.root("r", label=DEFAULTS["root"]), flow_graph.card("a")],
                              [("r", "a")])
        self.chat_id = seed.conversations.create_conversation(self.flow, user, title=DEFAULTS["chat"])["doc_id"]
        workspace_conversation.add_user_turn({"doc_id": self.chat_id}, user, "Fix the invoice rounding bug")

    def name(self, provider, kinds=KINDS):
        """Ask for the names one after another; returns the stored ones."""
        for kind in kinds:
            auto_title.generate_flow_names(self.flow_id, self.user, provider["id"], chat_doc_id=self.chat_id,
                                           kinds=(kind,))
        _group, found = auto_title.targets(self.flow_id, self.chat_id)
        return {kind: found[kind]["title"] for kind in KINDS}


@pytest.fixture
def unnamed(project, admin_user, storage_root):
    return Unnamed(project, admin_user)


@pytest.mark.parametrize("reply", [f"{STATUS}\n{{mark}}: Billing review\n", f"{{mark}}: Billing review\n\n{STATUS}\n"],
                         ids=["status-first", "status-last"])
def test_title_line_names_the_flow_its_card_and_its_chat(unnamed, storage_root, reply):
    names = unnamed.name(interaction_chat.title_provider(storage_root, reply))

    assert names == dict.fromkeys(KINDS, "Billing review")


def test_status_line_alone_changes_no_name(unnamed, storage_root):
    names = unnamed.name(interaction_chat.title_provider(storage_root, f"{STATUS}\n"))

    assert names == DEFAULTS


@pytest.mark.parametrize("reply", ["NO_TITLE\n", ""], ids=["no-title-without-label", "empty"])
def test_card_keeps_its_name_when_the_answer_has_no_label(unnamed, storage_root, reply):
    assert unnamed.name(interaction_chat.title_provider(storage_root, reply), ("root",)) == DEFAULTS


@pytest.mark.parametrize("reply", ["{mark}: NO_TITLE\n", "{mark}:\n", None], ids=["no-title", "empty", "no-answer"])
def test_card_takes_its_document_heading_when_the_ai_names_nothing(unnamed, storage_root, reply):
    provider = (seed.providers.register_provider(cli_command="testkit-missing-title-cli --print") if reply is None
                else interaction_chat.title_provider(storage_root, reply))

    assert unnamed.name(provider, ("root",)) == {**DEFAULTS, "root": HEADING}


@pytest.mark.parametrize("saved, title", [({"candidate": STATUS}, "Billing review"),
                                          ({"candidate": "Saved name", "marked": True}, "Saved name")],
                         ids=["before-labels", "labelled"])
def test_saved_candidate_is_used_only_when_it_was_read_by_its_label(unnamed, storage_root, saved, title):
    first_names_store.save(unnamed.flow_id, {"names": {"flow": {"id": unnamed.flow_id, "state": "pending", **saved}}})

    names = unnamed.name(interaction_chat.title_provider(storage_root, "{mark}: Billing review\n"), ("flow",))

    assert names == {**DEFAULTS, "flow": title}
