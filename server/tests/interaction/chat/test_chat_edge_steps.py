"""Which steps before the work a Flow misses: the requirement, the investigation, the design."""
import pytest

from flowgate.flow.card.settings import repository as card_settings
from flowgate.flow.graph.run import discard
from flowgate.interaction.chat.edge import steps
from testkit import seed
from testkit.seed import account_identity, flow_graph, flow_graph_release, flow_workflow

ALL = ["requirement", "investigation", "design"]
AFTER_REQUIREMENT = ["investigation", "design"]


@pytest.fixture(autouse=True)
def own_storage(storage_root):
    return storage_root


@pytest.fixture
def requirement(flow, admin_user):
    """The Flow's requirement document with a body."""
    return flow_workflow.filed_document(flow, admin_user, type_code="R")


def line(user, *doc_types):
    """The start card and one person card of each type after it: ``(nodes, edges)``."""
    cards = [{"alias": doc_type, "node_type": "document", "doc_type": doc_type, "label": f"Card {doc_type}",
              "assignee": flow_graph.human(user)} for doc_type in doc_types]
    chain = ["r", *doc_types]
    return [flow_graph.root("r"), *cards], list(zip(chain, chain[1:]))


def running(flow, user, *doc_types):
    """The confirmed line and its started run: ``(run_id, keys)``."""
    graph = flow_graph.confirm(flow, user, *line(user, *doc_types))
    return flow_graph.start(flow, user)["run_id"], graph["keys"]


def test_an_empty_flow_misses_every_step(flow):
    assert steps.missing_steps(flow["group_id"]) == ALL


def test_a_requirement_counts_once_it_is_written(flow, project, admin_user):
    seed.documents.create_document(flow, admin_user, type_code="R", title="Requirement")
    written = seed.flows.create_flow(project)
    flow_workflow.filed_document(written, admin_user, type_code="R")

    assert steps.missing_steps(flow["group_id"]) == ALL
    assert steps.missing_steps(written["group_id"]) == AFTER_REQUIREMENT


def test_a_bug_is_a_requirement_too_and_blank_text_is_none(flow, project, admin_user):
    flow_workflow.filed_document(flow, admin_user, type_code="B")
    blank = seed.flows.create_flow(project)
    flow_workflow.filed_document(blank, admin_user, type_code="B", body="---\ntitle: x\n---\n\n  \n")

    assert steps.missing_steps(flow["group_id"]) == AFTER_REQUIREMENT
    assert steps.missing_steps(blank["group_id"]) == ALL


def test_cards_count_when_done_and_not_when_only_placed(flow, admin_user, requirement):
    flow_id = flow["group_id"]
    flow_graph.save_draft(flow, admin_user, *line(admin_user, "N", "D"))
    placed = steps.missing_steps(flow_id)
    run_id, keys = running(flow, admin_user, "N", "D")
    started = steps.missing_steps(flow_id)
    flow_graph_release.set_status(run_id, keys["N"], "done")
    investigated = steps.missing_steps(flow_id)
    flow_graph_release.set_status(run_id, keys["D"], "done")

    assert placed == started == AFTER_REQUIREMENT
    assert investigated == ["design"]
    assert steps.missing_steps(flow_id) == []


def test_a_discarded_card_does_not_count(flow, admin_user, requirement):
    run_id, keys = running(flow, admin_user, "N", "D")
    for key in (keys["N"], keys["D"]):
        flow_graph_release.set_status(run_id, key, "done")
    card_settings.put(flow["group_id"], keys["D"], discard.FIELD, True, admin_user["user_id"])

    assert steps.missing_steps(flow["group_id"]) == ["design"]


@pytest.mark.parametrize("doc_type, step", [("NR", "investigation"), ("D", "design"), ("P", "design"),
                                            ("L", "design"), ("DB", "design"), ("N", None), ("T", None)])
def test_an_approved_document_outside_the_cards_counts(flow, admin_user, requirement, doc_type, step):
    document = flow_workflow.filed_document(flow, admin_user, type_code=doc_type)
    flow_workflow.set_review_status(document, "pending_review")
    waiting = steps.missing_steps(flow["group_id"])
    flow_workflow.set_review_status(document, "approved")

    assert waiting == AFTER_REQUIREMENT
    assert steps.missing_steps(flow["group_id"]) == [name for name in AFTER_REQUIREMENT if name != step]


@pytest.mark.parametrize("earlier_sequence", [False, True])
def test_an_earlier_flow_with_approved_documents_misses_nothing(flow, admin_user, requirement, earlier_sequence):
    for doc_type in ("NR", "D"):
        flow_workflow.filed_document(flow, admin_user, type_code=doc_type, doc_review_status="approved")
    if earlier_sequence:
        account_identity.workflow_head(requirement, "T")

    assert steps.missing_steps(flow["group_id"]) == []


def test_an_earlier_flow_stays_complete_when_cards_are_drawn_and_confirmed(flow, store, admin_user, requirement):
    for doc_type in ("NR", "D"):
        flow_workflow.filed_document(flow, admin_user, type_code=doc_type, doc_review_status="approved")
    store._execute("UPDATE documents SET created_at = '2020-01-01T00:00:00+09:00' WHERE group_id = ?",
                   [flow["group_id"]])
    flow_graph.save_draft(flow, admin_user, *line(admin_user, "T"))
    drawn = steps.missing_steps(flow["group_id"])
    flow_graph.confirm_stored(flow, admin_user)

    assert drawn == steps.missing_steps(flow["group_id"]) == []


def test_documents_older_than_the_confirmed_cards_still_count_and_later_ones_do_not(flow, store, admin_user,
                                                                                    requirement):
    earlier = flow_workflow.filed_document(flow, admin_user, type_code="NR", doc_review_status="approved")
    store._execute("UPDATE documents SET created_at = '2020-01-01T00:00:00+09:00' WHERE doc_id = ?",
                   [earlier["doc_id"]])
    running(flow, admin_user, "D")
    later = flow_workflow.filed_document(flow, admin_user, type_code="L", doc_review_status="approved")
    store._execute("UPDATE documents SET created_at = '2999-01-01T00:00:00+09:00' WHERE doc_id = ?", [later["doc_id"]])

    assert steps.missing_steps(flow["group_id"]) == ["design"]


def test_what_cannot_be_judged_is_never_an_empty_list(flow, project, admin_user, requirement):
    running(flow, admin_user, "D")
    account_identity.workflow_head(requirement, "T")
    two_starts = seed.flows.create_flow(project)
    for _ in range(2):
        flow_workflow.filed_document(two_starts, admin_user, type_code="R")

    for flow_id in (flow["group_id"], two_starts["group_id"], None):
        with pytest.raises(steps.StepsUndecided):
            steps.missing_steps(flow_id)
