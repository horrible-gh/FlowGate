"""Retrying a stopped card starts from the pulled source."""
from flowgate.flow.graph.run.execution import workspace
from flowgate.flow.graph.run.recovery import basis, service as recovery
from testkit.seed import documents, flow_graph, flow_graph_pull, flow_graph_rewind as rewinds, flow_graph_work, flow_source_line
from testkit.seed.source_card_order import A, order, pull


def test_the_stopped_card_tried_again_starts_from_the_pulled_source(client, project, flow, admin_user, git_remote):
    remote = git_remote("main")
    folder = rewinds.connected(project, flow, remote)
    documents.create_document(flow, admin_user, type_code="R", title="Requirement")
    stopped = {"alias": "t", "node_type": "document", "doc_type": "T", "label": "Work",
               "assignee": flow_graph.human(admin_user)}
    keys = flow_graph.confirm(flow, admin_user, [flow_graph.root("r"), flow_graph.card("a"), stopped],
                              [("r", "a"), ("a", "t")])["keys"]
    line = flow_source_line.Line(flow_graph_work.Work(flow, admin_user, keys),
                                 flow_graph_pull.Pulls(client, flow, folder, remote))
    line.work.start()
    line.work.finish("a", A)
    pull(line)
    pulled = rewinds.head(folder)
    assert order(line) == "r a pull t"

    body = {"request_id": "again-1", "expected_context": basis.view(flow, keys["t"])["context"]}
    again = recovery.retry(flow, admin_user["user_id"], keys["t"], body, lambda: None)["new_attempt_id"]

    workspace.prepare_attempt(again, project_id=flow["project_id"], group_id=flow["group_id"])
    assert workspace.attempt(again)["input_commit"] == pulled
