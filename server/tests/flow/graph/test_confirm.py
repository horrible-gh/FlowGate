"""Graph confirmation and engine assignment (``engine.nodes.confirm``, ``engine.engine_router``): the first confirmation
makes an unassigned Flow Graph owned with its root binding; the checks come in a fixed order and a refused
confirmation leaves the Flow as it was."""
import pytest

from flowgate.flow.graph.engine import engine_router
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.engine.nodes import confirm as confirm_service
from flowgate.flow.graph.store import definition_store
from flowgate.workspace.project.repository import groups
from testkit import seed
from testkit.seed import flow_graph

LINE = [flow_graph.root("r"), flow_graph.card("a")]


def confirm(flow, user, draft_version, base_revision_no=None):
    return confirm_service.confirm_revision(flow, user["user_id"], draft_version, base_revision_no, None)


def refusal(flow, user, draft_version, base_revision_no=None):
    with pytest.raises(GraphApiError) as refused:
        confirm(flow, user, draft_version, base_revision_no)
    return refused.value


def test_flow_without_a_revision_is_unassigned(flow):
    own = engine_router.read_ownership(flow["group_id"])

    assert own.state == "unassigned"
    assert engine_router.block(flow["group_id"], own)["graph_revision_no"] is None


def test_first_confirmation_assigns_the_flow_to_graph(flow, admin_user):
    confirmed = flow_graph.confirm(flow, admin_user, LINE, [("r", "a")])

    assert confirmed["revision_no"] == 1 and confirmed["ownership"]["state"] == "graph"
    # The draft save made the root card's own requirement document; it is the Flow's one root, so it is bound.
    assert confirmed["root_binding"]["status"] == "bound" and confirmed["root_binding"]["node_key"] == confirmed["keys"]["r"]
    own = engine_router.read_ownership(flow["group_id"])
    assert own.state == "graph"
    assert engine_router.block(flow["group_id"], own)["graph_revision_no"] == 1
    assert definition_store.draft(flow["group_id"]) is None


def test_first_confirmation_binds_the_flows_root_document(flow, admin_user):
    document = seed.documents.create_document(flow, admin_user, type_code="R", title="Requirement")

    confirmed = flow_graph.confirm(flow, admin_user, LINE, [("r", "a")])

    binding = confirmed["root_binding"]
    assert binding["status"] == "bound" and binding["doc_id"] == document["doc_id"]
    assert binding["node_key"] == confirmed["keys"]["r"] and binding["bound_at_revision_no"] == 1


def test_next_confirmation_inherits_the_binding(flow, admin_user):
    seed.documents.create_document(flow, admin_user, type_code="R", title="Requirement")
    first = flow_graph.confirm(flow, admin_user, LINE, [("r", "a")])
    keys = first["keys"]
    draft = flow_graph.save_draft(
        flow, admin_user, [flow_graph.kept(LINE[0], keys["r"]), flow_graph.kept(LINE[1], keys["a"]), flow_graph.card("b")],
        [(keys["r"], keys["a"]), (keys["a"], "b")])

    second = confirm_service.confirm_revision(flow, admin_user["user_id"], draft["draft_version"], 1, None)

    assert second["revision_no"] == 2
    assert second["root_binding"]["status"] == "inherited"
    assert second["root_binding"]["node_key"] == first["keys"]["r"]


def test_confirmation_without_a_draft_is_not_found(flow, admin_user):
    error = refusal(flow, admin_user, 1)

    assert (error.status, error.code) == (404, "draft_not_found")


def test_confirmation_of_a_stale_draft_version_is_a_conflict(flow, admin_user):
    draft = flow_graph.save_draft(flow, admin_user, LINE, [("r", "a")])

    error = refusal(flow, admin_user, draft["draft_version"] + 1)

    assert (error.status, error.code) == (409, "draft_version_conflict")
    assert engine_router.read_ownership(flow["group_id"]).state == "unassigned"


def test_confirmation_on_an_old_base_revision_is_a_conflict(flow, admin_user):
    flow_graph.confirm(flow, admin_user, LINE, [("r", "a")])
    draft = flow_graph.save_draft(flow, admin_user, [flow_graph.card("b")])

    error = refusal(flow, admin_user, draft["draft_version"], None)

    assert (error.status, error.code) == (409, "revision_conflict")
    assert error.params["latest_revision_no"] == 1


def test_another_users_confirmation_of_the_confirmed_draft_is_answered_with_that_revision(flow, admin_user):
    draft = flow_graph.save_draft(flow, admin_user, LINE, [("r", "a")])
    confirm(flow, admin_user, draft["draft_version"])

    repeated = confirm(flow, seed.users.create_admin(), draft["draft_version"])

    assert repeated["revision_no"] == 1
    assert repeated["confirmed_by"] == admin_user["user_id"]
    assert definition_store.latest_revision_no(flow["group_id"]) == 1
    assert definition_store.revision(flow["group_id"], 2) is None


def test_two_run_start_cards_are_refused_as_undecided(flow, admin_user):
    nodes = [flow_graph.root("r"), flow_graph.root("b", doc_type="B"), flow_graph.card("a")]
    draft = flow_graph.save_draft(flow, admin_user, nodes, [("r", "a"), ("b", "a")])

    error = refusal(flow, admin_user, draft["draft_version"])

    assert (error.status, error.code) == (422, "graph_validation_failed")
    assert "rule_undecided" in [issue["code"] for issue in error.params["issues"]]
    assert definition_store.latest_revision_no(flow["group_id"]) is None


def test_two_live_root_documents_make_the_binding_ambiguous(flow, admin_user):
    seed.documents.create_document(flow, admin_user, type_code="R", title="First requirement")
    seed.documents.create_document(flow, admin_user, type_code="R", title="Second requirement")
    draft = flow_graph.save_draft(flow, admin_user, LINE, [("r", "a")])

    error = refusal(flow, admin_user, draft["draft_version"])

    assert error.code == "graph_validation_failed"
    assert "root_binding_ambiguous_root" in [issue["code"] for issue in error.params["issues"]]
    assert engine_router.read_ownership(flow["group_id"]).state == "unassigned"


def test_confirmation_on_an_archived_flow_is_refused(flow, admin_user):
    draft = flow_graph.save_draft(flow, admin_user, LINE, [("r", "a")])
    groups.set_archive(flow["group_id"], True, admin_user["user_id"])

    error = refusal(flow, admin_user, draft["draft_version"])

    assert (error.status, error.code) == (409, "flow_archived")


@pytest.mark.parametrize("state, code", [("v01", "flow_owned_by_v01"), ("conflict", "flow_ownership_conflict")])
def test_graph_edit_is_refused_for_a_v01_or_conflicting_flow(store, state, code):
    own = engine_router.Ownership(state, {"doc_id": "flow.0001-R"}, {"assigned_at": "t"} if state == "conflict" else None)

    with pytest.raises(GraphApiError) as refused:
        engine_router.require_graph_editable("flow-x", own)

    assert (refused.value.status, refused.value.code) == (409, code)
    assert engine_router.confirm_block_reason(state) == code
