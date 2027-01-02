"""The names of a Graph Flow, its start card and its chat, read from what a real naming CLI prints."""
import pytest

from flowgate.flow.graph.canvas import first_names_store
from flowgate.interaction.chat.session import auto_title
from testkit import seed
from testkit.seed import flow_card, flow_graph, flow_workflow, interaction_chat, workspace_conversation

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


# The stored default title of a start document, and the default name of its card.
TITLES = {"ko": {"R": "요구사항", "B": "버그"}, "ja": {"R": "要件", "B": "バグレポート"},
          "en": {"R": "Requirement", "B": "Bug"}}
CARD_NAMES = {"ko": TITLES["ko"], "ja": {"R": "要件", "B": "バグ"}, "en": TITLES["en"]}


def confirmed_start(project, user, doc_type, locale, title=None):
    """A Graph Flow confirmed over a filed start document of ``doc_type``: ``(flow, root doc_id)``."""
    flow = seed.flows.create_flow(project)
    doc = flow_card.standalone_document(flow, user, title=title or TITLES[locale][doc_type], type_code=doc_type)
    start = flow_graph.root("r", doc_type=doc_type, label=CARD_NAMES[locale][doc_type])
    flow_graph.confirm(flow, user, [start, flow_graph.card("a")], [("r", "a")])
    return flow, doc["doc_id"]


def converted_start(client, flow, doc_id, new_type):
    response = client.patch(f"/api/v1/documents/{doc_id}/root-type", json={"new_type": new_type})
    assert response.status_code == 200, response.text
    return response.json()["data"]


def start_card(flow):
    _group, found = auto_title.targets(flow["group_id"], None)
    return found["root"]


@pytest.mark.parametrize("locale", TITLES)
def test_new_bug_start_card_still_takes_an_automatic_name(project, admin_user, storage_root, locale):
    flow, _doc_id = confirmed_start(project, admin_user, "B", locale)

    assert auto_title.eligible("root", start_card(flow))


@pytest.mark.parametrize("locale", TITLES)
@pytest.mark.parametrize("old_type, new_type", [("R", "B"), ("B", "R")], ids=["to-bug", "to-requirement"])
def test_start_card_converted_after_confirm_takes_an_automatic_name(
        client, project, admin_user, storage_root, locale, old_type, new_type):
    flow, doc_id = confirmed_start(project, admin_user, old_type, locale)

    new = converted_start(client, flow, doc_id, new_type)

    assert new["title"] == TITLES[locale][new_type]
    assert auto_title.eligible("root", start_card(flow))


@pytest.mark.parametrize("old_type, new_type, left", [
    ("R", "B", "요구사항"), ("R", "B", "Requirement"), ("R", "B", "要件"),
    ("B", "R", "요구사항"), ("B", "R", "Requirement"), ("B", "R", "バグレポート"),
])
def test_converted_start_card_with_an_earlier_title_takes_an_automatic_name(
        client, project, admin_user, storage_root, old_type, new_type, left):
    from flowgate.workspace.document.repository import documents

    flow, doc_id = confirmed_start(project, admin_user, old_type, "en")
    new = converted_start(client, flow, doc_id, new_type)
    documents.update(new["doc_id"], {"title": left})          # converted before titles followed the type

    assert auto_title.eligible("root", start_card(flow))


def test_converted_start_card_with_its_own_title_keeps_it(client, project, admin_user, storage_root):
    flow, doc_id = confirmed_start(project, admin_user, "R", "en", title="Invoice rounding")

    converted_start(client, flow, doc_id, "B")

    assert not auto_title.eligible("root", start_card(flow))
